"""SQLite: catalogo, historico de precos, posts e tokens OAuth."""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Iterator

from .config import (
    category_cooldown_minutes,
    db_path,
    post_cooldown_minutes,
    post_max_age_minutes,
)
from .models import Offer

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id            TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    external_id   TEXT NOT NULL,
    title         TEXT NOT NULL,
    url           TEXT NOT NULL,
    image_url     TEXT,
    category      TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS price_history (
    product_id     TEXT NOT NULL REFERENCES products(id),
    observed_on    TEXT NOT NULL,  -- data (YYYY-MM-DD), 1 linha por dia
    price          REAL NOT NULL,  -- menor preco visto no dia
    original_price REAL,
    available      INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (product_id, observed_on)
);

CREATE TABLE IF NOT EXISTS posts (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id   TEXT NOT NULL REFERENCES products(id),
    price        REAL NOT NULL,
    -- Contra o que o desconto foi medido. Com verified=1 e a mediana que a
    -- nossa coleta apurou; com verified=0 e o preco riscado do anuncio.
    baseline     REAL NOT NULL,
    discount_pct REAL NOT NULL,
    copy         TEXT NOT NULL,
    image_url    TEXT,           -- imagem enviada junto do texto
    -- JID do grupo de destino. Vazio = o destino padrao do .env, que era o
    -- unico ate 09/09/2026.
    grupo_jid    TEXT NOT NULL DEFAULT '',
    -- Quem passa na frente na fila de entrega; maior sai antes. O repasse de
    -- outro grupo fica em 1, a comida e a fonte prioritaria em -1, o espelho
    -- em 2, e todo o resto em 0 -- entre si, ordenados por `created_at`.
    prioridade   INTEGER NOT NULL DEFAULT 0,
    -- De onde veio o post. Vazio = o de sempre; 'tema' = repasse de outro grupo
    -- para o grupo nosso do tema da oferta. Na fila, o espelho de destino fixo
    -- sai antes do 'tema' na mesma prioridade.
    origem       TEXT NOT NULL DEFAULT '',
    attempts     INTEGER NOT NULL DEFAULT 0,
    -- 1 = desconto medido contra a nossa mediana. 0 = repasse da vitrine do
    -- ML, medido contra o "de/por" da loja. A distincao existia so em memoria
    -- (ScoredOffer.verified) e morria aqui: o site tratava os dois como prova
    -- e chamava o "de/por" da loja de "media" -- exatamente o que a pagina
    -- acusa a loja de fazer.
    verified     INTEGER NOT NULL DEFAULT 1,
    status       TEXT NOT NULL,  -- pending | sent | failed | expired
    error        TEXT,
    created_at   TEXT NOT NULL,
    sent_at      TEXT
);

