"""As páginas com o banco do bot no lugar."""

from __future__ import annotations

import json
import re
import tempfile
from datetime import date, timedelta
from unittest import mock

from django.db.utils import DatabaseError
from django.test import SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from . import consulta, desafio, feed, fotos
from .banco_de_teste import LINK, ComBancoDoBot, jid
from .models import Clique, Grupo, Saida
from .precos import julgar, montar_curva


class FeedTests(ComBancoDoBot):
    def test_a_mesma_oferta_em_dois_grupos_e_um_item(self):
        pid = self.produto(titulo="Perfume Lattafa Asad")
        self.post(pid, jid=jid("perfumes"))
        self.post(pid, jid=jid("geral"), minutos=1)
        itens = feed.montar()
        self.assertEqual(len(itens), 1)
        self.assertEqual(itens[0].cor, "perfumes")

    def test_o_mesmo_anuncio_de_duas_fontes_e_um_item(self):
        self.post(self.produto("MLB7"))
        self.post(self.produto("MLB7", source="ml_ofertas"))
        self.assertEqual(len(feed.montar()), 1)

    def test_so_entra_o_que_foi_enviado_e_tem_preco(self):
        self.post(self.produto("MLB1"), status="pending")
        self.post(self.produto("MLB2"), preco=0, antes=0)
        self.assertEqual(feed.montar(), [])

    def test_preco_no_titulo_sai(self):
        self.assertEqual(feed.titulo_limpo("Kit Braé - R$ 1.162,44"), "Kit Braé")

    def test_sem_queda_nao_inventa_desconto(self):
        self.post(self.produto(), preco=100, antes=100)
        item = feed.montar()[0]
        self.assertEqual((item.antes, item.desconto), (None, 0))

    def test_filtros_se_somam(self):
        self.post(self.produto("MLB1", "Tênis Olympikus"), preco=150, antes=200)
        self.post(self.produto("MLB2", "Tênis Nike"), preco=400, antes=500)
        self.post(
            self.produto("MLB3", "Meia Olympikus"), preco=20, texto="Cupom *MEIA10*"
        )
        itens = feed.montar()

        def ids(**filtro):
            return {i.external_id for i in feed.filtrar(itens, filtro)}

        self.assertEqual(ids(q="tenis"), {"MLB1", "MLB2"})
        self.assertEqual(ids(q="tenis", ate=200), {"MLB1"})
        self.assertEqual(ids(cupom=True), {"MLB3"})
        self.assertEqual(ids(de=100), {"MLB1", "MLB2"})
        baratas = feed.filtrar(itens, {"ordem": "menor-preco"})
        self.assertEqual(baratas[0].external_id, "MLB3")


class ConsultaTests(ComBancoDoBot):
    def achar(self, texto):
        return [produto.external_id for produto in consulta.achar(texto)]

    def setUp(self):
        super().setUp()
        self.produto("MLB123456", "Tênis Olympikus Corre", precos=[90, 80])
        self.produto(
            "MLB999999", "Chuteira", url="https://www.mercadolivre.com.br/x/p/MLB555555"
        )
        self.produto("B00IA0JINW", "Barbeador Philips", source="amazon")

    def test_acha_pelo_link_do_anuncio_e_do_catalogo(self):
        base = "https://produto.mercadolivre.com.br"
        self.assertEqual(self.achar(f"{base}/MLB-123456-tenis"), ["MLB123456"])
        self.assertEqual(self.achar("mercadolivre.com.br/y/p/MLB555555"), ["MLB999999"])
        self.assertEqual(self.achar("mercadolivre.com.br/y/p/MLB55555"), [])

    def test_acha_pelo_link_da_amazon(self):
        self.assertEqual(
            self.achar("https://www.amazon.com.br/dp/B00IA0JINW?ref=x"), ["B00IA0JINW"]
        )

    def test_acha_pelo_nome_sem_acento_e_em_qualquer_ordem(self):
        self.assertEqual(self.achar("olympikus tenis"), ["MLB123456"])

    def test_palavra_de_dez_letras_nao_e_codigo(self):
        self.assertEqual(self.achar("CHOCOLATES"), [])
        self.assertEqual(self.achar("100% _"), [])

    def test_link_curto_so_o_que_ja_saiu_no_grupo(self):
        self.post("mercadolivre:MLB123456")
        self.assertEqual(self.achar(LINK), ["MLB123456"])
        self.assertEqual(self.achar("https://meli.la/outro99"), [])


