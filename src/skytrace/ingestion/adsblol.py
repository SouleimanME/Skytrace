"""Relevé ouvert : vingt zones du monde vues par adsb.lol, sous licence ODbL.

POURQUOI UNE SECONDE SOURCE. Les conditions d'OpenSky interdisent de
redistribuer ses données (article 3(iii) de leur licence). Les tables
dérivées d'OpenSky peuvent nourrir des graphiques, pas être téléchargées.
adsb.lol publie au contraire son API et ses données sous Open Database
License : on peut les republier, à condition de citer la source et de
garder la même licence. C'est ce relevé qui alimente la page des données
ouvertes.

CE QU'ON NE PEUT PAS EN ATTENDRE. adsb.lol est un réseau de récepteurs
bénévoles, comme OpenSky : il voit bien l'Europe et l'Amérique du Nord, mal
l'Afrique. Le 7 décembre 2026 vers 11 h UTC, dans un rayon de 250 milles
nautiques : 99 avions autour de Paris, 19 autour du Caire, 3 autour de
Johannesburg, 2 autour de Nairobi, aucun autour de Lagos. Combler ce trou
demande de l'ADS-B satellitaire, qui est payant partout. Sept des vingt
zones sont africaines précisément pour MESURER ce trou, heure après heure.

POURQUOI VINGT ZONES. L'API gratuite ne donne pas le monde entier : elle
répond par cercle de 250 milles nautiques au plus, avec 500 requêtes par
jour sans clé (1 000 avec une clé gratuite). Vingt zones par heure font 480
requêtes par jour. Un passage rejoué dans la même heure ne redemande rien :
le fichier de l'heure existe déjà.

LA VIE PRIVÉE D'ABORD. Les appareils inscrits aux programmes de
confidentialité de la FAA (LADD : affichage limité ; PIA : adresse
temporaire) sont retirés avant écriture. Une donnée ouverte est publiée
pour toujours : on n'y met pas ce que le propriétaire a demandé de taire.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx
import pyarrow as pa

from skytrace.config import Settings, get_settings
from skytrace.logging_conf import get_logger

logger = get_logger(__name__)

BASE_URL = "https://api.adsb.lol"
RAYON_NM = 250
PREFIXE = "adsblol"
#: Hors de `adsblol/` : le motif des positions ne doit pas le ramasser.
CLE_ZONES = "adsblol_zones/zones.parquet"
#: Une ligne par zone qui a répondu : distingue « personne dans le ciel » de
#: « zone non interrogée » (quota, panne), que les positions seules confondent.
PREFIXE_INTERROGATIONS = "adsblol_interrogations"
#: Au-delà, la position est périmée : l'appareil n'est plus vraiment là.
POSITION_MAX_S = 60
#: Bits de `dbFlags` : 4 = PIA (adresse privée), 8 = LADD (affichage limité).
CONFIDENTIEL = 4 | 8
#: Pause entre deux zones. L'API limite aussi les rafales : quelques
#: requêtes rapprochées suffisent pour un 429 avec « Retry-After » de 2 à
#: 10 s. Trois secondes d'écart : un relevé dure une minute, sans refus.
PAUSE_S = 3.0
#: Un 429 qui demande d'attendre au plus cela est une rafale ; le quota du
#: jour, lui, renvoie à la fin d'une fenêtre de 24 h.
RAFALE_MAX_S = 60
ESSAIS_PAR_ZONE = 4


@dataclass(frozen=True)
class Zone:
    code: str
    nom: str
    continent: str
    lat: float
    lon: float


#: Centrées sur un grand aéroport ; l'Afrique est surreprésentée à dessein.
ZONES: tuple[Zone, ...] = (
    Zone("LHR", "Londres", "Europe", 51.47, -0.45),
    Zone("CDG", "Paris", "Europe", 49.01, 2.55),
    Zone("FRA", "Francfort", "Europe", 50.03, 8.57),
    Zone("IST", "Istanbul", "Europe", 41.26, 28.74),
    Zone("CAI", "Le Caire", "Afrique", 30.12, 31.41),
    Zone("CMN", "Casablanca", "Afrique", 33.37, -7.59),
    Zone("DSS", "Dakar", "Afrique", 14.67, -17.07),
    Zone("LOS", "Lagos", "Afrique", 6.58, 3.32),
    Zone("ADD", "Addis-Abeba", "Afrique", 8.98, 38.80),
    Zone("NBO", "Nairobi", "Afrique", -1.32, 36.93),
    Zone("JNB", "Johannesburg", "Afrique", -26.14, 28.25),
    Zone("DXB", "Dubaï", "Asie", 25.25, 55.36),
    Zone("SIN", "Singapour", "Asie", 1.36, 103.99),
    Zone("HND", "Tokyo", "Asie", 35.55, 139.78),
    Zone("ATL", "Atlanta", "Amérique du Nord", 33.64, -84.43),
    Zone("JFK", "New York", "Amérique du Nord", 40.64, -73.78),
    Zone("LAX", "Los Angeles", "Amérique du Nord", 33.94, -118.41),
    Zone("GRU", "São Paulo", "Amérique du Sud", -23.43, -46.47),
    Zone("BOG", "Bogota", "Amérique du Sud", 4.70, -74.15),
    Zone("SYD", "Sydney", "Océanie", -33.95, 151.18),
)

SCHEMA = pa.schema(
    [
        ("snapshot_at", pa.timestamp("s", tz="UTC")),
        ("zone", pa.string()),
        ("hex", pa.string()),
        ("callsign", pa.string()),
        ("registration", pa.string()),
        ("type_code", pa.string()),
        ("latitude", pa.float64()),
        ("longitude", pa.float64()),
        ("altitude_ft", pa.int32()),
        ("au_sol", pa.bool_()),
        ("vitesse_kt", pa.float64()),
        ("cap_deg", pa.float64()),
        ("source_position", pa.string()),
        ("distance_nm", pa.float64()),
        ("ingested_at", pa.timestamp("s", tz="UTC")),
    ]
)


SCHEMA_INTERROGATIONS = pa.schema(
    [
        ("heure", pa.timestamp("s", tz="UTC")),
        ("zone", pa.string()),
        ("repondu_at", pa.timestamp("s", tz="UTC")),
        ("appareils_recus", pa.int32()),
        ("appareils_retenus", pa.int32()),
    ]
)


class QuotaAtteintError(RuntimeError):
    """Le quota du jour est épuisé : on s'arrête là pour cette heure."""


