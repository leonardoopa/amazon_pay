"""O que dá para aproveitar do texto que foi para o grupo.

O post é a única fonte de três coisas que a página precisa: o link que leva o
nosso código de afiliado, o cupom, e a instrução que faz o preço valer
("selecione a loja X"). `products.url` é o endereço limpo do anúncio e não
rende comissão nenhuma.
"""

from __future__ import annotations

import re

from django.utils.html import escape
from django.utils.safestring import mark_safe

URL = re.compile(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s*_~<>\"']*)?", re.I)
# Só endereço que carrega o nosso código. Um link de loja sem ele não serve:
# para isso já existe `products.url`.
AFILIADO_ML = re.compile(r"^https?://(?:meli\.la|mercadolivre\.com(?:\.br)?/sec)/\S+")
AFILIADO_AMAZON = re.compile(
    r"^https?://(?:www\.)?amazon\.com\.br/\S*[?&]tag=[\w-]+", re.I
)

ROTULO_DE_CUPOM = re.compile(r"cupo(?:m|ns)", re.I)
# Código entre asteriscos ou crases, que é como os grupos escrevem, ou logo
# depois da palavra "cupom" quando tem número ("com o cupom LIMPA15").
CODIGO_MARCADO = re.compile(r"[*`]([A-Z0-9]{4,24})[*`]")
CODIGO_SOLTO = re.compile(r"(?i:cupom)\s*:?\s+(?=[A-Z0-9]*\d)([A-Z0-9]{4,24})\b")
NAO_E_CODIGO = {
    *("ANUNCIO", "APLIQUE", "CUPOM", "CUPONS", "DESCONTO", "FRETE", "GRATIS"),
    *("LINK", "LOJA", "MELI", "OFERTA", "PAGINA", "PROMO", "RESGATE", "SITE"),
}

# A assinatura que o bot põe no fim de todo post, e as linhas que sobram sem o
# link que apresentavam.
ASSINATURA = re.compile(
    r"recebeu encaminhado\?|/entrar/\?de=post|^\W*afiliado\W*$", re.I
)
SO_ROTULO = re.compile(
    r"^[\W_]*(?:link(?: para compra| da oferta| do produto)?|compre(?: aqui)?"
    r"|comprar|acesse|pegar? (?:promo[cç][aã]o|oferta))?[\W_]*$",
    re.I,
)


def link_de_afiliado(texto: str) -> str | None:
    """O primeiro link nosso no texto do post, ou None."""
    for url in URL.findall(texto or ""):
        completa = url if url.lower().startswith("http") else f"https://{url}"
        if AFILIADO_ML.match(completa) or AFILIADO_AMAZON.match(completa):
            return completa
    return None


def cupons(texto: str) -> tuple[str, ...]:
    """Códigos de cupom citados no post, na ordem, sem repetir."""
    achados: list[str] = []
    for linha in (texto or "").splitlines():
        if not ROTULO_DE_CUPOM.search(linha):
            continue
        for codigo in CODIGO_MARCADO.findall(linha) + CODIGO_SOLTO.findall(linha):
            so_numero = codigo.isdigit()
            if not so_numero and codigo not in NAO_E_CODIGO and codigo not in achados:
                achados.append(codigo)
    return tuple(achados)


def _formatar(linha: str) -> str:
    """Uma linha com a marcação do WhatsApp em HTML. Escapa antes de marcar."""
    seguro = escape(linha.strip())
    seguro = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"<strong>\1</strong>", seguro)
    return re.sub(r"(?<!\w)~([^~\n]+)~(?!\w)", r"<s>\1</s>", seguro)


def como_foi_no_grupo(texto: str):
    """O post em HTML, sem link nem assinatura. "" quando não sobra nada.

    O link sai porque o botão da página faz esse papel e conta a saída.
    """
    blocos: list[list[str]] = [[]]
    for linha in (texto or "").splitlines():
        if ASSINATURA.search(linha):
            continue
        sem_link = URL.sub(
            lambda m: "" if "/" in m.group(0) else m.group(0), linha
        ).strip()
        if not sem_link or SO_ROTULO.match(sem_link):
            if blocos[-1]:
                blocos.append([])
            continue
        blocos[-1].append(_formatar(sem_link))
    # Seguro: cada linha passou por `escape` antes de ganhar <strong> e <s>.
    return mark_safe(  # noqa: S308
        "".join(f"<p>{'<br>'.join(bloco)}</p>" for bloco in blocos if bloco)
    )
