# Deploy em VPS

Roteiro para tirar o bot da máquina local e deixá-lo rodando sozinho, postando
no grupo sem intervenção.

## O que vai subir

```
┌─ VPS (ou máquina em casa) ────────────────────────┐
│                                                    │
│  amazon_pay ──── SQLite em volume ────┐           │
│  (serve: API + loop de coleta)         │ leitura   │
│      │                                 │           │
│      └──▶ evolution ──▶ postgres       │           │
│           (Baileys)     (sessão)       │           │
│                                        ▼           │
│                          web (gunicorn, Django)   │
│                                  ▲                 │
│  Loopback só: API 8000, painel 8080.               │
└──────────────────────────────────│─────────────────┘
                     │             │ 80/443
                  grupo do      caddy (TLS)
                  WhatsApp         │
                                visitante
```

Cinco containers, tudo no `docker-compose.yml`. O `amazon_pay` roda o comando
`serve`: a API HTTP e o loop de coleta no mesmo processo — dois processos
escrevendo no mesmo SQLite dariam `database is locked`. O `web` serve a landing
lendo o **mesmo** `promos.db`, só que sem escrever nele.

**Só o Caddy publica porta na internet** (80 e 443), porque o site precisa ser
alcançável. A API e o painel da Evolution seguem presos em `127.0.0.1`, e você
chega neles por túnel SSH. Isso não é excesso de zelo: a `EVOLUTION_API_KEY` dá
controle total do WhatsApp pareado.

## Onde hospedar

Precisa de **2 GB de RAM no mínimo, 4 GB confortável** — a Evolution (Node) e
o Postgres são o peso; o bot em si é leve.

| Opção | RAM | Custo/mês | Nota |
|---|---|---|---|
| **Locaweb VPS 2 GB Linux** | 2 GB | **R$ 45 mensal** | Em uso. 2 vCPU, 60 GB SSD, datacenter BR. Exige o ajuste da seção "VPS de 2 GB" |
| Locaweb VPS 4 GB Linux | 4 GB | R$ 89,90 mensal | Sobe o compose sem ajuste nenhum |
| Oracle Always Free (São Paulo) | 12 GB (ARM) | R$ 0 | Ver ressalvas abaixo |
| Raspberry Pi 5 em casa | 4–8 GB | ~R$ 5 de luz | IP residencial brasileiro — menor risco de ban |
| Notebook velho em casa | — | ~R$ 15 de luz | Mesmo benefício de IP |
| Hostinger VPS BR | 4 GB | ~R$ 30–60 | |
| AWS Lightsail sa-east-1 | 2–4 GB | ~US$ 10–20 | |
| Vultr São Paulo | 2–4 GB | ~US$ 12–24 | |

Os planos da Locaweb têm dois preços: o de contrato de 24 meses (R$ 23,90 no
de 2 GB) e o mensal sem fidelidade (R$ 45). Os valores da tabela são os
mensais. O plano de **1 GB por R$ 30 não serve** para a configuração completa:
com Ubuntu, Docker e os cinco containers já espremidos ao mínimo a soma passa
de 1,1 GB, e o que sobra é swap em regime permanente — que na Evolution
significa websocket caindo e repareamento do chip.

Sobre a Oracle Always Free, três ressalvas que o preço de R$ 0 esconde:

- O cadastro **exige cartão de crédito** para verificação de identidade.
- A cota ARM de `sa-saopaulo-1` vive esgotada (`Out of host capacity`).
- **Instância ociosa é recuperada.** Se por 7 dias corridos a CPU no percentil
  95 ficar abaixo de 20%, a rede abaixo de 20% e a memória abaixo de 20%, a
  Oracle apaga a máquina. Este bot roda um loop a cada 2h: ele bate os três
  critérios com folga. Só o upgrade para Pay As You Go desliga a política — e
  aí o cartão passa a ser cobrável no que exceder a cota.

As imagens todas publicam `arm64` (`evoapicloud/evolution-api`,
`postgres:16-alpine`, `caddy:2-alpine`, `python:3.12-slim`), então a máquina
ARM não é impedimento técnico. O impedimento é a recuperação por ociosidade.

Prefira **região São Paulo** ou máquina em casa. A Evolution roda sobre
Baileys, e parear um chip brasileiro a partir de um IP de datacenter
estrangeiro é um sinal a mais para o antifraude da Meta.

## 1. Preparar o servidor

Distro: Ubuntu 24.04 LTS. Logo depois do primeiro SSH, o `vps-setup.sh` faz
Docker, swap, firewall e o ajuste de paginação de uma vez:

```bash
curl -fsSL https://raw.githubusercontent.com/leonardoopa/amazon_pay/main/scripts/vps-setup.sh -o vps-setup.sh
```

Leia antes de rodar — é `sudo` que ele usa:

