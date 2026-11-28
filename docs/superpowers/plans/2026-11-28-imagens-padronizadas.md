# Imagens padronizadas Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Toda foto da coleta chega ao grupo como JPEG 1080x1080 de fundo branco, na maior resolução que a CDN entrega.

**Architecture:** Dois módulos puros (`imagem_fontes` escolhe os endereços, `imagem` trata os bytes) ligados em um único ponto, `Evolution.send_post`. Falha em qualquer etapa volta ao envio de hoje.

**Tech Stack:** Python 3.12, Pillow, httpx, pytest.

**Spec:** `docs/superpowers/specs/2026-11-28-imagens-padronizadas-design.md`

## Global Constraints

- Saída: JPEG RGB 1080x1080, fundo branco, qualidade 90; produto em no máximo 1000x1000 (margem de 40 px).
- Ampliação máxima 2,5; nitidez leve só quando o fator passa de 1,2.
- Entrada aceita: JPEG (inclui MPO), PNG, WEBP; no máximo 16.000.000 pixels no cabeçalho e 7.000.000 a decodificar; lado mínimo 50 px; lado de trabalho até 2000 px.
- Foto em arquivo local não muda. Backend `cloud`, assistente e site não mudam.
- `IMAGEM_PADRONIZADA` ligada por padrão; `false`, `0` ou `no` desliga.
- Nada gravado em disco.
- Nunca mover, ler ou editar `.env`.
- Comentários e identificadores em português, no estilo dos arquivos vizinhos; linha de até 88 colunas.
- Testes sem rede. Rodar com `PYTHONPATH=$PWD/src TZ=UTC python -m pytest -q -p no:cacheprovider`.
- Tarefas 1 e 2 rodam em paralelo e não tocam nos mesmos arquivos. A 3 depende das duas.

## Review Focus

- Foto ambientada, sem borda branca: sai inteira, com faixas brancas, nunca cortada (Tarefa 2).
- Variante grande que devolve 404 ou o pixel GIF: cai para o endereço original (Tarefa 3).
- PNG transparente, paleta ou CMYK: fundo branco, nunca preto, sem erro (Tarefa 2).
- Arquivo truncado ou grande demais: recusado, e o post segue pelo caminho antigo (Tarefas 2 e 3).
- Evolution recusa os bytes tratados: o post sai pelo caminho antigo, uma vez só (Tarefa 3).

---

### Task 1: Endereços em alta resolução

**Files:**
- Create: `src/promo/imagem_fontes.py`
- Test: `tests/test_imagem_fontes.py`

**Interfaces:**
- Produces: `variantes_em_alta(url: str) -> list[str]`, do melhor para o original; o original é sempre o último item; sem repetição.

- [ ] **Step 1: Escrever os testes**

```python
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
```

- [ ] **Step 2: Rodar e ver falhar** — `pytest tests/test_imagem_fontes.py`. Esperado: `ModuleNotFoundError: promo.imagem_fontes`.
- [ ] **Step 3: Implementar** `variantes_em_alta` com `urllib.parse.urlsplit`, comparando o hostname (igual ao domínio ou subdomínio dele). ML: nome do arquivo começa com `D_` e termina em `-<A-Z>.<jpg|jpeg|png|webp>`. Amazon: regras da spec.
- [ ] **Step 4: Rodar e ver passar.**
- [ ] **Step 5: Commit** `feat: pedir à CDN a maior versão da foto do produto`

---

### Task 2: Tratamento da foto

**Files:**
- Create: `src/promo/imagem.py`
- Modify: `requirements.txt`, `pyproject.toml` (`Pillow>=11` nas dependências do projeto)
- Test: `tests/test_imagem.py`

**Interfaces:**
- Produces: `padronizar(bruto: bytes) -> bytes`; levanta somente `ValueError`. Constantes `LADO = 1080`, `MARGEM = 40`, `AMPLIACAO_MAXIMA = 2.5`, `QUALIDADE = 90`, `PIXELS_MAXIMOS = 16_000_000`, `LADO_MINIMO = 50`, `TOLERANCIA_DO_BRANCO = 8`.

