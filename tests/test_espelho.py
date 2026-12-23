"""O espelho: a publicacao do grupo-fonte sai igual no nosso, com o nosso link."""

from __future__ import annotations

import logging
import time
from datetime import timedelta

import pytest
from conftest import ContextoDeConexao

from promo import espelho
from promo.db import PRIORIDADE_ESPELHO, create_post, now, pending_posts
from promo.pipeline import GrupoDestino
from promo.sources import grupo_wa
from promo.sources.grupo_wa import Pista

DESTINO = "120363411852739657@g.us"
ESPELHO = {"nome": "Radar", "jid": "1@g.us", "destino": DESTINO}

TEXTO = (
    "*KIT 4 SHORTS DRI-FIT* [masculino]\n\n"
    "De: ~R$ 141~\n🔥🔥 Por: *R$ 79*\n\n"
    "📏 Tamanhos: P, G, GG\n\n"
    "👉 Link para compra: https://meli.la/2ihU8vq\n\n"
    "Selecione a loja AGSTORE"
)

NOSSO = "https://meli.la/NOSSO"


def mensagem(texto=TEXTO, id_msg="AAA", idade=60, foto=True):
    conteudo = {"imageMessage": {"caption": texto}} if foto else {"conversation": texto}
    return {
        "key": {"id": id_msg},
        "messageTimestamp": int(time.time()) - idade,
        "message": conteudo,
    }


class Resultado:
    def __init__(self, links=None, recusados=None):
        self.links = links or {}
        self.recusados = recusados or {}


class Builder:
    def __init__(self, recusa=None, quebra=False):
        self.recusa, self.quebra, self.pedidos = recusa, quebra, []

    def create(self, urls):
        self.pedidos += urls
        if self.quebra:
            raise RuntimeError("painel fora")
        if self.recusa:
            return Resultado(recusados={u: self.recusa for u in urls})
        return Resultado(links={u: NOSSO for u in urls})


@pytest.fixture
def cenario(banco_em_memoria, monkeypatch):
    """Um grupo espelhado, a rede trocada por dubles, o banco em memoria."""
    estado = {"mensagens": [mensagem()], "builder": Builder(), "foto": "/f/AAA.jpg"}
    for modulo in ("promo.espelho", "promo.sources.affiliate"):
        monkeypatch.setattr(
            f"{modulo}.connect", lambda: ContextoDeConexao(banco_em_memoria)
        )
    monkeypatch.setattr(espelho, "load_espelhos", lambda: [ESPELHO])
    monkeypatch.setattr(espelho, "em_horario_silencioso", lambda: False)
    monkeypatch.setattr(espelho, "_config_da_evolution", lambda: _Config())
    monkeypatch.setattr(espelho, "ler_mensagens", lambda *a: estado["mensagens"])
    monkeypatch.setattr(espelho, "baixar_foto", lambda *a: estado["foto"])
    monkeypatch.setattr(espelho, "_link_builder", lambda: estado["builder"])
    monkeypatch.setattr(
        espelho,
        "produto_do_link",
        lambda url: Pista(
            external_id="MLB1234567",
            titulo="Kit 4 Shorts",
            origem="",
            url="https://www.mercadolivre.com.br/kit/p/MLB1234567",
        ),
    )
    # Como em producao: sem isto o banco de teste aceita link de produto que nao existe.
    banco_em_memoria.execute("PRAGMA foreign_keys = ON")
    estado["conn"] = banco_em_memoria
    return estado


class _Config:
    base_url = "http://evolution"
    instance = "i"
    api_key = "k"


def posts(estado):
    return estado["conn"].execute("SELECT * FROM posts ORDER BY id").fetchall()


def test_texto_e_foto_iguais_com_o_nosso_link_e_prioridade_maxima(cenario):
    assert espelho.espelhar() == 1

    (post,) = posts(cenario)
    assert post["copy"] == TEXTO.replace("https://meli.la/2ihU8vq", NOSSO)
    assert post["image_url"] == "/f/AAA.jpg"
    assert post["grupo_jid"] == DESTINO
    assert post["prioridade"] == PRIORIDADE_ESPELHO > 1
    assert post["price"] == 79
    assert post["product_id"] == "mercadolivre:MLB1234567"
    assert cenario["builder"].pedidos == [
        "https://www.mercadolivre.com.br/kit/p/MLB1234567"
    ]


def test_nao_grava_historico_de_preco(cenario):
    espelho.espelhar()
    total = cenario["conn"].execute("SELECT COUNT(*) FROM price_history").fetchone()[0]
    assert total == 0


def test_a_mesma_mensagem_sai_uma_vez_so(cenario):
    espelho.espelhar()
    assert espelho.espelhar() == 0
    assert len(posts(cenario)) == 1


def test_o_mesmo_produto_em_mensagem_nova_espera_2_horas(cenario):
    espelho.espelhar()
    cenario["mensagens"] = [mensagem(id_msg="BBB")]
    assert espelho.espelhar() == 0

    enviado = (now() - timedelta(hours=3)).isoformat()
    cenario["conn"].execute(
        "UPDATE posts SET status = 'sent', sent_at = ?, created_at = ?",
        (enviado, enviado),
    )
    cenario["mensagens"] = [mensagem(id_msg="CCC")]
    assert espelho.espelhar() == 1


def test_mensagem_velha_fica_de_fora(cenario):
    cenario["mensagens"] = [mensagem(idade=61 * 60)]
    assert espelho.espelhar() == 0


def test_sai_na_ordem_em_que_postaram(cenario):
    cenario["mensagens"] = [
        mensagem(id_msg="NOVA", idade=10),
        mensagem(texto="VELHA https://meli.la/x", id_msg="VELHA", idade=500),
    ]
    espelho.espelhar()
    assert posts(cenario)[0]["copy"] == f"VELHA {NOSSO}"


def test_troca_o_link_sem_comer_a_pontuacao(cenario):
    cenario["mensagens"] = [
        mensagem(texto="*corre* (meli.la/abc). *https://meli.la/z*")
    ]
    espelho.espelhar()
    assert posts(cenario)[0]["copy"] == f"*corre* ({NOSSO}). *{NOSSO}*"


def test_amazon_leva_a_nossa_tag(cenario, monkeypatch):
    monkeypatch.setattr(espelho, "amazon_partner_tag", lambda: "nossa-20")
    monkeypatch.setattr(espelho, "asin_do_link", lambda url: "B0ABCDEF12")
    cenario["mensagens"] = [mensagem(texto="Tenis https://amzn.to/abc")]
    assert espelho.espelhar() == 1
    assert posts(cenario)[0]["copy"] == (
        "Tenis https://www.amazon.com.br/dp/B0ABCDEF12?tag=nossa-20"
    )


@pytest.mark.parametrize(
    "texto",
    [
        "Tenis https://www.netshoes.com.br/p/1",
        "Tenis https://meli.la/ok e entre https://chat.whatsapp.com/XYZ",
        "Tenis meli.la/ok e www.lojaqualquer.com/x",
        "Bom dia, grupo!",
    ],
)
def test_o_que_nao_vira_link_nosso_nao_sai(cenario, texto, caplog):
    cenario["mensagens"] = [mensagem(texto=texto)]
    assert espelho.espelhar() == 0
    assert posts(cenario) == []
    assert "nao espelhada" in caplog.text


