"""Ferme dans le referentiel LOCAL l'aeroport le plus frequente de l'entrepot.

Sert a la CI : apres ce script, `skytrace dbt build` doit passer. OurAirports
ferme des terrains de temps en temps, et le 12 decembre 2026 la fermeture de
l'un d'eux arretait toute la collecte (voir dim_airport).
"""

from __future__ import annotations

import sys

import duckdb
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from skytrace.config import get_settings


def main() -> int:
    settings = get_settings()
    if settings.uses_r2:
        print("Refus : ce script ne modifie qu'un lac local.", file=sys.stderr)
        return 1

    with duckdb.connect(str(settings.resolved_duckdb_path), read_only=True) as connexion:
        ligne = connexion.execute(
            "select airport_id, airport_label from marts.fct_airport_activity "
            "group by all order by sum(position_count) desc limit 1"
        ).fetchone()
    if ligne is None:
        print("Aucun aeroport frequente dans l'entrepot.", file=sys.stderr)
        return 1
    identifiant, libelle = ligne

    fichier = settings.airports_dir / "airports.parquet"
    table = pq.read_table(fichier)
    vise = pc.equal(table["id"], str(identifiant))
    types = pc.if_else(vise, "closed", table["type"])
    table = table.set_column(table.schema.get_field_index("type"), "type", pa.chunked_array(types))
    pq.write_table(table, fichier)
    print(f"Ferme dans le referentiel : {libelle} ({identifiant})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