class VereditoTests(SimpleTestCase):
    def test_poucos_dias_nao_tem_julgamento(self):
        self.assertEqual(julgar(50, [50] * 6).nivel, "cedo")

    def test_niveis(self):
        serie = [100, 100, 90, 110, 100, 100, 120]
        self.assertEqual(julgar(90, serie).nivel, "menor")
        self.assertEqual(julgar(94, serie).nivel, "bom")
        self.assertEqual(julgar(100, serie).nivel, "normal")
        self.assertEqual(julgar(115, serie).nivel, "alto")

    def test_a_regua_inclui_o_preco_com_cupom(self):
        """Com cupom o preço fica abaixo de tudo que a coleta viu."""
        veredito = julgar(63.99, [69.3, 79.9, 79.9, 79.9, 79.9, 79.9, 79.9])
        self.assertEqual((veredito.menor, veredito.posicao), (63.99, 0))


class PaginasTests(ComBancoDoBot):
    def setUp(self):
        super().setUp()
        self.geral = Grupo.objects.create(nome="G", convite="https://chat.x/geral")

    def test_home_mostra_a_oferta_e_esconde_o_convite(self):
        self.post(self.produto("MLB1", "Perfume Lattafa"), jid=jid("perfumes"))
        resposta = self.client.get(reverse("vitrine:home"))
        self.assertContains(resposta, "/oferta/MLB1/")
        self.assertNotContains(resposta, "https://chat.x/geral")

    def test_lista_filtra_e_mostra_o_que_esta_filtrando(self):
        self.post(self.produto("MLB1", "Perfume Lattafa"), preco=80)
        self.post(self.produto("MLB2", "Tênis Nike"), preco=300, antes=400)
        resposta = self.client.get(reverse("vitrine:ofertas") + "?ate=100")
        self.assertContains(resposta, "/oferta/MLB1/")
        self.assertNotContains(resposta, "/oferta/MLB2/")
        self.assertContains(resposta, "Limpar tudo")

    def test_filtro_invalido_nao_derruba_a_lista(self):
        url = reverse("vitrine:ofertas") + "?de=abc&ate=-5&loja=x&ordem=y&pagina=zz"
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_assunto_que_nao_existe_da_404(self):
        url = reverse("vitrine:tema", args=["geral"])
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get("/ofertas/foguetes/").status_code, 404)

    def test_oferta_mostra_cupom_e_historico(self):
        pid = self.produto(precos=[100, 100, 100, 100, 100, 100, 60])
        self.post(pid, texto=f"*Panela*\nCupom: *PANELA10*\n{LINK}")
        resposta = self.client.get(reverse("vitrine:oferta", args=["MLB1"]))
        self.assertContains(resposta, 'data-copiar="PANELA10"')
        self.assertContains(resposta, "Menor preço em 7 dias de coleta")
        self.assertNotContains(resposta, LINK)

    def test_demonstracao_nao_e_julgada(self):
        self.produto("DEMO1", source="demo", precos=[100] * 6 + [50])
        resposta = self.client.get(reverse("vitrine:oferta", args=["DEMO1"]))
        self.assertContains(resposta, "Produto de demonstração")
        self.assertNotContains(resposta, "Menor preço em")

    def test_titulo_malicioso_nao_fecha_a_tag_dos_dados(self):
        self.post(self.produto(titulo="Panela </script><script>alert(1)</script>"))
        html = self.client.get(
            reverse("vitrine:oferta", args=["MLB1"])
        ).content.decode()
        bloco = re.search(r'<script type="application/ld\+json">(.*?)</script>', html)
        dados = json.loads(bloco.group(1))
        self.assertEqual(dados["offers"]["price"], "50.00")
        self.assertNotIn("<script>alert", html)

    def test_consulta_acha_e_explica_quando_nao_acha(self):
        self.produto("MLB123456", "Tênis Olympikus", precos=[90, 80])
        url = reverse("vitrine:preco")
        self.assertContains(self.client.get(url, {"q": "tenis"}), "/oferta/MLB123456/")
        self.assertContains(
            self.client.get(url, {"q": "geladeira"}), "ainda não passou por aqui"
        )

    def test_consulta_avisa_quando_o_preco_e_velho(self):
        dias = [90] * 7
        self.produto("MLB1", "Tênis novo", precos=dias)
        self.produto("MLB2", "Tênis antigo", precos=dias)
        self.bot.execute(
            "UPDATE price_history SET observed_on = date(observed_on, '-30 days')"
            " WHERE product_id = 'mercadolivre:MLB2'"
        )
        resposta = self.client.get(reverse("vitrine:preco"), {"q": "tenis"})
        self.assertEqual(
            [f["external_id"] for f in resposta.context["fichas"]], ["MLB1", "MLB2"]
        )
        self.assertContains(resposta, "Já pode ter mudado", count=1)

    def test_menu_do_celular_marca_a_pagina_aberta(self):
        self.assertContains(
            self.client.get(reverse("vitrine:ofertas")),
            f'href="{reverse("vitrine:ofertas")}" aria-current="page"',
        )

    def test_as_outras_paginas_abrem(self):
        for nome in (
            "preco",
            "jogo",
            "agora",
            "privacidade",
            "manifesto",
            "sitemap",
            "robots",
        ):
            with self.subTest(nome=nome):
                resposta = self.client.get(reverse(f"vitrine:{nome}"))
                self.assertEqual(resposta.status_code, 200)

    @override_settings(DEBUG=False)
    def test_404_tem_a_cara_do_site(self):
        self.assertContains(
            self.client.get("/nada/"), "/static/vitrine/css/app", status_code=404
        )