def test_recusa_do_programa_nao_sai_nem_tenta_de_novo(cenario):
    cenario["builder"] = Builder(recusa="inelegivel")
    assert espelho.espelhar() == 0
    cenario["builder"] = Builder()
    assert espelho.espelhar() == 0


@pytest.mark.parametrize("falha", ["builder", "foto"])
def test_falha_passageira_tenta_na_proxima(cenario, falha):
    if falha == "builder":
        cenario["builder"] = Builder(quebra=True)
    else:
        cenario["foto"] = ""
    assert espelho.espelhar() == 0
    cenario.update(builder=Builder(), foto="/f/AAA.jpg")
    assert espelho.espelhar() == 1


FOTO_DA_PAGINA = "https://http2.mlstatic.com/D_NQ_NP_1-MLB1234567-F.jpg"


def test_mensagem_sem_foto_leva_a_foto_da_pagina_do_produto(cenario, monkeypatch):
    monkeypatch.setattr(
        espelho,
        "produto_do_link",
        lambda url: Pista(
            external_id="MLB1234567",
            titulo="Kit 4 Shorts",
            origem="",
            url="https://www.mercadolivre.com.br/kit/p/MLB1234567",
            imagem=FOTO_DA_PAGINA,
        ),
    )
    cenario["mensagens"] = [mensagem(foto=False)]
    assert espelho.espelhar() == 1
    assert posts(cenario)[0]["image_url"] == FOTO_DA_PAGINA


def test_mensagem_sem_foto_leva_a_foto_guardada_do_produto(cenario):
    cenario["conn"].execute(
        "INSERT INTO products (id, source, external_id, title, url, image_url,"
        " first_seen_at, last_seen_at) VALUES ('mercadolivre:MLB1234567',"
        " 'mercadolivre', 'MLB1234567', 'Kit 4 Shorts', 'https://ml/MLB1234567',"
        " 'https://http2.mlstatic.com/guardada.jpg', '2026-12-01', '2026-12-01')"
    )
    cenario["mensagens"] = [mensagem(foto=False)]
    assert espelho.espelhar() == 1
    assert posts(cenario)[0]["image_url"] == "https://http2.mlstatic.com/guardada.jpg"


@pytest.mark.parametrize(
    "existe, esperada",
    [(True, "https://m.media-amazon.com/images/P/B0ABCDEF12.jpg"), (False, None)],
)
def test_amazon_sem_foto_leva_a_foto_do_asin_quando_ela_existe(
    cenario, monkeypatch, existe, esperada
):
    monkeypatch.setattr(espelho, "amazon_partner_tag", lambda: "nossa-20")
    monkeypatch.setattr(espelho, "asin_do_link", lambda url: "B0ABCDEF12")
    monkeypatch.setattr(espelho, "foto_existe", lambda asin: existe)
    cenario["mensagens"] = [mensagem(texto="Tenis https://amzn.to/abc", foto=False)]
    assert espelho.espelhar() == 1
    assert posts(cenario)[0]["image_url"] == esperada


def test_foto_do_grupo_vence_a_do_produto(cenario, monkeypatch):
    monkeypatch.setattr(
        espelho,
        "produto_do_link",
        lambda url: Pista(
            external_id="MLB1234567",
            titulo="Kit 4 Shorts",
            origem="",
            url="https://www.mercadolivre.com.br/kit/p/MLB1234567",
            imagem=FOTO_DA_PAGINA,
        ),
    )
    assert espelho.espelhar() == 1
    assert posts(cenario)[0]["image_url"] == "/f/AAA.jpg"


def test_sem_foto_na_mensagem_nem_no_produto_sai_sem_foto(cenario):
    cenario["mensagens"] = [mensagem(foto=False)]
    assert espelho.espelhar() == 1
    assert posts(cenario)[0]["image_url"] is None


def test_reacao_e_ignorada(cenario):
    cenario["mensagens"] = [
        {
            "key": {"id": "R"},
            "messageTimestamp": int(time.time()),
            "message": {"reactionMessage": {"text": "👍"}},
        }
    ]
    assert espelho.espelhar() == 0


def test_tira_da_fila_o_mesmo_produto_que_o_bot_ia_mandar(cenario):
    conn = cenario["conn"]
    conn.execute(
        "INSERT INTO products (id, source, external_id, title, url, first_seen_at,"
        " last_seen_at) VALUES ('mercadolivre:MLB1234567','mercadolivre',"
        "'MLB1234567','t','u','x','x')"
    )
    nosso = create_post(
        conn, "mercadolivre:MLB1234567", 80, 80, 0, "nosso", grupo_jid=DESTINO
    )
    geral = create_post(conn, "mercadolivre:MLB1234567", 80, 80, 0, "geral")
    espelho.espelhar()
    status = {p["id"]: p["status"] for p in posts(cenario)}
    assert status[nosso] == "expired"
    assert status[geral] == "pending"


def test_passa_na_frente_na_fila(cenario):
    conn = cenario["conn"]
    conn.execute(
        "INSERT INTO products (id, source, external_id, title, url, first_seen_at,"
        " last_seen_at) VALUES ('p','mercadolivre','p','t','u','x','x')"
    )
    create_post(conn, "p", 1, 1, 0, "repasse", grupo_jid=DESTINO, prioridade=1)
    espelho.espelhar()
    assert pending_posts(conn)[0]["prioridade"] == PRIORIDADE_ESPELHO


def test_silencio_nao_le_nada(cenario, monkeypatch):
    monkeypatch.setattr(espelho, "em_horario_silencioso", lambda: True)
    assert espelho.espelhar() == 0


def test_leitor_abre_a_mensagem_temporaria(monkeypatch):
    embrulhada = {
        "key": {"id": "E"},
        "message": {
            "ephemeralMessage": {"message": {"imageMessage": {"caption": "oi"}}}
        },
    }

    class Resposta:
        def raise_for_status(self):
            pass

        def json(self):
            return {"messages": {"records": [embrulhada]}}

    class Cliente:
        def __init__(self, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **kw):
            return Resposta()

    monkeypatch.setattr(grupo_wa.httpx, "Client", Cliente)
    (registro,) = grupo_wa.ler_mensagens("http://e", "i", "k", "1@g.us")
    assert grupo_wa.tem_foto(registro)
    assert grupo_wa._texto_da_mensagem(registro) == "oi"


def test_o_watchlist_real_espelha_o_radar_no_esportes():
    grupo = {g["jid"]: g for g in espelho.load_espelhos()}["120363416567666242@g.us"]
    assert grupo["destino"] == DESTINO
    from promo.pipeline import load_grupos_fonte

    assert grupo["jid"] not in {f["jid"] for f in load_grupos_fonte()}


def test_o_watchlist_real_espelha_o_maeno_no_perfumes():
    """Pedido do dono em 29/11/2026: tudo o que o Maeno posta sai igual no nosso
    grupo de Perfumes. Espelhado, ele deixa de ser fonte, senao a mesma oferta
    sairia tambem com o nosso texto."""
    grupo = {g["jid"]: g for g in espelho.load_espelhos()}["120363407739006870@g.us"]
    assert grupo["destino"] == "120363410705315454@g.us"
    from promo.pipeline import load_grupos_fonte

    assert grupo["jid"] not in {f["jid"] for f in load_grupos_fonte()}