```bash
less vps-setup.sh
```

```bash
bash vps-setup.sh
```

Ele é idempotente: rodar de novo não duplica swap nem regra de firewall.
**Reabra a sessão SSH depois** — o grupo `docker` só vale no login seguinte.

O que ele configura, e por quê:

- **Swap de 2 GB, `vm.swappiness=10`.** O swap aqui é rede de segurança, não
  regime: o pico do `docker compose build` (pip install mais collectstatic)
  passa de 400 MB, e sem swap esse pico mata um container em produção em vez
  de falhar o build. O `swappiness` baixo mantém o kernel na RAM enquanto
  houver — paginar a Evolution em regime derruba o websocket do WhatsApp.
- **Firewall: só 22, 80 e 443.** A API (8000) e o painel da Evolution (8080)
  ficam presos em `127.0.0.1` pelo compose e se alcançam por túnel SSH. Isso
  não é excesso de zelo: a `EVOLUTION_API_KEY` dá controle total do WhatsApp
  pareado. A 80 continua necessária mesmo com o site em HTTPS — é por ela que
  o Let's Encrypt confirma que o domínio é seu, e é dela que o Caddy
  redireciona para a 443.
- **`fail2ban` e endurecimento do SSH.** Importa em servidor que aceita senha:
  um IP público começa a receber tentativa de login em minutos, de listas que
  testam primeiro o padrão "nome + data + símbolo". O `fail2ban` bane o IP após
  5 tentativas, `PermitRootLogin no` obriga a acertar usuário além de senha, e
  `MaxAuthTries 3` corta a sessão cedo. `PasswordAuthentication` continua
  ligado — desligar tiraria o acesso de quem escolheu senha no painel.
- **`sqlite3`**, que o `scripts/backup.sh` prefere ao fallback em Python.

> Depois de rodar o script, **abra um segundo terminal e confirme o login antes
> de fechar o primeiro**. `PermitRootLogin no` passa a valer na hora: se você
> só tinha acesso como root e fechar a sessão, o caminho de volta é o console
> do painel da hospedagem.

> Em nuvem com firewall próprio na console (Oracle Security List / NSG, AWS
> Security Group), abra 80 e 443 lá também. Senão o Caddy nem consegue validar
> o domínio para emitir o certificado.

### VPS de 2 GB

Pule esta seção em máquina de 4 GB ou mais.

O `docker-compose.yml` foi dimensionado para 4 GB. Em 2 GB a soma dos cinco
containers encosta no teto, e quem morre é quem estiver alocando na hora — na
prática a Evolution, porque é a maior. Evolution morrendo é sessão do WhatsApp
caindo.

O `docker-compose.vps-2gb.yml` corta consumo onde dá (2 workers no gunicorn em
vez de 3, heap do Node em 448 MB, `shared_buffers` do Postgres em 48 MB) e põe
teto por container, para que um vazamento derrube um serviço só em vez da
máquina inteira.

Ligue como `docker-compose.override.yml`, que o Compose carrega sozinho — assim
um `docker compose up -d` distraído não perde o ajuste:

```bash
ln -s docker-compose.vps-2gb.yml docker-compose.override.yml
```

Symlink, e não cópia: um `git pull` que atualize o ajuste passa a valer sem
segundo passo. Confira que pegou:

```bash
docker compose config | grep -E 'mem_limit|workers'
```

Orçamento com 2048 MB: ~300 MB de Ubuntu e do daemon do Docker, 1600 MB de
teto somado (sem o assistente), ~150 MB de folga para page cache.

**Builde com os serviços parados.** Em 2 GB o pico do build concorre com os
containers em pé:

```bash
docker compose down && docker compose build && docker compose up -d
```

Para acompanhar o consumo real depois de estabilizar:

```bash
docker stats --no-stream
```

Se algum container aparecer com `MEM %` perto de 100, ou o `docker compose ps`
mostrar reinício repetido, o teto daquele serviço ficou curto — suba o
`mem_limit` dele no `docker-compose.vps-2gb.yml` e desça outro, mantendo a soma
em até 1600 MB.

## 2. Clonar e configurar

```bash
git clone https://github.com/leonardoopa/amazon_pay.git && cd amazon_pay
```

O `.env` não vem do git. Copie o seu da máquina local:

```bash
scp .env usuario@IP_DO_SERVIDOR:~/amazon_pay/.env
```

```bash
chmod 600 .env
```

No servidor, ajuste o bloco do bot no `.env`:

```ini
DELIVERY_BACKEND=evolution
EVOLUTION_BASE_URL=http://evolution:8080
API_SECRET=<gere com: openssl rand -hex 32>
```

O `EVOLUTION_BASE_URL` muda porque, dentro da rede do compose, o host é o nome
do serviço — não `localhost`.

