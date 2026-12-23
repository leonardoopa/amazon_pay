"""CLI: python -m promo <comando>"""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from collections import Counter

from .config import (
    MercadoLivreConfig,
    MissingConfig,
    api_host,
    api_port,
    api_secret,
    run_interval_seconds,
)
from .db import connect, init_db, stats
from .pipeline import (
    build_sources,
    collect,
    flush_pending,
    load_categories,
    load_watchlist,
    run,
)
from .sources.mercadolivre import run_auth_flow


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(message)s",
        datefmt="%H:%M:%S",
    )


def cmd_init(_: argparse.Namespace) -> int:
    init_db()
    print("Banco criado.")
    return 0


def cmd_ml_auth(_: argparse.Namespace) -> int:
    init_db()
    run_auth_flow(MercadoLivreConfig.load())
    return 0


def cmd_ml_probe(_: argparse.Namespace) -> int:
    """Diz quais endpoints do ML respondem NESTA conta, agora.

    O ML foi fechando a API publica endpoint por endpoint e sem anunciar, entao
    a doc nao serve de referencia. Antes de mudar a coleta, meça.
    """
    from .sources.mercadolivre import probe

    init_db()
    resultados = probe(MercadoLivreConfig.load())

    for rotulo, status, resumo in resultados:
        marca = "ok  " if status == 200 else ("--  " if status == 0 else "FALHA")
        codigo = str(status) if status else "---"
        print(f"{marca} {codigo:>4}  {rotulo}")
        print(f"            {resumo}")

    funcionando = sum(1 for _, status, _ in resultados if status == 200)
    print(f"\n{funcionando} de {len(resultados)} endpoints respondendo.")
    return 0 if funcionando else 1


def cmd_collect(_: argparse.Namespace) -> int:
    """So coleta e grava historico -- util nos primeiros dias, sem postar nada."""
    init_db()
    from .db import record_offer

    offers = collect(build_sources(), load_watchlist(), categories=load_categories())
    with connect() as conn:
        for offer in offers:
            record_offer(conn, offer)
    print(f"{len(offers)} observacoes de preco gravadas.")
    return 0


def cmd_ml_categories(_: argparse.Namespace) -> int:
    """Lista as categorias raiz do site, com os IDs pro watchlist.json."""
    from .sources.mercadolivre import MercadoLivre

    init_db()
    for category_id, nome in MercadoLivre(MercadoLivreConfig.load()).categories():
        print(f"{category_id:<10} {nome}")
    print("\nAcompanhe os mais vendidos colocando em watchlist.json:")
    print('  "categories": [{"id": "MLB1051", "name": "Celulares", "max_price": 3000}]')
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    init_db()
    picked = run(dry_run=args.dry_run)
    print(f"\n{len(picked)} ofertas selecionadas.")
    return 0


