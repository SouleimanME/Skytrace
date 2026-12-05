"""Itineraire d'un vol : aeroport de depart et de destination (adsbdb).

POURQUOI UNE SOURCE EXTERIEURE. Le signal ADS-B ne transporte ni l'origine
ni la destination d'un vol : seulement la position, l'altitude, la vitesse,
le cap et l'indicatif radio (AFR470). L'itinéraire se deduit de l'indicatif,
que les compagnies attribuent a une ligne reguliere : AFR470, c'est
Paris-Charles-de-Gaulle vers Maurice. adsbdb.com tient cette correspondance,
alimentee par la communaute, et l'expose sans cle d'API.

POURQUOI ELLE EST VERIFIEE. Cette correspondance est une ROUTE PUBLIEE, pas
une observation : une compagnie peut reaffecter un indicatif, un vol peut
etre derive, et la base peut etre en retard. L'itineraire n'est donc affiche
que s'il passe par la position effectivement observee : le detour impose par
le passage a cette position doit rester modeste au regard de la distance
directe (voir `est_coherent`). Sinon la fiche le dit, au lieu de dessiner un
trajet que l'avion n'est manifestement pas en train de faire.

Comme pour les photos, l'absence d'itineraire est un cas normal (vols
prives, militaires, indicatifs inconnus) et un probleme reseau ne doit
jamais empecher l'affichage de la fiche.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import httpx

from skytrace.logging_conf import get_logger
from skytrace.photos import USER_AGENT

logger = get_logger(__name__)

ROUTE_URL = "https://api.adsbdb.com/v0/callsign/{callsign}"

#: Un indicatif OACI : lettres et chiffres, huit au plus. La valeur finit
#: dans une URL ; tout ce qui n'a pas cette forme n'est pas envoye.
_INDICATIF = re.compile(r"[A-Z0-9]{3,8}")

RAYON_TERRE_KM = 6371.0

#: Tolerance du controle de coherence. Passer par la position observee peut
#: allonger le trajet direct de 25 %, plus 300 km : les routes aeriennes ne
#: suivent pas le grand cercle (couloirs, vents, contournements), et la
#: position elle-meme date de quelques minutes.
DETOUR_RELATIF = 1.25
DETOUR_FIXE_KM = 300.0


@dataclass(frozen=True)
class Aeroport:
    icao: str
    iata: str | None
    nom: str
    ville: str | None
    pays: str | None
    latitude: float
    longitude: float

    @property
    def code(self) -> str:
        """Code affiche : IATA (CDG) s'il existe, sinon OACI (LFPG)."""
        return self.iata or self.icao


@dataclass(frozen=True)
class Itineraire:
    indicatif: str
    depart: Aeroport
    arrivee: Aeroport


def indicatif_valide(indicatif: str | None) -> str | None:
    """Indicatif normalise (majuscules, sans espaces), ou None s'il est mal forme."""
    if not isinstance(indicatif, str):
        return None
    propre = indicatif.strip().upper()
    return propre if _INDICATIF.fullmatch(propre) else None


