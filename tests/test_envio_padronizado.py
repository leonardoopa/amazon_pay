"""A foto da coleta sai padronizada no envio ao grupo.

O que precisa valer aqui: nenhum post se perde nem sai duas vezes por causa do
tratamento. Quando ele nao da certo, o envio segue o caminho de antes, e a foto
em arquivo local nunca e tocada.
"""

from __future__ import annotations

import base64
import io
import logging

import httpx
import pytest
from PIL import Image

from promo import config, imagem
from promo.delivery import evolution as modulo
from promo.delivery.evolution import CAPTION_LIMIT, NotConnected
from test_evolution import FakeEvolution

PEQUENA = "https://http2.mlstatic.com/D_NQ_NP_1-MLB1_012026-P.webp"
GRANDE = "https://http2.mlstatic.com/D_NQ_NP_1-MLB1_012026-F.jpg"


def foto(formato="JPEG"):
    saida = io.BytesIO()
    Image.new("RGB", (300, 300), (200, 0, 0)).save(saida, formato)
    return saida.getvalue()


def baixador(respostas):
    pedidos = []

    def baixar(url):
        pedidos.append(url)
        resposta = respostas[url]
        if isinstance(resposta, Exception):
            raise resposta
        return resposta

    return baixar, pedidos


def test_usa_a_primeira_variante_que_serve():
    baixar, pedidos = baixador({GRANDE: foto()})
    saida = imagem.preparar_foto(PEQUENA, baixar)
    assert Image.open(io.BytesIO(saida)).size == (1080, 1080)
    assert pedidos == [GRANDE]


@pytest.mark.parametrize(
    "falha", [ValueError("Foto devolveu 404"), foto("GIF"), OSError("rede")]
)
def test_variante_grande_ruim_cai_para_o_original(falha):
    baixar, pedidos = baixador({GRANDE: falha, PEQUENA: foto("WEBP")})
    assert imagem.preparar_foto(PEQUENA, baixar)
    assert pedidos == [GRANDE, PEQUENA]


def test_tudo_falhando_devolve_none_sem_levantar():
    baixar, _ = baixador({GRANDE: RuntimeError("x"), PEQUENA: b"lixo"})
    assert imagem.preparar_foto(PEQUENA, baixar) is None


def test_aviso_final_leva_a_url_e_o_ultimo_erro(caplog):
    """Uma regressao que recuse toda foto tem de aparecer no log de producao."""
    baixar, _ = baixador(
        {GRANDE: RuntimeError("primeiro"), PEQUENA: ValueError("Foto devolveu 403")}
    )
    with caplog.at_level(logging.WARNING, logger="promo"):
        imagem.preparar_foto(PEQUENA, baixar)

    assert len(caplog.records) == 1
    aviso = caplog.records[0].getMessage()
    assert PEQUENA in aviso and "Foto devolveu 403" in aviso


@pytest.mark.parametrize(
    "valor, ligada",
    [
        (None, True),
        ("", True),
        ("true", True),
        ("false", False),
        ("0", False),
        (" No ", False),
    ],
)
def test_chave_de_desligar(monkeypatch, valor, ligada):
    if valor is None:
        monkeypatch.delenv("IMAGEM_PADRONIZADA", raising=False)
    else:
        monkeypatch.setenv("IMAGEM_PADRONIZADA", valor)
    assert config.imagem_padronizada() is ligada


@pytest.fixture
def preparo(monkeypatch):
    monkeypatch.delenv("IMAGEM_PADRONIZADA", raising=False)
    pedidos = []

    def falso(url, baixar):
        pedidos.append(url)
        return b"JPEG-PADRAO"

    monkeypatch.setattr(modulo, "preparar_foto", falso)
    return pedidos


def test_envia_os_bytes_tratados_com_a_legenda(preparo):
    evo = FakeEvolution()
    evo.send_post("Oferta", PEQUENA)
    assert len(evo.enviados) == 1
    caminho, corpo = evo.enviados[0]
    assert caminho == "/message/sendMedia" and corpo["caption"] == "Oferta"
    assert base64.b64decode(corpo["media"]) == b"JPEG-PADRAO"


