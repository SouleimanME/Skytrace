"""Garde-fous de la collecte : l'entrepot ne doit ni se battre pour sa memoire, ni grossir sans fin.

Les deux regles viennent de la panne du 7 au 9 decembre 2026, ou chaque passage
de la collecte echouait sur "Out of Memory Error: failed to offload data
block (73,7 GiB/73,7 GiB used)". Mesure sur l'historique de production :
  * quatre modeles lourds en parallele (quatre fils dbt) debordaient sur
    disque jusqu'a le remplir ; un a la fois, chacun prend 3 a 18 s sans
    deborder, et le build entier 120 s ;
  * les tables incrementales gardaient tout, alors que le lac purge au-dela
    de la retention : tout ce qui les relit coutait plus cher chaque heure.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

DBT = Path(__file__).resolve().parents[1] / "dbt" / "skytrace"


def test_un_seul_modele_a_la_fois_sur_toutes_les_cibles():
    profil = yaml.safe_load((DBT / "profiles.yml").read_text(encoding="utf-8"))
    cibles = profil["skytrace"]["outputs"]
    assert {nom: cible["threads"] for nom, cible in cibles.items()} == dict.fromkeys(cibles, 1)


def test_chaque_table_incrementale_suit_la_retention_du_lac():
    incrementales = {}
    for fichier in (DBT / "models").rglob("*.sql"):
        texte = fichier.read_text(encoding="utf-8")
        if re.search(r'materialized\s*=\s*"incremental"', texte):
            purge = re.search(r"purger_retention\('(\w+)'\)", texte)
            incrementales[fichier.stem] = purge.group(1) if purge else None
    assert incrementales == {
        "fct_aircraft_positions": "snapshot_at",
        "int_positions_near_airports": "snapshot_at",
        "fct_flights": "last_seen",
        # Une dimension : sa taille est celle du referentiel, pas celle de
        # l'historique. Elle garde les aeroports fermes, a dessein.
        "dim_airport": None,
    }


def test_la_purge_part_des_donnees_et_de_la_retention_du_lac():
    macro = (DBT / "macros" / "purger_retention.sql").read_text(encoding="utf-8")
    assert "env_var('SKYTRACE_RETENTION_DAYS', '180')" in macro
    # La borne vient du dernier instant de la table, jamais de l'horloge.
    assert "now()" not in macro and "current_timestamp" not in macro
