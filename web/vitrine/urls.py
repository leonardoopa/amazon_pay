from __future__ import annotations

from django.urls import path

from . import views

app_name = "vitrine"

urlpatterns = [
    path("", views.home, name="home"),
    path("ofertas/", views.ofertas, name="ofertas"),
    path("ofertas/<slug:tema>/", views.ofertas, name="tema"),
    path("oferta/<str:external_id>/", views.oferta, name="oferta"),
    path("preco/", views.preco, name="preco"),
    path("desafio/", views.jogo, name="jogo"),
    path("agora.json", views.agora, name="agora"),
    # Os dois passos intermediários que contam o clique: para a loja, com o
    # nosso link de afiliado, e para o WhatsApp. `?de=` diz de onde ele veio.
    path("ir/<str:external_id>/", views.ir, name="ir"),
    path("entrar/", views.entrar, name="entrar"),
    path("inscrever/", views.inscrever, name="inscrever"),
    path("foto/<str:nome>", views.foto, name="foto"),
    path("privacidade/", views.privacidade, name="privacidade"),
    path("app.webmanifest", views.manifesto, name="manifesto"),
    # Backoffice: exige staff. NAO pode morar sob /admin/ -- o
    # `admin.site.urls` casa esse prefixo inteiro no urls.py raiz e devolve
    # 404 para o que ele nao conhece, antes de a vitrine ser consultada.
    path("backoffice/amazon/", views.amazon_add, name="amazon_add"),
    path("robots.txt", views.robots, name="robots"),
    path("sitemap.xml", views.sitemap, name="sitemap"),
    path("saude/", views.saude, name="saude"),
]
