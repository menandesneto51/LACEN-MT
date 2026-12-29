# -*- coding: utf-8 -*-
"""Leitura do resultado do GAL — regra única do sistema.

Cada campo é lido separadamente e, dentro dele, cada oração. Assim uma negação
só vale para o que ela nega: em "MTB detectado, rifampicina não detectada" o
exame é positivo. A menção à resistência é retirada antes, porque informa o
perfil da bactéria e não a presença dela.
"""
from __future__ import annotations

import html
import re
import unicodedata
from functools import lru_cache
from typing import Iterable

POSITIVO = "positivo"
NEGATIVO = "negativo"
INDETERMINADO = "indeterminado"

_DROGA = r"(?:rifampicina|rifamp\w*|rif|isoniazida|inh)\b"
_LEITURA = r"(?:detect\w*|indetermin\w*|resist\w*|sensi\w*)"
# A ordem importa: a leitura costuma vir depois da droga.
_RESISTENCIA = (
    re.compile(rf"(?:\bresisten\w*\s+(?:a\s+)?)?\b{_DROGA}\s*[:\-]?\s*(?:nao\s+)?{_LEITURA}"),
    re.compile(rf"\bnao\s+(?:foi\s+)?{_LEITURA}\s*(?:resisten\w*\s*)?(?:a\s+)?{_DROGA}"),
    re.compile(rf"\b(?:resisten\w*|sensi\w*)\s+(?:a\s+)?{_DROGA}"),
)
_SEPARADORES = re.compile(r"[|;,.\n/]+|\be\b|\bmas\b")

_NEGATIVO = re.compile(
    r"\b(?:nao|sem|not|non)[\s\-]*(?:(?:foi|foram|ha|houve)\s+)?"
    r"(?:detect\w*|reagent\w*|reactive|positiv\w*|presen\w*|isolad\w*|identificad\w*|"
    r"observad\w*|encontrad\w*|crescimento)"
    r"|\bnegativ\w*|\bausen\w*|\bindetect\w*|\bundetect\w*"
)
_POSITIVO = re.compile(
    r"\bdetectad[oa]s?\b|\bdetectave(?:l|is)\b|\bdetected\b|\breagentes?\b|\breactive\b"
    r"|\bpositiv[oa]s?\b|\bpresentes?\b|\bpresenca\b"
)
_INCONCLUSIVO = re.compile(
    r"\binconclus\w*|\bindetermin\w*|\binvalid\w*|\binsatisfat\w*|\binsuficient\w*"
    r"|\bcontamina\w*|\brepetir\b|\baguardando\b|\bem\s+process\w*|\bzona\s+cinza\b"
)


def _normalizar(valor: object) -> str:
    if valor is None or valor != valor:  # None/NaN
        return ""
    s = re.sub(r"<[^>]+>", " ", html.unescape(str(valor)))
    s = unicodedata.normalize("NFKD", s.casefold())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[ \t\r\f\v]+", " ", s).strip()


@lru_cache(maxsize=50_000)
def _ler_campo(texto: str) -> frozenset[str]:
    for padrao in _RESISTENCIA:
        texto = padrao.sub(" ", texto)
    achados = set()
    for oracao in _SEPARADORES.split(texto):
        if _INCONCLUSIVO.search(oracao):
            achados.add(INDETERMINADO)
            continue
        resto, negacoes = _NEGATIVO.subn(" ", oracao)
        if negacoes:
            achados.add(NEGATIVO)
        if _POSITIVO.search(resto):
            achados.add(POSITIVO)
    return frozenset(achados)


def classificar_resultado(campos: Iterable[object]) -> str:
    """'positivo', 'negativo' ou 'indeterminado' para os campos de um exame."""
    achados: set[str] = set()
    for campo in campos:
        achados |= _ler_campo(_normalizar(campo))
    for leitura in (POSITIVO, INDETERMINADO, NEGATIVO):
        if leitura in achados:
            return leitura
    return INDETERMINADO
