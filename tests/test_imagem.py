import io

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFile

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


@pytest.mark.parametrize("tamanho", [(3000, 3000), (4000, 2000), (2999, 2999)])
def test_jpeg_grande_e_reduzido_pelo_decodificador_e_aceito(tamanho):
    img = Image.new("RGB", tamanho, VERMELHO)
    saida = abrir(padronizar(em_bytes(img, "JPEG")))
    assert saida.size == (1080, 1080)


@pytest.mark.parametrize(
    "modo, cor, extra",
    [("RGB", VERMELHO, {"progressive": True}), ("CMYK", (0, 255, 255, 0), {})],
    ids=["progressivo", "cmyk"],
)
def test_jpeg_grande_progressivo_ou_cmyk_e_recusado_sem_decodificar(
    monkeypatch, modo, cor, extra
):
    # O libjpeg guarda os coeficientes da foto inteira, mesmo reduzindo pela metade.
    bruto = em_bytes(Image.new(modo, (4000, 4000), cor), "JPEG", **extra)
    decodificadas = []
    carregar = ImageFile.ImageFile.load

    def espiar(foto):
        decodificadas.append(foto.size)
        return carregar(foto)

    monkeypatch.setattr(ImageFile.ImageFile, "load", espiar)
    with pytest.raises(ValueError, match="em progressivo ou CMYK"):
        padronizar(bruto)
    assert decodificadas == []


def test_jpeg_progressivo_pequeno_e_aceito():
    img = Image.new("RGB", (800, 500), VERMELHO)
    bruto = em_bytes(img, "JPEG", progressive=True)
    assert abrir(bruto).info.get("progressive")
    assert abrir(padronizar(bruto)).size == (1080, 1080)


def test_png_grande_demais_para_decodificar_e_recusado():
    with pytest.raises(ValueError):
        padronizar(em_bytes(Image.new("RGB", (3000, 3000), VERMELHO)))


def test_listras_finas_de_foto_grande_continuam_visiveis():
    # Listras de 2 px a partir de uma coluna impar: um JPEG decodificado pela
    # metade as perde por inteiro, e o produto vira uma mancha lisa.
    img = Image.new("RGB", (2400, 2400), "white")
    desenho = ImageDraw.Draw(img)
    desenho.rectangle((651, 651, 1750, 1750), fill=(200, 200, 200))
    for x in range(651, 1751, 4):
        desenho.rectangle((x, 651, x + 1, 1750), fill="black")
    saida = abrir(padronizar(em_bytes(img, "JPEG", quality=95))).convert("L")
    linha = saida.crop((100, 540, 980, 541)).tobytes()
    media = sum(linha) / len(linha)
    assert sum(abs(v - media) for v in linha) / len(linha) > 40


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
