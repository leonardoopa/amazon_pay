"""O que o repasse por tema pede do banco.

Duas coisas: a regra das duas horas (o mesmo produto nao volta ao mesmo grupo
dentro de duas horas, venha de onde vier) e a origem do post, que separa o
repasse por tema do espelho de destino fixo na fila de entrega.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from promo.db import (  # noqa: E402
    ORIGEM_TEMA,
    PRIORIDADE_ESPELHO,
    create_post,
    pending_posts,
    repetido_nas_ultimas_horas,
)

CASA = "120363412243003916@g.us"
GERAL = ""
TITULO = "Air Fryer Mondial 4 litros preta"


def _produto(conn, ext: str, titulo: str) -> str:
    """Um anuncio no catalogo; devolve o id do produto."""
    product_id = f"mercadolivre:{ext}"
    agora = datetime.now(UTC).isoformat()
    conn.execute(
        "INSERT INTO products (id, source, external_id, title, url, "
        "first_seen_at, last_seen_at) VALUES (?, 'mercadolivre', ?, ?, ?, ?, ?)",
        (product_id, ext, titulo, f"https://mercadolivre.com.br/{ext}", agora, agora),
    )
    conn.commit()
    return product_id


def _post(conn, product_id: str, grupo: str, prioridade: int = 0, **extra) -> int:
    return create_post(
        conn,
        product_id,
        50.0,
        80.0,
        37.5,
        "t",
        grupo_jid=grupo,
        prioridade=prioridade,
        **extra,
    )


def _enviado(conn, product_id, grupo, ha_minutos, prioridade=0) -> int:
    """Um post que saiu `ha_minutos` atras."""
    post_id = _post(conn, product_id, grupo, prioridade)
    quando = (datetime.now(UTC) - timedelta(minutes=ha_minutos)).isoformat()
    conn.execute(
        "UPDATE posts SET status = 'sent', sent_at = ?, created_at = ? WHERE id = ?",
        (quando, quando, post_id),
    )
    conn.commit()
    return post_id


# ---------- a regra das duas horas ----------


def test_saiu_ha_uma_hora_no_grupo_e_repetido(banco_em_memoria):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    _enviado(banco_em_memoria, p, CASA, ha_minutos=60)

    assert repetido_nas_ultimas_horas(banco_em_memoria, CASA, p, TITULO)


def test_saiu_ha_tres_horas_nao_e_repetido(banco_em_memoria):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    _enviado(banco_em_memoria, p, CASA, ha_minutos=180)

    assert not repetido_nas_ultimas_horas(banco_em_memoria, CASA, p, TITULO)


def test_o_que_saiu_em_outro_grupo_nao_conta(banco_em_memoria):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    _enviado(banco_em_memoria, p, GERAL, ha_minutos=10)

    assert not repetido_nas_ultimas_horas(banco_em_memoria, CASA, p, TITULO)


def test_outro_anuncio_com_o_mesmo_titulo_e_repetido(banco_em_memoria):
    p1 = _produto(banco_em_memoria, "MLB1", TITULO)
    p2 = _produto(banco_em_memoria, "MLB2", TITULO)
    _enviado(banco_em_memoria, p1, CASA, ha_minutos=30)

    assert repetido_nas_ultimas_horas(banco_em_memoria, CASA, p2, TITULO)


def test_titulo_curto_compara_so_o_anuncio(banco_em_memoria):
    """Com menos de quatro palavras o titulo nao diz que e o mesmo produto."""
    p1 = _produto(banco_em_memoria, "MLB1", "Kit Regatas")
    p2 = _produto(banco_em_memoria, "MLB2", "Kit Regatas")
    _enviado(banco_em_memoria, p1, CASA, ha_minutos=30)

    assert not repetido_nas_ultimas_horas(banco_em_memoria, CASA, p2, "Kit Regatas")
    assert repetido_nas_ultimas_horas(banco_em_memoria, CASA, p1, "Kit Regatas")


def test_fila_conta_a_partir_da_prioridade_pedida(banco_em_memoria):
    """O espelho de destino fixo espera na fila com prioridade 2: so ele deve
    barrar o repasse por tema, o que o bot mesmo enfileirou nao."""
    p1 = _produto(banco_em_memoria, "MLB1", TITULO)
    p2 = _produto(banco_em_memoria, "MLB2", "Fritadeira Eletrica Philco 5 litros")
    _post(banco_em_memoria, p1, CASA, prioridade=1)
    _post(banco_em_memoria, p2, CASA, prioridade=PRIORIDADE_ESPELHO)

    assert repetido_nas_ultimas_horas(banco_em_memoria, CASA, p1, TITULO)
    assert not repetido_nas_ultimas_horas(
        banco_em_memoria, CASA, p1, TITULO, fila_a_partir_de=PRIORIDADE_ESPELHO
    )
    assert repetido_nas_ultimas_horas(
        banco_em_memoria,
        CASA,
        p2,
        "Fritadeira Eletrica Philco 5 litros",
        fila_a_partir_de=PRIORIDADE_ESPELHO,
    )


def test_expirado_e_falho_nao_contam(banco_em_memoria):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    for situacao in ("expired", "failed"):
        post_id = _enviado(banco_em_memoria, p, CASA, ha_minutos=10)
        banco_em_memoria.execute(
            "UPDATE posts SET status = ? WHERE id = ?", (situacao, post_id)
        )
    banco_em_memoria.commit()

    assert not repetido_nas_ultimas_horas(banco_em_memoria, CASA, p, TITULO)


# ---------- a origem do post ----------


def test_post_guarda_a_origem(banco_em_memoria):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    do_tema = _post(banco_em_memoria, p, CASA, origem=ORIGEM_TEMA)
    comum = _post(banco_em_memoria, p, CASA)

    def origem(post_id):
        return banco_em_memoria.execute(
            "SELECT origem FROM posts WHERE id = ?", (post_id,)
        ).fetchone()["origem"]

    assert origem(do_tema) == "tema"
    assert origem(comum) == ""


def test_na_mesma_prioridade_o_espelho_fixo_sai_antes_do_repasse_por_tema(
    banco_em_memoria,
):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    tema = create_post(
        banco_em_memoria,
        p,
        50,
        80,
        37.5,
        "t",
        grupo_jid=CASA,
        prioridade=PRIORIDADE_ESPELHO,
        origem=ORIGEM_TEMA,
    )
    fixo = create_post(
        banco_em_memoria,
        p,
        50,
        80,
        37.5,
        "t",
        grupo_jid=CASA,
        prioridade=PRIORIDADE_ESPELHO,
    )

    assert [linha["id"] for linha in pending_posts(banco_em_memoria)] == [fixo, tema]
    assert pending_posts(banco_em_memoria)[1]["origem"] == ORIGEM_TEMA
