"""Mise en mots des vols reconstitues : durees, extremites vues ou deduites."""

from __future__ import annotations

import pandas as pd
import pytest

from skytrace import vols


@pytest.mark.parametrize(
    ("minutes", "texte"),
    [(45, "45 min"), (60, "1 h"), (65, "1 h 05"), (458, "7 h 38"), (None, None), (pd.NA, None)],
)
def test_duree(minutes, texte):
    assert vols.duree(minutes) == texte


def test_une_extremite_vue_et_une_extremite_deduite_ne_s_ecrivent_pas_pareil():
    vue = vols.extremite_html("CDG", "LFPG", "sol")
    deduite = vols.extremite_html("CDG", "LFPG", "descente")
    assert "deduit" not in vue and "class='deduit'" in deduite
    assert "?" in vols.extremite_html(None, None, None)
    # A defaut de code IATA (petit terrain), le code OACI.
    assert ">LFPN<" in vols.extremite_html(None, "LFPN", "sol")


def test_la_duree_dit_ce_qu_elle_vaut():
    assert (
        vols.duree_du_vol({"duree_estimee_min": 80, "duree_observee_min": 60}) == "environ 1 h 20"
    )
    assert vols.duree_du_vol({"duree_estimee_min": pd.NA, "duree_observee_min": 70}) == (
        "au moins 1 h 10"
    )
    assert vols.duree_du_vol({"duree_estimee_min": None, "duree_observee_min": 0}) is None


def test_la_liste_echappe_ce_qui_vient_de_la_donnee():
    liste = pd.DataFrame(
        [
            {
                "first_seen": pd.Timestamp("2026-12-05 17:43", tz="UTC"),
                "callsign": "<script>x</script>",
                "departure_iata": "YYZ",
                "departure_icao": "CYYZ",
                "depart_methode": "sol",
                "arrival_iata": "AUS",
                "arrival_icao": "KAUS",
                "arrivee_methode": "descente",
                "duree_estimee_min": pd.NA,
                "duree_observee_min": 200,
                "en_cours": True,
            }
        ]
    ).astype({"duree_estimee_min": "Int64"})
    rendu = vols.rotations_html(liste, lambda m: f"{m:%d/%m %H:%M}")
    assert "<script>" not in rendu and "&lt;script&gt;" in rendu
    assert "en vol" in rendu, "un vol en cours n'a pas encore de duree"
    assert "05/12 17:43" in rendu
