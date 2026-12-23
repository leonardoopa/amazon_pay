"""O ensaio do espelho: onde cada mensagem recente iria, sem gravar nada.

Roda o mesmo caminho de `espelhar` (troca de links, tema, cota, regra das 2
horas) sobre uma copia do banco em memoria. O banco de verdade fica como estava
e nada vai ao painel de links nem baixa foto.
"""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime
from pathlib import Path

import pytest

from promo import cli, espelho
from promo.db import init_db, mark_affiliate_blocked
from promo.espelho import LinhaDoEnsaio, _Regras
from promo.pipeline import GrupoDestino
from promo.sources.grupo_wa import Pista

CASA = "120363400000000001@g.us"
POR_TEMA = {
    "nome": "Economizei | 26",
    "jid": "9@g.us",
    "destino": "tema",
    "geral_por_hora": 2,
}
OUTRO = {
    "nome": "Economi-Z #46",
    "jid": "8@g.us",
    "destino": "tema",
    "geral_por_hora": 2,
}
AIR_FRYER = "Air Fryer Mondial 4 litros"
REGRAS = _Regras(
    grupos=(
        GrupoDestino(jid="", nome="Geral"),
        GrupoDestino(jid=CASA, nome="Casa", temas=("air fryer", "panela")),
    ),
    barrados=(),
    prioridade=(),
)


class _Config:
    base_url = "http://evolution"
    instance = "i"
    api_key = "k"


def mensagem(texto, id_msg, idade=60, foto=False):
    conteudo = {"imageMessage": {"caption": texto}} if foto else {"conversation": texto}
    return {
        "key": {"id": id_msg},
        "messageTimestamp": int(time.time()) - idade,
        "message": conteudo,
    }


def oferta(numero, id_msg=None, idade=60, foto=False):
    return mensagem(
        f"Oferta {numero}\nPor R$ 50,00\nhttps://meli.la/{numero}",
        id_msg or f"M{numero}",
        idade,
        foto,
    )


def _proibido(*args, **kwargs):
    raise AssertionError("o ensaio nao pode chegar aqui")


def _registrando_o_produto(builder, offer, url):
    """O link do ML como o espelho de verdade o entregaria, sem painel."""
    espelho._registrar_produto(offer)
    return "https://meli.la/NOSSO"


def contar(caminho, tabela):
    conn = sqlite3.connect(caminho)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {tabela}").fetchone()[0]
    finally:
        conn.close()


@pytest.fixture
def caminho(tmp_path, monkeypatch):
    arquivo = tmp_path / "promos.db"
    monkeypatch.setenv("DB_PATH", str(arquivo))
    init_db()
    return arquivo


@pytest.fixture
def ensaio(caminho, monkeypatch):
    """Um grupo-fonte por tema, a rede trocada por dubles e o banco em arquivo."""
    estado = {"mensagens": [], "titulos": {}, "lidos": [], "caminho": caminho}

    def ler(base_url, instancia, chave, jid, limite):
        estado["lidos"].append(jid)
        return estado["mensagens"]

    def produto(url):
        n = int(url.rsplit("/", 1)[1])
        return Pista(
            external_id=f"MLB{n}",
            titulo=estado["titulos"].get(n, f"Produto numero {n} sem tema"),
            origem="",
            url=f"https://www.mercadolivre.com.br/p/MLB{n}",
        )

    monkeypatch.setattr(espelho, "load_espelhos", lambda: [POR_TEMA])
    monkeypatch.setattr(espelho, "_config_da_evolution", lambda: _Config())
    monkeypatch.setattr(espelho, "_carregar_regras", lambda: REGRAS)
    monkeypatch.setattr(espelho, "ler_mensagens", ler)
    monkeypatch.setattr(espelho, "produto_do_link", produto)
    # O que o espelho de verdade usa e o ensaio nunca pode tocar.
    monkeypatch.setattr(espelho, "_link_builder", _proibido)
    monkeypatch.setattr(espelho, "baixar_foto", _proibido)
    return estado