def test_baixa_com_o_download_que_tem_limite(monkeypatch):
    """O preparo recebe o download com teto de tamanho, prazo e tipo."""
    monkeypatch.delenv("IMAGEM_PADRONIZADA", raising=False)
    recebidos = []
    monkeypatch.setattr(
        modulo, "preparar_foto", lambda url, baixar: recebidos.append(baixar)
    )
    FakeEvolution().send_post("Oferta", PEQUENA)
    assert recebidos == [modulo.baixar_foto_do_cartao]


def test_desligada_envia_a_url_como_antes(preparo, monkeypatch):
    monkeypatch.setenv("IMAGEM_PADRONIZADA", "false")
    evo = FakeEvolution()
    evo.send_post("Oferta", PEQUENA)
    assert evo.enviados[0][1]["media"] == PEQUENA and preparo == []


def test_sem_foto_tratada_segue_o_caminho_antigo(monkeypatch):
    monkeypatch.setattr(modulo, "preparar_foto", lambda url, baixar: None)
    evo = FakeEvolution()
    evo.send_post("Oferta", PEQUENA)
    assert [c["media"] for _, c in evo.enviados] == [PEQUENA]


class RecusaOsBytes(FakeEvolution):
    def _send(self, path, payload):
        if payload.get("media") and not payload["media"].startswith("http"):
            raise RuntimeError("Evolution recusou o envio (400)")
        return super()._send(path, payload)


def test_bytes_recusados_caem_para_a_url_uma_vez_so(preparo):
    evo = RecusaOsBytes()
    evo.send_post("Oferta", PEQUENA)
    assert [c["media"] for _, c in evo.enviados] == [PEQUENA]


def test_instancia_caida_sobe_sem_outra_tentativa(preparo):
    evo = FakeEvolution(falha_midia=NotConnected("caiu"))
    with pytest.raises(NotConnected):
        evo.send_post("Oferta", PEQUENA)
    assert evo.enviados == []


class UploadQueFalha(FakeEvolution):
    """O envio dos bytes levanta `erro`; envio por URL e texto passam."""

    def __init__(self, erro):
        super().__init__()
        self.erro = erro
        self.tentativas = []

    def _send(self, path, payload):
        self.tentativas.append(payload)
        if payload.get("media") and not payload["media"].startswith("http"):
            raise self.erro
        return super()._send(path, payload)


@pytest.mark.parametrize(
    "erro",
    [httpx.ReadTimeout("sem resposta"), httpx.RemoteProtocolError("conexao caiu")],
)
def test_upload_sem_resposta_sobe_sem_reenviar(preparo, erro):
    """A Evolution pode ja ter aceitado: mandar de novo duplicaria o post."""
    evo = UploadQueFalha(erro)
    with pytest.raises(type(erro)):
        evo.send_post("Oferta", PEQUENA)
    assert len(evo.tentativas) == 1
    assert evo.enviados == []


def test_conexao_recusada_no_upload_cai_para_a_url(preparo):
    """Sem conexao nada chegou a Evolution: da para tentar pela URL."""
    evo = UploadQueFalha(httpx.ConnectError("recusada"))
    evo.send_post("Oferta", PEQUENA)
    assert [c["media"] for _, c in evo.enviados] == [PEQUENA]
    assert len(evo.tentativas) == 2


def test_foto_local_vai_intacta(preparo, tmp_path):
    arquivo = tmp_path / "M1.jpg"
    arquivo.write_bytes(foto())
    evo = FakeEvolution()
    evo.send_post("Oferta", str(arquivo))
    assert base64.b64decode(evo.enviados[0][1]["media"]) == arquivo.read_bytes()
    assert preparo == []


def test_legenda_longa_nao_prepara_foto(preparo):
    FakeEvolution().send_post("x" * (CAPTION_LIMIT + 1), PEQUENA)
    assert preparo == []