E o bloco do site, que **precisa** ser ajustado antes de subir — o `web` se
recusa a iniciar sem chave e sem domínio, em vez de subir inseguro:

```ini
DJANGO_DEBUG=0
DJANGO_SECRET_KEY=<gere com: openssl rand -hex 32>
DJANGO_ALLOWED_HOSTS=ofertas.seudominio.com.br,127.0.0.1,localhost
DJANGO_CSRF_TRUSTED_ORIGINS=https://ofertas.seudominio.com.br
DJANGO_HTTPS=1
SITE_ADDRESS=ofertas.seudominio.com.br
```

**`127.0.0.1` e `localhost` no `ALLOWED_HOSTS` não são enfeite.** O healthcheck
do compose chama `http://127.0.0.1:8001/saude/` de dentro do container. Deixe só
o domínio ali e o Django responde **400 DisallowedHost** a cada minuto: o site
atende visitante normalmente, mas o container fica `unhealthy` para sempre, e o
`docker compose ps` passa a mentir sobre o estado do serviço. Os dois nomes só
são alcançáveis de dentro da máquina, então não ampliam superfície nenhuma.

Sem domínio ainda? Use `SITE_ADDRESS=:80`, `DJANGO_HTTPS=0` e
`DJANGO_ALLOWED_HOSTS=<IP do servidor>,127.0.0.1,localhost`. Serve para conferir
o site pelo IP, mas **não divulgue esse endereço**: sem TLS, o e-mail digitado
no formulário trafega em texto claro e o WhatsApp mostra aviso de link não
seguro.

**Outro app no mesmo servidor, por subdomínio.** O Caddy é o único dono de 80/443,
então um segundo app (hoje, o placar do TSE do repo `vote_count`) entra atrás dele
em vez de abrir porta própria. O `Caddyfile` tem um segundo bloco, endereçado por
`VOTOS_ADDRESS`, que repassa para `contador:8000`. Para ligar:

1. Crie o A record do subdomínio (ex.: `votos`) para o IP do servidor e confira
   com `dig +short A votos.seudominio.com.br`, antes de tudo.
2. Acrescente `VOTOS_ADDRESS=votos.seudominio.com.br` ao `.env`.
3. Suba o contador com o override dele (`compose.vps.yaml`, no repo `vote_count`),
   que o põe na rede `amazon_pay_default` para o Caddy achá-lo pelo nome.

Sem `VOTOS_ADDRESS` o bloco escuta em `:8099`, que o compose não publica. Se o
contador estiver fora do ar, só o subdomínio dele responde 502.

O HOF PRO (repo `hof_pro`) entra do mesmo jeito, num terceiro bloco endereçado por
`HOF_ADDRESS`, que repassa para `hof_web:80`:

1. Crie o A record `hof` para o IP do servidor e confira com
   `dig +short A hof.seudominio.com.br`, antes de tudo.
2. Suba o HOF PRO com o override dele (`docker-compose.vps.yml`, no repo `hof_pro`;
   o passo a passo está no `docs/DEPLOY.md` de lá).
3. Acrescente `HOF_ADDRESS=hof.seudominio.com.br` ao `.env` e rode `docker compose up -d caddy`.

Sem `HOF_ADDRESS` o bloco escuta em `:8098`, que o compose não publica. Esse bloco não
grava log de acesso: a busca de pacientes do HOF PRO leva o nome na URL.

## 3. Build e autorização do Mercado Livre

```bash
docker compose build
```

O ML só aceita `authorization_code`, então autorize uma vez. É interativo por
colagem e funciona direto no SSH:

```bash
docker compose run --rm amazon_pay ml-auth
```

O comando imprime uma URL. Abra no seu navegador, autorize, e copie a URL
inteira para onde o navegador te redirecionou — a página não carrega nada útil,
e tudo bem, o que importa está na barra de endereços. Cole no terminal. O
`refresh_token` mantém o acesso vivo daí em diante.

## 4. Parear o WhatsApp

> **Atenção antes de parear.** A Evolution roda sobre Baileys, que é cliente
> não oficial. Isso viola os Termos da Meta e o número pareado pode ser banido.
> Use um chip secundário, nunca o seu número pessoal — um ban leva junto o
> WhatsApp da sua vida, não só o do bot.

Suba só a Evolution e o banco dela:

```bash
docker compose up -d evolution postgres
```

O QR se renova a cada ~30s, então salvar num arquivo não funciona: o código
morre antes de você apontar a câmera. Use o painel da Evolution, que renova
sozinho na tela. Da **sua máquina**, abra o túnel:

```bash
ssh -L 8080:127.0.0.1:8080 usuario@IP_DO_SERVIDOR
```

