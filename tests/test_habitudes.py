"""Comparaison à la normale horaire et repérage des déroutements probables."""

from __future__ import annotations

import pandas as pd
import pytest

from skytrace import habitudes

CDG = {"airport_id": 1, "latitude": 49.0097, "longitude": 2.5479}
LYS = {"airport_id": 2, "latitude": 45.7256, "longitude": 5.0811}
ORY = {"airport_id": 3, "latitude": 48.7233, "longitude": 2.3794}


def position(icao, lat, lon, *, phase="croisiere", alt=35000, callsign="AFR1"):
    return {
        "aircraft_icao24": icao,
        "callsign": callsign,
        "latitude": lat,
        "longitude": lon,
        "flight_phase": phase,
        "barometric_altitude_ft": alt,
    }


def test_distances_paris_lyon():
    d = habitudes.distances_km(
        pd.Series([CDG["latitude"]]).to_numpy(),
        pd.Series([CDG["longitude"]]).to_numpy(),
        pd.Series([LYS["latitude"]]).to_numpy(),
        pd.Series([LYS["longitude"]]).to_numpy(),
    )
    assert d[0, 0] == pytest.approx(406, rel=0.02)


def test_comparaison_monde():
    positions = pd.DataFrame(
        [position(f"a{i}", 0, 0) for i in range(90)] + [position("s", 0, 0, phase="sol")]
    )
    normales = pd.DataFrame(
        [
            {
                "zone": "monde",
                "airport_id": None,
                "normale": 100.0,
                "bas": 95.0,
                "haut": 110.0,
                "releves": 8,
            }
        ]
    )
    comparaison = habitudes.comparer_monde(positions, normales)
    assert comparaison.mesure == 90, "les appareils au sol ne comptent pas"
    assert comparaison.ecart == pytest.approx(-0.10)
    assert comparaison.verdict == "en dessous"


def test_aeroport_inhabituel_et_rattachement_au_plus_proche():
    aeroports = pd.DataFrame(
        [
            {**CDG, "zone": "aeroport", "normale": 20.0, "bas": 15.0, "haut": 26.0, "releves": 8},
            {**ORY, "zone": "aeroport", "normale": 2.0, "bas": 1.0, "haut": 4.0, "releves": 8},
        ]
    )
    # Deux appareils au sol a CDG seulement : bien en dessous de 20 d'habitude.
    positions = pd.DataFrame(
        [
            position("a", 49.01, 2.55, phase="sol", alt=None),
            position("b", 49.00, 2.54, phase="sol", alt=None),
            position("c", 49.00, 2.54, alt=35000),  # en croisiere au-dessus : ne compte pas
        ]
    )
    inhabituels = habitudes.aeroports_inhabituels(positions, aeroports)
    assert inhabituels["airport_id"].tolist() == [1], "ORY a une normale trop faible pour juger"
    assert inhabituels.iloc[0]["mesure"] == 2


def destinations(lignes):
    return pd.DataFrame(
        [
            {
                "callsign": cs,
                "airport_id": a["airport_id"],
                "airport_iata_code": iata,
                "airport_icao_code": iata,
                "airport_label": iata,
                "airport_municipality": iata,
                "latitude": a["latitude"],
                "longitude": a["longitude"],
                "jours": j,
                "jours_indicatif": total,
                "part": j / total,
            }
            for cs, a, iata, j, total in lignes
        ]
    )


AEROPORTS = pd.DataFrame([CDG, LYS, ORY])


def test_deroutement_probable_vers_lyon():
    # AFR1 atterrit d'habitude a CDG (9 jours sur 10) ; il est en approche de Lyon.
    positions = pd.DataFrame([position("a", 45.75, 5.05, phase="descente", alt=2500)])
    candidats = habitudes.candidats_deroutement(positions, AEROPORTS)
    resultat = habitudes.deroutements_probables(
        candidats, destinations([("AFR1", CDG, "CDG", 9, 10), ("AFR1", ORY, "ORY", 1, 10)])
    )
    assert resultat["callsign"].tolist() == ["AFR1"]
    assert resultat.iloc[0]["habituel_iata"] == "CDG"
    assert resultat.iloc[0]["eloignement_km"] > 300


@pytest.mark.parametrize(
    ("lignes", "raison"),
    [
        ([("AFR1", LYS, "LYS", 9, 10), ("AFR1", CDG, "CDG", 1, 10)], "Lyon est sa destination"),
        ([("AFR1", CDG, "CDG", 3, 3)], "habitude trop peu etablie"),
        (
            [("AFR1", CDG, "CDG", 5, 10), ("AFR1", ORY, "ORY", 5, 10)],
            "pas de destination dominante",
        ),
        ([], "indicatif jamais vu"),
    ],
)
def test_pas_de_deroutement(lignes, raison):
    positions = pd.DataFrame([position("a", 45.75, 5.05, phase="descente", alt=2500)])
    candidats = habitudes.candidats_deroutement(positions, AEROPORTS)
    assert habitudes.deroutements_probables(candidats, destinations(lignes)).empty, raison


def test_une_approche_toute_proche_de_la_destination_n_est_pas_un_deroutement():
    # En approche d'Orly alors qu'il va d'habitude a CDG, a 33 km : pas un deroutement.
    positions = pd.DataFrame([position("a", 48.72, 2.38, phase="descente", alt=2000)])
    candidats = habitudes.candidats_deroutement(positions, AEROPORTS)
    resultat = habitudes.deroutements_probables(
        candidats, destinations([("AFR1", CDG, "CDG", 10, 10)])
    )
    assert resultat.empty


def test_seuls_les_vols_en_approche_sont_candidats():
    positions = pd.DataFrame(
        [
            position("haut", 45.75, 5.05, phase="descente", alt=20000),
            position("montee", 45.75, 5.05, phase="montee", alt=2000),
            position("loin", 40.0, 0.0, phase="descente", alt=2000),
            position("oui", 45.75, 5.05, phase="descente", alt=2000),
        ]
    )
    assert habitudes.candidats_deroutement(positions, AEROPORTS)["aircraft_icao24"].tolist() == [
        "oui"
    ]


def test_confirmation_par_l_itineraire_publie():
    from skytrace.routes import Aeroport, Itineraire

    def ap(icao, a):
        return Aeroport(icao, icao, icao, None, None, a["latitude"], a["longitude"])

    nice = {"latitude": 43.6584, "longitude": 7.2159}
    marseille = {"icao_code": "LFML", "latitude": 43.4393, "longitude": 5.2214}
    deroute = {"habituel_icao": "LFMN"}
    paris_nice = Itineraire("AFR1", ap("LFPG", CDG), ap("LFMN", nice))

    # Paris-Nice, en approche de Marseille : sur le chemin, confirme.
    assert habitudes.confirme(deroute, paris_nice, marseille)
    # Sans itineraire publie, ou vers une autre destination : pas de confirmation.
    assert not habitudes.confirme(deroute, None, marseille)
    assert not habitudes.confirme({"habituel_icao": "LFLL"}, paris_nice, marseille)
    # En approche du DEPART publie : etape precedente d'un indicatif reutilise.
    assert not habitudes.confirme(deroute, paris_nice, {**CDG, "icao_code": "LFPG"})
    # Tres loin de la route (Lyon -> Brest n'est pas un degagement de Paris-Nice).
    brest = {"icao_code": "LFRB", "latitude": 48.4479, "longitude": -4.4185}
    assert not habitudes.confirme(deroute, paris_nice, brest)