def test_ensaio_nao_grava_no_banco(ensaio):
    caminho = ensaio["caminho"]
    ensaio["titulos"][1] = AIR_FRYER
    ensaio["mensagens"] = [oferta(1), oferta(2)]
    antes = {t: contar(caminho, t) for t in ("products", "posts", "meta")}

    linhas = espelho.ensaiar()

    assert [linha.destinos for linha in linhas] == [("Casa", "Geral"), ("Geral",)]
    assert {t: contar(caminho, t) for t in ("products", "posts", "meta")} == antes
    assert antes == {"products": 0, "posts": 0, "meta": 0}


def test_ensaio_nao_cria_o_banco_que_nao_existe(ensaio, tmp_path, monkeypatch):
    ausente = tmp_path / "outra" / "nao-existe.db"
    monkeypatch.setenv("DB_PATH", str(ausente))
    ensaio["mensagens"] = [oferta(1)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ("Geral",)
    assert not ausente.exists()


def test_ensaio_le_o_banco_em_wal_que_ninguem_tem_aberto(ensaio, caminho):
    conn = sqlite3.connect(caminho)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    for sufixo in ("-wal", "-shm"):
        Path(f"{caminho}{sufixo}").unlink(missing_ok=True)
    ensaio["mensagens"] = [oferta(1)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ("Geral",)
    assert not Path(f"{caminho}-wal").exists()


def test_ensaio_le_o_que_ainda_esta_so_no_wal(ensaio, caminho):
    """Com o bot escrevendo, a linha mais nova pode nao ter saido do `-wal`."""
    escritor = sqlite3.connect(caminho)
    try:
        escritor.execute("PRAGMA journal_mode = WAL")
        escritor.execute("PRAGMA wal_autocheckpoint = 0")
        escritor.execute(
            "INSERT INTO meta (key, value) VALUES (?, 'enfileirada')",
            (f"espelho:{POR_TEMA['jid']}:M1",),
        )
        escritor.commit()
        assert Path(f"{caminho}-wal").stat().st_size > 0
        # So o arquivo principal nao tem a linha: quem a ve leu o `-wal`.
        sem_wal = sqlite3.connect(f"{caminho.as_uri()}?immutable=1", uri=True)
        assert sem_wal.execute("SELECT COUNT(*) FROM meta").fetchone()[0] == 0
        sem_wal.close()
        ensaio["mensagens"] = [oferta(1)]

        (linha,) = espelho.ensaiar()
    finally:
        escritor.close()

    assert linha.motivo == "ja tratada pelo espelho (enfileirada)"


BANCO_ANTIGO = """
CREATE TABLE products (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL,
    title TEXT NOT NULL, url TEXT NOT NULL, image_url TEXT, category TEXT,
    first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL
);
CREATE TABLE posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id TEXT NOT NULL REFERENCES products(id),
    price REAL NOT NULL, baseline REAL NOT NULL, discount_pct REAL NOT NULL,
    copy TEXT NOT NULL, status TEXT NOT NULL, error TEXT,
    created_at TEXT NOT NULL, sent_at TEXT
);
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE affiliate_links (
    product_id TEXT PRIMARY KEY REFERENCES products(id),
    url TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE affiliate_blocked (
    product_id TEXT PRIMARY KEY REFERENCES products(id),
    reason TEXT NOT NULL, checked_at TEXT NOT NULL
);
"""


def estrutura(caminho):
    """(tabelas, colunas de posts) do arquivo, sem mudar nada nele."""
    conn = sqlite3.connect(f"file:{caminho}?mode=ro", uri=True)
    try:
        tabelas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        colunas = {r[1] for r in conn.execute("PRAGMA table_info(posts)")}
        return tabelas, colunas
    finally:
        conn.close()


def test_ensaio_migra_so_a_copia_de_um_banco_que_ainda_nao_tem_a_origem(
    ensaio, tmp_path, monkeypatch
):
    """Antes do deploy o banco de producao nao tem `posts.origem`: o ensaio roda
    mesmo assim, e o arquivo continua como estava."""
    antigo = tmp_path / "antigo.db"
    monkeypatch.setenv("DB_PATH", str(antigo))
    conn = sqlite3.connect(antigo)
    conn.executescript(BANCO_ANTIGO)
    conn.commit()
    conn.close()
    antes = estrutura(antigo)
    assert "origem" not in antes[1]
    ensaio["titulos"][1] = AIR_FRYER
    ensaio["mensagens"] = [oferta(1)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ("Casa", "Geral")
    assert estrutura(antigo) == antes


def test_ensaio_nao_pede_link_ao_painel_nem_baixa_foto(ensaio):
    ensaio["titulos"][1] = AIR_FRYER
    ensaio["mensagens"] = [oferta(1, foto=True)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ("Casa", "Geral")


def test_ensaio_mostra_destino_e_motivo(ensaio):
    ensaio["titulos"][1] = AIR_FRYER
    ensaio["mensagens"] = [
        oferta(1),
        mensagem(
            "Smart TV Samsung 50 Crystal\nPor R$ 2.000,00\nhttps://s.shopee.com.br/x",
            "TV",
            idade=30,
        ),
    ]

    air_fryer, tv = espelho.ensaiar()

    assert (air_fryer.grupo, air_fryer.titulo) == (POR_TEMA["nome"], AIR_FRYER)
    assert air_fryer.destinos == ("Casa", "Geral")
    assert tv.titulo == "Smart TV Samsung 50 Crystal"
    assert tv.destinos == ()
    assert "loja sem afiliado nosso" in tv.motivo


def test_ensaio_avisa_quando_a_falha_e_passageira(ensaio, monkeypatch):
    monkeypatch.setattr(espelho, "produto_do_link", lambda url: None)
    ensaio["mensagens"] = [oferta(1)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ()
    assert linha.motivo.startswith("tento de novo: nao achei o produto")


def test_ensaio_conta_a_hora_local_da_mensagem(ensaio):
    ensaio["mensagens"] = [oferta(1, idade=90)]

    (linha,) = espelho.ensaiar()

    assert isinstance(linha.quando, datetime)
    assert abs((datetime.now() - linha.quando).total_seconds() - 90) < 5


def test_ensaio_cota_e_2_horas_valem_dentro_do_ensaio(ensaio):
    ensaio["titulos"][1] = AIR_FRYER
    ensaio["mensagens"] = [oferta(1, "A", idade=120), oferta(1, "B", idade=60)]

    primeira, segunda = espelho.ensaiar()

    assert primeira.destinos == ("Casa", "Geral")
    assert segunda.destinos == ()
    assert "2 horas" in segunda.motivo


def test_ensaio_respeita_a_janela_de_horas(ensaio):
    ensaio["mensagens"] = [oferta(1, idade=4 * 3600)]

    assert espelho.ensaiar(horas=3) == []
    assert len(espelho.ensaiar(horas=5)) == 1


def test_ensaio_filtra_o_grupo_pelo_nome_sem_diferenciar_maiuscula(ensaio, monkeypatch):
    monkeypatch.setattr(espelho, "load_espelhos", lambda: [POR_TEMA, OUTRO])
    ensaio["mensagens"] = [oferta(1)]

    linhas = espelho.ensaiar(filtro="ECONOMI-z")

    assert ensaio["lidos"] == [OUTRO["jid"]]
    assert {linha.grupo for linha in linhas} == {OUTRO["nome"]}


def test_ensaio_ignora_o_silencio(ensaio, monkeypatch):
    monkeypatch.setattr(espelho, "em_horario_silencioso", lambda: True)
    ensaio["mensagens"] = [oferta(1)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ("Geral",)


def test_ensaio_nao_simula_de_novo_o_que_o_espelho_ja_tratou(ensaio, monkeypatch):
    ensaio["titulos"][1] = AIR_FRYER
    ensaio["mensagens"] = [oferta(1, idade=120)]
    with monkeypatch.context() as de_verdade:
        de_verdade.setattr(espelho, "_link_builder", lambda: None)
        de_verdade.setattr(espelho, "_link_do_ml", _registrando_o_produto)
        assert espelho.espelhar() == 1
    ensaio["mensagens"].append(oferta(2))

    tratada, nova = espelho.ensaiar()

    assert tratada.titulo == "Oferta 1"
    assert tratada.destinos == ()
    assert tratada.motivo == "ja tratada pelo espelho (enfileirada)"
    assert nova.destinos == ("Geral",)
    assert nova.motivo != tratada.motivo


def test_ensaio_nao_deixa_o_link_de_mentira_guardado(ensaio, monkeypatch):
    abertas = []
    produto = espelho.produto_do_link

    def contado(url):
        abertas.append(url)
        return produto(url)

    monkeypatch.setattr(espelho, "produto_do_link", contado)
    ensaio["mensagens"] = [oferta(1)]

    espelho.ensaiar()

    assert espelho._LINKS == {}
    espelho.ensaiar()
    assert len(abertas) == 2


def test_ensaio_respeita_a_recusa_do_programa_que_o_banco_ja_tem(ensaio, caminho):
    conn = sqlite3.connect(caminho)
    conn.execute(
        "INSERT INTO products (id, source, external_id, title, url, first_seen_at,"
        " last_seen_at) VALUES ('mercadolivre:MLB1', 'mercadolivre', 'MLB1', 'x',"
        " 'u', 'x', 'x')"
    )
    mark_affiliate_blocked(conn, "mercadolivre:MLB1", "URL not allowed")
    conn.commit()
    conn.close()
    ensaio["mensagens"] = [oferta(1)]

    (linha,) = espelho.ensaiar()

    assert linha.destinos == ()
    assert "fora do programa de afiliados" in linha.motivo


def test_ensaio_devolve_o_banco_normal_ao_terminar(ensaio, monkeypatch):
    vistos = []

    def ler(*args):
        vistos.append(espelho._CLONE)
        return ensaio["mensagens"]

    monkeypatch.setattr(espelho, "ler_mensagens", ler)
    ensaio["mensagens"] = [oferta(1)]

    espelho.ensaiar()

    assert isinstance(vistos[0], sqlite3.Connection)
    assert espelho._CLONE is None


def test_ensaio_devolve_o_banco_normal_mesmo_quando_ler_levanta(ensaio, monkeypatch):
    def ler(*args):
        raise RuntimeError("evolution fora")

    monkeypatch.setattr(espelho, "ler_mensagens", ler)

    with pytest.raises(RuntimeError, match="evolution fora"):
        espelho.ensaiar()

    assert espelho._CLONE is None


def test_cli_espelho_ensaio(capsys, monkeypatch):
    chamadas = []
    hora = datetime(2026, 12, 22, 12, 31)

    def falso(horas=3.0, filtro=""):
        chamadas.append((horas, filtro))
        return [
            LinhaDoEnsaio("Economizei | 26", hora, AIR_FRYER, ("Casa", "Geral"), ""),
            LinhaDoEnsaio(
                "Economizei | 26",
                hora.replace(minute=40),
                "Smart TV Samsung 50 Crystal",
                (),
                "loja sem afiliado nosso: https://s.shopee.com.br/x",
            ),
        ]

    monkeypatch.setattr(espelho, "ensaiar", falso)

    codigo = cli.main(["espelho-ensaio", "--horas", "5", "--grupo", "econ"])

    saida = capsys.readouterr().out
    assert codigo == 0
    assert chamadas == [(5.0, "econ")]
    assert "12:31" in saida
    assert "Economizei | 26" in saida
    assert AIR_FRYER in saida
    assert "-> Casa, Geral" in saida
    assert "-> fora: loja sem afiliado nosso: https://s.shopee.com.br/x" in saida
    assert (
        "Economizei | 26: 2 mensagens, 1 com destino (Casa 1, Geral 1), 1 fora" in saida
    )


def test_cli_espelho_ensaio_sem_mensagens(capsys, monkeypatch):
    monkeypatch.setattr(espelho, "ensaiar", lambda horas=3.0, filtro="": [])

    assert cli.main(["espelho-ensaio"]) == 0

    assert "Nenhuma mensagem" in capsys.readouterr().out