class RafaleError(RuntimeError):
    """Trop de requêtes rapprochées : attendre quelques secondes suffit."""

    def __init__(self, attente_s: float) -> None:
        super().__init__(f"rafale, attendre {attente_s:g} s")
        self.attente_s = attente_s


@dataclass(frozen=True)
class ReleveOuvert:
    cle: str | None
    zones: int
    lignes: int
    saute: bool = False


def cle_horaire(instant: datetime, prefixe: str = PREFIXE) -> str:
    """Un fichier par heure UTC : le rejouer dans l'heure ne redemande rien."""
    return f"{prefixe}/ingest_date={instant:%Y-%m-%d}/zones_{instant:%H}.parquet"


def _texte(valeur: Any) -> str | None:
    texte = str(valeur).strip() if valeur is not None else ""
    return texte or None


def _nombre(valeur: Any) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, int | float):
        return None
    return float(valeur)


def _instant(reponse: dict[str, Any]) -> datetime:
    """L'heure de la réponse selon adsb.lol (`now`, en millisecondes)."""
    now = reponse.get("now")
    if isinstance(now, bool) or not isinstance(now, int | float) or now <= 0:
        return datetime.now(UTC).replace(microsecond=0)
    return datetime.fromtimestamp(now / 1000, tz=UTC).replace(microsecond=0)


def lignes_de_zone(reponse: dict[str, Any], zone: Zone, ingere: datetime) -> list[dict[str, Any]]:
    """Les appareils d'une réponse, nettoyés ; confidentiels et périmés retirés."""
    instant = _instant(reponse)
    lignes = []
    for avion in reponse.get("ac") or []:
        if not isinstance(avion, dict):
            continue
        hex_ = _texte(avion.get("hex"))
        lat, lon = _nombre(avion.get("lat")), _nombre(avion.get("lon"))
        if not hex_ or lat is None or lon is None:
            continue
        drapeaux = avion.get("dbFlags")
        if isinstance(drapeaux, int) and drapeaux & CONFIDENTIEL:
            continue
        # Une adresse commençant par « ~ » n'est pas une adresse OACI
        # (cible TIS-B ou adresse non transmise) : rien à y rattacher.
        if hex_.startswith("~"):
            continue
        vu = _nombre(avion.get("seen_pos"))
        if vu is not None and vu > POSITION_MAX_S:
            continue
        altitude = avion.get("alt_baro")
        au_sol = altitude == "ground"
        lignes.append(
            {
                "snapshot_at": instant,
                "zone": zone.code,
                "hex": hex_.lower(),
                "callsign": _texte(avion.get("flight")),
                "registration": _texte(avion.get("r")),
                "type_code": _texte(avion.get("t")),
                "latitude": lat,
                "longitude": lon,
                "altitude_ft": None if au_sol or _nombre(altitude) is None else int(altitude),
                "au_sol": au_sol,
                "vitesse_kt": _nombre(avion.get("gs")),
                "cap_deg": _nombre(avion.get("track")),
                "source_position": _texte(avion.get("type")),
                "distance_nm": _nombre(avion.get("dst")),
                "ingested_at": ingere,
            }
        )
    return lignes


