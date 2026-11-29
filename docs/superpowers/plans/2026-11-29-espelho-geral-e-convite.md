# Convite no Maeno e cópia dos espelhos no Geral: plano de implementação

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans. Execution method
> chosen by the owner: inline, then one independent reviewer, then commit and push.

**Goal:** the Maeno mirror ends with our invite, and the Maeno and Beleza da Luh mirrors
also feed the Geral group, up to 3 copies an hour each.

**Architecture:** two new per-mirror options in `watchlist.json`, read by
`src/promo/espelho.py`. The Geral copy is a plain pending post with priority 1, so the
existing delivery code applies the Geral cap, spacing and same-day repeat rule to it.

**Tech Stack:** Python 3.12, SQLite, pytest.

**Spec:** `docs/superpowers/specs/2026-11-29-espelho-geral-e-convite-design.md`

## Global Constraints

- Options and values: `"convite": true` (Maeno); `"geral_por_hora": 3` (Maeno and Luh).
- The Radar do Bagg entry does not change.
- No change to `.env`, send caps or intervals. No Gemini.
- Tests run on a copy of the tree without `.env` (`rodar_testes.sh` in the scratchpad).
- Nothing is installed on or deployed to the VPS; production reads are read-only.

## Review Focus

- The same product twice in one read: one Geral copy, and no quota slot wasted.
- A message without a readable price: no Geral copy (it could not be compared for repeats).
- The first read after a restart brings an hour of backlog: still at most 3 per group.
- `GROUP_INVITE_URL` empty with `convite` on: the Maeno post leaves without an invite.
- The bot already has the product queued for Geral at the same or a lower price: no copy.

---

### Task 1: Convite no Maeno

**Files:**
- Modify: `src/promo/espelho.py` (`_trocar_links`), `watchlist.json`
- Test: `tests/test_espelho.py`

**Interfaces:**
- Produces: mirror option `convite: bool`; `_trocar_links` applies `com_convite` when
  `convite` is true or `convite_deles` is set.

- [ ] **Step 1: Failing tests**
  - `test_convite_ligado_entra_no_fim`: with `{**ESPELHO, "convite": True}` and
    `GROUP_INVITE_URL=CONVITE`, `copy == TEXTO.replace(<their link>, NOSSO) +
    "\n\n" + CHAMADA_DO_GRUPO + "\n" + CONVITE`.
  - `test_convite_ligado_sem_endereco_sai_sem_convite`: `GROUP_INVITE_URL=""` gives
    `copy == TEXTO.replace(<their link>, NOSSO)`.
  - `test_o_watchlist_real_poe_o_convite_no_maeno`: Maeno entry has `convite is True`,
    Radar entry has no `convite`.
- [ ] **Step 2: Run** `tests/test_espelho.py`; the first and third fail.
- [ ] **Step 3: Implement** the condition and add `"convite": true` to the Maeno entry.
- [ ] **Step 4: Run** the file; all pass.
- [ ] **Step 5: Commit** `feat: pôr o nosso convite nos posts do espelho do Maeno`.

### Task 2: Cópia no Geral com cota

**Files:**
- Modify: `src/promo/espelho.py`, `watchlist.json`
- Test: `tests/test_espelho.py`

**Interfaces:**
- Produces: `PRIORIDADE_NO_GERAL = 1`;
  `_preco_do_post(texto: str, offer: Offer) -> tuple[float, float, float]`
  (price, struck price, discount), used by `_enfileirar` and by the copy;
  `_copiar_para_o_geral(conn, grupo: dict, offer: Offer, texto: str, foto: str) -> None`,
  called in `espelhar` right after `_enfileirar`, in the same connection.
- No copy when: `geral_por_hora` missing or not positive; `offer.external_id` starts with
  `pagina-`; price is 0; `repetido_hoje(precos_de_hoje(conn, ""), ...)`; quota used up.
- Quota: meta key `espelho_geral:<jid>` holds the JSON list of copy post ids. A slot is
  used by an id whose status is `pending` or `sent` and whose `created_at` is within the
  last 60 minutes; other ids are dropped from the list.

- [ ] **Step 1: Failing tests** (fixture `luh`, entry `{**LUH, "geral_por_hora": 3}`,
  one distinct product and title per link)
  - `test_a_copia_no_geral_e_igual_e_vale_como_repasse`: same `copy`, `image_url` and
    price; Geral `prioridade == 1`, thematic `prioridade == 2`.
  - `test_a_cota_limita_o_geral_e_nao_o_grupo_tematico`: 5 messages give 3 Geral and 5
    thematic posts.
  - `test_vaga_volta_quando_a_copia_expira_ou_envelhece`: expire one copy, age another to
    61 minutes, 2 new messages give 2 new copies.
  - `test_aviso_de_cupom_nao_vai_ao_geral`: Amazon coupon page gives 0 Geral, 1 thematic.
  - `test_sem_preco_nao_vai_ao_geral`.
  - `test_repetida_no_dia_nao_ocupa_vaga`: same product at the same price twice gives 1
    copy; a cheaper third gives 2.
  - `test_o_que_o_bot_ja_tem_na_fila_do_geral_nao_ganha_copia`.
  - `test_sem_cota_nao_ha_copia`.
  - `test_o_watchlist_real_alimenta_o_geral`: Maeno and Luh have `geral_por_hora == 3`,
    Radar has none.
- [ ] **Step 2: Run** `tests/test_espelho.py`; new tests fail.
- [ ] **Step 3: Implement**, add `"geral_por_hora": 3` to the two entries and describe both
  options in `_comment_grupos_espelho`.
- [ ] **Step 4: Run** the full bot and site suites; all pass.
- [ ] **Step 5: Commit** `feat: copiar no Geral os espelhos do Maeno e da Luh, com cota`.

### Fechamento

- [ ] Dry run on real messages in memory, against a throwaway copy of the database.
- [ ] Independent review of the branch diff against `origin/main`; fix real findings.
- [ ] Full suites again, then push `feat/espelho-maeno-perfumes`.
