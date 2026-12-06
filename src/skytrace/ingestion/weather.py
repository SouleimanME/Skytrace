"""Météo des journées inhabituelles : de « c'est inhabituel » à « voici pourquoi, probablement ».

`fct_airport_daily_deviation` signale les aéroports dont l'activité s'est
nettement écartée de leur normale : trois ou quatre par jour dans le monde.
Pour chacun, cette ingestion demande à Open-Météo la météo horaire du jour
à ses coordonnées : temps présent (code OMM), précipitations, neige,
rafales. Le modèle `fct_ecarts_meteo` en tire un phénomène marquant, s'il
y en a un.

POURQUOI SEULEMENT LES ÉCARTS, ET PAS TOUS LES AÉROPORTS. La question posée
est « cet écart a-t-il une cause météo ? », pas « quel temps fait-il
partout ». Quelques dizaines de couples (aéroport, jour) par semaine
suffisent ; la météo de 1 600 aéroports chaque jour coûterait cent fois plus
d'appels pour ne servir à rien.

DEUX API, SELON L'ÂGE DE LA JOURNÉE. La prévision archivée (API forecast,
92 jours d'historique) porte les codes de temps présent des modèles de
prévision : orage, brouillard. La réanalyse ERA5 (API archive), qui couvre
tout l'historique, ne les reconstitue pas : sur 317 écarts documentés par
elle, aucun orage ni brouillard, été américain compris. Les journées
récentes passent donc par la première, les plus anciennes par la seconde,
qui reste juste pour la neige, la pluie et le vent. Une journée encore sans
donnée n'est pas écrite : elle sera redemandée au passage suivant.

SANS CLÉ, SANS COÛT. Open-Météo est gratuit pour un usage non commercial,
dans la limite de 10 000 appels par jour. Un passage en fait un par journée
à documenter, avec tous les aéroports de cette journée dans la même requête.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pyarrow as pa

from skytrace.config import Settings, get_settings
from skytrace.logging_conf import get_logger
from skytrace.storage import read_parquet, write_parquet

logger = get_logger(__name__)

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
PREVISION_URL = "https://api.open-meteo.com/v1/forecast"

#: Profondeur annoncée de l'historique de l'API de prévision : 92 jours. Mesurée
#: le 6 décembre 2026 : environ 70. On s'arrête à 60, et une série vide y
#: est de toute façon redemandée à la réanalyse.
JOURS_PREVISION = 60
CLE = "open_meteo_weather/weather.parquet"

#: Variables horaires demandées, dans l'ordre de la réponse.
VARIABLES = ("weather_code", "precipitation", "snowfall", "wind_gusts_10m")

#: Ancienneté maximale d'un écart documenté. Au-delà, l'écart n'est plus
#: affiché nulle part : inutile d'en chercher la météo.
JOURS_MAX = 120

#: Journées demandées au plus par passage : borne le premier rattrapage.
JOURNEES_PAR_PASSAGE = 150

SCHEMA = pa.schema(
    [
        pa.field("airport_id", pa.int64(), nullable=False),
        pa.field("airport_icao", pa.string()),
        pa.field("jour", pa.date32(), nullable=False),
        pa.field("heure", pa.timestamp("us", tz="UTC"), nullable=False),
        pa.field("weather_code", pa.int32()),
        pa.field("precipitation_mm", pa.float64()),
        pa.field("snowfall_cm", pa.float64()),
        pa.field("wind_gusts_kmh", pa.float64()),
        pa.field("ingested_at", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)


@dataclass(frozen=True)
class Ecart:
    """Un aéroport, un jour inhabituel, et où le trouver."""

    airport_id: int
    airport_icao: str | None
    latitude: float
    longitude: float
    jour: date


@dataclass(frozen=True)
class IngestedWeather:
    uri: str | None
    journees: int
    aeroports_jours: int
    lignes: int


def ecarts_a_documenter(
    entrepot: Path, deja: set[tuple[int, date]], *, aujourd_hui: date | None = None
) -> list[Ecart]:
    """Les écarts récents de l'entrepôt dont la météo n'est pas encore connue."""
    import duckdb

    if not entrepot.exists():
        return []
    limite = (aujourd_hui or datetime.now(UTC).date()) - timedelta(days=JOURS_MAX)
    with duckdb.connect(str(entrepot), read_only=True) as connexion:
        try:
            lignes = connexion.execute(
                """
                select airport_id, airport_icao_code, latitude, longitude, jour
                from marts.fct_airport_daily_deviation
                where est_inhabituel and jour >= ?
                  and latitude is not null and longitude is not null
                order by jour, airport_id
                """,
                [limite],
            ).fetchall()
        except duckdb.CatalogException:
            return []  # entrepôt antérieur au modèle des écarts
    return [
        Ecart(int(a), icao, float(lat), float(lon), jour)
        for a, icao, lat, lon, jour in lignes
        if (int(a), jour) not in deja
    ]


def url_pour(jour: date, aujourd_hui: date) -> str:
    """Prévision archivée pour les journées récentes, réanalyse au-delà."""
    return PREVISION_URL if (aujourd_hui - jour).days <= JOURS_PREVISION else ARCHIVE_URL


def _a_plat(reponse: dict | list) -> list[dict]:
    """Open-Météo rend un objet pour un lieu, une liste pour plusieurs."""
    return reponse if isinstance(reponse, list) else [reponse]


def recuperer_journee(
    http: httpx.Client,
    jour: date,
    ecarts: list[Ecart],
    maintenant: datetime,
    url: str = PREVISION_URL,
) -> list[dict]:
    """La météo horaire d'une journée, pour tous ses écarts, en un appel.

    Un lieu dont la série est vide (journée trop récente pour l'archive) ne
    rend aucune ligne : il sera redemandé au passage suivant.
    """
    reponse = http.get(
        url,
        params={
            "latitude": ",".join(f"{e.latitude:.4f}" for e in ecarts),
            "longitude": ",".join(f"{e.longitude:.4f}" for e in ecarts),
            "hourly": ",".join(VARIABLES),
            "start_date": jour.isoformat(),
            "end_date": jour.isoformat(),
            "timezone": "GMT",
            "wind_speed_unit": "kmh",
        },
    )
    reponse.raise_for_status()
    lieux = _a_plat(reponse.json())
    if len(lieux) != len(ecarts):
        raise ValueError(f"{len(lieux)} lieux rendus pour {len(ecarts)} demandés")

    lignes: list[dict] = []
    for ecart, lieu in zip(ecarts, lieux, strict=True):
        horaire = lieu.get("hourly") or {}
        codes = horaire.get("weather_code") or []
        if not codes or all(c is None for c in codes):
            continue
        for rang, heure in enumerate(horaire.get("time") or []):
            code = codes[rang] if rang < len(codes) else None
            lignes.append(
                {
                    "airport_id": ecart.airport_id,
                    "airport_icao": ecart.airport_icao,
                    "jour": jour,
                    "heure": datetime.fromisoformat(heure).replace(tzinfo=UTC),
                    "weather_code": None if code is None else int(code),
                    "precipitation_mm": _valeur(horaire, "precipitation", rang),
                    "snowfall_cm": _valeur(horaire, "snowfall", rang),
                    "wind_gusts_kmh": _valeur(horaire, "wind_gusts_10m", rang),
                    "ingested_at": maintenant,
                }
            )
    return lignes


def _valeur(horaire: dict, cle: str, rang: int) -> float | None:
    serie = horaire.get(cle) or []
    valeur = serie[rang] if rang < len(serie) else None
    return None if valeur is None else float(valeur)


def ingest_weather(
    settings: Settings | None = None,
    entrepot: Path | None = None,
    *,
    http: httpx.Client | None = None,
    aujourd_hui: date | None = None,
) -> IngestedWeather:
    """Complète la météo des écarts qui n'en ont pas encore. Rend un résumé."""
    settings = settings or get_settings()
    entrepot = entrepot or settings.resolved_duckdb_path

    existante = read_parquet(CLE, settings)
    deja: set[tuple[int, date]] = set()
    if existante is not None and existante.num_rows:
        paires = existante.select(["airport_id", "jour"]).to_pylist()
        deja = {(p["airport_id"], p["jour"]) for p in paires}

    a_faire: dict[date, list[Ecart]] = defaultdict(list)
    for ecart in ecarts_a_documenter(entrepot, deja, aujourd_hui=aujourd_hui):
        a_faire[ecart.jour].append(ecart)
    journees = sorted(a_faire)[-JOURNEES_PAR_PASSAGE:]
    if not journees:
        return IngestedWeather(uri=None, journees=0, aeroports_jours=0, lignes=0)

    maintenant = datetime.now(UTC)
    reference = aujourd_hui or maintenant.date()
    nouvelles: list[dict] = []
    proprietaire = http is None
    http = http or httpx.Client(timeout=30.0, headers={"User-Agent": "skytrace"})
    try:
        for jour in journees:
            try:
                url = url_pour(jour, reference)
                lignes = recuperer_journee(http, jour, a_faire[jour], maintenant, url)
                vus = {ligne["airport_id"] for ligne in lignes}
                manquants = [e for e in a_faire[jour] if e.airport_id not in vus]
                # Prévision vide sur une journée qui n'est plus d'hier : son
                # historique ne remonte pas jusque-là, la réanalyse prend le relais.
                if url == PREVISION_URL and manquants and (reference - jour).days > 2:
                    lignes += recuperer_journee(http, jour, manquants, maintenant, ARCHIVE_URL)
                nouvelles += lignes
            except (httpx.HTTPError, ValueError) as exc:
                # Une journée en échec n'empêche pas les autres ; elle sera
                # redemandée au passage suivant.
                logger.warning("Météo du %s non récupérée : %s", jour, exc)
    finally:
        if proprietaire:
            http.close()

    if not nouvelles:
        return IngestedWeather(uri=None, journees=0, aeroports_jours=0, lignes=0)

    table = pa.Table.from_pylist(nouvelles, schema=SCHEMA)
    if existante is not None and existante.num_rows:
        table = pa.concat_tables([existante.cast(SCHEMA), table])
    resultat = write_parquet(CLE, table, settings)
    couples = {(ligne["airport_id"], ligne["jour"]) for ligne in nouvelles}
    logger.info(
        "Météo des écarts : %d couple(s) aéroport-jour ajouté(s) sur %d journée(s)",
        len(couples),
        len({jour for _, jour in couples}),
    )
    return IngestedWeather(
        uri=resultat.uri,
        journees=len({jour for _, jour in couples}),
        aeroports_jours=len(couples),
        lignes=len(nouvelles),
    )