def cmd_seed(args: argparse.Namespace) -> int:
    """Popula o banco com historico sintetico, sem depender da API do ML."""
    from . import fixtures

    init_db()
    with connect() as conn:
        if args.clear:
            removed = fixtures.clear(conn)
            print(f"{removed} produtos de demo removidos.")
            return 0
        created = fixtures.seed(conn, days=args.days)
    print(f"{created} produtos SINTETICOS com {args.days} dias de historico.")
    print("Os anuncios nao existem no ML e os links nao abrem -- servem so pra")
    print("exercitar scoring, texto e entrega. Rode `demo` pra ver os textos.")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Gera os posts a partir dos dados de demo, sem coletar e sem enviar.

    Existe pra calibrar o tom do texto enquanto a conta do Mercado Livre nao
    e liberada -- exercita scoring + Gemini de ponta a ponta.
    """
    from . import fixtures
    from .config import Rules
    from .copywriter import Copywriter, fallback_copy
    from .scoring import score

    init_db()
    rules = Rules.load()

    with connect() as conn:
        scored = [
            s for s in (score(conn, o, rules) for o in fixtures.current_offers()) if s
        ]

    print("=" * 48)
    print("DADOS SINTETICOS -- os produtos nao existem e os links nao abrem.")
    print("Avalie o tom do texto e o calculo do desconto, nao os links.")
    print("=" * 48)

    if not scored:
        print("Nada pontuou. Rode `seed` primeiro.")
        return 1

    from .db import affiliate_link

    copywriter = None if args.no_ai else Copywriter()
    drafts: list[tuple] = []
    for item in scored:
        # Mostra o link real quando ja existe: um preview com a URL crua
        # esconde exatamente o passo que falta pra oferta render comissao.
        with connect() as conn:
            link = affiliate_link(conn, item.offer.product_id)
        sem_link = link is None
        link = link or item.offer.url
        if copywriter is None:
            text = fallback_copy(item, link)
        else:
            try:
                text = copywriter.write(item, link)
            except Exception as exc:  # noqa: BLE001
                print(f"[Gemini falhou: {exc}]")
                text = fallback_copy(item, link)
        print("\n" + "-" * 48)
        aviso = "  SEM LINK DE AFILIADO -- nao renderia comissao" if sem_link else ""
        print(
            f"[{item.discount_pct:.0f}% abaixo da media de R$ {item.baseline:.2f}]{aviso}"
        )
        print(text)
        drafts.append((item, text))

    print(f"\n{len(scored)} posts gerados.")

    if not args.send:
        return 0

    # O caminho de entrega e o unico que os testes nao cobrem de verdade:
    # depende da Meta aceitar o token, o numero e a URL da imagem. Mandar 1
    # post real valida isso hoje, sem esperar a baseline amadurecer.
    from .config import delivery_backend
    from .delivery import NotConnected, WindowClosed, build_delivery

    item, text = drafts[0]
    delivery = build_delivery()
    destino = getattr(delivery.config, "group_jid", None) or getattr(
        delivery.config, "to", "?"
    )
    print(f"\nEnviando 1 post de demo via {delivery_backend()} para {destino}...")
    try:
        delivery.send_post(text, item.offer.image_url)
    except WindowClosed:
        print(
            "Janela de 24h fechada. Mande qualquer mensagem para o numero do bot "
            "no WhatsApp e rode de novo.",
            file=sys.stderr,
        )
        return 1
    except NotConnected as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Enviado. Confira se a imagem veio junto do texto, numa mensagem so.")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    """Loop infinito sem HTTP: roda, dorme, repete.

    Prefiro isso a cron dentro da imagem -- um processo so, logs no stdout e
    SIGTERM do `docker stop` encerra na hora em vez de esperar o sleep.

    O container padrao hoje sobe pelo `serve`, que roda este mesmo loop e ainda
    responde /health. Este comando fica pra quem nao quer porta aberta.
    """
    from .worker import loop, start_drenagem, start_espelho, start_fonte_rapida

    init_db()
    interval = args.interval or run_interval_seconds()
    stop = threading.Event()

    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    log = logging.getLogger("promo")
    log.info(
        "Daemon iniciado (intervalo de %ds). Modo: %s",
        interval,
        "coleta apenas" if args.collect_only else "pipeline completo",
    )

    tarefa = (lambda: cmd_collect(args)) if args.collect_only else run
    if not args.collect_only:
        start_drenagem(stop)
        start_fonte_rapida(stop)
        start_espelho(stop)
    codigo = loop(stop, interval, tarefa)

    log.info("Daemon encerrado.")
    return codigo


def cmd_serve(args: argparse.Namespace) -> int:
    """Sobe a API (health check + /run) com o loop de coleta na mesma thread pool.

    E o comando do container. O uvicorn trata SIGTERM e o lifespan da API para
    o loop, entao `docker stop` continua encerrando na hora.
    """
    try:
        import uvicorn
    except ModuleNotFoundError:
        print(
            "uvicorn nao instalado. Rode: pip install -e '.[api]'",
            file=sys.stderr,
        )
        return 2

    host = args.host or api_host()
    port = args.port or api_port()

    if not api_secret():
        print(
            "Aviso: API_SECRET vazio -- /run e /stats vao responder 503. "
            "Defina no .env pra habilitar.",
            file=sys.stderr,
        )

    uvicorn.run("promo.api:app", host=host, port=port, log_config=None)
    return 0


def cmd_assistente(args: argparse.Namespace) -> int:
    """Sobe o assistente de busca: webhook da Evolution, fila e indexador.

    Servico proprio, e nao dentro do `serve`: o bot usava 220 de 256 MiB em
    18/11/2026, e o indice vetorial ali arriscaria derrubar o envio do grupo.
    """
    import uvicorn

    from .assistente.servico import montar
    from .config import assistente_numeros, assistente_port, assistente_webhook_token

    if not assistente_webhook_token():
        print(
            "Aviso: ASSISTENTE_WEBHOOK_TOKEN vazio -- o webhook recusa tudo.",
            file=sys.stderr,
        )
    if not assistente_numeros():
        print(
            "Aviso: ASSISTENTE_NUMEROS vazio -- ninguem recebe resposta (beta).",
            file=sys.stderr,
        )
    init_db()
    # Sem access log: o caminho do webhook carrega o token, e cada mensagem do
    # chip (inclusive de grupo) viraria uma linha com ele no log do container.
    uvicorn.run(
        montar(), host=args.host or "0.0.0.0", port=args.port or assistente_port(),
        log_config=None, access_log=False,
    )  # fmt: skip
    return 0


def cmd_assistente_indexar(_: argparse.Namespace) -> int:
    """Atualiza o indice de busca do assistente uma vez e mostra o resumo."""
    from .assistente.busca import Busca
    from .assistente.indice import Embeddings
    from .assistente.servico import indexar, pausa_fixa

    init_db()
    embeddings = Embeddings()
    # No ritmo do plano gratuito do Gemini: a primeira carga leva horas.
    resumo = indexar(Busca(embeddings=embeddings), embeddings, esperar=pausa_fixa())
    for chave, valor in resumo.items():
        print(f"{chave}: {valor}")
    return 0


def cmd_wa_webhook(args: argparse.Namespace) -> int:
    """Mostra, liga ou desliga o webhook da Evolution que alimenta o assistente."""
    import json

    from .config import EvolutionConfig
    from .delivery.evolution import Evolution

    evolution = Evolution(EvolutionConfig.load())
    if args.url:
        resposta = evolution.configurar_webhook(args.url, ligado=not args.desligar)
        print(json.dumps(resposta, ensure_ascii=False, indent=2))
        return 0
    if args.desligar:
        print("Para desligar, passe tambem a --url atual.", file=sys.stderr)
        return 2
    print(json.dumps(evolution.webhook_atual(), ensure_ascii=False, indent=2))
    return 0


def cmd_flush(_: argparse.Namespace) -> int:
    init_db()
    flush_pending()
    return 0


def cmd_test_whatsapp(_: argparse.Namespace) -> int:
    from .delivery import NotConnected, WindowClosed, build_delivery

    texto = "Teste do bot de ofertas. Se chegou, ta funcionando."
    try:
        build_delivery().send_post(texto)
        print("Mensagem enviada.")
    except WindowClosed:
        print(
            "Janela de 24h fechada. Mande qualquer mensagem para o numero do bot "
            "no WhatsApp e rode de novo."
        )
        return 1
    except NotConnected as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


def cmd_wa_connect(args: argparse.Namespace) -> int:
    """Cria a instancia e emite o codigo pra parear o numero do bot.

    Parear e um passo humano e presencial: o codigo expira em menos de um
    minuto. Nao da pra automatizar, e nem deveria -- e o unico momento em que
    voce confirma qual numero vai assinar os posts.
    """
    # group_jid so e conhecido DEPOIS de parear (sai do wa-groups), entao o
    # .load() completo falharia justamente em quem ainda nao pareou.
    evolution = _evolution_sem_grupo()

    print(evolution.create_instance().get("status", "instancia criada"))
    estado = evolution.state()
    if estado == "open":
        print("Numero ja pareado. Rode `promo wa-groups` pra pegar o JID do grupo.")
        return 0

    numero = (args.number or "").lstrip("+").replace(" ", "").replace("-", "")
    dados = evolution.connect(numero or None)

    # `pairingCode` so vem preenchido em algumas versoes/fluxos -- na 2.3.7 ele
    # volta null mesmo passando o numero. Nao caia pro campo `code`: ele e o
    # conteudo do QR, uma string de 200+ chars que ninguem digita.
    if dados.get("pairingCode"):
        print(f"\nNo WhatsApp do numero +{numero}:")
        print("  Aparelhos conectados > Conectar aparelho > Conectar com numero")
        print(f"\n  CODIGO: {dados['pairingCode']}\n")
        print("Expira em menos de um minuto. Se perder, rode de novo.")
        return 0

    # Salvar o QR num PNG parece obvio e NAO funciona: a Evolution rotaciona o
    # QR a cada ~30s e cada novo invalida o anterior. Entre gerar o arquivo,
    # abrir a imagem e apontar a camera, o codigo ja morreu -- e o WhatsApp
    # responde "nao foi possivel conectar", que parece erro de celular.
    # O painel da propria Evolution renova o QR na tela; use ele.
    painel = f"{_evolution_sem_grupo().config.base_url.rstrip('/')}/manager"
    print(f"\nAbra o painel: {painel}")
    print("  1. Server URL: a mesma acima, sem /manager")
    print("  2. API Key: o valor de EVOLUTION_API_KEY do seu .env")
    print(
        f"  3. Clique na instancia '{_evolution_sem_grupo().config.instance}' e conecte"
    )
    print("\nNo celular: Aparelhos conectados > Conectar aparelho.")
    print("O QR do painel se renova sozinho, entao da pra tentar quantas vezes quiser.")
    print("\nPareado? Rode `promo wa-groups --search <nome do grupo>`.")
    return 0


def cmd_wa_logout(_: argparse.Namespace) -> int:
    """Desconecta o numero pareado, sem apagar a instancia.

    Existe pro momento de trocar o numero de teste pelo chip dedicado: desloga,
    e o proximo `wa-connect` pareia outro numero na mesma instancia.
    """
    evolution = _evolution_sem_grupo()
    if evolution.state() != "open":
        print("Nenhum numero conectado.")
        return 0

    evolution.logout()
    print("Numero desconectado. O aparelho tambem some de 'Aparelhos conectados'.")
    print("Pra parear outro: `promo wa-connect`, e atualize EVOLUTION_GROUP_JID.")
    return 0


def _evolution_sem_grupo():
    """Evolution antes de existir grupo configurado (usado no pareamento)."""
    from .config import EvolutionConfig, _get, _optional
    from .delivery import Evolution

    return Evolution(
        EvolutionConfig(
            base_url=_optional("EVOLUTION_BASE_URL", "http://localhost:8080"),
            api_key=_get("EVOLUTION_API_KEY"),
            instance=_optional("EVOLUTION_INSTANCE", "ofertas"),
            group_jid="",
        )
    )


def cmd_wa_groups(args: argparse.Namespace) -> int:
    """Acha o JID do grupo de ofertas pra colar no .env.

    O `--search` nao e conveniencia: quando o numero pareado e pessoal, a
    listagem crua joga no terminal (e no log) o nome de todo grupo privado de
    que a pessoa participa. Filtrar por nome mostra so o que interessa.
    """
    grupos = _evolution_sem_grupo().groups()
    if not grupos:
        print("Nenhum grupo. O numero pareado precisa ser membro do grupo de ofertas.")
        return 1

    total = len(grupos)
    if args.search:
        alvo = args.search.lower()
        grupos = [g for g in grupos if alvo in (g.get("subject") or "").lower()]
        if not grupos:
            print(f"Nenhum dos {total} grupos casa com '{args.search}'.")
            print("Confira o nome exato, ou rode sem --search pra ver todos.")
            return 1

    for grupo in grupos:
        membros = grupo.get("size", "?")
        print(f"{grupo.get('subject', 'sem nome')}  ({membros} membros)")
        print(f"  {grupo.get('id')}\n")

    if args.search:
        print(f"({len(grupos)} de {total} grupos; os outros nao foram exibidos)")
    print("Cole o ID do grupo certo em EVOLUTION_GROUP_JID no .env.")
    return 0


def cmd_espelho_ensaio(args: argparse.Namespace) -> int:
    """Mostra onde cada mensagem recente dos grupos espelhados iria, sem gravar.

    Le as mensagens pela Evolution e roda o caminho do espelho sobre uma copia
    do banco. Serve para conferir um grupo-fonte novo ou uma regra nova antes de
    ligar de verdade. Mensagem que o espelho ja tratou aparece como tal, sem ser
    simulada.
    """
    from .espelho import ensaiar

    linhas = ensaiar(args.horas, args.grupo)
    if not linhas:
        print(f"Nenhuma mensagem nas ultimas {args.horas:g} h.")
        return 0

    por_grupo: dict[str, list] = {}
    for linha in linhas:
        por_grupo.setdefault(linha.grupo, []).append(linha)
        if linha.destinos:
            saida = ", ".join(linha.destinos)
            if linha.motivo:
                saida += f"  ({linha.motivo})"
        else:
            saida = f"fora: {linha.motivo}"
        print(
            f"{linha.quando:%H:%M}  {linha.grupo:<22.22} {linha.titulo:<35.35} "
            f"-> {saida}"
        )

    print()
    for nome, do_grupo in por_grupo.items():
        com_destino = [linha for linha in do_grupo if linha.destinos]
        por_destino = Counter(d for linha in com_destino for d in linha.destinos)
        detalhe = ", ".join(f"{d} {n}" for d, n in por_destino.most_common())
        total = len(do_grupo)
        print(
            f"{nome}: {total} {'mensagem' if total == 1 else 'mensagens'}, "
            f"{len(com_destino)} com destino"
            + (f" ({detalhe})" if detalhe else "")
            + f", {total - len(com_destino)} fora"
        )
    return 0


def cmd_stats(_: argparse.Namespace) -> int:
    init_db()
    with connect() as conn:
        s = stats(conn)

    print(f"Produtos monitorados : {s['products']}")
    print(f"Pontos de preco      : {s['price_points']}")
    print(f"Com baseline pronta  : {s['with_baseline']}  (>= 7 dias de historico)")
    print(f"Posts enviados       : {s['posts_sent']}")
    print(f"Posts na fila        : {s['posts_pending']}")
    print(f"Posts com falha      : {s['posts_failed']}")
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    """Guarda um link de afiliado gerado a mao no Link Builder do ML."""
    from .db import save_affiliate_link

    init_db()
    if not args.url.startswith("https://"):
        print("O link precisa comecar com https://", file=sys.stderr)
        return 2

    with connect() as conn:
        # Aceita tanto o ID do anuncio ("MLB123") quanto o interno
        # ("mercadolivre:MLB123"), porque e o primeiro que voce copia do
        # `pending-links` e da URL do produto.
        if ":" in args.product_id:
            rows = conn.execute(
                "SELECT id FROM products WHERE id = ?", (args.product_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id FROM products WHERE external_id = ?", (args.product_id,)
            ).fetchall()

        if not rows:
            print(
                f"Anuncio {args.product_id} nao esta no banco. Rode `collect` primeiro.",
                file=sys.stderr,
            )
            return 2
        if len(rows) > 1:
            nomes = ", ".join(row["id"] for row in rows)
            print(
                f"ID ambiguo entre fontes ({nomes}). Passe o ID completo.",
                file=sys.stderr,
            )
            return 2

        product_id = rows[0]["id"]
        save_affiliate_link(conn, product_id, args.url)

    print(f"Link salvo para {product_id}.")
    return 0


def cmd_cupons(args: argparse.Namespace) -> int:
    """Mostra os cupons vigentes e em que produto cada um cairia."""
    from .config import MercadoLivreConfig
    from .pipeline import cupom_para, cupons_vigentes, load_coupons
    from .sources.ml_cupons import SessionExpired, buscar

    if args.atualizar:
        try:
            lidos = buscar(MercadoLivreConfig.load().affiliate_cookie)
        except SessionExpired as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"{len(lidos)} cupom(ns) publicavel(is) no painel do ML:\n")
        for c in lidos:
            print(f"  {c.code}  {c.titulo}")
            print(
                f"      {c.desconto:g}{'%' if c.tipo == 'PERCENT' else ' BRL'} | "
                f"minimo R$ {c.minimo:g} | teto R$ {c.teto:g} | ate {c.ate} | "
                f"{len(c.categorias)} categoria(s)"
            )
        if not lidos:
            print("  (nenhum com codigo digitavel agora -- o resto do painel e")
            print("   cupom de ativacao, que nao da para publicar)")

    cupons = cupons_vigentes()
    do_watchlist = len(load_coupons())
    print(
        f"\nEm uso agora: {len(cupons)} "
        f"({len(cupons) - do_watchlist} do painel, {do_watchlist} do watchlist.json)"
    )

    if args.testar:
        init_db()
        with connect() as conn:
            produtos = conn.execute(
                "SELECT id, title, category FROM products "
                "WHERE source = 'mercadolivre' ORDER BY last_seen_at DESC LIMIT ?",
                (args.testar,),
            ).fetchall()

        from .models import Offer

        print(f"\nComo cairia nos {len(produtos)} produtos mais recentes:")
        acertos = 0
        for row in produtos:
            fingida = Offer(
                source="mercadolivre",
                external_id=row["id"].split(":")[-1],
                title=row["title"],
                price=999.0,  # acima de qualquer minimo, para isolar a categoria
                url="",
                category=row["category"],
            )
            codigo = cupom_para(fingida, cupons)
            if codigo:
                acertos += 1
                print(
                    f"  {codigo:<16} {row['category'] or '(sem categoria)':<12} "
                    f"{row['title'][:46]}"
                )
        print(f"\n{acertos} de {len(produtos)} receberiam cupom.")
        sem_categoria = sum(1 for r in produtos if not r["category"])
        if sem_categoria:
            print(
                f"{sem_categoria} sem `category` no banco -- esses nunca recebem "
                "cupom de categoria, por seguranca."
            )
    return 0


def cmd_amazon_add(args: argparse.Namespace) -> int:
    """Enfileira uma oferta da Amazon escolhida a mao.

    Existe porque a Creators API ainda nao liberou -- ela pede vendas
    qualificadas na conta Associates -- e raspar a Amazon nao e alternativa: o
    Operating Agreement proibe "data mining, robots, or similar data gathering
    and extraction tools" e exige que preco exibido venha da API. O risco de
    raspar cairia sobre a mesma conta que precisa sobreviver ate liberar.

    Entao a escolha e o preco sao de uma pessoa, e o resto e automatico: link
    com a tag, imagem por ASIN, texto pelo copywriter e a fila de sempre, com o
    mesmo gotejamento. Poucos posts por semana bastam para as vendas que
    liberam a API -- e quando liberar, `sources/amazon.py` ja esta pronto e
    nada disto vira lixo.

    O post sai `verified=False`: o "de" e o que a loja anuncia, nao a nossa
    mediana. Mesma marcacao do repasse da vitrine do ML.
    """
    from .manual import (
        OfertaInvalida,
        enfileirar,
        escrever_texto,
        preparar_oferta_amazon,
    )

    try:
        scored = preparar_oferta_amazon(
            produto=args.produto,
            titulo=args.titulo,
            preco=args.preco,
            de=args.de,
            tag=args.tag,
            imagem=args.imagem,
            sem_imagem=args.sem_imagem,
        )
    except OfertaInvalida as exc:
        print(str(exc), file=sys.stderr)
        return 2

    offer = scored.offer
    texto = escrever_texto(scored, usar_ia=not args.sem_ia)

    if args.dry_run:
        print(texto)
        print()
        print(
            f"(dry-run: nada foi enfileirado. Imagem: {offer.image_url or 'nenhuma'})"
        )
        return 0

    post_id = enfileirar(scored, texto)

    print(
        f"Post {post_id} na fila: {offer.external_id} a R$ {offer.price:.2f} "
        f"(-{scored.discount_pct:.0f}%)"
    )
    print(f"Link: {offer.url}")
    print("Sai no proximo gotejamento, ou rode `promo flush` para drenar agora.")
    return 0


def cmd_ml_add(args: argparse.Namespace) -> int:
    """Enfileira uma oferta do Mercado Livre escolhida a mao.

    Para a promocao que a coleta nao enxerga: o preco do catalogo responde 403 e
    as paginas publicas pedem verificacao de conta ao servidor (27/11/2026).
    Quem le o preco e uma pessoa; link, texto e fila sao os de sempre.
    """
    from .manual import (
        OfertaInvalida,
        enfileirar_ml,
        escrever_texto,
        preparar_oferta_ml,
    )
    from .pipeline import load_grupos

    try:
        scored = preparar_oferta_ml(
            url=args.url,
            titulo=args.titulo,
            preco=args.preco,
            de=args.de,
            imagem=args.imagem,
        )
        grupos = [g for g in load_grupos() if g.aceita(scored.offer)]
        if args.grupo:
            pedidos = [nome.lower() for nome in args.grupo]
            grupos = [g for g in grupos if any(n in g.nome.lower() for n in pedidos)]
        if not grupos:
            raise OfertaInvalida("Nenhum grupo aceita este titulo.")

        link = args.link
        if not link and not args.dry_run:
            link = _link_do_painel(scored.offer)
            if not link:
                raise OfertaInvalida(
                    "O painel de afiliados nao devolveu link. Gere o link pelo "
                    "app do Mercado Livre e passe em --link."
                )

        if not scored.offer.image_url:
            print("Aviso: sem --imagem o post sai so com texto.", file=sys.stderr)
        texto = escrever_texto(scored, usar_ia=not args.sem_ia, link=link)

        if args.dry_run:
            print(texto)
            print()
            nomes = ", ".join(g.nome for g in grupos)
            print(f"(dry-run: nada foi enfileirado. Grupos: {nomes})")
            return 0

        ids = enfileirar_ml(scored, texto, link, grupos)
    except OfertaInvalida as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"{len(ids)} post(s) na fila: {', '.join(g.nome for g in grupos)}")
    print(f"Link: {link}")
    print("Sai no proximo gotejamento.")
    return 0


def _link_do_painel(offer) -> str | None:
    """Grava o produto e pede o link ao painel de afiliados."""
    from .db import record_offer
    from .sources.mercadolivre import MercadoLivre

    init_db()
    with connect() as conn:
        record_offer(conn, offer)
    return MercadoLivre(MercadoLivreConfig.load()).affiliate_url(offer)


def cmd_link_all(args: argparse.Namespace) -> int:
    """Gera de uma vez os links que faltam, pelo painel de afiliados.

    Em lote porque o endpoint aceita varias URLs por chamada -- gerar um a um
    seria uma requisicao (e um risco de rate limit) por produto.
    """
    from .db import mark_affiliate_blocked, products_missing_link, save_affiliate_link
    from .sources.ml_linkbuilder import LinkBuilder, SessionExpired

    init_db()
    config = MercadoLivreConfig.load()
    if not (config.affiliate_cookie and config.affiliate_tag):
        print(
            "ML_AFFILIATE_COOKIE / ML_AFFILIATE_TAG nao configurados -- a geracao "
            "automatica esta desligada. Veja o README, ou siga com `promo link`.",
            file=sys.stderr,
        )
        return 2

    with connect() as conn:
        faltando = products_missing_link(conn, args.limit)

    # So Mercado Livre: o link da Amazon e a URL do produto com a partner tag,
    # montada pela propria fonte, e nao passa por painel nenhum.
    faltando = [row for row in faltando if row["id"].startswith("mercadolivre:")]
    if not faltando:
        print("Todo produto rastreado do ML ja tem link.")
        return 0

    builder = LinkBuilder(config.affiliate_cookie, config.affiliate_tag)
    try:
        resultado = builder.create([row["url"] for row in faltando])
    except SessionExpired as exc:
        print(exc, file=sys.stderr)
        return 1

    salvos, recusados = 0, []
    with connect() as conn:
        for row in faltando:
            link = resultado.links.get(row["url"])
            if link:
                save_affiliate_link(conn, row["id"], link)
                salvos += 1
                continue
            motivo = resultado.recusados.get(row["url"])
            if motivo:
                # Anotado pra nao voltar a pedir: inelegivel nao muda de ideia
                # entre uma rodada e outra.
                mark_affiliate_blocked(conn, row["id"], motivo)
                recusados.append((row["external_id"], row["title"][:40], motivo))

    print(f"{salvos} link(s) gerados e salvos.")

    if recusados:
        # Silenciar isso faria o backfill parecer completo. E o motivo importa:
        # "URL not allowed" e regra do programa, nao erro seu.
        print(f"\n{len(recusados)} fora do programa de afiliados:")
        for external_id, titulo, motivo in recusados:
            print(f"  {external_id}  {titulo}")
            print(f"    {motivo}")

    restante = len(faltando) - salvos - len(recusados)
    if restante:
        print(f"\n{restante} produto(s) sem resposta do painel -- tente de novo.")
    return 0


def cmd_pending_links(args: argparse.Namespace) -> int:
    """Lista produtos rastreados que ainda nao tem link de afiliado.

    O ML so emite link pelo Link Builder (desktop), entao esse e o passo
    manual do fluxo: gere os links dos que estao mais perto de virar post.
    """
    from .db import products_missing_link

    init_db()
    with connect() as conn:
        rows = products_missing_link(conn, args.limit)

    if not rows:
        print("Todo produto rastreado ja tem link.")
        return 0

    print(f"{len(rows)} produto(s) sem link de afiliado (mais historico primeiro):\n")
    for row in rows:
        print(f"{row['dias']:>3} dias  {row['external_id']}  {row['title'][:50]}")
        print(f"           {row['url']}\n")
    print("Gere em mercadolivre.com.br/afiliados/linkbuilder e salve com:")
    print("  promo link <ID> <link>")
    return 0


COMMANDS = {
    "init": (cmd_init, "Cria o banco SQLite"),
    "ml-auth": (cmd_ml_auth, "Autoriza o app no Mercado Livre (abre o navegador)"),
    "ml-probe": (cmd_ml_probe, "Testa quais endpoints do ML ainda respondem"),
    "ml-categories": (cmd_ml_categories, "Lista as categorias do site e seus IDs"),
    "collect": (cmd_collect, "So coleta precos, sem postar (use nos primeiros dias)"),
    "run": (cmd_run, "Coleta, filtra, escreve e envia no WhatsApp"),
    "seed": (cmd_seed, "Cria historico sintetico pra testar sem a API do ML"),
    "demo": (cmd_demo, "Gera os posts a partir do historico sintetico"),
    "daemon": (cmd_daemon, "Roda em loop, sem HTTP"),
    "serve": (cmd_serve, "Sobe a API (health check + /run) com o loop junto"),
    "flush": (cmd_flush, "Reenvia os posts que ficaram na fila"),
    "link": (cmd_link, "Salva o link de afiliado de um produto (manual)"),
    "cupons": (cmd_cupons, "Lista os cupons vigentes do ML e onde eles caem"),
    "amazon-add": (
        cmd_amazon_add,
        "Enfileira uma oferta da Amazon escolhida a mao (sem a API)",
    ),
    "ml-add": (
        cmd_ml_add,
        "Enfileira uma oferta do Mercado Livre escolhida a mao",
    ),
    "link-all": (cmd_link_all, "Gera pelo painel os links que faltam, em lote"),
    "pending-links": (cmd_pending_links, "Lista produtos sem link de afiliado"),
    "wa-connect": (cmd_wa_connect, "Pareia o chip secundario na Evolution (QR)"),
    "wa-groups": (cmd_wa_groups, "Acha o JID do grupo (use --search)"),
    "wa-logout": (cmd_wa_logout, "Desconecta o numero pareado da Evolution"),
    "test-whatsapp": (
        cmd_test_whatsapp,
        "Manda uma mensagem de teste pelo backend ativo",
    ),
    "espelho-ensaio": (
        cmd_espelho_ensaio,
        "Mostra onde iria cada mensagem recente dos grupos espelhados (nao grava; "
        "ate 50 por grupo; a ja tratada aparece como tal)",
    ),
    "stats": (cmd_stats, "Mostra o estado do banco"),
    "assistente": (
        cmd_assistente,
        "Sobe o assistente de busca no WhatsApp (webhook, fila e indice)",
    ),
    "assistente-indexar": (
        cmd_assistente_indexar,
        "Atualiza o indice de busca do assistente uma vez",
    ),
    "wa-webhook": (
        cmd_wa_webhook,
        "Mostra ou configura o webhook da Evolution para o assistente",
    ),
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="promo", description=__doc__)
    parser.add_argument("-v", "--verbose", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Aceita `-v` antes e depois do subcomando: `promo collect -v` e a ordem
    # que a mao escreve sozinha. O SUPPRESS e essencial -- sem ele o default
    # do subparser sobrescreveria com False um `-v` dado la na frente.
    verboso = argparse.ArgumentParser(add_help=False)
    verboso.add_argument(
        "-v", "--verbose", action="store_true", default=argparse.SUPPRESS
    )

    for name, (_, help_text) in COMMANDS.items():
        sub = subparsers.add_parser(name, help=help_text, parents=[verboso])
        if name == "run":
            sub.add_argument(
                "--dry-run",
                action="store_true",
                help="Imprime os textos no terminal em vez de enviar",
            )
        if name == "seed":
            sub.add_argument("--days", type=int, default=60, help="Dias de historico")
            sub.add_argument(
                "--clear", action="store_true", help="Remove os dados de demo"
            )
        if name == "demo":
            sub.add_argument(
                "--no-ai",
                action="store_true",
                help="Usa o texto padrao em vez de chamar o Gemini",
            )
            sub.add_argument(
                "--send",
                action="store_true",
                help="Envia 1 post de demo no WhatsApp pra validar a entrega",
            )
        if name == "link":
            sub.add_argument("product_id", help="ID do anuncio, ex.: MLB3953571145")
            sub.add_argument("url", help="Link gerado no Link Builder do ML")
        if name == "cupons":
            sub.add_argument(
                "--atualizar",
                action="store_true",
                help="Rele o painel do ML agora, em vez de usar o cache de 6h",
            )
            sub.add_argument(
                "--testar",
                type=int,
                metavar="N",
                help="Mostra em quais dos N produtos mais recentes o cupom cairia",
            )
        if name == "ml-add":
            sub.add_argument("url", help="Endereco da pagina do produto (com MLB)")
            sub.add_argument("--titulo", required=True, help="Titulo do produto")
            sub.add_argument(
                "--preco", type=float, required=True, help="Preco de agora, em reais"
            )
            sub.add_argument(
                "--de",
                type=float,
                required=True,
                help="Preco anunciado antes do desconto, em reais",
            )
            sub.add_argument(
                "--link",
                default=None,
                help="Link de afiliado (padrao: gerado pelo painel)",
            )
            sub.add_argument("--imagem", default=None, help="URL da imagem")
            sub.add_argument(
                "--grupo",
                action="append",
                help="Limita a estes grupos (parte do nome; pode repetir)",
            )
            sub.add_argument(
                "--sem-ia",
                action="store_true",
                help="Usa o texto padrao em vez de chamar o Gemini",
            )
            sub.add_argument(
                "--dry-run",
                action="store_true",
                help="Mostra o texto e os grupos sem enfileirar",
            )
        if name == "amazon-add":
            sub.add_argument(
                "produto", help="URL do produto na Amazon, ou o ASIN (ex.: B07DVJC66X)"
            )
            sub.add_argument("--titulo", required=True, help="Titulo do produto")
            sub.add_argument(
                "--preco", type=float, required=True, help="Preco de agora, em reais"
            )
            sub.add_argument(
                "--de",
                type=float,
                required=True,
                help="Preco anunciado antes do desconto, em reais",
            )
            sub.add_argument(
                "--tag",
                default=None,
                help="Tag de associado (padrao: AMAZON_PARTNER_TAG)",
            )
            sub.add_argument(
                "--imagem", default=None, help="URL da imagem (padrao: a do ASIN)"
            )
            sub.add_argument(
                "--sem-imagem",
                action="store_true",
                help="Manda so texto, sem foto",
            )
            sub.add_argument(
                "--sem-ia",
                action="store_true",
                help="Usa o texto padrao em vez de chamar o Gemini",
            )
            sub.add_argument(
                "--dry-run",
                action="store_true",
                help="Mostra o texto e nao enfileira nada",
            )
        if name == "wa-groups":
            sub.add_argument(
                "--search",
                default=None,
                help="Mostra so os grupos cujo nome contem este texto",
            )
        if name == "espelho-ensaio":
            sub.add_argument(
                "--horas",
                type=float,
                default=3.0,
                help="Quantas horas para tras olhar (padrao: 3)",
            )
            sub.add_argument(
                "--grupo",
                default="",
                help="So os grupos-fonte cujo nome contem este texto",
            )
        if name == "wa-connect":
            sub.add_argument(
                "--number",
                help="Numero do bot em E.164 sem '+' (ex.: 5581996257747)",
            )
        if name in ("pending-links", "link-all"):
            sub.add_argument(
                "--limit", type=int, default=20, help="Quantos produtos processar"
            )
        if name == "daemon":
            sub.add_argument(
                "--interval",
                type=int,
                default=None,
                help="Segundos entre rodadas (padrao: RUN_INTERVAL_SECONDS)",
            )
            sub.add_argument(
                "--collect-only",
                action="store_true",
                help="So coleta preco, nao posta -- use nos primeiros 7-10 dias",
            )
        if name == "serve":
            sub.add_argument(
                "--host", default=None, help="Interface (padrao: API_HOST)"
            )
            sub.add_argument(
                "--port", type=int, default=None, help="Porta (padrao: API_PORT)"
            )
        if name == "assistente":
            sub.add_argument("--host", default=None, help="Interface (padrao: 0.0.0.0)")
            sub.add_argument(
                "--port", type=int, default=None, help="Porta (padrao: ASSISTENTE_PORT)"
            )
        if name == "wa-webhook":
            sub.add_argument(
                "--url",
                default=None,
                help="Endereco do assistente, ex.: http://assistente:8002/webhook/<token>",
            )
            sub.add_argument(
                "--desligar", action="store_true", help="Desliga o webhook (com --url)"
            )

    args = parser.parse_args(argv)
    _setup_logging(args.verbose)

    handler, _ = COMMANDS[args.command]
    try:
        return handler(args)
    except MissingConfig as exc:
        print(f"Configuracao faltando: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
