"""O post termina no nosso link: nada que o modelo invente sai junto.

Medido em producao em 29/11/2026: 1.051 de 1.354 posts da Amazon em 30 dias
tinham linha a mais depois do link, e alguns convidavam para outro grupo com um
endereco inventado ("chat.whatsapp.com/ExemploGrupoComunidade"). A causa: o
prompt pede uma "divulgacao obrigatoria" e a Amazon nao tem nenhuma, entao o
modelo criava a sua.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo import copywriter  # noqa: E402
from promo.models import Offer, ScoredOffer  # noqa: E402

TITULO = "Desodorante Feel Free Zero Sem Aluminio 150ml"
AMAZON = "https://www.amazon.com.br/dp/B08T4BF5VX?tag=comunidaded00-20"
MELI = "https://meli.la/1hA9bjf"


def pontuada(source: str = "amazon") -> ScoredOffer:
    oferta = Offer(
        source=source,
        external_id="B08T4BF5VX",
        title=TITULO,
        price=8.99,
        url="https://www.amazon.com.br/dp/B08T4BF5VX",
        original_price=15.0,
    )
    return ScoredOffer(
        offer=oferta,
        baseline=15.0,
        discount_pct=40.0,
        observations=0,
        lowest_ever=False,
        verified=False,
    )


def post(link: str, *depois: str, antes: tuple[str, ...] = ()) -> str:
    linhas = ["CHEIRO BOM POR POUCO", "", TITULO, "", "Por *R$ 8,99*", ""]
    linhas += [*antes, link, "", *depois]
    return "\n".join(linhas)


def escrever(monkeypatch, texto: str, link: str, source: str = "amazon") -> str:
    redator = copywriter.Copywriter(client=object())
    resposta = SimpleNamespace(text=texto, candidates=[])
    monkeypatch.setattr(redator, "_generate", lambda *a, **k: resposta)
    return redator.write(pontuada(source), link)


@pytest.mark.parametrize(
    "inventado",
    [
        "Achados do Meia Noite. Entre no grupo: https://comunidadedochat.com.br/entrar",
        "Participe: https://chat.whatsapp.com/ExemploGrupoComunidade",
        "Compartilhe o canal: t.me/comunidadedescontos",
        "Somos o grupo mais rapido do WhatsApp. Nao somos loja.",
        "Os links geram comissoes que mantem a comunidade.",
    ],
    ids=["dominio", "whatsapp", "telegram", "sem link", "divulgacao inventada"],
)
def test_post_da_amazon_termina_no_nosso_link(monkeypatch, inventado):
    texto = escrever(monkeypatch, post(AMAZON, inventado), AMAZON)

    assert texto.rstrip().endswith(AMAZON)
    assert inventado not in texto


def test_no_mercado_livre_fica_so_a_divulgacao_depois_do_link(monkeypatch):
    gerado = post(MELI, "· afiliado", "Entre no grupo: https://t.me/outro")

    texto = escrever(monkeypatch, gerado, MELI, "mercadolivre")

    assert texto.rstrip().endswith(f"{MELI}\n· afiliado")
    assert "t.me" not in texto


@pytest.mark.parametrize(
    "linha",
    [
        "Entre no grupo: https://t.me/comunidadedochat",
        "Mais ofertas em www.outrogrupo.com.br",
        "chat.whatsapp.com/G5v38YtmP9x941v1Y85a7E",
        "Chama no wa.me/5581999999999",
    ],
    ids=["https", "www", "convite sem https", "wa.me"],
)
def test_endereco_alheio_antes_do_link_tambem_sai(monkeypatch, linha):
    texto = escrever(monkeypatch, post(AMAZON, antes=(linha, "")), AMAZON)

    assert linha not in texto
    assert "Por *R$ 8,99*" in texto and AMAZON in texto


def test_o_resto_do_post_continua_inteiro(monkeypatch):
    gerado = post(AMAZON, antes=("Use o cupom: DEZ 🎟️", ""))

    texto = escrever(monkeypatch, gerado, AMAZON)

    assert texto.rstrip() == gerado.rstrip()


def test_sem_o_nosso_link_o_texto_e_recusado(monkeypatch):
    """Quem chama cai no texto padrao, que sempre leva o link."""
    sem_link = post("https://www.amazon.com.br/dp/B08T4BF5VX")

    with pytest.raises(RuntimeError, match="link"):
        escrever(monkeypatch, sem_link, AMAZON)


def test_o_prompt_diz_que_nao_ha_divulgacao_na_amazon():
    fatos = copywriter._facts(pontuada("amazon"), AMAZON)

    assert "Divulgacao: NAO ha" in fatos


def test_o_prompt_do_mercado_livre_continua_pedindo_a_divulgacao():
    fatos = copywriter._facts(pontuada("mercadolivre"), MELI)

    assert "Divulgacao obrigatoria (copie literalmente): · afiliado" in fatos
    assert "Divulgacao: NAO ha" not in fatos
