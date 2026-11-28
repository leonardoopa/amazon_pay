# Imagens padronizadas dos produtos da coleta

Data: 28/11/2026. Aprovação: o dono respondeu as perguntas de design e delegou a
aprovação do documento e do plano.

## Intenção

As fotos que o bot manda ao grupo saem em formatos diferentes e, em boa parte,
com baixa resolução. O dono quer que as fotos da nossa coleta saiam em um formato
único e com boa qualidade.

## Medições (28/11/2026)

Base: cópia do banco de produção, 7 dias até 26/11, 2.767 posts enviados.

| Origem da foto | Posts | Tamanho medido na amostra | Versão maior disponível |
|---|---|---|---|
| Mercado Livre `-P.webp` | 890 | 94x250 a 250x220 | `-F.jpg`: 333x881 a 1200 de lado (5 de 5) |
| Mercado Livre `-F.jpg` e `2X-F` | 901 | 859 a 1200 de lado maior | já é a maior (3 de 3) |
| Amazon `images/P/<ASIN>.jpg` | 293 | até 500 px | `<ASIN>.01.MAIN._SCRM_.jpg`: 1200 e 2000 px (2 de 2) |
| Foto copiada de grupo (arquivo local) | 457 | não medida | fora do escopo |
| Pelando | 226 | 480 px de altura | nenhuma: a URL é assinada e recusa outro tamanho |

## Decisões do dono

- Formato único: quadrado de 1080x1080, fundo branco, produto inteiro e
  centralizado, sem texto e sem marca.
- Foto copiada de grupo: continua exatamente como está.
- Espelho do Radar do Bag: não muda.
- Foto da nossa coleta: tem de sair boa.

## Objetivos

- Toda foto da coleta (a que chega como URL `http`/`https`) sai como JPEG
  1080x1080, com o produto inteiro e centralizado.
- O bot pede à CDN a maior versão conhecida antes de tratar a foto.

## Fora do escopo

- Fotos em arquivo local (grupos-fonte e espelho).
- Cartões do assistente no privado e o site.
- Backend `cloud` da Meta (produção usa `evolution`).
- Gravar imagem tratada em disco.

## O que tornaria a mudança um fracasso

- Um post atrasar muito ou se perder por causa de imagem.
- O produto sair cortado.
- O container do bot morrer por falta de memória (o limite era 256 MiB).

## Abordagens consideradas

1. **Tratar no envio** (escolhida). Um único ponto, nada em disco, só trabalha em
   post que vai mesmo sair. Custa um download e alguns décimos de segundo por post.
2. **Tratar na coleta.** Gasta disco da VPS (84% em 19/11) e processa oferta que
   nunca sai.
3. **Só trocar a URL.** Mais barato, mas os formatos continuam diferentes.

A opção 1 usa a troca de URL da opção 3 como primeiro passo. A escolha do caminho
técnico foi do implementador.

## Desenho

### `src/promo/imagem_fontes.py`

`variantes_em_alta(url: str) -> list[str]`: endereços a tentar, do melhor para o
original. O original sempre está na lista.

- Host `mlstatic.com` ou subdomínio, caminho terminado em `-<LETRA>.<ext>` com
  nome iniciado por `D_`: primeiro a versão `-F.jpg`, depois o original. Se o
  original já é `-F.jpg`, só ele.
- Host `media-amazon.com` ou `ssl-images-amazon.com` (e subdomínios):
  - `/images/P/<ASIN>.jpg`: primeiro `<ASIN>.01.MAIN._SCRM_.jpg`, depois o original;
  - `/images/I/<id>.<modificador>.<ext>` com modificador entre `_`: primeiro sem o
    modificador, depois o original.
- Qualquer outro endereço: só o original.

### `src/promo/imagem.py`

`padronizar(bruto: bytes) -> bytes` (levanta `ValueError` quando não dá):

- aceita JPEG, PNG e WEBP; recusa GIF (o pixel 1x1 da Amazon) e o resto;
- recusa imagem com lado menor que 50 px, com mais de 16 milhões de pixels no
  cabeçalho ou com mais de 7 milhões a decodificar;
- JPEG acima de 7 milhões é decodificado já reduzido (alvo de 1500 px); depois de
  decodificar, o lado maior é limitado a 2000 px. Medido: um WEBP de 4000x4000
  custava 317 MiB de pico, e a redução antecipada borrava produto com borda grande;
- acima de 7 milhões, JPEG progressivo ou CMYK é recusado (até 169 MiB de pico);
- respeita a orientação EXIF; transparência vira branco;
- apara a borda quase branca (diferença de até 8 níveis); imagem toda branca é
  recusada;
- encaixa o produto em 1000x1000 (margem mínima de 40 px), ampliando no máximo
  2,5 vezes, com Lanczos; aplica nitidez leve quando ampliou mais de 1,2 vez;
- centraliza em tela branca 1080x1080 e grava JPEG qualidade 90.

`preparar_foto(url, baixar) -> bytes | None`: tenta cada variante, na ordem; a
primeira que baixa e padroniza vence. Se todas falham, devolve `None`. Nunca
levanta exceção. Passados 12 s da primeira tentativa, não começa outra variante.
`baixar` é `baixar_foto_do_cartao`, que já limita tamanho
(5 MB), prazo (10 s) e tipo.

### Entrega (`delivery/evolution.py`, `send_post`)

Quando a imagem é URL, a legenda cabe e `IMAGEM_PADRONIZADA` está ligada:
prepara a foto e envia os bytes. Se o preparo devolve `None`, ou se a Evolution
recusa o envio dos bytes, segue o caminho de hoje (URL, tentativas, bytes
originais, texto). Instância desconectada continua subindo como `NotConnected`.

Se o envio dos bytes fica sem resposta (`ReadTimeout`, `ReadError` ou
`RemoteProtocolError`), o erro sobe sem outra tentativa na mesma chamada. A fila
tenta de novo mais tarde, então a duplicata continua possível se a Evolution já
tinha aceitado o envio.

### Configuração e dependência

- `IMAGEM_PADRONIZADA`: ligada por padrão; `false`, `0` ou `no` desliga. Entra no
  `.env.sample`. O `.env` não precisa mudar.
- `Pillow` entra em `requirements.txt` e nas dependências do `pyproject.toml`.
- Memória: medir o pico do tratamento. Se passar de 40 MiB, subir o `mem_limit`
  do bot em `docker-compose.vps-2gb.yml` para 320m.

## Critérios de aceite

- Cada foto da amostra de URLs sai 1080x1080 JPEG, sem produto cortado, conferido
  visualmente.
- Post com foto local envia os mesmos bytes de antes.
- Com `IMAGEM_PADRONIZADA=false`, o envio é idêntico ao de hoje.
- Suítes do bot e do site passam.

## Riscos

- As formas `.01.MAIN._SCRM_` (Amazon) e `-F.jpg` (ML) não são contrato público. O
  endereço original continua como segunda tentativa.
- Foto do Pelando ampliada de 480 px fica menos nítida que as outras.
- Borda quase branca de produto muito claro pode perder alguns pixels; a margem de
  40 px é mantida.