class AoVivoTests(ComBancoDoBot):
    def test_a_mais_nova_vem_primeiro(self):
        self.post(self.produto("MLB1", "Panela"), minutos=30)
        self.post(self.produto("MLB2", "Tênis"), minutos=2, preco=1234.5, antes=2000)
        ofertas = self.client.get(reverse("vitrine:agora")).json()["ofertas"]
        self.assertEqual([o["id"] for o in ofertas], ["MLB2", "MLB1"])
        self.assertEqual(ofertas[0]["preco"], "R$ 1.234,50")
        self.assertEqual(ofertas[0]["url"], "/oferta/MLB2/")

    def test_nao_entrega_o_link_do_grupo_nem_o_texto(self):
        self.post(self.produto())
        self.assertNotContains(self.client.get(reverse("vitrine:agora")), LINK)


class DesafioTests(ComBancoDoBot):
    NOMES = ("Tênis", "Panela", "Perfume", "Creatina", "Relógio", "Mochila", "Boné")

    def setUp(self):
        super().setUp()
        self.hoje = timezone.localdate()
        for n, nome in enumerate(self.NOMES):
            pid = self.produto(f"MLB{n}", f"{nome} X{n}", precos=[50.9 + n * 30] * 9)
            self.post(pid, minutos=60 * 24 * 3)

    def test_todo_mundo_joga_o_mesmo_no_dia(self):
        perguntas = desafio.do_dia(self.hoje)
        self.assertEqual(len(perguntas), desafio.PERGUNTAS)
        self.assertEqual(perguntas, desafio.do_dia(self.hoje))
        self.assertNotEqual(perguntas, desafio.do_dia(self.hoje + timedelta(days=1)))

    def test_so_uma_opcao_e_o_preco_medido(self):
        for pergunta in desafio.do_dia(self.hoje):
            with self.subTest(pergunta.external_id):
                certo = 50.9 + int(pergunta.external_id[3:]) * 30
                self.assertEqual(pergunta.opcoes[pergunta.certa], certo)
                self.assertEqual(len(set(pergunta.opcoes)), 3)

    def test_a_coleta_de_hoje_nao_muda_o_desafio_no_meio_do_dia(self):
        antes = desafio.do_dia(self.hoje)
        self.bot.execute(
            "UPDATE price_history SET price = 1 WHERE observed_on = ?",
            (self.hoje.isoformat(),),
        )
        self.assertEqual(antes, desafio.do_dia(self.hoje))

    def test_placar_conta_os_acertos(self):
        certas = [pergunta.certa for pergunta in desafio.do_dia(self.hoje)]
        respostas = {f"r{n}": certa for n, certa in enumerate(certas)}
        respostas["r0"] = (certas[0] + 1) % 3
        resposta = self.client.get(reverse("vitrine:jogo"), respostas)
        self.assertContains(resposta, "Você acertou 4 de 5")
        self.assertContains(resposta, 'data-placar="4"')

    def test_resposta_estragada_conta_como_erro(self):
        resposta = self.client.get(reverse("vitrine:jogo"), {"r0": "x", "r1": "99"})
        self.assertEqual(resposta.status_code, 200)

    def test_sem_historico_nao_ha_desafio_e_a_pagina_abre(self):
        self.bot.execute("DELETE FROM price_history")
        self.assertEqual(desafio.do_dia(self.hoje), [])
        self.assertEqual(self.client.get(reverse("vitrine:jogo")).status_code, 200)
        self.assertNotContains(self.client.get(reverse("vitrine:home")), 'id="desafio"')


