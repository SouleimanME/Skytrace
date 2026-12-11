"""Les couches du globe : indice carbone, aeroports, routes, reponse du copilote."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import duckdb
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

import ciel  # noqa: E402
import couches  # noqa: E402

REQUETES = [
    couches.REQUETE_CARBONE,
    couches.REQUETE_AEROPORTS,
    couches.REQUETE_ROUTES,
]


@pytest.mark.parametrize("requete", REQUETES)
def test_les_requetes_sont_du_texte_fixe(requete):
    # Rien du visiteur n'entre dans le SQL : ni parametre, ni gabarit.
    assert "?" not in requete
    assert "{" not in requete


@pytest.fixture
def entrepot():
    """Un entrepot minuscule, aux colonnes des marts lus par les couches."""
    con = duckdb.connect(":memory:")
    con.execute("set TimeZone = 'UTC'")
    con.execute("create schema marts")
    con.execute(
        "create table marts.fct_aircraft_positions as "
        "select timestamptz '2026-12-11 17:44:00+00' as snapshot_at"
    )
    con.execute(
        """
        create table marts.dim_airport as select * from (values
            (1, 'LFPG', 'CDG', 'Roissy', 49.0, 2.5),
            (2, 'EGLL', 'LHR', 'Londres', 51.5, -0.5),
            (3, 'LEMD', 'MAD', 'Madrid', 40.5, -3.6),
            (4, 'XXXX', null, null, null, null)
        ) t(airport_id, icao_code, iata_code, municipality, latitude, longitude)
        """
    )
    con.execute(
        """
        create table marts.fct_flights as select * from (values
            (1, 2, timestamptz '2026-12-11 10:00:00+00'),
            (2, 1, timestamptz '2026-12-11 11:00:00+00'),
            (1, 2, timestamptz '2026-12-10 11:00:00+00'),
            (1, 3, timestamptz '2026-12-11 12:00:00+00'),
            (1, 1, timestamptz '2026-12-11 12:00:00+00'),
            (1, 3, timestamptz '2026-11-01 12:00:00+00'),
            (null, 3, timestamptz '2026-12-11 12:00:00+00')
        ) t(departure_airport_id, arrival_airport_id, first_seen)
        """
    )
    con.execute(
        """
        create table marts.fct_airport_activity as select * from (values
            (1, timestamptz '2026-12-11 17:00:00+00', 40),
            (1, timestamptz '2026-12-11 16:00:00+00', 30),
            (2, timestamptz '2026-12-11 17:00:00+00', 50),
            (3, timestamptz '2026-12-09 17:00:00+00', 99),
            (4, timestamptz '2026-12-11 17:00:00+00', 10)
        ) t(airport_id, activity_hour, distinct_aircraft)
        """
    )
    con.execute(
        """
        create table marts.fct_efficacite_compagnies as select * from (values
            ('AFR', 'monocouloir', 92.4, true),
            ('AFR', 'gros_porteur', 108.0, true),
            ('RYR', 'monocouloir', 95.8, false)
        ) t(airline_icao, aircraft_category, indice_efficacite, classable)
        """
    )
    yield con
    con.close()


def test_les_liaisons_confondent_les_deux_sens(entrepot):
    routes = couches.charge_routes(entrepot.execute(couches.REQUETE_ROUTES).df())
    # Roissy-Londres : trois vols dans la semaine, les deux sens confondus ;
    # le vol d'un mois et le tour de piste (meme aeroport) ne comptent pas.
    assert routes[0]["vols"] == 3
    assert {routes[0]["de"], routes[0]["vers"]} == {"Roissy", "Londres"}
    assert [r["vols"] for r in routes] == [3, 1]


def test_les_aeroports_cumulent_leurs_dernieres_24_heures(entrepot):
    aeroports = couches.charge_aeroports(entrepot.execute(couches.REQUETE_AEROPORTS).df())
    # Roissy 70, Londres 50 ; Madrid est trop ancien ; l'aeroport sans
    # coordonnees est ecarte.
    assert aeroports["n"] == [70, 50]
    assert aeroports["lat"] == [49.0, 51.5]


def test_seules_les_compagnies_classees_ont_un_indice(entrepot):
    indices = couches.indices_carbone(entrepot.execute(couches.REQUETE_CARBONE).df())
    assert indices == {("AFR", "monocouloir"): 92.4, ("AFR", "gros_porteur"): 108.0}


def test_la_categorie_vient_du_seed_dbt():
    categories = couches.categories_types()
    assert categories["A320"] == "monocouloir"
    assert categories["B77W"] == "gros_porteur"
    assert categories["AT72"] == "turbopropulseur"


def test_l_indice_d_un_avion_est_celui_de_sa_compagnie_pour_sa_categorie():
    indices = {("AFR", "monocouloir"): 92.4, ("AFR", "gros_porteur"): 108.0}
    positions = pd.DataFrame(
        {
            "airline_icao": ["AFR", "AFR", "AFR", None, "XYZ", "afr "],
            "aircraft_type": ["A320", "B77W", "C172", "A320", "A320", None],
        }
    )
    # Un A320 et un 777 d'Air France n'ont pas le meme indice ; un Cessna,
    # un avion sans compagnie ou d'une compagnie non classee n'en ont pas.
    assert couches.co2_par_avion(positions, indices) == [92, 108, 0, 0, 0, 0]


def test_sans_indice_aucun_avion_n_est_colore():
    positions = pd.DataFrame({"airline_icao": ["AFR"], "aircraft_type": ["A320"]})
    assert couches.co2_par_avion(positions, {}) == [0]
    assert couches.co2_par_avion(pd.DataFrame({"x": [1, 2]}), {("AFR", "a"): 1.0}) == [0, 0]


def test_un_indice_aberrant_est_borne():
    positions = pd.DataFrame({"airline_icao": ["AFR", "AFR"], "aircraft_type": ["A320", "B77W"]})
    indices = {("AFR", "monocouloir"): 0.2, ("AFR", "gros_porteur"): 9000.0}
    assert couches.co2_par_avion(positions, indices) == [1, 300]


def test_les_coordonnees_hors_du_globe_sont_ecartees():
    table = pd.DataFrame(
        {
            "latitude": [48.0, 91.0, math.nan, 10.0, 12.0],
            "longitude": [2.0, 0.0, 1.0, 200.0, 3.0],
            "avions": [5, 5, 5, 5, 0],
        }
    )
    assert couches.charge_aeroports(table) == {"lat": [48.0], "lon": [2.0], "n": [5]}


def test_une_liaison_invalide_est_ecartee_et_les_noms_tronques():
    table = pd.DataFrame(
        {
            "vols": [10, 5],
            "lat_a": [48.0, 95.0],
            "lon_a": [2.0, 0.0],
            "ville_a": ["x" * 80, "A"],
            "lat_b": [51.0, 10.0],
            "lon_b": [0.0, 10.0],
            "ville_b": [None, "B"],
        }
    )
    routes = couches.charge_routes(table)
    assert len(routes) == 1
    assert len(routes[0]["de"]) == 40
    assert routes[0]["vers"] == ""


def test_le_copilote_ne_transmet_que_des_identifiants_valides():
    table = pd.DataFrame(
        {
            "aircraft_icao24": [
                "3c6444",
                "3C6444",
                "'); drop table x; --",
                "<img src=x>",
                None,
                "abc12g",
                "4ca7b5",
            ],
            "latitude": [40.0] * 7,
            "longitude": [-3.0] * 7,
        }
    )
    cibles = couches.cibles_copilote([table], "Les vols au-dessus de l'Espagne")
    assert cibles["avions"] == ["3c6444", "4ca7b5"]
    # Une table d'avions donne des avions, pas des lieux en double.
    assert cibles["points"] == []


def test_le_copilote_marque_des_lieux_bornes():
    table = pd.DataFrame({"Latitude": [40.4, 120.0, None], "LONGITUDE": [-3.7, 0.0, 1.0]})
    cibles = couches.cibles_copilote([table], "  Les aeroports de Madrid  ")
    assert cibles["points"] == [[40.4, -3.7]]
    assert cibles["titre"] == "Les aeroports de Madrid"


def test_une_reponse_sans_avion_ni_lieu_ne_change_pas_le_globe():
    assert couches.cibles_copilote([], "?") is None
    assert couches.cibles_copilote([pd.DataFrame({"n": [3]}), None], "?") is None


def test_le_copilote_est_limite_et_son_titre_tronque():
    icaos = [f"{k:06x}" for k in range(1000)]
    cibles = couches.cibles_copilote([pd.DataFrame({"icao24": icaos})], "q" * 500)
    assert len(cibles["avions"]) == couches.SURLIGNE_MAX
    assert len(cibles["titre"]) == 120


def test_la_charge_utile_porte_les_couches():
    positions = pd.DataFrame(
        {
            "aircraft_icao24": ["3c6444"],
            "longitude": [2.0],
            "latitude": [48.0],
            "heading_deg": [90.0],
            "ground_speed_kt": [450.0],
            "barometric_altitude_ft": [35000.0],
            "callsign": ["AFR123"],
            "aircraft_type": ["A320"],
            "airline_icao": ["AFR"],
        }
    )
    utile = ciel.charge_utile(
        positions,
        1,
        "11 déc.",
        co2=[92],
        aeroports={"lat": [], "lon": [], "n": []},
        routes=[],
        surligne=None,
    )
    assert utile["co2"] == [92]
    assert utile["aeroports"] == {"lat": [], "lon": [], "n": []}
    assert utile["routes"] == []
    assert utile["surligne"] is None


def test_la_requete_du_globe_lit_la_compagnie():
    assert "a.airline_icao" in ciel.REQUETE


def _page_reponse(dossier: str) -> None:
    """Une reponse du copilote relue, avec le bouton vers le globe."""
    import sys

    import pandas as pd
    import streamlit as st

    sys.path.insert(0, dossier)
    import copilote

    from skytrace.agent.tools import Artifact

    table = pd.DataFrame({"aircraft_icao24": ["3c6444", "<script>", "4ca7b5"]})
    tour = {
        "question": "Les vols au-dessus de l'Espagne",
        "answer": "Deux avions.",
        "steps": [
            {
                "name": "run_sql",
                "arguments": {"sql": "select 1"},
                "is_error": False,
                "content": "",
                "elapsed_ms": 3.0,
                "artifact": Artifact(kind="table", frame=table),
            }
        ],
    }
    copilote.render_turn(tour, None, lambda cibles: st.session_state.update(envoye=cibles), cle="0")


def test_une_reponse_du_copilote_part_vers_le_globe():
    from streamlit.testing.v1 import AppTest

    dossier = str(Path(__file__).resolve().parents[1] / "dashboard")
    page = AppTest.from_function(_page_reponse, args=(dossier,)).run()
    assert not page.exception
    bouton = next(b for b in page.button if b.label.startswith("Voir sur le globe"))
    assert bouton.label == "Voir sur le globe (2 avions)"
    bouton.click().run()
    assert page.session_state["envoye"]["avions"] == ["3c6444", "4ca7b5"]
