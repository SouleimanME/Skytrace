"""Ce que la page ecrit : nombres, dates, et choix qui ne s'eteignent pas.

Les fonctions sont extraites de `dashboard/app.py` par analyse syntaxique :
importer le module lancerait tout le tableau de bord.
"""

from __future__ import annotations

import ast
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import pytest

RACINE = Path(__file__).resolve().parents[1]
APP = RACINE / "dashboard" / "app.py"
ARBRE = ast.parse(APP.read_text(encoding="utf-8"))


def _charger(*noms: str, **espace) -> dict:
    noeuds = []
    for n in ARBRE.body:
        nom = n.name if isinstance(n, ast.FunctionDef) else None
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            nom = n.targets[0].id
        if nom in noms:
            noeuds.append(n)
    assert len(noeuds) == len(noms)
    exec(compile(ast.Module(body=noeuds, type_ignores=[]), str(APP), "exec"), espace)  # noqa: S102
    return espace


def test_les_nombres_ont_une_virgule():
    virgule = _charger("virgule")["virgule"]
    assert virgule(45.23) == "45,2"
    assert virgule(0.174, 2, "+") == "+0,17"
    assert virgule(-0.05, 2, "+") == "-0,05"


class TestDatesDesGraphiques:
    appliquer = staticmethod(
        _charger("DATES_FRANCAISES", "dates_en_francais", pd=pd, np=np, date=date)[
            "dates_en_francais"
        ]
    )

    @pytest.mark.parametrize(
        "x",
        [
            pd.date_range("2026-10-18", periods=3, tz="UTC"),
            [date(2026, 10, 18), date(2026, 10, 25)],
            np.array(["2026-10-18"], dtype="datetime64[ns]"),
        ],
    )
    def test_un_axe_de_dates_est_en_chiffres(self, x):
        fig = go.Figure(go.Scatter(x=x, y=list(range(len(x)))))
        self.appliquer(fig)
        formats = " ".join(s.value for s in fig.layout.xaxis.tickformatstops)
        assert "%d/%m" in formats and "%b" not in formats

    @pytest.mark.parametrize("x", [[1, 2], ["a", "b"], [], None, [None, None]])
    def test_les_autres_axes_ne_bougent_pas(self, x):
        fig = go.Figure(go.Scatter(x=x, y=[1, 2]))
        self.appliquer(fig)
        assert not fig.layout.xaxis.tickformatstops


def test_un_decollage_posterieur_au_releve_est_ecarte():
    posterieur = _charger("_posterieur", pd=pd, datetime=datetime, timedelta=timedelta, UTC=UTC)[
        "_posterieur"
    ]
    releve = pd.Timestamp("2026-12-12 01:44")
    assert posterieur(datetime(2026, 12, 12, 2, 10, tzinfo=UTC), releve)
    assert not posterieur(datetime(2026, 12, 12, 1, 45, tzinfo=UTC), releve)
    assert not posterieur(datetime(2026, 12, 12, 0, 10, tzinfo=UTC), releve.tz_localize("UTC"))
    assert not posterieur(datetime(2026, 12, 12, 0, 10, tzinfo=UTC), pd.NaT)


def test_un_choix_reclique_reste_allume():
    st = SimpleNamespace(session_state={})

    def segmente(_libelle, *, options, key, on_change, **_):
        st.clic = on_change
        return st.session_state[key]

    st.segmented_control = segmente
    choisir = _charger("choix_obligatoire", st=st)["choix_obligatoire"]
    options = {"direct": "En direct", "stocke": "Dernier relevé"}
    assert choisir("Source", options, "source") == "direct"
    st.session_state["source"] = "stocke"
    assert choisir("Source", options, "source") == "stocke"
    # Recliquer l'option active la met a None : le choix d'avant revient.
    st.session_state["source"] = None
    st.clic()
    assert st.session_state["source"] == "stocke"
    # Une valeur que la page ne propose pas est ramenee a la premiere.
    st.session_state["source"] = "autre"
    assert choisir("Source", options, "source") == "direct"


def test_chaque_graphique_a_sa_clef():
    """Deux figures identiques sans clef faisaient echouer toute la section."""
    for fichier in (RACINE / "dashboard").glob("*.py"):
        for n in ast.walk(ast.parse(fichier.read_text(encoding="utf-8"))):
            if (
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "plotly_chart"
            ):
                assert any(k.arg == "key" for k in n.keywords), f"{fichier.name}:{n.lineno}"
