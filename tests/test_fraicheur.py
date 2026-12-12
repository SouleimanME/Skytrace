"""Le tableau de bord relit `skytrace` quand le dépôt a changé sous un processus vivant."""

from __future__ import annotations

import os
import sys

import pytest

from socle import fraicheur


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


@pytest.fixture
def tableau(tmp_path):
    """Un tableau de bord d'un seul module, avec une feuille de style."""
    dossier = tmp_path / "tableau"
    dossier.mkdir()
    (dossier / "voisin.py").write_text("", encoding="utf-8")
    (dossier / "theme.css").write_text("a{}", encoding="utf-8")
    sys.path.insert(0, str(dossier))
    yield dossier
    sys.path.remove(str(dossier))


def test_code_modifie_relu_au_passage_suivant(faux_paquet, tableau):
    assert fraicheur.rafraichir(faux_paquet, tableau) is False
    from skytrace.agent import quota

    assert quota.VERSION == 1
    import voisin  # noqa: F401

    assert fraicheur.rafraichir(faux_paquet, tableau) is False, "rien n'a changé"
    assert "skytrace.agent.quota" in sys.modules

    fichier = faux_paquet / "agent" / "quota.py"
    fichier.write_text("VERSION = 2\nclass DailySpend: ...\n", encoding="utf-8")
    plus_tard = fichier.stat().st_mtime + 10
    os.utime(fichier, (plus_tard, plus_tard))

    assert fraicheur.rafraichir(faux_paquet, tableau) is True
    assert "voisin" not in sys.modules
    from skytrace.agent.quota import VERSION, DailySpend  # noqa: F401

    assert VERSION == 2


def test_paquet_charge_sans_empreinte_est_relu(faux_paquet, tableau):
    """Le processus en ligne au moment du déploiement : chargé avant le contrôle."""
    import skytrace  # noqa: F401

    assert fraicheur.rafraichir(faux_paquet, tableau) is True


def test_une_feuille_de_style_modifiee_recharge_le_tableau(faux_paquet, tableau):
    """Les fichiers de `client/` sont lus a l'import : eux aussi comptent."""
    fraicheur.rafraichir(faux_paquet, tableau)
    import voisin  # noqa: F401

    style = tableau / "theme.css"
    plus_tard = style.stat().st_mtime + 10
    os.utime(style, (plus_tard, plus_tard))
    assert fraicheur.rafraichir(faux_paquet, tableau) is True
    assert "voisin" not in sys.modules
