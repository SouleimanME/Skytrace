"""Le décollage du vol en cours, lu dans la trace du jour d'adsb.lol.

POURQUOI CETTE SOURCE. Le relevé d'OpenSky est horaire : il situe un
décollage à une heure près (« entre 15 h 44 et 16 h 44 »). adsb.lol garde,
pour chaque appareil, toutes les positions reçues dans la journée, à
quelques secondes d'intervalle. Le passage du sol à l'air y date le
décollage à la minute, et sa position désigne l'aéroport de départ.

CE QUE LA TRACE NE DIT PAS. Ni horaire prévu ni destination : le signal
ADS-B ne les transporte pas. La destination reste celle de l'itinéraire
publié (`routes`), et l'heure d'arrivée une estimation, à vitesse constante.

UN DÉCOLLAGE N'EST AFFIRMÉ QUE S'IL A ÉTÉ VU. La trace commence souvent en
l'air : l'avion a décollé hors de portée des récepteurs bénévoles. On ne
date alors pas son décollage ; on dit depuis quand il est suivi.

LE QUOTA. Ce point d'accès est compté : 500 requêtes par jour et par
adresse IP sans clé. Le tableau de bord ne l'interroge qu'au clic sur un
avion, garde la réponse dix minutes, et s'impose un plafond quotidien bien
au-dessous du quota (voir `Budget`). Un refus (429) suspend les appels
pendant la durée demandée.

LA VIE PRIVÉE. Comme pour le relevé ouvert (`ingestion.adsblol`), un
appareil inscrit aux programmes PIA ou LADD n'est pas décrit.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

import httpx

from skytrace.logging_conf import get_logger
from skytrace.photos import USER_AGENT

logger = get_logger(__name__)

TRACE_URL = "https://api.adsb.lol/1/trace/full/{icao}"

#: La seule valeur qui entre dans l'URL : six chiffres hexadécimaux.
_ICAO24 = re.compile(r"[0-9a-f]{6}")

#: Bits de `dbFlags` : 4 = PIA (adresse privée), 8 = LADD (affichage limité).
CONFIDENTIEL = 4 | 8

#: Bit 2 du champ `flags` d'un point : readsb y marque le début d'un vol
#: (une séparation entre un atterrissage et le décollage suivant).
NOUVEAU_VOL = 2
#: Au-delà de cet écart entre deux points, ce n'est plus le même vol. Large :
#: un vol transatlantique passe des heures hors de portée des récepteurs.
ECART_MAX_S = 12 * 3600
#: Un point au sol plus ancien que cela avant le premier point en l'air n'est
#: pas le roulage du décollage : l'avion a pu attendre des heures au parking.
ROULAGE_MAX_S = 30 * 60
#: Un premier point en l'air sous cette altitude est le décollage lui-même :
#: à 2 000 ft, un avion de ligne a quitté la piste depuis une minute environ.
ALTITUDE_DECOLLAGE_FT = 2000
#: Une trace dont le dernier point est plus vieux ne décrit plus un vol en cours.
FRAICHEUR_MAX_S = 2 * 3600
#: Une réponse plus lourde est anormale : une journée chargée pèse 1 Mo.
TAILLE_MAX = 8 * 1024 * 1024

#: Plafond d'appels par jour, sous le quota de 500 par adresse IP.
APPELS_PAR_JOUR = 300


@dataclass(frozen=True)
class Decollage:
    """Le début du vol en cours selon la trace.

    `vu` dit si le décollage lui-même a été capté. Sinon, `instant` et la
    position sont ceux du premier point reçu du vol, déjà en l'air.
    """

    instant: datetime
    latitude: float
    longitude: float
    vu: bool


class Budget:
    """Le nombre d'appels du jour, et la pause imposée après un refus.

    Partagé par toutes les sessions d'un même processus : le quota d'adsb.lol
    est celui de l'adresse IP du serveur, pas celui d'un visiteur.
    """

    def __init__(self, par_jour: int = APPELS_PAR_JOUR) -> None:
        self.par_jour = par_jour
        self._jour: date | None = None
        self._appels = 0
        self._repos_jusqua = 0.0
        self._verrou = threading.Lock()

    def prendre(self, maintenant: float | None = None) -> bool:
        """Réserve un appel ; False si le plafond du jour ou une pause l'interdit."""
        instant = time.time() if maintenant is None else maintenant
        jour = datetime.fromtimestamp(instant, tz=UTC).date()
        with self._verrou:
            if jour != self._jour:
                self._jour, self._appels = jour, 0
            if instant < self._repos_jusqua or self._appels >= self.par_jour:
                return False
            self._appels += 1
            return True

    def reposer(self, secondes: float, maintenant: float | None = None) -> None:
        instant = time.time() if maintenant is None else maintenant
        with self._verrou:
            self._repos_jusqua = max(self._repos_jusqua, instant + max(0.0, min(secondes, 86400)))


