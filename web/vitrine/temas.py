"""Os grupos da comunidade por assunto, lidos do `watchlist.json` do bot.

A lista não é repetida aqui: é o bot que decide o que vai para cada grupo, e uma
cópia no site ficaria velha na primeira mudança. A regra de casar título com
tema é a de `promo.db.tem_tema`; `tests_temas.py` confere as duas lado a lado.
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from django.conf import settings
from django.utils.text import slugify

GERAL = "geral"

# Uma linha por grupo, na voz da página. Tema novo no watchlist entra sem ela.
RESUMOS = {
    GERAL: "Tudo que aparece: casa, tecnologia, mercado, moda.",
    "mulheres": "Cabelo, pele, maquiagem, moda e casa.",
    "esportes": "Tênis, treino, suplemento e roupa esportiva.",
    "perfumes": "Importados, árabes e nacionais.",
    "casa": "Cozinha, cama, limpeza e ferramentas.",
}


@dataclass(frozen=True)
class Tema:
    slug: str
    nome: str
    jid: str = ""
    termos: tuple[str, ...] = ()
    exclui: tuple[str, ...] = ()
    exige: tuple[str, ...] = ()

    @property
    def geral(self) -> bool:
        return self.slug == GERAL

    @property
    def resumo(self) -> str:
        return RESUMOS.get(self.slug, "")

    def aceita(self, titulo: str) -> bool:
        """O título é assunto deste grupo? O Geral não tem assunto próprio."""
        if not self.termos:
            return False
        texto = sem_acento(titulo)
        if any(termo in texto for termo in self.exclui):
            return False
        if self.exige and not any(termo in texto for termo in self.exige):
            return False
        return any(termo in texto for termo in self.termos)


def sem_acento(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


def _termos(cru: dict, chave: str) -> tuple[str, ...]:
    return tuple(sem_acento(t) for t in cru.get(chave) or () if t.strip())


@lru_cache(maxsize=1)
def temas() -> tuple[Tema, ...]:
    """O Geral primeiro, depois os outros na ordem do watchlist.

    Arquivo ausente ou inválido devolve só o Geral: o site abre do mesmo jeito.
    """
    try:
        cru = json.loads(
            (settings.PROJECT_ROOT / "watchlist.json").read_text(encoding="utf-8")
        )
        grupos = cru.get("grupos") or []
    except (OSError, ValueError):
        grupos = []

    lidos = []
    for grupo in grupos:
        # "Comunidade do Desconto - Perfumes" vira "Perfumes".
        nome = grupo["nome"].rsplit(" - ", 1)[-1].strip()
        lidos.append(
            Tema(
                slug=slugify(nome),
                nome=nome,
                jid=(grupo.get("jid") or "").strip(),
                termos=_termos(grupo, "temas"),
                exclui=_termos(grupo, "exclui"),
                exige=_termos(grupo, "exige"),
            )
        )
    if not any(tema.geral for tema in lidos):
        lidos.append(Tema(slug=GERAL, nome="Geral"))
    return tuple(sorted(lidos, key=lambda tema: not tema.geral))


def tema_por_slug(slug: str) -> Tema | None:
    return next((tema for tema in temas() if tema.slug == slug), None)


def slugs_da_oferta(titulo: str, jids: set[str]) -> tuple[str, ...]:
    """Assuntos da oferta: os grupos que a receberam e os que o título casa.

    O Geral recebe de tudo, então não conta como assunto.
    """
    return tuple(
        tema.slug
        for tema in temas()
        if not tema.geral and (tema.jid in jids or tema.aceita(titulo))
    )
