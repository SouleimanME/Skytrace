"""La vue des positions lit le lac sans ouvrir chacun de ses fichiers.

Avec `union_by_name = true`, DuckDB lit le pied de CHAQUE fichier Parquet
pour unifier leurs schemas, et il le refait a chaque liaison de la vue.
Sur R2, la creation de `stg_opensky__states` prenait 249 s par passage pour
4 306 fichiers, une duree qui croissait avec le lac. Mesure en lecture seule
sur le lac de production : 47 s depuis un poste, contre 2 s sans l'option.

Sans l'option, DuckDB prend le schema d'un seul fichier et associe les
colonnes des autres par NOM. Deux cas cassent alors (verifies sur DuckDB 1.5) :
  * un fichier a qui il manque une colonne fait echouer toute la lecture
    ("schema mismatch in glob") ;
  * une colonne ajoutee apres coup disparait sans bruit si le fichier lu
    en premier est un ancien.
Les deux supposent un schema qui varie. Ce fichier verrouille donc le schema
ecrit par l'ingestion, et verifie qu'il reste identique meme sur un snapshot
ou une colonne est entierement nulle.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import yaml

from skytrace.opensky.schema import STATES_SCHEMA, states_to_arrow

SOURCES = (
    Path(__file__).resolve().parents[1] / "dbt" / "skytrace" / "models" / "staging" / "_sources.yml"
)

#: Schema du lac de production au 9 decembre 2026, identique sur ses 4 306
#: fichiers. Si ce test echoue parce que STATES_SCHEMA a change, il ne suffit
#: PAS de mettre cette liste a jour : les fichiers deja ecrits gardent l'ancien
#: schema. Il faut reecrire le lac au nouveau schema, ou remettre
#: `union_by_name = true` sur la source `opensky_states` en acceptant la lenteur.
SCHEMA_DU_LAC = [
    ("icao24", "string"),
    ("callsign", "string"),
    ("origin_country", "string"),
    ("time_position", "int64"),
    ("last_contact", "int64"),
    ("longitude", "double"),
    ("latitude", "double"),
    ("baro_altitude", "double"),
    ("on_ground", "bool"),
    ("velocity", "double"),
    ("true_track", "double"),
    ("vertical_rate", "double"),
    ("sensors", "list<item: int32>"),
    ("geo_altitude", "double"),
    ("squawk", "string"),
    ("spi", "bool"),
    ("position_source", "int32"),
    ("category", "int32"),
    ("snapshot_ts", "int64"),
    ("ingested_at", "timestamp[us, tz=UTC]"),
    ("region", "string"),
    ("source", "string"),
]


def _lecture_des_positions() -> str:
    sources = yaml.safe_load(SOURCES.read_text(encoding="utf-8"))["sources"]
    tables = {table["name"]: table for source in sources for table in source["tables"]}
    return tables["opensky_states"]["meta"]["external_location"]


def test_la_source_des_positions_n_unifie_pas_les_schemas():
    lecture = " ".join(_lecture_des_positions().split())
    assert "union_by_name = false" in lecture
    assert "hive_partitioning = true" in lecture


def test_le_schema_ecrit_dans_le_lac_est_fige():
    assert [(champ.name, str(champ.type)) for champ in STATES_SCHEMA] == SCHEMA_DU_LAC


def test_deux_snapshots_differents_se_lisent_ensemble(tmp_path, state_vector):
    """Un snapshot plein et un snapshot aux colonnes nulles, lus par la vraie clause."""
    complet = states_to_arrow([state_vector], snapshot_ts=1765281600, region="europe")
    # Pas d'indicatif, pas de categorie, pas de capteurs : laisser Arrow
    # inferer le type de ces colonnes donnerait `null`, et un schema different.
    vide = list(state_vector)
    vide[0], vide[1], vide[12], vide[17] = "4ca123", None, None, None
    creux = states_to_arrow([vide], snapshot_ts=1765285200, region="europe")

    for table, heure in ((complet, 12), (creux, 13)):
        dossier = tmp_path / "opensky_states" / "ingest_date=2026-12-09" / f"ingest_hour={heure}"
        dossier.mkdir(parents=True)
        pq.write_table(table, dossier / f"states_{heure}.parquet")
        assert (
            pq.read_schema(dossier / f"states_{heure}.parquet").remove_metadata() == STATES_SCHEMA
        )

    lecture = _lecture_des_positions().replace(
        '{{ env_var("SKYTRACE_LAKE_URI") }}', tmp_path.as_posix()
    )
    # S608 : la partie variable est la clause du depot lui-meme et un tmp_path.
    requete = f"select icao24, callsign, ingest_hour from {lecture} order by ingest_hour"  # noqa: S608
    lignes = duckdb.sql(requete).fetchall()
    assert lignes == [("3944ef", "AFR23   ", 12), ("4ca123", None, 13)]
