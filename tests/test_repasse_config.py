"""Os quatro grupos que passaram de fonte para repasse por tema (22/12/2026).

Le o `watchlist.json` de verdade: o que se confere aqui e o que vai para a
producao, nao um exemplo montado no teste.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

# jid -> (nome, geral_por_hora)
QUATRO = {
    "120363046034439841@g.us": ("Economizei | 26", 3),
    "120363432224575160@g.us": ("Promos Clube do Homem", 3),
    "120363406661631632@g.us": ("Economi-Z #46", 2),
    "120363408915933983@g.us": ("@oreidapromobr [422]", 2),
}

ECONOMI_Z = "120363406661631632@g.us"
REI_DA_PROMO = "120363408915933983@g.us"


def configuracao() -> dict:
    return json.loads((RAIZ / "watchlist.json").read_text(encoding="utf-8"))


def espelhos() -> dict:
    return {g["jid"]: g for g in configuracao()["grupos_espelho"]}


def test_os_quatro_grupos_repassam_por_tema_com_cota():
    grupos = espelhos()

    for jid, (nome, cota) in QUATRO.items():
        assert jid in grupos, nome
        assert grupos[jid]["nome"] == nome
        assert grupos[jid]["destino"] == "tema", nome
        assert grupos[jid]["geral_por_hora"] == cota, nome
        # So o MAENO e a Luh saem sem esperar o intervalo do grupo.
        assert not grupos[jid].get("sem_intervalo"), nome


def test_economi_z_e_o_rei_acham_o_titulo_na_segunda_linha():
    grupos = espelhos()

    assert grupos[ECONOMI_Z]["titulo_na_linha"] == 2
    assert grupos[REI_DA_PROMO]["titulo_na_linha"] == 2
    # Economizei e Clube do Homem: o padrao (primeira linha).
    for jid in set(QUATRO) - {ECONOMI_Z, REI_DA_PROMO}:
        assert "titulo_na_linha" not in grupos[jid]


def test_economi_z_abre_o_divulgador_da_amazon():
    grupos = espelhos()

    assert grupos[ECONOMI_Z]["encurtadores"] == ["amzn.divulgador.link"]


def test_os_quatro_sairam_dos_grupos_fonte():
    fontes = {f["jid"] for f in configuracao()["grupos_fonte"]}

    assert not fontes & set(QUATRO)


def test_nenhum_espelho_aparece_duas_vezes():
    jids = [g["jid"] for g in configuracao()["grupos_espelho"]]

    assert len(jids) == len(set(jids))