def _attente(reponse: httpx.Response) -> float | None:
    try:
        return float(reponse.headers.get("Retry-After", ""))
    except ValueError:
        return None


def recuperer_zone(http: httpx.Client, zone: Zone) -> dict[str, Any]:
    reponse = http.get(f"/v2/point/{zone.lat}/{zone.lon}/{RAYON_NM}")
    if reponse.status_code == 429:
        attente = _attente(reponse)
        if attente is not None and 0 <= attente <= RAFALE_MAX_S:
            raise RafaleError(attente)
        raise QuotaAtteintError("quota adsb.lol atteint")
    reponse.raise_for_status()
    return reponse.json()


def _recuperer_avec_patience(http: httpx.Client, zone: Zone, pause_s: float) -> dict[str, Any]:
    for essai in range(ESSAIS_PAR_ZONE):
        try:
            return recuperer_zone(http, zone)
        except RafaleError as rafale:
            if essai == ESSAIS_PAR_ZONE - 1:
                raise QuotaAtteintError("rafale persistante") from rafale
            if pause_s:
                time.sleep(rafale.attente_s + pause_s)
    raise AssertionError("inatteignable")  # pragma: no cover


def ingest_adsblol(
    settings: Settings | None = None,
    *,
    http: httpx.Client | None = None,
    maintenant: datetime | None = None,
    pause_s: float = PAUSE_S,
) -> ReleveOuvert:
    """Le relevé ouvert de l'heure, s'il n'est pas déjà écrit."""
    from skytrace.storage import object_age_seconds, write_parquet

    settings = settings or get_settings()
    maintenant = maintenant or datetime.now(UTC)
    cle = cle_horaire(maintenant)
    if object_age_seconds(cle, settings) is not None:
        return ReleveOuvert(cle=cle, zones=0, lignes=0, saute=True)

    entetes = {"User-Agent": "skytrace/0.1 (portfolio data pipeline)"}
    # Un secret GitHub non defini arrive comme une chaine vide : pas de cle.
    cle_api = (
        settings.adsblol_api_key.get_secret_value().strip() if settings.adsblol_api_key else ""
    )
    if cle_api:
        entetes["x-api-key"] = cle_api
    proprietaire = http is None
    http = http or httpx.Client(
        base_url=BASE_URL, timeout=settings.request_timeout, headers=entetes
    )

    lignes: list[dict[str, Any]] = []
    interrogations: list[dict[str, Any]] = []
    heure = maintenant.replace(minute=0, second=0, microsecond=0)
    zones = 0
    try:
        for rang, zone in enumerate(ZONES):
            if rang and pause_s:
                time.sleep(pause_s)
            try:
                reponse = _recuperer_avec_patience(http, zone, pause_s)
            except QuotaAtteintError:
                logger.warning("Quota adsb.lol atteint après %d zone(s) : relevé partiel.", zones)
                break
            except (httpx.HTTPError, ValueError) as exc:
                logger.warning("Zone %s ignorée : %s", zone.code, type(exc).__name__)
                continue
            retenues_zone = lignes_de_zone(reponse, zone, maintenant)
            lignes += retenues_zone
            zones += 1
            recus = reponse.get("ac")
            interrogations.append(
                {
                    "heure": heure,
                    "zone": zone.code,
                    "repondu_at": _instant(reponse),
                    "appareils_recus": len(recus) if isinstance(recus, list) else 0,
                    "appareils_retenus": len(retenues_zone),
                }
            )
    finally:
        if proprietaire:
            http.close()

    if not zones:
        return ReleveOuvert(cle=None, zones=0, lignes=0)

    # Les cercles se recouvrent (Londres, Paris, Francfort) : un appareil vu
    # depuis deux zones est rattaché à la plus proche.
    retenues: dict[str, dict[str, Any]] = {}
    for ligne in lignes:
        deja = retenues.get(ligne["hex"])
        if deja is None or (ligne["distance_nm"] or 1e9) < (deja["distance_nm"] or 1e9):
            retenues[ligne["hex"]] = ligne
    table = pa.Table.from_pylist(list(retenues.values()), schema=SCHEMA)
    write_parquet(cle, table, settings)
    write_parquet(
        cle_horaire(maintenant, PREFIXE_INTERROGATIONS),
        pa.Table.from_pylist(interrogations, schema=SCHEMA_INTERROGATIONS),
        settings,
    )
    write_parquet(CLE_ZONES, table_des_zones(), settings)
    return ReleveOuvert(cle=cle, zones=zones, lignes=table.num_rows)


def table_des_zones() -> pa.Table:
    """Le référentiel des zones, écrit avec le relevé pour que dbt le lise."""
    return pa.Table.from_pylist(
        [
            {"zone": z.code, "nom": z.nom, "continent": z.continent,
             "latitude": z.lat, "longitude": z.lon, "rayon_nm": RAYON_NM}
            for z in ZONES
        ]
    )  # fmt: skip
