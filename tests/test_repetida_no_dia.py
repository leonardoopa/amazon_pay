"""Um grupo nao recebe a mesma publicacao duas vezes no dia.

Regra do dono, 29/11/2026: o mesmo produto so sai de novo NO MESMO grupo, no
mesmo dia, se estiver mais barato. Outros grupos nao contam. O espelho copia
tudo o que o grupo dele postar, mas o que ele publica conta contra o que o bot
mandaria depois.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo import db, pipeline  # noqa: E402
from promo.models import Offer  # noqa: E402

AGORA = datetime(2026, 11, 29, 15, 0, tzinfo=UTC)
ESPORTES = "esportes@g.us"
AIR_FRYER = "Fritadeira Air Fryer Mondial Family 4L Preta"


@pytest.fixture(autouse=True)
def relogio(monkeypatch):
    """O dia dos testes e fixo: perto da meia-noite eles nao mudam de ideia."""
    monkeypatch.setattr(db, "now", lambda: AGORA)


def oferta(external_id="B0AIRFRYER", titulo=AIR_FRYER, preco=100.0) -> Offer:
    return Offer(
        source="amazon",
        external_id=external_id,
        title=titulo,
        price=preco,
        url=f"https://www.amazon.com.br/dp/{external_id}",
        original_price=250.0,
    )


def post(conn, o, preco=None, grupo="", horas_atras=None, prioridade=0) -> int:
    """Um post na fila; com `horas_atras`, ja enviado ha esse tempo."""
    db.record_offer(conn, o)
    preco = o.price if preco is None else preco
    numero = db.create_post(
        conn,
        o.product_id,
        preco,
        250.0,
        40.0,
        "texto",
        grupo_jid=grupo,
        prioridade=prioridade,
    )
    quando = (AGORA - timedelta(hours=horas_atras or 0)).isoformat()
    conn.execute(
        "UPDATE posts SET created_at = ?, sent_at = ?, status = ? WHERE id = ?",
        (
            quando,
            None if horas_atras is None else quando,
            "pending" if horas_atras is None else "sent",
            numero,
        ),
    )
    return numero


def status(conn, numero) -> str:
    return conn.execute("SELECT status FROM posts WHERE id = ?", (numero,)).fetchone()[0]


# ---------- a trava de quem envia ----------


@pytest.mark.parametrize(
    "preco, esperado",
    [(100.0, "expired"), (110.0, "expired"), (99.0, "pending")],
    ids=["mesmo preco", "mais caro", "mais barato"],
)
def test_no_mesmo_dia_so_volta_se_estiver_mais_barato(
    banco_em_memoria, preco, esperado
):
    post(banco_em_memoria, oferta(), horas_atras=3)
    novo = post(banco_em_memoria, oferta(), preco=preco)

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, novo) == esperado


def test_compara_com_o_menor_preco_ja_enviado_no_dia(banco_em_memoria):
    post(banco_em_memoria, oferta(), preco=100.0, horas_atras=5)
    post(banco_em_memoria, oferta(), preco=80.0, horas_atras=3)
    novo = post(banco_em_memoria, oferta(), preco=90.0)

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, novo) == "expired"


def test_outro_grupo_pode_receber_a_mesma_publicacao(banco_em_memoria):
    post(banco_em_memoria, oferta(), horas_atras=1)
    no_esportes = post(banco_em_memoria, oferta(), grupo=ESPORTES)

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, no_esportes) == "pending"


def test_no_dia_seguinte_pode_sair_de_novo(banco_em_memoria):
    post(banco_em_memoria, oferta(), horas_atras=20)  # 19h da vespera
    novo = post(banco_em_memoria, oferta())

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, novo) == "pending"


@pytest.mark.parametrize(
    "precos, fica",
    [((100.0, 100.0), 0), ((100.0, 90.0), 1), ((90.0, 100.0), 0)],
    ids=["iguais: o mais antigo", "o segundo e mais barato", "o primeiro e"],
)
def test_dois_na_fila_sai_um_so_o_mais_barato(banco_em_memoria, precos, fica):
    numeros = [post(banco_em_memoria, oferta(), preco=p) for p in precos]

    db.expirar_repetidos(banco_em_memoria)

    situacao = [status(banco_em_memoria, n) for n in numeros]
    assert situacao[fica] == "pending"
    assert situacao[1 - fica] == "expired"


def test_outro_anuncio_com_o_mesmo_titulo_e_a_mesma_publicacao(banco_em_memoria):
    post(banco_em_memoria, oferta("B0UM", AIR_FRYER + " - R$ 100"), horas_atras=1)
    outro = post(banco_em_memoria, oferta("B0DOIS", AIR_FRYER + " - R$ 110,90", 110.9))

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, outro) == "expired"


@pytest.mark.parametrize(
    "um, outro",
    [
        ("Smart TV LG 50 polegadas UA75 4K", "Smart TV LG 50 polegadas QNED70 4K"),
        ("vendido e entregue pela amazon", "vendido e entregue pela amazon"),
        ("Perfume Masculino", "Perfume Masculino"),
    ],
    ids=["outro modelo", "titulo que nao e nome", "titulo curto demais"],
)
def test_titulo_que_nao_garante_o_mesmo_produto_nao_barra(banco_em_memoria, um, outro):
    post(banco_em_memoria, oferta("B0UM", um), horas_atras=1)
    novo = post(banco_em_memoria, oferta("B0DOIS", outro))

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, novo) == "pending"


def test_o_espelho_nunca_e_barrado(banco_em_memoria):
    post(banco_em_memoria, oferta(), grupo=ESPORTES, horas_atras=1, prioridade=2)
    espelhado = post(banco_em_memoria, oferta(), grupo=ESPORTES, prioridade=2)

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, espelhado) == "pending"


@pytest.mark.parametrize("horas_atras", [1, None], ids=["ja enviado", "na fila"])
def test_o_que_o_espelho_publica_conta_contra_o_bot(banco_em_memoria, horas_atras):
    post(
        banco_em_memoria,
        oferta(),
        grupo=ESPORTES,
        horas_atras=horas_atras,
        prioridade=2,
    )
    do_bot = post(banco_em_memoria, oferta(), grupo=ESPORTES)

    db.expirar_repetidos(banco_em_memoria)

    assert status(banco_em_memoria, do_bot) == "expired"


# ---------- os dois caminhos de envio passam pela trava ----------


class Entrega:
    def __init__(self):
        self.enviados = []

    def send_post(self, texto, imagem=None, para=None):
        self.enviados.append(texto)


def test_a_entrega_continua_nao_manda_o_repetido(banco_em_memoria):
    post(banco_em_memoria, oferta(), horas_atras=2)
    repetido = post(banco_em_memoria, oferta())
    entrega = Entrega()

    pipeline.drip_once(entrega)

    assert entrega.enviados == []
    assert status(banco_em_memoria, repetido) == "expired"


def test_a_drenagem_da_rodada_nao_manda_o_repetido(monkeypatch, banco_em_memoria):
    entrega = Entrega()
    monkeypatch.setattr(pipeline, "build_delivery", lambda: entrega)
    pipeline._DRENAGEM_CONTINUA.clear()
    post(banco_em_memoria, oferta(), horas_atras=2)
    repetido = post(banco_em_memoria, oferta())

    pipeline.flush_pending(100.0, sleep=lambda s: None)

    assert entrega.enviados == []
    assert status(banco_em_memoria, repetido) == "expired"


# ---------- a rodada deixa passar o que ficou mais barato hoje ----------


class FonteFalsa:
    name = "amazon"

    def affiliate_url(self, offer):
        return f"https://nosso.link/{offer.external_id}"


class Redator:
    def write(self, scored, link, cupom, recentes, final):
        return f"{scored.offer.title} R$ {scored.offer.price}\n{link}"


@pytest.fixture
def rodada(monkeypatch, banco_em_memoria):
    monkeypatch.delenv("MAX_DO_GERAL_POR_HORA", raising=False)
    monkeypatch.setenv("REPOST_COOLDOWN_DAYS", "1")
    monkeypatch.setattr(pipeline, "build_sources", lambda: [FonteFalsa()])
    monkeypatch.setattr(pipeline, "Copywriter", Redator)
    monkeypatch.setattr(pipeline, "cupons_vigentes", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "load_exclude", lambda *a, **k: [])
    monkeypatch.setattr(pipeline, "flush_pending", lambda *a, **k: 0.0)
    casa = pipeline.GrupoDestino("casa@g.us", "Casa", temas=("air fryer",))
    monkeypatch.setattr(
        pipeline,
        "load_grupos",
        lambda *a, **k: [pipeline.GrupoDestino("", "Geral"), casa],
    )
    pipeline._VISTOS_EM_OUTRO_GRUPO.clear()

    def rodar(o, de_grupo_fonte=False):
        if de_grupo_fonte:
            pipeline._VISTOS_EM_OUTRO_GRUPO.add(o.external_id)
        monkeypatch.setattr(pipeline, "collect", lambda *a, **k: [o])
        pipeline.run()
        return sorted(
            (linha[0], linha[1])
            for linha in banco_em_memoria.execute(
                "SELECT grupo_jid, price FROM posts WHERE status = 'pending'"
            )
        )

    yield rodar
    pipeline._VISTOS_EM_OUTRO_GRUPO.clear()


@pytest.mark.parametrize("de_grupo_fonte", [False, True], ids=["nossa", "de grupo"])
@pytest.mark.parametrize("horas_atras", [0.2, 3], ids=["ha 12 min", "ha 3 h"])
def test_mais_barato_no_mesmo_dia_sai_de_novo(
    banco_em_memoria, rodada, horas_atras, de_grupo_fonte
):
    """Um centavo a menos ja e mais barato: nao precisa cair 10%."""
    for grupo in ("", "casa@g.us"):
        post(banco_em_memoria, oferta(), grupo=grupo, horas_atras=horas_atras)

    posts = rodada(oferta(preco=99.0), de_grupo_fonte)

    assert posts == [("", 99.0), ("casa@g.us", 99.0)]


@pytest.mark.parametrize("de_grupo_fonte", [False, True], ids=["nossa", "de grupo"])
def test_pelo_mesmo_preco_nao_sai_de_novo(banco_em_memoria, rodada, de_grupo_fonte):
    for grupo in ("", "casa@g.us"):
        post(banco_em_memoria, oferta(), grupo=grupo, horas_atras=3)

    assert rodada(oferta(), de_grupo_fonte) == []
