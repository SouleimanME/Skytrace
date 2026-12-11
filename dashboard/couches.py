"""Les couches du globe : ce qu'on peut y superposer aux avions.

- l'indice carbone de la compagnie de chaque avion, pour le colorer ;
- les aeroports actifs, qui s'allument cote nuit ;
- les liaisons les plus frequentees de la semaine, en arcs ;
- les avions et les lieux d'une reponse du copilote, a surligner.

Toutes les requetes sont du texte fixe, sans parametre : rien de ce que le
visiteur envoie n'y entre. La seule valeur venue d'ailleurs, la reponse du
copilote, est filtree ici (identifiants OACI valides, coordonnees bornees)
avant d'atteindre la page.
"""

from __future__ import annotations

import math
from functools import cache
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[1]

#: La categorie de chaque type d'avion de ligne, celle de l'indice carbone.
TYPES_AVIONS = RACINE / "dbt" / "skytrace" / "seeds" / "types_avions.csv"

#: L'indice des compagnies classees, par categorie d'avion.
REQUETE_CARBONE = """
select airline_icao, aircraft_category, indice_efficacite
from marts.fct_efficacite_compagnies
where classable
"""

#: Les aeroports les plus actifs des dernieres 24 heures.
REQUETE_AEROPORTS = """
select any_value(d.latitude) as latitude, any_value(d.longitude) as longitude,
       sum(a.distinct_aircraft) as avions
from marts.fct_airport_activity a
join marts.dim_airport d using (airport_id)
where a.activity_hour > (select max(snapshot_at) from marts.fct_aircraft_positions)
                        - interval 24 hour
  and d.latitude is not null and d.longitude is not null
group by a.airport_id
order by avions desc
limit 400
"""

#: Les liaisons les plus frequentees des sept derniers jours, les deux sens
#: confondus. Une liaison relie deux aeroports distincts, reconnus.
REQUETE_ROUTES = """
with vols as (
    select least(departure_airport_id, arrival_airport_id) as a,
           greatest(departure_airport_id, arrival_airport_id) as b
    from marts.fct_flights
    where first_seen > (select max(snapshot_at) from marts.fct_aircraft_positions)
                       - interval 7 day
      and departure_airport_id is not null and arrival_airport_id is not null
      and departure_airport_id <> arrival_airport_id
),
liaisons as (
    select a, b, count(*) as vols from vols group by a, b order by vols desc limit 30
)
select l.vols,
       da.latitude as lat_a, da.longitude as lon_a,
       coalesce(da.municipality, da.iata_code, da.icao_code) as ville_a,
       db.latitude as lat_b, db.longitude as lon_b,
       coalesce(db.municipality, db.iata_code, db.icao_code) as ville_b
from liaisons l
join marts.dim_airport da on da.airport_id = l.a
join marts.dim_airport db on db.airport_id = l.b
order by l.vols desc
"""

#: Au plus autant d'avions et de lieux surlignes pour le copilote.
SURLIGNE_MAX = 300


@cache
def categories_types() -> dict[str, str]:
    """Type OACI -> categorie (monocouloir, gros porteur...), d'apres le seed dbt."""
    try:
        table = pd.read_csv(TYPES_AVIONS, dtype=str)
    except (OSError, ValueError):
        return {}
    return {
        str(t).strip().upper(): str(c).strip()
        for t, c in zip(table["type"], table["categorie"], strict=True)
    }


def indices_carbone(table: pd.DataFrame) -> dict[tuple[str, str], float]:
    """(compagnie OACI, categorie) -> indice, pour les compagnies classees."""
    indices = {}
    for compagnie, categorie, indice in zip(
        table["airline_icao"], table["aircraft_category"], table["indice_efficacite"], strict=True
    ):
        if isinstance(compagnie, str) and isinstance(categorie, str) and _fini(indice):
            indices[(compagnie.strip().upper(), categorie)] = float(indice)
    return indices