Com o túnel aberto, acesse `http://localhost:8080/manager` no navegador. Server
URL é `http://localhost:8080`, API Key é o valor de `EVOLUTION_API_KEY`. Clique
na instância `ofertas` e conecte. No celular do chip secundário: Aparelhos
conectados → Conectar aparelho.

Pareado, pegue o JID do grupo:

```bash
docker compose run --rm amazon_pay wa-groups --search "nome do grupo"
```

Copie o valor (termina em `@g.us`) para `EVOLUTION_GROUP_JID` no `.env`.

## 5. Subir

```bash
docker compose up -d
```

```bash
docker compose logs -f
```

Sobem os cinco: bot, Evolution, Postgres, site e Caddy. Daqui em diante é
automático: o loop roda a cada `RUN_INTERVAL_SECONDS` (padrão 2h), e os posts
saem no grupo espaçados por `DRIP_INTERVAL_SECONDS` (padrão 150s, com jitter)
para não parecer rajada de robô. O site fica no ar em `SITE_ADDRESS` — detalhes
no passo 7.

### Os primeiros dias

A baseline precisa de `MIN_OBSERVATIONS` dias distintos (padrão 7) antes de
confiar na mediana. Nesse período vale rodar só a coleta:

```bash
docker compose run --rm amazon_pay daemon --collect-only
```

Enquanto a mediana não amadurece, o bot também repassa oferta da vitrine do
Mercado Livre para o grupo não ficar mudo. Nesse repasse o desconto é contra o
preço riscado da loja, não contra medição nossa — o post vai marcado
(`verified=0`), e o site trata os dois diferente: repasse nunca vira produto em
destaque, não entra na esteira, não conta na economia somada, e o card dele diz
**“preço da loja”** em vez de “média”. `promo stats` separa os dois em
`posts_sent` e `posts_sent_verified`.

**Post velho é descartado.** O texto de cada post carrega um preço com hora, e
o gotejamento pode segurá-lo na fila. Passando de `POST_MAX_AGE_MINUTES`
(padrão 60), ele sai como `expired` em vez de ir para o grupo — mandar um valor
que o link não confirma mais custa mais do que a oferta perdida. Se
`posts_expired` no `/stats` crescer, a coleta está produzindo mais rápido do
que a entrega drena: baixe `MAX_OFFERS_PER_RUN` ou `DRIP_INTERVAL_SECONDS`.

## 6. A API

Fica em `127.0.0.1:8000` no servidor. Para acessar de fora, túnel SSH:

```bash
ssh -L 8000:127.0.0.1:8000 usuario@IP_DO_SERVIDOR
```

| Endpoint | Auth | O quê |
|---|---|---|
| `GET /health` | aberto | Estado do banco, do worker e se a última rodada falhou |
| `GET /stats` | `X-API-Key` | Contagens do `promo stats` e o texto do último erro |
| `POST /run` | `X-API-Key` | Adianta uma rodada fora do intervalo |
| `GET /docs` | aberto | Swagger UI |

O `/health` é aberto de propósito — é ele que o healthcheck do compose
consulta, e não devolve segredo nenhum. Responde **503** quando o banco não
abre ou quando o worker deveria estar vivo e não está, então serve direto como
alvo de um monitor externo (UptimeRobot, Healthchecks.io).

Ele diz **se** a última rodada falhou (`last_run_failed`), não o quê. Texto de
exceção carrega URL interna, caminho de arquivo e às vezes o JID do grupo, e
num endpoint aberto isso é reconhecimento de graça. O texto sai no `/stats`,
que exige a chave, e no log do container.

```bash
curl -s localhost:8000/health
```

```bash
curl -s -H "X-API-Key: $API_SECRET" localhost:8000/stats
```

`/stats` e `/run` respondem **503** se `API_SECRET` estiver vazio. É falha
fechada de propósito: `/run` gasta cota do Gemini e dispara post no grupo.

## 7. O site (landing + vitrine)

O `docker compose up -d` do passo 5 já subiu `web` e `caddy`. O `web` roda da
mesma imagem do bot — só troca o comando — e migra o banco do site sozinho
antes de servir.

**Aponte o DNS antes de subir com domínio.** Um registro A do subdomínio para o
IP do servidor. O Let's Encrypt valida pelo próprio domínio, e tentativa
falhada conta no limite semanal dele:

```bash
dig +short ofertas.seudominio.com.br
```

Confira se subiu:

```bash
docker compose logs -f web caddy
```

```bash
curl -s https://ofertas.seudominio.com.br/saude/
```

O `/saude/` devolve os contadores e diz se o banco do bot está acessível — é o
alvo do healthcheck e serve para monitor externo.

### Cadastrar o grupo do WhatsApp

O site não inventa link de convite: sem grupo cadastrado, o botão principal
vira "avise-me quando abrir vaga". Um comando resolve:

