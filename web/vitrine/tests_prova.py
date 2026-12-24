"""O site não pode apresentar repasse da loja como medição nossa.

O bot manda dois tipos de oferta para o grupo: a que ele mediu contra a
mediana de 60 dias (`verified=1`) e o repasse da vitrine do Mercado Livre,
onde o desconto é contra o preço que a própria loja riscou (`verified=0`). O
segundo existe para o grupo não ficar mudo nos primeiros dias.

A distinção vivia só na memória do pipeline e morria no INSERT. O site, sem
ela, chamava o "de/por" da loja de "média", somava isso na economia e podia
pôr um repasse no lugar de maior destaque da página — a mesma prática que a
landing acusa a loja de ter.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from . import views
from .banco_de_teste import ComBancoDoBot
from .models import Post


class EconomiaTests(TestCase):
    def test_repasse_nao_soma_economia(self):
        """A baseline do repasse é o número que a loja escolheu. Somar isso
        como economia é repetir a conta da loja com a nossa assinatura."""
        post = SimpleNamespace(baseline=150.0, price=100.0, verified=False)
        self.assertEqual(Post.economia.fget(post), 0.0)

    def test_oferta_medida_soma_a_diferenca(self):
        post = SimpleNamespace(baseline=150.0, price=100.0, verified=True)
        self.assertEqual(Post.economia.fget(post), 50.0)


class DestaqueTests(ComBancoDoBot):
    """O produto do topo e a vitrine que rola são os dois lugares onde a
    página afirma medição com mais ênfase: número grande e curva ao lado."""

    CAIU = [100.0] * 7 + [80.0]

    def _provas(self):
        return [f["external_id"] for f in views._provas(views._itens(), 4)]

    def test_oferta_sem_historico_nunca_vira_destaque(self):
        """O "de/por" da loja produz percentual maior justamente porque o preço
        riscado é escolhido por ela."""
        self.post(self.produto("MLB9"), preco=30, antes=100)
        self.post(self.produto("MLB1", precos=self.CAIU), preco=80, antes=100)

        self.assertEqual(self._provas(), ["MLB1"])

    def test_o_numero_do_destaque_e_o_nosso_e_nao_o_da_loja(self):
        self.post(self.produto(precos=self.CAIU), preco=80, antes=400)

        self.assertEqual(views._provas(views._itens(), 4)[0]["queda"], 20)

    def test_preco_acima_do_normal_nao_e_prova(self):
        self.post(self.produto(precos=self.CAIU), preco=120, antes=400)

        self.assertEqual(self._provas(), [])

    def test_queda_de_ontem_vem_antes_da_queda_de_um_por_cento(self):
        self.post(self.produto("MLB1", precos=self.CAIU), preco=99, antes=100)
        velha = self.produto("MLB2", precos=self.CAIU)
        self.post(velha, preco=80, antes=100, minutos=60 * 30)

        self.assertEqual(self._provas(), ["MLB2", "MLB1"])


class ContadoresTests(TestCase):
    databases = {"default", "promos"}

    def setUp(self):
        # Os contadores são guardados em cache por um minuto. Sem limpar, o
        # teste leria o número que outro teste deixou lá.
        cache.clear()

    def test_contadores_de_oferta_usam_so_o_medido(self):
        """Os rótulos na tela dizem "aprovadas no filtro" e "abaixo da
        mediana". Repasse não passou por filtro nosso."""
        medidos = mock.Mock()
        medidos.count.return_value = 3
        # A economia sai de um SUM no banco, não de objetos carregados aqui.
        medidos.filter.return_value.aggregate.return_value = {"total": 110.0}
        gerente = mock.Mock()
        gerente.medidos.return_value = medidos

        # Os outros dois contadores precisam devolver número de verdade: o
        # resultado vai para o cache, e cache guarda o valor por pickle — um
        # Mock ali estoura na serialização, não na asserção.
        catalogo = mock.Mock()
        catalogo.objects.exclude.return_value.count.return_value = 7
        historico = mock.Mock()
        historico.objects.using.return_value.exclude.return_value.count.return_value = 9

        with (
            mock.patch.object(views, "Post", SimpleNamespace(objects=gerente)),
            mock.patch.object(views, "Produto", catalogo),
            mock.patch.object(views, "HistoricoPreco", historico),
        ):
            numeros = views._numeros()

        self.assertEqual(numeros["ofertas_enviadas"], 3)
        self.assertEqual(numeros["economia_total"], 110.0)
        gerente.publicados.assert_not_called()


