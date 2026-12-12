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

from socle import entrepot as module_entrepot
from socle import theme
from vues import accueil

TABLEAU = Path(accueil.__file__).parents[1]


def _fragments_relances_seuls() -> set[str]:
    """Fonctions enveloppees par `st.fragment(run_every=...)`, ou qu'elles soient."""
    return {
        ast.unparse(noeud.args[0])
        for fichier in TABLEAU.rglob("*.py")
        for noeud in ast.walk(ast.parse(fichier.read_text(encoding="utf-8")))
        if isinstance(noeud, ast.Call)
        and isinstance(noeud.func, ast.Call)
        and ast.unparse(noeud.func.func) == "st.fragment"
        and any(mot.arg == "run_every" for mot in noeud.func.keywords)
    }


def test_seule_la_veille_se_relance_toute_seule():
    # `_reessayer` ne vit que sur la page sans donnees, jusqu'a leur arrivee.
    assert _fragments_relances_seuls() == {"veiller_les_donnees", "_reessayer"}


def test_le_grise_de_streamlit_est_neutralise():
    assert '.stElementContainer[data-stale="true"]{ opacity:1 !important;' in theme.THEME_CSS


class RelanceError(Exception):
    """Ce que leve le vrai `st.rerun()` : la suite du fragment ne s'execute pas."""


@pytest.fixture
def veille(monkeypatch):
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

    faux = {
        "st": FauxStreamlit,
        "assurer_entrepot": assurer_entrepot,
        "version_des_donnees": lambda: etat["version"],
        "gardien": lambda: SimpleNamespace(passer=lambda: None),
        "logger": FauxJournal,
        "live": SimpleNamespace(intervalle_s=lambda _settings: 90),
        "lecteur_direct": FauxLecteur,
    }
    for nom, valeur in faux.items():
        monkeypatch.setattr(accueil, nom, valeur)
    etat["veiller"] = accueil.veiller_les_donnees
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
def entrepot(tmp_path, monkeypatch):
    """Execute `assurer_entrepot` isolee : faux `st`, faux telechargeur."""
    fichier = tmp_path / "service.duckdb"
    etat = {"demandes": 0, "attentes": 0, "vidages": 0, "construits": [], "etat": "a_jour"}

    class FauxStreamlit:
        class cache_data:  # noqa: N801 - imite l'API de Streamlit
            @staticmethod
            def clear():
                etat["vidages"] += 1

    class FauxFond:
        @property
        def etat(self):
            return etat["etat"]

        recu = total = 0
        en_cours = False

        def demander(self):
            etat["demandes"] += 1
            self.en_cours = True
            return True

        def attendre(self, delai_s=None):
            self.en_cours = False
            etat["attentes"] += 1
            if etat["etat"] != "absent":
                fichier.write_bytes(b"entrepot")

    fond = FauxFond()
    caches: dict = {}
    faux = {
        "st": FauxStreamlit,
        "SETTINGS": SimpleNamespace(uses_r2=True, resolved_duckdb_path=fichier),
        "telechargement_de_fond": lambda: fond,
        "_version_des_caches": lambda: caches,
        "ensure_warehouse_built": lambda creneau: etat["construits"].append(creneau),
    }
    for nom, valeur in faux.items():
        monkeypatch.setattr(module_entrepot, nom, valeur)
    etat.update(assurer=module_entrepot.assurer_entrepot, fichier=fichier)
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
