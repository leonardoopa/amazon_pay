"""Views da vitrine.

O banco do bot pode não existir ainda (site no ar antes da primeira coleta),
então tudo que lê de lá degrada para vazio em vez de estourar 500. Uma landing
sem feed converte; uma landing quebrada, não.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from statistics import median

import httpx
from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import F, Sum
from django.db.utils import DatabaseError, OperationalError
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.templatetags.static import static as url_estatica
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from . import consulta, desafio, feed, fotos
from .forms import FiltroForm, InscricaoForm, OfertaAmazonForm
from .fotos import endereco
from .mensagem import como_foi_no_grupo, link_de_afiliado
from .models import Clique, Grupo, HistoricoPreco, LinkAfiliado, Post, Produto, Saida
from .precos import DIAS_PARA_JULGAR, julgar, montar_curva
from .temas import tema_por_slug, temas

# Quantos dias de histórico o gráfico mostra.
JANELA_DIAS = 60

# Por quanto tempo guardar o que veio do banco do bot.
#
# A home consultava o `promos.db` a cada visita, e a coleta só muda esse dado a
# cada duas horas: era leitura repetida de um arquivo que o bot está escrevendo
# ao lado. Um minuto é curto o bastante para a oferta nova aparecer quase na
# hora e longo o bastante para uma rajada de visitas custar uma consulta só.
CACHE_SEGUNDOS = 60

# O catálogo de demonstração (`semear_demo`) entra no mesmo banco do bot, mas
# os preços dele são inventados — está escrito em src/promo/fixtures.py. Por
# isso ele fica fora de tudo que o site apresenta como prova: os contadores da
# home, o /saude e as frases da página de detalhe que afirmam coleta diária.
FONTE_DEMO = "demo"
# Os prefixos de `products.id` do que a coleta traz.
FONTES = ("mercadolivre", "ml_ofertas", "amazon")
# Queda contra a mediana, em %, a partir da qual o produto abre a página.
QUEDA_QUE_CONTA = 5

# Os três produtos da vitrine que rola (#prova), na ordem em que aparecem.
#
# É lista fixa de propósito. Cada um desses tem um filme produzido à mão
# (`static/vitrine/video/produto/<id>.mp4`), e deixar a coleta escolher a
# vitrine faz esse trabalho sumir na primeira oferta nova com desconto maior
# — que foi exatamente o que aconteceu. Oferta nova entra pela esteira e pela
# seção "As últimas que passaram no filtro"; aqui, não.
#
# Trocar um produto daqui pede também o filme dele com o id no nome.
VITRINE_FIXA = (
    "MLB46211942",  # relógio — Smartwatch Huawei Band 10
    "MLB52052995",  # air fryer — Philco 6,5L
    "MLB46470846",  # notebook — Vaio FE16
)


def _seguro(consulta, padrao):
    """Executa uma leitura do banco do bot tolerando ele não existir ainda."""
    try:
        return consulta()
    except (OperationalError, DatabaseError, sqlite3.Error):
        return padrao


def _itens() -> list[feed.Item]:
    """As ofertas do site, uma por produto, da mais nova para a mais velha."""
    return _em_cache("vitrine:feed", lambda: _seguro(feed.montar, []))


def _em_cache(chave: str, produzir):
    """Guarda por CACHE_SEGUNDOS o resultado de uma leitura do banco do bot.

    O cache é em arquivo e compartilhado entre os workers do gunicorn (ver
    CACHES no settings), então a consulta acontece uma vez por minuto para o
    site inteiro, e não uma por worker. O dado é o mesmo para todo mundo — não
    há nada por visitante para vazar de um para o outro.
    """
    valor = cache.get(chave)
    if valor is None:
        valor = produzir()
        cache.set(chave, valor, CACHE_SEGUNDOS)
    return valor


def _numeros() -> dict:
    """Contadores da prova social. Só números reais — nada inflado.

    O catálogo de demonstração fica de fora: ele existe para a vitrine ter
    produto com filme, e contar preço inventado como "preço registrado" é
    exatamente a mentira que o site acusa a loja de contar. O /saude lê
    daqui também, então o monitoramento continua enxergando só o real.
    """
    return _em_cache("vitrine:numeros", _numeros_do_banco)


def _numeros_do_banco() -> dict:
    produtos = _seguro(lambda: Produto.objects.exclude(source=FONTE_DEMO).count(), 0)
    observacoes = _seguro(
        lambda: HistoricoPreco.objects.using("promos")
        .exclude(product_id__startswith=f"{FONTE_DEMO}:")
        .count(),
        0,
    )
    # `medidos()` e não `publicados()`: o rótulo na tela diz "aprovadas no
    # filtro" e "abaixo da mediana". Repasse da vitrine do ML não passou por
    # filtro nenhum nosso — a loja escolheu o preço riscado — e contá-lo aqui
    # seria vender o número da loja como medição própria.
    enviados = _seguro(lambda: Post.objects.medidos().count(), 0)
    return {
        "produtos": produtos,
        "observacoes": observacoes,
        "ofertas_enviadas": enviados,
        "economia_total": _economia_total(),
    }


def _economia_total() -> float:
    """Soma de quanto cada oferta medida ficou abaixo da mediana.

    A soma é do banco, não do Python. Antes eram até 500 objetos carregados e
    somados aqui, o que tinha dois problemas: o teto de 500 tornava o número
    silenciosamente errado depois do 500º post, e cada visita pagava a
    carga inteira. O `filter(baseline__gt=F("price"))` faz o mesmo que o
    `max(0, ...)` da propriedade `economia`, mas em SQL.
    """
    agregado = _seguro(
        lambda: Post.objects.medidos()
        .filter(baseline__gt=F("price"))
        .aggregate(total=Sum(F("baseline") - F("price"))),
        {},
    )
    return float((agregado or {}).get("total") or 0.0)


def _serie(produto) -> tuple[list[date], list[float]]:
    """Os últimos JANELA_DIAS dias coletados, do mais velho para o mais novo."""
    linhas = _seguro(
        lambda: list(
            HistoricoPreco.objects.using("promos")
            .filter(product_id=produto.id)
            .order_by("-observed_on")
            .values_list("observed_on", "price")[:JANELA_DIAS]
        ),
        [],
    )
    # O bot anota o dia em UTC: depois das 21h daqui, a coleta de hoje já está
    # com a data de amanhã.
    hoje = timezone.localdate()
    pares = [(_data(dia), preco) for dia, preco in reversed(linhas)]
    pares = [(min(dia, hoje), preco) for dia, preco in pares if dia is not None]
    return [dia for dia, _ in pares], [preco for _, preco in pares]


def _ficha(produto, preco_agora: float | None = None) -> dict:
    """Curva e veredito de um produto.

    `preco_agora` é o do post. O repasse não grava preço no histórico, então
    sem ele a página julgaria a última coleta, e não a oferta que está na tela.
    """
    dias, precos = _serie(produto)
    if not precos:
        return {
            "produto": produto,
            "external_id": produto.external_id,
            "queda": 0,
            "dias": 0,
            "curva": None,
            "veredito": None,
        }
    normal = median(precos)
    agora = preco_agora or precos[-1]
    return {
        "produto": produto,
        "external_id": produto.external_id,
        # Quanto o preço de agora está abaixo da mediana, em %.
        "queda": round((normal - agora) / normal * 100) if normal else 0,
        "titulo": feed.titulo_limpo(produto.title),
        "foto": endereco(produto.image_url),
        "dias": len(precos),
        "primeiro_dia": dias[0],
        "ultimo_dia": dias[-1],
        "velho": timezone.localdate() - dias[-1] > timedelta(days=2),
        "preco": agora,
        "curva": montar_curva(precos, dias=dias),
        "veredito": julgar(agora, precos),
    }


def _produto_por_external_id(external_id: str):
    """Acha o produto pelo id da loja, preferindo o coletado ao de demonstração.

    O mesmo `external_id` pode existir duas vezes: uma linha `demo:` semeada
    à mão e outra que a coleta trouxe depois (a watchlist tem "smartwatch",
    "notebook" e "air fryer" — justamente os três da vitrine). Sem uma ordem
    declarada, o Django resolveria pelo id e o `demo:` ganharia por vir antes
    no alfabeto: a página mostraria preço inventado tendo o real ao lado.
    """
    real = _seguro(
        lambda: Produto.objects.filter(external_id=external_id)
        .exclude(source=FONTE_DEMO)
        .order_by("-last_seen_at")
        .first(),
        None,
    )
    if real is not None:
        return real
    return _seguro(
        lambda: Produto.objects.filter(external_id=external_id).first(), None
    )


# Ofertas na grade da capa e linhas no painel "ao vivo".
NA_CAPA = 12
AO_VIVO = 6
# A esteira tem duas cópias da lista. Com menos que isto o vão aparece.
MINIMO_NA_ESTEIRA = 5


def _provas(itens: list[feed.Item], quantas: int) -> list[dict]:
    """As ofertas com maior queda contra a mediana que nós medimos.

    Ocupam o topo e a vitrine que rola quando faltam os filmes. O número grande
    ao lado da curva afirma medição nossa, então repasse sem histórico não
    entra, por maior que seja o desconto que a loja anuncia.
    """
    por_id = {f"{fonte}:{i.external_id}": i for i in itens for fonte in FONTES}
    dias = _seguro(lambda: consulta.dias_de_historico(sorted(por_id)[:900]), {})
    com_historico = [pid for pid, total in dias.items() if total >= DIAS_PARA_JULGAR]
    fichas = []
    for produto in _seguro(
        lambda: list(Produto.objects.filter(id__in=com_historico)), []
    ):
        item = por_id[produto.id]
        ficha = _ficha(produto, item.preco)
        if ficha["curva"] and item.foto and ficha["queda"] > 0:
            fichas.append({**ficha, "foto": item.foto, "item": item})
    # Queda de 1% não prova nada: antes dela vem a de ontem, se foi de verdade.
    fichas.sort(
        key=lambda ficha: (
            ficha["queda"] < QUEDA_QUE_CONTA,
            ficha["item"].esfriou,
            -ficha["queda"],
        )
    )
    unicas = {ficha["external_id"]: ficha for ficha in reversed(fichas)}
    return [f for f in fichas if unicas[f["external_id"]] is f][:quantas]


def _fixos() -> list[dict]:
    """Os produtos de `VITRINE_FIXA`, montados direto do catálogo.

    Não passa por `posts`: o post é o que o bot mandou para o grupo hoje, e
    amarrar a vitrine a ele foi o que trocou os produtos sozinho. Aqui basta
    o produto existir e ter histórico para desenhar a curva.

    Produto que sumiu do catálogo ou ainda não tem dois dias de preço é
    pulado em silêncio — a vitrine encolhe, mas nunca fica quebrada.
    """
    itens = []
    for external_id in VITRINE_FIXA:
        produto = _produto_por_external_id(external_id)
        if produto is None:
            continue
        ficha = _ficha(produto)
        if ficha["curva"] is None:
            continue
        itens.append(
            {
                **ficha,
                "video": _video_do_produto(produto.external_id),
                "demonstracao": produto.source == FONTE_DEMO,
            }
        )
    return itens


def _video_do_produto(external_id: str) -> str | None:
    """Filme do produto, se alguém já produziu um.

    A ligação é pelo nome do arquivo — `MLB46211942.mp4` casa com o produto
    de mesmo id. Sem tabela de-para no código: quem renderiza um vídeo novo
    só precisa salvá-lo com o id certo, e ele entra sozinho. Produto sem
    filme continua com a foto, que é o caso da maioria.
    """
    from django.contrib.staticfiles import finders

    caminho = f"vitrine/video/produto/{external_id}.mp4"
    return url_estatica(caminho) if finders.find(caminho) else None


def _cinema() -> dict:
    """Localiza o vídeo do Scroll Cinema, se ele já existir.

    A seção só entra quando o arquivo está lá. Meia tela preta com um
    spinner eterno seria pior do que não ter o efeito, e o hero normal
    continua funcionando sozinho.
    """
    from django.contrib.staticfiles import finders

    if finders.find("vitrine/video/hero.mp4") is None:
        return {"cinema_video": None, "cinema_poster": None}

    poster = finders.find("vitrine/video/poster.jpg")
    return {
        "cinema_video": url_estatica("vitrine/video/hero.mp4"),
        "cinema_poster": url_estatica("vitrine/video/poster.jpg") if poster else None,
    }


def _melhores_provas() -> list[dict]:
    return _em_cache("vitrine:provas", lambda: _provas(_itens(), 4))


def _exemplo() -> dict | None:
    """Um produto para mostrar como se lê a curva.

    O preço com cupom fica fora da curva, que é o da página da loja, e atrapalha
    quem está vendo pela primeira vez. Por isso o sem cupom tem preferência.
    """
    provas = _melhores_provas()
    return min(provas, key=lambda ficha: bool(ficha["item"].cupons), default=None)


def _grupos(itens: list[feed.Item]) -> list[dict]:
    """Cada grupo cadastrado com as fotos do que saiu por último nele."""
    lista = []
    for grupo in Grupo.objects.filter(ativo=True):
        tema = next((t for t in temas() if grupo.e_do_tema(t)), None)
        do_grupo = [i for i in itens if tema and (tema.geral or i.cor == tema.slug)]
        lista.append(
            {
                "grupo": grupo,
                "tema": tema,
                "fotos": [i.foto for i in do_grupo if i.foto][:4],
            }
        )
    return lista


def home(request):
    itens = _itens()
    provas = _melhores_provas()
    destaque = provas[0] if provas else None
    medidas = [item for item in itens if item.verificado and item.antes]
    capa = itens[:NA_CAPA]
    grupos = _grupos(itens)
    return render(
        request,
        "vitrine/home.html",
        {
            "grupos": grupos,
            # Com grupos de assunto no ar, "o conteúdo é o mesmo em todos"
            # deixa de ser verdade.
            "por_assunto": any(g["tema"] and not g["tema"].geral for g in grupos),
            "grupo_aberto": Grupo.aberto(),
            "ofertas": capa,
            "ao_vivo": itens[:AO_VIVO],
            # A esteira só leva o que foi medido: a pílula passa rápido e não
            # cabe a ressalva de onde veio a baseline.
            "esteira": medidas[:16] if len(medidas) >= MINIMO_NA_ESTEIRA else [],
            # Explica a etiqueta "preço da loja" só quando ela está na tela.
            "tem_repasse": any(not item.verificado for item in capa),
            "destaque": destaque,
            # A vitrine é fixa; a lista dinâmica só entra se o catálogo não
            # tiver os produtos dela.
            "vitrine": _fixos() or provas[1:4] or provas[:3],
            "pergunta": next(iter(_desafio()), None),
            "numeros": _numeros(),
            "form": InscricaoForm(),
            "janela_dias": JANELA_DIAS,
            # No preview do link, foto de produto real convence mais que arte
            # genérica. Sem destaque, o context processor entra com a padrão.
            "og_imagem": _absoluta(request, destaque["foto"]) if destaque else None,
            "og_imagem_alt": destaque["titulo"] if destaque else None,
            **_cinema(),
        },
    )


def agora(request):
    """As últimas ofertas em JSON, para o painel "ao vivo" se atualizar."""
    return JsonResponse(
        {
            "ofertas": [
                {
                    "id": item.external_id,
                    "titulo": item.titulo,
                    "preco": f"R$ {number_format(item.preco, 2, force_grouping=True)}",
                    "desconto": item.desconto,
                    "foto": item.foto,
                    "loja": item.nome_da_loja,
                    "quando": item.quando.isoformat(),
                    "url": reverse("vitrine:oferta", args=[item.external_id]),
                }
                for item in _itens()[:AO_VIVO]
            ]
        }
    )


def _desafio() -> list[desafio.Pergunta]:
    hoje = timezone.localdate()
    return _em_cache(
        f"vitrine:desafio:{hoje}", lambda: _seguro(lambda: desafio.do_dia(hoje), [])
    )


def jogo(request):
    """O desafio do dia. Com as respostas na URL, corrige e mostra as curvas.

    As respostas vão na URL para funcionar sem JavaScript, e não identificam
    ninguém: são cinco números de 0 a 2.
    """
    perguntas = _desafio()
    hoje = timezone.localdate()
    contexto = {"perguntas": perguntas, "hoje": hoje, "grupo_aberto": Grupo.aberto()}
    if perguntas and "r0" in request.GET:
        respostas = [request.GET.get(f"r{n}") for n in range(len(perguntas))]
        acertos = desafio.corrigir(perguntas, respostas)
        aqui = request.build_absolute_uri(reverse("vitrine:jogo"))
        fichas = []
        for pergunta, acertou in zip(perguntas, acertos, strict=True):
            produto = _produto_por_external_id(pergunta.external_id)
            fichas.append(
                {
                    **(_ficha(produto) if produto else {}),
                    "acertou": acertou,
                    "p": pergunta,
                }
            )
        contexto |= {
            "fichas": fichas,
            "acertos": sum(acertos),
            "marcas": acertos,
            "compartilhar": desafio.placar(hoje, acertos, aqui),
        }
    return render(request, "vitrine/desafio.html", contexto)


POR_PAGINA = 24
# Atalhos de preço. A pessoa digita qualquer valor nos campos; estes são os
# cortes que mais servem num toque.
FAIXAS = [(None, 50), (50, 100), (100, 200), (200, 500), (500, None)]


def ofertas(request, tema: str = ""):
    """A lista inteira, com filtro. `/ofertas/perfumes/` já vem filtrada."""
    escolhido = tema_por_slug(tema) if tema else None
    if tema and (escolhido is None or escolhido.geral):
        raise Http404("Assunto não encontrado")

    form = FiltroForm(request.GET)
    filtro = form.valores()
    itens = _itens()
    achados = feed.filtrar(itens, {**filtro, "tema": tema})
    pagina = Paginator(achados, POR_PAGINA).get_page(request.GET.get("pagina"))
    return render(
        request,
        "vitrine/ofertas.html",
        {
            "tema": escolhido,
            "abas": [
                (t, sum(t.geral or t.slug in i.temas for i in itens)) for t in temas()
            ],
            "filtro": filtro,
            "aplicados": _aplicados(request, filtro),
            "faixas": [_faixa(request, de, ate, filtro) for de, ate in FAIXAS],
            "lojas": feed.LOJAS.items(),
            "ordens": feed.ORDENS.items(),
            "pagina": pagina,
            "total": len(achados),
            "consulta": _sem(request, "pagina"),
            "grupo_do_tema": Grupo.do_tema(escolhido) if escolhido else None,
            "grupo_aberto": Grupo.aberto(),
        },
    )


def _sem(request, *chaves: str) -> str:
    """A query atual sem estas chaves, pronta para virar link."""
    query = request.GET.copy()
    for chave in (*chaves, "pagina"):
        query.pop(chave, None)
    return query.urlencode()


def _faixa(request, de, ate, filtro) -> dict:
    query = request.GET.copy()
    for chave, valor in (("de", de), ("ate", ate)):
        query.pop(chave, None)
        if valor is not None:
            query[chave] = valor
    query.pop("pagina", None)
    rotulo = f"R$ {de} a {ate}" if de and ate else ""
    return {
        "rotulo": rotulo or (f"Até R$ {ate}" if ate else f"Mais de R$ {de}"),
        "url": f"?{query.urlencode()}",
        "ativa": (filtro["de"], filtro["ate"]) == (de, ate),
    }


def _aplicados(request, filtro) -> list[dict]:
    """O que está filtrando agora, cada um com o link que o tira."""
    de, ate = filtro["de"], filtro["ate"]
    rotulos = []
    if filtro["q"]:
        rotulos.append((f"“{filtro['q']}”", ("q",)))
    if filtro["loja"]:
        rotulos.append((feed.LOJAS[filtro["loja"]], ("loja",)))
    if de is not None or ate is not None:
        texto = f"R$ {de:.0f} a {ate:.0f}" if de is not None and ate is not None else ""
        texto = texto or (f"Até R$ {ate:.0f}" if de is None else f"Mais de R$ {de:.0f}")
        rotulos.append((texto, ("de", "ate")))
    if filtro["cupom"]:
        rotulos.append(("Com cupom", ("cupom",)))
    if filtro["medidas"]:
        rotulos.append(("Medidas por nós", ("medidas",)))
    return [
        {"rotulo": rotulo, "url": f"?{_sem(request, *chaves)}"}
        for rotulo, chaves in rotulos
    ]


def _absoluta(request, url: str | None) -> str | None:
    """Deixa a URL pronta para meta tag: absoluta, com esquema e domínio.

    `build_absolute_uri` devolve inalterado o que já é absoluto, então serve
    tanto para o CDN da loja quanto para arquivo nosso.
    """
    return request.build_absolute_uri(url) if url else None


def oferta(request, external_id: str):
    """Uma oferta: preço, cupom, como ela foi no grupo e a curva de preço."""
    produto = _seguro(lambda: _produto_por_external_id(external_id), None)
    if produto is None:
        raise Http404("Oferta não encontrada")

    itens = _itens()
    # O mais novo entre os do produto, venha ele de que fonte vier.
    post = _seguro(
        lambda: Post.objects.enviados().filter(product_id=produto.id).first(), None
    )
    item = next((i for i in itens if i.external_id == external_id), None)
    if item is None and post is not None and post.price > 0:
        item = feed.item_do_post(post, produto)

    ficha = _ficha(produto, item.preco if item else None)
    titulo = feed.titulo_limpo(produto.title)
    foto = item.foto if item else endereco(produto.image_url)
    assunto = tema_por_slug(item.cor) if item else None
    aqui = request.build_absolute_uri(reverse("vitrine:oferta", args=[external_id]))
    return render(
        request,
        "vitrine/oferta.html",
        {
            "produto": produto,
            "titulo": titulo,
            "foto": foto,
            "item": item,
            "ficha": ficha,
            "no_grupo": como_foi_no_grupo(post.copy) if post else "",
            # Preço de demonstração não foi coletado: a página diz isso e não
            # julga nada.
            "demonstracao": produto.source == FONTE_DEMO,
            "tema": assunto,
            "grupo_do_tema": Grupo.do_tema(assunto) if assunto else None,
            "grupo_aberto": Grupo.aberto(),
            "parecidas": [
                i
                for i in itens
                if item
                and i.cor == item.cor
                and i.external_id != external_id
                and i.foto
            ][:4],
            "compartilhar": _texto_para_compartilhar(titulo, item, aqui),
            "endereco_da_pagina": aqui,
            "dados_estruturados": _dados_estruturados(
                request, titulo, foto, item, aqui
            ),
            "og_imagem": _absoluta(request, foto),
        },
    )


def _texto_para_compartilhar(titulo: str, item, endereco_da_pagina: str) -> str:
    preco = f" por R$ {number_format(item.preco, 2)}" if item else ""
    return f"{titulo}{preco}\n{endereco_da_pagina}"


def _dados_estruturados(request, titulo, foto, item, aqui) -> str:
    """JSON-LD de "product snippet": página que mostra a oferta e não vende.

    `<` vira escape para um título com `</script>` não fechar a tag. O bloco é
    dado, e não script, então a CSP sem inline não o bloqueia.
    """
    if item is None:
        return ""
    dados = {
        "@context": "https://schema.org",
        "@type": "Product",
        "name": titulo,
        "url": aqui,
        "offers": {
            "@type": "Offer",
            "price": f"{item.preco:.2f}",
            "priceCurrency": "BRL",
            "url": aqui,
            "seller": {"@type": "Organization", "name": item.nome_da_loja},
        },
    }
    if foto:
        dados["image"] = _absoluta(request, foto)
    return mark_safe(  # noqa: S308 - o único caractere perigoso sai escapado
        json.dumps(dados, ensure_ascii=False).replace("<", "\\u003c")
    )


def preco(request):
    """Consulta: a pessoa cola um link ou digita um nome e vê o histórico."""
    texto = (request.GET.get("q") or "").strip()[:500]
    achados = _seguro(lambda: consulta.achar(texto), []) if texto else []
    fichas = [_ficha(produto) for produto in achados]
    # Primeiro quem tem curva para mostrar, e entre esses o preço mais recente.
    fichas.sort(key=lambda ficha: (ficha["curva"] is None, ficha.get("velho", True)))
    return render(
        request,
        "vitrine/preco.html",
        {
            "q": texto,
            "fichas": [ficha for ficha in fichas if ficha["dias"]],
            "cheio": len(achados) == consulta.LIMITE,
            "era_link": consulta.parece_link(texto),
            "exemplo": None if texto else _exemplo(),
            "numeros": _numeros(),
            "grupo_aberto": Grupo.aberto(),
        },
    )


def ir(request, external_id: str):
    """Leva à loja pelo nosso link de afiliado e conta a saída.

    `products.url` é o endereço limpo do anúncio. Era ele que ficava no botão
    "Ver na loja", então nenhuma compra vinda do site rendia comissão. O link
    certo está no texto do post; depois dele vale o que o bot guardou, e o da
    Amazon dá para montar com o nosso código.
    """
    produto = _seguro(lambda: _produto_por_external_id(external_id), None)
    if produto is None:
        raise Http404("Oferta não encontrada")
    nosso = _link_nosso(produto)
    destino = nosso or produto.url
    # O endereço vem do banco do bot, mas um `javascript:` ali viraria XSS.
    if not destino.startswith(("http://", "https://")):
        raise Http404("Oferta sem endereço")
    origem = request.GET.get("de", "")
    try:
        Saida.objects.create(
            external_id=external_id[:40],
            loja=feed.loja_de(produto.source),
            origem=origem if origem in {chave for chave, _ in Clique.ORIGENS} else "",
            com_afiliado=nosso is not None,
        )
    except DatabaseError:
        pass  # a contagem não pode impedir a compra que ela conta
    return redirect(destino)


def _link_nosso(produto) -> str | None:
    post = _seguro(
        lambda: Post.objects.enviados().filter(product_id=produto.id).first(), None
    )
    if post is not None and (link := link_de_afiliado(post.copy)):
        return link
    guardado = _seguro(
        lambda: LinkAfiliado.objects.filter(product_id=produto.id).first(), None
    )
    if guardado is not None:
        return guardado.url
    tag = settings.AMAZON_PARTNER_TAG
    if produto.source == "amazon" and tag:
        return f"https://www.amazon.com.br/dp/{produto.external_id}?tag={tag}"
    return None


# Um ano: o nome do arquivo é o id da mensagem, e a foto dela nunca muda.
FOTO_CACHE = "public, max-age=31536000, immutable"


def foto(request, nome: str):
    caminho = fotos.leve(nome)
    if caminho is None:
        raise Http404("Foto não encontrada")
    return FileResponse(
        caminho.open("rb"),
        content_type="image/webp",
        headers={"Cache-Control": FOTO_CACHE},
    )


def privacidade(request):
    return render(request, "vitrine/privacidade.html", {"grupo_aberto": Grupo.aberto()})


def manifesto(request):
    """O que o celular usa para instalar o site na tela de início."""
    return JsonResponse(
        {
            "name": "Comunidade do Desconto",
            "short_name": "Desconto",
            "description": "Ofertas do Mercado Livre e da Amazon por assunto.",
            "lang": "pt-BR",
            "start_url": reverse("vitrine:ofertas"),
            "scope": "/",
            "display": "standalone",
            "background_color": "#08090c",
            "theme_color": "#08090c",
            "icons": [
                {
                    "src": url_estatica(f"vitrine/img/icone-{lado}.png"),
                    "sizes": f"{lado}x{lado}",
                    "type": "image/png",
                    "purpose": "any maskable",
                }
                for lado in (192, 512)
            ],
        },
        content_type="application/manifest+json",
    )


def _data(iso: str) -> date | None:
    try:
        return date.fromisoformat(iso)
    except (TypeError, ValueError):
        return None


@require_POST
def inscrever(request):
    """Captura de e-mail — o que salva a visita quando todo grupo está lotado.

    Três camadas contra robô, em ordem de custo: o campo-isca do formulário
    (custa nada e pega a maioria), o limite por IP aqui, e o `unique` do
    e-mail no banco. Nenhuma delas cobra nada de quem é gente.
    """
    if _excedeu_limite(request):
        # Mensagem de gente, não de sistema: quem cai aqui por acidente
        # (clique duplo, aba duplicada) precisa entender o que fazer.
        messages.error(request, "Muitas tentativas. Espere um minuto e tente de novo.")
        return redirect("vitrine:home")

    form = InscricaoForm(request.POST)
    if form.is_valid():
        form.save()
        messages.success(request, "Pronto. Você recebe o convite assim que abrir vaga.")
    else:
        messages.error(request, "E-mail inválido ou já cadastrado.")
    return redirect("vitrine:home")


# Envios permitidos por IP dentro da janela. Cinco é folgado para uma pessoa
# (errar o e-mail duas vezes é normal) e apertado para quem varre formulário.
LIMITE_ENVIOS = 5
JANELA_LIMITE_SEGUNDOS = 300


def _excedeu_limite(request) -> bool:
    """Conta envios por IP numa janela curta.

    O contador vive no cache, que é em arquivo e compartilhado entre os
    workers do gunicorn (ver CACHES no settings). Antes era LocMemCache, e o
    limite efetivo era N × LIMITE_ENVIOS com N imprevisível: cada worker
    contava o seu. Agora LIMITE_ENVIOS é o que está escrito.

    O IP não é gravado em lugar nenhum: ele só compõe a chave do contador, que
    expira junto com a janela.
    """
    ip = _ip_do_visitante(request)
    if not ip:
        return False
    chave = f"vitrine:inscricao:{ip}"
    try:
        enviados = cache.get_or_set(chave, 0, JANELA_LIMITE_SEGUNDOS)
        cache.set(chave, (enviados or 0) + 1, JANELA_LIMITE_SEGUNDOS)
    except Exception:  # noqa: BLE001 - cache indisponível não pode barrar cadastro
        return False
    return (enviados or 0) >= LIMITE_ENVIOS


def _ip_do_visitante(request) -> str:
    """IP de quem pediu, respeitando o proxy da frente.

    Atrás do Caddy o `REMOTE_ADDR` é o próprio container, igual para todos —
    limitar por ele barraria o site inteiro quando um único robô batesse. O
    primeiro endereço do `X-Forwarded-For` é o cliente.
    """
    encaminhado = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if encaminhado:
        return encaminhado.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def entrar(request):
    """Redireciona para o convite do grupo, registrando o clique.

    Existe para responder "quantas pessoas o site levou para o grupo?" — que
    era uma pergunta sem resposta enquanto o botão apontava direto para o
    `chat.whatsapp.com`. De quebra, o convite passa a ter um lugar só: trocar
    o link do grupo é editar o cadastro, não caçar `href` em cinco templates.

    Sem grupo com vaga, manda para a captura de e-mail em vez de dar erro:
    quem clicou já demonstrou interesse, e é a hora de pedir o contato.
    """
    tema = tema_por_slug(request.GET.get("grupo", ""))
    # Assunto sem convite cadastrado, ou lotado, cai no Geral.
    grupo = (Grupo.do_tema(tema) if tema else None) or Grupo.aberto()
    origem = request.GET.get("de", "")
    validas = {chave for chave, _ in Clique.ORIGENS}
    try:
        Clique.objects.create(
            grupo=grupo,
            origem=origem if origem in validas else "desconhecida",
        )
    except DatabaseError:
        # Medição não pode impedir a conversão que ela mede.
        pass

    if grupo is None:
        return redirect(reverse("vitrine:home") + "#vaga")
    return redirect(grupo.convite)


def saude(request):
    """Endpoint de monitoração: diz se o banco do bot está acessível."""
    numeros = _numeros()
    return JsonResponse(
        {
            "ok": True,
            "banco_do_bot": numeros["produtos"] > 0 or numeros["observacoes"] > 0,
            **numeros,
        }
    )


def robots(request):
    """robots.txt servido pelo Django, não por arquivo estático.

    Assim ele aponta para o sitemap no domínio de quem pediu — o mesmo código
    roda em localhost, no IP do servidor e no domínio final, sem três versões
    do arquivo.

    `/entrar/` fica fora do índice de propósito: é um redirecionamento para o
    WhatsApp, não conteúdo, e cada visita de robô ali viraria um clique falso
    na medição.
    """
    linhas = [
        "User-agent: *",
        "Allow: /",
        "Disallow: /admin/",
        "Disallow: /entrar/",
        "Disallow: /ir/",
        "Disallow: /inscrever/",
        "Disallow: /saude/",
        "",
        f"Sitemap: {request.build_absolute_uri(reverse('vitrine:sitemap'))}",
        "",
    ]
    return HttpResponse("\n".join(linhas), content_type="text/plain; charset=utf-8")


# Quantas páginas de oferta entram no sitemap. O buscador não precisa da
# história inteira, e um sitemap de milhares de URLs de produto que a loja pode
# ter tirado do ar gasta o rastreamento no lugar errado.
SITEMAP_LIMITE = 200


def sitemap(request):
    """Sitemap XML: a home e as páginas de oferta que têm curva.

    Escrito à mão em vez de `django.contrib.sitemaps` porque a fonte aqui é o
    banco do bot, somente leitura e sem `LastModified` confiável por linha — o
    framework pediria um model gerenciado e um `sites` instalado para entregar
    o mesmo XML de duas dezenas de linhas.
    """
    urls = [(request.build_absolute_uri(reverse("vitrine:home")), "1.0", None)]
    fixas = [reverse("vitrine:ofertas"), reverse("vitrine:preco")]
    fixas += [reverse("vitrine:tema", args=[t.slug]) for t in temas() if not t.geral]
    urls += [(request.build_absolute_uri(caminho), "0.8", None) for caminho in fixas]
    for item in _itens()[:SITEMAP_LIMITE]:
        caminho = reverse("vitrine:oferta", args=[item.external_id])
        dia = item.quando.date().isoformat()
        urls.append((request.build_absolute_uri(caminho), "0.7", dia))

    partes = ['<?xml version="1.0" encoding="UTF-8"?>']
    partes.append('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">')
    for pagina, prioridade, modificado in urls:
        partes.append("  <url>")
        partes.append(f"    <loc>{escape(pagina)}</loc>")
        if modificado:
            partes.append(f"    <lastmod>{modificado}</lastmod>")
        partes.append(f"    <priority>{prioridade}</priority>")
        partes.append("  </url>")
    partes.append("</urlset>")
    return HttpResponse("\n".join(partes), content_type="application/xml")


@staff_member_required
def amazon_add(request):
    """Tela do admin para enfileirar uma oferta da Amazon escolhida à mão.

    Existe porque a Creators API ainda não liberou e o dono vê as ofertas no
    celular. Sem isto, enfileirar exigiria SSH e uma linha de comando.

    A view NÃO escreve no banco do bot: ela chama o `POST /amazon-add` da API,
    que é quem grava. O roteador em `comunidade/routers.py` proíbe essa escrita
    de propósito — um `.save()` acidental corromperia o histórico de preço — e
    a regra não abre exceção para o backoffice.
    """
    formulario = OfertaAmazonForm(request.POST or None)
    resultado = None

    if request.method == "POST" and formulario.is_valid():
        dados = formulario.cleaned_data
        try:
            resposta = httpx.post(
                f"{settings.BOT_API_URL.rstrip('/')}/amazon-add",
                json={
                    "produto": dados["produto"],
                    "titulo": dados["titulo"],
                    "preco": float(dados["preco"]),
                    "de": float(dados["de"]),
                    "imagem": dados["imagem"] or None,
                    "sem_ia": dados["sem_ia"],
                },
                headers={"X-API-Key": settings.BOT_API_SECRET},
                # Generoso porque o Gemini escreve o texto durante a chamada, e
                # ele leva uns 40s por oferta.
                timeout=90.0,
            )
        except httpx.HTTPError as exc:
            messages.error(request, f"Não consegui falar com o bot: {exc}")
        else:
            if resposta.status_code == 201:
                resultado = resposta.json()
                messages.success(
                    request,
                    f"Post {resultado['post_id']} na fila: {resultado['asin']} "
                    f"(-{resultado['desconto_pct']}%). Sai no próximo gotejamento.",
                )
                formulario = OfertaAmazonForm()
            else:
                # O 422 traz a mensagem do `promo.manual`, que é escrita para
                # quem digitou. Os outros não trazem nada de útil.
                detalhe = ""
                try:
                    detalhe = resposta.json().get("detail", "")
                except ValueError:
                    detalhe = resposta.text[:200]
                messages.error(
                    request, f"O bot recusou ({resposta.status_code}): {detalhe}"
                )

    return render(
        request,
        "vitrine/amazon_add.html",
        {"formulario": formulario, "resultado": resultado, "title": "Oferta da Amazon"},
    )