```bash
docker compose exec web python web/manage.py cadastrar_grupo --nome "Comunidade do Desconto #1" --convite "https://chat.whatsapp.com/SEU_CODIGO"
```

O convite entra por argumento e vive só no banco. Ele **nunca** aparece no HTML
da página nem em arquivo do repositório: quem quiser o link passa pelo
`/entrar/`, que conta o clique antes de redirecionar — e assim raspador de
página não sai da home com o endereço do grupo. Por isso também não o cole em
template, em migração ou no `.env` versionado.

Rodar de novo com o mesmo `--nome` atualiza em vez de duplicar, que é como se
troca um convite revogado. `--capacidade` é o limite do WhatsApp (padrão 1024)
e `--membros` é quanto já entrou — é essa razão que desenha a barra de ocupação
e marca o grupo como lotado. Quando o primeiro lotar, cadastre o próximo com
`--ordem 1`.

O mesmo cadastro existe no admin, se preferir a tela:

```bash
docker compose exec web python web/manage.py createsuperuser
```

Preencha também o **JID** (sai do `promo wa-groups --search "nome do grupo"`,
termina em `@g.us`). Com ele, o número de membros deixa de ser digitado à mão:

```bash
docker compose exec web python web/manage.py sincronizar_grupos
```

No cron, de hora em hora:

```bash
(crontab -l 2>/dev/null; echo "0 * * * * cd ~/amazon_pay && docker compose exec -T web python web/manage.py sincronizar_grupos >> /dev/null 2>&1") | crontab -
```

Se a Evolution estiver desconectada, o comando avisa e **mantém o número
anterior** em vez de zerar — ocupação zerada anunciaria vaga em grupo cheio. A
coluna "membros atualizados em" no admin diz se a sincronização ainda está
viva.

### Grupos por assunto

O site mostra um cartão por grupo cadastrado, e a página de cada assunto
(`/ofertas/perfumes/`, por exemplo) leva ao grupo daquele assunto. Para isso cada
grupo precisa estar em `/admin/`, em **Grupos**, com o convite e a categoria
preenchida com o nome do assunto: `Mulheres`, `Esportes`, `Perfumes` ou `Casa`.
O JID também serve para reconhecer o assunto. Assunto sem grupo cadastrado leva
ao Geral.

### Quantas pessoas o site levou para o grupo

Os botões apontam para `/entrar/?de=<origem>`, que registra o clique e
redireciona para o convite. O convite **não aparece mais no HTML** — quem
quiser o link passa pela contagem, e raspador de página não sai da home com o
endereço do grupo.

No admin, em **Cliques**, o filtro por origem separa as chamadas: `topo`,
`cinema`, `hero`, `grupos` e `oferta`. É o número que responde se a página
converte, e qual parte dela converte.

Clique com todos os grupos lotados também é registrado: é demanda sem vaga, o
sinal de que está na hora de abrir o próximo grupo.

### Quantas pessoas o site levou para a loja

Os botões "Ver na loja" apontam para `/ir/<id>/`, que registra a saída e
redireciona para o nosso link de afiliado: o do post, ou o que o bot guardou, ou o
da Amazon montado com `AMAZON_PARTNER_TAG`. No admin, em **Saídas para a loja**, a
coluna "com afiliado" mostra quando nenhum dos três existia e a pessoa foi para o
anúncio sem o nosso código.

### Páginas do site

| Endereço | O que é |
| --- | --- |
| `/ofertas/` | Tudo que saiu nos últimos 7 dias, com busca, faixa de preço, loja e cupom |
| `/ofertas/<assunto>/` | A mesma lista, de um assunto só |
| `/preco/` | Consulta: a pessoa cola um link ou digita um nome e vê a curva |
| `/desafio/` | Cinco produtos por dia, três preços cada; os mesmos para todo mundo |
| `/agora.json` | As últimas ofertas, para o painel "ao vivo" da página inicial |

O desafio só usa produto com 7 dias ou mais de coleta e com foto. Sem cinco
desses, a página avisa e o bloco some da página inicial.

As fotos que os grupos anexam saem reduzidas em `/foto/<nome>`. A versão leve fica
em `data/fotos-site` e pode ser apagada: ela é refeita na visita seguinte.

### Ver o site no seu computador

```bash
sh scripts/site-local.sh
```

Abre em `http://localhost:8123`, com banco próprio (`data/site-local.db`) e sem
mexer no `.env`. Com `sh scripts/site-local.sh celular`, também abre no celular da
mesma rede.

### Dados de demonstração no site no ar

A vitrine que rola (`#prova`) mostra três produtos com filme feito à mão. Se a
coleta ainda não tem esses produtos, semeie **só o catálogo**:

```bash
docker compose exec web python web/manage.py semear_demo --so-catalogo
```

