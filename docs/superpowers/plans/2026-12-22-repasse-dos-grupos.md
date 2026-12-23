# Repasse dos grupos por tema — plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Os quatro grupos que misturam assuntos passam a ser repassados como estão (foto, texto, só o nosso link), roteados por tema com cota no Geral, e todo post que nasce do espelho respeita a regra das 2 horas.

**Architecture:** Estende o modo espelho (`src/promo/espelho.py`). O banco ganha a checagem das 2 horas e a origem do post (`origem = "tema"`), que a entrega usa para pôr o espelho fixo na frente e negar ao repasse por tema a isenção de intervalo. Um ensaio somente leitura roda o mesmo caminho contra uma cópia do banco em memória.

**Tech Stack:** Python 3.12, SQLite, httpx, pytest. Sem dependência nova.

**Spec:** `docs/superpowers/specs/2026-12-22-repasse-dos-grupos-design.md`

## Global Constraints

- Testes: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider` na raiz do worktree. Não há `.env` acima dele (conferido); nunca mover nem ler o `.env`.
- Nenhum teste acessa a rede: `ler_mensagens`, `produto_do_link`, `baixar_foto`, `httpx.Client` e o Link Builder entram por dublê, como em `tests/test_espelho.py`.
- Código e comentários em português sem acento, no estilo do arquivo que se edita. Strings de log citam o nome de variável de ambiente, nunca o valor.
- Valores fixos do desenho: `HORAS_SEM_REPETIR = 2.0`; cache de links de 24 horas; destino `"tema"`; cotas no Geral 3 (Economizei), 3 (Promos Clube do Homem), 2 (Economi-Z), 2 (@oreidapromobr); `titulo_na_linha` 2 em Economi-Z e @oreidapromobr; encurtador `amzn.divulgador.link` em Economi-Z.
- Não mexer em: tetos de envio (`DRIP_INTERVAL_SECONDS`, `MAX_DO_GERAL_POR_HORA`, `TEMATICO_GAP_SEGUNDOS`), destinos de Radar do Bagg, MAENO e Luh, outros grupos-fonte, `web/`.
- Formatação: `black` 24.10.0 e `flake8 --max-line-length=120` nos arquivos tocados. Não rodar o pre-commit (o autoflake apaga re-export).
- Um commit por tarefa, Conventional Commits em português, com o trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

- O mesmo grupo publica o mesmo produto várias vezes seguidas (o Economizei repetiu um kit quatro vezes): um post por grupo nosso em 2 horas. Teste na Tarefa 3.
- `titulo_na_linha` maior que o número de linhas da mensagem: usa a primeira linha, sem erro. Teste na Tarefa 2.
- Título com menos de 4 palavras: a regra das 2 horas compara só o anúncio, sem juntar produtos diferentes pelo nome. Teste na Tarefa 1.
- Mensagem sem tema e sem preço claro: não vai a lugar nenhum, fica marcada e não é reprocessada a cada minuto. Teste na Tarefa 3.
- Post do pipeline na fila do mesmo grupo com o mesmo produto: o repasse o substitui, como hoje, em vez de ser barrado por ele. Teste na Tarefa 3.

## Ordem e paralelismo

1. Tarefas 1 e 2 em paralelo (arquivos separados).
2. Tarefa 3 (depende das duas).
3. Tarefas 4 e 5 em paralelo (arquivos separados).
4. Tarefa 6: validação final, pelo controlador.

Em tarefa paralela o implementador roda só os testes dos próprios arquivos e não faz commit; o controlador commita cada tarefa em separado depois que as duas terminam.

---

### Task 1: Banco e entrega: regra das 2 horas e origem do post

**Files:**
- Modify: `src/promo/db.py` (SCHEMA de `posts`, `MIGRATIONS`, `create_post`, `pending_posts`, nova função ao lado de `repetido_hoje`)
- Modify: `src/promo/pipeline.py` (`destinos_sem_intervalo`, `drip_once`)
- Create: `tests/test_repasse_banco.py`
- Modify: `tests/test_banco.py` (um teste de migração), `tests/test_entrega_continua.py` (helper `enfileirar` ganha `origem`, três testes)

**Interfaces:**
- Produces:
  - `db.ORIGEM_TEMA: str = "tema"` e `db.HORAS_SEM_REPETIR: float = 2.0`
  - Coluna `posts.origem TEXT NOT NULL DEFAULT ''`
  - `db.create_post(..., prioridade: int = 0, origem: str = "") -> int`
  - `db.pending_posts(conn)` devolve também `origem`; ordem `prioridade DESC, origem = 'tema', created_at`
  - `db.repetido_nas_ultimas_horas(conn, grupo_jid: str, product_id: str, titulo: str, horas: float = HORAS_SEM_REPETIR, fila_a_partir_de: int | None = None) -> bool`
  - `pipeline.destinos_sem_intervalo()` ignora entradas com `destino == "tema"`

- [ ] **Step 1: Write the failing tests** em `tests/test_repasse_banco.py`

```python
CASA = "120363412243003916@g.us"
TITULO = "Air Fryer Mondial 4 litros preta"

