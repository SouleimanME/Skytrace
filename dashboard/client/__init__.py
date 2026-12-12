"""Ce que le navigateur exécute : feuilles de style, scripts et gabarits HTML.

De vrais fichiers plutôt que des chaînes Python : l'éditeur les colore, un
vérificateur de syntaxe les lit (voir `tests/test_navigateur.py`), et un
changement de style ne se mêle plus à un changement de logique.
"""

from __future__ import annotations

from pathlib import Path

DOSSIER = Path(__file__).resolve().parent


def lire(nom: str) -> str:
    """Le contenu d'un fichier de ce dossier."""
    return (DOSSIER / nom).read_text(encoding="utf-8")
