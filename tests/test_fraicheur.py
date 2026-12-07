"""Le tableau de bord relit `skytrace` quand le dépôt a changé sous un processus vivant."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))
import fraicheur  # noqa: E402


@pytest.fixture
def faux_paquet(tmp_path, monkeypatch):
    """Un paquet `skytrace` jetable, à la place du vrai le temps du test."""
    racine = tmp_path / "skytrace"
    (racine / "agent").mkdir(parents=True)
    (racine / "__init__.py").write_text("", encoding="utf-8")
    (racine / "agent" / "__init__.py").write_text("", encoding="utf-8")
    (racine / "agent" / "quota.py").write_text("VERSION = 1\n", encoding="utf-8")
    sauves = {n: m for n, m in sys.modules.items() if n.split(".")[0] in ("skytrace", "voisin")}
    for nom in sauves:
        del sys.modules[nom]
    monkeypatch.syspath_prepend(str(tmp_path))
    yield racine
    for nom in [n for n in sys.modules if n.split(".")[0] in ("skytrace", "voisin")]:
        del sys.modules[nom]
    sys.modules.update(sauves)


def test_code_modifie_relu_au_passage_suivant(faux_paquet):
    assert fraicheur.rafraichir(faux_paquet) is False
    from skytrace.agent import quota

    assert quota.VERSION == 1
    sys.modules["voisin"] = object()

    assert fraicheur.rafraichir(faux_paquet, voisins=("voisin",)) is False, "rien n'a changé"
    assert "skytrace.agent.quota" in sys.modules

    fichier = faux_paquet / "agent" / "quota.py"
    fichier.write_text("VERSION = 2\nclass DailySpend: ...\n", encoding="utf-8")
    plus_tard = fichier.stat().st_mtime + 10
    os.utime(fichier, (plus_tard, plus_tard))

    assert fraicheur.rafraichir(faux_paquet, voisins=("voisin",)) is True
    assert "voisin" not in sys.modules
    from skytrace.agent.quota import VERSION, DailySpend  # noqa: F401

    assert VERSION == 2


def test_paquet_charge_sans_empreinte_est_relu(faux_paquet):
    """Le processus en ligne au moment du déploiement : chargé avant le contrôle."""
    import skytrace  # noqa: F401

    assert fraicheur.rafraichir(faux_paquet) is True
