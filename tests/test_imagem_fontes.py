import pytest

from promo.imagem_fontes import variantes_em_alta

ML = "https://http2.mlstatic.com/D_NQ_NP_923947-MLB113460649544_072026"


def test_ml_miniatura_pede_a_versao_cheia_primeiro():
    assert variantes_em_alta(f"{ML}-P.webp") == [f"{ML}-F.jpg", f"{ML}-P.webp"]


def test_ml_cheia_em_webp_pede_o_jpg():
    assert variantes_em_alta(f"{ML}-F.webp") == [f"{ML}-F.jpg", f"{ML}-F.webp"]


def test_ml_que_ja_e_cheia_nao_repete():
    u = "https://http2.mlstatic.com/D_NQ_NP_2X_642557-MLA99992303995_112025-F.jpg"
    assert variantes_em_alta(u) == [u]


def test_query_string_e_mantida():
    assert variantes_em_alta(f"{ML}-O.jpg?v=2")[0] == f"{ML}-F.jpg?v=2"


def test_amazon_por_asin_pede_a_grande():
    u = "https://m.media-amazon.com/images/P/B09TCD67Q3.jpg"
    assert variantes_em_alta(u) == [
        "https://m.media-amazon.com/images/P/B09TCD67Q3.01.MAIN._SCRM_.jpg",
        u,
    ]


@pytest.mark.parametrize(
    "host", ["m.media-amazon.com", "images-na.ssl-images-amazon.com"]
)
def test_amazon_com_modificador_pede_sem_ele(host):
    u = f"https://{host}/images/I/71abcDEF+9L._AC_SL500_.jpg"
    assert variantes_em_alta(u) == [f"https://{host}/images/I/71abcDEF+9L.jpg", u]


@pytest.mark.parametrize(
    "u",
    [
        "https://media.pelando.com.br/abc=/0x480/filters:format(webp)/d/x.jpg",
        "https://exemplo.com/D_NQ_NP_1-P.webp",
        "https://mlstatic.com.golpe.example/D_NQ_NP_1-P.webp",
        "https://falsomlstatic.com/D_NQ_NP_1-P.webp",
        "https://http2.mlstatic.com/resources/frontend/logo-P.png",
        "https://m.media-amazon.com/images/I/71abc.jpg",
        "https://m.media-amazon.com/images/P/B09TCD67Q3.01.MAIN._SCRM_.jpg",
        "nao e um endereco",
        "",
    ],
)
def test_endereco_desconhecido_fica_como_esta(u):
    assert variantes_em_alta(u) == [u]


def test_endereco_malformado_nao_levanta():
    u = "http://[colchete-sem-fechar/D_NQ_NP_1-P.webp"
    assert variantes_em_alta(u) == [u]
