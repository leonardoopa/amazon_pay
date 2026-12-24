# Product

<!-- impeccable:product-schema 1 -->

> Escrito em 23/12/2026 a partir do código, sem entrevista. O que é dedução está marcado com **(suposição)**.

## Platform

web

## Users

Brasileiros que compram no Mercado Livre e na Amazon e recebem ofertas pelo WhatsApp. Chegam quase sempre pelo celular, por link encaminhado no WhatsApp ou pela assinatura dos posts do grupo **(suposição, pela origem dos cliques)**. A tarefa: decidir em segundos se a oferta vale e entrar no grupo do assunto que interessa.

## Product Purpose

A Comunidade do Desconto reúne ofertas do Mercado Livre e da Amazon e entrega no WhatsApp, em grupos por assunto: Geral, Mulheres, Esportes, Perfumes e Casa. O site mostra o que já foi para os grupos, guarda o histórico de preço e leva a pessoa para o grupo. Sucesso é clique em "entrar no grupo" e clique no link de afiliado.

## Positioning

O site abre o histórico de preço que o próprio bot coletou, e separa na tela o que foi medido por nós do que é só o preço riscado pela loja.

## Operating Context

- O bot (`src/promo`) grava `products`, `posts` e `price_history` num SQLite. O site (`web/`, Django) só lê.
- Os posts vêm da coleta própria e do repasse por tema. Só parte deles tem desconto medido por nós.
- O histórico de preço cresce com a coleta própria; o repasse não grava preço nele.

## Capabilities and Constraints

- Preço exibido é o do momento do post. Pode ter mudado na loja.
- `posts.verified = 1`: desconto medido contra a mediana dos últimos dias. `0`: contra o "de" anunciado.
- CSP sem script inline e sem origem externa de script.
- O site tem de abrir mesmo com o banco do bot ausente.
- Nunca chamar o preço riscado da loja de média, mediana ou economia.

## Brand Commitments

- Nome: Comunidade do Desconto. Domínio: comunidadedodesconto.com.br.
- Voz em português do Brasil, direta, frase curta.
- Identidade visual: a que está no ar, escura, com verde para ação e economia, violeta para dado, Sora nos títulos e Inter no texto, filme no topo da página inicial. Em 23/12/2026 o dono recusou um layout novo e pediu que as novidades entrem dentro deste.

## Evidence on Hand

- Números reais do banco: produtos vistos, preços registrados, ofertas enviadas.
- Fotos dos produtos: CDN das lojas ou `data/fotos` (anexo dos grupos).
- Não existem depoimentos, imprensa nem avaliações. Não inventar.

## Product Principles

1. A oferta de agora vem primeiro: quem chega quer ver preço, não discurso.
2. Dizer sempre de onde vem o desconto: nosso histórico ou anúncio da loja.
3. Um grupo por assunto: a pessoa entra só no que quer receber.
4. Celular primeiro, rede ruim incluída.
5. Nenhuma promessa que a operação não cumpre.

## Accessibility & Inclusion

Contraste AA, navegação por teclado, `prefers-reduced-motion` respeitado e site útil sem JavaScript.
