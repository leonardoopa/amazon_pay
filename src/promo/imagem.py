"""Foto do produto num formato unico: quadrado branco com o produto inteiro.

Cada loja manda a foto numa proporcao e num tamanho. Aqui os bytes baixados
viram um JPEG de 1080x1080, fundo branco, com o produto aparado e centralizado.
Nada e gravado em disco, e o container do bot tem pouca memoria (320 MiB na VPS):
por isso cada passo evita copiar a imagem inteira sem precisar.
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from .imagem_fontes import variantes_em_alta

if TYPE_CHECKING:
    # So para as anotacoes. O Pillow e importado dentro das funcoes que o usam,
    # para que importar a entrega (o assistente, de 160 MiB, a importa) nao o
    # carregue por aqui. O google-genai carrega o PIL.Image por conta propria.
    from PIL import Image

log = logging.getLogger("promo")

LADO = 1080
MARGEM = 40
AMPLIACAO_MAXIMA = 2.5
QUALIDADE = 90
# Acima disto no cabecalho, a foto e recusada sem olhar mais nada.
PIXELS_DECLARADOS_MAXIMOS = 16_000_000
# Teto do que e de fato decodificado, que e o que pesa na memoria.
PIXELS_MAXIMOS = 7_000_000
LADO_MINIMO = 50
TOLERANCIA_DO_BRANCO = 8
# Lado maior com que se apara e redimensiona, para as copias terem teto.
LADO_DE_TRABALHO = 2000
# Segundos desde a primeira tentativa depois dos quais nao se comeca outra
# variante: o post nao espera um download lento atras do outro.
PRAZO_ENTRE_VARIANTES = 12.0

# O MPO (JPEG com mais de um quadro) entra pelo leitor de "JPEG".
FORMATOS_ACEITOS = ("JPEG", "PNG", "WEBP")
# O que o produto pode ocupar: o quadrado menos a margem dos dois lados.
AREA_DO_PRODUTO = LADO - 2 * MARGEM
# Nitidez leve so quando a ampliacao passa disto e ja borra.
AMPLIACAO_QUE_PEDE_NITIDEZ = 1.2


def preparar_foto(url: str, baixar: Callable[[str], bytes]) -> bytes | None:
    """A foto de `url` ja padronizada, ou None quando nenhuma variante serve.

    Tenta os enderecos de `variantes_em_alta`, na ordem, e fica com o primeiro
    que baixa e padroniza. A primeira tentativa sempre acontece; outra so comeca
    dentro de PRAZO_ENTRE_VARIANTES. Nao levanta: sem foto tratada, quem chama
    envia como antes.
    """
    ultimo_erro: Exception | None = None
    inicio = time.monotonic()
    for posicao, variante in enumerate(variantes_em_alta(url)):
        if posicao and time.monotonic() - inicio > PRAZO_ENTRE_VARIANTES:
            break
        try:
            return padronizar(baixar(variante))
        except Exception as exc:  # noqa: BLE001 - a foto nao pode custar o post
            ultimo_erro = exc
            log.debug("Foto nao tratada (%s): %s", variante, exc)
    # O erro vai no aviso: se algo passar a recusar toda foto, o log mostra.
    log.warning("Foto sem tratamento (%s): %s", url, ultimo_erro)
    return None


def padronizar(bruto: bytes) -> bytes:
    """Bytes de um JPEG 1080x1080 com o produto inteiro sobre fundo branco.

    Levanta somente ValueError, quando nao da para tratar: formato que nao e
    JPEG, PNG nem WEBP, arquivo quebrado, lado menor que LADO_MINIMO, foto
    grande demais (PIXELS_DECLARADOS_MAXIMOS no cabecalho, PIXELS_MAXIMOS a
    decodificar, ou JPEG progressivo ou CMYK acima deste) ou imagem toda branca.
    """
    from PIL import Image

    try:
        with Image.open(io.BytesIO(bruto), formats=FORMATOS_ACEITOS) as foto:
            pixels = _decodificar(foto)
            if pixels is not foto:
                foto.close()  # solta o original antes das proximas copias
            # Reduz no proprio objeto; o que ja cabe fica como esta.
            limite = (LADO_DE_TRABALHO, LADO_DE_TRABALHO)
            pixels.thumbnail(limite, Image.Resampling.LANCZOS)
            return _enquadrar(pixels)
    except ValueError:
        raise
    except Exception as exc:  # noqa: BLE001 - arquivo quebrado levanta de tudo
        raise ValueError(f"Foto que nao da para tratar: {exc}") from exc


def _decodificar(foto: Image.Image) -> Image.Image:
    """A foto em RGB, ja em pe e com a transparencia pintada de branco.

    O tamanho e conferido antes de decodificar, so com o cabecalho. Devolve a
    propria `foto` quando ela ja serve.
    """
    from PIL import Image, ImageOps

    largura, altura = foto.size
    area = largura * altura
    if min(largura, altura) < LADO_MINIMO or area > PIXELS_DECLARADOS_MAXIMOS:
        raise ValueError(f"Foto de tamanho recusado: {largura}x{altura}")
    if area > PIXELS_MAXIMOS:
        # No progressivo o libjpeg guarda os coeficientes da foto inteira, mesmo
        # decodificando pela metade (medido: +80 a +165 MiB). O CMYK, de quatro
        # canais, tambem fica de fora.
        progressivo = foto.info.get("progressive") or foto.info.get("progression")
        if progressivo or foto.mode == "CMYK":
            raise ValueError(
                f"Foto grande demais em progressivo ou CMYK: {largura}x{altura}"
            )
        # So o JPEG atende ao draft, que aqui o decodifica pela metade. Abaixo
        # do teto ele nao e chamado: tiraria detalhe de que o produto precisa
        # depois de aparada a borda.
        foto.draft("RGB", (largura // 2, altura // 2))
        if foto.width * foto.height > PIXELS_MAXIMOS:
            raise ValueError(f"Foto grande demais para abrir: {largura}x{altura}")
    ImageOps.exif_transpose(foto, in_place=True)
    if foto.has_transparency_data:
        com_alfa = foto if foto.mode == "RGBA" else foto.convert("RGBA")
        sobre_branco = Image.new("RGB", com_alfa.size, "white")
        sobre_branco.paste(com_alfa, mask=com_alfa)
        return sobre_branco
    return foto if foto.mode == "RGB" else foto.convert("RGB")


def _enquadrar(foto: Image.Image) -> bytes:
    """Apara a borda quase branca, encaixa o produto no quadrado e grava."""
    from PIL import Image, ImageFilter

    # Acende o canal que se afasta do branco mais que a tolerancia. O getbbox
    # conta o pixel com qualquer canal aceso, ou seja, vale o maior dos tres:
    # amarelo claro, que sumiria numa conversao para cinza, fica no recorte.
    caixa = foto.point(lambda v: 255 if v < 255 - TOLERANCIA_DO_BRANCO else 0).getbbox()
    if caixa is None:
        raise ValueError("Foto toda branca")
    largura, altura = caixa[2] - caixa[0], caixa[3] - caixa[1]
    fator = min(AREA_DO_PRODUTO / largura, AREA_DO_PRODUTO / altura, AMPLIACAO_MAXIMA)
    # Um risco de 1 px reduzido arredondaria para zero.
    tamanho = (max(1, round(largura * fator)), max(1, round(altura * fator)))
    # `box` recorta e redimensiona numa passada, sem criar o recorte antes.
    produto = foto.resize(tamanho, Image.Resampling.LANCZOS, box=caixa)
    if fator > AMPLIACAO_QUE_PEDE_NITIDEZ:
        nitidez = ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2)
        produto = produto.filter(nitidez)

    tela = Image.new("RGB", (LADO, LADO), "white")
    tela.paste(produto, ((LADO - tamanho[0]) // 2, (LADO - tamanho[1]) // 2))
    saida = io.BytesIO()
    tela.save(saida, "JPEG", quality=QUALIDADE, optimize=True)
    return saida.getvalue()
