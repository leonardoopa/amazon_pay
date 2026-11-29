"""A leitura de cupom nao insiste.

Medido na producao em 29/11/2026: `cupons_ml_lidos_em` estava parado em 15/09.
O horario so era gravado quando alguma fonte trazia cupom. Sem cupom nenhum,
cada chamada lia tudo de novo: 20 paginas do Pelando e o painel do ML, com o
cookie de afiliado, cerca de 24 vezes por hora. O painel respondia com captcha.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from promo import pipeline
from promo.db import now, set_meta
from promo.sources import ml_cupons

AMANHA = (date.today() + timedelta(days=1)).isoformat()


@pytest.fixture
def cupons(monkeypatch, tmp_path, banco_em_memoria):
    """Pelando e painel de mentira, sem cupom nenhum, contando as leituras."""
    cena = SimpleNamespace(
        conn=banco_em_memoria, pelando=0, painel=0, erro_do_painel=None
    )

    def pelando():
        cena.pelando += 1
        return []

    def painel(cookie):
        cena.painel += 1
        if cena.erro_do_painel:
            raise cena.erro_do_painel
        return []

    config = SimpleNamespace(affiliate_cookie="cookie-de-teste")
    monkeypatch.setattr(pipeline, "_cupons_do_pelando", pelando)
    monkeypatch.setattr(ml_cupons, "buscar", painel)
    monkeypatch.setattr(
        pipeline, "MercadoLivreConfig", SimpleNamespace(load=lambda: config)
    )

    watchlist = tmp_path / "watchlist.json"
    watchlist.write_text("{}", encoding="utf-8")
    cena.ler = lambda: pipeline.cupons_vigentes(watchlist)
    return cena


def carimbar(conn, chave: str, horas_atras: float) -> None:
    set_meta(conn, chave, (now() - timedelta(hours=horas_atras)).isoformat())


def test_leitura_sem_cupom_nao_se_repete_na_chamada_seguinte(cupons):
    guardado = {"code": "VALEMAIS", "ate": AMANHA, "minimo": 1.0, "temas": []}
    set_meta(cupons.conn, pipeline.CUPONS_META, json.dumps([guardado]))
    carimbar(cupons.conn, pipeline.CUPONS_LIDOS_EM, horas_atras=4)

    primeira = cupons.ler()
    segunda = cupons.ler()

    assert (cupons.pelando, cupons.painel) == (1, 1)
    # Leitura vazia nao apaga o que ja estava guardado.
    assert primeira == segunda == [guardado]


def test_painel_que_caiu_fica_em_pausa_e_o_pelando_segue(cupons):
    cupons.erro_do_painel = ml_cupons.SessionExpired("redirecionou para captcha")
    cupons.ler()

    carimbar(cupons.conn, pipeline.CUPONS_LIDOS_EM, horas_atras=4)
    cupons.ler()

    assert (cupons.pelando, cupons.painel) == (2, 1)

    # Passada a pausa, o painel e tentado de novo.
    carimbar(cupons.conn, pipeline.CUPONS_LIDOS_EM, horas_atras=4)
    carimbar(
        cupons.conn,
        pipeline.CUPONS_PAINEL_CAIU_EM,
        horas_atras=pipeline.CUPONS_PAINEL_PAUSA_HORAS + 1,
    )
    cupons.ler()

    assert (cupons.pelando, cupons.painel) == (3, 2)


def test_erro_passageiro_do_painel_nao_pausa(cupons):
    cupons.erro_do_painel = RuntimeError("tempo esgotado")
    cupons.ler()

    carimbar(cupons.conn, pipeline.CUPONS_LIDOS_EM, horas_atras=4)
    cupons.ler()

    assert (cupons.pelando, cupons.painel) == (2, 2)
