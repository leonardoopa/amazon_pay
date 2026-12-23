"""Gera link de afiliado do ML pelo mesmo endpoint que o Link Builder usa.

Isto NAO e API publica. E o backend do painel de afiliados, autenticado por
cookie de sessao do navegador -- o mesmo que o `promo link` substituia com
colagem manual. Nao ha alternativa oficial: o ML nao expoe API de afiliado, e
o link nao pode ser montado a mao (a URL final aponta pra /social/<nickname>
com um `ref` de ~150 bytes assinado pelo servidor; o ID do produto nem aparece
nela).

O que isso implica, e que o codigo assume:

- Quebra sem aviso. E pagina interna, versionada pelo time deles, nao contrato
  publico. Por isso todo erro aqui e nao-fatal: o pipeline volta a segurar a
  oferta e o `promo link` manual continua valendo.
- O cookie expira. Quando expirar, a unica saida e capturar de novo no
  navegador -- por isso a mensagem de erro diz exatamente como.
- O cookie e a conta inteira, nao so o painel. Ele mora no .env (gitignored) e
  nunca aparece em log: as mensagens daqui citam o nome da variavel, nunca o
  valor.
- Sessao recusada nao se insiste. Em 22/12/2026 o ML recusava o cookie desde
  05/12 e o bot repetia tres requisicoes por oferta, 2.268 avisos em 24 horas.
  A recusa fica anotada no processo, por cookie, e as chamadas esperam. Passada
  a pausa, uma so vai de sonda. Cookie recapturado e outro cookie: nao espera.
  Isto so espera. Nao ha proxy nem troca de agente para passar pela recusa.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass

import httpx

from ..config import ml_bloqueio_pausa_minutos

PAINEL = "https://www.mercadolivre.com.br/afiliados/linkbuilder"
ENDPOINT = (
    "https://www.mercadolivre.com.br/affiliate-program/api/v2/affiliates/createLink"
)

# O painel e uma pagina normal do site: sem User-Agent de navegador o ML
# devolve outra coisa (ou nada) e o token nao aparece.
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
)

# O x-csrf-token NAO e o cookie _csrf -- sao valores distintos, e o do header
# muda a cada carregamento da pagina. Entao ele tem que ser raspado na hora,
# nao guardado no .env.
CSRF_META = re.compile(r'name="csrf-token"\s+content="([^"]+)"')

# Os status em que o ML diz "esta sessao nao". Na pagina do painel o 429 conta
# tambem: pedir de novo so alonga a recusa.
RECUSA_DE_SESSAO = (401, 403)

log = logging.getLogger("promo")


class SessionExpired(RuntimeError):
    """O cookie do painel nao vale mais; so recapturando no navegador."""


class SessaoSuspensa(SessionExpired):
    """A chamada nao foi feita: o ML recusou este cookie e ele esta em pausa.

    Quem chama nao deve avisar no log: o erro ja foi registrado uma vez.
    """


# Do modulo e nao da instancia: `build_sources` cria fontes novas a cada rodada
# e o ciclo rapido roda em outra thread. A chave e o cookie (guardado so como
# hash), entao recapturar o cookie e voltar a pedir sao a mesma coisa.
_TRAVA_RECUSAS = threading.Lock()
_RECUSAS: dict[str, float] = {}  # hash do cookie -> quando foi recusado
_relogio = time.monotonic


def esquecer_recusas() -> None:
    """Estado de processo recem-iniciado."""
    with _TRAVA_RECUSAS:
        _RECUSAS.clear()


@dataclass(frozen=True)
class LinkResult:
    """Saida de uma chamada em lote.

    `recusados` nao e "falhou": e o ML dizendo que aquele anuncio esta fora do
    programa. Produto recusado nunca vai gerar link, entao quem chama precisa
    guardar isso e parar de pedir -- e a diferenca entre uma consulta por
    rodada pra sempre e nenhuma.
    """

    links: dict[str, str]  # url de origem -> short_url
    recusados: dict[str, str]  # url de origem -> motivo do ML


class LinkBuilder:
    def __init__(self, cookie: str, tag: str) -> None:
        self._tag = tag
        self._client = httpx.Client(
            timeout=30.0,
            follow_redirects=True,
            headers={"user-agent": USER_AGENT, "cookie": cookie},
        )
        self._csrf: str | None = None
        self._sessao_morta: str | None = None
        self._chave = hashlib.sha256(cookie.encode()).hexdigest()[:16]

    # ---------- sessao recusada ----------

    def _pedir(self) -> None:
        """Chamar antes de falar com o painel. Levanta `SessaoSuspensa` na pausa.

        Passada a pausa, quem chega primeiro leva a sonda: a pausa recomeca ja
        na saida, e enquanto a sonda esta no ar as outras chamadas esperam.
        """
        with _TRAVA_RECUSAS:
            desde = _RECUSAS.get(self._chave)
            if desde is None:
                return
            agora = _relogio()
            if agora < desde + ml_bloqueio_pausa_minutos() * 60:
                raise SessaoSuspensa(
                    "O Link Builder esta em pausa: o Mercado Livre recusou a sessao. "
                    "Recapture ML_AFFILIATE_COOKIE (veja o README)."
                )
            _RECUSAS[self._chave] = agora

    def _recusada(self, motivo: str) -> None:
        """O ML recusou este cookie: anota e avisa uma vez por pausa."""
        with _TRAVA_RECUSAS:
            _RECUSAS[self._chave] = _relogio()
        log.error(
            "Link Builder sem sessao: %s Novas tentativas a cada %g min, ate "
            "recapturar ML_AFFILIATE_COOKIE (veja o README).",
            motivo,
            ml_bloqueio_pausa_minutos(),
        )

    def _aceita(self) -> None:
        with _TRAVA_RECUSAS:
            voltou = _RECUSAS.pop(self._chave, None) is not None
        if voltou:
            log.info("Link Builder voltou a responder. Chamadas retomadas.")

    def _token(self, forcar: bool = False) -> str:
        # A sessao morta e lembrada: sem isso, uma rodada com 5 ofertas baixava
        # o painel de 770 KB cinco vezes pra falhar cinco vezes igual.
        if self._sessao_morta is not None and not forcar:
            raise SessionExpired(self._sessao_morta)

        """Raspa o csrf-token do painel, reaproveitando entre chamadas.

        Reaproveitar importa: sem cache seria uma pagina de 770 KB baixada pra
        cada link gerado. O `forcar` existe pro caso do token virar durante uma
        rodada longa -- ai a gente busca de novo em vez de falhar a oferta.
        """
        if self._csrf and not forcar:
            return self._csrf

        response = self._client.get(PAINEL, headers={"accept": "text/html"})
        if response.status_code >= 400:
            self._sessao_morta = (
                f"O painel de afiliados respondeu {response.status_code}. "
                "Recapture ML_AFFILIATE_COOKIE (veja o README)."
            )
            # So recusa de sessao pausa o cookie. Erro de servidor passa sozinho.
            if response.status_code in (*RECUSA_DE_SESSAO, 429):
                self._recusada(self._sessao_morta)
            raise SessionExpired(self._sessao_morta)

        achado = CSRF_META.search(response.text)
        if not achado:
            self._sessao_morta = (
                "Nao achei o csrf-token no painel de afiliados. O cookie de "
                "ML_AFFILIATE_COOKIE expirou (ou o ML mudou a pagina). "
                "Recapture no navegador -- veja o README."
            )
            # Deslogado o ML serve a pagina de login, que tambem e 200 -- entao
            # a ausencia do token e o sinal confiavel, nao o status.
            self._recusada(self._sessao_morta)
            raise SessionExpired(self._sessao_morta)

        self._sessao_morta = None
        self._csrf = achado.group(1)
        return self._csrf

    def create(self, urls: list[str]) -> "LinkResult":
        """Gera os links em lote.

        Em lote de proposito: o endpoint aceita varias URLs numa chamada, e o
        backfill do `link-all` passa por dezenas de produtos de uma vez.

        Chamar de novo pro mesmo produto e seguro -- o ML devolve o mesmo id,
        nao cria link duplicado.

        A resposta e 200 mesmo quando uma URL e recusada: o erro vem por item,
        em `message`/`error_code` no lugar do `short_url`. Separar os dois casos
        importa porque eles pedem tratamento oposto -- falha de rede merece nova
        tentativa na proxima rodada, "URL not allowed in affiliates program"
        (codigo 111) nao merece nenhuma, nunca.
        """
        if not urls:
            return LinkResult({}, {})

        self._pedir()
        response = self._post(urls)
        if response.status_code in RECUSA_DE_SESSAO:
            # Token velho e sessao morta dao o mesmo status. Tenta renovar o
            # token uma vez; se o cookie e que morreu, o _token avisa direito.
            self._token(forcar=True)
            response = self._post(urls)
            if response.status_code in RECUSA_DE_SESSAO:
                motivo = f"createLink recusou a sessao ({response.status_code})."
                self._recusada(motivo)
                raise SessionExpired(
                    f"{motivo} Recapture ML_AFFILIATE_COOKIE (veja o README)."
                )

        if response.status_code >= 400:
            raise RuntimeError(
                f"createLink recusou ({response.status_code}): {response.text[:200]}"
            )
        self._aceita()

        gerados: dict[str, str] = {}
        recusados: dict[str, str] = {}
        itens = response.json().get("urls", [])
        for item in itens:
            origem = item.get("origin_url")
            # O painel reescreve a URL no `origin_url` (tira o nome do produto,
            # poe filtro). Quem chama procura pela que pediu: com um pedido so,
            # a resposta so pode ser dele. Em lote nao ha como saber.
            if origem and len(urls) == 1 and len(itens) == 1:
                origem = urls[0]
            if not origem:
                continue
            curto = item.get("short_url")
            if curto:
                gerados[origem] = curto
            elif item.get("message") or item.get("error_code"):
                # Recusa de verdade: o ML disse o motivo.
                recusados[origem] = item.get("message") or f"erro {item['error_code']}"
            else:
                # Item ecoado sem short_url e sem motivo -- soluco do backend
                # deles. Tratar como recusa custaria 30 dias de bloqueio (e de
                # comissao) por uma falha que passa na proxima rodada.
                log.warning(
                    "Painel devolveu %s sem link e sem motivo; tentaremos depois.",
                    origem,
                )
        return LinkResult(gerados, recusados)

    def _post(self, urls: list[str]) -> httpx.Response:
        return self._client.post(
            ENDPOINT,
            json={"urls": urls, "tag": self._tag},
            headers={
                "content-type": "application/json",
                "accept": "application/json, text/plain, */*",
                "origin": "https://www.mercadolivre.com.br",
                # Sem o referer do painel o endpoint recusa: ele so espera
                # chamada vinda da propria pagina.
                "referer": PAINEL,
                "x-csrf-token": self._token(),
            },
        )