O modo cheio (`semear_demo` sem argumento) também cria grupos e posts marcados
como enviados — preço inventado no feed e nos contadores do site. Com
`DJANGO_DEBUG=0` o comando recusa fazer isso, e só passa com `--forcar`.

### Imagem do preview de link

É o que decide o clique quando alguém cola o link no WhatsApp. A ordem é:
arte própria em `web/vitrine/static/vitrine/img/social.jpg`, se existir; senão
a foto do produto em destaque; senão o pôster do vídeo. Para usar arte própria,
salve um **JPG 1200×630, abaixo de 300 KB** nesse caminho e rebuilde — acima
disso o WhatsApp desiste de baixar e mostra o link sem imagem.

Depois de qualquer troca de texto ou imagem de preview, o WhatsApp guarda o
que já baixou por horas. Para conferir o resultado na hora, use o depurador do
Facebook (`developers.facebook.com/tools/debug`) e peça "Scrape Again".

### Busca e rede de celular

`robots.txt` e `sitemap.xml` são servidos pelo Django, não por arquivo: eles
saem com o domínio de quem pediu, então funcionam em localhost, no IP e no
domínio final sem três versões. O `/entrar/` fica fora do índice — é
redirecionamento, e visita de robô ali viraria clique falso na contagem.

Os vídeos (12MB no topo, ~6MB por produto) **não são baixados** quando o
navegador informa economia de dados ligada ou rede 2G/3G: fica o pôster, e a
seção continua com a mesma altura e as mesmas legendas trocando com a rolagem.
A regra mora em `static/vitrine/js/rede.js`, num arquivo só, porque os dois
scripts que baixam filme precisam responder a mesma pergunta.

### Atualizar o site

```bash
docker compose up -d --build web
```

O `collectstatic` roda no build, com hash no nome de cada arquivo. Por isso
navegador nenhum serve CSS velho depois do deploy — e por isso o build é
obrigatório: `up -d` sozinho reaproveita a imagem antiga.

## 8. Backup

Três coisas insubstituíveis:

- `./data/promos.db` — o histórico de preço. Perdeu, volta a esperar 7 dias de
  observação antes de postar de novo.
- `./data/site.db` — grupos cadastrados e e-mails de quem pediu aviso de vaga.
  Grupo se recadastra em minutos; a lista de e-mails, não.
- Volumes `evolution_instances` e `evolution_postgres` — a sessão pareada.
  Perdeu, repareia o chip.

Os quatro alvos estão no script:

```bash
scripts/backup.sh
```

Ele usa `.backup` do SQLite, e não `cp`: com o bot escrevendo durante a cópia,
um `cp` pode gravar arquivo inconsistente — e backup que não abre só é
descoberto no dia em que ele é a única coisa que sobrou. Guarda em
`./backups/<data>`, empacota os volumes da Evolution e apaga o que tem mais de
14 dias (disco cheio derruba os containers todos de uma vez).

No cron, diário às 3h:

```bash
(crontab -l 2>/dev/null; echo "0 3 * * * cd ~/amazon_pay && scripts/backup.sh >> backups/backup.log 2>&1") | crontab -
```

**Mande para fora da máquina depois.** Backup no mesmo disco não protege do
caso mais comum, que é a VPS sumir.

## 9. Operação

### Proteger a `main`

Push em `main` publica em produção sozinho. Enquanto a branch estiver
desprotegida, qualquer pessoa com acesso de escrita ao repositório publica
sem revisão — inclusive por engano, com um `git push` no terminal errado.

O `.github/CODEOWNERS` diz **de quem** é a revisão. Ele não obriga revisão
nenhuma sozinho: quem obriga é a regra de proteção, que mora nas
configurações do repositório e não no código. Por isso este passo é manual e
não dá para versionar.

Em *Settings → Rules → Rulesets → New branch ruleset*:

| Campo | Valor |
|---|---|
| Ruleset Name | `main protegida` |
| Enforcement status | **Active** |
| Bypass list | *Actors → Roles → **Repository admin***, modo **Pull request** |
| Target branches | *Add target → Include default branch* |

Rules a marcar:

| Regra | Por quê |
|---|---|
| Restrict deletions | ninguém apaga a `main` |
| Block force pushes | ninguém reescreve o histórico de produção |
| Require a pull request before merging | fecha o push direto |
| ↳ Required approvals: **1** | |
| ↳ Require review from Code Owners | a aprovação tem que ser sua, e não de qualquer um |
| ↳ Dismiss stale pull request approvals | commit novo depois da aprovação apaga a aprovação |
| Require status checks to pass | |
| ↳ adicione o check **`testes`** | é o job do `testes.yml`, que já roda em `pull_request` |
| ↳ Require branches to be up to date | evita o merge verde que quebra por conflito semântico |

