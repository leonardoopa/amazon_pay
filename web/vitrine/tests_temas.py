"""O site e o bot têm de concordar sobre o assunto de cada oferta."""

from __future__ import annotations

from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from . import banco_de_teste  # noqa: F401 - põe o código do bot no caminho
from . import temas as modulo
from .temas import GERAL, slugs_da_oferta, tema_por_slug, temas

TITULOS = [
    "Perfume Lattafa Asad Eau De Parfum 100ml",
    "Kit Shampoo e Condicionador Wella",
    "Tênis Olympikus Corre 4 Masculino",
    "Creatina Monohidratada 300g Growth",
    "Jogo de Panelas Antiaderente Tramontina",
    "Notebook Lenovo Ideapad 15",
    "Óculos de Sol Quadrado",
    "Secador de Cabelo 2000W",
    "Ração Golden para Gatos",
    "Hidratante Corporal NIVEA Milk",
    "Desodorante Perfume Colônia",
    "Chuteira Society Nike",
]


class TemasTests(SimpleTestCase):
    def test_a_regra_e_a_mesma_do_bot(self):
        """Se divergir, a página põe em Perfumes o que o grupo não recebe."""
        from promo.pipeline import load_grupos

        do_bot = {grupo.jid: grupo for grupo in load_grupos()}
        conferidos = 0
        for tema in temas():
            if tema.geral:
                continue
            grupo = do_bot[tema.jid]
            for titulo in TITULOS:
                oferta = SimpleNamespace(title=titulo)
                with self.subTest(tema=tema.slug, titulo=titulo):
                    self.assertEqual(tema.aceita(titulo), grupo.aceita(oferta))
                conferidos += 1
        self.assertGreater(conferidos, 0)

    def test_o_geral_vem_primeiro_e_nao_e_assunto(self):
        self.assertTrue(temas()[0].geral)
        self.assertNotIn(GERAL, slugs_da_oferta(TITULOS[0], {temas()[0].jid}))

    def test_o_grupo_que_recebeu_conta_como_assunto(self):
        """O repasse manda pelo grupo de origem, mesmo sem palavra no título."""
        perfumes = tema_por_slug("perfumes")
        self.assertIn("perfumes", slugs_da_oferta("Produto sem pista", {perfumes.jid}))

    @override_settings(PROJECT_ROOT=modulo.settings.PROJECT_ROOT / "nao-existe")
    def test_sem_watchlist_sobra_o_geral(self):
        temas.cache_clear()
        self.addCleanup(temas.cache_clear)
        self.assertEqual([tema.slug for tema in temas()], [GERAL])
