# Repasse dos grupos de WhatsApp, por tema

Data: 22/12/2026. Pedido do dono feito no chat, com as respostas dele às perguntas do desenho.

## Intenção

A curadoria própria do Mercado Livre está bloqueada desde 23/11/2026: a API de preço responde
403 e as páginas públicas pedem verificação de conta. O dono quer que o bot passe a só
repassar o que seis grupos de WhatsApp publicam: "a mesma foto, o mesmo texto, tudo igual, só
o nosso link que muda". O único tratamento pedido é não repetir publicação.

Os seis grupos: Promos Clube do Homem, Radar do Bagg, MAENO PROMOS, Economi-Z, Economizei e
@oreidapromobr.

Respostas do dono:

- "Publicação igual" é o mesmo produto enviado no mesmo grupo nosso em menos de 2 horas.
- Os grupos que misturam assuntos são roteados por tema, com cota no Geral (opção B).
- Nos quatro grupos que mudam de modo fica a lista `exclude` (bolsas, malas e celulares), e
  comida e bebida concorrem como as outras ofertas (opção C).
- Planejar, implementar e testar sem esperar aprovação do plano; entregar em commits
  separados e PR para `staging`.

## Como está hoje

O modo espelho (`src/promo/espelho.py`, lista `grupos_espelho` no `watchlist.json`) já faz o
repasse idêntico: lê os grupos a cada minuto, baixa a foto da mensagem, troca cada link de
loja pelo nosso (Amazon com a nossa tag, Mercado Livre pelo Link Builder) e enfileira com
`PRIORIDADE_ESPELHO` (2). Mensagem com qualquer link que não vira nosso não sai. Uma cópia pode
ir ao Geral com cota por hora (`geral_por_hora`), com prioridade 1, e essa cópia passa pela
regra do dia do Geral (`expirar_repetidos`: o mesmo produto uma vez por dia, salvo mais barato).

| Grupo | Modo hoje | Destino hoje |
|---|---|---|
| Radar do Bagg #2 | espelho | Esportes |
| MAENO PROMOS | espelho | Perfumes, mais 3 por hora no Geral |
| Beleza da Luh (fora da lista) | espelho | Mulheres, mais 3 por hora no Geral |
| Economizei, Promos Clube do Homem, Economi-Z, @oreidapromobr | grupo-fonte | texto do Gemini, roteado por tema |

O post do espelho no grupo temático não passa por regra de repetição nenhuma hoje.

Limites de entrega em produção: um envio a cada 100 s no total (36 por hora), Geral com 11 por
hora, temáticos com 15 minutos entre envios, salvo os destinos de espelho com `sem_intervalo`
(Perfumes e Mulheres). Post expira em 60 minutos na fila. Silêncio das 23:00 às 07:00.

## Medições de 22/12/2026 (somente leitura, últimas 24 horas)

| Grupo | Mensagens por hora | Com foto | Link que vira nosso | Outros links |
|---|---|---|---|---|
| Economizei | ~25 | 0% | 82% (ML) | link.nike.com.br |
| Promos Clube do Homem | ~17 | 0% | 100% (ML) | — |
| Economi-Z | ~12 | 0% | 35% (ML), mais 55% em `amzn.divulgador.link` | Shopee, tinyurl, tidd.ly |
| @oreidapromobr | ~7 | 100% | 80% (ML e Amazon) | Magalu, tidd.ly |
| MAENO PROMOS | ~5 | 100% | 100% (ML) | — |
| Radar do Bagg | ~4 | 100% | 84% (ML) | link.centauro.com.br |

- `amzn.divulgador.link` responde 302 direto para a página do produto na Amazon, com o ASIN no
  caminho (`/dp/`, `/gp/product/`). Testado em 4 de 27 links.
- Os grupos repetem a mesma oferta: o Economizei publicou "Kit 3 Regatas Básicas Slim" quatro
  vezes seguidas.
- Em Economizei a primeira linha é o nome do produto. Em Clube do Homem, Economi-Z e
  @oreidapromobr a primeira linha costuma ser uma chamada ("ESSE É CHANCE DE OURO") e o nome
  vem na segunda.
- O Beleza da Luh não publica há 276 horas. Fora do escopo; vale conferir se o número do bot
  ainda está no grupo.

## Objetivos

