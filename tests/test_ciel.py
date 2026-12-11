"""Le ciel rejoue : ce que le navigateur recoit pour animer le premier ecran."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "dashboard"))

import ciel  # noqa: E402


def _positions(*lignes):
    # L'identifiant OACI en tete, cree d'apres le rang de la ligne.
    lignes = [(f"{i:06x}", *ligne) for i, ligne in enumerate(lignes)]
    return pd.DataFrame(
        lignes,
        columns=[
            "aircraft_icao24",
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
    assert utile["id"] == ["000000"]
    assert utile["acceleration"] == ciel.ACCELERATION
    # Ni timelapse ni fiche tant que le visiteur ne les demande pas.
    assert utile["temps"] is None and utile["fiche"] is None
    assert utile["temps_dispo"] is False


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


# -- Ce que le navigateur envoie -------------------------------------------


@pytest.mark.parametrize(
    "valeur, attendu",
    [
        ("4ca7b5", "4ca7b5"),
        (" 4CA7B5 ", "4ca7b5"),
        ("4ca7b", None),
        ("4ca7b5a", None),
        ("4ca7g5", None),
        ("'; drop table x; --", None),
        ("4ca7b5\n", "4ca7b5"),
        ("4ca7b5\nx", None),
        (None, None),
        (123456, None),
        (["4ca7b5"], None),
    ],
)
def test_seul_un_identifiant_oaci_atteint_une_requete(valeur, attendu):
    assert ciel.icao_valide(valeur) == attendu


def test_les_requetes_du_visiteur_sont_parametrees():
    # L'identifiant entre par des `?`, jamais compose dans le texte SQL.
    assert ciel.REQUETE_FICHE.count("?") == 2
    assert ciel.REQUETE_PISTE.count("?") == 1
    for requete in (ciel.REQUETE, ciel.REQUETE_TEMPS, ciel.REQUETE_TEMPS_DISPO):
        assert "?" not in requete and "{" not in requete


def test_l_echantillon_du_timelapse_est_celui_annonce():
    assert f"% {ciel.ECHANTILLON} = 0" in ciel.REQUETE_TEMPS


# -- Le timelapse --------------------------------------------------------------


def _decoder(b64, type_):
    return np.frombuffer(base64.b64decode(b64), dtype=type_)


def _lignes_temps():
    t0, t1 = pd.Timestamp("2026-12-11 10:00", tz="UTC"), pd.Timestamp("2026-12-11 11:00", tz="UTC")
    return pd.DataFrame(
        [
            (t1, 900, "aaaaaa", 2.5, 48.75, 36000.0),
            (t0, 800, "aaaaaa", 2.0, 48.5, 35000.0),
            (t0, 800, "bbbbbb", -179.99, -33.333, float("nan")),
            (t1, 900, "cccccc", 10.0, 50.0, 70000000.0),
        ],
        columns=[
            "snapshot_at",
            "n",
            "aircraft_icao24",
            "longitude",
            "latitude",
            "barometric_altitude_ft",
        ],
    )


def test_le_timelapse_voyage_en_entiers_de_seize_bits():
    temps = ciel.charge_temps(_lignes_temps())
    debut = int(pd.Timestamp("2026-12-11 10:00", tz="UTC").timestamp())
    assert temps["heures"] == [debut, debut + 3600]
    assert temps["n"] == [800, 900]
    assert temps["debuts"] == [0, 2, 4]
    ids = _decoder(temps["id"], "<u2")
    # Le meme avion garde le meme numero d'une heure a l'autre.
    assert ids[0] == ids[2] and len(set(ids.tolist())) == 3
    assert _decoder(temps["lon"], "<i2").tolist() == [200, -17999, 250, 1000]
    assert _decoder(temps["lat"], "<i2").tolist() == [4850, -3333, 4875, 5000]
    # Altitude inconnue : 65535 ; aberrante : bornee, pas de debordement.
    assert _decoder(temps["alt"], "<u2").tolist() == [350, 65535, 360, 65534]


def test_un_seul_releve_ne_fait_pas_de_timelapse():
    lignes = _lignes_temps()
    seul = ciel.charge_temps(lignes[lignes["n"] == 800])
    assert seul["heures"] == [] and seul["debuts"] == [0]
    assert ciel.charge_temps(lignes.iloc[0:0])["heures"] == []


def test_la_requete_du_timelapse_garde_un_releve_complet_par_heure():
    con = duckdb.connect()
    con.execute("create schema marts")
    con.execute(
        """
        create table marts.fct_aircraft_positions as
        select * from (values
            (timestamp '2026-12-11 10:05', 'a1', 1.0, 1.0, 1000.0, false, false),
            (timestamp '2026-12-11 10:05', 'a2', 1.0, 1.0, 1000.0, false, false),
            (timestamp '2026-12-11 10:25', 'a1', 2.0, 2.0, 1000.0, false, false),
            (timestamp '2026-12-11 11:05', 'a1', 3.0, 3.0, 1000.0, false, false),
            (timestamp '2026-12-11 11:05', 'a3', 3.0, 3.0, 1000.0, true,  false)
        ) t(snapshot_at, aircraft_icao24, longitude, latitude,
            barometric_altitude_ft, is_on_ground, is_position_stale)
        """
    )
    lignes = con.execute(ciel.REQUETE_TEMPS.replace(f"% {ciel.ECHANTILLON} = 0", "% 1 = 0")).df()
    # A 10 h, le releve de 10:05 (deux avions) l'emporte sur celui de 10:25.
    releves = lignes.groupby("snapshot_at")["n"].first()
    assert [str(t)[11:16] for t in releves.index] == ["10:05", "11:05"]
    assert releves.tolist() == [2, 1]
    assert "a3" not in set(lignes["aircraft_icao24"])


# -- La fiche de l'avion suivi ---------------------------------------------------


def _piste(*lignes):
    return pd.DataFrame(
        [(pd.Timestamp(t, tz="UTC"), lon, lat, alt, sol) for t, lon, lat, alt, sol in lignes],
        columns=["snapshot_at", "longitude", "latitude", "barometric_altitude_ft", "is_on_ground"],
    )


def test_le_vol_en_cours_commence_au_dernier_decollage():
    piste = _piste(
        ("2026-12-11 06:00", 0, 0, 30000, False),
        ("2026-12-11 08:00", 1, 1, 0, True),
        ("2026-12-11 08:20", 2, 2, 5000, False),
        ("2026-12-11 08:40", 3, 3, 30000, False),
    )
    assert ciel.vol_en_cours(piste)["longitude"].tolist() == [2, 3]


def test_un_long_trou_separe_deux_vols():
    piste = _piste(
        ("2026-12-11 06:00", 0, 0, 30000, False),
        ("2026-12-11 08:00", 2, 2, 30000, False),
        ("2026-12-11 08:20", 3, 3, 30000, False),
    )
    assert ciel.vol_en_cours(piste)["longitude"].tolist() == [2, 3]
    assert ciel.vol_en_cours(piste.iloc[0:0]).empty


def _details(**champs):
    colonnes = [
        "registration", "manufacturer", "model", "aircraft_type", "operator",
        "airline_name", "built_year", "origin_country", "compagnie_du_vol",
    ]  # fmt: skip
    return pd.DataFrame([{c: champs.get(c) for c in colonnes}])


def test_la_fiche_dit_le_constructeur_une_seule_fois():
    fiche = ciel.fiche(
        "4ca7b5",
        _details(manufacturer="The Boeing Company", model="BOEING 737-8AS", built_year=2009.0),
        _piste(),
    )
    assert fiche["modele"] == "BOEING 737-8AS"
    assert fiche["annee"] == 2009
    autre = ciel.fiche("4ca7b5", _details(manufacturer="Airbus", model="A320 214"), _piste())
    assert autre["modele"] == "Airbus A320 214"
    seul_type = ciel.fiche("4ca7b5", _details(aircraft_type="A21N"), _piste())
    assert seul_type["modele"] == "A21N"


def test_la_compagnie_du_vol_passe_avant_celle_du_registre():
    details = _details(airline_name="Belavia", operator="X", compagnie_du_vol="Air Europa")
    assert ciel.fiche("4ca7b5", details, _piste())["compagnie"] == "Air Europa"
    details = _details(airline_name=None, operator="Babcock")
    assert ciel.fiche("4ca7b5", details, _piste())["compagnie"] == "Babcock"


def test_une_fiche_sans_registre_reste_honnete():
    fiche = ciel.fiche("4ca7b5", _details().iloc[0:0], _piste())
    assert fiche["compagnie"] is None and fiche["modele"] is None
    assert fiche["annee"] is None
    assert fiche["piste"] == {"t": [], "lon": [], "lat": [], "alt": []}
    # Une annee de construction absurde n'est pas affichee.
    assert ciel.fiche("4ca7b5", _details(built_year=1), _piste())["annee"] is None


def test_la_fiche_porte_le_vol_en_cours():
    piste = _piste(
        ("2026-12-11 08:20", 2.12345, 48.0, 5000, False),
        ("2026-12-11 08:40", 3.0, 49.0, None, False),
    )
    vol = ciel.fiche("4ca7b5", _details(), piste)["piste"]
    assert vol["lon"] == [2.123, 3.0]
    assert vol["alt"] == [5000, -1]
    assert vol["t"][1] - vol["t"][0] == 1200


def test_une_panne_de_l_entrepot_donne_une_fiche_vide_pas_une_erreur():
    # app.py retombe sur des tables vides, sans colonnes, si la requete echoue.
    fiche = ciel.fiche("4ca7b5", pd.DataFrame(), pd.DataFrame())
    assert fiche["icao"] == "4ca7b5" and fiche["compagnie"] is None
    assert fiche["piste"]["lon"] == []
    assert ciel.charge_temps(pd.DataFrame())["heures"] == []