def test_anuncio_sem_cartao_usa_o_endereco_do_proprio_id(monkeypatch):
    """Pagina cujo og:title vem com o preco no fim: o cartao nao e achado, e o
    endereco sai do href que carrega o ID do anuncio. O href de OUTRO anuncio,
    da vitrine, nao serve."""
    html = (
        '<head><meta property="og:title" content="Camiseta X - R$ 79"></head>'
        '<body>{"item_id":"MLB2222397098"}'
        '<a href="https://produto.mercadolivre.com.br/MLB-4085597457-outra-_JM">o</a>'
        '<a href="https://produto.mercadolivre.com.br/MLB-2222397098-camiseta-_JM'
        '?searchVariation=1">c</a></body>'
    )
    transporte = grupo_wa.httpx.MockTransport(
        lambda req: grupo_wa.httpx.Response(200, text=html)
    )
    real = grupo_wa.httpx.Client
    monkeypatch.setattr(
        grupo_wa.httpx, "Client", lambda **kw: real(transport=transporte, **kw)
    )
    pista = grupo_wa.produto_do_link("https://meli.la/x")
    assert pista.url == (
        "https://produto.mercadolivre.com.br/MLB-2222397098-camiseta-_JM"
    )


# ---------- grupo com encurtador e convite proprios (Beleza da Luh) ----------

MULHERES = "120363428560546806@g.us"
LUH = {
    "nome": "Luh",
    "jid": "2@g.us",
    "destino": MULHERES,
    "encurtadores": ["promosdele.com", "promosdaluh.com"],
    "convite_deles": ["promosdaluh.com/bio"],
}
CONVITE = "https://comunidade.exemplo/entrar/?de=post"
LINK_DELA = "https://promosdele.com/p/i6nnx6/?m=luh&a=beleza"
# Como chega de verdade: caracteres invisiveis no nome e no meio dos precos.
TEXTO_LUH = (
    "Floratta Flores Secretas 75ml⁣⁤\n\n"
    "~de R‌$ 1‌74,90~\n💸por R‌$ 8‌6,90 🔥\n\n"
    f"*Link p/ comprar* 🔗\n{LINK_DELA}\n\n"
    "📍 GRUPOS COM VAGAS: https://promosdaluh.com/bio"
)
FOTO_DELA = "https://promosdele.com/p/i6nnx6/og-image?m=luh&a=beleza"


@pytest.fixture
def luh(cenario, monkeypatch):
    monkeypatch.setenv("GROUP_INVITE_URL", CONVITE)
    monkeypatch.setattr(espelho, "load_espelhos", lambda: [LUH])
    monkeypatch.setattr(espelho, "amazon_partner_tag", lambda: "nossa-20")
    cenario["mensagens"] = [mensagem(texto=TEXTO_LUH, foto=False)]
    cenario["pagina"] = ("https://meli.la/2Wv92Gq", FOTO_DELA, "Floratta 75ml")
    monkeypatch.setattr(
        espelho, "_abrir_encurtador", lambda url, proprios: cenario["pagina"]
    )
    return cenario


def test_sai_igual_com_o_nosso_link_o_nosso_convite_e_a_foto(luh):
    assert espelho.espelhar() == 1

    (post,) = posts(luh)
    assert post["copy"] == TEXTO_LUH.replace(LINK_DELA, NOSSO).replace(
        "https://promosdaluh.com/bio", CONVITE
    )
    assert post["image_url"] == FOTO_DELA
    assert post["grupo_jid"] == MULHERES
    assert post["price"] == 86.9
    assert post["product_id"] == "mercadolivre:MLB1234567"


def test_sem_o_convite_dela_o_nosso_entra_no_fim(luh):
    texto = f"Floratta {LINK_DELA}"
    luh["mensagens"] = [mensagem(texto=texto, foto=False)]

    espelho.espelhar()

    copia = posts(luh)[0]["copy"]
    assert copia.startswith(f"Floratta {NOSSO}")
    assert copia.endswith(CONVITE)
    assert copia.count(CONVITE) == 1


def test_cupom_da_amazon_sai_para_a_mesma_pagina_com_a_nossa_tag(luh):
    luh["pagina"] = (
        "https://www.amazon.com.br/?linkId=9a&tag=pd0-20",
        FOTO_DELA,
        "CUPONS Amazon",
    )

    assert espelho.espelhar() == 1

    copia = posts(luh)[0]["copy"]
    assert "https://www.amazon.com.br/?tag=nossa-20\n" in copia
    assert "pd0-20" not in copia and "linkId" not in copia


def test_produto_da_amazon_pelo_encurtador_leva_a_nossa_tag(luh, monkeypatch):
    luh["pagina"] = ("https://www.amazon.com.br/dp/B00LXKZV0U?tag=pd0-20", "", "")
    monkeypatch.setattr(espelho, "foto_existe", lambda asin: True)

    assert espelho.espelhar() == 1

    (post,) = posts(luh)
    assert "https://www.amazon.com.br/dp/B00LXKZV0U?tag=nossa-20" in post["copy"]
    assert post["product_id"] == "amazon:B00LXKZV0U"
    assert post["image_url"] == "https://m.media-amazon.com/images/P/B00LXKZV0U.jpg"


def test_loja_sem_afiliado_nosso_nao_sai(luh):
    luh["pagina"] = ("https://blz.to/abc", FOTO_DELA, "")

    assert espelho.espelhar() == 0
    assert posts(luh) == []


def test_cupom_do_ml_sem_produto_e_recusado_de_vez(luh, monkeypatch):
    """A pagina de selecao mostra um produto em destaque qualquer: sem o cartao
    de um produto, nao ha link certo, e tentar de novo so repetiria o pedido."""
    monkeypatch.setattr(
        espelho,
        "produto_do_link",
        lambda url: Pista(external_id="MLB999", titulo="Aliancas", origem=""),
    )

    assert espelho.espelhar() == 0
    assert espelho.espelhar() == 0
    assert posts(luh) == []
    chave = "SELECT value FROM meta WHERE key = 'espelho:2@g.us:AAA'"
    assert luh["conn"].execute(chave).fetchone()[0] == "recusada"


def test_sem_convite_nosso_configurado_o_dela_nao_sai(luh, monkeypatch):
    monkeypatch.setenv("GROUP_INVITE_URL", "")

    assert espelho.espelhar() == 0


def test_so_o_convite_dela_nao_e_publicacao(luh):
    luh["mensagens"] = [
        mensagem(texto="Entre: https://promosdaluh.com/bio", foto=False)
    ]

    assert espelho.espelhar() == 0


def _paginas(monkeypatch, respostas):
    """O encurtador deles respondendo pelo caminho pedido."""
    real = grupo_wa.httpx.Client
    transporte = grupo_wa.httpx.MockTransport(
        lambda pedido: respostas[pedido.url.path]
    )
    monkeypatch.setattr(
        espelho.httpx, "Client", lambda **kw: real(transport=transporte, **kw)
    )