Deixe **desmarcadas** *Require linear history* (o merge de PR cria commit de
merge, e ela recusaria exatamente isso), *Require signed commits* e *Restrict
creations/updates*.

Sobre a bypass list, três escolhas que parecem detalhe e não são.

**Por que alguém precisa estar nela.** O GitHub não deixa ninguém aprovar o
próprio PR. Com a lista vazia e uma pessoa a mais no projeto, todo PR seu
passaria a depender da aprovação dela — o contrário do que se quer.

**Só há papéis para escolher, e isso muda onde mora a segurança.** Repositório
pessoal não oferece `Users` na bypass list — a opção existe só em organização.
Sobram `Repository admin`, `Maintain`, `Write` e deploy keys. Use
`Repository admin` **sozinho**: `Maintain` e `Write` na lista anulariam a
ruleset inteira, porque é esse o nível que a pessoa nova tem.

A consequência é que a isenção fica amarrada ao papel, e não à pessoa. Quem
garante que "Repository admin" quer dizer "só eu" é o nível de acesso da outra
pessoa em *Settings → Collaborators*: dê **Write**, nunca `Maintain` nem
`Admin`. Promover a pessoa depois a isenta da ruleset em silêncio, sem
ninguém tocar nesta tela — e é por isso que a promoção, aqui, é uma decisão de
segurança e não de conveniência.

**Modo `Pull request`, e não `Always allow`.** Com `Always allow` um
`git push origin main` publica direto em produção, sem PR e sem passar pelo
check `testes` — que é exatamente o buraco que a ruleset existe para tapar. No
modo `Pull request` você continua abrindo PR (a suíte roda e o resultado
aparece antes do merge), mas pode fazer o merge sem esperar aprovação de
ninguém. É a regra pedida com a rede de testes intacta.

O custo, mesmo assim: a proteção deixa de valer para você no que diz respeito
à revisão. Se a rede tiver que valer para os dois, esvazie a bypass list e
aceite que seus PRs também vão precisar do aval da outra pessoa.

Ordem importa: o `CODEOWNERS` precisa já estar na `main` quando a ruleset for
criada, senão *Require review from Code Owners* não tem de quem cobrar.

A `staging` fica desprotegida de propósito: é onde a pessoa nova precisa poder
empurrar sem cerimônia, e nada nela vai para produção sem passar pela `main`.

### Deploy automático

Todo push em `main` publica sozinho, pelo `.github/workflows/deploy.yml`. A
suíte de testes roda antes — o deploy só começa se ela passar — e no fim o
workflow confere se a API e o site voltaram respondendo, falhando vermelho se
não voltarem. Dá para publicar sem push pelo botão "Run workflow" na aba
Actions.

O código vai por `rsync` a partir do runner, não por `git pull` no servidor.
O repositório é privado, e um pull exigiria guardar credencial do GitHub na
VPS — credencial parada num servidor é a que ninguém lembra de rotacionar. O
`.env` e o `data/` ficam de fora do rsync, então segredo e histórico de preço
nunca são tocados, mesmo com `--delete` ligado.

Antes do primeiro deploy, quatro segredos em *Settings → Secrets and variables
→ Actions*:

| Segredo | Valor |
|---|---|
| `VPS_HOST` | IP do servidor |
| `VPS_USER` | usuário de deploy (o mesmo do passo 1) |
| `VPS_SSH_KEY` | chave **privada** de deploy, sem passphrase |
| `VPS_KNOWN_HOSTS` | saída de `ssh-keyscan -t ed25519 <IP>` |