class RotuloDoCardTests(ComBancoDoBot):
    """Mesmo layout com rótulo diferente. O card não pode dizer "média" em
    cima de um número que a loja escolheu."""

    def _home(self, medida: int, quantas=1):
        for n in range(quantas):
            self.post(self.produto(f"MLB{n}"), medida=medida)
        return self.client.get(reverse("vitrine:home"))

    def test_oferta_medida_diz_media(self):
        resposta = self._home(medida=1)
        self.assertContains(resposta, "média <s>")
        self.assertNotContains(resposta, "preço da loja")

    def test_repasse_diz_preco_da_loja(self):
        resposta = self._home(medida=0)
        self.assertContains(resposta, "preço da loja <s>")
        self.assertNotContains(resposta, "média <s>")

    def test_esteira_nao_leva_repasse(self):
        """A pílula passa rápido e não tem espaço para a ressalva."""
        self.assertNotContains(self._home(medida=0, quantas=8), 'class="pilula"')

    def test_esteira_leva_oferta_medida(self):
        self.assertContains(self._home(medida=1, quantas=8), 'class="pilula"')


class PaginaDaOfertaTests(ComBancoDoBot):
    def _pagina(self, medida: int):
        self.post(self.produto(precos=[150.0, 120.0, 100.0]), medida=medida)
        return self.client.get(reverse("vitrine:oferta", args=["MLB1"]))

    def test_medida_afirma_mediana(self):
        resposta = self._pagina(medida=1)
        self.assertContains(resposta, "R$ 100,00")
        self.assertNotContains(resposta, "preço da loja")
        self.assertNotContains(resposta, "que a loja anuncia")

    def test_repasse_diz_de_onde_veio_o_desconto(self):
        resposta = self._pagina(medida=0)
        self.assertContains(resposta, "preço da loja")
        self.assertContains(resposta, "que a loja anuncia")


class CabecalhosTests(TestCase):
    databases = {"default", "promos"}

    def test_resposta_leva_csp(self):
        resposta = self.client.get(reverse("vitrine:home"))

        csp = resposta.headers["Content-Security-Policy"]
        self.assertIn("default-src 'self'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        # A foto do produto vem do CDN da loja, que troca de host sem aviso.
        self.assertIn("img-src 'self' data: https:", csp)
        # A folha do Google Fonts precisa passar, senão a página perde a fonte.
        self.assertIn("https://fonts.googleapis.com", csp)

    @override_settings(HTTPS=False)
    def test_sem_tls_a_csp_nao_manda_upgrade_de_subrecurso(self):
        """Servido por HTTP, `upgrade-insecure-requests` apaga a página.

        A diretiva reescreve todo subrecurso `http://` para `https://`. Sem
        certificado na frente — o modo por IP que o DEPLOY.md documenta para
        quem ainda não tem domínio — o navegador vai buscar o CSS na 443, leva
        ERR_CONNECTION_REFUSED e renderiza o HTML cru, sem estilo e sem os
        filmes. Aconteceu em produção no primeiro deploy.
        """
        resposta = self.client.get(reverse("vitrine:home"))

        csp = resposta.headers["Content-Security-Policy"]
        self.assertNotIn("upgrade-insecure-requests", csp)
        # O resto da política continua valendo: o que muda é só a diretiva
        # que depende de haver TLS.
        self.assertIn("frame-ancestors 'none'", csp)

    @override_settings(HTTPS=True)
    def test_com_tls_a_csp_volta_a_mandar_o_upgrade(self):
        resposta = self.client.get(reverse("vitrine:home"))

        self.assertIn(
            "upgrade-insecure-requests",
            resposta.headers["Content-Security-Policy"],
        )

    def test_resposta_desliga_o_que_a_pagina_nao_usa(self):
        resposta = self.client.get(reverse("vitrine:home"))

        politica = resposta.headers["Permissions-Policy"]
        self.assertIn("camera=()", politica)
        self.assertIn("microphone=()", politica)

    def test_script_inline_nao_existe_na_pagina(self):
        """`script-src 'self'` mata script inline. Se um aparecer no template,
        a página quebra em produção e passa no teste — a não ser este."""
        html = self.client.get(reverse("vitrine:home")).content.decode()

        self.assertNotIn("<script>", html)
        self.assertNotIn("javascript:", html)


class SaudeSobHTTPSTests(TestCase):
    """O healthcheck não pode ser vítima do redirect de HTTPS.

    O compose chama `http://127.0.0.1:8001/saude/` de dentro do container,
    onde não há TLS -- o certificado termina no Caddy, fora dele. Sem a isenção
    a sonda recebe 301, segue para https na mesma porta e morre em handshake;
    o container fica `unhealthy` para sempre e o portão de saúde do deploy
    reprova uma publicação que está no ar e funcionando.
    """

    databases = {"default", "promos"}

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_saude_responde_sem_redirecionar_para_https(self):
        resposta = self.client.get(reverse("vitrine:saude"))

        self.assertEqual(resposta.status_code, 200)

    @override_settings(SECURE_SSL_REDIRECT=True)
    def test_o_resto_do_site_continua_redirecionando(self):
        """A isenção vale para o healthcheck e para mais nada."""
        resposta = self.client.get(reverse("vitrine:home"))

        self.assertEqual(resposta.status_code, 301)
        self.assertTrue(resposta["Location"].startswith("https://"))
