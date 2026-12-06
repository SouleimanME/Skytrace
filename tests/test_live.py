"""Trafic en direct : conversion des vecteurs OpenSky et repli sur panne."""

from __future__ import annotations

import pandas as pd
import pytest

from skytrace import live

INSTANT = 1_765_000_000


def vecteur(icao, *, sol=False, taux=0.0, age=1, squawk=None, callsign="AFR470  "):
    # Ordre des champs de /states/all (voir opensky.schema).
    return [
        icao, callsign, "France", INSTANT - age, INSTANT, 2.5, 49.0, 10000.0,
        sol, 250.0, 125.0, taux, None, 10100.0, squawk, False, 0, 4,
    ]  # fmt: skip


def test_conversion_unites_et_phases():
    positions, ecartees = live.vers_positions(
        [
            vecteur("39A0D1", taux=0.2),
            vecteur("39a0d2", taux=5),
            vecteur("39a0d3", taux=-5),
            vecteur("39a0d4", sol=True),
            vecteur("39a0d5", taux=None, squawk="7700"),
            vecteur("39a0d6", age=900),
        ],
        INSTANT,
    )
    assert ecartees == 1, "une position vieille de 15 minutes n'a rien a faire en direct"
    assert positions["flight_phase"].tolist() == [
        "croisiere", "montee", "descente", "sol", "inconnu",
    ]  # fmt: skip
    premiere = positions.iloc[0]
    assert premiere["aircraft_icao24"] == "39a0d1"
    assert premiere["callsign"] == "AFR470"
    assert premiere["barometric_altitude_ft"] == pytest.approx(32808, rel=1e-3)
    assert premiere["ground_speed_kt"] == pytest.approx(486, rel=1e-2)
    assert positions.iloc[4]["emergency_kind"] == "urgence generale"
    assert pd.isna(positions.iloc[0]["emergency_kind"])


def test_une_panne_rend_un_repli_et_ne_leve_pas(settings, monkeypatch):
    class Panne:
        def __init__(self, *a, **k):
            raise RuntimeError("hors ligne")

    monkeypatch.setattr("skytrace.opensky.client.OpenSkyClient", Panne)
    direct = live.lire(settings)
    assert direct.positions is None
    assert direct.erreur == "OpenSky ne repond pas"


def test_le_direct_ne_prend_que_la_moitie_du_quota(settings, monkeypatch):
    monkeypatch.delenv("SKYTRACE_LIVE_CREDIT_BUDGET", raising=False)
    assert live.budget_direct(settings) == settings.resolved_credit_budget // 2
    monkeypatch.setenv("SKYTRACE_LIVE_CREDIT_BUDGET", "100")
    assert live.budget_direct(settings) == 100
