"""Acesso ao regulamento por capítulo.

Garantia 4: o regulamento nunca é carregado inteiro em instruções nem em
eventos. O especialista de regulamento consulta o índice de capítulos e lê
somente o capítulo do assunto perguntado.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

from . import config

_CAPITULO_RE = re.compile(r"^## Capítulo ([IVXLC]+):\s*(.+)$", re.MULTILINE)


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto)
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return texto.lower().strip()


@lru_cache(maxsize=1)
def capitulos() -> list[dict]:
    """Lista de capítulos: numero (romano), titulo e texto completo do capítulo."""
    texto = (config.DADOS_DIR / "regulamento.md").read_text(encoding="utf-8")
    marcas = list(_CAPITULO_RE.finditer(texto))
    resultado = []
    for i, m in enumerate(marcas):
        fim = marcas[i + 1].start() if i + 1 < len(marcas) else len(texto)
        resultado.append(
            {
                "numero": m.group(1),
                "titulo": m.group(2).strip(),
                "texto": texto[m.start():fim].strip(),
            }
        )
    return resultado


def indice() -> list[dict]:
    """Só número e título de cada capítulo, sem nenhum trecho do conteúdo."""
    return [{"capitulo": c["numero"], "titulo": c["titulo"]} for c in capitulos()]


def capitulo(referencia: str) -> dict | None:
    """Encontra um capítulo pelo número romano ou por palavra do título."""
    ref = _normalizar(referencia).removeprefix("capitulo").strip(" :")
    for c in capitulos():
        if ref == c["numero"].lower():
            return c
    for c in capitulos():
        if ref and ref in _normalizar(c["titulo"]):
            return c
    return None