def _abrir(caminho="/p/a/"):
    return espelho._abrir_encurtador(
        f"https://promosdele.com{caminho}", LUH["encurtadores"]
    )


def test_a_pagina_do_encurtador_entrega_a_loja_e_a_foto(monkeypatch):
    html = (
        '<head><meta property="og:title" content="Floratta 75ml &amp; Brinde">'
        '<meta property="og:image" '
        'content="https://promosdele.com/p/a/og-image?m=luh&amp;a=b"></head>'
        '<body><p><a href="https://www.amazon.com.br/?linkId=9&amp;tag=x-20" '
        'style="c">Ir para a oferta</a></p></body>'
    )
    _paginas(monkeypatch, {"/p/a/": grupo_wa.httpx.Response(200, text=html)})

    assert _abrir() == (
        "https://www.amazon.com.br/?linkId=9&tag=x-20",
        "https://promosdele.com/p/a/og-image?m=luh&a=b",
        "Floratta 75ml & Brinde",
    )


def test_redirecionamento_interno_e_seguido_e_o_externo_e_o_destino(monkeypatch):
    resposta = grupo_wa.httpx.Response
    _paginas(
        monkeypatch,
        {
            "/p/a": resposta(301, headers={"location": "/p/a/"}),
            "/p/a/": resposta(302, headers={"location": "https://meli.la/x"}),
        },
    )

    assert _abrir("/p/a") == ("https://meli.la/x", "", "")


@pytest.mark.parametrize("status", [200, 503])
def test_pagina_sem_destino_tenta_depois(monkeypatch, status):
    _paginas(
        monkeypatch,
        {"/p/a/": grupo_wa.httpx.Response(status, text="<body>aguarde</body>")},
    )

    with pytest.raises(espelho._Depois):
        _abrir()


def test_o_watchlist_real_espelha_a_luh_no_mulheres():
    grupo = {g["jid"]: g for g in espelho.load_espelhos()}["120363421236113203@g.us"]
    assert grupo["destino"] == MULHERES
    assert grupo["encurtadores"] == LUH["encurtadores"]
    assert grupo["convite_deles"] == LUH["convite_deles"]
    from promo.pipeline import load_grupos_fonte

    assert grupo["jid"] not in {f["jid"] for f in load_grupos_fonte()}


def test_link_direto_de_produto_do_ml_nao_precisa_abrir_a_pagina(luh, monkeypatch):
    """O encurtador dela as vezes aponta para o anuncio, e essa pagina o ML nao
    entrega ao servidor. O ID ja esta no endereco, e o Link Builder so precisa
    dele."""
    base = "https://produto.mercadolivre.com.br/MLB-3489292689-perfume-versace-_JM"
    luh["pagina"] = (f"{base}?matt_tool=1&matt_word=deles", FOTO_DELA, "")
    monkeypatch.setattr(
        espelho, "produto_do_link", lambda url: pytest.fail("abriu a pagina")
    )

    assert espelho.espelhar() == 1

    (post,) = posts(luh)
    assert luh["builder"].pedidos == [base]
    assert post["product_id"] == "mercadolivre:MLB3489292689"
    assert "matt_" not in post["copy"]


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("de R$ 1129,00 por R$ 586,14", (586.14, 1129.0)),
        ("de R$ 1.129,00 por R$ 586,14", (586.14, 1129.0)),
        ("por R$ 2499", (2499.0, 0.0)),
        ("por R$ 79", (79.0, 0.0)),
    ],
)
def test_preco_com_ou_sem_ponto_de_milhar(texto, esperado):
    from promo.sources.amazon_grupo import _precos_da_mensagem

    assert _precos_da_mensagem(texto) == esperado


# ---------- convite no fim e copia no Geral ----------


def _com_opcoes(monkeypatch, grupo):
    monkeypatch.setattr(espelho, "load_espelhos", lambda: [grupo])


def test_convite_ligado_entra_no_fim(cenario, monkeypatch):
    monkeypatch.setenv("GROUP_INVITE_URL", CONVITE)
    _com_opcoes(monkeypatch, {**ESPELHO, "convite": True})

    espelho.espelhar()

    esperado = TEXTO.replace("https://meli.la/2ihU8vq", NOSSO)
    assert posts(cenario)[0]["copy"] == (
        f"{esperado}\n\nRecebeu encaminhado? Entra no grupo 👇\n{CONVITE}"
    )


def test_convite_ligado_sem_endereco_sai_sem_convite(cenario, monkeypatch):
    monkeypatch.setenv("GROUP_INVITE_URL", "")
    _com_opcoes(monkeypatch, {**ESPELHO, "convite": True})

    espelho.espelhar()

    assert posts(cenario)[0]["copy"] == TEXTO.replace(
        "https://meli.la/2ihU8vq", NOSSO
    )


def _watchlist_espelhos():
    return {g["jid"]: g for g in espelho.load_espelhos()}


MAENO_JID = "120363407739006870@g.us"
RADAR_JID = "120363416567666242@g.us"
LUH_JID = "120363421236113203@g.us"


def test_o_watchlist_real_poe_o_convite_no_maeno():
    grupos = _watchlist_espelhos()

    assert grupos[MAENO_JID]["convite"] is True
    assert "convite" not in grupos[RADAR_JID]


LUH_COM_COTA = {**LUH, "geral_por_hora": 3}


@pytest.fixture
def varias(luh, monkeypatch):
    """Cada link do encurtador leva a um produto proprio, com nome proprio."""
    _com_opcoes(monkeypatch, LUH_COM_COTA)
    monkeypatch.setattr(
        espelho,
        "_abrir_encurtador",
        lambda url, proprios: (
            f"https://meli.la/{url.rstrip('/').rsplit('/')[-1]}",
            "",
            "",
        ),
    )

    def produto(url):
        n = url.rsplit("/", 1)[1]
        return Pista(
            external_id=f"MLB{n}",
            titulo=f"Perfume numero {n} marca teste",
            origem="",
            url=f"https://www.mercadolivre.com.br/p/MLB{n}",
        )

    monkeypatch.setattr(espelho, "produto_do_link", produto)
    return luh


def oferta_dela(numero, preco="50,00", id_msg=None):
    return mensagem(
        texto=f"Perfume {numero}\npor R$ {preco}\nhttps://promosdele.com/p/{numero}/",
        id_msg=id_msg or f"M{numero}",
        foto=False,
    )


def do_geral(estado):
    return [p for p in posts(estado) if p["grupo_jid"] == ""]


def numeros_no_geral(estado):
    return [p["product_id"][-1] for p in do_geral(estado)]


def test_a_copia_no_geral_e_igual_e_vale_como_repasse(varias):
    varias["mensagens"] = [oferta_dela(1)]

    espelho.espelhar()

    (copia,) = do_geral(varias)
    (tematico,) = [p for p in posts(varias) if p["grupo_jid"] == MULHERES]
    for campo in ("copy", "image_url", "price", "product_id"):
        assert copia[campo] == tematico[campo]
    assert copia["price"] == 50
    assert copia["prioridade"] == 1
    assert tematico["prioridade"] == PRIORIDADE_ESPELHO