def co2_par_avion(positions: pd.DataFrame, indices: dict[tuple[str, str], float]) -> list[int]:
    """L'indice de chaque avion : celui de sa compagnie POUR sa categorie.

    0 quand on ne sait pas : compagnie non classee, type hors de la table,
    avion d'affaires ou prive. Un A320 d'easyJet n'est compare qu'aux
    monocouloirs ; son indice n'est pas celui des gros porteurs de la
    compagnie.
    """
    if not indices or "airline_icao" not in positions or "aircraft_type" not in positions:
        return [0] * len(positions)
    categories = categories_types()
    sortie = []
    for compagnie, type_ in zip(positions["airline_icao"], positions["aircraft_type"], strict=True):
        indice = None
        if isinstance(compagnie, str) and isinstance(type_, str):
            categorie = categories.get(type_.strip().upper())
            indice = indices.get((compagnie.strip().upper(), categorie)) if categorie else None
        sortie.append(max(1, min(round(indice), 300)) if indice is not None else 0)
    return sortie


def _fini(valeur) -> bool:
    try:
        return math.isfinite(float(valeur))
    except (TypeError, ValueError):
        return False


def _coordonnee(lat, lon) -> tuple[float, float] | None:
    if not (_fini(lat) and _fini(lon)):
        return None
    lat, lon = float(lat), float(lon)
    if -90 <= lat <= 90 and -180 <= lon <= 180:
        return round(lat, 3), round(lon, 3)
    return None


def charge_aeroports(table: pd.DataFrame) -> dict:
    """Les aeroports actifs : position et nombre d'avions vus en 24 heures."""
    lat, lon, n = [], [], []
    for la, lo, avions in zip(table["latitude"], table["longitude"], table["avions"], strict=True):
        point = _coordonnee(la, lo)
        if point is None or not _fini(avions) or float(avions) <= 0:
            continue
        lat.append(point[0])
        lon.append(point[1])
        n.append(int(avions))
    return {"lat": lat, "lon": lon, "n": n}


def _nom(valeur) -> str:
    if not isinstance(valeur, str):
        return ""
    return valeur.strip()[:40]


def charge_routes(table: pd.DataFrame) -> list[dict]:
    """Les liaisons : leurs deux bouts, leurs villes, leurs vols en 7 jours."""
    routes = []
    for ligne in table.itertuples(index=False):
        a = _coordonnee(ligne.lat_a, ligne.lon_a)
        b = _coordonnee(ligne.lat_b, ligne.lon_b)
        if a is None or b is None or not _fini(ligne.vols):
            continue
        routes.append(
            {
                "a": list(a),
                "b": list(b),
                "de": _nom(ligne.ville_a),
                "vers": _nom(ligne.ville_b),
                "vols": int(ligne.vols),
            }
        )
    return routes


def cibles_copilote(tables: list[pd.DataFrame], titre: str) -> dict | None:
    """Ce qu'une reponse du copilote montre sur le globe, ou None.

    Les avions (une colonne `aircraft_icao24` ou `icao24`) et les lieux (des
    colonnes `latitude` et `longitude`) de ses tableaux de resultats. Tout
    est filtre : un identifiant doit etre un OACI 24 bits, une coordonnee
    doit etre sur le globe. Le titre (la question) est tronque ; la page
    l'ecrira avec textContent.
    """
    avions: list[str] = []
    points: list[list[float]] = []
    for table in tables:
        if table is None or table.empty:
            continue
        colonnes = {str(c).lower(): c for c in table.columns}
        cle = colonnes.get("aircraft_icao24") or colonnes.get("icao24")
        if cle is not None:
            for valeur in table[cle].head(SURLIGNE_MAX):
                icao = _icao(valeur)
                if icao and icao not in avions:
                    avions.append(icao)
        if "latitude" in colonnes and "longitude" in colonnes and cle is None:
            lats = table[colonnes["latitude"]].head(SURLIGNE_MAX)
            lons = table[colonnes["longitude"]].head(SURLIGNE_MAX)
            for la, lo in zip(lats, lons, strict=True):
                point = _coordonnee(la, lo)
                if point is not None:
                    points.append(list(point))
    avions, points = avions[:SURLIGNE_MAX], points[:SURLIGNE_MAX]
    if not avions and not points:
        return None
    return {"avions": avions, "points": points, "titre": str(titre).strip()[:120]}


def _icao(valeur) -> str | None:
    if not isinstance(valeur, str):
        return None
    candidat = valeur.strip().lower()
    if len(candidat) == 6 and all(c in "0123456789abcdef" for c in candidat):
        return candidat
    return None
