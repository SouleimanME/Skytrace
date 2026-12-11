"""Le ciel rejoue : ce que le navigateur recoit pour animer le premier ecran."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

import ciel  # noqa: E402


def _positions(*lignes):
    return pd.DataFrame(
        lignes,
        columns=[
            "longitude",
            "latitude",
            "heading_deg",
            "ground_speed_kt",
            "barometric_altitude_ft",
            "callsign",
        ],
    )


def test_charge_utile_compacte_et_alignee():
    utile = ciel.charge_utile(
        _positions((2.3456, 48.8567, 90.4, 450.6, 37000.0, "AFR123  ")), 1, "11 déc."
    )
    assert utile["n"] == 1
    assert utile["lon"] == [2.35] and utile["lat"] == [48.86]
    assert utile["cap"] == [90] and utile["vit"] == [451] and utile["alt"] == [37000]
    assert utile["ind"] == ["AFR123"]
    assert utile["acceleration"] == ciel.ACCELERATION


def test_valeurs_manquantes_n_inventent_pas_de_mouvement():
    utile = ciel.charge_utile(
        _positions((10.0, 50.0, float("nan"), None, None, None)), 1, "11 déc."
    )
    # Cap et vitesse inconnus : l'avion reste ou il a ete mesure.
    assert utile["cap"] == [0] and utile["vit"] == [0]
    assert utile["alt"] == [-1]
    assert utile["ind"] == [""]


def test_cap_ramene_dans_le_cercle():
    utile = ciel.charge_utile(_positions((0.0, 0.0, 360.0, 100, 1000, "X")), 1, "")
    assert utile["cap"] == [0]


def test_le_script_n_ecrit_jamais_de_html_venu_des_donnees():
    # Les indicatifs viennent d'OpenSky : textContent seulement.
    assert "innerHTML" not in ciel.JS
    assert "insertAdjacentHTML" not in ciel.JS


def test_l_instant_du_releve_place_le_soleil():
    positions = _positions((0.0, 0.0, 0, 0, 0, "X"))
    assert ciel.charge_utile(positions, 1, "", instant=1765471440.4)["t"] == 1765471440
    # Sans instant valable, pas de nuit inventee.
    assert ciel.charge_utile(positions, 1, "")["t"] is None
    assert ciel.charge_utile(positions, 1, "", instant=float("nan"))["t"] is None