def _produto(conn, ext, titulo):  # INSERT em products, devolve "mercadolivre:<ext>"
def _enviado(conn, product_id, grupo, ha_minutos, prioridade=0):  # create_post + status 'sent', sent_at/created_at no passado

def test_saiu_ha_uma_hora_no_grupo_e_repetido(banco_em_memoria):
    p = _produto(banco_em_memoria, "MLB1", TITULO)
    _enviado(banco_em_memoria, p, CASA, ha_minutos=60)
    assert repetido_nas_ultimas_horas(banco_em_memoria, CASA, p, TITULO)

def test_saiu_ha_tres_horas_nao_e_repetido(banco_em_memoria):          # ha_minutos=180 -> False
def test_o_que_saiu_em_outro_grupo_nao_conta(banco_em_memoria):         # enviado no Geral ("") -> False em CASA
def test_outro_anuncio_com_o_mesmo_titulo_e_repetido(banco_em_memoria): # MLB1 enviado; MLB2, mesmo TITULO -> True
def test_titulo_curto_compara_so_o_anuncio(banco_em_memoria):
    # "Kit Regatas" enviado como MLB1: MLB2 "Kit Regatas" -> False; MLB1 -> True
def test_fila_conta_a_partir_da_prioridade_pedida(banco_em_memoria):
    # pendente prioridade 1: True sem filtro; False com fila_a_partir_de=PRIORIDADE_ESPELHO;
    # pendente prioridade 2: True com fila_a_partir_de=PRIORIDADE_ESPELHO
def test_expirado_e_falho_nao_contam(banco_em_memoria):                 # status 'expired' e 'failed' recentes -> False
def test_post_guarda_a_origem(banco_em_memoria):
    # create_post(..., origem=ORIGEM_TEMA) -> "tema"; sem origem -> ""
def test_na_mesma_prioridade_o_espelho_fixo_sai_antes_do_repasse_por_tema(banco_em_memoria):
    tema = create_post(banco_em_memoria, p, 50, 80, 37.5, "t", grupo_jid=CASA,
                       prioridade=PRIORIDADE_ESPELHO, origem=ORIGEM_TEMA)
    fixo = create_post(banco_em_memoria, p, 50, 80, 37.5, "t", grupo_jid=CASA,
                       prioridade=PRIORIDADE_ESPELHO)
    assert [linha["id"] for linha in pending_posts(banco_em_memoria)] == [fixo, tema]
    assert pending_posts(banco_em_memoria)[1]["origem"] == ORIGEM_TEMA
```

Em `tests/test_banco.py`, `test_banco_antigo_ganha_a_coluna_origem`: mesmo molde do teste de migração existente (tabela `posts` antiga sem a coluna, `init_db()`), e então `"origem" in colunas` e um `create_post` sem `origem` grava `""`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_repasse_banco.py tests/test_banco.py`
Expected: FAIL com `ImportError` de `repetido_nas_ultimas_horas` e `ORIGEM_TEMA`.

- [ ] **Step 3: Implement in `src/promo/db.py`**

