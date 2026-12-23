"""Espelha a publicacao de um grupo-fonte em um grupo nosso.

Pedido do dono em 26/11/2026, sobre o "Radar do Bagg" e o grupo de Esportes:
"a mesma publicacao, mesma foto, mesmo texto, nao precisa nem mandar nada pro
Gemini, quero tudo igual, so o meu link correto".

E o oposto de `sources/grupo_wa`, que so aproveita a pista. Aqui nao ha
pontuacao, cooldown nem copywriter: o texto e a foto sao os deles, e a unica
mudanca e cada link de loja virar o nosso.

Mensagem com qualquer link que nao vira link nosso (outra loja, convite de
grupo, anuncio recusado pelo programa) NAO sai: com o link deles a comissao
seria deles. Mensagem sem link nenhum tambem nao sai. As duas ficam no log.

Um espelho pode declarar o encurtador do grupo (`encurtadores`), cuja pagina
guarda o endereco da loja e a foto da previa, e o convite deles
(`convite_deles`), que vira o nosso. Foi o que o "Beleza da Luh" pediu em
29/11/2026. `convite` poe o nosso no fim do texto de quem nao tem convite, e
`geral_por_hora` manda uma copia da publicacao tambem ao Geral, com cota.

`"destino": "tema"` no lugar do grupo fixo faz a publicacao ir a todo grupo nosso
cujos temas casam com o TITULO do produto (as mesmas regras de
`GrupoDestino.aceita`), mais a copia no Geral dentro da cota. Quem nenhum tema
aceita vai so ao Geral. Neste modo vale a lista `exclude` do watchlist, com a
mesma saida de sempre (`e_barrada`); no destino fixo ela nao vale.

Em todo post que o espelho cria vale a regra das 2 horas (pedido do dono em
22/12/2026): o mesmo produto nao entra na fila de um grupo que o recebeu, ou o
espera, nas ultimas 2 horas. O preco nao conta. Publicacao que fica sem nenhum
destino e anotada como "sem destino" e nao volta.

`ensaiar` (`promo espelho-ensaio`) mostra onde cada mensagem recente iria, pelo
mesmo caminho de `espelhar`, mas sobre uma copia do banco em memoria: nada e
gravado, o painel de links nao e consultado e nenhuma foto e baixada.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

import httpx

from .config import (
    ROOT,
    EvolutionConfig,
    MercadoLivreConfig,
    MissingConfig,
    amazon_partner_tag,
    db_path,
    group_invite_url,
    post_max_age_minutes,
)
from .copywriter import com_convite
from .db import (
    ORIGEM_TEMA,
    PRIORIDADE_ESPELHO,
    affiliate_blocked,
    affiliate_link,
    aplicar_schema,
    connect,
    create_post,
    get_meta,
    precos_de_hoje,
    repetido_hoje,
    repetido_nas_ultimas_horas,
    set_meta,
)
from .models import Offer
from .pipeline import (
    GrupoDestino,
    e_barrada,
    em_horario_silencioso,
    load_exclude,
    load_grupos,
    load_priority,
)
from .sources.affiliate import resolve_affiliate_link
from .sources.amazon_grupo import (
    DINHEIRO,
    _para_float,
    _precos_da_mensagem,
    asin_do_link,
)
from .sources.amazon_link import (
    PRODUTO,
    foto_existe,
    imagem_do_asin,
    link_de_afiliado,
)
from .sources.grupo_wa import (
    Pista,
    _texto_da_mensagem,
    baixar_foto,
    ler_mensagens,
    produto_do_link,
    tem_foto,
)
from .sources.ml_bloqueio import Disjuntor, MLSuspenso
from .sources.ml_linkbuilder import LinkBuilder

log = logging.getLogger("promo")

T = TypeVar("T")

# Todo endereco do texto, com ou sem `https://`: o que escapasse daqui sairia no
# nosso grupo com o codigo de afiliado deles.
LINK = re.compile(
    r"(?:https?://|www\.|(?<![\w.@/-])(?:[\w-]+\.)+(?:com|br|la|to|co|me|ly|in|"
    r"amazon|net|app|shop|store|link)(?=/))[^\s<>]*",
    re.I,
)
# Pontuacao e marcacao do WhatsApp que grudam no fim do link.
SOBRA = ".,;:!?)]}\"'*_~`"

# Quanto tempo um link ja resolvido vale: o mesmo link chega em muitas mensagens
# e a pagina do ML /social/ e o unico caminho que ainda responde.
CACHE_HORAS = 24.0
# Trocavel no teste, para o prazo nao depender do relogio de verdade.
_relogio = time.monotonic
# Espera antes de cada pagina /social/ baixada de verdade, e a troca no teste.
PAUSA_ENTRE_PAGINAS = 0.8
_dormir = time.sleep


class _DisjuntorPorLink(Disjuntor):
    """Conta cada link uma vez, ate uma pagina abrir.

    Um link morto e pedido de novo a cada leitura, e os links bons ja guardados
    nao chamam `aceito`: sozinho ele chegaria ao limite e pararia o espelho.
    """

    def _liberar(self) -> None:  # chamado por `zerar` e por `aceito`
        super()._liberar()
        self._contados: set[str] = set()

    def recusado_em(self, url: str) -> None:
        if url not in self._contados:
            self._contados.add(url)
            self.recusado()


# Paginas /social/ que nao abrem: com muitos links seguidos, o espelho para de pedir.
PAGINAS_SOCIAIS = _DisjuntorPorLink("pagina /social/ pedida pelo espelho nao abriu")

# Marcas invisiveis que alguns grupos poem no meio do texto. Saem so da leitura
# do preco e do nome; o texto publicado continua como veio.
INVISIVEIS = re.compile("[\u200b-\u200f\u2060-\u2064\ufeff]")
# O preco anunciado e o que vem depois do "por": valor de cupom, compra minima e
# teto de desconto aparecem na mesma mensagem. Com "R$" vale qualquer valor; sem
# "R$" (Economi-Z escreve "*POR 19,90*") so vale com centavos, para "Leve 3 por 2
# unidades" nao virar preco de R$ 2. Nos dois regex, o grupo 1 e o valor com "R$"
# e o grupo 2 o valor sem "R$".
NUMERO = r"(?:\d{1,3}(?:\.\d{3})+|\d+)"
ANUNCIADO_SEM_CIFRAO = r"(" + NUMERO + r",\d{2})(?!\d)"
PRECO_ANUNCIADO = re.compile(
    r"\bpor\b(?:\W|apenas|somente|s[oó]\b){0,12}"
    r"(?:" + DINHEIRO.pattern + "|" + ANUNCIADO_SEM_CIFRAO + ")",
    re.I,
)
# O riscado vem depois do "de". Sem "R$" ("~DE 39~", "De: 179") vale inteiro ou com
# centavos, desde que nada de texto venha colado depois: "Kit de 12 Meias", "de
# 500ml" e "Desconto de 15%" nao sao preco riscado. Sem "R$" tambem so vale na
# linha do preco anunciado: "Resma de 500" no titulo e quantidade.
RISCADO_SEM_CIFRAO = r"(" + NUMERO + r"(?:,\d{2})?)(?![,.]?\d)(?!\s*[\w%])"
PRECO_RISCADO = re.compile(
    r"\bde\b\W{0,6}(?:" + DINHEIRO.pattern + "|" + RISCADO_SEM_CIFRAO + ")", re.I
)
# Logo depois do valor: parcela ou desconto, e nao o preco.
PARCELA_DEPOIS = re.compile(r"^\W*(?:em\s+)?\d{1,2}\s*x\b", re.I)
DESCONTO_DEPOIS = re.compile(r"^\W*off\b", re.I)
CUPOM_OU_PARCELA = re.compile(r"cupo(?:m|ns)|\boff\b|desconto|\b\d{1,2}\s*x\b", re.I)
# A pagina do encurtador: o botao "Ir para a oferta", o nome e a foto da previa.
DESTINO_DA_PAGINA = re.compile(r'<a\s[^>]*?href="(https?://[^"]+)"', re.I)
FOTO_DA_PAGINA = re.compile(
    r'<meta\s+property="og:image"\s+content="(https://[^"]+)"', re.I
)
NOME_DA_PAGINA = re.compile(
    r'<meta\s+property="og:title"\s+content="([^"]+)"', re.I
)
# O que diz O QUE abrir numa pagina da Amazon. O resto da query e rastreio e
# comissao de quem publicou.
PARAMETROS_DE_PAGINA = ("k", "i", "rh", "node", "srs", "me", "promotionId")

# Endereco de um anuncio ou de um produto de catalogo do ML, com o ID no caminho.
PRODUTO_DO_ML = re.compile(
    r"^https://(?:produto\.mercadolivre\.com\.br/MLB-?(\d{6,})"
    r"|www\.mercadolivre\.com\.br/(?:[^?#]*/)?p/MLB(\d{6,}))",
    re.I,
)

# A copia no Geral entra como um repasse comum: passa pelo teto, pelo intervalo e
# pela regra de repeticao do Geral, ao contrario do post do espelho.
PRIORIDADE_NO_GERAL = 1
# O que `destino` diz no lugar do JID quando o grupo nosso e escolhido pelo tema.
DESTINO_POR_TEMA = "tema"
# Comeco do ID das paginas da Amazon que nao sao um produto (cupons, selecoes).
PREFIXO_DE_PAGINA = "pagina-"
# No ensaio o painel de links nao e consultado: o produto sem link nosso ja
# registrado sai com este, e a foto do grupo nao e baixada.
LINK_DO_ENSAIO = "https://meli.la/ENSAIO"
FOTO_DO_ENSAIO = "(foto do grupo)"

DOMINIOS_ML = ("meli.la", "mercadolivre.com.br", "mercadolivre.com")
DOMINIOS_AMAZON = ("amazon.com.br", "amzn.to", "a.co", "link.amazon", "amzlinks.in")


# chave -> (quando foi guardado, valor). Vive no processo: o deploy zera.
_LINKS: dict[str, tuple[float, Any]] = {}


def esquecer_links() -> None:
    _LINKS.clear()


# A copia do banco em memoria enquanto `ensaiar` roda; fora dele, None. O ensaio
# e do processo da CLI, e nao de quem chama: o daemon nunca o ativa.
_CLONE: sqlite3.Connection | None = None


@contextmanager
def _conectar() -> Iterator[sqlite3.Connection]:
    """O banco do bot, ou a copia dele quando um ensaio esta rodando."""
    if _CLONE is None:
        with connect() as conn:
            yield conn
    else:
        yield _CLONE


def _lembrado(chave: str, calcular: Callable[[], T]) -> T:
    """O valor guardado ha menos de `CACHE_HORAS`; senao `calcular()`.

    So guarda o que voltou sem excecao: falha passageira tenta de novo na
    proxima leitura, e recusa (`_Nunca`) tambem nao fica guardada.
    """
    agora = _relogio()
    guardado = _LINKS.get(chave)
    if guardado and agora - guardado[0] < CACHE_HORAS * 3600:
        return guardado[1]
    valor = calcular()
    _LINKS[chave] = (agora, valor)
    return valor


class _Depois(Exception):
    """Falha passageira: a mensagem tenta de novo na proxima leitura."""


class _Suspenso(_Depois):
    """A pagina nem foi pedida: o disjuntor ja avisou no log."""


class _Nunca(Exception):
    """Esta mensagem nao tem como sair com link nosso."""


def load_espelhos(path: Path | None = None) -> list[dict]:
    """Os pares grupo-fonte -> grupo nosso, de `grupos_espelho` no watchlist."""
    path = path or ROOT / "watchlist.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return [
        g
        for g in (data.get("grupos_espelho") or [])
        # Destino vazio significaria o Geral; aqui seria engano de configuracao.
        if (g.get("jid") or "").strip() and (g.get("destino") or "").strip()
    ]


def _config_da_evolution() -> EvolutionConfig:
    return EvolutionConfig.load()


def _link_builder() -> LinkBuilder | None:
    try:
        config = MercadoLivreConfig.load()
    except MissingConfig:
        return None
    if not (config.affiliate_cookie and config.affiliate_tag):
        return None
    return LinkBuilder(config.affiliate_cookie, config.affiliate_tag)


def _e_de(host: str, dominios: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith("." + d) for d in dominios)


def _registrar_produto(offer: Offer) -> None:
    """So a linha do produto: link de afiliado e post apontam para ela.

    Sem `record_offer` de proposito: o preco daqui e o que outro grupo
    escreveu, e nao pode entrar no historico que mede desconto.
    """
    visto = datetime.now(timezone.utc).isoformat()
    with _conectar() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO products (id, source, external_id, title, url,
                image_url, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                offer.product_id,
                offer.source,
                offer.external_id,
                offer.title,
                offer.url,
                offer.image_url,
                visto,
                visto,
            ),
        )


def _foto_do_produto(offer: Offer) -> str:
    """A foto do catalogo, para a mensagem que chegou sem foto nenhuma.

    Medido em 23/12/2026: Economizei, Clube do Homem e Economi-Z mandam so
    texto, e 66 posts sairam sem imagem na primeira hora do repasse por tema.
    Vale a foto da pagina do produto, depois a que o banco guardou de outra
    coleta, e por ultimo a da Amazon por ASIN quando ela existe de verdade. O
    ensaio nao consulta a Amazon. "" quando nada disso tem foto.
    """
    if offer.image_url:
        return offer.image_url
    with _conectar() as conn:
        linha = conn.execute(
            "SELECT image_url FROM products WHERE id = ?", (offer.product_id,)
        ).fetchone()
    if linha and linha[0]:
        return linha[0]
    if offer.source == "amazon" and _CLONE is None and foto_existe(offer.external_id):
        return imagem_do_asin(offer.external_id)
    return ""


def _completa(url: str) -> str:
    return url if url.lower().startswith("http") else f"https://{url}"


def _host(url: str) -> str:
    return (urlsplit(_completa(url)).hostname or "").lower()


def _sem_www(url: str) -> str:
    partes = urlsplit(_completa(url))
    host = (partes.hostname or "").lower().removeprefix("www.")
    return host + partes.path.rstrip("/")


def _da_pagina(padrao: re.Pattern, pagina: str) -> str:
    achado = padrao.search(pagina)
    return html.unescape(achado.group(1)).strip() if achado else ""


def _abrir_encurtador(url: str, proprios: list[str]) -> tuple[str, str, str]:
    """(endereco da loja, foto da previa, nome) por tras do encurtador deles.

    So pede paginas do proprio encurtador: a loja nao e visitada aqui. A foto
    tambem so vale se for dele e por https, porque quem a busca depois somos nos.
    """
    atual = _completa(url)
    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as cliente:
            for _ in range(4):
                resposta = cliente.get(atual)
                salto = resposta.headers.get("location")
                if resposta.is_redirect and salto:
                    atual = urljoin(atual, salto)
                    if not _e_de(_host(atual), tuple(proprios)):
                        return atual, "", ""
                    continue
                resposta.raise_for_status()
                foto = _da_pagina(FOTO_DA_PAGINA, resposta.text)
                if foto and not _e_de(_host(foto), tuple(proprios)):
                    foto = ""
                for achado in DESTINO_DA_PAGINA.finditer(resposta.text):
                    destino = html.unescape(achado.group(1))
                    if not _e_de(_host(destino), tuple(proprios)):
                        nome = _da_pagina(NOME_DA_PAGINA, resposta.text)
                        return destino, foto, nome
                break
    except httpx.HTTPError as exc:
        raise _Depois(f"nao abri {url}: {exc}") from exc
    raise _Depois(f"pagina sem destino: {url}")


def _pagina_da_amazon(url: str, tag: str, titulo: str) -> tuple[Offer, str]:
    """Pagina da Amazon que nao e de um produto (cupons, selecao), com a nossa tag."""
    partes = urlsplit(url)
    ficam = [(k, v) for k, v in parse_qsl(partes.query) if k in PARAMETROS_DE_PAGINA]
    limpa = urlunsplit(
        ("https", "www.amazon.com.br", partes.path or "/", urlencode(ficam), "")
    )
    nosso = urlunsplit(
        (
            "https",
            "www.amazon.com.br",
            partes.path or "/",
            urlencode([*ficam, ("tag", tag)]),
            "",
        )
    )
    chave = PREFIXO_DE_PAGINA + hashlib.sha1(limpa.encode()).hexdigest()[:12]
    offer = Offer("amazon", chave, titulo, 0.0, limpa)
    _registrar_produto(offer)
    return offer, nosso


def _link_guardado(offer: Offer) -> str | None:
    with _conectar() as conn:
        return affiliate_link(conn, offer.product_id)


def _link_do_ml(builder, offer: Offer, url: str) -> str:
    _registrar_produto(offer)
    # No ensaio so vale o que o banco ja sabe: `resolve_affiliate_link` abriria o
    # banco de verdade, e com um builder iria ao painel.
    if _CLONE is None:
        link = resolve_affiliate_link(builder, offer)
    else:
        link = _link_guardado(offer)
    if link:
        return link
    with _conectar() as conn:
        motivo = affiliate_blocked(conn, offer.product_id)
    if motivo:
        raise _Nunca(f"{url} fora do programa de afiliados: {motivo}")
    if _CLONE is not None:
        return LINK_DO_ENSAIO
    raise _Depois(f"sem link de afiliado para {url}")


def _pagina_do_ml(url: str) -> Pista:
    """A pagina do produto, pedida uma vez: guardada a parte do link que sai dela.

    Assim uma falha do Link Builder nao baixa a pagina de novo a cada leitura.
    Pagina que nao abriu nao fica guardada, e conta para o disjuntor.
    """

    def baixar() -> Pista:
        try:
            PAGINAS_SOCIAIS.pedir(url)
        except MLSuspenso as exc:
            raise _Suspenso(str(exc)) from exc
        _dormir(PAUSA_ENTRE_PAGINAS)
        pista = produto_do_link(url)
        if pista is None:
            PAGINAS_SOCIAIS.recusado_em(url)
            raise _Depois(f"nao achei o produto de {url}")
        PAGINAS_SOCIAIS.aceito(url)
        return pista

    return _lembrado(f"pagina:{url}", baixar)


def _nosso_link(
    url: str, builder, titulo: str, do_encurtador: bool = False
) -> tuple[Offer, str]:
    """(produto por tras do link, o nosso link para ele).

    `do_encurtador` marca o endereco tirado da pagina do encurtador deles: ele
    ja e o destino final, entao o que nao for produto nao muda numa nova
    tentativa.
    """
    completa = _completa(url)
    host = _host(url)

    if _e_de(host, DOMINIOS_AMAZON):
        tag = amazon_partner_tag()
        if not tag:
            raise _Nunca(f"sem tag da Amazon para {url}")
        asin = asin_do_link(completa)
        if not asin:
            if do_encurtador and _e_de(host, ("amazon.com.br",)):
                return _pagina_da_amazon(completa, tag, titulo)
            raise _Depois(f"link da Amazon sem produto: {url}")
        offer = Offer("amazon", asin, titulo, 0.0, PRODUTO.format(asin=asin))
        _registrar_produto(offer)
        return offer, link_de_afiliado(asin, tag)

    if _e_de(host, DOMINIOS_ML):
        direto = do_encurtador and PRODUTO_DO_ML.match(completa)
        if direto:
            # O ID ja esta no endereco: nao ha por que pedir a pagina, que o ML
            # nem entrega ao servidor.
            limpo = completa.split("?")[0].split("#")[0]
            numero = direto.group(1) or direto.group(2)
            offer = Offer("mercadolivre", f"MLB{numero}", titulo, 0.0, limpo)
            return offer, _link_do_ml(builder, offer, url)

        pista = _pagina_do_ml(completa)
        if not pista.url:
            # Pagina aberta mas sem o cartao de um produto: e selecao ou cupom,
            # e o produto em destaque nela nao e o que a mensagem anuncia.
            if do_encurtador:
                raise _Nunca(f"pagina do Mercado Livre sem produto: {url}")
            raise _Depois(f"nao achei o produto de {url}")
        offer = Offer(
            source="mercadolivre",
            external_id=pista.external_id,
            title=pista.titulo or titulo,
            price=pista.preco,
            url=pista.url,
            image_url=pista.imagem or None,
        )
        return offer, _link_do_ml(builder, offer, url)

    raise _Nunca(f"loja sem afiliado nosso: {url}")


def titulo_da_mensagem(texto: str, linha: int = 1) -> str:
    """O nome do produto na `linha`-esima linha nao vazia (1 e a primeira).

    Quando faltam linhas vale a primeira. Sai sem link, sem a marcacao do
    WhatsApp (`*_~`) e sem o enfeite que abre a linha (emoji, travessao).
    """
    linhas = [p.strip() for p in INVISIVEIS.sub("", texto).split("\n") if p.strip()]
    if not linhas:
        return ""
    escolhida = linhas[linha - 1] if 0 < linha <= len(linhas) else linhas[0]
    nome = re.sub(r"[*_~]", "", LINK.sub("", escolhida))
    return re.sub(r"^[\W_]+", "", nome).strip()


def _trocar_links(
    texto: str, builder, grupo: dict | None = None
) -> tuple[str, Offer, str]:
    """(texto com os nossos links, produto principal, foto da previa deles)."""
    grupo = grupo or {}
    proprios = tuple(grupo.get("encurtadores") or ())
    convites = {_sem_www(c) for c in grupo.get("convite_deles") or ()}
    produtos: list[Offer] = []
    # Os que vieram do encurtador sao o anuncio da mensagem; link solto de loja
    # no meio do texto costuma ser selecao de apoio ("junte mais itens").
    anunciados: list[Offer] = []
    fotos: list[str] = []
    # Em geral a primeira linha e o nome do produto nos posts deles; alguns
    # grupos abrem com uma chamada e poem o produto na segunda.
    titulo = titulo_da_mensagem(texto, int(grupo.get("titulo_na_linha") or 1))

    def nosso_link(
        url: str, nome: str, do_encurtador: bool = False
    ) -> tuple[Offer, str]:
        return _lembrado(
            f"link:{int(do_encurtador)}:{url}",
            lambda: _nosso_link(url, builder, nome, do_encurtador),
        )

    def troca(achado: re.Match) -> str:
        url = achado.group(0).rstrip(SOBRA)
        sobra = achado.group(0)[len(url) :]
        if _sem_www(url) in convites:
            convite = group_invite_url()
            if not convite:
                raise _Nunca("sem convite nosso para o lugar do deles")
            return convite + sobra
        if proprios and _e_de(_host(url), proprios):
            destino, foto, nome = _lembrado(
                f"encurtador:{url}", lambda: _abrir_encurtador(url, list(proprios))
            )
            # O nome da pagina e o do produto; a primeira linha da mensagem
            # costuma ser a mesma chamada em produtos diferentes.
            offer, nosso = nosso_link(destino, nome or titulo, do_encurtador=True)
            anunciados.append(offer)
            if foto:
                fotos.append(foto)
        else:
            offer, nosso = nosso_link(url, titulo)
        produtos.append(offer)
        return nosso + sobra

    novo = LINK.sub(troca, texto)
    if not produtos:
        raise _Nunca("mensagem sem link de loja")
    if convites or grupo.get("convite"):
        novo = com_convite(novo)
    return novo, (anunciados or produtos)[0], fotos[0] if fotos else ""


def _valor_lido(achado: re.Match[str]) -> float:
    """O valor que PRECO_ANUNCIADO ou PRECO_RISCADO achou, com ou sem "R$"."""
    return _para_float(achado.group(1) or achado.group(2))


def _precos_anunciados(texto: str) -> tuple[float, float]:
    """(preco, riscado) da mensagem. (0, 0) quando nao ha um preco claro."""
    # Primeiro os valores com "R$": "Frete por 12,50" antes de "POR R$ 63" nao
    # e o preco. O decimal solto so vale quando nenhum "R$" serve.
    achados = sorted(PRECO_ANUNCIADO.finditer(texto), key=lambda a: a.group(1) is None)
    for achado in achados:
        depois = texto[achado.end() : achado.end() + 14]
        if DESCONTO_DEPOIS.match(depois):
            continue
        if PARCELA_DEPOIS.match(depois):
            return 0.0, 0.0
        preco = _valor_lido(achado)
        linha = texto.rfind("\n", 0, achado.start()) + 1
        riscados = [
            r
            for r in PRECO_RISCADO.finditer(texto[: achado.start()])
            if r.group(1) or r.start() >= linha
        ]
        antes = _valor_lido(riscados[-1]) if riscados else 0.0
        return preco, antes if antes > preco else 0.0
    if CUPOM_OU_PARCELA.search(texto):
        return 0.0, 0.0
    return _precos_da_mensagem(texto)


def _preco_do_post(texto: str, offer: Offer) -> tuple[float, float, float]:
    """(preco, riscado, desconto em %) do que a mensagem deles anuncia."""
    preco, antes = _precos_anunciados(INVISIVEIS.sub("", texto))
    preco = preco or offer.price
    desconto = (1 - preco / antes) * 100 if antes > preco > 0 else 0.0
    return preco, antes or preco, desconto


@dataclass(frozen=True)
class _Regras:
    """O que o watchlist diz sobre os nossos grupos, lido uma vez por leitura."""

    grupos: tuple[GrupoDestino, ...]
    barrados: tuple[str, ...]
    prioridade: tuple[str, ...]


def _carregar_regras() -> _Regras:
    return _Regras(tuple(load_grupos()), tuple(load_exclude()), tuple(load_priority()))


def _destinos_por_tema(offer: Offer, regras: _Regras) -> list[GrupoDestino]:
    """Os grupos tematicos nossos que aceitam o produto. O Geral fica de fora."""
    return [
        grupo
        for grupo in regras.grupos
        if not grupo.e_geral and grupo.jid and grupo.aceita(offer)
    ]


def _enfileirar(
    conn, offer: Offer, texto: str, foto: str, destino: str, origem: str = ""
) -> tuple[int | None, str]:
    """(id do post, "") ou (None, motivo) quando o grupo ja tem o produto.

    So a fila do espelho conta aqui: o que o bot ia mandar do mesmo produto e
    trocado por este post, e nao o contrario.
    """
    if repetido_nas_ultimas_horas(
        conn,
        destino,
        offer.product_id,
        offer.title,
        fila_a_partir_de=PRIORIDADE_ESPELHO,
    ):
        return None, "repetido nas ultimas 2 horas"
    preco, antes, desconto = _preco_do_post(texto, offer)
    # O que o bot ia mandar deste produto para o mesmo grupo sairia repetido.
    conn.execute(
        "UPDATE posts SET status = 'expired', error = 'substituido pelo espelho' "
        "WHERE status = 'pending' AND product_id = ? AND grupo_jid = ? "
        "AND prioridade < ?",
        (offer.product_id, destino, PRIORIDADE_ESPELHO),
    )
    post_id = create_post(
        conn,
        offer.product_id,
        preco,
        antes,
        desconto,
        texto,
        foto or None,
        verified=False,
        grupo_jid=destino,
        prioridade=PRIORIDADE_ESPELHO,
        origem=origem,
    )
    return post_id, ""


def _copias_na_hora(conn, ids: list[int]) -> list[int]:
    """Das copias anteriores, as que ainda ocupam vaga na cota da hora.

    Copia que expirou, por repeticao ou por envelhecer, devolve a vaga.
    """
    if not ids:
        return []
    desde = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    marcas = ",".join("?" * len(ids))
    linhas = conn.execute(
        f"SELECT id FROM posts WHERE id IN ({marcas}) "
        "AND status IN ('pending', 'sent') AND created_at >= ?",
        (*ids, desde),
    )
    return [linha[0] for linha in linhas]


def _copiar_para_o_geral(
    conn, grupo: dict, offer: Offer, texto: str, foto: str
) -> tuple[int | None, str]:
    """A mesma publicacao tambem no Geral, ate `geral_por_hora` por hora.

    Devolve (id do post, "") ou (None, motivo).
    """
    cota = int(grupo.get("geral_por_hora") or 0)
    if cota <= 0:
        return None, "sem cota no Geral"
    preco, antes, desconto = _preco_do_post(texto, offer)
    # Aviso de cupom nao e produto, e sem preco nao ha como saber se repete.
    if preco <= 0 or offer.external_id.startswith(PREFIXO_DE_PAGINA):
        return None, "sem preco claro para o Geral"
    # Aqui a fila inteira conta: o que o bot tem pendente no Geral tambem repete.
    if repetido_nas_ultimas_horas(conn, "", offer.product_id, offer.title):
        return None, "repetido no Geral nas ultimas 2 horas"
    if repetido_hoje(precos_de_hoje(conn, ""), offer.product_id, offer.title, preco):
        return None, "repetido no Geral hoje"
    chave = f"espelho_geral:{grupo['jid']}"
    copias = _copias_na_hora(conn, json.loads(get_meta(conn, chave) or "[]"))
    if len(copias) >= cota:
        return None, "cota do Geral cheia"
    post_id = create_post(
        conn,
        offer.product_id,
        preco,
        antes,
        desconto,
        texto,
        foto or None,
        verified=False,
        grupo_jid="",
        prioridade=PRIORIDADE_NO_GERAL,
    )
    copias.append(post_id)
    set_meta(conn, chave, json.dumps(copias))
    return post_id, ""


def _publicar(
    conn, grupo: dict, offer: Offer, texto: str, foto: str, regras: _Regras
) -> tuple[list[str], list[str]]:
    """Enfileira a publicacao nos grupos nossos. Devolve (quem recebeu, motivos).

    Os motivos so servem ao log de quando ninguem recebeu.
    """
    recebeu: list[str] = []
    motivos: list[str] = []

    def no_grupo(nome: str, jid: str, origem: str = "") -> None:
        post_id, motivo = _enfileirar(conn, offer, texto, foto, jid, origem)
        if post_id is None:
            motivos.append(f"{nome}: {motivo}")
        else:
            recebeu.append(nome)

    if grupo["destino"] == DESTINO_POR_TEMA:
        if e_barrada(offer, list(regras.barrados), list(regras.prioridade)):
            return [], ["lista exclude"]
        tematicos = _destinos_por_tema(offer, regras)
        if not tematicos:
            motivos.append("nenhum grupo tematico aceita")
        for tematico in tematicos:
            no_grupo(tematico.nome, tematico.jid, ORIGEM_TEMA)
    else:
        destino = grupo["destino"]
        nome = next((g.nome for g in regras.grupos if g.jid == destino), destino)
        no_grupo(nome, destino)

    post_id, motivo = _copiar_para_o_geral(conn, grupo, offer, texto, foto)
    if post_id is None:
        motivos.append(motivo)
    else:
        recebeu.append("Geral")
    return recebeu, motivos


# Mensagens cuja falha ja foi para o log: a releitura de cada minuto nao repete.
_AVISADAS: set[str] = set()


@dataclass(frozen=True)
class _Resultado:
    """O que aconteceu com uma mensagem do grupo-fonte."""

    # "enfileirada", "sem destino", "recusada" (nunca sai) ou "depois" (tenta de
    # novo na proxima leitura).
    estado: str
    offer: Offer | None = None
    destinos: tuple[str, ...] = ()
    motivos: tuple[str, ...] = ()
    calado: bool = False  # o log ja disse o motivo; nao avisa por mensagem


def _quando(registro: dict) -> int:
    return int(registro.get("messageTimestamp") or 0)


def _chave_da_mensagem(grupo: dict, registro: dict) -> str:
    return f"espelho:{grupo['jid']}:{(registro.get('key') or {}).get('id')}"


def _desde(registros: list[dict], corte: float) -> list[dict]:
    """As mensagens com id e com texto ou foto, de `corte` em diante, em ordem.

    Fica de fora a reacao e o aviso de sistema.
    """
    return [
        registro
        for registro in sorted(registros, key=_quando)
        if (registro.get("key") or {}).get("id")
        and _quando(registro) >= corte
        and (_texto_da_mensagem(registro) or tem_foto(registro))
    ]


def _processar_mensagem(
    grupo: dict, registro: dict, config, builder, regras: _Regras
) -> _Resultado:
    """Troca os links, pega a foto e enfileira. Anota o que houve na meta."""
    chave = _chave_da_mensagem(grupo, registro)
    try:
        novo, offer, foto = _trocar_links(_texto_da_mensagem(registro), builder, grupo)
        if tem_foto(registro):
            if _CLONE is None:
                foto = baixar_foto(
                    config.base_url, config.instance, config.api_key, registro
                )
                if not foto:
                    raise _Depois("foto nao baixou")
            else:
                foto = FOTO_DO_ENSAIO
        if not foto:
            foto = _foto_do_produto(offer)
    except _Nunca as exc:
        with _conectar() as conn:
            set_meta(conn, chave, "recusada")
        return _Resultado("recusada", motivos=(str(exc),))
    except Exception as exc:  # noqa: BLE001 - inclui `_Depois`
        calado = isinstance(exc, _Suspenso)
        return _Resultado("depois", motivos=(str(exc),), calado=calado)

    with _conectar() as conn:
        recebeu, motivos = _publicar(conn, grupo, offer, novo, foto, regras)
        estado = "enfileirada" if recebeu else "sem destino"
        set_meta(conn, chave, estado)
    return _Resultado(estado, offer, tuple(recebeu), tuple(motivos))


def espelhar() -> int:
    """Le os grupos espelhados e enfileira o que e novo. Devolve quantos.

    So enfileira: quem envia e a entrega, no ritmo e nos tetos de sempre.
    Mensagem mais velha que o prazo da fila fica de fora -- o preco ja
    envelheceu, e sem o corte a primeira leitura despejaria o dia anterior.
    """
    if em_horario_silencioso():
        return 0
    espelhos = load_espelhos()
    if not espelhos:
        return 0
    config = _config_da_evolution()
    builder = _link_builder()
    regras = _carregar_regras()
    prazo = timedelta(minutes=post_max_age_minutes() or 60)
    corte = (datetime.now(timezone.utc) - prazo).timestamp()
    total = 0

    for grupo in espelhos:
        nome = grupo.get("nome") or grupo["jid"]
        try:
            registros = ler_mensagens(
                config.base_url, config.instance, config.api_key, grupo["jid"], 50
            )
        except Exception as exc:  # noqa: BLE001 - um grupo nao derruba os outros
            log.warning("Nao consegui ler o grupo %s: %s", nome, exc)
            continue

        for registro in _desde(registros, corte):
            id_msg = registro["key"]["id"]
            chave = _chave_da_mensagem(grupo, registro)
            with _conectar() as conn:
                if get_meta(conn, chave):
                    continue

            resultado = _processar_mensagem(grupo, registro, config, builder, regras)
            motivo = "; ".join(resultado.motivos)
            if resultado.estado == "enfileirada":
                total += 1
            elif resultado.estado == "sem destino":
                log.info("%s: mensagem %s sem destino: %s", nome, id_msg, motivo)
            elif resultado.estado == "recusada":
                log.warning("%s: mensagem %s nao espelhada: %s", nome, id_msg, motivo)
            elif not resultado.calado and chave not in _AVISADAS:
                _AVISADAS.add(chave)
                log.warning(
                    "%s: mensagem %s ainda nao espelhada, tento de novo: %s",
                    nome,
                    id_msg,
                    motivo,
                )

    if total:
        log.info("Espelho: %d publicacao(oes) na fila.", total)
    return total


@dataclass(frozen=True)
class LinhaDoEnsaio:
    """Uma mensagem do grupo-fonte e o que o espelho faria com ela."""

    grupo: str
    quando: datetime  # hora local, do `messageTimestamp`
    titulo: str
    destinos: tuple[str, ...]
    motivo: str  # o que barrou, no todo ou em parte; vazio quando nada barrou


def _backup_de(endereco: str, destino: sqlite3.Connection) -> None:
    origem = sqlite3.connect(endereco, uri=True)
    try:
        origem.backup(destino)
    finally:
        origem.close()


def _copiar_banco() -> sqlite3.Connection:
    """Uma copia em memoria do banco, aberto so para leitura.

    A copia ganha o schema de agora (`aplicar_schema`), como se o bot ja tivesse
    subido na versao nova: o banco de producao pode ainda nao ter uma coluna que
    o espelho usa, e o arquivo nao e tocado. Sem o arquivo (maquina nova) a copia
    nasce vazia.
    """
    copia = sqlite3.connect(":memory:")
    copia.row_factory = sqlite3.Row
    caminho = db_path()
    if caminho.exists():
        # Pelo `-wal`, e nao pelo erro: abrir so para ler um banco em WAL sem ele
        # levanta no macOS e, no Linux, cria o arquivo ao lado. Sem `-wal` nao ha
        # escritor com nada pendente, e o arquivo sozinho e o que vale
        # (`immutable` nao cria nada). Com ele, ha escritor: le atraves do WAL.
        modo = "mode=ro" if Path(f"{caminho}-wal").exists() else "immutable=1"
        _backup_de(f"{caminho.as_uri()}?{modo}", copia)
    aplicar_schema(copia)
    copia.execute("PRAGMA foreign_keys = ON")
    return copia


def ensaiar(horas: float = 3.0, filtro: str = "") -> list[LinhaDoEnsaio]:
    """Onde iria cada mensagem das ultimas `horas` dos grupos espelhados.

    Roda `_processar_mensagem`, o mesmo caminho de `espelhar`, sobre uma copia do
    banco: a cota, a regra das 2 horas e a fila valem como valem la, e nada
    chega ao banco de verdade. Nao usa o painel de links (o link que falta vira
    `LINK_DO_ENSAIO`) nem baixa foto. Ignora a janela de silencio. Mensagem que o
    espelho ja tratou nao e simulada de novo (o post dela ja esta na copia e a
    daria como repetida): sai sem destino, com o estado anotado na meta.

    Le so as ultimas 50 mensagens de cada grupo, mesmo que `horas` peca mais.

    `filtro` e parte do nome do grupo-fonte, sem diferenciar maiuscula.
    """
    global _CLONE
    procurado = filtro.strip().lower()
    espelhos = [
        g for g in load_espelhos() if procurado in (g.get("nome") or g["jid"]).lower()
    ]
    if not espelhos:
        return []
    config = _config_da_evolution()
    regras = _carregar_regras()
    corte = (datetime.now(timezone.utc) - timedelta(hours=horas)).timestamp()
    linhas: list[LinhaDoEnsaio] = []

    copia = _copiar_banco()
    _CLONE = copia
    try:
        for grupo in espelhos:
            nome = grupo.get("nome") or grupo["jid"]
            registros = ler_mensagens(
                config.base_url, config.instance, config.api_key, grupo["jid"], 50
            )
            for registro in _desde(registros, corte):
                estado = get_meta(copia, _chave_da_mensagem(grupo, registro))
                if estado:
                    motivo = f"ja tratada pelo espelho ({estado})"
                    resultado = _Resultado(estado, motivos=(motivo,))
                else:
                    resultado = _processar_mensagem(
                        grupo, registro, config, None, regras
                    )
                if resultado.offer:
                    titulo = resultado.offer.title
                else:
                    titulo = titulo_da_mensagem(
                        _texto_da_mensagem(registro),
                        int(grupo.get("titulo_na_linha") or 1),
                    )
                motivo = "; ".join(resultado.motivos)
                if resultado.estado == "depois":
                    motivo = f"tento de novo: {motivo}"
                linhas.append(
                    LinhaDoEnsaio(
                        nome,
                        datetime.fromtimestamp(_quando(registro)),
                        titulo,
                        resultado.destinos,
                        motivo,
                    )
                )
    finally:
        _CLONE = None
        copia.close()
        esquecer_links()  # o que ficou guardado pode ser o `LINK_DO_ENSAIO`
    return linhas
