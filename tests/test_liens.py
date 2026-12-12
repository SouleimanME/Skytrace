"""Les liens partageables : une adresse est ecrite par n'importe qui."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "dashboard"))

import ciel  # noqa: E402
import hall  # noqa: E402
import liens  # noqa: E402
import pays  # noqa: E402


def test_les_parametres_connus_sont_lus():
    lu = liens.lire(
        {"avion": " 3944ED ", "cherche": "Air France", "onglet": "carbone", "utm_source": "cv"}
    )
    assert lu == {"avion": "3944ed", "cherche": "Air France", "onglet": "carbone"}


@pytest.mark.parametrize(
    "parametres",
    [
        {"avion": "3944ed' or 1=1 --"},
        {"avion": "zzzzzz"},
        {"cherche": "<script>alert(1)</script>"},
        {"cherche": "a" * 61},
        {"pays": "France\nX"},
        {"compagnie": "   "},
        {"phase": 'x" onload="y'},
        {},
    ],
)
def test_une_valeur_mal_formee_est_ignoree(parametres):
    assert liens.lire(parametres) == {}


def test_c_est_la_valeur_de_la_page_qui_est_rendue():
    """Jamais celle du lien : un filtre inconnu ne s'affiche donc pas."""
    assert liens.retrouver("allemagne", ["France", "Germany"], pays.en_francais) == "Germany"
    assert liens.retrouver("GERMANY", ["France", "Germany"], pays.en_francais) == "Germany"
    assert liens.retrouver("airfrance", ["KLM", "Air France"]) == "Air France"
    assert liens.retrouver("Site pirate", ["France"]) is None
    assert liens.retrouver(None, ["France"]) is None
    assert liens.retrouver("", ["France"]) is None


def test_tout_onglet_s_ouvre_par_son_nom_sans_majuscule():
    for onglet in hall.ONGLETS:
        assert liens.retrouver(onglet.lower(), hall.ONGLETS) == onglet


def test_ce_que_l_adresse_ecrit_se_relit():
    libelles = {"origin_country": pays.en_francais}
    ecrit = liens.decrire({"origin_country": "Germany", "airline_name": "Air France"}, libelles)
    assert ecrit == {"compagnie": "Air France", "pays": "Allemagne"}
    assert liens.lire(ecrit) == ecrit


def test_le_navigateur_remplace_l_adresse_sans_l_empiler():
    """`pushState` ajouterait une etape au bouton Precedent a chaque clic."""
    assert "replaceState" in liens.JS and "pushState" not in liens.JS
    assert "innerHTML" not in liens.JS and "__" not in liens.JS
    assert re.search(r'const CLES = \["avion", "cherche", "onglet"', liens.JS)


def test_le_globe_annonce_et_relit_l_avion_et_la_recherche():
    assert "skytrace:lien" in ciel.JS and "skytrace:lien" in hall.NAVIGATION_JS
    assert "ids.includes(lien.avion)" in ciel.JS
