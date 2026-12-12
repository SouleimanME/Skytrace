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
    assert direct.erreur == "OpenSky ne répond pas"


def test_le_direct_ne_prend_que_la_moitie_du_quota(settings, monkeypatch):
    monkeypatch.delenv("SKYTRACE_LIVE_CREDIT_BUDGET", raising=False)
    assert live.budget_direct(settings) == settings.resolved_credit_budget // 2
    monkeypatch.setenv("SKYTRACE_LIVE_CREDIT_BUDGET", "100")
    assert live.budget_direct(settings) == 100


# -- La page n'attend jamais OpenSky ------------------------------------------
# Le 10 decembre 2026, OpenSky ne repondait plus au serveur du tableau de bord :
# la page s'arretait sous la carte plus de quatre minutes, le temps que le
# client epuise ses tentatives. `LecteurDirect` lit en tache de fond.


def _direct(lu_le="2026-12-10T16:00"):
    return live.Direct(positions=pd.DataFrame({"x": [1]}), lu_le=lu_le)


def test_une_lecture_lente_ne_bloque_pas_la_page():
    import threading
    import time

    libere = threading.Event()

    def lente():
        libere.wait(5)
        return _direct()

    lecteur = live.LecteurDirect(lente)
    debut = time.monotonic()
    assert lecteur.obtenir(100, attente_s=0.2) is None
    assert time.monotonic() - debut < 1
    libere.set()
    assert lecteur.obtenir(100, attente_s=2) is not None


def test_une_seule_lecture_par_tranche_pour_tous():
    appels = []
    lecteur = live.LecteurDirect(lambda: appels.append(1) or _direct())
    for _ in range(5):
        assert lecteur.obtenir(100, attente_s=1) is not None
    assert len(appels) == 1
    lecteur.obtenir(101, attente_s=1)
    assert len(appels) == 2


def test_une_lecture_bloquee_n_en_empile_pas_d_autres():
    import threading

    libere = threading.Event()
    appels = []

    def bloquee():
        appels.append(1)
        libere.wait(5)
        return _direct()

    lecteur = live.LecteurDirect(bloquee)
    for tranche in (100, 101, 102):
        lecteur.obtenir(tranche, attente_s=0.05)
    assert len(appels) == 1
    libere.set()


def test_pendant_la_lecture_suivante_la_precedente_reste_affichee():
    import threading

    sorties = iter([_direct("16:00"), None])
    libere = threading.Event()

    def lire():
        valeur = next(sorties)
        if valeur is None:
            libere.wait(5)
            return _direct("16:02")
        return valeur

    lecteur = live.LecteurDirect(lire, fraicheur=2)
    assert lecteur.obtenir(100, attente_s=1).lu_le == "16:00"
    assert lecteur.obtenir(101, attente_s=0.05).lu_le == "16:00"
    # Trop vieille pour passer pour du direct : on laisse la page se replier.
    assert lecteur.obtenir(103, attente_s=0.05) is None
    libere.set()


def test_une_panne_de_la_lecture_rend_un_echec_sans_lever():
    def en_panne():
        raise RuntimeError("boum")

    direct = live.LecteurDirect(en_panne).obtenir(100, attente_s=1)
    assert direct is not None and direct.positions is None


def test_le_direct_echoue_vite(monkeypatch, tmp_path):
    """Pas les 4 tentatives de 30 s du collecteur : la tranche suivante retentera."""
    vus = {}

    class FauxClient:
        def __init__(self, settings, ledger):
            vus["tentatives"] = settings.max_retries
            vus["delai"] = settings.request_timeout

        def __enter__(self):
            raise ConnectionError("injoignable")

        def __exit__(self, *_):
            return False

    import skytrace.opensky.client as client
    from skytrace.config import Settings

    monkeypatch.setattr(client, "OpenSkyClient", FauxClient)
    settings = Settings(SKYTRACE_DATA_DIR=str(tmp_path))
    direct = live.lire(settings)
    assert direct.positions is None
    assert vus == {"tentatives": live.TENTATIVES_DIRECT, "delai": live.DELAI_DIRECT_S}
    assert live.TENTATIVES_DIRECT * live.DELAI_DIRECT_S <= 30