def _aeroport(brut: dict) -> Aeroport | None:
    try:
        latitude, longitude = float(brut["latitude"]), float(brut["longitude"])
        icao = str(brut["icao_code"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None
    return Aeroport(
        icao=icao,
        iata=brut.get("iata_code") or None,
        nom=str(brut.get("name") or icao),
        ville=brut.get("municipality") or None,
        pays=brut.get("country_name") or None,
        latitude=latitude,
        longitude=longitude,
    )


def fetch_route(
    indicatif: str | None,
    *,
    http: httpx.Client | None = None,
    timeout: float = 8.0,
) -> Itineraire | None:
    """Itineraire publie pour cet indicatif, ou None s'il est inconnu ou injoignable."""
    propre = indicatif_valide(indicatif)
    if propre is None:
        return None

    owns_http = http is None
    http = http or httpx.Client(timeout=timeout, follow_redirects=True)
    try:
        reponse = http.get(ROUTE_URL.format(callsign=propre), headers={"User-Agent": USER_AGENT})
        if reponse.status_code != 200:
            logger.debug("Itineraire indisponible pour %s (HTTP %s)", propre, reponse.status_code)
            return None
        corps = reponse.json().get("response")
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("Itineraire indisponible pour %s : %s", propre, exc)
        return None
    finally:
        if owns_http:
            http.close()

    route = corps.get("flightroute") if isinstance(corps, dict) else None
    if not isinstance(route, dict):
        return None
    depart = _aeroport(route.get("origin") or {})
    arrivee = _aeroport(route.get("destination") or {})
    if depart is None or arrivee is None or depart.icao == arrivee.icao:
        return None
    return Itineraire(indicatif=propre, depart=depart, arrivee=arrivee)


# ---------------------------------------------------------------------------
# Geometrie
# ---------------------------------------------------------------------------
def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance orthodromique (grand cercle), formule de haversine."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * RAYON_TERRE_KM * math.asin(min(1.0, math.sqrt(a)))


def est_coherent(itineraire: Itineraire, latitude: float, longitude: float) -> bool:
    """L'itineraire publie passe-t-il par la position observee ?"""
    d, a = itineraire.depart, itineraire.arrivee
    direct = distance_km(d.latitude, d.longitude, a.latitude, a.longitude)
    par_la = distance_km(d.latitude, d.longitude, latitude, longitude) + distance_km(
        latitude, longitude, a.latitude, a.longitude
    )
    return par_la <= DETOUR_RELATIF * direct + DETOUR_FIXE_KM


def avancement(itineraire: Itineraire, latitude: float, longitude: float) -> float:
    """Part du trajet deja parcourue, entre 0 et 1."""
    d, a = itineraire.depart, itineraire.arrivee
    fait = distance_km(d.latitude, d.longitude, latitude, longitude)
    reste = distance_km(latitude, longitude, a.latitude, a.longitude)
    return 0.0 if fait + reste == 0 else fait / (fait + reste)


def grand_cercle(
    lat1: float, lon1: float, lat2: float, lon2: float, points: int = 64
) -> list[list[float]]:
    """Points [longitude, latitude] le long du grand cercle, de 1 vers 2.

    C'est le trajet le plus court sur la sphere, qui parait courbe sur une
    carte en Mercator (Paris-Maurice passe au-dessus de l'Egypte, pas en
    ligne droite). Les longitudes sont "deroulees" : au passage de
    l'antimeridien, 179 puis -179 deviendrait un trait traversant toute la
    carte ; on ecrit 179 puis 181 et deck.gl le dessine d'un tenant.
    """
    p1, l1, p2, l2 = map(math.radians, (lat1, lon1, lat2, lon2))
    d = 2 * math.asin(
        min(
            1.0,
            math.sqrt(
                math.sin((p2 - p1) / 2) ** 2
                + math.cos(p1) * math.cos(p2) * math.sin((l2 - l1) / 2) ** 2
            ),
        )
    )
    if d < 1e-9:
        return [[lon1, lat1], [lon2, lat2]]

    chemin: list[list[float]] = []
    for i in range(points + 1):
        f = i / points
        a = math.sin((1 - f) * d) / math.sin(d)
        b = math.sin(f * d) / math.sin(d)
        x = a * math.cos(p1) * math.cos(l1) + b * math.cos(p2) * math.cos(l2)
        y = a * math.cos(p1) * math.sin(l1) + b * math.cos(p2) * math.sin(l2)
        z = a * math.sin(p1) + b * math.sin(p2)
        lat = math.degrees(math.atan2(z, math.hypot(x, y)))
        lon = math.degrees(math.atan2(y, x))
        if chemin:
            precedente = chemin[-1][0]
            lon += 360 * round((precedente - lon) / 360)
        chemin.append([lon, lat])
    return chemin