- Coluna no SCHEMA (comentário dizendo que `"tema"` marca o repasse por tema) e entrada nova no fim de `MIGRATIONS`: `"ALTER TABLE posts ADD COLUMN origem TEXT NOT NULL DEFAULT ''"`.
- `create_post` grava `origem`.
- `pending_posts` seleciona `origem` e ordena por `prioridade DESC, origem = 'tema', created_at`.
- `repetido_nas_ultimas_horas`: posts do `grupo_jid` com alguma chave de `_chaves(product_id, titulo)` em comum (título via `_POSTS_COM_TITULO`), com `status = 'sent' AND sent_at >= ?` (limite `_iso(now() - timedelta(hours=horas))`, comparado como texto ISO, nunca `datetime('now', ...)`) ou `status = 'pending'` (só `prioridade >= fila_a_partir_de` quando não for None).

- [ ] **Step 4: Run tests to verify they pass**

Run: o mesmo do Step 2. Expected: PASS.

- [ ] **Step 5: Write the failing delivery tests** em `tests/test_entrega_continua.py`

`enfileirar(..., origem: str = "")` repassa `origem` para `create_post`. Testes novos:

```python
def test_repasse_por_tema_espera_o_intervalo_mesmo_em_grupo_liberado(banco, monkeypatch):
    monkeypatch.setattr(pipeline, "destinos_sem_intervalo", lambda: {MULHERES})
    ja_enviado(banco, "ANTES", MULHERES, ha_segundos=120)
    tema = enfileirar(banco, "TEMA", grupo=MULHERES, prioridade=PRIORIDADE_ESPELHO, origem=ORIGEM_TEMA)
    pipeline.drip_once(EntregaFalsa())
    assert status(banco, tema) == "pending"

def test_espelho_fixo_sai_sem_intervalo_antes_do_repasse_por_tema(banco, monkeypatch):
    # mesmo cenario; tema criado 5 min antes, fixo depois (sem origem): fixo "sent", tema "pending"

def test_repasse_por_tema_passa_na_frente_quando_o_intervalo_do_grupo_passou(banco, monkeypatch):
    # livres {MULHERES}, ultimo envio em MULHERES ha 1000 s, Geral pendente ha 5 min:
    # tema "sent", Geral "pending"

def test_destino_por_tema_nao_entra_nos_destinos_sem_intervalo(tmp_path):
    # watchlist com {"destino": "tema", "sem_intervalo": true} e {"destino": MULHERES, "sem_intervalo": true}
    assert pipeline.destinos_sem_intervalo(arquivo) == {MULHERES}
```

- [ ] **Step 6: Run tests to verify they fail**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_entrega_continua.py`
Expected: os testes novos falham (o primeiro sai `sent`; o último inclui `"tema"`).

- [ ] **Step 7: Implement in `src/promo/pipeline.py`**

`destinos_sem_intervalo` pula `destino == "tema"`. Em `drip_once`, a isenção passa a excluir o repasse por tema:

```python
espelhada = linha["prioridade"] >= PRIORIDADE_ESPELHO
isento = espelhada and jid in livres and linha["origem"] != ORIGEM_TEMA
if not isento and do_grupo is not None and do_grupo < _gap_minimo_do_grupo(jid):
    continue
