"""Ingestion de la qualite de l'air autour des aeroports (Open-Meteo).

Deuxieme source du projet, choisie pour permettre une vraie question
analytique : le trafic aerien horaire autour d'un aeroport se lit-il dans
les polluants mesures au sol a proximite ?

Open-Meteo Air Quality est gratuite et sans cle. On interroge, pour chaque
aeroport suivi, les concentrations horaires de NO2, PM2.5, PM10 et ozone a
ses coordonnees, sur une fenetre glissante qui recouvre la periode de
collecte du trafic.

C'est une dimension a rafraichir une fois par jour : les valeurs passees ne
changent plus, seule la fenetre recente s'etend.

UN FICHIER PAR JOUR DE MESURE. Jusqu'au 9 decembre 2026, chaque
rafraichissement ecrasait un fichier unique avec les dix derniers jours :
l'historique ne grandissait jamais, et l'analyse trafic / NO2 plafonnait a
environ 3 300 heures-aeroport. Desormais chaque jour a son fichier,
`open_meteo_air_quality/jour=AAAA-MM-JJ/air_quality.parquet`. Un
rafraichissement reecrit les jours de sa fenetre (le dernier, incomplet, se
complete ainsi) et ne touche pas aux plus anciens, qui s'accumulent.

L'ancien fichier unique est repris une fois : ses jours absents des
fichiers quotidiens y sont recopies. Il n'est plus lu ensuite.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import httpx
import pyarrow as pa

from skytrace.config import Settings, get_settings
from skytrace.logging_conf import get_logger
from skytrace.storage import object_age_seconds, read_parquet, write_parquet

logger = get_logger(__name__)

AIR_QUALITY_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"

#: Racine des fichiers dans le lac.
PREFIXE = "open_meteo_air_quality"
#: L'ancien fichier unique, ecrase a chaque rafraichissement. Repris, plus lu.
ANCIEN_FICHIER = f"{PREFIXE}/air_quality.parquet"


def cle_du_jour(jour: date) -> str:
    """Cle du fichier d'un jour de mesure (UTC)."""
    return f"{PREFIXE}/jour={jour.isoformat()}/air_quality.parquet"


#: Polluants demandes a l'API, dans l'ordre.
POLLUTANTS = ("nitrogen_dioxide", "pm2_5", "pm10", "ozone")


@dataclass(frozen=True)
class Airport:
    """Aeroport suivi, avec ses coordonnees pour la requete Open-Meteo.

    L'`icao` est la cle de jointure avec `dim_airport` cote entrepot.
    """

    icao: str
    iata: str
    latitude: float
    longitude: float


#: Grands aeroports couverts par la fenetre France (rectangle qui attrape
#: aussi Geneve, Bale, Barcelone, Milan, Zurich, Francfort, Gatwick). Ce sont
#: ceux qui concentrent l'essentiel de l'activite observee.
TRACKED_AIRPORTS: tuple[Airport, ...] = (
    Airport("LFPG", "CDG", 49.0128, 2.5500),
    Airport("LFPO", "ORY", 48.7233, 2.3794),
    Airport("LFLL", "LYS", 45.7256, 5.0811),
    Airport("LFMN", "NCE", 43.6584, 7.2159),
    Airport("LFML", "MRS", 43.4393, 5.2214),
    Airport("LFBO", "TLS", 43.6291, 1.3638),
    Airport("LFBD", "BOD", 44.8283, -0.7156),
    Airport("LFRS", "NTE", 47.1532, -1.6107),
    Airport("LFSB", "BSL", 47.5896, 7.5299),
    Airport("LSZH", "ZRH", 47.4647, 8.5492),
    Airport("LEBL", "BCN", 41.2971, 2.0785),
    Airport("LIMC", "MXP", 45.6306, 8.7281),
    Airport("EGKK", "LGW", 51.1481, -0.1903),
    Airport("EDDF", "FRA", 50.0379, 8.5622),
)

