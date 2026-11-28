"""Enderecos a tentar para a foto de um produto, do maior para o original.

A coleta costuma trazer o endereco de uma versao pequena da foto, e a CDN da
loja serve a mesma foto maior em outro endereco. Essas formas maiores nao sao
contrato publico: por isso o original vai sempre no fim da lista, para quando a
maior nao vier.

So mexe no texto do endereco; nao baixa nada.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

DOMINIOS_DO_ML = ("mlstatic.com",)
DOMINIOS_DA_AMAZON = ("media-amazon.com", "ssl-images-amazon.com")

# `/D_NQ_NP_923947-MLB..._072026-P.webp`: a letra no fim e o tamanho, e `F` e o
# cheio. Nome que nao comeca com `D_` e arquivo do site, nao foto de produto.
_FOTO_DO_ML = re.compile(r"(/D_[^/]*)-[A-Z]\.(?:jpg|jpeg|png|webp)$")
# A foto servida por ASIN, que sai pequena sem o sufixo da versao grande.
_FOTO_POR_ASIN = re.compile(r"^(/images/P/[A-Z0-9]{10})\.jpg$")
# `/images/I/<id>._AC_SL500_.jpg`: o trecho entre `_` pede a foto redimensionada.
_FOTO_COM_MODIFICADOR = re.compile(
    r"^(/images/I/[^/.]+)\._[^/]*_(\.(?:jpg|jpeg|png|webp))$"
)


def _e_de(host: str, dominios: tuple[str, ...]) -> bool:
    return any(host == d or host.endswith(f".{d}") for d in dominios)


def _caminho_maior(host: str, caminho: str) -> str:
    """O caminho da versao maior; o proprio caminho quando nao ha regra."""
    if _e_de(host, DOMINIOS_DO_ML):
        return _FOTO_DO_ML.sub(r"\1-F.jpg", caminho)
    if _e_de(host, DOMINIOS_DA_AMAZON):
        caminho = _FOTO_POR_ASIN.sub(r"\1.01.MAIN._SCRM_.jpg", caminho)
        return _FOTO_COM_MODIFICADOR.sub(r"\1\2", caminho)
    return caminho


def variantes_em_alta(url: str) -> list[str]:
    """Os enderecos a tentar, do melhor para o original, sem repeticao.

    O original e sempre o ultimo, e e o unico quando o endereco nao e conhecido.
    """
    try:
        partes = urlsplit(url)
    except ValueError:
        return [url]
    caminho = _caminho_maior(partes.hostname or "", partes.path)
    if caminho == partes.path:
        return [url]
    return [partes._replace(path=caminho).geturl(), url]