def test_a_cota_limita_o_geral_e_nao_o_grupo_tematico(varias):
    varias["mensagens"] = [oferta_dela(n) for n in range(1, 6)]

    espelho.espelhar()

    assert numeros_no_geral(varias) == ["1", "2", "3"]
    assert len(posts(varias)) - len(do_geral(varias)) == 5


def test_vaga_volta_quando_a_copia_expira_ou_envelhece(varias):
    varias["mensagens"] = [oferta_dela(n) for n in (1, 2, 3)]
    espelho.espelhar()
    primeiro, segundo, _ = do_geral(varias)
    conn = varias["conn"]
    conn.execute(
        "UPDATE posts SET status = 'expired' WHERE id = ?", (primeiro["id"],)
    )
    velho = (now() - timedelta(minutes=61)).isoformat()
    conn.execute(
        "UPDATE posts SET status = 'sent', sent_at = ?, created_at = ? WHERE id = ?",
        (velho, velho, segundo["id"]),
    )

    varias["mensagens"] = [oferta_dela(n) for n in (4, 5, 6)]
    espelho.espelhar()

    assert numeros_no_geral(varias) == ["1", "2", "3", "4", "5"]


def test_repetida_em_2_horas_nao_ocupa_vaga(varias):
    varias["mensagens"] = [
        oferta_dela(1, id_msg="A"),
        oferta_dela(1, id_msg="B"),
        oferta_dela(1, "40,00", id_msg="C"),
        oferta_dela(2),
        oferta_dela(3),
    ]

    espelho.espelhar()

    assert [(p["product_id"][-1], p["price"]) for p in do_geral(varias)] == [
        ("1", 50),
        ("2", 50),
        ("3", 50),
    ]


def test_o_que_o_bot_ja_tem_na_fila_do_geral_nao_ganha_copia(varias):
    conn = varias["conn"]
    conn.execute(
        "INSERT INTO products (id, source, external_id, title, url, first_seen_at,"
        " last_seen_at) VALUES ('mercadolivre:MLB1','mercadolivre','MLB1',"
        "'Perfume numero 1 marca teste','u','x','x')"
    )
    create_post(conn, "mercadolivre:MLB1", 45, 45, 0, "do bot", prioridade=1)
    varias["mensagens"] = [oferta_dela(1)]

    espelho.espelhar()

    assert [p["copy"] for p in do_geral(varias)] == ["do bot"]


def test_aviso_de_cupom_nao_vai_ao_geral(luh, monkeypatch):
    _com_opcoes(monkeypatch, LUH_COM_COTA)
    luh["pagina"] = ("https://www.amazon.com.br/?linkId=9&tag=pd0-20", "", "")
    luh["mensagens"] = [mensagem(texto=f"CUPOM R$ 60 OFF {LINK_DELA}", foto=False)]

    assert espelho.espelhar() == 1

    assert do_geral(luh) == []


def test_sem_preco_nao_vai_ao_geral(luh, monkeypatch):
    _com_opcoes(monkeypatch, LUH_COM_COTA)
    luh["pagina"] = ("https://www.amazon.com.br/dp/B00LXKZV0U", "", "")
    luh["mensagens"] = [mensagem(texto=f"Desodorante {LINK_DELA}", foto=False)]

    assert espelho.espelhar() == 1

    assert do_geral(luh) == []


def test_sem_cota_nao_ha_copia(luh):
    espelho.espelhar()

    assert do_geral(luh) == []


def test_o_watchlist_real_alimenta_o_geral():
    grupos = _watchlist_espelhos()

    assert grupos[MAENO_JID]["geral_por_hora"] == 3
    assert grupos[LUH_JID]["geral_por_hora"] == 3
    assert "geral_por_hora" not in grupos[RADAR_JID]


# ---------- achados da revisao ----------


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("Cupom R$ 20 OFF\npor R$ 95,00", (95.0, 0.0)),
        ("~de R$ 120,00~\nGanhe R$ 20 com cupom\n💸por R$ 95,00 🔥", (95.0, 120.0)),
        (
            "+15% OFF acima de R$ 49,90 (max. R$ 20)\n~de R$ 59,49~\n"
            "por R$ 31,34 no limite de R$ 500",
            (31.34, 59.49),
        ),
        ("De: ~R$ 141~\n🔥 Por: *R$ 79*", (79.0, 141.0)),
        ("por apenas R$ 45", (45.0, 0.0)),
        ("Tenis R$ 99", (99.0, 0.0)),
        # Sem um preco claro, melhor nao adivinhar.
        ("de R$ 129 por R$ 45 em 2x", (0.0, 0.0)),
        ("R$ 20 OFF em R$ 95 com o cupom", (0.0, 0.0)),
    ],
)
def test_o_preco_e_o_anunciado_e_nao_o_valor_do_cupom(texto, esperado):
    assert espelho._precos_anunciados(texto) == esperado


def test_o_nome_do_produto_vem_da_pagina_e_nao_da_chamada(luh, monkeypatch):
    """A Luh abre com a mesma chamada em produtos diferentes: como nome, ela
    faria um passar por repeticao do outro no Geral."""
    _com_opcoes(monkeypatch, LUH_COM_COTA)
    paginas = {
        "1": ("https://www.amazon.com.br/dp/B000000001", "", "Perfume Um Marca A 50ml"),
        "2": ("https://www.amazon.com.br/dp/B000000002", "", "Creme Dois Marca B 90g"),
    }
    monkeypatch.setattr(
        espelho,
        "_abrir_encurtador",
        lambda url, proprios: paginas[url.rstrip("/").rsplit("/")[-1]],
    )
    luh["mensagens"] = [
        mensagem(
            texto="🚨 CORRE QUE ESGOTA RAPIDO! 🚨\npor R$ 50,00\n"
            f"https://promosdele.com/p/{n}/",
            id_msg=f"M{n}",
            foto=False,
        )
        for n in paginas
    ]

    espelho.espelhar()

    assert len(do_geral(luh)) == 2
    nomes = luh["conn"].execute("SELECT title FROM products ORDER BY id").fetchall()
    assert [n[0] for n in nomes] == [
        "Perfume Um Marca A 50ml",
        "Creme Dois Marca B 90g",
    ]


@pytest.mark.parametrize(
    "foto",
    [
        "http://promosdele.com/p/a/og-image",
        "https://evolution:8080/instance",
        "https://promosdele.com.golpe.com/x.jpg",
    ],
)
def test_foto_fora_do_encurtador_ou_sem_https_fica_de_fora(monkeypatch, foto):
    """O endereco vem da pagina de terceiros e quem busca a foto somos nos."""
    html = (
        f'<head><meta property="og:image" content="{foto}"></head>'
        '<body><a href="https://meli.la/x">Ir</a></body>'
    )
    _paginas(monkeypatch, {"/p/a/": grupo_wa.httpx.Response(200, text=html)})

    assert _abrir() == ("https://meli.la/x", "", "")


# ---------- link resolvido guardado e titulo pela linha ----------


def _contando_produto_do_link(monkeypatch, respostas=None):
    """`produto_do_link` anotando cada endereco aberto. `respostas` troca o que ele devolve."""
    chamadas = []
    original = espelho.produto_do_link
    sobra = iter(respostas) if respostas is not None else None

    def contado(url):
        chamadas.append(url)
        return next(sobra) if sobra is not None else original(url)

    monkeypatch.setattr(espelho, "produto_do_link", contado)
    return chamadas


