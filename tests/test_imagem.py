import io

import pytest
from PIL import Image, ImageChops

from promo.imagem import padronizar

VERMELHO = (200, 0, 0)


def em_bytes(img, formato="PNG", **extra):
    saida = io.BytesIO()
    img.save(saida, formato, **extra)
    return saida.getvalue()


def abrir(bruto):
    return Image.open(io.BytesIO(bruto))


def caixa(img):
    """Retangulo do que nao e branco, com folga para o ruido do JPEG."""
    img = img.convert("RGB")
    dif = ImageChops.difference(img, Image.new("RGB", img.size, "white"))
    return dif.convert("L").point(lambda v: 255 if v > 20 else 0).getbbox()


def perto(a, b, folga=3):
    return all(abs(x - y) <= folga for x, y in zip(a, b))


@pytest.mark.parametrize("formato", ["PNG", "JPEG", "WEBP"])
def test_saida_e_jpeg_quadrado_de_1080(formato):
    saida = abrir(padronizar(em_bytes(Image.new("RGB", (500, 300), VERMELHO), formato)))
    assert (saida.format, saida.size, saida.mode) == ("JPEG", (1080, 1080), "RGB")


def test_foto_sem_borda_fica_inteira_e_centralizada():
    saida = abrir(padronizar(em_bytes(Image.new("RGB", (800, 500), (30, 90, 160)))))
    assert perto(caixa(saida), (40, 227, 1040, 852))


def test_borda_branca_e_aparada_e_o_produto_enche_a_margem():
    img = Image.new("RGB", (1000, 1000), "white")
    img.paste(VERMELHO, (50, 60, 250, 460))
    assert perto(caixa(abrir(padronizar(em_bytes(img)))), (290, 40, 790, 1040))


def test_borda_quase_branca_tambem_e_aparada():
    img = Image.new("RGB", (1000, 1000), (250, 250, 250))
    img.paste(VERMELHO, (300, 300, 700, 700))
    assert perto(caixa(abrir(padronizar(em_bytes(img)))), (40, 40, 1040, 1040))


def test_ampliacao_tem_teto():
    saida = abrir(padronizar(em_bytes(Image.new("RGB", (100, 100), VERMELHO))))
    assert perto(caixa(saida), (415, 415, 665, 665))


def test_transparencia_vira_branco():
    img = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    img.paste((200, 0, 0, 255), (100, 100, 300, 300))
    saida = abrir(padronizar(em_bytes(img)))
    assert min(saida.getpixel((5, 5))) > 250
    assert perto(caixa(saida), (290, 290, 790, 790))


def test_paleta_com_transparencia_vira_branco():
    img = Image.new("P", (400, 400), 0)
    img.putpalette([0, 0, 0, 200, 0, 0])
    img.paste(1, (100, 100, 300, 300))
    saida = abrir(padronizar(em_bytes(img, transparency=0)))
    assert min(saida.getpixel((5, 5))) > 250


def test_cmyk_sai_em_rgb():
    img = Image.new("CMYK", (300, 300), (0, 255, 255, 0))
    saida = abrir(padronizar(em_bytes(img, "JPEG")))
    assert saida.mode == "RGB" and saida.getpixel((540, 540))[0] > 150


def test_respeita_a_orientacao_exif():
    img = Image.new("RGB", (600, 300), VERMELHO)
    exif = Image.Exif()
    exif[0x0112] = 6
    esquerda, topo, direita, base = caixa(
        abrir(padronizar(em_bytes(img, "JPEG", exif=exif)))
    )
    assert base - topo > direita - esquerda


@pytest.mark.parametrize(
    "bruto",
    [
        b"",
        b"isto nao e imagem" * 100,
        em_bytes(Image.new("P", (200, 200), 0), "GIF"),
        em_bytes(Image.new("RGB", (200, 200), VERMELHO), "BMP"),
        em_bytes(Image.new("RGB", (40, 400), VERMELHO)),
        em_bytes(Image.new("RGB", (300, 300), "white")),
        em_bytes(Image.new("L", (4100, 4100), 0)),
        em_bytes(Image.effect_noise((600, 600), 80).convert("RGB"), "JPEG")[:2000],
    ],
    ids=["vazio", "lixo", "gif", "bmp", "estreita", "branca", "gigante", "cortada"],
)
def test_recusa_o_que_nao_da_para_tratar(bruto):
    with pytest.raises(ValueError):
        padronizar(bruto)