BUDGET = Budget()


def icao_valide(valeur: Any) -> str | None:
    if not isinstance(valeur, str):
        return None
    candidat = valeur.strip().lower()
    return candidat if _ICAO24.fullmatch(candidat) else None


def _attente(entete: str | None) -> float:
    """La pause demandée par `Retry-After`, en secondes ; dix minutes sinon."""
    try:
        secondes = float(entete or "600")
    except ValueError:
        return 600.0
    return secondes if math.isfinite(secondes) else 600.0


def fetch_trace(
    icao: str,
    *,
    http: httpx.Client | None = None,
    budget: Budget = BUDGET,
    timeout: float = 8.0,
) -> dict | None:
    """La trace du jour de l'appareil, ou None (inconnu, refus, panne, plafond)."""
    propre = icao_valide(icao)
    if propre is None or not budget.prendre():
        return None
    possede = http is None
    http = http or httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        with http.stream(
            "GET", TRACE_URL.format(icao=propre), headers={"User-Agent": USER_AGENT}
        ) as reponse:
            if reponse.status_code == 429:
                attente = _attente(reponse.headers.get("Retry-After"))
                budget.reposer(attente)
                logger.info("Trace adsb.lol refusée (quota) : pause de %.0f s", attente)
                return None
            if reponse.status_code != 200:
                return None
            # La taille se compte EN LISANT, une fois décompressée : mesurée
            # après coup, une réponse démesurée aurait déjà rempli la mémoire.
            lu = bytearray()
            for morceau in reponse.iter_bytes():
                lu += morceau
                if len(lu) > TAILLE_MAX:
                    logger.warning("Trace adsb.lol trop lourde pour %s : abandon", propre)
                    return None
        corps = json.loads(lu)
    except (httpx.HTTPError, ValueError) as exc:
        logger.debug("Trace adsb.lol indisponible pour %s : %s", propre, exc)
        return None
    finally:
        if possede:
            http.close()
    return corps if isinstance(corps, dict) else None


def _nombre(valeur: Any) -> float | None:
    if isinstance(valeur, bool) or not isinstance(valeur, int | float):
        return None
    return float(valeur) if math.isfinite(valeur) else None


def _points(trace: dict) -> list[tuple[float, float, float, float | None, int]]:
    """(instant, latitude, longitude, altitude ou None au sol, drapeaux), points valides."""
    debut = _nombre(trace.get("timestamp"))
    brut = trace.get("trace")
    if debut is None or not isinstance(brut, list):
        return []
    points = []
    for point in brut:
        if not isinstance(point, list) or len(point) < 4:
            continue
        decalage, lat, lon = _nombre(point[0]), _nombre(point[1]), _nombre(point[2])
        if decalage is None or lat is None or lon is None:
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        if point[3] == "ground":
            altitude = None
        else:
            altitude = _nombre(point[3])
            if altitude is None:
                continue
        drapeaux = point[6] if len(point) > 6 else 0
        if isinstance(drapeaux, bool) or not isinstance(drapeaux, int):
            drapeaux = 0
        points.append((debut + decalage, lat, lon, altitude, drapeaux))
    points.sort(key=lambda p: p[0])
    return points


def decollage(trace: dict | None, maintenant: float | None = None) -> Decollage | None:
    """Le décollage du vol en cours, ou None si l'appareil n'est pas en vol."""
    if not isinstance(trace, dict):
        return None
    drapeaux = trace.get("dbFlags")
    if isinstance(drapeaux, int) and not isinstance(drapeaux, bool) and drapeaux & CONFIDENTIEL:
        return None
    points = _points(trace)
    if not points:
        return None
    instant = time.time() if maintenant is None else maintenant
    dernier = points[-1]
    if dernier[3] is None or instant - dernier[0] > FRAICHEUR_MAX_S:
        return None

    # On remonte le vol en cours jusqu'au sol, au marqueur de début de vol
    # de readsb, ou à un trou de douze heures.
    debut = len(points) - 1
    while debut > 0 and not points[debut][4] & NOUVEAU_VOL:
        precedent = points[debut - 1]
        if precedent[3] is None or points[debut][0] - precedent[0] > ECART_MAX_S:
            break
        debut -= 1
    premier = points[debut]
    avant = points[debut - 1] if debut > 0 else None
    vu_au_sol = avant is not None and avant[3] is None and premier[0] - avant[0] <= ROULAGE_MAX_S
    vu = vu_au_sol or (premier[3] is not None and premier[3] <= ALTITUDE_DECOLLAGE_FT)
    return Decollage(
        instant=datetime.fromtimestamp(premier[0], tz=UTC).replace(microsecond=0),
        latitude=premier[1],
        longitude=premier[2],
        vu=vu,
    )
