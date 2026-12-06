"""Trafic en DIRECT : le ciel du monde maintenant, lu chez OpenSky a la demande.

La carte du radar montrait le dernier releve STOCKE, vieux d'une heure au
plus (la collecte est horaire). Ce module lit l'etat courant du trafic
mondial au moment ou quelqu'un regarde, sans rien ecrire dans le lac : le
direct est une vue, l'historique reste le travail du collecteur.

LE QUOTA. Un appel mondial coute 4 credits OpenSky ; un compte en a 4 000 par
jour, un acces anonyme 400. Trois garde-fous empechent la demo d'epuiser ce
qui revient au collecteur :

  * un seul appel par intervalle pour TOUS les visiteurs : le tableau de bord
    garde la reponse en cache, partagee entre les sessions (voir
    `intervalle_s`) ;
  * un budget a part, la moitie du quota du compte, tenu dans son propre
    compteur (`.live_ledger.json`) ;
  * l'echec est mis en cache comme la reussite : OpenSky indisponible n'est
    pas rappele a chaque rafraichissement de chaque visiteur.

Quand le direct est indisponible (panne, quota, acces refuse), la carte
retombe sur le dernier releve stocke et le dit.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime

import pandas as pd

from skytrace.config import BOUNDING_BOXES, Settings
from skytrace.logging_conf import get_logger
from skytrace.opensky.schema import state_vector_to_row

logger = get_logger(__name__)

PIEDS_PAR_METRE = 3.28084
NOEUDS_PAR_MS = 1.943844

#: Memes seuils que `fct_aircraft_positions` : la carte en direct et la carte
#: stockee doivent classer un appareil de la meme facon.
SEUIL_TAUX_MS = 1.5
POSITION_PERIMEE_S = 300

CODES_DETRESSE = {"7500": "detournement", "7600": "panne radio", "7700": "urgence generale"}


@dataclass(frozen=True)
class Direct:
    """Resultat d'une lecture en direct : des positions, ou la raison de leur absence."""

    positions: pd.DataFrame | None
    lu_le: datetime
    erreur: str | None = None
    ecartees: int = 0


def intervalle_s(settings: Settings) -> int:
    """Duree pendant laquelle une lecture sert a tous les visiteurs.

    90 s avec un compte (assez pour voir les avions avancer) ; 5 min sans,
    pour que les 200 credits laisses a la demo couvrent une journee de
    visites plutot qu'une heure.
    """
    return 300 if settings.is_anonymous else 90


def budget_direct(settings: Settings) -> int:
    """Credits par jour reserves au direct : la moitie du quota du compte."""
    explicite = os.environ.get("SKYTRACE_LIVE_CREDIT_BUDGET")
    if explicite and explicite.isdigit():
        return int(explicite)
    return settings.resolved_credit_budget // 2


def phase(sur_le_sol: bool | None, taux_ms: float | None) -> str:
    if sur_le_sol:
        return "sol"
    if taux_ms is None or pd.isna(taux_ms):
        return "inconnu"
    if taux_ms > SEUIL_TAUX_MS:
        return "montee"
    if taux_ms < -SEUIL_TAUX_MS:
        return "descente"
    return "croisiere"


def vers_positions(vecteurs: list[list], instant: int) -> tuple[pd.DataFrame, int]:
    """Vecteurs OpenSky -> colonnes de `fct_aircraft_positions`. Rend aussi les ecartees."""
    lignes = [state_vector_to_row(v) for v in vecteurs]
    brut = pd.DataFrame(lignes)
    if brut.empty:
        return pd.DataFrame(), 0
    brut = brut.dropna(subset=["latitude", "longitude", "icao24"])
    age = instant - brut["time_position"].fillna(instant)
    perimees = age > POSITION_PERIMEE_S
    brut = brut[~perimees]

    positions = pd.DataFrame(
        {
            "aircraft_icao24": brut["icao24"].str.lower(),
            "callsign": brut["callsign"].str.strip().replace("", None),
            "origin_country": brut["origin_country"],
            "latitude": brut["latitude"],
            "longitude": brut["longitude"],
            "heading_deg": brut["true_track"],
            "barometric_altitude_ft": brut["baro_altitude"] * PIEDS_PAR_METRE,
            "ground_speed_kt": brut["velocity"] * NOEUDS_PAR_MS,
            "flight_phase": [
                phase(s, t) for s, t in zip(brut["on_ground"], brut["vertical_rate"], strict=True)
            ],
            "emergency_kind": brut["squawk"].map(CODES_DETRESSE),
            "snapshot_at": pd.Timestamp(datetime.fromtimestamp(instant, tz=UTC)),
        }
    ).drop_duplicates(subset="aircraft_icao24")
    return positions.reset_index(drop=True), int(perimees.sum())


def lire(settings: Settings) -> Direct:
    """Lit le trafic mondial maintenant. Ne leve jamais : l'echec est un resultat."""
    from skytrace.opensky.client import CreditLedger, OpenSkyClient

    maintenant = datetime.now(UTC)
    compteur = CreditLedger(
        settings.resolved_data_dir / ".live_ledger.json", budget_direct(settings)
    )
    try:
        settings.resolved_data_dir.mkdir(parents=True, exist_ok=True)
        with OpenSkyClient(settings, ledger=compteur) as client:
            releve = client.get_states(BOUNDING_BOXES["world"])
    except Exception as exc:  # noqa: BLE001 - toute panne mene au meme repli
        logger.warning("Direct indisponible : %s", exc)
        message = (
            "quota du direct atteint pour aujourd'hui"
            if type(exc).__name__ == "CreditBudgetExceededError"
            else "OpenSky ne repond pas"
        )
        return Direct(positions=None, lu_le=maintenant, erreur=message)

    positions, ecartees = vers_positions(releve.vectors, releve.snapshot_ts)
    if positions.empty:
        return Direct(positions=None, lu_le=maintenant, erreur="reponse vide d'OpenSky")
    return Direct(positions=positions, lu_le=releve.snapshot_at, ecartees=ecartees)
