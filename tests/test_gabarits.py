"""La taille reelle des appareils : ce qui dessine un A380 plus grand qu'un Cessna."""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

import ciel  # noqa: E402
import gabarits  # noqa: E402


def test_les_tailles_sont_vraisemblables():
    # Du plus petit ULM au plus grand avion de ligne, en metres.
    for type_, metres in gabarits.ENVERGURES.items():
        assert 6 <= metres <= 90, type_
    for type_, metres in gabarits.ROTORS.items():
        assert 6 <= metres <= 25, type_


def test_un_type_est_avion_ou_helicoptere_jamais_les_deux():
    assert not set(gabarits.ENVERGURES) & set(gabarits.ROTORS)


def test_les_codes_sont_des_types_oaci():
    for type_ in [*gabarits.ENVERGURES, *gabarits.ROTORS]:
        assert type_ == type_.upper() and 2 <= len(type_) <= 4, type_


@pytest.mark.parametrize(
    "type_, attendu",
    [
        ("A388", 798),
        ("a320", 358),
        (" B77W ", 648),
        ("R44", -101),
        ("ZZZZ", 0),
        ("", 0),
        (None, 0),
        (float("nan"), 0),
    ],
)
def test_le_gabarit_code_la_taille_pour_le_navigateur(type_, attendu):
    assert gabarits.gabarit(type_) == attendu


def test_l_ordre_des_tailles_est_le_bon():
    g = gabarits.gabarit
    assert g("A388") > g("B77W") > g("A320") > g("CRJ9") > g("C172") > 0


def test_le_globe_recoit_le_type_et_la_taille():
    positions = pd.DataFrame(
        [
            ("4ca7b5", 2.0, 48.0, 90, 450, 37000, "AFR1", "A388"),
            ("4ca7b6", 3.0, 49.0, 90, 120, 1500, "FHABC", "R44"),
            ("4ca7b7", 4.0, 50.0, 90, 300, 20000, "XYZ1", None),
        ],
        columns=[
            "aircraft_icao24",
            "longitude",
            "latitude",
            "heading_deg",
            "ground_speed_kt",
            "barometric_altitude_ft",
            "callsign",
            "aircraft_type",
        ],
    )
    utile = ciel.charge_utile(positions, 3, "")
    assert utile["typ"] == ["A388", "R44", ""]
    assert utile["env"] == [798, -101, 0]


def test_la_requete_du_globe_joint_le_registre():
    assert "marts.dim_aircraft" in ciel.REQUETE
    assert "left join" in ciel.REQUETE