class IrTests(ComBancoDoBot):
    """O botão "Ver na loja" levava ao anúncio sem o nosso código."""

    def ir(self, external_id, **query):
        return self.client.get(reverse("vitrine:ir", args=[external_id]), query)

    def test_usa_o_link_de_afiliado_do_post_e_conta(self):
        self.post(self.produto())
        self.assertRedirects(
            self.ir("MLB1", de="oferta"), LINK, fetch_redirect_response=False
        )
        saida = Saida.objects.get()
        self.assertEqual((saida.origem, saida.com_afiliado), ("oferta", True))

    def test_sem_post_usa_o_link_que_o_bot_guardou(self):
        pid = self.produto()
        self.bot.execute("INSERT INTO affiliate_links VALUES (?,?,'')", (pid, LINK))
        self.assertEqual(self.ir("MLB1").url, LINK)

    @override_settings(AMAZON_PARTNER_TAG="nosso-20")
    def test_amazon_sem_link_ganha_o_nosso_codigo(self):
        self.produto("B00IA0JINW", source="amazon")
        self.assertIn("tag=nosso-20", self.ir("B00IA0JINW").url)

    def test_sem_link_nosso_vai_ao_anuncio_e_registra_isso(self):
        self.produto()
        self.assertIn("MLB1", self.ir("MLB1").url)
        self.assertFalse(Saida.objects.get().com_afiliado)

    def test_endereco_que_nao_e_http_nao_passa(self):
        self.produto(url="javascript:alert(1)")
        self.assertEqual(self.ir("MLB1").status_code, 404)

    def test_falha_na_contagem_nao_segura_a_compra(self):
        self.post(self.produto())
        with mock.patch.object(Saida.objects, "create", side_effect=DatabaseError):
            self.assertEqual(self.ir("MLB1").status_code, 302)


class EntrarPorAssuntoTests(ComBancoDoBot):
    def setUp(self):
        super().setUp()
        Grupo.objects.create(nome="G", convite="https://chat.x/geral", ordem=5)
        Grupo.objects.create(
            nome="P", convite="https://chat.x/perf", categoria="Perfumes", ordem=1
        )

    def entrar(self, **query):
        return self.client.get(reverse("vitrine:entrar"), query).url

    def test_sem_assunto_vai_para_o_geral(self):
        self.assertEqual(self.entrar(), "https://chat.x/geral")

    def test_com_assunto_vai_para_o_grupo_dele(self):
        self.assertEqual(self.entrar(grupo="perfumes"), "https://chat.x/perf")
        self.assertEqual(Clique.objects.get().grupo.nome, "P")

    def test_assunto_sem_grupo_cadastrado_cai_no_geral(self):
        self.assertEqual(self.entrar(grupo="casa"), "https://chat.x/geral")
        self.assertEqual(self.entrar(grupo="../x"), "https://chat.x/geral")


class FotoTests(ComBancoDoBot):
    def setUp(self):
        super().setUp()
        (self.pasta / "fotos").mkdir()
        Image.new("RGB", (1600, 1200), "red").save(self.pasta / "fotos" / "AB_1.jpg")
        leves = tempfile.TemporaryDirectory()
        self.addCleanup(leves.cleanup)
        ajuste = override_settings(FOTOS_LEVES=leves.name)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def test_foto_do_grupo_sai_reduzida(self):
        resposta = self.client.get("/foto/AB_1.jpg")
        self.assertEqual(resposta["Content-Type"], "image/webp")
        self.assertIn("immutable", resposta["Cache-Control"])
        self.assertLess(len(b"".join(resposta.streaming_content)), 20_000)

    def test_caminho_do_container_vira_endereco(self):
        self.assertEqual(fotos.endereco("/app/data/fotos/AB_1.jpg"), "/foto/AB_1.jpg")

    def test_arquivo_apagado_pelo_bot_nao_vira_imagem_quebrada(self):
        self.assertEqual(fotos.endereco("/app/data/fotos/sumiu.jpg"), "")
        self.assertEqual(self.client.get("/foto/sumiu.jpg").status_code, 404)

    def test_endereco_que_recusa_visita_conta_como_sem_foto(self):
        self.assertEqual(fotos.endereco("https://media.pelando.com.br/a.jpg"), "")

    def test_nao_sai_da_pasta_de_fotos(self):
        for nome in ("..%2Fpromos.db", "../promos.db", "a.jpg.db", ".env"):
            with self.subTest(nome=nome):
                self.assertEqual(self.client.get(f"/foto/{nome}").status_code, 404)
                self.assertIsNone(fotos.leve(nome))

    def test_miniatura_do_mercado_livre_vira_a_grande(self):
        self.assertEqual(
            fotos.endereco("https://http2.mlstatic.com/D_NQ_NP_9-MLB1-P.webp"),
            "https://http2.mlstatic.com/D_NQ_NP_9-MLB1-F.webp",
        )


class CurvaPorDataTests(SimpleTestCase):
    def test_semana_sem_coleta_aparece_como_distancia(self):
        dias = [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 21)]
        marcas = montar_curva([10.0, 9.0, 8.0], dias=dias).marcas
        x = [float(marca[0]) for marca in marcas]
        self.assertGreater(x[2] - x[1], 10 * (x[1] - x[0]))
