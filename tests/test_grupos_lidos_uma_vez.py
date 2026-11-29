"""A rodada completa le os grupos-fonte uma vez, e nao uma vez por fonte.

Medido em 29/11/2026, no dia em que entraram seis grupos novos: ler os oito
levou 19 minutos, mais que o intervalo de 15. `collect` chamava a leitura dentro
do laco das fontes, entao a fonte seguinte achava o intervalo vencido e relia
todos os grupos. A selecao so roda depois da coleta inteira, e saiu um post em
meia hora.
"""

from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo import pipeline  # noqa: E402
from promo.config import EvolutionConfig  # noqa: E402
from promo.db import now, set_meta  # noqa: E402
from promo.models import Offer  # noqa: E402
from promo.sources import grupo_wa  # noqa: E402
from promo.sources.grupo_wa import Pista  # noqa: E402


class Catalogo:
    """A fonte que sabe precificar um produto pelo ID."""

    name = "mercadolivre"

    def fetch_by_ids(self, alvos):
        return [
            Offer(source=self.name, external_id=e, title=t, price=10.0, url="u")
            for e, t, _ in alvos
        ]


class Vitrine:
    name = "ml_ofertas"


class AmazonSemApi:
    name = "amazon"


@pytest.fixture
def leituras(monkeypatch, banco_em_memoria):
    """Um grupo cuja leitura demora mais que o intervalo, sem rede."""
    lidas: list[str] = []
    pipeline._FAST_LANE_ATIVA.clear()
    monkeypatch.setenv("GRUPOS_FONTE_INTERVALO_HORAS", "0.25")
    monkeypatch.setattr(pipeline, "_time_to_discover", lambda: False)
    monkeypatch.setattr(
        pipeline,
        "load_grupos_fonte",
        lambda *a, **k: [{"jid": "xet@g.us", "nome": "xet"}],
    )
    monkeypatch.setattr(pipeline, "_amazon_do_grupo", lambda config, fonte: [])
    monkeypatch.setattr(
        EvolutionConfig,
        "load",
        classmethod(
            lambda cls, *a, **k: EvolutionConfig(
                base_url="http://e", api_key="k", instance="i", group_jid="g@g.us"
            )
        ),
    )

    def pistas(**k):
        lidas.append(k["nome"])
        # Dezenove minutos depois do carimbo, que e gravado antes da leitura.
        set_meta(
            banco_em_memoria,
            "last_grupos_fonte",
            (now() - timedelta(minutes=19)).isoformat(),
        )
        return [Pista(external_id="MLB1", titulo="Do grupo", origem="xet")]

    monkeypatch.setattr(grupo_wa, "pistas", pistas)
    yield lidas
    pipeline._VISTOS_EM_OUTRO_GRUPO.clear()


def test_leitura_demorada_nao_se_repete_na_fonte_seguinte(leituras):
    achados = pipeline.collect([Catalogo(), Vitrine(), AmazonSemApi()], [])

    assert leituras == ["xet"]
    assert [o.external_id for o in achados] == ["MLB1"]


def test_o_catalogo_precifica_a_pista_mesmo_sem_ser_a_primeira_fonte(leituras):
    achados = pipeline.collect([Vitrine(), Catalogo()], [])

    assert leituras == ["xet"]
    assert [(o.external_id, o.price) for o in achados] == [("MLB1", 10.0)]


def test_sem_catalogo_os_grupos_ainda_sao_lidos_uma_vez(leituras):
    pipeline.collect([Vitrine(), AmazonSemApi()], [])

    assert leituras == ["xet"]