1. Economizei, Promos Clube do Homem, Economi-Z e @oreidapromobr saem de `grupos_fonte` e
   entram em `grupos_espelho`, num modo novo de destino por tema.
2. No modo por tema, cada mensagem vai a todo grupo temático nosso que a aceita, pelas mesmas
   regras de `GrupoDestino.aceita` (temas, `exclui`, `exige`). Também vai uma cópia ao Geral,
   dentro da cota por hora do grupo-fonte. Mensagem que nenhum temático aceita vai só ao Geral,
   dentro da mesma cota.
3. Regra das 2 horas, na hora de enfileirar todo post que nasce do espelho: o do grupo
   temático (inclusive Radar do Bagg, MAENO e Luh) e a cópia do Geral. Não enfileirar se o
   mesmo produto saiu ou espera na fila naquele grupo nas últimas 2 horas, venha de onde vier.
   O preço não entra. Mesmo produto é o mesmo `product_id` ou a mesma chave de título que
   `expirar_repetidos` já usa (`_chaves`: título limpo idêntico). `mesmo_produto` fica de fora:
   ele junta produtos da mesma linha ("Malbec" e "Malbec Gold", "Kit 3" e "Kit 5") e seguraria
   por 2 horas o segundo perfume de uma linha do MAENO.
3a. Post de espelho em grupo temático segue fora da regra do dia (`expirar_repetidos`), como
   hoje: lá vale a das 2 horas. A cópia do Geral passa pelas duas: as 2 horas ao enfileirar e a
   regra do dia de 29/11 antes de enviar.
3b. No mesmo grupo temático, o espelho de destino fixo (Radar do Bagg, MAENO, Luh) sai antes do
   repasse por tema. O repasse por tema respeita o intervalo do grupo: a isenção de intervalo
   em Perfumes e Mulheres continua só do MAENO e da Luh.
4. Economi-Z declara `amzn.divulgador.link` como encurtador, para os links da Amazon dele
   virarem nossos. O código existente para no primeiro redirecionamento para fora do
   encurtador, então a página da Amazon não é baixada.
5. O tema e a lista `exclude` olham só o título do produto, como `GrupoDestino.aceita` e
   `e_barrada` já fazem: o título vindo da conversão (página do Mercado Livre ou `og:title` do
   encurtador) e, sem ele, a linha da mensagem indicada por `titulo_na_linha` (padrão 1; 2 em
   Economi-Z e @oreidapromobr, cuja primeira linha é chamada). O resto do texto fica de fora:
   rodapé como "abra pelo celular" barraria a oferta, e cupom de marca roteia errado. É esse
   título que fica gravado no produto.
6. Link de loja já resolvido fica guardado por 24 horas, pelo endereço. A página `/social/` é o
   único caminho do Mercado Livre que ainda responde, e o mesmo link chega várias vezes.
7. Um ensaio somente leitura (`promo espelho-ensaio`): lê as mensagens recentes dos grupos e diz,
   para cada uma, para onde iria ou por que não sairia. Não grava no banco, não pede link novo
   ao painel e não baixa foto.
8. Nos grupos do modo por tema, mensagem cujo produto cai na lista `exclude` global não sai em
   grupo nenhum, com a mesma barra de hoje (`e_barrada`: título que também casa um tema do
   `priority` passa), testada no título do objetivo 5. Comida e bebida não são rebaixadas.
   Radar do Bagg, MAENO e Luh continuam sem essa lista.

## Fora do escopo

- Subir tetos de envio (36 por hora, 11 no Geral, 15 minutos nos temáticos).
- Mudar o destino fixo de Radar do Bagg, MAENO e Luh.
- Mexer nos outros grupos-fonte (xet das promoções, Radar do Homem, Achadinhos Pelando Vip).
- Lojas sem afiliado nosso (Nike, Centauro, Shopee, Magalu, tidd.ly, tinyurl): continuam fora.
- Ler a página da Amazon: o Operating Agreement proíbe coleta automatizada.
- Mudar o site (`web/`). Ele lê a tabela `posts` e passa a mostrar os repasses novos sem código
  novo.

## Não pode acontecer

- Sair link de afiliado de outra pessoa, ou convite de outro grupo, num post nosso.
- Um post do espelho entrar na fila de um grupo que recebeu, ou vai receber, o mesmo produto
  nas últimas 2 horas. A garantia é do espelho: post do pipeline (xet, Radar do Homem,
  Achadinhos Pelando Vip, Amazon) segue as regras que já tem, e um post mais barato dele logo
  depois de um repasse continua possível, como hoje.
