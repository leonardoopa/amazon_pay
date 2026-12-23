"""O Link Builder nao insiste com uma sessao que o ML recusou.

Medido na producao em 22/12/2026: o ultimo link novo foi criado em 05/12, e o
log das 24 horas seguintes tinha 2.268 `createLink recusou: Unauthorized`. Cada
oferta repetia tres requisicoes (POST, pagina do painel de 770 KB, POST) com o
cookie de afiliado, porque a sessao recusada so ficava anotada na instancia, e
`build_sources` cria uma instancia nova a cada rodada.
"""

from __future__ import annotations

import logging

import httpx
import pytest

from promo.config import MercadoLivreConfig
from promo.models import Offer
from promo.sources import ml_linkbuilder
from promo.sources.ml_linkbuilder import PAINEL, LinkBuilder, SessionExpired
from promo.sources.mercadolivre import MercadoLivre

PAGINA = (
    '<html><head><meta name="csrf-token" content="NXj1Fbgu-OKLXUalWJhLM2O4TVmLHXO0FCIY"/>'
    "</head><body>painel</body></html>"
)
PAGINA_LOGIN = "<html><head><title>Entre na sua conta</title></head></html>"
PRODUTO = "https://www.mercadolivre.com.br/p/MLB19592785"
CURTO = "https://meli.la/2DBDd4o"
COOKIE = "ssid=cookie-recusado"
OUTRO_COOKIE = "ssid=cookie-recapturado"


class Painel:
    """Painel de mentira que conta cada requisicao e responde como o do ML."""

    def __init__(self, createlink=401, pagina=(200, PAGINA)) -> None:
        self.createlink = createlink
        self.pagina = pagina
        self.requisicoes = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requisicoes += 1
        if str(request.url) == PAINEL:
            status, texto = self.pagina
            return httpx.Response(status, text=texto)
        if self.createlink == 200:
            return httpx.Response(
                200,
                json={
                    "status": 200,
                    "urls": [{"origin_url": PRODUTO, "short_url": CURTO}],
                },
            )
        return httpx.Response(self.createlink, json={"message": "Unauthorized"})


def construir(painel: Painel, cookie: str = COOKIE) -> LinkBuilder:
    builder = LinkBuilder(cookie, "tagdele")
    builder._client = httpx.Client(
        transport=httpx.MockTransport(painel),
        headers={"cookie": cookie},
        follow_redirects=True,
    )
    return builder


@pytest.fixture
def relogio(monkeypatch):
    """Relogio do bloqueio na mao do teste, em segundos."""
    agora = {"t": 1000.0}
    monkeypatch.setattr(ml_linkbuilder, "_relogio", lambda: agora["t"], raising=False)
    return agora


def test_sessao_recusada_para_de_pedir_ate_na_instancia_nova(relogio):
    painel = Painel(createlink=401)

    with pytest.raises(SessionExpired, match="ML_AFFILIATE_COOKIE"):
        construir(painel).create([PRODUTO])
    gastas = painel.requisicoes

    # Rodada seguinte: instancia nova, mesmo cookie. Nada sai.
    with pytest.raises(ml_linkbuilder.SessaoSuspensa):
        construir(painel).create([PRODUTO])

    assert painel.requisicoes == gastas


def test_pagina_de_login_tambem_deixa_o_cookie_em_pausa(relogio):
    painel = Painel(pagina=(200, PAGINA_LOGIN))

    with pytest.raises(SessionExpired):
        construir(painel).create([PRODUTO])
    gastas = painel.requisicoes

    with pytest.raises(ml_linkbuilder.SessaoSuspensa):
        construir(painel).create([PRODUTO])

    assert painel.requisicoes == gastas


def test_cookie_recapturado_nao_espera_a_pausa(relogio):
    with pytest.raises(SessionExpired):
        construir(Painel(createlink=401)).create([PRODUTO])

    novo = Painel(createlink=200)
    resultado = construir(novo, cookie=OUTRO_COOKIE).create([PRODUTO])

    assert resultado.links == {PRODUTO: CURTO}