...
fura = espelhada and not isento
```

Atualize o comentário de `drip_once` e de `destinos_sem_intervalo` para dizer que a isenção é do espelho de destino fixo.

- [ ] **Step 8: Run the affected tests**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_repasse_banco.py tests/test_banco.py tests/test_entrega_continua.py tests/test_repetida_no_dia.py`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add src/promo/db.py src/promo/pipeline.py tests/test_repasse_banco.py tests/test_banco.py tests/test_entrega_continua.py
git commit -m "feat: regra das 2 horas e origem do post no banco e na entrega"
```

---

### Task 2: Espelho: links resolvidos guardados e título pela linha

**Files:**
- Modify: `src/promo/espelho.py`
- Modify: `tests/conftest.py` (fixture `autouse` que limpa o cache)
- Modify: `tests/test_espelho.py` (testes novos no fim)

**Interfaces:**
- Produces:
  - `espelho.CACHE_HORAS: float = 24.0` e `espelho._relogio = time.monotonic` (atributo trocável no teste)
  - `espelho.esquecer_links() -> None`
  - `espelho._lembrado(chave: str, calcular: Callable[[], T]) -> T`: devolve o valor guardado há menos de `CACHE_HORAS`; senão chama `calcular()` e guarda só o que voltou sem exceção.
  - `espelho.titulo_da_mensagem(texto: str, linha: int = 1) -> str`
  - `_trocar_links` usa `titulo_da_mensagem(texto, int(grupo.get("titulo_na_linha") or 1))`, `_lembrado(f"encurtador:{url}", ...)` em volta de `_abrir_encurtador` e `_lembrado(f"link:{int(do_encurtador)}:{url}", ...)` em volta de `_nosso_link`.

- [ ] **Step 1: Write the failing tests** no fim de `tests/test_espelho.py`

```python
def test_o_mesmo_link_em_outra_mensagem_nao_abre_a_pagina_de_novo(cenario, monkeypatch):
    # produto_do_link embrulhado contando chamadas; mensagens A e B com o mesmo link
    assert chamadas == ["https://meli.la/2ihU8vq"]

def test_link_que_falhou_nao_fica_guardado(cenario, monkeypatch):
    # produto_do_link devolve None na 1a chamada e a Pista na 2a
    assert espelho.espelhar() == 0
    assert espelho.espelhar() == 1

def test_link_guardado_vence_em_24_horas(cenario, monkeypatch):
    # _relogio trocado; mensagem A; avanca CACHE_HORAS * 3600 + 1; mensagem B -> 2 chamadas

@pytest.mark.parametrize("texto, linha, esperado", [
    ("É MUITO ADULTO\n\n✅ *Jogo De Mantimentos Mickey C/5 Peças*\nPor R$ 39,90\nhttps://amzn.divulgador.link/x",
     2, "Jogo De Mantimentos Mickey C/5 Peças"),
    ("*PRA EXIBIR ESSES BÍCEPS*\nRegata Masculina Nike Sportswear", 1, "PRA EXIBIR ESSES BÍCEPS"),
    ("Kit Panelas Tramontina https://meli.la/x", 2, "Kit Panelas Tramontina"),
    ("", 1, ""),
])
def test_titulo_da_mensagem(texto, linha, esperado):
    assert espelho.titulo_da_mensagem(texto, linha) == esperado

def test_amazon_pelo_divulgador_leva_a_nossa_tag_e_o_titulo_da_linha_2(cenario, monkeypatch):
    # grupo {"destino": DESTINO, "titulo_na_linha": 2, "encurtadores": ["amzn.divulgador.link"]}
    # _paginas: "/zU4ny8gc" -> 302 para https://www.amazon.com.br/gp/product/B07CVYFVKN (a Amazon nao e pedida)
    # mensagem sem foto: "AGORA TU PEGA TUA 50TONA\n📺 *Smart TV Samsung 50 Crystal UHD 4K*\nPor R$ 2.199,00\nhttps://amzn.divulgador.link/zU4ny8gc"
    assert "https://www.amazon.com.br/dp/B07CVYFVKN?tag=nossa-20" in post["copy"]
    assert "divulgador" not in post["copy"]
    assert titulo_gravado == "Smart TV Samsung 50 Crystal UHD 4K"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_espelho.py`
Expected: os testes novos falham (`AttributeError` de `titulo_da_mensagem`, contagem de chamadas maior que 1).

- [ ] **Step 3: Implement in `src/promo/espelho.py`**

`titulo_da_mensagem`: a `linha`-ésima linha não vazia (1-based), ou a primeira quando faltam linhas; tira `INVISIVEIS`, os links (`LINK`), os caracteres `*_~` e, no começo, o que não é letra nem dígito; apara espaços. Em `tests/conftest.py`, fixture `autouse` que chama `espelho.esquecer_links()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: o mesmo do Step 2. Expected: PASS (o arquivo inteiro).

- [ ] **Step 5: Commit**

