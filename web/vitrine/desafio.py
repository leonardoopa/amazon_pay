"""O desafio do dia: adivinhar quanto cada produto costuma custar.

Cinco produtos que já foram para os grupos, com três preços cada. Um é a mediana
que nós medimos; os outros dois são inventados a partir dela. O sorteio usa a
data como semente, então todo mundo joga o mesmo desafio e dá para comparar.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date
from statistics import median

from django.db import connections

from .feed import titulo_limpo
from .fotos import endereco
from .models import Produto
from .precos import DIAS_PARA_JULGAR

PERGUNTAS = 5
# Sorteia de sobra: parte cai por falta de foto ou por repetir o produto.
SORTEADOS = 60
# Longe o bastante do certo para dar para acertar, perto o bastante para errar.
FATORES = ((0.45, 0.7), (0.7, 1.4), (0.6, 1.6), (1.35, 1.8))


@dataclass(frozen=True)
class Pergunta:
    external_id: str
    titulo: str
    foto: str
    opcoes: tuple[float, float, float]
    certa: int
    dias: int


def do_dia(dia: date) -> list[Pergunta]:
    """As perguntas da data. Lista vazia quando falta histórico."""
    sorteio = random.Random(dia.toordinal())  # noqa: S311 - jogo, não segredo
    ids = _candidatos(dia)
    escolhidos = sorteio.sample(ids, min(SORTEADOS, len(ids)))
    produtos = Produto.objects.in_bulk(escolhidos)

    perguntas, comecos = [], set()
    for pid in escolhidos:
        produto = produtos.get(pid)
        foto = endereco(produto.image_url) if produto else ""
        if not foto:
            continue
        titulo = titulo_limpo(produto.title)
        # Dois perfumes seguidos já cansam: o começo do nome não se repete.
        comeco = titulo.split()[0].casefold()
        if comeco in comecos:
            continue
        comecos.add(comeco)
        precos = _precos(pid, dia)
        opcoes, certa = _opcoes(median(precos), sorteio)
        perguntas.append(
            Pergunta(produto.external_id, titulo, foto, opcoes, certa, len(precos))
        )
        if len(perguntas) == PERGUNTAS:
            return perguntas
    return []


def _opcoes(certo: float, sorteio: random.Random) -> tuple[tuple, int]:
    """O preço certo e dois falsos com os mesmos centavos, embaralhados.

    Centavos iguais porque "R$ 218,00" ao lado de "R$ 152,60" entrega qual foi
    calculado.
    """
    centavos = round(certo % 1, 2)
    falsos = [int(certo * f) + centavos for f in sorteio.choice(FATORES)]
    # Produto muito barato: a conta acima pode cair no próprio preço certo.
    falsos = [f if abs(f - certo) >= 1 else certo + 3 + n for n, f in enumerate(falsos)]
    opcoes = [certo, *falsos]
    sorteio.shuffle(opcoes)
    return tuple(opcoes), opcoes.index(certo)


def _candidatos(dia: date) -> list[str]:
    """Produtos que já saíram nos grupos e têm histórico até ontem.

    Até ontem para o sorteio não mudar no meio do dia: a coleta de hoje ainda
    está entrando.
    """
    with connections["promos"].cursor() as cursor:
        cursor.execute(
            "SELECT h.product_id FROM price_history h"
            " WHERE h.observed_on < %s AND h.product_id NOT LIKE 'demo:%%'"
            " AND h.product_id IN (SELECT product_id FROM posts"
            "   WHERE status = 'sent' AND sent_at < %s)"
            " GROUP BY h.product_id HAVING COUNT(*) >= %s ORDER BY h.product_id",
            [dia.isoformat(), dia.isoformat(), DIAS_PARA_JULGAR],
        )
        return [linha[0] for linha in cursor.fetchall()]


def _precos(pid: str, dia: date) -> list[float]:
    with connections["promos"].cursor() as cursor:
        cursor.execute(
            "SELECT price FROM price_history WHERE product_id = %s AND observed_on < %s",
            [pid, dia.isoformat()],
        )
        return [linha[0] for linha in cursor.fetchall()]


def corrigir(perguntas: list[Pergunta], respostas: list[str | None]) -> list[bool]:
    """Resposta que falta ou veio estragada conta como erro."""
    return [
        resposta == str(pergunta.certa)
        for pergunta, resposta in zip(perguntas, respostas, strict=True)
    ]


def placar(dia: date, acertos: list[bool], endereco_do_desafio: str) -> str:
    """O texto que a pessoa manda no WhatsApp."""
    quadrados = "".join("🟩" if acertou else "🟥" for acertou in acertos)
    return (
        f"Desafio do preço {dia:%d/%m}\n{quadrados} {sum(acertos)} de {len(acertos)}\n"
        f"Consegue mais? {endereco_do_desafio}"
    )