- [ ] **Step 1: Escrever os testes**

```python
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
```

- [ ] **Step 2: Rodar e ver falhar** — `pytest tests/test_imagem.py`. Esperado: `ModuleNotFoundError: promo.imagem`.
- [ ] **Step 3: Implementar** `padronizar`. Ordem: abrir; validar formato e tamanho antes de decodificar; `img.draft("RGB", (1000, 1000))`; `ImageOps.exif_transpose`; compor em branco o que tiver transparência; converter para RGB; aparar (máscara onde o **maior** dos três canais da diferença para o branco passa de 8); `fator = min(1000 / largura, 1000 / altura, 2.5)`; Lanczos; `UnsharpMask(radius=1.2, percent=60, threshold=2)` se `fator > 1.2`; colar no centro; salvar com `quality=90, optimize=True`. Converter qualquer erro do Pillow (`OSError`, `SyntaxError`, `DecompressionBombError`, `ValueError`) em `ValueError`.
- [ ] **Step 4: Rodar e ver passar.**
- [ ] **Step 5: Commit** `feat: padronizar a foto do produto em quadrado branco`

---

### Task 3: Ligar no envio

**Files:**
- Modify: `src/promo/imagem.py` (acrescentar `preparar_foto`)
- Modify: `src/promo/config.py` (junto de `entrega_continua`)
- Modify: `src/promo/delivery/evolution.py` (`send_post`)
- Modify: `tests/conftest.py`, `.env.sample` (junto de `ENTREGA_CONTINUA`), `README.md`
- Test: `tests/test_envio_padronizado.py`

**Interfaces:**
- Consumes: `variantes_em_alta(url) -> list[str]` (Task 1), `padronizar(bytes) -> bytes` (Task 2), `baixar_foto_do_cartao(imagem: str) -> bytes` (já existe em `evolution.py`).
- Produces: `preparar_foto(url: str, baixar: Callable[[str], bytes]) -> bytes | None` em `imagem.py`; `config.imagem_padronizada() -> bool`.

- [ ] **Step 1: Escrever os testes**

```python
import base64
import io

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


@pytest.mark.parametrize(
    "valor, ligada",
    [(None, True), ("", True), ("true", True), ("false", False), ("0", False),
     (" No ", False)],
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
```

- [ ] **Step 2: Rodar e ver falhar** — `pytest tests/test_envio_padronizado.py`.
- [ ] **Step 3: Implementar.**
  - `preparar_foto`: para cada variante, `padronizar(baixar(variante))`; captura `Exception`, registra em `log.debug` no logger `promo` e segue; se nenhuma serviu, um `log.warning` com a URL e devolve `None`.
  - `config.imagem_padronizada()`: mesmo formato de `entrega_continua()`, chave `IMAGEM_PADRONIZADA`, padrão `"true"`.
  - `send_post`: dentro do ramo `if image_url and len(text) <= CAPTION_LIMIT`, antes das tentativas por URL. Com a chave ligada e foto pronta, `return self._enviar_bytes(...)`; `NotConnected` sobe; outra exceção vira `log.warning` e o código segue para o caminho de hoje. Atualizar a docstring.
  - `tests/conftest.py`: fixture `autouse` `sem_preparo_de_foto` que troca `promo.delivery.evolution.preparar_foto` por `lambda url, baixar: None`, com docstring dizendo que a suíte não baixa foto pela rede.
  - `.env.sample`: `IMAGEM_PADRONIZADA=true` com comentário de três linhas.
  - `README.md`: seção curta "Fotos dos produtos" com o formato, o que não muda e a chave.
- [ ] **Step 4: Rodar a suíte inteira.** Esperado: tudo passa.
- [ ] **Step 5: Commit** `feat: enviar ao grupo a foto padronizada dos produtos da coleta`
