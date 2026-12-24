"""Ler o post do grupo: link de afiliado, cupom e o texto para a página."""

from __future__ import annotations

from django.test import SimpleTestCase

from .mensagem import como_foi_no_grupo, cupons, link_de_afiliado


class LinkTests(SimpleTestCase):
    def test_acha_o_link_do_mercado_livre_e_o_da_amazon(self):
        for link in (
            "https://meli.la/1AbCdEf",
            "https://mercadolivre.com/sec/2xYz",
            "https://www.amazon.com.br/dp/B00IA0JINW?tag=nosso-20",
        ):
            with self.subTest(link=link):
                self.assertEqual(link_de_afiliado(f"Oferta\n{link}\nfim"), link)

    def test_link_sem_o_nosso_codigo_nao_serve(self):
        self.assertIsNone(
            link_de_afiliado(
                "https://produto.mercadolivre.com.br/MLB-1 https://x.com/a"
            )
        )
        self.assertIsNone(link_de_afiliado("https://www.amazon.com.br/dp/B00IA0JINW"))
        self.assertIsNone(link_de_afiliado(""))


class CupomTests(SimpleTestCase):
    def test_le_o_codigo_marcado_e_o_solto(self):
        self.assertEqual(cupons("🎟 Cupom: *FORTUNAPRAIA*"), ("FORTUNAPRAIA",))
        self.assertEqual(cupons("com o cupom LIMPA15"), ("LIMPA15",))

    def test_palavra_comum_nao_vira_cupom(self):
        self.assertEqual(cupons("*APLIQUE* o cupom da *PAGINA*"), ())
        self.assertEqual(cupons("*TENIS123* sem a palavra na linha"), ())

    def test_repetido_sai_uma_vez(self):
        self.assertEqual(cupons("Cupom *AB12*\nCupom *AB12*"), ("AB12",))


class TextoTests(SimpleTestCase):
    def test_tira_link_e_assinatura(self):
        html = como_foi_no_grupo(
            "*Panela* por ~R$ 90~ *R$ 50*\n\nhttps://meli.la/abc\n\n· afiliado"
        )
        self.assertEqual(
            html,
            "<p><strong>Panela</strong> por <s>R$ 90</s> <strong>R$ 50</strong></p>",
        )

    def test_o_texto_do_grupo_nao_injeta_html(self):
        html = como_foi_no_grupo("*<script>alert(1)</script>*")
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_so_link_nao_deixa_balao_vazio(self):
        self.assertEqual(como_foi_no_grupo("https://meli.la/abc"), "")
