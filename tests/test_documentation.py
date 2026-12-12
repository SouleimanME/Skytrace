"""La documentation ne renvoie nulle part : un fichier ou un titre deplace se voit ici."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

RACINE = Path(__file__).resolve().parents[1]
PAGES = [RACINE / "README.md", *sorted((RACINE / "docs").rglob("*.md"))]
_LIEN = re.compile(r"\]\(([^)\s]+)\)")
_BLOC = re.compile(r"^```.*?^```", re.MULTILINE | re.DOTALL)


def _ancres(page: Path) -> set[str]:
    """Les ancres que GitHub donne aux titres."""
    texte = _BLOC.sub("", page.read_text(encoding="utf-8"))
    titres = re.findall(r"^#{1,6} (.+)$", texte, re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", t.strip().lower()).replace(" ", "-") for t in titres}


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.relative_to(RACINE).as_posix())
def test_tout_lien_interne_mene_quelque_part(page):
    texte = _BLOC.sub("", page.read_text(encoding="utf-8"))
    for cible in _LIEN.findall(texte):
        if re.match(r"[a-z]+:", cible):
            continue
        chemin, _, ancre = unquote(cible).partition("#")
        fichier = (page.parent / chemin).resolve() if chemin else page
        assert fichier.exists(), f"{page.name} renvoie vers {cible}, qui n'existe pas"
        if ancre and fichier.suffix == ".md":
            assert ancre in _ancres(fichier), f"{page.name} : pas de titre pour {cible}"
