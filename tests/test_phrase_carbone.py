"""La phrase carbone de l'en-tete du radar.

Elle nomme deux compagnies sur la page d'accueil : elle doit choisir une
categorie comparable, ne rien dire quand il n'y a rien a comparer, et ne
jamais injecter de HTML venu des noms d'OpenFlights.
"""

from __future__ import annotations

import ast
import html
from pathlib import Path

import pandas as pd

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
ARBRE = ast.parse(APP.read_text(encoding="utf-8"))


def _phrase_carbone():
    noeuds = [
        n
        for n in ARBRE.body
        if (isinstance(n, ast.FunctionDef) and n.name in {"phrase_carbone", "extremes_carbone"})
        or (
            isinstance(n, ast.Assign)
            and any(getattr(c, "id", None) == "CATEGORIES_CARBONE" for c in n.targets)
        )
    ]
    espace = {"pd": pd, "html": html}
    module = ast.Module(body=noeuds, type_ignores=[])
    exec(compile(module, str(APP), "exec"), espace)  # noqa: S102 - code du depot
    return espace["phrase_carbone"]


phrase_carbone = _phrase_carbone()


def _indice(*lignes):
    return pd.DataFrame(
        lignes, columns=["airline_name", "aircraft_category", "vols", "indice_efficacite"]
    )


def test_les_monocouloirs_sont_preferes_meme_moins_fournis():
    phrase = phrase_carbone(
        _indice(
            ("Sobre", "monocouloir", 400, 81.4),
            ("Moyenne", "monocouloir", 500, 100.0),
            ("Gourmande", "monocouloir", 300, 123.6),
            ("Geant", "gros_porteur", 5000, 70.0),
            ("Lourd", "gros_porteur", 5000, 130.0),
        )
    )
    assert "<b>Sobre</b>" in phrase and "(indice 81)" in phrase
    assert "<b>Gourmande</b>" in phrase and "(124)" in phrase
    assert "3 compagnies classées en monocouloirs" in phrase
    assert "11 200 vols" in phrase
    assert "Geant" not in phrase


def test_sans_monocouloirs_la_categorie_la_plus_fournie():
    phrase = phrase_carbone(
        _indice(
            ("A", "turbopropulseur", 300, 90.0),
            ("B", "turbopropulseur", 300, 110.0),
            ("C", "jet_regional", 900, 95.0),
            ("D", "jet_regional", 900, 105.0),
        )
    )
    assert "jets régionaux" in phrase and "<b>C</b>" in phrase


def test_rien_a_comparer_rien_a_dire():
    assert phrase_carbone(_indice()) is None
    assert phrase_carbone(_indice(("Seule", "monocouloir", 400, 90.0))) is None


def test_un_nom_ne_peut_pas_injecter_de_html():
    phrase = phrase_carbone(
        _indice(
            ('<img src=x onerror="alert(1)">', "monocouloir", 400, 80.0),
            ("Normale", "monocouloir", 400, 120.0),
        )
    )
    assert "<img" not in phrase
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in phrase