-- Link de afiliado gerado a mao no Link Builder do ML. Nao da pra montar:
-- o link real aponta pra /social/<nickname> com um `ref` assinado pelo ML,
-- e o ID do produto nem aparece na URL. Ver README.
CREATE TABLE IF NOT EXISTS affiliate_links (
    product_id TEXT PRIMARY KEY REFERENCES products(id),
    url        TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Produtos que o programa de afiliados recusa ("URL not allowed in affiliates
-- program", codigo 111). Sem registrar isso, o pipeline pediria link pro mesmo
-- anuncio inelegivel em toda rodada, pra sempre. A elegibilidade muda com o
-- tempo, entao a recusa expira -- ver AFFILIATE_RECHECK_DAYS.
CREATE TABLE IF NOT EXISTS affiliate_blocked (
    product_id TEXT PRIMARY KEY REFERENCES products(id),
    reason     TEXT NOT NULL,
    checked_at TEXT NOT NULL
);

-- Chave/valor de controle do proprio bot (ex.: quando a descoberta rodou
-- pela ultima vez). Vive no banco em vez de memoria porque o daemon reinicia,
-- e um contador em memoria zeraria junto.
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS oauth_tokens (
    provider      TEXT PRIMARY KEY,
    access_token  TEXT,
    refresh_token TEXT,
    expires_at    TEXT
);

CREATE INDEX IF NOT EXISTS idx_price_history_product
    ON price_history(product_id, observed_on DESC);
CREATE INDEX IF NOT EXISTS idx_posts_product
    ON posts(product_id, created_at DESC);
-- A fila e o que saiu hoje, consultados a cada envio e a cada rodada.
CREATE INDEX IF NOT EXISTS idx_posts_status
    ON posts(status, sent_at);
"""

# Colunas acrescentadas depois do schema original. O CREATE TABLE IF NOT EXISTS
# nao mexe em tabela que ja existe, entao banco antigo precisa do ALTER.
# Tentativas de envio antes de desistir de um post.
MAX_SEND_ATTEMPTS = 3

# Quanto tempo respeitar uma recusa do programa de afiliados antes de perguntar
# de novo. Elegibilidade muda (o vendedor entra no programa, a categoria passa
# a ser aceita), entao a recusa nao pode ser definitiva -- mas 30 dias evitam
# transformar cada anuncio inelegivel numa consulta por rodada.
AFFILIATE_RECHECK_DAYS = 30

MIGRATIONS = [
    ("posts", "image_url", "ALTER TABLE posts ADD COLUMN image_url TEXT"),
    (
        "posts",
        "attempts",
        "ALTER TABLE posts ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "posts",
        "verified",
        # DEFAULT 1 para o banco que ja existe: antes desta coluna o repasse da
        # vitrine era minoria e nao ha como separar retroativamente. Marcar
        # tudo como verificado herda o dado como ele era lido antes; marcar
        # tudo como nao verificado apagaria a prova real que existe.
        "ALTER TABLE posts ADD COLUMN verified INTEGER NOT NULL DEFAULT 1",
    ),
    (
        "posts",
        "grupo_jid",
        # Para qual grupo do WhatsApp este post foi. Vazio nos posts antigos,
        # que sao todos do grupo unico -- e `deliver` trata vazio como "o
        # destino padrao do .env", que e exatamente o que eles eram.
        #
        # A coluna existe para o cooldown poder perguntar "ja saiu NESTE
        # grupo?" em vez de "ja saiu?". Sem ela, uma oferta de Wella enviada
        # ao Geral bloquearia a mesma oferta no Mulheres, e o grupo nichado
        # nunca receberia nada que o Geral tivesse acabado de mandar.
        "ALTER TABLE posts ADD COLUMN grupo_jid TEXT NOT NULL DEFAULT ''",
    ),
    (
        "posts",
        "prioridade",
        # Quem passa na frente na fila de entrega. Maior sai antes.
        #
        # Ate aqui a fila era so `ORDER BY created_at`, e isso bastava porque
        # tudo que entrava tinha o mesmo direito de esperar. A pista de outro
        # grupo nao tem: ela vale porque acabou de ser postada, e chegar ao
        # grupo uma hora depois -- 30 posts a 120 s de intervalo -- e a mesma
        # coisa que nao chegar.
        #
        # DEFAULT 0 deixa todo post existente e todo post normal exatamente
        # onde estavam, ordenados entre si por `created_at`.
        "ALTER TABLE posts ADD COLUMN prioridade INTEGER NOT NULL DEFAULT 0",
    ),
    (
        "posts",
        "origem",
        # De onde veio o post. O repasse por tema sai do mesmo espelho do destino
        # fixo e cai na mesma prioridade, mas nao tem a isencao de intervalo do
        # espelho de destino fixo -- e a fila precisa saber qual e qual.
        #
        # DEFAULT '' deixa todo post existente como era: ordem e isencao iguais.
        "ALTER TABLE posts ADD COLUMN origem TEXT NOT NULL DEFAULT ''",
    ),
]

# Segundos que uma conexao espera por um lock antes de desistir.
BUSY_TIMEOUT_SECONDS = 5.0


# A faixa da publicacao espelhada (ver `espelho`): acima de todas as outras.
PRIORIDADE_ESPELHO = 2

# `posts.origem` do repasse por tema: a oferta de outro grupo que vai para o
# grupo nosso do assunto dela, e nao para um destino fixo.
ORIGEM_TEMA = "tema"

# Quanto tempo o mesmo produto fica sem voltar ao mesmo grupo (ver
# `repetido_nas_ultimas_horas`).
HORAS_SEM_REPETIR = 2.0


def now() -> datetime:
    return datetime.now(UTC)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path(), timeout=BUSY_TIMEOUT_SECONDS)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL: o site (container `web`) le este mesmo arquivo enquanto a coleta
    # escreve. No journal padrao a escrita toma um lock exclusivo e o leitor
    # recebe SQLITE_BUSY na hora -- as views do site engolem o erro e a home
    # serve contador zerado e feed vazio, com 200 e sem log. Em WAL leitor e
    # escritor nao se bloqueiam.
    #
    # O modo fica gravado no arquivo, entao uma conexao basta para valer para
    # todas. Banco em memoria (teste) ignora e responde "memory".
    conn.execute("PRAGMA journal_mode = WAL")
    # Duas escritas simultaneas ainda se excluem entre si. Esperar e melhor do
    # que falhar: sem isso o segundo escritor levanta na hora.
    conn.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT_SECONDS * 1000)}")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def aplicar_schema(conn: sqlite3.Connection) -> None:
    """Deixa o banco da conexao com o schema de agora: tabelas e colunas novas.

    A conexao precisa devolver linhas por nome (`sqlite3.Row`).
    """
    conn.executescript(SCHEMA)
    for table, column, statement in MIGRATIONS:
        existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            conn.execute(statement)


def init_db() -> None:
    with connect() as conn:
        aplicar_schema(conn)


def record_offer(conn: sqlite3.Connection, offer: Offer) -> None:
    """Upsert do produto + registra o menor preco do dia.

    Guardar 1 linha por dia (o minimo) mantem a baseline estavel mesmo se o
    coletor rodar de hora em hora.

    A foto e a unica coluna que uma reconsulta sem foto NAO apaga. Ela nao
    muda com o preco, e nem toda fonte a traz: a pista de outro grupo chegou
    sem imagem por um dia inteiro e, ao reencontrar produto que ja estava na
    carteira, zerou a foto dele. Medido em 09/09/2026, cinco produtos com post
    antigo ilustrado ficaram sem `image_url` -- e o proximo post deles sairia
    so com texto, mesmo nao tendo nada a ver com a fonte nova.

    O resto continua vindo da leitura mais recente, que e o que se quer:
    titulo, URL e categoria mudam no anuncio e a versao nova e a correta.
    """
    ts = _iso(now())
    today = now().date().isoformat()

    conn.execute(
        """
        INSERT INTO products (id, source, external_id, title, url, image_url,
                              category, first_seen_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            title        = excluded.title,
            url          = excluded.url,
            image_url    = COALESCE(
                NULLIF(excluded.image_url, ''), products.image_url
            ),
            category     = excluded.category,
            last_seen_at = excluded.last_seen_at
        """,
        (
            offer.product_id,
            offer.source,
            offer.external_id,
            offer.title,
            offer.url,
            offer.image_url,
            offer.category,
            ts,
            ts,
        ),
    )

    conn.execute(
        """
        INSERT INTO price_history (product_id, observed_on, price, original_price, available)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(product_id, observed_on) DO UPDATE SET
            price          = MIN(price_history.price, excluded.price),
            original_price = excluded.original_price,
            available      = excluded.available
        """,
        (
            offer.product_id,
            today,
            offer.price,
            offer.original_price,
            int(offer.available),
        ),
    )


def price_history(
    conn: sqlite3.Connection, product_id: str, window_days: int
) -> list[float]:
    """Precos diarios da janela, excluindo hoje (nao contamina a baseline)."""
    today = now().date().isoformat()
    rows = conn.execute(
        """
        SELECT price FROM price_history
        WHERE product_id = ?
          AND observed_on < ?
          AND observed_on >= date(?, ?)
        ORDER BY observed_on DESC
        """,
        (product_id, today, today, f"-{window_days} days"),
    ).fetchall()
    return [row["price"] for row in rows]


def tracked_products(
    conn: sqlite3.Connection, source: str, window_days: int, limit: int
) -> list[tuple[str, str, str | None]]:
    """Produtos que valem reconsultar: (external_id, titulo, imagem).

    Devolve titulo e imagem junto de proposito -- eles quase nao mudam, e
    carrega-los do banco evita uma segunda chamada de API por produto na
    reconsulta, que e o passo mais caro da rodada.

    Descarta quem sumiu ha mais de `window_days`: historico mais velho que a
    janela da baseline nao serve pra nada, e sem o corte a lista cresceria
    indefinidamente a cada termo novo na watchlist.

    Comparo por substr em vez de date() porque last_seen_at e um ISO completo
    com offset de fuso, e o date() do SQLite tropeca nisso.
    """
    today = now().date().isoformat()
    rows = conn.execute(
        """
        SELECT external_id, title, image_url FROM products
        WHERE source = ?
          AND substr(last_seen_at, 1, 10) >= date(?, ?)
        ORDER BY last_seen_at DESC
        LIMIT ?
        """,
        (source, today, f"-{window_days} days", limit),
    ).fetchall()
    return [(row["external_id"], row["title"], row["image_url"]) for row in rows]


def hot_products(
    conn: sqlite3.Connection, source: str, margin_pct: float, limit: int
) -> list[tuple[str, str, str | None]]:
    """Produtos perto da propria minima historica: (external_id, titulo, imagem).

    A carteira inteira nao cabe num polling de minutos, mas so uma fatia dela
    pode virar post na proxima hora. Produto que hoje esta 40% acima da propria
    minima nao vira oferta com mais uma queda pequena; produto que ja esta
    colado na minima, sim. Sao esses que vale reconsultar com frequencia.

    `margin_pct` e a folga sobre a minima: 10 significa "ate 10% acima dela".

    O desempate por `last_seen_at` nao e detalhe. Produto com uma observacao so
    tem preco atual IGUAL a propria minima, e a razao da 1.0 exata -- entao numa
    carteira jovem quase tudo empata no topo: medido em producao, 903 dos 904
    produtos. Ordenar so pela razao devolvia as mesmas 25 linhas a cada ciclo,
    e reconsultar o mesmo produto de 15 em 15 minutos nao descobre queda em
    lugar nenhum. Com o desempate, quem acabou de ser visto vai para o fim da
    fila e o ciclo roda a carteira inteira.
    """
    rows = conn.execute(
        """
        SELECT p.external_id, p.title, p.image_url
        FROM products p
        JOIN (
            SELECT product_id, MIN(price) AS minimo, MAX(observed_on) AS ultimo
            FROM price_history GROUP BY product_id
        ) h ON h.product_id = p.id
        JOIN price_history atual
          ON atual.product_id = p.id AND atual.observed_on = h.ultimo
        WHERE p.source = ?
          AND h.minimo > 0
          AND atual.price <= h.minimo * (1 + ? / 100.0)
        ORDER BY atual.price / h.minimo ASC, p.last_seen_at ASC
        LIMIT ?
        """,
        (source, margin_pct, limit),
    ).fetchall()
    return [(r["external_id"], r["title"], r["image_url"]) for r in rows]


def last_post(conn: sqlite3.Connection, product_id: str) -> sqlite3.Row | None:
    """Ultimo post do produto que ja saiu ou ainda vai sair.

    Inclui 'pending' de proposito: quando a janela de 24h fecha, o post fica
    na fila e a rodada seguinte repescava o mesmo produto, criando duplicata
    que so aparecia quando a janela reabria e as duas saiam juntas.
    """
    return conn.execute(
        """
        SELECT * FROM posts
        WHERE product_id = ? AND status IN ('sent', 'pending')
        ORDER BY created_at DESC LIMIT 1
        """,
        (product_id,),
    ).fetchone()


def produtos_ja_postados(conn: sqlite3.Connection, product_ids: list[str]) -> set[str]:
    """Quais destes produtos o grupo ja recebeu alguma vez, sem prazo.

    O cooldown responde "faz pouco tempo?"; esta responde "ja saiu?". As duas
    existem porque as ofertas que vem de outro grupo precisam da segunda: a
    fonte rele as mesmas mensagens a cada rodada e o mesmo produto volta
    enquanto eles nao apagarem o post, entao "uma vez por dia" ainda e o mesmo
    produto toda semana.

    Foi pedido do dono em 12/09/2026, junto com a queixa de repeticao: se ja
    mandamos aquela promocao, nao manda de novo.

    Uma consulta para a lista inteira, e nao uma por produto -- a rodada tem
    dezenas de candidatos.
    """
    if not product_ids:
        return set()
    marcas = ",".join("?" * len(product_ids))
    rows = conn.execute(
        f"""
        SELECT DISTINCT product_id FROM posts
        WHERE product_id IN ({marcas}) AND status IN ('sent', 'pending')
        """,
        product_ids,
    ).fetchall()
    return {r["product_id"] for r in rows}


def affiliate_link(conn: sqlite3.Connection, product_id: str) -> str | None:
    row = conn.execute(
        "SELECT url FROM affiliate_links WHERE product_id = ?", (product_id,)
    ).fetchone()
    return row["url"] if row else None


def save_affiliate_link(conn: sqlite3.Connection, product_id: str, url: str) -> None:
    conn.execute(
        """
        INSERT INTO affiliate_links (product_id, url, created_at)
        VALUES (?, ?, ?)
        ON CONFLICT(product_id) DO UPDATE SET url = excluded.url
        """,
        (product_id, url, _iso(now())),
    )


def products_missing_link(
    conn: sqlite3.Connection, limit: int = 50
) -> list[sqlite3.Row]:
    """Produtos rastreados que ainda nao tem link de afiliado.

    Ordenados pelos que mais se aproximam de virar post (mais dias de
    historico primeiro), pra gerar link do que tem chance de sair.

    Fora da lista: quem o programa recusou ha menos de AFFILIATE_RECHECK_DAYS.
    Sem esse corte, cada rodada gastaria uma consulta por anuncio inelegivel --
    e eles nunca saem do banco, entao o desperdicio so cresce.
    """
    return conn.execute(
        """
        SELECT p.id, p.external_id, p.title, p.url, COUNT(h.observed_on) AS dias
        FROM products p
        JOIN price_history h ON h.product_id = p.id
        LEFT JOIN affiliate_links a ON a.product_id = p.id
        LEFT JOIN affiliate_blocked b
               ON b.product_id = p.id
              AND b.checked_at >= datetime(?, ?)
        WHERE a.product_id IS NULL
          AND b.product_id IS NULL
        GROUP BY p.id
        ORDER BY dias DESC, p.last_seen_at DESC
        LIMIT ?
        """,
        (_iso(now()), f"-{AFFILIATE_RECHECK_DAYS} days", limit),
    ).fetchall()


def mark_affiliate_blocked(
    conn: sqlite3.Connection, product_id: str, reason: str
) -> None:
    conn.execute(
        """
        INSERT INTO affiliate_blocked (product_id, reason, checked_at)
        VALUES (?, ?, ?)
        ON CONFLICT(product_id) DO UPDATE SET
            reason     = excluded.reason,
            checked_at = excluded.checked_at
        """,
        (product_id, reason[:200], _iso(now())),
    )


def affiliate_blocked(conn: sqlite3.Connection, product_id: str) -> str | None:
    """Motivo da recusa, se ela ainda vale. None = pode tentar de novo."""
    row = conn.execute(
        """
        SELECT reason FROM affiliate_blocked
        WHERE product_id = ? AND checked_at >= datetime(?, ?)
        """,
        (product_id, _iso(now()), f"-{AFFILIATE_RECHECK_DAYS} days"),
    ).fetchone()
    return row["reason"] if row else None


def create_post(
    conn: sqlite3.Connection,
    product_id: str,
    price: float,
    baseline: float,
    discount_pct: float,
    copy: str,
    image_url: str | None = None,
    verified: bool = True,
    grupo_jid: str = "",
    prioridade: int = 0,
    origem: str = "",
) -> int:
    """Enfileira um post.

    `verified` acompanha o `ScoredOffer`: True quando a baseline e a mediana
    que apuramos, False quando e o preco riscado da loja (repasse da vitrine).
    O site le esta coluna para nao apresentar repasse como prova medida.

    `prioridade` maior sai antes na fila de entrega. Quem decide a faixa de cada
    post e `pipeline._prioridade_do_post`; o padrao 0 e o que nos escolhemos.

    `origem` vazia e o post de sempre; `ORIGEM_TEMA` marca o repasse por tema.
    """
    cursor = conn.execute(
        """
        INSERT INTO posts (product_id, price, baseline, discount_pct, copy,
                           image_url, verified, grupo_jid, prioridade, origem,
                           status, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
        """,
        (
            product_id,
            price,
            baseline,
            discount_pct,
            copy,
            image_url,
            1 if verified else 0,
            grupo_jid,
            prioridade,
            origem,
            _iso(now()),
        ),
    )
    return int(cursor.lastrowid)


# Palavras que descrevem a VARIANTE, nao o produto: cor, genero, tamanho.
#
# Sem elas fora da assinatura, o mesmo tenis vira seis produtos. Medido em
# 01/09/2026, nos ultimos 120 posts: 63 pares de titulos quase iguais que a
# familia nao pegava, e o campeao era o Questar 4 da adidas saindo em preto,
# branco, cinza, masculino e feminino -- "tenis corrida masculino" e "tenis
# corrida feminino" divergem na TERCEIRA palavra, que e onde a assinatura
# corta. O leitor ve o mesmo tenis quatro vezes; a regra ve quatro produtos.
_VARIANTES = {
    # genero e faixa etaria
    "masculino",
    "masculina",
    "feminino",
    "feminina",
    "unissex",
    "infantil",
    "adulto",
    "menino",
    "menina",
    # cor
    "branco",
    "branca",
    "preto",
    "preta",
    "cinza",
    "azul",
    "vermelho",
    "vermelha",
    "verde",
    "amarelo",
    "amarela",
    "rosa",
    "roxo",
    "roxa",
    "bege",
    "marrom",
    "dourado",
    "dourada",
    "prateado",
    "prateada",
    "violeta",
    "vinho",
    "laranja",
    "nude",
    "colorido",
    "colorida",
    # tamanho e acabamento
    "liso",
    "lisa",
    "estampado",
    "estampada",
    "grande",
    "pequeno",
    "pequena",
    "medio",
    "media",
    "br",
    "un",
    "gg",
    "pp",
}

# Palavras que nao ajudam a distinguir um produto de outro.
_VAZIAS = {
    "a",
    "as",
    "com",
    "cor",
    "da",
    "das",
    "de",
    "do",
    "dos",
    "e",
    "em",
    "kit",
    "na",
    "no",
    "o",
    "os",
    "para",
    "por",
    "pra",
    "um",
    "uma",
}


# Palavras da assinatura grossa, a que junta produtos so parecidos: "whey
# protein", "camisetas hering", "adidas tenis". Serve para espacar rajada do
# mesmo tipo de produto, e nao para identificar produto -- ver
# `categories_in_cooldown`.
CATEGORIA = 2


# O que muda entre duas versoes do MESMO produto: sabor, tamanho, embalagem.
# Sao justamente as palavras que fazem dois anuncios do mesmo whey parecerem
# produtos diferentes, entao saem da comparacao.
_APRESENTACAO = {
    "sabor",
    "sabores",
    "refil",
    "pote",
    "pacote",
    "embalagem",
    "frasco",
    "unidade",
    "unidades",
    "uni",
    "pares",
    "par",
    "pack",
    "caixa",
    "kg",
    "kgs",
    "grama",
    "gramas",
    "ml",
    "litro",
    "litros",
    "lt",
    "chocolate",
    "baunilha",
    "morango",
    "coco",
    "cookies",
    "banana",
    "leite",
    "neutro",
    "mocaccino",
    "caramelo",
    "doce",
    "avela",
    "frutas",
    "cereja",
    "limao",
    "uva",
    "abacaxi",
    "maracuja",
    "manga",
    "creme",
    "original",
    "novo",
    "nova",
    "premium",
    "plus",
}


def _tokens_do_produto(titulo: str) -> set[str]:
    """As palavras que identificam o produto, sem as que so variam a versao.

    Numero sai fora junto com as variantes de cor, genero e tamanho -- e o que
    separa "1,8kg" de "900g" do mesmo item. O que sobra e marca mais nome.
    """
    return {
        palavra
        for palavra in re.findall(r"[a-z]+", sem_acento(titulo))
        if len(palavra) > 2
        and palavra not in _VAZIAS
        and palavra not in _VARIANTES
        and palavra not in _APRESENTACAO
    }


# Quanto dois titulos precisam se sobrepor para serem o mesmo produto.
#
# 0,6 foi medido contra os casos reais que sairam no grupo, e e o unico valor
# que acerta os dois lados. Acima do limiar (o mesmo produto, e para barrar):
# Whey Isolate Fuse da Dark Lab em dois tamanhos 1,00; Growth Supplements em
# dois formatos de titulo 0,67; camiseta Hering listrada 0,75; bicicleta
# ergometrica 0,83; air fryer Oven da WAP 0,78; copo Stanley Quencher 0,67.
# Abaixo (marcas diferentes, e para passar): Whey Protein Concentrado da Sx
# contra o da Optimum 0,50; Dux contra Growth 0,50; Vitafor contra Dux 0,17;
# New Balance contra Kappa 0,17.
#
# A margem e estreita de proposito -- 0,50 e o maior valor entre os que devem
# passar e 0,67 o menor entre os que devem barrar.
LIMIAR_MESMO_PRODUTO = 0.6


def mesmo_produto(
    titulo_a: str, titulo_b: str, limiar: float = LIMIAR_MESMO_PRODUTO
) -> bool:
    """Dois titulos descrevem o mesmo produto da mesma marca?

    Substitui a assinatura de N primeiras palavras, que errava dos dois lados.
    Ela lia so o comeco do titulo, e a marca costuma vir depois: "Whey Protein
    Concentrado 1Kg Sabor Mocaccino Sx" e "Whey Protein Concentrado 100% Puro
    Optimum Nutrition" viravam a MESMA familia ("concentrado protein whey"),
    entao duas marcas diferentes se bloqueavam. Na direcao oposta, "Suplemento
    em po Growth Supplements Whey" e "100% Whey Concentrado Growth Supplements"
    viravam familias diferentes, e o mesmo whey da mesma marca saia duas vezes.

    Comparar o CONJUNTO de palavras resolve os dois: a marca conta onde quer
    que ela apareca, e a ordem deixa de importar.

    Sao dois caminhos, e o segundo existe porque o primeiro sozinho perdia um
    caso real. Os quatro anuncios do "Short Saia Esportivo Ausare" que sairam
    juntos so se parecem em cinco palavras; o resto de cada titulo e cauda de
    marketing diferente ("de Lycra com Protecao Solar", "para Treino e Beach
    Tennis"), e a sobreposicao cai para 0,36. O segundo caminho olha o comeco
    do titulo -- igual nos quatro -- e exige que eles tenham ALGO EM COMUM
    ALEM dele. Nos shorts esse algo e "ausare", a marca.

    E e justamente isso que separa os shorts dos wheys. "Whey Protein
    Concentrado 1Kg Sabor Mocaccino Sx" e "Whey Protein Concentrado 100% Puro
    Optimum Nutrition" tambem comecam igual, mas o unico que tem em comum E o
    comeco: passando dele, uma diz "sx" e a outra "optimum nutrition". Duas
    marcas, dois posts.

    Pedido do dono em 12/09/2026: "pode ser enviado whey varias vezes, portanto
    que sejam de marcas diferentes; se o nome e a marca forem as mesmas, nao
    envia, so envia no outro dia".
    """
    a = _tokens_do_produto(titulo_a)
    b = _tokens_do_produto(titulo_b)
    if not a or not b:
        return False
    if len(a & b) / len(a | b) >= limiar:
        return True

    comeco = familia_do_titulo(titulo_a)
    if not comeco or comeco != familia_do_titulo(titulo_b):
        return False
    return bool((a & b) - set(comeco.split()))


def familia_do_titulo(titulo: str, palavras: int = 3) -> str:
    """Assinatura grosseira do produto, para pegar anuncio repetido.

    O mesmo produto fisico aparece no ML como dezenas de anuncios de vendedores
    diferentes -- `external_id` diferente, e portanto `product_id` diferente.
    O cooldown por produto nao ve isso, e o grupo recebeu em quinze minutos:

        Short Saia Esportivo Feminino Ausare de Lycra...      R$  95,00
        Short Saia Esportivo Feminino Ausare com Protecao...  R$  99,90
        Short Saia Esportivo Feminino Ausare com Protecao...  R$ 126,51
        Short Saia Esportivo Ausare Feminino, para Treino...  R$  89,90

    Quatro anuncios, quatro precos, o mesmo short. Com precos diferentes fica
    pior do que a repeticao simples: parece que o grupo nao sabe o preco.

    As tres primeiras palavras significativas bastam para juntar as quatro
    ("short saia esportivo") e continuam separando o que e de fato diferente:
    "mochila notebook ntesx" nao colide com "mochila jiesipote prova", nem
    "smart tv samsung" com "smart tv philco".

    Numero sai fora: e ele que varia entre "UV 50+" e "UV50+", e entre
    tamanhos do mesmo modelo.
    """
    tokens = re.findall(r"[a-z]+", sem_acento(titulo))
    significativas = [
        t for t in tokens if t not in _VAZIAS and t not in _VARIANTES and len(t) > 1
    ]
    # Ordenado, e nao na ordem do titulo: o mesmo produto aparece como
    # "Camiseta Feminina Adizero Essentials" e "Camiseta Feminina Essentials
    # Adizero", e sem ordenar essas duas viravam familias diferentes.
    return " ".join(sorted(significativas[:palavras]))


def sem_acento(texto: str) -> str:
    """Minusculo e sem diacritico, para comparar titulo com termo escrito a mao.

    Quem edita o `watchlist.json` escreve "protetor solar"; o ML devolve
    "Protetor Solar Facial FPS 70". Sem normalizar os dois lados a comparacao
    depende de como o vendedor digitou o anuncio.
    """
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c)).casefold()


def tem_tema(titulo: str, temas: list[str]) -> bool:
    """O titulo cita algum dos temas, ja normalizados por `sem_acento`."""
    normalizado = sem_acento(titulo)
    return any(tema in normalizado for tema in temas)


def titulos_recentes(
    conn: sqlite3.Connection, cooldown_minutes: int, grupo_jid: str = ""
) -> list[str]:
    """Os titulos que foram para o grupo na janela, para comparar um a um.

    A familia e a categoria resumem o titulo a duas ou tres palavras antes de
    comparar, e esse resumo e que errava -- ver `mesmo_produto`. Aqui os
    titulos vao inteiros, e quem compara decide.
    """
    return [
        row["title"] for row in _titulos_postados(conn, cooldown_minutes, grupo_jid)
    ]


def _titulos_postados(
    conn: sqlite3.Connection, cooldown_minutes: int, grupo_jid: str = ""
) -> list[sqlite3.Row]:
    """Titulos que ja foram para ESTE grupo dentro da janela, mais os da fila.

    O recorte por grupo e o que permite nichar. Sem ele, uma oferta de Wella
    enviada ao Geral bloquearia a mesma oferta no grupo de Mulheres, e o
    nichado so receberia a sobra do que o Geral nao quis -- ou seja, nada,
    porque o Geral quer tudo.
    """
    condicoes = ["po.grupo_jid = ?"]
    args: list = [grupo_jid]

    if cooldown_minutes <= 0:
        condicoes.append("po.status = 'pending'")
    else:
        condicoes.append(
            "(po.status = 'pending' "
            "OR (po.status = 'sent' AND COALESCE(po.sent_at, po.created_at) >= ?))"
        )
        args.append(_iso(now() - timedelta(minutes=cooldown_minutes)))

    return conn.execute(
        f"""
        SELECT DISTINCT p.title FROM posts po
        JOIN products p ON p.id = po.product_id
        WHERE {" AND ".join(condicoes)}
        """,
        args,
    ).fetchall()


def families_in_cooldown(
    conn: sqlite3.Connection,
    cooldown_minutes: int | None = None,
    grupo_jid: str = "",
) -> set[str]:
    """Familias de titulo que acabaram de ir para o grupo.

    Mesma regra de `products_in_cooldown`, um nivel acima: la o alvo e o
    anuncio, aqui e o produto que o leitor reconhece.
    """
    if cooldown_minutes is None:
        cooldown_minutes = post_cooldown_minutes()
    rows = _titulos_postados(conn, cooldown_minutes, grupo_jid)
    return {f for row in rows if (f := familia_do_titulo(row["title"]))}


def categories_in_cooldown(
    conn: sqlite3.Connection,
    cooldown_minutes: int | None = None,
    grupo_jid: str = "",
) -> set[str]:
    """Assinaturas grossas -- duas palavras -- que acabaram de sair.

    Um nivel acima da familia, e por um problema que a familia nao ve. Medido
    em producao em 04/09/2026, nos ultimos 200 posts: nenhum `product_id`
    repetido e 27 familias repetidas, mas 48 repeticoes de assinatura de duas
    palavras -- cinco wheys diferentes em 100 minutos, quatro kits de camiseta
    Hering em 2h30, tres tenis adidas em 42 minutos.

    Nada disso e o mesmo produto, entao nem o cooldown por `product_id` nem o
    por familia pega. Para quem le o grupo, porem, cinco wheys seguidos sao uma
    rajada de whey, e nao cinco ofertas.

    A janela e propria e curta de proposito: whey e tenis sao prioritarios, e
    12h de bloqueio por categoria mataria o que mais converte. Aqui o objetivo
    e espacar a rajada, nao tirar o tema do ar.
    """
    if cooldown_minutes is None:
        cooldown_minutes = category_cooldown_minutes()
    if cooldown_minutes <= 0:
        return set()
    rows = _titulos_postados(conn, cooldown_minutes, grupo_jid)
    return {f for row in rows if (f := familia_do_titulo(row["title"], CATEGORIA))}


def products_in_cooldown(
    conn: sqlite3.Connection,
    cooldown_minutes: int | None = None,
    grupo_jid: str = "",
) -> set[str]:
    """Produtos que nao podem virar post agora, por terem virado ha pouco.

    Duas situacoes bloqueiam, e por motivos diferentes:

    - `pending`: ainda nao foi para o grupo, mas vai. Enfileirar um segundo
      post do mesmo produto garante a repeticao em vez de arriscar ela.
    - `sent` dentro da janela: acabou de sair. E o caso que o leitor percebe.

    `expired` e `failed` ficam de fora de proposito -- eles nunca chegaram ao
    grupo, entao nao ha repeticao a evitar, e bloquear por causa deles tiraria
    do ar justamente a oferta que falhou em ser entregue.
    """
    if cooldown_minutes is None:
        cooldown_minutes = post_cooldown_minutes()
    if cooldown_minutes <= 0:
        # Mesmo desligada a regra, post na fila continua bloqueando: sem isso
        # duas rodadas seguidas enfileiram o mesmo produto e o grupo recebe os
        # dois em sequencia, com minutos de diferenca.
        rows = conn.execute(
            "SELECT DISTINCT product_id FROM posts "
            "WHERE status = 'pending' AND grupo_jid = ?",
            (grupo_jid,),
        ).fetchall()
        return {row["product_id"] for row in rows}

    limite = _iso(now() - timedelta(minutes=cooldown_minutes))
    rows = conn.execute(
        """
        SELECT DISTINCT product_id FROM posts
        WHERE grupo_jid = ?
          AND (status = 'pending'
               OR (status = 'sent' AND COALESCE(sent_at, created_at) >= ?))
        """,
        (grupo_jid, limite),
    ).fetchall()
    return {row["product_id"] for row in rows}


# ---------- repeticao no mesmo grupo, no mesmo dia ----------
#
# Regra do dono em 29/11/2026: um grupo nao recebe a mesma publicacao duas vezes
# no dia. O mesmo produto so volta ao mesmo grupo se estiver mais barato; grupos
# diferentes nao contam entre si. O espelho copia tudo o que o grupo dele
# postar, mas o que ele publica conta contra o que o bot mandaria.

# Abaixo disto o titulo e generico demais para dizer que e o mesmo produto.
_PALAVRAS_PARA_COMPARAR = 4
# Texto de anuncio que ja foi lido como titulo de produtos diferentes.
_NAO_E_TITULO = ("vendido e entregue",)
# Folga de arredondamento: diferenca menor que meio centavo e o mesmo preco.
_MEIO_CENTAVO = 0.005


def chave_do_titulo(titulo: str) -> str:
    """O titulo sem preco, acento e pontuacao, para achar o mesmo produto em
    outro anuncio. Vazio quando o titulo nao serve para isso.

    Compara por igualdade, e nao por semelhanca como `mesmo_produto`: aqui o
    erro de juntar dois modelos tira uma oferta do grupo.
    """
    sem_acento = unicodedata.normalize("NFKD", (titulo or "").lower())
    sem_acento = sem_acento.encode("ascii", "ignore").decode()
    palavras = re.findall(r"[a-z0-9]+", re.sub(r"r\$\s*[\d.,]+", " ", sem_acento))
    chave = " ".join(palavras)
    if len(palavras) < _PALAVRAS_PARA_COMPARAR:
        return ""
    return "" if any(trecho in chave for trecho in _NAO_E_TITULO) else chave


def inicio_do_dia() -> str:
    """A meia-noite de hoje no horario local, no formato gravado no banco."""
    meia_noite = now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return _iso(meia_noite.astimezone(UTC))


def _chaves(product_id: str, titulo: str) -> list[tuple[str, str]]:
    """Por onde dois posts sao o mesmo produto: o anuncio ou o titulo."""
    nome = chave_do_titulo(titulo)
    return [("id", product_id)] + ([("titulo", nome)] if nome else [])


_POSTS_COM_TITULO = (
    "SELECT po.id, po.price, po.grupo_jid, po.prioridade, po.product_id, "
    "COALESCE(p.title, '') AS title "
    "FROM posts po LEFT JOIN products p ON p.id = po.product_id WHERE "
)
_NA_FILA = "po.status = 'pending'"
_SAIU_HOJE = "po.status = 'sent' AND po.sent_at >= ?"


def precos_de_hoje(
    conn: sqlite3.Connection, grupo_jid: str
) -> dict[tuple[str, str], float]:
    """O menor preco de cada produto que saiu hoje, ou espera na fila, no grupo.

    Lida uma vez e consultada para muitas ofertas: a rodada avalia centenas.
    """
    precos: dict[tuple[str, str], float] = {}
    for filtro, args in ((_NA_FILA, ()), (_SAIU_HOJE, (inicio_do_dia(),))):
        sql = f"{_POSTS_COM_TITULO}{filtro} AND po.grupo_jid = ?"
        for linha in conn.execute(sql, (*args, grupo_jid)):
            for chave in _chaves(linha["product_id"], linha["title"]):
                precos[chave] = min(precos.get(chave, linha["price"]), linha["price"])
    return precos


def _menor_preco(
    precos: dict[tuple[str, str], float], product_id: str, titulo: str
) -> float | None:
    achados = [precos[c] for c in _chaves(product_id, titulo) if c in precos]
    return min(achados, default=None)


def repetido_hoje(
    precos: dict[tuple[str, str], float], product_id: str, titulo: str, preco: float
) -> bool:
    """Ja saiu (ou vai sair) hoje no grupo por este preco ou por menos."""
    menor = _menor_preco(precos, product_id, titulo)
    return menor is not None and preco >= menor - _MEIO_CENTAVO


def repetido_nas_ultimas_horas(
    conn: sqlite3.Connection,
    grupo_jid: str,
    product_id: str,
    titulo: str,
    horas: float = HORAS_SEM_REPETIR,
    fila_a_partir_de: int | None = None,
) -> bool:
    """O mesmo produto chegou a este grupo nas ultimas `horas`, ou espera na fila.

    E a regra do repasse por tema: nao importa o preco, so o tempo. Conta o que
    saiu e o que ainda espera; expirado e falho nao chegaram ao grupo. Com
    `fila_a_partir_de`, so conta da fila o que tem essa prioridade ou mais (o
    espelho de destino fixo, que o repasse por tema nao pode atropelar).

    O recorte do que saiu e o de `_SAIU_HOJE`, com o limite em horas no lugar da
    meia-noite. Compara o texto ISO, como o resto do arquivo: `sent_at` e gravado
    por `_iso(now())`, e `datetime('now', ...)` do SQLite tem outro formato.
    """
    chaves = set(_chaves(product_id, titulo))
    na_fila = _NA_FILA
    args: list = [grupo_jid, _iso(now() - timedelta(hours=horas))]
    if fila_a_partir_de is not None:
        na_fila += " AND po.prioridade >= ?"
        args.append(fila_a_partir_de)
    sql = f"{_POSTS_COM_TITULO}po.grupo_jid = ? AND (({_SAIU_HOJE}) OR ({na_fila}))"
    return any(
        chaves & set(_chaves(linha["product_id"], linha["title"]))
        for linha in conn.execute(sql, args)
    )


def mais_barato_hoje(
    precos: dict[tuple[str, str], float], product_id: str, titulo: str, preco: float
) -> bool:
    """Ja saiu hoje no grupo, e agora esta mais barato do que em todas as vezes."""
    menor = _menor_preco(precos, product_id, titulo)
    return menor is not None and preco < menor - _MEIO_CENTAVO


def anuncio_barateou_hoje(
    conn: sqlite3.Connection, product_id: str, preco: float
) -> bool:
    """O anuncio ja virou post hoje, em qualquer grupo, e agora custa menos."""
    menor = conn.execute(
        "SELECT MIN(price) FROM posts WHERE product_id = ? AND created_at >= ? "
        "AND status IN ('sent', 'pending')",
        (product_id, inicio_do_dia()),
    ).fetchone()[0]
    return menor is not None and preco < menor - _MEIO_CENTAVO


def expirar_repetidos(conn: sqlite3.Connection) -> int:
    """Tira da fila o que repetiria uma publicacao do dia no mesmo grupo.

    E a ultima trava, no caminho de todo envio: vale para a rodada, o ciclo
    rapido, o envio a mao e o que mais enfileirar. Entre dois posts do mesmo
    produto na fila fica o mais barato e, no empate, o mais antigo. Post do
    espelho nunca sai daqui. Devolve quantos expiraram.
    """
    fila = conn.execute(_POSTS_COM_TITULO + _NA_FILA).fetchall()
    if not fila:
        return 0
    saiu: dict[tuple, float] = {}
    for linha in conn.execute(_POSTS_COM_TITULO + _SAIU_HOJE, (inicio_do_dia(),)):
        for chave in _chaves(linha["product_id"], linha["title"]):
            onde = (linha["grupo_jid"], chave)
            saiu[onde] = min(saiu.get(onde, linha["price"]), linha["price"])

    # Quem fica primeiro: o espelho, depois o mais barato, depois o mais antigo.
    fila = sorted(
        fila,
        key=lambda li: (
            li["prioridade"] < PRIORIDADE_ESPELHO,
            li["price"],
            li["id"],
        ),
    )
    ficam: set[tuple] = set()
    fora: list[int] = []
    for linha in fila:
        chaves = [
            (linha["grupo_jid"], c)
            for c in _chaves(linha["product_id"], linha["title"])
        ]
        if linha["prioridade"] < PRIORIDADE_ESPELHO and any(
            onde in ficam
            or (onde in saiu and linha["price"] >= saiu[onde] - _MEIO_CENTAVO)
            for onde in chaves
        ):
            fora.append(linha["id"])
            continue
        ficam.update(chaves)
    conn.executemany(
        "UPDATE posts SET status = 'expired', "
        "error = 'repetido no grupo no mesmo dia' WHERE id = ?",
        [(numero,) for numero in fora],
    )
    return len(fora)


def expire_stale_posts(
    conn: sqlite3.Connection, max_age_minutes: int | None = None
) -> list[sqlite3.Row]:
    """Tira da fila os posts velhos demais para ainda valerem.

    Devolve o que saiu, para o chamador poder registrar no log. O preco no
    texto e uma medicao com hora, e uma hora depois ela pode nao valer mais --
    ver config.post_max_age_minutes.
    """
    if max_age_minutes is None:
        max_age_minutes = post_max_age_minutes()
    if max_age_minutes <= 0:
        return []
    limite = _iso(now() - timedelta(minutes=max_age_minutes))
    velhos = conn.execute(
        """
        SELECT id, product_id, price, created_at FROM posts
        WHERE status = 'pending' AND created_at < ?
        ORDER BY created_at
        """,
        (limite,),
    ).fetchall()
    if velhos:
        conn.execute(
            "UPDATE posts SET status = 'expired', error = ? "
            "WHERE status = 'pending' AND created_at < ?",
            (f"preco medido ha mais de {max_age_minutes} min", limite),
        )
    return velhos


def recent_headlines(conn: sqlite3.Connection, limit: int = 12) -> list[str]:
    """Primeira linha dos ultimos posts, pra nao repetir a chamada.

    Cada chamada ao Gemini e independente: ele nao lembra do que escreveu ontem,
    nem ha hora atras. Sem esse historico o grupo recebe "AIR FRYER POR 389
    PILA" e "AIR FRYER POR 279 PILA" no mesmo dia, e a graca morre na segunda.

    `id DESC` desempata: `created_at` tem resolucao de segundo, e uma rodada
    grava varios posts dentro do mesmo. Empatados, o SQLite devolve na ordem
    que achar -- na pratica a de insercao, que e o INVERSO do pedido. Com
    `limit` pequeno isso descarta justamente as chamadas mais recentes, que sao
    as que o modelo mais precisa evitar repetir.
    """
    rows = conn.execute(
        """
        SELECT copy FROM posts
        WHERE status IN ('sent', 'pending')
        ORDER BY created_at DESC, id DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        linha for row in rows if (linha := row["copy"].strip().splitlines()[0].strip())
    ]


def pending_posts(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Posts que ficaram na fila (janela de 24h fechada, erro de rede etc.).

    `prioridade DESC` antes de `created_at`: a pista de outro grupo entra com
    prioridade 1 e passa na frente do que ja estava esperando, a comida e a
    fonte prioritaria entram com -1 e saem por ultimo. Todo o resto tem
    prioridade 0, e dentro de cada faixa a ordem continua sendo a de chegada.
    Acima de todas fica o espelho (`PRIORIDADE_ESPELHO`). Na mesma faixa, o
    espelho de destino fixo sai antes do repasse por tema (`origem = 'tema'`):
    ele e o que nao espera o intervalo do grupo, e nao pode ficar atras de um
    post que espera.
    """
    return conn.execute(
        "SELECT id, copy, image_url, grupo_jid, prioridade, origem FROM posts "
        "WHERE status = 'pending' "
        "ORDER BY prioridade DESC, origem = 'tema', created_at"
    ).fetchall()


def enviados_na_janela(conn: sqlite3.Connection, grupo_jid: str, minutos: int) -> int:
    """Quantos posts ja sairam NESTE grupo nos ultimos `minutos`.

    Conta por `sent_at` e cai para `created_at` no post antigo, que e gravado
    antes de a coluna existir. A rodada nao tem duracao fixa e a drenagem roda
    varias vezes dentro dela, entao um teto de volume so fecha se cada chamada
    reler quanto ja saiu -- contador em memoria zeraria a cada lote.
    """
    if minutos <= 0:
        return 0
    desde = _iso(now() - timedelta(minutes=minutos))
    return conn.execute(
        "SELECT COUNT(*) FROM posts WHERE grupo_jid = ? AND status = 'sent' "
        "AND COALESCE(sent_at, created_at) >= ?",
        (grupo_jid, desde),
    ).fetchone()[0]


def segundos_desde_ultimo_envio(
    conn: sqlite3.Connection, grupo_jid: str | None = None
) -> float | None:
    """Segundos desde o ultimo post enviado, em todos os grupos ou num so.

    None quando nada saiu ainda. Lido do banco, e nao de uma variavel, para o
    ritmo sobreviver a reinicio do container: contador em memoria zeraria e o
    primeiro minuto depois do deploy sairia em rajada.
    """
    if grupo_jid is None:
        linha = conn.execute(
            "SELECT MAX(COALESCE(sent_at, created_at)) FROM posts WHERE status = 'sent'"
        ).fetchone()
    else:
        linha = conn.execute(
            "SELECT MAX(COALESCE(sent_at, created_at)) FROM posts "
            "WHERE status = 'sent' AND grupo_jid = ?",
            (grupo_jid,),
        ).fetchone()
    if not linha or not linha[0]:
        return None
    quando = datetime.fromisoformat(linha[0])
    if quando.tzinfo is None:
        quando = quando.replace(tzinfo=UTC)
    return max(0.0, (now() - quando).total_seconds())


def mark_post_sent(conn: sqlite3.Connection, post_id: int) -> None:
    conn.execute(
        "UPDATE posts SET status = 'sent', sent_at = ? WHERE id = ?",
        (_iso(now()), post_id),
    )


def mark_post_failed(
    conn: sqlite3.Connection,
    post_id: int,
    error: str,
    max_attempts: int = MAX_SEND_ATTEMPTS,
) -> None:
    """Conta a tentativa e so desiste depois de `max_attempts`.

    Antes um timeout de rede marcava 'failed' na primeira falha, e o flush so
    busca 'pending' -- a oferta era perdida pra sempre por um erro transitorio.
    """
    conn.execute(
        """
        UPDATE posts
        SET attempts = attempts + 1,
            error    = ?,
            status   = CASE WHEN attempts + 1 >= ? THEN 'failed' ELSE 'pending' END
        WHERE id = ?
        """,
        (error[:500], max_attempts, post_id),
    )


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def hours_since(conn: sqlite3.Connection, key: str) -> float | None:
    """Horas desde que `key` foi carimbada. None se nunca foi."""
    marca = get_meta(conn, key)
    if not marca:
        return None

    quando = datetime.fromisoformat(marca)
    if quando.tzinfo is None:
        # Carimbo sem fuso so aparece se alguem escreveu na mao (ou com
        # datetime('now') do proprio SQLite). Assumir UTC erra no maximo
        # algumas horas; estourar TypeError derrubaria a rodada inteira.
        quando = quando.replace(tzinfo=UTC)
    return (now() - quando).total_seconds() / 3600


def save_token(
    conn: sqlite3.Connection,
    provider: str,
    access_token: str,
    refresh_token: str | None,
    expires_at: datetime,
) -> None:
    conn.execute(
        """
        INSERT INTO oauth_tokens (provider, access_token, refresh_token, expires_at)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(provider) DO UPDATE SET
            access_token  = excluded.access_token,
            refresh_token = COALESCE(excluded.refresh_token, oauth_tokens.refresh_token),
            expires_at    = excluded.expires_at
        """,
        (provider, access_token, refresh_token, _iso(expires_at)),
    )


def load_token(conn: sqlite3.Connection, provider: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM oauth_tokens WHERE provider = ?", (provider,)
    ).fetchone()


def stats(conn: sqlite3.Connection, min_observations: int = 7) -> dict[str, int]:
    """Contagens do estado do banco, para o `promo stats` e para o /stats.

    Mora aqui, e nao no cli.py, porque agora tem dois consumidores -- e o SQL
    de `ready` (o que ja tem baseline) e sutil demais pra existir em duas
    copias que podem divergir.
    """

    def conta(sql: str, args: tuple = ()) -> int:
        return conn.execute(sql, args).fetchone()["c"]

    return {
        "products": conta("SELECT COUNT(*) c FROM products"),
        "price_points": conta("SELECT COUNT(*) c FROM price_history"),
        "with_baseline": conta(
            """
            SELECT COUNT(*) c FROM (
                SELECT product_id FROM price_history
                GROUP BY product_id HAVING COUNT(*) >= ?
            )
            """,
            (min_observations,),
        ),
        "posts_sent": conta("SELECT COUNT(*) c FROM posts WHERE status = 'sent'"),
        # Quanto do que saiu foi medido por nos, e quanto foi repasse do
        # "de/por" da loja. Separado porque so o primeiro sustenta a promessa
        # do site; ver a coluna `verified`.
        "posts_sent_verified": conta(
            "SELECT COUNT(*) c FROM posts WHERE status = 'sent' AND verified = 1"
        ),
        "posts_pending": conta("SELECT COUNT(*) c FROM posts WHERE status = 'pending'"),
        "posts_failed": conta("SELECT COUNT(*) c FROM posts WHERE status = 'failed'"),
        # Enfileirados e descartados por preco velho. Numero alto quer dizer
        # que a coleta produz mais do que o gotejamento drena.
        "posts_expired": conta("SELECT COUNT(*) c FROM posts WHERE status = 'expired'"),
    }
