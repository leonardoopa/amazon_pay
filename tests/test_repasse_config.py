"""Regras do `watchlist.json` de verdade para os grupos-fonte e os espelhos.

Sao regras, e nao a lista do que esta em producao: desfazer o repasse de um grupo
(voltar a entrada dele para `grupos_fonte`) tem de passar aqui, porque o deploy
depende dos testes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]

DOMINIO = re.compile(r"(?:[a-z0-9-]+\.)+[a-z]{2,}")


def configuracao() -> dict:
    return json.loads((RAIZ / "watchlist.json").read_text(encoding="utf-8"))


def por_tema() -> list[dict]:
    return [g for g in configuracao()["grupos_espelho"] if g.get("destino") == "tema"]


def test_nenhum_grupo_e_fonte_e_espelho_ao_mesmo_tempo():
    dados = configuracao()
    fontes = {f["jid"] for f in dados["grupos_fonte"]}

    assert not fontes & {g["jid"] for g in dados["grupos_espelho"]}


def test_nenhum_espelho_aparece_duas_vezes():
    jids = [g["jid"] for g in configuracao()["grupos_espelho"]]

    assert len(jids) == len(set(jids))


def test_repasse_por_tema_tem_cota_no_geral_e_espera_o_intervalo():
    for grupo in por_tema():
        cota = grupo.get("geral_por_hora")
        assert type(cota) is int and cota > 0, grupo["nome"]
        # So o repasse de destino fixo pode sair sem esperar o intervalo do grupo.
        assert "sem_intervalo" not in grupo, grupo["nome"]


def test_opcoes_do_repasse_por_tema_sao_validas():
    for grupo in por_tema():
        if "titulo_na_linha" in grupo:
            linha = grupo["titulo_na_linha"]
            assert type(linha) is int and linha >= 1, grupo["nome"]
        if "encurtadores" in grupo:
            dominios = grupo["encurtadores"]
            assert isinstance(dominios, list), grupo["nome"]
            for dominio in dominios:
                assert isinstance(dominio, str), grupo["nome"]
                assert DOMINIO.fullmatch(dominio), grupo["nome"]
