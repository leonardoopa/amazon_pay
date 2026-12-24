"""Um banco do bot de verdade para os testes do site.

Nos testes `promos` espelha `default`, e as tabelas do bot não existem lá. Isso
serve para exercitar o site sem o banco; para exercitar com ele, `ComBancoDoBot`
cria um SQLite com o schema do próprio bot e aponta a conexão para o arquivo.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.db import connections
from django.db.utils import load_backend
from django.test import TestCase
from django.utils import timezone

from .temas import temas

# O pacote do bot não precisa estar instalado: basta o código ao lado.
SRC = str(settings.PROJECT_ROOT / "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from promo.db import aplicar_schema  # noqa: E402

LINK = "https://meli.la/1AbCdEf"


class ComBancoDoBot(TestCase):
    databases = {"default", "promos"}

    def setUp(self):
        cache.clear()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.bot = sqlite3.connect(self.pasta / "promos.db", isolation_level=None)
        self.bot.row_factory = sqlite3.Row
        self.addCleanup(self.bot.close)
        aplicar_schema(self.bot)

        original = connections["promos"]
        config = deepcopy(original.settings_dict)
        config["NAME"] = str(self.pasta / "promos.db")
        nova = load_backend(config["ENGINE"]).DatabaseWrapper(config, "promos")
        connections["promos"] = nova
        self.addCleanup(connections.__setitem__, "promos", original)
        self.addCleanup(nova.close)

        espia = mock.patch("vitrine.fotos.pasta", return_value=self.pasta / "fotos")
        espia.start()
        self.addCleanup(espia.stop)

    def produto(self, external_id="MLB1", titulo="Panela", source="mercadolivre", **k):
        pid = f"{source}:{external_id}"
        self.bot.execute(
            "INSERT INTO products VALUES (?,?,?,?,?,?,NULL,'2026-01-01','2026-01-01')",
            (
                pid,
                source,
                external_id,
                titulo,
                k.get("url", f"https://produto.mercadolivre.com.br/{external_id}"),
                k.get("foto", "https://http2.mlstatic.com/D_NQ_NP_1-MLB1-P.webp"),
            ),
        )
        for atras, preco in enumerate(reversed(k.get("precos", ()))):
            dia = timezone.localdate() - timedelta(days=atras)
            self.bot.execute(
                "INSERT INTO price_history VALUES (?,?,?,NULL,1)",
                (pid, dia.isoformat(), preco),
            )
        return pid

    def post(self, pid, preco=50.0, antes=100.0, **k):
        quando = timezone.now() - timedelta(minutes=k.get("minutos", 5))
        self.bot.execute(
            "INSERT INTO posts (product_id, price, baseline, discount_pct, copy,"
            " image_url, grupo_jid, verified, status, created_at, sent_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                preco,
                antes,
                round((antes - preco) / antes * 100, 1) if antes else 0,
                k.get("texto", f"*Oferta*\n\n{LINK}"),
                k.get("foto"),
                k.get("jid", ""),
                k.get("medida", 0),
                k.get("status", "sent"),
                quando.isoformat(),
                quando.isoformat(),
            ),
        )


def jid(slug: str) -> str:
    return next(tema.jid for tema in temas() if tema.slug == slug)