def test_o_mesmo_link_em_outra_mensagem_nao_abre_a_pagina_de_novo(cenario, monkeypatch):
    chamadas = _contando_produto_do_link(monkeypatch)

    assert espelho.espelhar() == 1
    # A regra das 2 horas: o primeiro post precisa ter saido ha mais tempo.
    enviado = (now() - timedelta(hours=3)).isoformat()
    cenario["conn"].execute(
        "UPDATE posts SET status = 'sent', sent_at = ?, created_at = ?",
        (enviado, enviado),
    )
    cenario["mensagens"] = [mensagem(id_msg="BBB")]
    assert espelho.espelhar() == 1

    assert chamadas == ["https://meli.la/2ihU8vq"]
    assert len(posts(cenario)) == 2


def test_o_mesmo_link_do_encurtador_abre_a_pagina_dele_uma_vez(luh, monkeypatch):
    abertas = []
    pagina = espelho._abrir_encurtador

    def contada(url, proprios):
        abertas.append(url)
        return pagina(url, proprios)

    monkeypatch.setattr(espelho, "_abrir_encurtador", contada)

    assert espelho.espelhar() == 1
    # A regra das 2 horas: o primeiro post precisa ter saido ha mais tempo.
    enviado = (now() - timedelta(hours=3)).isoformat()
    luh["conn"].execute(
        "UPDATE posts SET status = 'sent', sent_at = ?, created_at = ?",
        (enviado, enviado),
    )
    luh["mensagens"] = [mensagem(texto=TEXTO_LUH, id_msg="BBB", foto=False)]
    assert espelho.espelhar() == 1

    assert abertas == [LINK_DELA]


def test_link_que_falhou_nao_fica_guardado(cenario, monkeypatch):
    pista = Pista(
        external_id="MLB1234567",
        titulo="Kit 4 Shorts",
        origem="",
        url="https://www.mercadolivre.com.br/kit/p/MLB1234567",
    )
    chamadas = _contando_produto_do_link(monkeypatch, [None, pista])

    assert espelho.espelhar() == 0
    assert espelho.espelhar() == 1
    assert len(chamadas) == 2


