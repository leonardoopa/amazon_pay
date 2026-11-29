"""Uma rodada nunca poe o mesmo produto duas vezes na fila de um grupo.

Medido em producao em 29/11/2026: 79 de 102 pares repetidos em seis dias
nasceram com milissegundos de diferenca, na mesma rodada. A sobra do ultimo
lote (menos de `_LOTE_DE_ENTREGA`) so ia para o banco DEPOIS da busca propria
dos grupos tematicos, que consulta o cooldown no banco: ela nao via a sobra e
escolhia o mesmo produto de novo, com outro texto. O segundo caminho: dois
tematicos escolhem o mesmo produto e os dois o mandam tambem para o Geral.
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo import pipeline  # noqa: E402
from promo.models import Offer  # noqa: E402

GERAL = pipeline.GrupoDestino("", "Geral")
CASA = pipeline.GrupoDestino("casa@g.us", "Casa", temas=("air fryer", "cafeteira"))
COZINHA = pipeline.GrupoDestino(
    "cozinha@g.us", "Cozinha", temas=("air fryer", "cafeteira")
)

AIR_FRYER = "Fritadeira Air Fryer Mondial Family 4L Preta"
CAFETEIRA = "Cafeteira Tres Coracoes Passione Automatica"
NOTEBOOK = "Notebook Dell Inspiron i5 16GB"


class FonteFalsa:
    name = "amazon"

    def affiliate_url(self, offer):
        return f"https://nosso.link/{offer.external_id}"


class Redator:
    """Cada chamada devolve um texto diferente, como o Gemini."""

    chamadas = 0

    def write(self, scored, link, cupom, recentes, final):
        Redator.chamadas += 1
        return f"Texto {Redator.chamadas} de {scored.offer.title}\n{link}"


def oferta(external_id: str, titulo: str, original: float = 180.0) -> Offer:
    return Offer(
        source="amazon",
        external_id=external_id,
        title=titulo,
        price=89.9,
        url=f"https://www.amazon.com.br/dp/{external_id}",
        original_price=original,
    )


def so_do_geral() -> Offer:
    """Desconto maior: com uma vaga so, e ela que o Geral escolhe.

    Sem oferta escolhida a rodada para antes da busca dos tematicos.
    """
    return oferta("B0NOTEBOOK", NOTEBOOK, original=900.0)


@pytest.fixture
def rodada(monkeypatch, banco_em_memoria):
    """A rodada completa de verdade, sem rede: coleta, texto e envio falsos."""
    Redator.chamadas = 0
    monkeypatch.delenv("MAX_DO_GERAL_POR_HORA", raising=False)
    monkeypatch.delenv("MAX_POR_GRUPO_TEMATICO", raising=False)
    monkeypatch.setenv("MAX_OFFERS_PER_RUN", "5")
    monkeypatch.setattr(pipeline, "build_sources", lambda: [FonteFalsa()])
    monkeypatch.setattr(pipeline, "Copywriter", Redator)
    monkeypatch.setattr(pipeline, "cupons_vigentes", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "load_exclude", lambda *a, **k: [])
    monkeypatch.setattr(
        pipeline,
        "load_priority",
        lambda *a, **k: ["air fryer", "cafeteira", "notebook"],
    )
    monkeypatch.setattr(pipeline, "flush_pending", lambda *a, **k: 0.0)

    def rodar(ofertas, grupos):
        monkeypatch.setattr(pipeline, "collect", lambda *a, **k: list(ofertas))
        monkeypatch.setattr(pipeline, "load_grupos", lambda *a, **k: list(grupos))
        pipeline.run()
        return Counter(
            (linha["grupo_jid"], linha["product_id"])
            for linha in banco_em_memoria.execute(
                "SELECT grupo_jid, product_id FROM posts"
            )
        )

    return rodar


def um_em_cada(grupos, *ofertas) -> dict:
    return {(g.jid, o.product_id): 1 for g in grupos for o in ofertas}


def test_a_sobra_do_lote_nao_e_escolhida_de_novo_pelo_tematico(rodada):
    """Uma oferta so: menos que um lote, o caso de quase toda rodada hoje."""
    unica = oferta("B0AIRFRYER", AIR_FRYER)

    posts = rodada([unica], [GERAL, CASA])

    assert posts == um_em_cada([GERAL, CASA], unica)


def test_dois_tematicos_com_o_mesmo_produto_mandam_um_so_ao_geral(
    monkeypatch, rodada
):
    """O produto so chega ao Geral pelos tematicos."""
    monkeypatch.setenv("MAX_OFFERS_PER_RUN", "1")
    notebook, fryer = so_do_geral(), oferta("B0AIRFRYER", AIR_FRYER)

    posts = rodada([notebook, fryer], [GERAL, CASA, COZINHA])

    assert posts == {
        **um_em_cada([GERAL], notebook),
        **um_em_cada([GERAL, CASA, COZINHA], fryer),
    }


def test_o_mesmo_produto_em_outro_anuncio_tambem_entra_uma_vez_no_geral(
    monkeypatch, rodada
):
    """Cada tematico fica com um anuncio; para o Geral e o mesmo produto."""
    monkeypatch.setenv("MAX_OFFERS_PER_RUN", "1")
    notebook = so_do_geral()
    um = oferta("B0AIRFRYER1", AIR_FRYER)
    outro = oferta("B0AIRFRYER2", AIR_FRYER + " Inox")
    casa = pipeline.GrupoDestino(
        "casa@g.us", "Casa", temas=("air fryer",), exclui=("inox",)
    )
    cozinha = pipeline.GrupoDestino("cozinha@g.us", "Cozinha", temas=("inox",))

    posts = rodada([notebook, um, outro], [GERAL, casa, cozinha])

    assert posts[(casa.jid, um.product_id)] == 1
    assert posts[(cozinha.jid, outro.product_id)] == 1
    do_geral = {produto: n for (jid, produto), n in posts.items() if jid == ""}
    assert do_geral == {notebook.product_id: 1, um.product_id: 1}


def test_produtos_diferentes_continuam_todos_saindo(monkeypatch, rodada):
    """A trava e contra repeticao, nao um teto novo para o Geral."""
    monkeypatch.setenv("MAX_OFFERS_PER_RUN", "1")
    notebook = so_do_geral()
    fryer = oferta("B0AIRFRYER", AIR_FRYER)
    cafe = oferta("B0CAFETEIRA", CAFETEIRA)

    posts = rodada([notebook, fryer, cafe], [GERAL, CASA])

    assert posts == {
        **um_em_cada([GERAL], notebook),
        **um_em_cada([GERAL, CASA], fryer, cafe),
    }