Crie uma chave dedicada, e não reuse a sua pessoal — assim revogar o acesso do
CI é apagar uma linha, sem trocar a chave que você usa todo dia:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/amazon_pay_deploy -N "" -C "github-actions-deploy"
```

Sem passphrase é intencional aqui: o runner não tem como digitar uma. É por
isso que a chave é dedicada e o `authorized_keys` do servidor pode revogá-la
isoladamente.

```bash
ssh-copy-id -i ~/.ssh/amazon_pay_deploy.pub <usuario>@<IP>
```

```bash
pbcopy < ~/.ssh/amazon_pay_deploy
```

Cole em `VPS_SSH_KEY`. O `VPS_KNOWN_HOSTS` fixa o host: sem ele, o primeiro
deploy aceitaria qualquer servidor que respondesse naquele IP — e o que
trafega ali é acesso de shell à produção.

### Atualizar à mão

Continua valendo, para quando o CI estiver fora do ar ou você quiser publicar
de uma branch:

```bash
git pull && docker compose up -d --build
```

O `up -d --build` **reconstrói a imagem que o bot e o site compartilham**, então
os dois reiniciam juntos: um ajuste de CSS derruba a coleta por alguns
segundos. Sem consequência (o loop retoma no próximo intervalo e a fila é
persistente), mas evite fazer isso no meio de uma drenagem. Para tocar só o
site: `docker compose up -d --build web`.

**Migração do banco do bot é automática.** O `init_db` aplica as colunas novas
(`verified` entre elas) na subida, sem passo manual. Banco antigo herda
`verified=1` em tudo que já existia — não há como separar retroativamente, e
marcar tudo como repasse apagaria a prova real que existe.

**Rotação de log** já vem configurada no compose (10 MB × 3 arquivos por
serviço). Sem isso, rodando 24/7, o `json-file` do Docker encheria o disco em
alguns meses — e disco cheio derruba todos os containers de uma vez.

**O cookie do Mercado Livre expira.** O `ML_AFFILIATE_COOKIE` é sessão de
navegador e cai de tempos em tempos. Quando os links de afiliado pararem de ser
gerados, recapture no DevTools com o painel logado, atualize o `.env` e:

```bash
docker compose up -d
```

Enquanto isso, o bot volta ao fluxo manual do `promo link` em vez de quebrar.

Com o cookie recusado (`createLink recusou a sessao` no log), o Link Builder não
insiste: faz uma tentativa a cada `ML_BLOQUEIO_PAUSA_MINUTOS` (60) e avisa uma
vez por pausa. Cookie novo no `.env` não espera a pausa — outro cookie é outra
chave.

**Reboot.** O `restart: unless-stopped` no compose e o `systemctl enable docker`
do passo 1 fazem tudo voltar sozinho.

### Depois do deploy do repasse por tema

Economizei, Promos Clube do Homem, Economi-Z e @oreidapromobr deixaram de ser
grupos-fonte e passaram a `grupos_espelho` (`"destino": "tema"`). Logo depois do
deploy, rode o ensaio, que só lê (não grava no banco, não pede link novo ao
painel e não baixa foto):

```bash
docker compose exec amazon_pay python -m promo espelho-ensaio
```

Ele diz, para cada mensagem recente, para onde iria ou por que não sairia. Logo
após o deploy o bot já leu a última hora, então muitas aparecem como
`ja tratada pelo espelho` (`enfileirada`, `sem destino` ou `recusada`): essas não
são simuladas de novo. `--horas` muda a janela de leitura (padrão 3) e `--grupo`
olha um grupo só. São lidas no máximo as 50 mensagens mais recentes de cada grupo,
cerca de 2 horas no Economizei.

Nas 24 horas seguintes, olhe:

- **Envios por grupo e por hora.** O Geral passa a ser quase todo repasse (as
  cotas somam mais que as 11 vagas por hora dele), e em Esportes sobra pouca vaga
  para o repasse por tema, porque o Radar do Bagg sai na frente. Nada disso sobe
  os tetos de envio; o excesso expira.
- **Expirados.** `posts_expired` no `/stats` (ou `promo stats`) vai crescer com o
  que não coube na fila. Confira que o repasse de destino fixo (Radar do Bagg,
  MAENO, Luh) não está entre os que expiram. Os posts das últimas 2 horas,
  contados por grupo, origem, prioridade e situação:

  ```bash
  docker compose exec amazon_pay python -c "
  import sqlite3
  conn = sqlite3.connect('file:/app/data/promos.db?mode=ro', uri=True)
  sql = '''
      SELECT grupo_jid, origem, prioridade, status, COUNT(*)
      FROM posts
      WHERE created_at >= strftime('%Y-%m-%dT%H:%M:%S', 'now', '-2 hours')
      GROUP BY 1, 2, 3, 4
      ORDER BY 1, 2, 3, 4
  '''
  for linha in conn.execute(sql):
      print(linha)
  "
  ```

  O destino fixo é `prioridade` 2 com `origem` vazia, e nele não deve aparecer
  `expired` em quantidade. `origem` `tema` é o repasse por tema; `grupo_jid`
  vazio é o Geral.
- **Recusas de página do Mercado Livre.** O caminho `/social/` é o único que ainda
  responde, e cada link resolvido fica guardado por 24 horas só para não martelá-lo.
  Se as recusas (403 ou pedido de verificação) aparecerem no log, pare e avise,
  porque insistir perde o caminho.
- **Erros do Link Builder.** Link do Mercado Livre que não vira o nosso faz a
  mensagem não sair; um aumento de erros aqui pode ser o
  `ML_AFFILIATE_COOKIE` expirado (ver "O cookie do Mercado Livre expira").

Para desfazer, tire os quatro grupos de `grupos_espelho` no `watchlist.json`,
volte-os para `grupos_fonte` e faça o deploy de novo. Os valores de antes:

- Economizei: `"limite": 25`, sem `horas`.
- Promos Clube do Homem, Economi-Z e @oreidapromobr: `"limite": 10` e
  `"horas": 3`.