```bash
git add src/promo/espelho.py tests/conftest.py tests/test_espelho.py
git commit -m "feat: espelho guarda o link resolvido e acha o titulo pela linha"
```

---

### Task 3: Espelho: repasse por tema, regra das 2 horas e lista exclude

**Files:**
- Modify: `src/promo/espelho.py`
- Modify: `tests/test_espelho.py` (dois testes mudam de expectativa, testes novos)

**Interfaces:**
- Consumes: Tarefa 1 (`repetido_nas_ultimas_horas`, `ORIGEM_TEMA`, `create_post(origem=)`), Tarefa 2 (`titulo_da_mensagem`, cache).
- Produces:
  - `espelho.DESTINO_POR_TEMA = "tema"`
  - `@dataclass(frozen=True) class _Regras: grupos: tuple[GrupoDestino, ...]; barrados: tuple[str, ...]; prioridade: tuple[str, ...]` e `_carregar_regras() -> _Regras` (usa `load_grupos`, `load_exclude`, `load_priority`, importados de `.pipeline`; uma vez por chamada de `espelhar`)
  - `_destinos_por_tema(offer: Offer, regras: _Regras) -> list[GrupoDestino]`: temáticos (`not e_geral`, `jid` não vazio) que `aceita(offer)`
  - `_enfileirar(conn, offer, texto, foto, destino: str, origem: str = "") -> tuple[int | None, str]`: `(None, "repetido nas ultimas 2 horas")` quando `repetido_nas_ultimas_horas(conn, destino, offer.product_id, offer.title, fila_a_partir_de=PRIORIDADE_ESPELHO)`; senão expira o pendente de prioridade menor (como hoje) e devolve `(post_id, "")`
  - `_copiar_para_o_geral(conn, grupo, offer, texto, foto) -> tuple[int | None, str]`, com os motivos, nesta ordem: `"sem cota no Geral"`, `"sem preco claro para o Geral"`, `"repetido no Geral nas ultimas 2 horas"` (sem filtro de prioridade), `"repetido no Geral hoje"`, `"cota do Geral cheia"`
  - `_publicar(conn, grupo: dict, offer, texto, foto, regras) -> tuple[list[str], list[str]]`: (nomes dos grupos que receberam post, motivos). No modo `"tema"`: `e_barrada(offer, list(regras.barrados), list(regras.prioridade))` devolve `([], ["lista exclude"])`; senão um `_enfileirar(..., origem=ORIGEM_TEMA)` por temático aceito e depois `_copiar_para_o_geral`. No destino fixo: `_enfileirar(..., grupo["destino"])` e `_copiar_para_o_geral`, como hoje. Nome do Geral é `"Geral"`; o do destino fixo é o `nome` do `GrupoDestino` com aquele `jid`, ou o próprio `jid`. Motivo de temático vem prefixado pelo nome do grupo (`"Casa: repetido nas ultimas 2 horas"`). Os motivos só importam quando a lista de destinos sai vazia.
  - Em `espelhar`: meta da mensagem `"enfileirada"` quando houve destino, `"sem destino"` quando não; sem destino gera um `log.info("%s: mensagem %s sem destino: %s", ...)` com os motivos unidos por `"; "`. `espelhar()` continua devolvendo quantas mensagens tiveram ao menos um destino.

- [ ] **Step 1: Write the failing tests** no fim de `tests/test_espelho.py`

Fixture `por_tema(cenario, monkeypatch)`: espelho `{"nome": "Economizei", "jid": "9@g.us", "destino": "tema", "geral_por_hora": 2}`; `load_grupos` com Geral (`jid=""`), Casa (`CASA`, temas `("air fryer", "panela")`) e Mulheres (`MULHERES`, temas `("body splash",)`, exclui `("cueca",)`); `load_exclude` → `["celular"]`; `load_priority` → `["samsung"]`; `produto_do_link` devolve `MLB<n>` com o título de um dicionário `titulos[n]` (padrão `"Produto numero <n> sem tema"`). Mensagem `oferta(n, preco="50,00", id_msg=None)`: `"Oferta <n>\nPor R$ <preco>\nhttps://meli.la/<n>"`, sem foto.