def test_link_guardado_vence_em_24_horas(cenario, monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(espelho, "_relogio", lambda: agora[0])
    chamadas = _contando_produto_do_link(monkeypatch)
    prazo = espelho.CACHE_HORAS * 3600

    espelho.espelhar()
    agora[0] += prazo - 1
    cenario["mensagens"] = [mensagem(id_msg="BBB")]
    espelho.espelhar()
    assert len(chamadas) == 1

    agora[0] += 2
    cenario["mensagens"] = [mensagem(id_msg="CCC")]
    espelho.espelhar()
    assert len(chamadas) == 2


# ---------- pagina do ML: guardada, com pausa e disjuntor ----------


def test_link_builder_fora_nao_baixa_a_pagina_de_novo(cenario, monkeypatch):
    cenario["builder"] = Builder(quebra=True)
    chamadas = _contando_produto_do_link(monkeypatch)

    for _ in range(3):
        assert espelho.espelhar() == 0

    assert chamadas == ["https://meli.la/2ihU8vq"]


def test_pagina_aberta_sem_produto_tambem_fica_guardada(cenario, monkeypatch):
    sem_cartao = Pista(external_id="MLB1234567", titulo="Selecao", origem="")
    chamadas = _contando_produto_do_link(monkeypatch, [sem_cartao])

    for _ in range(3):
        assert espelho.espelhar() == 0

    assert len(chamadas) == 1


def test_pausa_antes_de_cada_pagina_baixada(cenario, monkeypatch):
    pausas = []
    monkeypatch.setattr(espelho, "_dormir", pausas.append)
    cenario["builder"] = Builder(quebra=True)

    espelho.espelhar()
    espelho.espelhar()

    assert pausas == [espelho.PAUSA_ENTRE_PAGINAS] == [0.8]


def _recusando(monkeypatch, cenario, quantas):
    """Mensagens com links diferentes e nenhuma pagina abrindo."""
    monkeypatch.setenv("ML_BLOQUEIO_LIMITE", "3")
    monkeypatch.delenv("ML_BLOQUEIO_PAUSA_MINUTOS", raising=False)
    cenario["mensagens"] = [
        mensagem(f"Por R$ 50,00\nhttps://meli.la/{n}", f"R{n}", idade=60 - n)
        for n in range(quantas)
    ]
    chamadas = []
    monkeypatch.setattr(espelho, "produto_do_link", chamadas.append)
    return chamadas


def test_paginas_recusadas_param_de_ser_pedidas(cenario, monkeypatch, caplog):
    chamadas = _recusando(monkeypatch, cenario, 6)

    assert espelho.espelhar() == 0
    assert espelho.espelhar() == 0

    assert chamadas == [f"https://meli.la/{n}" for n in range(3)]
    erros = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(erros) == 1
    # Suspensa nao avisa: o erro ja disse.
    assert "suspensas" not in "".join(
        r.getMessage() for r in caplog.records if r.levelno == logging.WARNING
    )


def test_o_mesmo_link_que_falha_nao_derruba_as_paginas(cenario, monkeypatch, caplog):
    chamadas = _recusando(monkeypatch, cenario, 1)

    for _ in range(6):
        espelho.espelhar()

    # Continua sendo tentado a cada leitura, mas conta uma vez so.
    assert chamadas == ["https://meli.la/0"] * 6
    assert not espelho.PAGINAS_SOCIAIS.aberto
    assert not [r for r in caplog.records if r.levelno == logging.ERROR]


def test_sucesso_depois_da_pausa_volta_a_baixar(cenario, monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(espelho.PAGINAS_SOCIAIS, "relogio", lambda: agora[0])
    _recusando(monkeypatch, cenario, 6)
    espelho.espelhar()
    abertas = []

    def produto(url):
        abertas.append(url)
        n = 1000000 + int(url.rsplit("/", 1)[1])
        return Pista(
            external_id=f"MLB{n}",
            titulo=f"Produto {n}",
            origem="",
            url=f"https://www.mercadolivre.com.br/p/MLB{n}",
        )

    monkeypatch.setattr(espelho, "produto_do_link", produto)
    espelho.espelhar()
    assert abertas == []

    agora[0] += 3600.0  # o padrao de ML_BLOQUEIO_PAUSA_MINUTOS
    assert espelho.espelhar() == 6
    assert len(abertas) == 6


@pytest.mark.parametrize(
    "texto, linha, esperado",
    [
        (
            "É MUITO ADULTO\n\n✅ *Jogo De Mantimentos Mickey C/5 Peças*\n"
            "Por R$ 39,90\nhttps://amzn.divulgador.link/x",
            2,
            "Jogo De Mantimentos Mickey C/5 Peças",
        ),
        (
            "*PRA EXIBIR ESSES BÍCEPS*\nRegata Masculina Nike Sportswear",
            1,
            "PRA EXIBIR ESSES BÍCEPS",
        ),
        # Faltam linhas: vale a primeira, e o link sai do nome.
        ("Kit Panelas Tramontina https://meli.la/x", 2, "Kit Panelas Tramontina"),
        ("", 1, ""),
    ],
)
def test_titulo_da_mensagem(texto, linha, esperado):
    assert espelho.titulo_da_mensagem(texto, linha) == esperado


def test_amazon_pelo_divulgador_leva_a_nossa_tag_e_o_titulo_da_linha_2(
    cenario, monkeypatch
):
    _com_opcoes(
        monkeypatch,
        {
            "destino": DESTINO,
            "jid": "3@g.us",
            "titulo_na_linha": 2,
            "encurtadores": ["amzn.divulgador.link"],
        },
    )
    monkeypatch.setattr(espelho, "amazon_partner_tag", lambda: "nossa-20")
    # A Amazon nao e pedida: so o salto do encurtador, que a entrega como destino.
    _paginas(
        monkeypatch,
        {
            "/zU4ny8gc": grupo_wa.httpx.Response(
                302,
                headers={"location": "https://www.amazon.com.br/gp/product/B07CVYFVKN"},
            )
        },
    )
    cenario["mensagens"] = [
        mensagem(
            texto="AGORA TU PEGA TUA 50TONA\n"
            "📺 *Smart TV Samsung 50 Crystal UHD 4K*\n"
            "Por R$ 2.199,00\nhttps://amzn.divulgador.link/zU4ny8gc",
            foto=False,
        )
    ]

    assert espelho.espelhar() == 1

    (post,) = posts(cenario)
    assert "https://www.amazon.com.br/dp/B07CVYFVKN?tag=nossa-20" in post["copy"]
    assert "divulgador" not in post["copy"]
    gravado = cenario["conn"].execute("SELECT title FROM products").fetchone()[0]
    assert gravado == "Smart TV Samsung 50 Crystal UHD 4K"


# ---------- repasse por tema, regra das 2 horas e lista exclude ----------

CASA = "120363400000000001@g.us"
POR_TEMA = {
    "nome": "Economizei",
    "jid": "9@g.us",
    "destino": "tema",
    "geral_por_hora": 2,
}
AIR_FRYER = "Air Fryer Mondial 4 litros"


@pytest.fixture
def por_tema(cenario, monkeypatch):
    """Um grupo-fonte no modo por tema, com tres grupos nossos e a lista exclude."""
    monkeypatch.setattr(espelho, "load_espelhos", lambda: [POR_TEMA])
    monkeypatch.setattr(
        espelho,
        "load_grupos",
        lambda: [
            GrupoDestino(jid="", nome="Geral"),
            GrupoDestino(jid=CASA, nome="Casa", temas=("air fryer", "panela")),
            GrupoDestino(
                jid=MULHERES, nome="Mulheres", temas=("body splash",), exclui=("cueca",)
            ),
        ],
    )
    monkeypatch.setattr(espelho, "load_exclude", lambda: ["celular"])
    monkeypatch.setattr(espelho, "load_priority", lambda: ["samsung"])
    cenario["titulos"] = titulos = {}

    def produto(url):
        n = int(url.rsplit("/", 1)[1])
        return Pista(
            external_id=f"MLB{n}",
            titulo=titulos.get(n, f"Produto numero {n} sem tema"),
            origem="",
            url=f"https://www.mercadolivre.com.br/p/MLB{n}",
        )

    monkeypatch.setattr(espelho, "produto_do_link", produto)
    return cenario


def oferta(numero, preco="50,00", id_msg=None):
    return mensagem(
        texto=f"Oferta {numero}\nPor R$ {preco}\nhttps://meli.la/{numero}",
        id_msg=id_msg or f"M{numero}",
        foto=False,
    )


def do_grupo(estado, jid):
    return [p for p in posts(estado) if p["grupo_jid"] == jid]


def destinos(estado):
    return [p["grupo_jid"] for p in posts(estado)]


def meta_da_mensagem(estado, id_msg):
    linha = (
        estado["conn"]
        .execute(
            "SELECT value FROM meta WHERE key = ?",
            (f"espelho:{POR_TEMA['jid']}:{id_msg}",),
        )
        .fetchone()
    )
    return linha[0] if linha else None


def ja_enviado(estado, numero, titulo, grupo_jid, horas, preco=50, pendente=False):
    """Um post do bot, de prioridade 0, que saiu ha `horas` (ou espera na fila)."""
    conn, produto = estado["conn"], f"mercadolivre:MLB{numero}"
    conn.execute(
        "INSERT OR IGNORE INTO products (id, source, external_id, title, url,"
        " first_seen_at, last_seen_at) VALUES (?, 'mercadolivre', ?, ?, 'u', 'x', 'x')",
        (produto, f"MLB{numero}", titulo),
    )
    post = create_post(conn, produto, preco, preco, 0, "do bot", grupo_jid=grupo_jid)
    if not pendente:
        quando = (now() - timedelta(hours=horas)).isoformat()
        conn.execute(
            "UPDATE posts SET status = 'sent', sent_at = ?, created_at = ? "
            "WHERE id = ?",
            (quando, quando, post),
        )
    return post


def test_por_tema_vai_ao_grupo_do_tema_e_ao_geral(por_tema):
    por_tema["titulos"][1] = AIR_FRYER
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    (casa,) = do_grupo(por_tema, CASA)
    (geral,) = do_geral(por_tema)
    assert len(posts(por_tema)) == 2
    assert casa["copy"] == geral["copy"] == f"Oferta 1\nPor R$ 50,00\n{NOSSO}"
    assert (casa["prioridade"], casa["origem"]) == (PRIORIDADE_ESPELHO, "tema")
    assert (geral["prioridade"], geral["origem"]) == (1, "")
    assert meta_da_mensagem(por_tema, "M1") == "enfileirada"


def test_mensagem_que_dois_temas_aceitam_vai_aos_dois(por_tema):
    por_tema["titulos"][1] = "Kit Body Splash e Panela Antiaderente"
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    assert destinos(por_tema) == [CASA, MULHERES, ""]


def test_exclusao_do_grupo_tematico_continua_valendo(por_tema):
    por_tema["titulos"][1] = "Body Splash e Cueca Boxer Kit"
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    assert destinos(por_tema) == [""]


def test_sem_tema_vai_so_ao_geral_ate_a_cota(por_tema):
    por_tema["mensagens"] = [oferta(n) for n in (1, 2, 3)]

    assert espelho.espelhar() == 2

    assert destinos(por_tema) == ["", ""]
    assert numeros_no_geral(por_tema) == ["1", "2"]
    assert meta_da_mensagem(por_tema, "M3") == "sem destino"


def test_sem_tema_e_sem_preco_fica_sem_destino_e_nao_volta(por_tema, caplog):
    caplog.set_level(logging.INFO)
    por_tema["mensagens"] = [
        mensagem(texto="Oferta 1\nhttps://meli.la/1", id_msg="M1", foto=False)
    ]

    assert espelho.espelhar() == 0
    assert espelho.espelhar() == 0

    assert posts(por_tema) == []
    assert meta_da_mensagem(por_tema, "M1") == "sem destino"
    assert caplog.text.count("sem destino") == 1
    assert "sem preco claro para o Geral" in caplog.text


def test_lista_exclude_barra_no_modo_por_tema(por_tema, caplog):
    caplog.set_level(logging.INFO)
    por_tema["titulos"][1] = "Celular Motorola Moto G84 256GB"
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 0

    assert posts(por_tema) == []
    assert "lista exclude" in caplog.text
    assert meta_da_mensagem(por_tema, "M1") == "sem destino"


def test_tema_do_priority_salva_da_lista_exclude(por_tema):
    por_tema["titulos"][1] = "Celular Samsung Galaxy A15 128GB"
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    assert destinos(por_tema) == [""]


def test_destino_fixo_nao_usa_a_lista_exclude(cenario, monkeypatch):
    monkeypatch.setattr(espelho, "load_exclude", lambda: ["shorts"])

    assert espelho.espelhar() == 1

    assert destinos(cenario) == [DESTINO]


def test_grupo_que_repete_o_produto_sai_uma_vez_em_2_horas(por_tema):
    por_tema["titulos"][1] = AIR_FRYER
    por_tema["mensagens"] = [oferta(1, id_msg="A"), oferta(1, id_msg="B")]

    assert espelho.espelhar() == 1

    assert destinos(por_tema) == [CASA, ""]
    assert meta_da_mensagem(por_tema, "B") == "sem destino"


def test_produto_que_o_grupo_recebeu_ha_menos_de_2_horas_nao_repete(por_tema):
    por_tema["titulos"][1] = AIR_FRYER
    ja_enviado(por_tema, 1, AIR_FRYER, CASA, horas=0.5)
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    assert [p["copy"] for p in do_grupo(por_tema, CASA)] == ["do bot"]
    assert len(do_geral(por_tema)) == 1


def test_depois_de_2_horas_o_produto_volta(por_tema):
    por_tema["titulos"][1] = AIR_FRYER
    ja_enviado(por_tema, 1, AIR_FRYER, CASA, horas=3)
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    assert [p["status"] for p in do_grupo(por_tema, CASA)] == ["sent", "pending"]


def test_post_do_bot_na_fila_e_trocado_pelo_repasse(por_tema):
    por_tema["titulos"][1] = AIR_FRYER
    do_bot = ja_enviado(por_tema, 1, AIR_FRYER, CASA, horas=0, pendente=True)
    por_tema["mensagens"] = [oferta(1)]

    assert espelho.espelhar() == 1

    antigo, repasse = do_grupo(por_tema, CASA)
    assert (antigo["id"], antigo["status"]) == (do_bot, "expired")
    assert antigo["error"] == "substituido pelo espelho"
    assert (repasse["status"], repasse["origem"]) == ("pending", "tema")


def test_copia_mais_barata_no_geral_em_menos_de_2_horas_nao_sai(por_tema):
    por_tema["titulos"][1] = AIR_FRYER
    ja_enviado(por_tema, 1, AIR_FRYER, "", horas=1, preco=50)
    por_tema["mensagens"] = [oferta(1, preco="40,00")]

    assert espelho.espelhar() == 1

    assert [p["copy"] for p in do_geral(por_tema)] == ["do bot"]
    assert len(do_grupo(por_tema, CASA)) == 1


# ---------- preco sem "R$" (Economi-Z, @oreidapromobr) ----------


@pytest.mark.parametrize(
    "texto, esperado",
    [
        (
            "✅ *Coqueteleira 700ml Dark Lab*\n🔥 ~DE 39~ | *POR 19,90*\n🔗 https://x",
            (19.9, 39.0),
        ),
        (
            "🥔 *DuoPack Pringles Nacho 200g*\n🔥 *POR 19,90* _(9,95 cada)_\n🔗 https://x",
            (19.9, 0.0),
        ),
        (
            "✅ *Regata Nike*\n🔥 ~DE 129,99~ | *POR 56,99 no Pix*\n"
            "🎟️ CUPOM: *TUDOPOR59*\n🔗 https://x",
            (56.99, 129.99),
        ),
        (
            "✅ *NIVEA MEN Roll-on*\n🔥 *POR 7,57* _(Mínimo: 4 un.)_\n"
            "🎟️  Desconto de 15% na finalização\n🔗 https://x",
            (7.57, 0.0),
        ),
        (
            "Aspirador Wap Car Portátil 420ml 12v\nDe: 179 | Por: R$63 👑\nLink: https://x",
            (63.0, 179.0),
        ),
        (
            "Kit De 6 Pares Lupo De Meias Sapatilha\nDe: 89 | Por: R$38 👑\nLink: https://x",
            (38.0, 89.0),
        ),
        ("TV Samsung\n~DE 2.999,00~ | *POR 1.299,90*", (1299.9, 2999.0)),
    ],
)
def test_preco_sem_cifrao(texto, esperado):
    assert espelho._precos_anunciados(texto) == esperado


def test_inteiro_sem_cifrao_depois_de_por_nao_e_preco():
    assert espelho._precos_anunciados("Leve 3 por 2 unidades\nR$ 50,00") == (50.0, 0.0)


@pytest.mark.parametrize(
    "texto, esperado",
    [
        # "de <N>" no fim do nome nao e preco riscado quando o preco esta abaixo.
        ("*Papel Sulfite A4 Chamex Resma de 500*\n*POR 29,90*", (29.9, 0.0)),
        ("Coleção de 2024\n*POR 19,90*", (19.9, 0.0)),
        # Com "R$" o riscado continua valendo em qualquer linha antes do preco.
        ("De R$ 99,90\nPor R$ 49,90", (49.9, 99.9)),
    ],
)
def test_riscado_sem_cifrao_so_vale_na_linha_do_preco(texto, esperado):
    assert espelho._precos_anunciados(texto) == esperado


@pytest.mark.parametrize(
    "texto",
    [
        # Valor depois de "de" que e quantidade, medida ou porcentagem, e nao preco.
        "Kit de 12 Meias\n🔥 *POR 9,90*",
        "Desconto de 15% na finalizacao\n🔥 *POR 7,57*",
        "Aspirador de 500ml\nPor: R$ 63",
    ],
)
def test_de_com_quantidade_medida_ou_porcentagem_nao_e_riscado(texto):
    assert espelho._precos_anunciados(texto)[1] == 0.0


def test_sem_tema_com_preco_sem_cifrao_vai_ao_geral(por_tema):
    por_tema["mensagens"] = [
        mensagem(
            texto="Gel Bio-Oil Incolor 50ml\n🔥 ~DE 36~ | *POR 13,12*\nhttps://meli.la/1",
            id_msg="M1",
            foto=False,
        )
    ]

    assert espelho.espelhar() == 1

    (geral,) = posts(por_tema)
    assert geral["grupo_jid"] == ""
    assert geral["price"] == 13.12
    assert meta_da_mensagem(por_tema, "M1") == "enfileirada"


@pytest.mark.parametrize(
    "texto",
    [
        "Cupom por 5,00 de desconto\nPor: R$ 63",
        "Frete por 12,50\nPOR R$ 63,00",
    ],
)
def test_valor_com_cifrao_ganha_de_decimal_solto_depois_de_por(texto):
    assert espelho._precos_anunciados(texto) == (63.0, 0.0)
