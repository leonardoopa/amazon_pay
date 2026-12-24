"""Preço em frase, tempo relativo e ícone."""

from __future__ import annotations

from datetime import timedelta

from django import template
from django.utils import timezone
from django.utils.formats import number_format
from django.utils.html import format_html

register = template.Library()


@register.filter
def reais(valor):
    """R$ 1.234,56."""
    return "" if valor is None else f"R$ {number_format(valor, 2, force_grouping=True)}"


@register.filter
def ha_quanto(quando):
    """há 12 min, há 3 h, ontem, 20/12."""
    if quando is None:
        return ""
    local, agora = timezone.localtime(quando), timezone.localtime()
    passou = agora - local
    if passou < timedelta(minutes=1):
        return "agora"
    if passou < timedelta(hours=1):
        return f"há {passou.seconds // 60} min"
    if passou < timedelta(hours=12) or local.date() == agora.date():
        return f"há {passou.seconds // 3600} h"
    if local.date() == agora.date() - timedelta(days=1):
        return "ontem"
    return local.strftime("%d/%m")


@register.simple_tag
def icone(nome: str):
    return format_html(
        '<svg class="icone" aria-hidden="true"><use href="#i-{}"/></svg>', nome
    )