```python
def test_por_tema_vai_ao_grupo_do_tema_e_ao_geral(por_tema):
    # "Air Fryer Mondial 4 litros": Casa com prioridade PRIORIDADE_ESPELHO e origem "tema"; Geral com prioridade 1 e origem ""
def test_mensagem_que_dois_temas_aceitam_vai_aos_dois(por_tema):       # "Kit Body Splash e Panela Antiaderente" -> Casa, Mulheres, Geral
def test_exclusao_do_grupo_tematico_continua_valendo(por_tema):        # "Body Splash e Cueca Boxer Kit" -> so Geral
def test_sem_tema_vai_so_ao_geral_ate_a_cota(por_tema):                # 3 sem tema, cota 2 -> Geral 1 e 2; meta de M3 == "sem destino"
def test_sem_tema_e_sem_preco_fica_sem_destino_e_nao_volta(por_tema, caplog):
    # "Oferta 1\nhttps://meli.la/1": nenhum post; meta "sem destino"; 2a espelhar() == 0; um so log "sem destino"
def test_lista_exclude_barra_no_modo_por_tema(por_tema, caplog):       # "Celular Motorola Moto G84 256GB" -> nenhum post; "lista exclude" no log
def test_tema_do_priority_salva_da_lista_exclude(por_tema):            # "Celular Samsung Galaxy A15 128GB" -> post no Geral
def test_grupo_que_repete_o_produto_sai_uma_vez_em_2_horas(por_tema):  # A e B com o mesmo produto -> um post em Casa e um no Geral
def test_produto_que_o_grupo_recebeu_ha_menos_de_2_horas_nao_repete(por_tema):
    # post enviado em Casa ha 30 min (prioridade 0): sem post novo em Casa; copia no Geral sai
def test_depois_de_2_horas_o_produto_volta(por_tema):                  # enviado em Casa ha 3 h -> post novo em Casa
def test_post_do_bot_na_fila_e_trocado_pelo_repasse(por_tema):
    # pendente prioridade 0 em Casa: vira "expired" com erro "substituido pelo espelho"; repasse pendente em Casa
def test_copia_mais_barata_no_geral_em_menos_de_2_horas_nao_sai(por_tema):
    # Geral enviado ha 1 h a R$ 50; mensagem a R$ 40 -> nenhuma copia nova no Geral
```

Mudam de expectativa, pela regra nova:
- `test_o_mesmo_produto_em_mensagem_nova_sai_de_novo` vira `test_o_mesmo_produto_em_mensagem_nova_espera_2_horas`: mensagem BBB → `espelhar() == 0`; com o primeiro post enviado há 3 horas, mensagem CCC → `espelhar() == 1`.
- `test_repetida_no_dia_nao_ocupa_vaga` vira `test_repetida_em_2_horas_nao_ocupa_vaga`: Geral `[("1", 50), ("2", 50), ("3", 50)]`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_espelho.py`
Expected: os testes novos e os dois alterados falham.

- [ ] **Step 3: Implement in `src/promo/espelho.py`** conforme o bloco Interfaces. `load_espelhos` aceita `"destino": "tema"` sem mudança. Atualize a docstring do módulo com o modo por tema e a regra das 2 horas.

- [ ] **Step 4: Run tests to verify they pass**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_espelho.py tests/test_repetida_no_dia.py tests/test_entrega_continua.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/promo/espelho.py tests/test_espelho.py
git commit -m "feat: repasse por tema com cota no Geral e regra das 2 horas no espelho"
```

---

### Task 4: Ensaio somente leitura (`promo espelho-ensaio`)

**Files:**
- Modify: `src/promo/espelho.py`, `src/promo/cli.py`
- Create: `tests/test_espelho_ensaio.py`

