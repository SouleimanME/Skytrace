"""L'avion qui decolle : il dit la verite sur l'avancement, ou ne dit rien."""

from __future__ import annotations

import contextlib
import re

import pytest

from socle import chargement


class FauxStreamlit:
    """Garde ce que chaque zone a affiche, dans l'ordre ; None quand elle est videe."""

    def __init__(self):
        self.affiches: list[str | None] = []

    def empty(self):
        return self

    @contextlib.contextmanager
    def container(self, key):
        yield

    def markdown(self, corps, unsafe_allow_html=False):
        self.affiches.append(corps)


@pytest.fixture
def ecran(monkeypatch):
    faux = FauxStreamlit()
    zone_empty = lambda: faux.affiches.append(None)  # noqa: E731
    zone = type(
        "Zone", (), {"markdown": staticmethod(faux.markdown), "empty": staticmethod(zone_empty)}
    )
    monkeypatch.setattr(faux, "empty", lambda: zone)
    monkeypatch.setattr(chargement, "st", faux)
    return faux.affiches


def _hauteur(dessin: str) -> int:
    return int(re.search(r"bottom:(\d+)px", dessin).group(1))


def test_l_avion_roule_puis_decolle():
    hauteurs = [_hauteur(chargement.piste("x", p / 20)) for p in range(21)]
    assert hauteurs == sorted(hauteurs)
    assert hauteurs[0] == hauteurs[int(20 * chargement.ROTATION)], "il roule d'abord"
    assert hauteurs[-1] > hauteurs[0] + 40, "puis il s'envole"


@pytest.mark.parametrize(("part", "annonce"), [(-1, 0), (0.426, 43), (1, 100), (7, 100)])
def test_l_avancement_annonce_reste_entre_0_et_100(part, annonce):
    assert f'aria-valuenow="{annonce}"' in chargement.piste("x", part)


def test_sans_avancement_connu_rien_n_est_pretendu():
    dessin = chargement.piste("Préparation")
    assert "continu" in dessin
    assert "aria-valuenow" not in dessin
    assert 'role="progressbar"' in dessin


def test_un_libelle_est_echappe():
    assert "<script>" not in chargement.piste("<script>", 0.5, "<script>")


def test_le_telechargement_montre_les_octets(ecran):
    class Fond:
        total = 300_000_000
        recu = 0
        en_cours = True

        def attendre(self, _pas):
            self.en_cours = self.recu < self.total
            self.recu += 150_000_000

    chargement.suivre_le_telechargement(Fond(), attendre=True)
    assert "0 Mo sur 300" in ecran[0]
    assert "150 Mo sur 300" in ecran[1]
    assert "vérification" in ecran[2]
    assert ecran[-1] is None, "la zone est rendue vide"


def test_rien_a_attendre_rien_a_montrer(ecran):
    fond = type("Fond", (), {"en_cours": True})()
    chargement.suivre_le_telechargement(fond, attendre=False)
    assert ecran == [None]


def test_l_attente_disparait_meme_apres_une_erreur(ecran):
    with pytest.raises(ValueError), chargement.attente("Calcul"):
        raise ValueError
    assert ecran[-1] is None


def test_la_page_se_compose_section_par_section(ecran):
    faites = []
    with chargement.Composition(2, visible=True) as page:
        page.section("Globe", faites.append, "globe")
        page.section("Radar", faites.append, "radar")
    assert faites == ["globe", "radar"]
    assert "1 sur 2" in ecran[0]
    assert 'aria-valuenow="0"' in ecran[0], "rien n'est fait quand la premiere commence"
    assert 'aria-valuenow="50"' in ecran[1]
    assert "envol" in ecran[-1]


def test_aux_passages_suivants_le_bandeau_se_tait(ecran):
    with chargement.Composition(1, visible=False) as page:
        page.section("Globe", lambda: None)
    assert ecran == [None]


def test_le_total_annonce_est_le_nombre_de_sections():
    """Un bandeau qui finit a « 20 sur 23 », ou a « 24 sur 23 », mentirait."""
    import ast
    import inspect

    import hall
    from vues import accueil

    arbre = ast.parse(inspect.getsource(accueil._render_body))
    directes = [
        n
        for n in ast.walk(arbre)
        if isinstance(n, ast.Call)
        and ast.unparse(n.func) == "page.section"
        and isinstance(n.args[0], ast.Constant)
    ]
    assert len(directes) == accueil.SECTIONS_DE_TETE
    assert len(accueil.SECTIONS) == len(hall.ONGLETS)