- O mesmo produto duas vezes no Geral no mesmo dia, ao mesmo preço ou mais caro (regra de
  29/11, mantida).
- Martelar as páginas do Mercado Livre a ponto de perder o caminho `/social/`.
- Post duplicado porque o grupo continuou também em `grupos_fonte`.

## Abordagens consideradas

| Abordagem | Troca | Decisão |
|---|---|---|
| Estender o espelho com destino por tema | Reaproveita cópia, foto, troca de link, encurtador, leitura a cada minuto e cota no Geral; `espelho.py` ganha um modo | **Escolhida** (o dono deixou o como comigo) |
| Modo cópia dentro do grupo-fonte | Reaproveita o roteamento da rodada, mas lê a cada 20 a 40 minutos e continua filtrado por pontuação e teto da rodada | Descartada: contraria "só repassar" |
| Módulo novo de repasse | Começa limpo, mas duplica conversão de link, foto e encurtador | Descartada |

## Decisões minhas, para o dono conferir

- Cotas no Geral por hora: Economizei 3, Clube do Homem 3, Economi-Z 2, @oreidapromobr 2. Com
  MAENO (3) e Luh (3, parada), a soma passa das 11 vagas do Geral: o que não couber expira em
  60 minutos, e o Geral passa a ser quase todo repasse.
- No Geral continua a regra de 29/11 (uma vez por dia, salvo mais barato), pedida pelo dono, e
  a cópia também passa pelas 2 horas sem exceção de preço. Nos temáticos vale só a das 2 horas.
- Mesmo produto pela chave exata de título (`_chaves`), e não por `mesmo_produto`.
- A garantia das 2 horas é do espelho; o pipeline não muda.
- Mensagem que dois temáticos aceitam vai aos dois.
- Ritmo de entrega sem mudança: em Perfumes e Mulheres só o MAENO e a Luh saem sem intervalo;
  o repasse por tema espera os 15 minutos do grupo, em todo temático. Em Esportes o Radar do
  Bagg já ocupa quase as 4 vagas por hora e sai na frente, então pouco repasse por tema vai
  caber lá.
- Mensagem sem foto sai sem foto, igual à do grupo.
- `titulo_na_linha` por grupo, em vez de adivinhar qual linha é chamada.
- Tema e lista `exclude` olham só o título do produto, não o texto inteiro da mensagem.

## Deixado para quem constrói

- Nome do campo do modo por tema no `watchlist.json` (por exemplo `"destino": "tema"`).
- Onde mora a checagem das 2 horas (função em `db.py`, ao lado de `repetido_hoje`).
- Como a entrega distingue o espelho fixo do repasse por tema (ordem na fila e intervalo):
  um valor novo de prioridade ou uma marca no post. Precisa manter as checagens que hoje usam
  `prioridade >= PRIORIDADE_ESPELHO` (regra do dia e intervalo) coerentes com 3a e 3b.
- Onde mora o cache de links (memória do processo ou tabela `meta`).
- Texto dos logs. Mensagem descartada continua indo ao log uma vez, como hoje.

## Validação

- Testes de unidade: roteamento por tema (um, dois e nenhum temático), cota do Geral, regra das
  2 horas (mesmo grupo-fonte repetindo, dois grupos-fonte com o mesmo produto, produto que saiu
  pelo pipeline, produto que saiu há mais de 2 horas), encurtador `amzn.divulgador.link`,
  `titulo_na_linha`, cache de links e ensaio sem efeito colateral.
- Suíte inteira com `TZ=UTC`, numa cópia fora do repositório (o `load_dotenv()` lê o `.env`
  real de dentro do repositório).
- Ensaio na produção, somente leitura, antes do PR: quantas mensagens de cada grupo iriam a cada
  grupo nosso.
- Site: sem mudança de código; teste de regressão das páginas com posts de repasse, no Django
  local, com o agent-browser da Vercel.
- Depois do deploy (pelo dono, pela `main`): 24 horas olhando envios por grupo e hora,
  expirados, recusas das páginas do Mercado Livre e erros do Link Builder.

## Como desfazer

Voltar os quatro grupos para `grupos_fonte` no `watchlist.json`. O resto do código só age em
grupo configurado no modo novo, salvo a regra das 2 horas, que vale para todo espelho.
