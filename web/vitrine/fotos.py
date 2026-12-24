"""A foto do produto: endereço para a página e a versão leve das que são nossas.

Quando o grupo de origem anexa uma foto, o bot grava o arquivo no volume e põe
o caminho dele (`/app/data/fotos/X.jpg`) em `image_url`. Isso não é endereço
que navegador abra, e a página mostrava imagem quebrada.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from django.conf import settings
from django.urls import reverse

LADO = 720
QUALIDADE = 80
# Só o nome que o bot grava. Sem barra e sem ponto extra, não há como sair da
# pasta de fotos.
NOME_DE_FOTO = re.compile(r"^[A-Za-z0-9_-]+\.jpg$")
# A coleta guarda a miniatura de 220 px (`-P`); o mesmo arquivo existe em 440
# (`-O`) e em 1000 (`-F`). O bot faz a mesma troca em `promo.imagem_fontes`.
MINIATURA_ML = re.compile(r"(mlstatic\.com/.*?/?D_[^/]*)-[A-Z]\.(?:jpe?g|png|webp)$")
# Endereço que recusa pedido de fora com 403: na página seria imagem quebrada.
RECUSAM = ("https://media.pelando.com.br/",)


def endereco(image_url: str | None) -> str:
    """O endereço que o navegador consegue abrir, ou "" quando não há foto."""
    if not image_url or image_url.startswith(RECUSAM):
        return ""
    if image_url.startswith(("http://", "https://")):
        return MINIATURA_ML.sub(r"\1-F.webp", image_url)
    nome = image_url.rsplit("/", 1)[-1]
    # O bot apaga foto antiga. Sem o arquivo a página mostra a marca, e não
    # um pedido que volta 404.
    if not NOME_DE_FOTO.match(nome) or not (pasta() / nome).is_file():
        return ""
    return reverse("vitrine:foto", args=[nome])


def pasta() -> Path:
    return Path(settings.DATABASES["promos"]["NAME"]).parent / "fotos"


def leve(nome: str) -> Path | None:
    """Caminho da foto reduzida em WebP, criada na primeira visita."""
    if not NOME_DE_FOTO.match(nome):
        return None
    original = pasta() / nome
    destino = Path(settings.FOTOS_LEVES) / f"{original.stem}.webp"
    if destino.is_file():
        return destino
    if not original.is_file():
        return None

    from PIL import Image, ImageOps

    destino.parent.mkdir(parents=True, exist_ok=True)
    # Dois workers podem chegar juntos: cada um grava o seu e troca no fim.
    parcial = destino.with_suffix(f".{os.getpid()}.tmp")
    try:
        with Image.open(original) as imagem:
            imagem.draft("RGB", (LADO, LADO))
            reta = ImageOps.exif_transpose(imagem).convert("RGB")
            reta.thumbnail((LADO, LADO))
            reta.save(parcial, "WEBP", quality=QUALIDADE)
        parcial.replace(destino)
    except (OSError, ValueError):
        parcial.unlink(missing_ok=True)
        return None
    return destino
