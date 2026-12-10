"""Le radar ne se redessine que quand ses donnees changent.

CE QUE CES TESTS PROTEGENT. Tout le corps du radar, carte comprise, etait un
fragment relance chaque minute (`run_every=60`), alors que l'entrepot ne
change qu'une fois par heure. Chaque relance grisait la page : Streamlit
passe un element deja affiche a un tiers d'opacite jusqu'a ce qu'il soit
redessine. Mesure sur le site en ligne : 4 a 9 s de grise par minute, et bien
plus apres l'arrivee d'un nouvel entrepot, qui vide tous les caches.

Desormais un fragment invisible, `veiller_les_donnees`, guette chaque minute
un nouvel entrepot et ne relance la page qu'a son arrivee. Le grise de
Streamlit est neutralise pour cette relance-la comme pour les autres.
"""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
ARBRE = ast.parse(APP.read_text(encoding="utf-8"))


def _fonction(nom: str) -> ast.FunctionDef:
    return next(n for n in ARBRE.body if isinstance(n, ast.FunctionDef) and n.name == nom)


def _fragments_relances_seuls() -> set[str]:
    """Fonctions enveloppees par `st.fragment(run_every=...)`, ou qu'elles soient."""
    relancees = set()
    for noeud in ast.walk(ARBRE):
        if (
            isinstance(noeud, ast.Call)
            and isinstance(noeud.func, ast.Call)
            and ast.unparse(noeud.func.func) == "st.fragment"
            and any(mot.arg == "run_every" for mot in noeud.func.keywords)
        ):
            relancees.add(ast.unparse(noeud.args[0]))
    return relancees


def test_seule_la_veille_se_relance_toute_seule():
    assert _fragments_relances_seuls() == {"veiller_les_donnees"}


def test_le_grise_de_streamlit_est_neutralise():
    css = next(
        n.value.value
        for n in ARBRE.body
        if isinstance(n, ast.Assign) and ast.unparse(n.targets[0]) == "THEME_CSS"
    )
    assert '.stElementContainer[data-stale="true"]{ opacity:1 !important;' in css


class RelanceError(Exception):
    """Ce que leve le vrai `st.rerun()` : la suite du fragment ne s'execute pas."""


@pytest.fixture
def veille():
    """Execute `veiller_les_donnees` isolee : faux `st`, faux entrepot, faux direct."""
    etat = {"session": {}, "version": 1, "echec": None, "construits": [], "direct": None}

    class FauxStreamlit:
        session_state = etat["session"]

        @staticmethod
        def rerun():
            raise RelanceError

    def ensure_warehouse_built(creneau):
        etat["construits"].append(creneau)
        if etat["echec"]:
            raise etat["echec"]

    class FauxJournal:
        @staticmethod
        def warning(*_args):
            pass

    class FauxLecteur:
        @staticmethod
        def obtenir(_tranche, attente_s):
            assert attente_s == 0, "la veille ne doit jamais attendre OpenSky"
            return etat["direct"]

    espace = {
        "st": FauxStreamlit,
        "ensure_warehouse_built": ensure_warehouse_built,
        "version_des_donnees": lambda: etat["version"],
        "REBUILD_INTERVAL_SECONDS": 600,
        "logger": FauxJournal,
        "live": SimpleNamespace(intervalle_s=lambda _settings: 90),
        "SETTINGS": None,
        "_lecteur_direct": FauxLecteur,
    }
    module = ast.Module(body=[_fonction("veiller_les_donnees")], type_ignores=[])
    exec(compile(module, str(APP), "exec"), espace)  # noqa: S102 - code du depot
    etat["veiller"] = espace["veiller_les_donnees"]
    return etat


def test_sans_nouvel_entrepot_rien_n_est_redessine(veille):
    veille["session"]["version_affichee"] = 1
    veille["veiller"]()
    assert veille["construits"], "la veille doit aller chercher un nouvel entrepot"


def test_un_nouvel_entrepot_relance_la_page(veille):
    veille["session"]["version_affichee"] = 1
    veille["version"] = 2
    with pytest.raises(RelanceError):
        veille["veiller"]()


def test_pendant_le_rendu_complet_la_veille_ne_relance_rien(veille):
    # Le corps a echoue (version effacee) : relancer d'ici bouclerait.
    veille["session"].update(version_affichee=None, rendu_complet=True)
    veille["veiller"]()
    assert veille["construits"] == []
    assert "rendu_complet" not in veille["session"]


def test_un_telechargement_rate_garde_l_affichage(veille):
    veille["session"]["version_affichee"] = 1
    veille["version"] = 2
    veille["echec"] = OSError("R2 injoignable")
    veille["veiller"]()  # ni exception, ni relance


def _lecture(heure: str, positions=True):
    return SimpleNamespace(lu_le=heure, positions=[] if positions else None)


def test_un_direct_plus_recent_relance_la_page(veille):
    veille["session"].update(version_affichee=1, direct_affiche="16:00")
    veille["direct"] = _lecture("16:01")
    with pytest.raises(RelanceError):
        veille["veiller"]()


def test_le_direct_deja_affiche_ne_relance_rien(veille):
    veille["session"].update(version_affichee=1, direct_affiche="16:00")
    veille["direct"] = _lecture("16:00")
    veille["veiller"]()


def test_un_direct_en_echec_ne_relance_rien(veille):
    # La carte montre deja le releve stocke : rien de mieux a afficher.
    veille["session"].update(version_affichee=1, direct_affiche=None)
    veille["direct"] = _lecture("16:01", positions=False)
    veille["veiller"]()


def test_carte_sur_le_releve_stocke_le_direct_est_ignore(veille):
    veille["session"].update(version_affichee=1, source_carte="stocke", direct_affiche=None)
    veille["direct"] = _lecture("16:01")
    veille["veiller"]()
