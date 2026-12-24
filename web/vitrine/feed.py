"""As ofertas que o site mostra: o que já foi para os grupos, sem repetir produto.

O bot manda a mesma oferta para o grupo do assunto e para o Geral. Aqui ela vira
um item só, com os assuntos dela.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from django.utils import timezone as fuso

from .fotos import endereco
from .mensagem import cupons, link_de_afiliado
from .models import Post, Produto
from .temas import GERAL, sem_acento, slugs_da_oferta

DIAS_NO_FEED = 7
# Banco parado (máquina de quem desenvolve): sem nada na janela, vale o que houver.
RESERVA = 300

LOJAS = {"amazon": "Amazon", "ml": "Mercado Livre"}
ORDENS = {
    "recentes": "Mais recentes",
    "desconto": "Maior desconto",
    "menor-preco": "Menor preço",
    "maior-preco": "Maior preço",
}

# "Kit Braé Stages - R$ 162,44": a coleta cola o preço no fim do título, e ele
# fica velho antes do resto.
PRECO_NO_TITULO = re.compile(r"\s*[-–|]\s*R\$\s*[\d.,]+\s*$")


@dataclass(frozen=True)
class Item:
    external_id: str
    titulo: str
    preco: float
    antes: float | None  # None quando o post não trouxe um preço maior
    desconto: int  # 0 quando `antes` é None
    verificado: bool
    foto: str
    loja: str  # chave de LOJAS
    temas: tuple[str, ...]
    cupons: tuple[str, ...]
    quando: datetime
    link: str | None

    @property
    def nome_da_loja(self) -> str:
        return LOJAS[self.loja]

    @property
    def cor(self) -> str:
        """O assunto principal: o último que casou, porque Mulheres vem antes no
        watchlist e também aceita perfume e panela."""
        return self.temas[-1] if self.temas else GERAL

    @property
    def esfriou(self) -> bool:
        """Mais de um dia: o preço provavelmente já mudou."""
        return fuso.now() - self.quando > timedelta(hours=24)


def titulo_limpo(titulo: str) -> str:
    return PRECO_NO_TITULO.sub("", titulo.replace("\xa0", " ")).strip()


def data_de(iso: str | None) -> datetime | None:
    try:
        lida = datetime.fromisoformat(iso or "")
    except ValueError:
        return None
    return lida if lida.tzinfo else lida.replace(tzinfo=timezone.utc)


def loja_de(source: str) -> str:
    return "amazon" if source == "amazon" else "ml"


def _posts_recentes() -> list[Post]:
    corte = (fuso.now() - timedelta(days=DIAS_NO_FEED)).astimezone(timezone.utc)
    enviados = Post.objects.enviados()
    recentes = list(enviados.filter(sent_at__gte=corte.isoformat()))
    return recentes or list(enviados[:RESERVA])


def montar() -> list[Item]:
    """Um item por produto, do envio mais novo para o mais velho."""
    posts = _posts_recentes()
    ids = {post.product_id for post in posts}
    produtos = {p.id: p for p in _em_lotes(ids)}
    jids: dict[str, set[str]] = {}
    for post in posts:
        jids.setdefault(post.product_id, set()).add(post.grupo_jid)

    itens, vistos = [], set()
    for post in posts:
        produto = produtos.get(post.product_id)
        quando = data_de(post.sent_at or post.created_at)
        # Preço zero é post de cupom ou de página da loja, sem produto.
        if produto is None or quando is None or post.price <= 0:
            continue
        # O mesmo anúncio existe como `mercadolivre:` e `ml_ofertas:`.
        if produto.external_id in vistos:
            continue
        vistos.add(produto.external_id)
        itens.append(_item(post, produto, quando, jids[post.product_id] - {""}))
    return itens


def _em_lotes(ids: set[str], tamanho: int = 500):
    lista = sorted(ids)
    for inicio in range(0, len(lista), tamanho):
        yield from Produto.objects.filter(id__in=lista[inicio : inicio + tamanho])


def item_do_post(post: Post, produto: Produto) -> Item | None:
    """Um post fora da janela do feed, para a página dele continuar abrindo."""
    quando = data_de(post.sent_at or post.created_at)
    return quando and _item(post, produto, quando, {post.grupo_jid} - {""})


def _item(post: Post, produto: Produto, quando: datetime, jids: set[str]) -> Item:
    caiu = post.baseline > post.price
    return Item(
        external_id=produto.external_id,
        titulo=titulo_limpo(produto.title),
        preco=post.price,
        antes=post.baseline if caiu else None,
        desconto=round(post.discount_pct) if caiu else 0,
        verificado=bool(post.verified),
        # A do catálogo antes: vem limpa, no fundo branco.
        foto=_foto(produto.image_url, post.image_url),
        loja=loja_de(produto.source),
        temas=slugs_da_oferta(produto.title, jids),
        cupons=cupons(post.copy),
        quando=quando,
        link=link_de_afiliado(post.copy),
    )


def _foto(*candidatas: str | None) -> str:
    """A primeira da loja; sem nenhuma, a primeira que o grupo anexou."""
    enderecos = [e for e in map(endereco, candidatas) if e]
    da_loja = [e for e in enderecos if e.startswith("http")]
    return (da_loja or enderecos or [""])[0]


# ---------- Filtros da página de ofertas ----------


def filtrar(itens: list[Item], filtro: dict) -> list[Item]:
    """`filtro` é o `cleaned_data` do `FiltroForm`; chave vazia não filtra."""
    palavras = sem_acento(filtro.get("q") or "").split()
    minimo, maximo = filtro.get("de"), filtro.get("ate")
    tema, loja = filtro.get("tema"), filtro.get("loja")

    def passa(item: Item) -> bool:
        if tema and tema != GERAL and tema not in item.temas:
            return False
        if loja and item.loja != loja:
            return False
        if minimo is not None and item.preco < minimo:
            return False
        if maximo is not None and item.preco > maximo:
            return False
        if filtro.get("cupom") and not item.cupons:
            return False
        if filtro.get("medidas") and not item.verificado:
            return False
        titulo = sem_acento(item.titulo) if palavras else ""
        return all(palavra in titulo for palavra in palavras)

    escolhidos = [item for item in itens if passa(item)]
    ordem = filtro.get("ordem")
    if ordem == "desconto":
        escolhidos.sort(key=lambda item: -item.desconto)
    elif ordem == "menor-preco":
        escolhidos.sort(key=lambda item: item.preco)
    elif ordem == "maior-preco":
        escolhidos.sort(key=lambda item: -item.preco)
    return escolhidos