def test_passada_a_pausa_uma_sonda_vai_e_o_acerto_libera(relogio, monkeypatch):
    monkeypatch.setenv("ML_BLOQUEIO_PAUSA_MINUTOS", "10")
    with pytest.raises(SessionExpired):
        construir(Painel(createlink=401)).create([PRODUTO])

    relogio["t"] += 9 * 60
    with pytest.raises(ml_linkbuilder.SessaoSuspensa):
        construir(Painel(createlink=200)).create([PRODUTO])

    relogio["t"] += 2 * 60
    voltou = Painel(createlink=200)
    assert construir(voltou).create([PRODUTO]).links == {PRODUTO: CURTO}

    # A sonda foi aceita: as chamadas seguintes saem sem esperar.
    assert construir(voltou).create([PRODUTO]).links == {PRODUTO: CURTO}


def test_sonda_recusada_comeca_outra_pausa(relogio, monkeypatch):
    monkeypatch.setenv("ML_BLOQUEIO_PAUSA_MINUTOS", "10")
    with pytest.raises(SessionExpired):
        construir(Painel(createlink=401)).create([PRODUTO])

    relogio["t"] += 11 * 60
    with pytest.raises(SessionExpired):
        construir(Painel(createlink=401)).create([PRODUTO])

    relogio["t"] += 5 * 60
    painel = Painel(createlink=200)
    with pytest.raises(ml_linkbuilder.SessaoSuspensa):
        construir(painel).create([PRODUTO])
    assert painel.requisicoes == 0


def test_painel_com_erro_de_servidor_nao_deixa_o_cookie_em_pausa(relogio):
    with pytest.raises(SessionExpired):
        construir(Painel(pagina=(500, "boom"))).create([PRODUTO])

    painel = Painel(createlink=200)
    assert construir(painel).create([PRODUTO]).links == {PRODUTO: CURTO}


# ---------- o que a oferta e o log veem ----------


def oferta() -> Offer:
    return Offer(
        source="mercadolivre",
        external_id="MLB19592785",
        title="Whey",
        price=100.0,
        url=PRODUTO,
    )


def fonte_com(painel: Painel, tmp_path, monkeypatch) -> MercadoLivre:
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    from promo.db import init_db

    init_db()
    config = MercadoLivreConfig(
        client_id="1",
        client_secret="2",
        redirect_uri="https://example.com/callback",
        site_id="MLB",
        affiliate_cookie=COOKIE,
        affiliate_tag="tagdele",
    )
    fonte = MercadoLivre(config)
    fonte._builder = construir(painel)
    return fonte


def test_oferta_segue_sem_link_e_sem_aviso_por_oferta(
    relogio, tmp_path, monkeypatch, caplog
):
    painel = Painel(createlink=401)
    fonte = fonte_com(painel, tmp_path, monkeypatch)
    assert fonte.affiliate_url(oferta()) is None  # a que descobriu a recusa
    gastas = painel.requisicoes

    caplog.clear()
    with caplog.at_level(logging.DEBUG, logger="promo"):
        for _ in range(5):
            assert fonte.affiliate_url(oferta()) is None

    assert painel.requisicoes == gastas
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_recusa_avisa_uma_vez_como_erro_e_diz_o_que_fazer(
    relogio, tmp_path, monkeypatch, caplog
):
    fonte = fonte_com(Painel(createlink=401), tmp_path, monkeypatch)

    with caplog.at_level(logging.ERROR, logger="promo"):
        fonte.affiliate_url(oferta())
        fonte.affiliate_url(oferta())

    erros = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(erros) == 1
    assert "ML_AFFILIATE_COOKIE" in erros[0]
    assert "COOKIE" in erros[0] and "ssid=" not in erros[0]