AIR_QUALITY_SCHEMA = pa.schema(
    [
        pa.field("airport_icao", pa.string(), nullable=False),
        pa.field("airport_iata", pa.string()),
        pa.field("latitude", pa.float64()),
        pa.field("longitude", pa.float64()),
        pa.field("measured_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("nitrogen_dioxide", pa.float64()),
        pa.field("pm2_5", pa.float64()),
        pa.field("pm10", pa.float64()),
        pa.field("ozone", pa.float64()),
        pa.field("ingested_at", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("source", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True)
class IngestedAirQuality:
    #: Les fichiers quotidiens ecrits, du plus ancien au plus recent.
    uris: tuple[str, ...]
    rows: int
    airports: int
    start_date: str
    end_date: str
    #: Jours recopies depuis l'ancien fichier unique.
    repris: int = 0


def ecrire_par_jour(table: pa.Table, settings: Settings) -> list[str]:
    """Ecrit une table de mesures en un fichier par jour UTC. Rend les URI."""
    par_jour: dict[date, list[dict]] = defaultdict(list)
    for ligne in table.to_pylist():
        par_jour[ligne["measured_at"].astimezone(UTC).date()].append(ligne)
    return [
        write_parquet(
            cle_du_jour(jour),
            pa.Table.from_pylist(par_jour[jour], schema=AIR_QUALITY_SCHEMA),
            settings,
        ).uri
        for jour in sorted(par_jour)
    ]


def reprendre_ancien_fichier(settings: Settings, deja_ecrits: set[date] = frozenset()) -> int:
    """Recopie les jours de l'ancien fichier unique qui n'ont pas leur fichier.

    Rend le nombre de jours recopies. Un jour qui a deja son fichier n'est pas
    touche : le fichier quotidien est plus recent que l'ancien.
    """
    ancien = read_parquet(ANCIEN_FICHIER, settings)
    if ancien is None or ancien.num_rows == 0:
        return 0
    par_jour: dict[date, list[dict]] = defaultdict(list)
    for ligne in ancien.to_pylist():
        par_jour[ligne["measured_at"].astimezone(UTC).date()].append(ligne)
    repris = 0
    for jour in sorted(par_jour):
        if jour in deja_ecrits or object_age_seconds(cle_du_jour(jour), settings) is not None:
            continue
        write_parquet(
            cle_du_jour(jour),
            pa.Table.from_pylist(par_jour[jour], schema=AIR_QUALITY_SCHEMA),
            settings,
        )
        repris += 1
    if repris:
        logger.info("Qualite de l'air : %d jour(s) repris de l'ancien fichier", repris)
    return repris


def _parse_hour(value: str) -> datetime:
    # Open-Meteo renvoie "2026-08-19T12:00" ; le fuseau UTC est impose par la
    # requete, on l'attache explicitement.
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def _fetch_airport(
    http: httpx.Client,
    airport: Airport,
    start_date: str,
    end_date: str,
) -> list[dict]:
    """Recupere les series horaires d'un aeroport et les met a plat."""
    response = http.get(
        AIR_QUALITY_URL,
        params={
            "latitude": airport.latitude,
            "longitude": airport.longitude,
            "hourly": ",".join(POLLUTANTS),
            "start_date": start_date,
            "end_date": end_date,
            "timezone": "UTC",
        },
    )
    response.raise_for_status()
    hourly = response.json().get("hourly") or {}
    times = hourly.get("time") or []

    rows: list[dict] = []
    for index, ts in enumerate(times):
        rows.append(
            {
                "airport_icao": airport.icao,
                "airport_iata": airport.iata,
                "latitude": airport.latitude,
                "longitude": airport.longitude,
                "measured_at": _parse_hour(ts),
                "nitrogen_dioxide": _at(hourly, "nitrogen_dioxide", index),
                "pm2_5": _at(hourly, "pm2_5", index),
                "pm10": _at(hourly, "pm10", index),
                "ozone": _at(hourly, "ozone", index),
            }
        )
    return rows


def _at(hourly: dict, key: str, index: int) -> float | None:
    series = hourly.get(key) or []
    if index < len(series) and series[index] is not None:
        return float(series[index])
    return None


def ingest_air_quality(
    settings: Settings | None = None,
    *,
    lookback_days: int = 10,
    airports: tuple[Airport, ...] = TRACKED_AIRPORTS,
    http: httpx.Client | None = None,
    end_date: datetime | None = None,
) -> IngestedAirQuality:
    """Recupere la qualite de l'air recente pour les aeroports suivis.

    La fenetre glissante (`lookback_days`) recouvre les derniers jours ; un
    fichier par jour de mesure est reecrit, les jours plus anciens restent.
    """
    settings = settings or get_settings()
    settings.ensure_directories()

    end = (end_date or datetime.now(UTC)).date()
    start = end - timedelta(days=lookback_days)
    start_str, end_str = start.isoformat(), end.isoformat()

    owns_http = http is None
    http = http or httpx.Client(timeout=settings.request_timeout)
    ingested_at = datetime.now(UTC)
    try:
        all_rows: list[dict] = []
        for airport in airports:
            rows = _fetch_airport(http, airport, start_str, end_str)
            logger.info("Qualite de l'air %s : %d heures", airport.icao, len(rows))
            all_rows.extend(rows)
    finally:
        if owns_http:
            http.close()

    for row in all_rows:
        row["ingested_at"] = ingested_at
        row["source"] = "open-meteo/air-quality"

    table = pa.Table.from_pylist(all_rows, schema=AIR_QUALITY_SCHEMA)
    uris = ecrire_par_jour(table, settings)
    jours = {r["measured_at"].astimezone(UTC).date() for r in all_rows}
    repris = reprendre_ancien_fichier(settings, jours)

    logger.info(
        "Qualite de l'air ecrite : %d lignes, %d aeroports, %d jours (%s -> %s)",
        table.num_rows,
        len(airports),
        len(uris),
        start_str,
        end_str,
    )
    return IngestedAirQuality(
        uris=tuple(uris),
        rows=table.num_rows,
        airports=len(airports),
        start_date=start_str,
        end_date=end_str,
        repris=repris,
    )
