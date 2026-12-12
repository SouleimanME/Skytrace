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
    # `_reessayer` ne vit que sur la page sans donnees, jusqu'a leur arrivee.
    assert _fragments_relances_seuls() == {"veiller_les_donnees", "_reessayer"}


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

    def assurer_entrepot():
        etat["construits"].append(1)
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
        "assurer_entrepot": assurer_entrepot,
        "version_des_donnees": lambda: etat["version"],
        "_gardien": lambda: SimpleNamespace(passer=lambda: None),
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


# ---------------------------------------------------------------------------
# assurer_entrepot : sur R2, on n'attend que s'il n'y a rien a montrer
# ---------------------------------------------------------------------------
@pytest.fixture
def entrepot(tmp_path):
    """Execute `assurer_entrepot` isolee : faux `st`, faux telechargeur."""
    fichier = tmp_path / "service.duckdb"
    etat = {"demandes": 0, "attentes": 0, "vidages": 0, "construits": [], "etat": "a_jour"}

    class FauxStreamlit:
        class cache_data:  # noqa: N801 - imite l'API de Streamlit
            @staticmethod
            def clear():
                etat["vidages"] += 1

        @staticmethod
        def spinner(_texte):
            import contextlib

            return contextlib.nullcontext()

    class FauxFond:
        @property
        def etat(self):
            return etat["etat"]

        def demander(self):
            etat["demandes"] += 1
            return True

        def attendre(self, delai_s=None):
            etat["attentes"] += 1
            if etat["etat"] != "absent":
                fichier.write_bytes(b"entrepot")

    fond = FauxFond()
    caches: dict = {}
    espace = {
        "st": FauxStreamlit,
        "SETTINGS": SimpleNamespace(uses_r2=True, resolved_duckdb_path=fichier),
        "REBUILD_INTERVAL_SECONDS": 600,
        "_telechargement_de_fond": lambda: fond,
        "_version_des_caches": lambda: caches,
        "ensure_warehouse_built": lambda creneau: etat["construits"].append(creneau),
    }
    module = ast.Module(
        body=[_fonction("version_des_donnees"), _fonction("assurer_entrepot")], type_ignores=[]
    )
    exec(compile(module, str(APP), "exec"), espace)  # noqa: S102 - code du depot
    etat.update(assurer=espace["assurer_entrepot"], fichier=fichier)
    return etat


def test_avec_un_entrepot_en_place_la_page_n_attend_pas(entrepot):
    entrepot["fichier"].write_bytes(b"ancien")
    entrepot["assurer"]()
    assert entrepot["demandes"] == 1
    assert entrepot["attentes"] == 0, "la page a attendu le telechargement"


def test_sans_entrepot_le_premier_visiteur_attend(entrepot):
    entrepot["assurer"]()
    assert entrepot["attentes"] == 1
    assert entrepot["fichier"].exists()
    assert entrepot["construits"] == []


@pytest.mark.parametrize("etat", ["absent", None])
def test_sur_la_demo_rien_n_est_jamais_reconstruit(entrepot, etat):
    """Rebatir prend de 2 a 4 Go : le site etait coupe pour tout le monde."""
    entrepot["etat"] = etat
    entrepot["assurer"]()
    assert entrepot["construits"] == []


def test_les_caches_ne_sont_vides_qu_une_fois_par_nouvelle_version(entrepot):
    import os

    fichier = entrepot["fichier"]
    fichier.write_bytes(b"v1")
    entrepot["assurer"]()
    entrepot["assurer"]()
    assert entrepot["vidages"] == 0, "la premiere version vue ne vide rien"
    fichier.write_bytes(b"v2")
    stat = fichier.stat()
    os.utime(fichier, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
    entrepot["assurer"]()
    entrepot["assurer"]()
    assert entrepot["vidages"] == 1
