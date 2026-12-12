"""Ce que `skytrace dbt` transmet, et ce que les modeles promettent.

Le passe-plat ajoutait le projet du depot APRES les arguments demandes. dbt
retenant la derniere occurrence, `--project-dir` etait ignore : le test de
migration de la CI comparait les modeles du jour avec eux-memes.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from skytrace.commandes.outils import _arguments_dbt

RACINE = Path(__file__).resolve().parents[1]
MODELES = RACINE / "dbt" / "skytrace" / "models"


def test_sans_precision_le_projet_du_depot(settings):
    arguments = _arguments_dbt(["build"], settings)
    projet = str(settings.dbt_project_dir)
    assert arguments == [
        "build", "--project-dir", projet, "--profiles-dir", projet, "--target", "dev",
    ]  # fmt: skip


@pytest.mark.parametrize(
    "demandes",
    [
        ["build", "--project-dir", "precedent", "--profiles-dir", "precedent", "-t", "r2"],
        ["build", "--project-dir=precedent", "--profiles-dir=precedent", "--target=r2"],
    ],
)
def test_les_choix_de_l_appelant_sont_gardes(settings, demandes):
    assert _arguments_dbt(demandes, settings) == demandes


def test_rien_ne_se_rattache_a_un_aeroport_ferme():
    """Un modele incremental qui rattache garde ses lignes : il lui faut le filtre.

    Le 12 decembre 2026, un aerodrome ferme dans OurAirports est sorti de la
    dimension alors que 17 positions le designaient : collecte arretee.
    """
    dimension = (MODELES / "marts" / "dim_airport.sql").read_text(encoding="utf-8")
    assert "marquer_aeroports_hors_service" in dimension
    for modele in ("intermediate/int_positions_near_airports.sql", "marts/fct_flights.sql"):
        assert "est_en_service" in (MODELES / modele).read_text(encoding="utf-8"), modele