**Interfaces:**
- Consumes: Tarefa 3 (`_publicar`, `_carregar_regras`).
- Produces:
  - `@dataclass(frozen=True) class LinhaDoEnsaio: grupo: str; quando: datetime; titulo: str; destinos: tuple[str, ...]; motivo: str` (`quando` na hora local, do `messageTimestamp`)
  - `ensaiar(horas: float = 3.0, filtro: str = "") -> list[LinhaDoEnsaio]`
  - `espelho.LINK_DO_ENSAIO = "https://meli.la/ENSAIO"`
  - Toda leitura e escrita de banco do módulo passa por `_conectar()`: `connect()` normalmente, a cópia em memória durante o ensaio (`_CLONE`, sempre devolvido a `None` num `finally`).
  - O corpo do laço de `espelhar` sai para `_processar_mensagem(grupo, registro, config, builder, regras) -> _Resultado` (`estado` em `"enfileirada"`, `"sem destino"`, `"recusada"`, `"depois"`; `offer`; `destinos`; `motivos`), que grava a meta da mensagem pelo `_conectar()`. `espelhar` só filtra (idade, meta já gravada) e registra o log.
  - Comando `espelho-ensaio` com `--horas` (float, padrão 3) e `--grupo` (parte do nome).

Comportamento do ensaio: copia o banco (`sqlite3.connect(f"file:{db_path()}?mode=ro", uri=True).backup(memoria)`; sem arquivo, `SCHEMA` numa memória vazia); usa as mensagens das últimas `horas` dos grupos de `load_espelhos()` cujo nome contém `filtro` (sem diferenciar maiúscula); ignora silêncio e meta de mensagem já tratada; `builder=None`, e o link que falta (sem recusa registrada) vira `LINK_DO_ENSAIO`; não baixa foto (usa `"(foto do grupo)"` quando há foto).

- [ ] **Step 1: Write the failing tests** em `tests/test_espelho_ensaio.py`

Banco em arquivo (`DB_PATH` em `tmp_path`, `init_db()`), dublês como em `tests/test_espelho.py`.

```python
def test_ensaio_nao_grava_no_banco(...):
    # contagens de products, posts e meta iguais antes e depois de ensaiar()
def test_ensaio_nao_pede_link_ao_painel_nem_baixa_foto(...):
    # _link_builder e baixar_foto levantam AssertionError se chamados; a linha sai com destinos
def test_ensaio_mostra_destino_e_motivo(...):
    # tema "air fryer" -> destinos ("Casa", "Geral"); link https://s.shopee.com.br/x -> destinos () e motivo com "loja sem afiliado nosso"
def test_ensaio_cota_e_2_horas_valem_dentro_do_ensaio(...):
    # duas mensagens com o mesmo produto -> a segunda com motivo contendo "2 horas"
def test_ensaio_respeita_a_janela_de_horas(...):
    # mensagem de 4 h: fora com horas=3, dentro com horas=5
def test_ensaio_devolve_o_banco_normal_ao_terminar(...):
    # depois de ensaiar(), espelho._CLONE is None, inclusive quando ler_mensagens levanta
def test_cli_espelho_ensaio(capsys, monkeypatch):
    # ensaiar trocado por lista fixa: saida com grupo, titulo, "-> Casa, Geral", "-> fora: <motivo>" e o resumo; codigo 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_espelho_ensaio.py`
Expected: FAIL (`ImportError` de `ensaiar`).

- [ ] **Step 3: Implement** conforme Interfaces. Saída do comando, uma linha por mensagem e um resumo por grupo:

