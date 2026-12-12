"""La recherche par nom : compagnie, exploitant ou constructeur."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd
import pytest

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "dashboard"))

import ciel  # noqa: E402
import hall  # noqa: E402
import pays  # noqa: E402
import recherche  # noqa: E402


@pytest.fixture
def positions() -> pd.DataFrame:
    return pd.DataFrame(
        [
            ("AFR470", "Air France", "Air France", "AIR FRANCE", "Airbus"),
            ("HOP12A", "HOP!", "Air France Hop", None, "Embraer"),
            ("N900EX", None, None, "NetJets", "Dassault Aviation"),
            ("ACA8", "Air Canada", "Air Canada", None, "Boeing"),
            (None, None, None, None, None),
        ],
        columns=["callsign", "compagnie_du_vol", "airline_name", "operator", "manufacturer"],
    )


@pytest.mark.parametrize(
    ("saisie", "attendus"),
    [
        ("AirFrance", [0, 1]),
        ("air france", [0, 1]),
        ("AIR-FRANCE", [0, 1]),
        ("Dassault", [2]),
        ("dassault aviation", [2]),
        ("canada", [3]),
        # « ana » est dans « Canada », mais pas au debut d'un mot.
        ("ana", []),
        ("AFR", [0]),
        ("afr470", [0]),
        ("inconnue", []),
    ],
)
def test_on_trouve_comme_on_ecrit(positions, saisie, attendus):
    assert list(positions.index[recherche.masque(positions, saisie)]) == attendus


@pytest.mark.parametrize(
    "saisie",
    [
        None,
        12,
        "",
        " ",
        "a",
        "' or 1=1 --",
        "<script>alert(1)</script>",
        "%",
        "_",
        ".*",
        "(",
        "é" * 900,
    ],
)
def test_une_saisie_vide_ou_hostile_ne_trouve_rien_et_ne_leve_pas(positions, saisie):
    assert not recherche.masque(positions, saisie).any()


def test_la_compagnie_du_vol_vient_de_l_indicatif():
    indicatifs = pd.Series(["AFR470", "AFRO", "N123AB", None, "ZZZ1"])
    trouvees = recherche.compagnies_du_vol(indicatifs, {"AFR": "Air France"})
    assert trouvees[0] == "Air France"
    assert trouvees[1:].isna().all()


def test_un_meme_nom_n_est_propose_qu_une_fois(positions):
    noms = recherche.noms_presents(positions)
    assert [n for n in noms if recherche.normaliser(n) == "airfrance"] == ["Air France"]
    assert noms["Air France"] == "compagnie"
    assert noms["Dassault Aviation"] == "constructeur"


def test_l_index_du_globe_rend_les_noms_de_chaque_avion(positions):
    index = recherche.index_des_noms(positions)
    assert len(index["qui"]) == len(positions)
    noms = [[index["noms"][k][0] for k in index["lots"][lot]] for lot in index["qui"]]
    assert noms[0] == ["Air France", "AIR FRANCE", "Airbus"]
    assert noms[2] == ["NetJets", "Dassault Aviation"]
    assert noms[4] == []
    assert recherche.index_des_noms(positions.head(0)) is None


def test_les_textes_du_navigateur_ne_deviennent_jamais_du_html():
    """Le texte saisi et les noms recus passent par `textContent`."""
    for script in (ciel.JS, hall._NAVIGATION_JS):
        assert not re.search(
            r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(", script
        )


def test_la_palette_remet_la_recherche_au_globe():
    for script in (ciel.JS, hall._NAVIGATION_JS):
        assert "skytrace:recherche" in script and "window.skytraceRecherche" in script
    assert "removeEventListener('skytrace:recherche'" in ciel.JS


def test_les_pays_sont_en_francais_et_ranges_sans_accent():
    assert pays.en_francais("Germany") == "Allemagne"
    assert pays.en_francais("Atlantide") == "Atlantide"
    assert pays.en_francais(None) is None
    noms = sorted(["Égypte", "Zambie", "Espagne", "Danemark"], key=pays.cle_de_tri)
    assert noms == ["Danemark", "Égypte", "Espagne", "Zambie"]
