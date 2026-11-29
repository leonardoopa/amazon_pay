# Espelhos do Maeno e da Beleza da Luh: convite e cópia no Geral

Data: 29/11/2026. Continua o commit `19b7f42` do branch `feat/espelho-maeno-perfumes`, que
espelha o Maeno no grupo Perfumes e a Beleza da Luh no grupo Mulheres.

## Intenção

O dono quer mais ofertas vindas desses dois grupos também no Geral, e quer o convite do
nosso grupo nos posts do Maeno. A coleta própria do Mercado Livre está bloqueada, então os
grupos são hoje a origem de quase tudo o que sai.

## Objetivos

1. Todo post espelhado do Maeno termina com o nosso convite. O resto continua como veio.
2. As ofertas do Maeno e da Luh também saem no Geral, como cópia idêntica à do grupo
   temático: mesma foto, mesmo texto, nosso link e nosso convite.
3. Cada um dos dois ocupa no máximo 3 vagas por hora no Geral.
4. A cópia no Geral respeita o teto de 11 por hora, o intervalo do Geral e a regra de não
   repetir o produto no mesmo dia, salvo se estiver mais barato.

## Fora do escopo

- Alterar o `.env`, o teto do Geral ou o intervalo entre envios.
- Reescrever o texto com o Gemini.
- Mudar o espelho do Radar do Bagg.

## Não pode acontecer

- O espelho tomar conta do Geral e tirar o espaço dos outros grupos-fonte.
- O mesmo produto duas vezes no Geral no mesmo dia, ao mesmo preço ou mais caro.
- Sair post com o link ou o convite deles.

## Abordagens consideradas

| Abordagem | Troca | Decisão |
| --- | --- | --- |
| Cópia com cota por grupo | Reaproveita o espelho; só parte das ofertas chega ao Geral | **Escolhida pelo dono** |
| Cópia de tudo | Exige subir o teto e acelerar o envio no `.env`; mais risco de bloqueio no WhatsApp | Recusada |
| Texto reescrito, como os outros grupos-fonte | Mais código para a leitura comum abrir o encurtador da Luh | Recusada |

## Desenho

Duas opções novas em cada item de `grupos_espelho`, no `watchlist.json`:

- `"convite": true`: o texto termina com o nosso convite (`GROUP_INVITE_URL`). Vale para o
  Maeno. Na Luh o convite dela já vira o nosso.
- `"geral_por_hora": 3`: quantas cópias desse grupo podem entrar no Geral em uma hora.
  Vale para o Maeno e a Luh.

A cópia do Geral entra na fila junto com a do grupo temático, com a prioridade de um
repasse comum (1), e não a do espelho (2). Por isso ela passa pelo teto, pelo intervalo e
pela regra de repetição que o Geral já tem, sem código novo de entrega.

A cota conta as cópias desse grupo criadas nos últimos 60 minutos que continuam na fila ou
já saíram. Cópia descartada por repetição ou por envelhecer devolve a vaga.

## Decisões minhas, para o dono conferir

- Quando chegam mais ofertas do que a cota, entram as primeiras, na ordem em que o grupo
  postou.
- Aviso de cupom, que não é um produto, não ocupa vaga no Geral. Continua saindo no grupo
  temático.
- Os tetos de envio ficam como estão. Para o Geral mandar mais, o dono sobe
  `MAX_DO_GERAL_POR_HORA` no `.env` da VPS.

## Ajustes da revisão

- Os espelhos sem intervalo (Maeno e Luh) não passam na frente dos outros grupos: saem por
  tempo de espera, nas vagas que sobram. Sem isso o Geral e os demais quase não sairiam.
- O preço do post é o que vem depois de "por"; valor de cupom e parcela não contam.
- O nome do produto da Luh vem da página do encurtador dela, e a foto só vale se for do
  próprio encurtador, por https.

## Efeitos esperados (estimativa)

- Até 6 das 11 vagas por hora do Geral passam a ser do Maeno e da Luh.
- Perfumes recebe cerca de 5 posts por hora e Mulheres cerca de 13, como no commit
  anterior.
