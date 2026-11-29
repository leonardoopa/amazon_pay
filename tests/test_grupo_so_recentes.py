"""Fonte com `horas`: so o que o grupo postou ha pouco e resolvido.

Cada link do Mercado Livre e uma pagina baixada do site deles, e a leitura se
repete a cada rodada. Com seis grupos novos em 29/11/2026, reler as 50 mensagens
de todos multiplicaria os pedidos no unico caminho do Mercado Livre que ainda
responde. Quem declara `horas` so le a janela recente.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo import pipeline  # noqa: E402
from promo.sources import amazon_grupo, grupo_wa  # noqa: E402
from promo.sources.grupo_wa import Pista  # noqa: E402

RAIZ = Path(__file__).resolve().parents[1]


def mensagem(codigo: str, horas_atras: float) -> dict:
    return {
        "key": {"id": codigo},
        "messageTimestamp": int(time.time() - horas_atras * 3600),
        "message": {"conversation": f"Oferta https://meli.la/{codigo}"},
    }


MENSAGENS = [mensagem("novo1", 0.5), mensagem("velho1", 5), mensagem("velho2", 30)]


@pytest.fixture
def leitura(monkeypatch):
    abertos: list[str] = []

    def abrir(url, **k):
        abertos.append(url.rsplit("/", 1)[1])
        return Pista(external_id=url[-6:], titulo="t", origem="g")

    monkeypatch.setattr(grupo_wa, "ler_mensagens", lambda *a, **k: list(MENSAGENS))
    monkeypatch.setattr(grupo_wa, "produto_do_link", abrir)
    monkeypatch.setattr(grupo_wa, "baixar_foto", lambda *a, **k: "")
    return abertos


def ler(**k):
    return grupo_wa.pistas("u", "i", "k", "g@g.us", pausa=0, **k)


def test_com_horas_so_abre_o_link_recente(leitura):
    ler(horas=3)

    assert leitura == ["novo1"]


def test_sem_horas_abre_todos_como_antes(leitura):
    ler()

    assert sorted(leitura) == ["novo1", "velho1", "velho2"]


def test_mensagem_sem_horario_fica_de_fora_quando_ha_janela(monkeypatch, leitura):
    sem_hora = mensagem("semhora", 0)
    del sem_hora["messageTimestamp"]
    monkeypatch.setattr(grupo_wa, "ler_mensagens", lambda *a, **k: [sem_hora])

    ler(horas=3)

    assert leitura == []


def test_a_amazon_do_grupo_respeita_a_mesma_janela(monkeypatch):
    vistos: list[list[str]] = []
    monkeypatch.setenv("AMAZON_PARTNER_TAG", "comunidaded0a-20")
    monkeypatch.setattr(grupo_wa, "ler_mensagens", lambda *a, **k: list(MENSAGENS))
    monkeypatch.setattr(
        amazon_grupo,
        "ofertas_do_grupo",
        lambda registros, **k: vistos.append([r["key"]["id"] for r in registros]) or [],
    )
    config = type("C", (), {"base_url": "u", "instance": "i", "api_key": "k"})()

    pipeline._amazon_do_grupo(config, {"jid": "g@g.us", "horas": 3})
    pipeline._amazon_do_grupo(config, {"jid": "g@g.us"})

    assert vistos == [["novo1"], ["novo1", "velho1", "velho2"]]


NOVOS = {
    "120363432224575160@g.us",  # Promos Clube do Homem
    "120363407739006870@g.us",  # Maeno Promos | Perfumes
    "120363433298687964@g.us",  # Promos Radar do Homem
    "120363406661631632@g.us",  # Economi-Z
    "120363421236113203@g.us",  # Beleza - Promos da Luh
    "120363408915933983@g.us",  # O Rei da Promo
}


def configuracao() -> dict:
    return json.loads((RAIZ / "watchlist.json").read_text(encoding="utf-8"))


def test_os_seis_grupos_novos_sao_fonte_comum_com_janela():
    fontes = {f["jid"]: f for f in configuracao()["grupos_fonte"]}

    assert NOVOS <= set(fontes)
    for jid in NOVOS:
        assert fontes[jid]["horas"] == 3
        assert fontes[jid]["limite"] == 10
        assert not fontes[jid].get("prioridade")


def test_nenhuma_fonte_e_tambem_destino_ou_espelho():
    """Ler o proprio grupo, ou o que ja e espelhado, repetiria a oferta."""
    dados = configuracao()
    fontes = [f["jid"] for f in dados["grupos_fonte"]]
    outros = {g.get("jid") for g in dados["grupos"] if g.get("jid")}
    outros |= {g["jid"] for g in dados.get("grupos_espelho", [])}

    assert len(fontes) == len(set(fontes))
    assert not set(fontes) & outros