```
12:31  Economizei | 26        Air Fryer Mondial 4 litros          -> Casa, Geral
12:40  Economi-Z #46          Smart TV Samsung 50 Crystal         -> fora: loja sem afiliado nosso: https://s.shopee...
Economizei | 26: 18 mensagens, 12 com destino (Geral 8, Casa 3, Esportes 1), 6 fora
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_espelho_ensaio.py tests/test_espelho.py`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/promo/espelho.py src/promo/cli.py tests/test_espelho_ensaio.py
git commit -m "feat: ensaio somente leitura do espelho (promo espelho-ensaio)"
```

---

### Task 5: Configuração dos quatro grupos e documentação

**Files:**
- Modify: `watchlist.json` (`grupos_fonte`, `grupos_espelho`, `_comment_grupos_espelho`)
- Modify: `README.md` (seção "Repetição no mesmo grupo" e subseção nova sobre o repasse), `DEPLOY.md` (o que olhar depois do deploy)
- Create: `tests/test_repasse_config.py`
- Modify: `tests/test_grupo_so_recentes.py`, `tests/test_grupo_fonte.py`

**Interfaces:**
- Consumes: nenhuma de código; o formato vem das Tarefas 2 e 3 (`destino: "tema"`, `geral_por_hora`, `titulo_na_linha`, `encurtadores`).

Saem de `grupos_fonte` e entram em `grupos_espelho`, com `nome` e `jid` iguais:

| nome | jid | extra |
|---|---|---|
| `Economizei \| 26` | `120363046034439841@g.us` | `"destino": "tema", "geral_por_hora": 3` |
| `Promos Clube do Homem` | `120363432224575160@g.us` | `"destino": "tema", "geral_por_hora": 3` |
| `Economi-Z #46` | `120363406661631632@g.us` | `"destino": "tema", "geral_por_hora": 2, "titulo_na_linha": 2, "encurtadores": ["amzn.divulgador.link"]` |
| `@oreidapromobr [422]` | `120363408915933983@g.us` | `"destino": "tema", "geral_por_hora": 2, "titulo_na_linha": 2` |

- [ ] **Step 1: Write the failing tests** em `tests/test_repasse_config.py`, lendo o `watchlist.json` real

```python
def test_os_quatro_grupos_repassam_por_tema_com_cota():
    # cada jid da tabela esta em grupos_espelho com destino "tema" e o geral_por_hora da tabela
def test_economi_z_e_o_rei_acham_o_titulo_na_segunda_linha():
def test_economi_z_abre_o_divulgador_da_amazon():
def test_os_quatro_sairam_dos_grupos_fonte():
def test_nenhum_espelho_aparece_duas_vezes():
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider tests/test_repasse_config.py`
Expected: FAIL.

- [ ] **Step 3: Edit `watchlist.json`**, conforme a tabela, e o comentário de `grupos_espelho` (`"tema"`, `titulo_na_linha`). Em `tests/test_grupo_so_recentes.py`, `NOVOS` fica só com o Promos Radar do Homem (os outros três viraram espelho). Em `tests/test_grupo_fonte.py`, sai a asserção do Economizei como grupo-fonte. README: a seção "Repetição no mesmo grupo" diz que o espelho não repete produto no mesmo grupo em 2 horas; a subseção nova explica destino fixo e `"tema"`, `geral_por_hora`, `titulo_na_linha`, `encurtadores` e o `promo espelho-ensaio`. DEPLOY: depois do deploy, rodar `docker compose exec amazon_pay python -m promo espelho-ensaio` e olhar envios por grupo, expirados, recusas de página do ML e erros do Link Builder.

- [ ] **Step 4: Run the full suite**

Run: `TZ=UTC .venv/bin/python -m pytest -q -p no:cacheprovider`
Expected: PASS (nenhum teste do watchlist real quebrado).

- [ ] **Step 5: Commit**

```bash
git add watchlist.json README.md DEPLOY.md tests/test_repasse_config.py tests/test_grupo_so_recentes.py tests/test_grupo_fonte.py
git commit -m "feat: Economizei, Clube do Homem, Economi-Z e Rei da Promo repassados por tema"
```

---

### Task 6: Validação final (controlador)

- [ ] Suíte do bot inteira com `TZ=UTC`, e a do site como no CI (`.github/workflows/testes.yml`): PASS.
- [ ] `black --check` e `flake8 --max-line-length=120` nos arquivos tocados: limpos.
- [ ] Ensaio com mensagens reais, somente leitura, sem deixar arquivo no servidor: quantas mensagens de cada grupo iriam a cada grupo nosso e os motivos de fora.
- [ ] Site local (Django) com posts de repasse por tema no banco de teste, conferido com o `agent-browser`: página inicial e página da oferta abrem, com título e foto.
- [ ] Revisão do branch inteiro por revisor novo.
- [ ] Push e PR para `staging`, com os commits separados.
