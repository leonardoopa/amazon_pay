"""Achar um produto pelo link colado ou pelo nome, no catálogo inteiro do bot."""

from __future__ import annotations

import re

from django.db import connections

from .models import Post, Produto
from .temas import sem_acento

LIMITE = 20
# Quantas linhas o banco devolve antes de ordenar por tamanho do histórico.
CANDIDATOS = 200

ID_ML = re.compile(r"MLB-?(\d{6,})", re.I)
ASIN = re.compile(
    r"(?:/(?:dp|gp/product|gp/aw/d)/|\basin=|^)([A-Z0-9]{10})(?=[/?&\s]|$)"
)
LINK_CURTO = re.compile(r"(?:meli\.la|amzn\.to)/([A-Za-z0-9]{4,20})")
PALAVRA = re.compile(r"[a-z0-9]+")


def parece_link(texto: str) -> bool:
    return bool(re.search(r"https?://|www\.|meli\.la/|amzn\.to/", texto, re.I))


def achar(texto: str) -> list[Produto]:
    """Os produtos do link, ou os que têm todas as palavras no nome.

    Não abre endereço nenhum: link curto só é achado se já saiu num post nosso.
    """
    texto = (texto or "").strip()[:500]
    ids = [f"MLB{numero}" for numero in ID_ML.findall(texto)]
    asin = ASIN.search(texto)
    # Dez letras sem número é palavra ("CHOCOLATES"), não código da Amazon.
    if asin and re.search(r"\d", asin.group(1)):
        ids.append(asin.group(1))
    if ids:
        return _por_external_id(ids) or _por_catalogo(ids)
    curto = LINK_CURTO.search(texto)
    if curto:
        return _por_link_curto(curto.group(1))
    if parece_link(texto):
        return []
    return _por_nome(texto)


def _por_external_id(ids: list[str]) -> list[Produto]:
    achados = Produto.objects.filter(external_id__in=ids).exclude(source="demo")
    return _com_mais_historico(list(achados))


def _por_catalogo(ids: list[str]) -> list[Produto]:
    """O número de `/p/MLB123` é o do catálogo, e o bot guarda o do anúncio.

    O do catálogo só existe dentro de `url`, por isso a busca lá.
    """
    achados: list[Produto] = []
    for codigo in ids[:4]:
        inteiro = re.compile(rf"/p/{codigo}(?!\d)")
        candidatos = Produto.objects.filter(url__contains=f"/p/{codigo}")[:CANDIDATOS]
        achados += [p for p in candidatos if inteiro.search(p.url)]
    return _com_mais_historico(achados)


def _por_link_curto(codigo: str) -> list[Produto]:
    post = Post.objects.enviados().filter(copy__contains=f"/{codigo}").first()
    if post is None:
        return []
    return list(Produto.objects.filter(id=post.product_id))


def _por_nome(texto: str) -> list[Produto]:
    palavras = [p for p in PALAVRA.findall(sem_acento(texto)) if len(p) > 1][:8]
    if not palavras:
        return []
    # O LIKE do SQLite diferencia "tenis" de "Tênis". Trocar as letras que
    # levam acento por `_` acha as duas; a conferência de verdade é a de baixo.
    padroes = [f"%{re.sub('[aeiouc]', '_', palavra)}%" for palavra in palavras]
    onde = " AND ".join(["title LIKE %s"] * len(padroes))
    linhas = Produto.objects.raw(
        f"SELECT * FROM products WHERE {onde} AND source <> 'demo' "  # noqa: S608
        f"ORDER BY last_seen_at DESC LIMIT {CANDIDATOS}",
        padroes,
        using="promos",
    )
    certos = [
        produto
        for produto in linhas
        if all(palavra in sem_acento(produto.title) for palavra in palavras)
    ]
    return _com_mais_historico(certos)


def _com_mais_historico(produtos: list[Produto]) -> list[Produto]:
    """Quem tem mais dias de preço primeiro, um por anúncio."""
    dias = dias_de_historico([produto.id for produto in produtos])
    produtos.sort(key=lambda produto: -dias.get(produto.id, 0))
    unicos: dict[str, Produto] = {}
    for produto in produtos:
        unicos.setdefault(produto.external_id, produto)
    return list(unicos.values())[:LIMITE]


def dias_de_historico(ids: list[str]) -> dict[str, int]:
    if not ids:
        return {}
    marcas = ",".join(["%s"] * len(ids))
    with connections["promos"].cursor() as cursor:
        cursor.execute(
            "SELECT product_id, COUNT(*) FROM price_history "  # noqa: S608
            f"WHERE product_id IN ({marcas}) GROUP BY product_id",
            ids,
        )
        return dict(cursor.fetchall())
