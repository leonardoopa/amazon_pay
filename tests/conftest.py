"""Fixtures compartilhadas pela suíte do bot.

Existe por causa de uma armadilha concreta: `collect()` abre o banco por conta
própria, via `connect()` do módulo, para decidir se está na hora de descobrir
produto novo. Quem chama `collect()` num teste sem substituir esse `connect`
acaba abrindo o SQLite real do ambiente -- que no CI é um arquivo recém-criado,
sem schema, e o teste morre em `no such table: meta` num ponto que não tem nada
a ver com o que ele estava verificando.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo.db import SCHEMA  # noqa: E402


class ContextoDeConexao:
    """Deixa a conexão de teste passar pelo `with connect() as conn`."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn

    def __enter__(self) -> sqlite3.Connection:
        return self.conn

    def __exit__(self, *args: object) -> None:
        self.conn.commit()


@pytest.fixture
def banco_em_memoria(monkeypatch) -> sqlite3.Connection:
    """Banco com schema, em memória, no lugar do que o pipeline abriria.

    Devolve a conexão para o teste que quiser semear dado nela. Quem só precisa
    que o pipeline não toque em disco pode pedir a fixture e ignorar o retorno.
    """
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    monkeypatch.setattr("promo.pipeline.connect", lambda: ContextoDeConexao(conn))
    return conn


@pytest.fixture(autouse=True)
def sem_janela_de_silencio(monkeypatch):
    """Desliga a janela de silencio em toda a suite, por padrao.

    Entre 23:00 e 07:00 `run()`, `drip_once()` e `flush_pending()` nao fazem
    nada. Sem esta fixture, qualquer teste de coleta ou de entrega passa de dia
    e falha de madrugada -- ele estaria medindo a hora do relogio em vez do
    codigo.

    Nao e hipotese: o runner do GitHub roda em UTC, entrou na janela (quando ela
    so esticava o intervalo), e dois testes de gotejamento vieram com intervalos
    6x maiores, barrando o deploy.

    Quem testa a janela em si sobrescreve com `monkeypatch.setenv`, que vale
    por ser aplicado depois desta fixture.
    """
    monkeypatch.setenv("QUIET_START", "")
    monkeypatch.setenv("QUIET_END", "")


@pytest.fixture(autouse=True)
def ml_sem_bloqueio():
    """A contagem de recusas do ML e do processo: um teste nao herda a do outro."""
    from promo import espelho
    from promo.sources import ml_linkbuilder, mercadolivre, ml_ofertas

    mercadolivre.PRECOS.zerar()
    ml_ofertas.PAGINAS.zerar()
    ml_linkbuilder.esquecer_recusas()
    espelho.PAGINAS_SOCIAIS.zerar()


@pytest.fixture(autouse=True)
def espelho_sem_links_guardados(monkeypatch):
    """Os links resolvidos do espelho sao do processo: um teste nao herda os do outro.

    A pausa antes de cada pagina do ML tambem sai: a suite nao espera de verdade.
    """
    from promo import espelho

    espelho.esquecer_links()
    monkeypatch.setattr(espelho, "_dormir", lambda segundos: None)
    # A foto por ASIN e pedida a Amazon: nenhum teste sai para a rede por ela.
    monkeypatch.setattr(espelho, "foto_existe", lambda asin: False)


@pytest.fixture(autouse=True)
def amazon_sempre_tem_foto(monkeypatch):
    """A suite nao consulta a Amazon pela rede para saber se a foto existe.

    Quem testa a checagem em si sobrescreve com `monkeypatch.setattr`.
    """
    from promo.sources import amazon_link

    monkeypatch.setattr(amazon_link, "foto_existe", lambda asin: True)


@pytest.fixture(autouse=True)
def sem_preparo_de_foto(monkeypatch):
    """A suite nao baixa foto pela rede para padroniza-la no envio.

    Quem testa o envio da foto tratada sobrescreve com `monkeypatch.setattr`.
    """
    monkeypatch.setattr(
        "promo.delivery.evolution.preparar_foto", lambda url, baixar: None
    )
