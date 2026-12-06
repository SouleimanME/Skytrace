"""Le trafic observé comparé à ses habitudes : la normale horaire, et les déroutements.

Deux questions posées au relevé affiché (en direct ou stocké), avec deux
tables de l'entrepôt pour y répondre :

  * `fct_normale_horaire` : combien d'avions volent d'habitude à cette heure
    de la semaine, dans le monde et autour de chaque aéroport actif ;
  * `fct_destinations_habituelles` : où chaque indicatif atterrit d'habitude.

Tout ce qui suit est du calcul pur sur des tableaux pandas, sans accès au
réseau ni à l'entrepôt : le tableau de bord fournit les tables, ce module
répond, et les tests le vérifient sans infrastructure.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

RAYON_TERRE_KM = 6371.0

#: Mêmes paramètres que dbt (`airport_activity_radius_km`, `approach_altitude_m`) :
#: la présence comptée en direct doit être celle dont la normale est faite.
RAYON_AEROPORT_KM = 8.0
ALTITUDE_APPROCHE_FT = 1200 * 3.28084

#: Seuils du signal "déroutement probable". Tous sont nécessaires.
JOURS_HABITUDE_MIN = 4  # l'indicatif a été vu en approche au moins 4 jours
PART_DOMINANTE_MIN = 0.6  # et 60 % de ces jours vers la même destination
PART_ICI_MAX = 0.1  # l'aéroport approché n'est pas (ou presque pas) habituel
ELOIGNEMENT_MIN_KM = 150.0  # et la destination habituelle est loin

#: Seuils d'un aéroport "hors de ses habitudes" à une heure donnée.
NORMALE_AEROPORT_MIN = 5.0
ECART_AEROPORT_MIN = 0.4


def distances_km(
    lat: np.ndarray, lon: np.ndarray, lat2: np.ndarray, lon2: np.ndarray
) -> np.ndarray:
    """Matrice des distances orthodromiques, points (lignes) x cibles (colonnes)."""
    p1, l1 = np.radians(lat)[:, None], np.radians(lon)[:, None]
    p2, l2 = np.radians(lat2)[None, :], np.radians(lon2)[None, :]
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin((l2 - l1) / 2) ** 2
    return 2 * RAYON_TERRE_KM * np.arcsin(np.minimum(1.0, np.sqrt(a)))


def _basses(positions: pd.DataFrame) -> pd.DataFrame:
    """Positions au sol ou sous l'altitude d'approche : celles qu'un aéroport compte."""
    altitude = positions["barometric_altitude_ft"]
    return positions[(positions["flight_phase"] == "sol") | (altitude <= ALTITUDE_APPROCHE_FT)]


def aeroport_le_plus_proche(
    positions: pd.DataFrame, aeroports: pd.DataFrame, rayon_km: float = RAYON_AEROPORT_KM
) -> pd.DataFrame:
    """Rattache chaque position à l'aéroport le plus proche dans le rayon (sinon l'écarte).

    Rend les positions, augmentées de `airport_id` et `distance_km`.
    """
    if positions.empty or aeroports.empty:
        return positions.iloc[0:0].assign(airport_id=pd.Series(dtype="int64"), distance_km=0.0)
    d = distances_km(
        positions["latitude"].to_numpy(float),
        positions["longitude"].to_numpy(float),
        aeroports["latitude"].to_numpy(float),
        aeroports["longitude"].to_numpy(float),
    )
    rang = d.argmin(axis=1)
    distance = d[np.arange(len(rang)), rang]
    garde = distance <= rayon_km
    return positions[garde].assign(
        airport_id=aeroports["airport_id"].to_numpy()[rang[garde]],
        distance_km=distance[garde],
    )


# ---------------------------------------------------------------------------
# Maintenant, comparé à d'habitude
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Comparaison:
    mesure: int
    normale: float
    bas: float
    haut: float
    releves: int

    @property
    def ecart(self) -> float | None:
        return None if self.normale <= 0 else self.mesure / self.normale - 1

    @property
    def verdict(self) -> str:
        """ "au-dessus", "en dessous" ou "dans la plage" habituelle (10e-90e centiles)."""
        if self.mesure > self.haut:
            return "au-dessus"
        if self.mesure < self.bas:
            return "en dessous"
        return "dans la plage"


def en_vol(positions: pd.DataFrame) -> int:
    """Appareils en vol : la mesure "monde" de `fct_normale_horaire`."""
    return int((positions["flight_phase"] != "sol").sum())


def comparer_monde(positions: pd.DataFrame, normales: pd.DataFrame) -> Comparaison | None:
    """Le relevé entier comparé à la normale mondiale de la même heure."""
    monde = normales[normales["zone"] == "monde"]
    if monde.empty:
        return None
    ligne = monde.iloc[0]
    return Comparaison(
        mesure=en_vol(positions),
        normale=float(ligne["normale"]),
        bas=float(ligne["bas"]),
        haut=float(ligne["haut"]),
        releves=int(ligne["releves"]),
    )


def aeroports_inhabituels(positions: pd.DataFrame, normales: pd.DataFrame) -> pd.DataFrame:
    """Aéroports actifs nettement hors de leur plage habituelle à cette heure.

    Une heure isolée est bruitée (une vague d'arrivées suffit) : l'aéroport
    n'est retenu que s'il sort de la plage 10e-90e centile ET s'écarte de
    40 % au moins d'une normale d'au moins cinq appareils.
    """
    aeroports = normales[normales["zone"] == "aeroport"].dropna(subset=["airport_id"])
    if aeroports.empty:
        return aeroports.assign(mesure=pd.Series(dtype="int64"), ecart=0.0)
    proches = aeroport_le_plus_proche(_basses(positions), aeroports)
    compte = proches.groupby("airport_id").size()
    resultat = aeroports.assign(mesure=aeroports["airport_id"].map(compte).fillna(0).astype(int))
    resultat = resultat.assign(ecart=resultat["mesure"] / resultat["normale"] - 1)
    hors_plage = (resultat["mesure"] > resultat["haut"]) | (resultat["mesure"] < resultat["bas"])
    retenus = resultat[
        hors_plage
        & (resultat["normale"] >= NORMALE_AEROPORT_MIN)
        & (resultat["ecart"].abs() >= ECART_AEROPORT_MIN)
    ]
    return retenus.sort_values("ecart", key=lambda s: s.abs(), ascending=False)


# ---------------------------------------------------------------------------
# Déroutements probables
# ---------------------------------------------------------------------------
def candidats_deroutement(positions: pd.DataFrame, aeroports: pd.DataFrame) -> pd.DataFrame:
    """Vols EN APPROCHE FINALE : en descente, bas, dans le rayon d'un aéroport.

    Rend les positions avec l'aéroport approché (`airport_id`).
    """
    approche = positions[
        (positions["flight_phase"] == "descente")
        & (positions["barometric_altitude_ft"] <= ALTITUDE_APPROCHE_FT)
        & positions["callsign"].notna()
    ]
    return aeroport_le_plus_proche(approche, aeroports)


def deroutements_probables(candidats: pd.DataFrame, destinations: pd.DataFrame) -> pd.DataFrame:
    """Vols en approche d'un aéroport qui n'est pas leur destination habituelle.

    `destinations` : lignes de `fct_destinations_habituelles` pour les
    indicatifs des candidats. Un déroutement est PROBABLE, jamais certain :
    l'indicatif peut avoir été réaffecté à une autre ligne. Le tableau de
    bord le recoupe avec l'itinéraire publié quand il le peut.
    """
    colonnes = [
        "aircraft_icao24", "callsign", "latitude", "longitude", "airport_id",
        "habituel_id", "habituel_iata", "habituel_icao", "habituel_label",
        "habituel_ville", "jours", "jours_indicatif", "part", "eloignement_km",
    ]  # fmt: skip
    if candidats.empty or destinations.empty:
        return pd.DataFrame(columns=colonnes)

    dest = destinations.assign(callsign=destinations["callsign"].str.strip())
    retenus = []
    for _, vol in candidats.iterrows():
        siennes = dest[dest["callsign"] == str(vol["callsign"]).strip()]
        if siennes.empty or int(siennes["jours_indicatif"].iloc[0]) < JOURS_HABITUDE_MIN:
            continue
        ici = siennes.loc[siennes["airport_id"] == vol["airport_id"], "part"]
        if not ici.empty and float(ici.iloc[0]) > PART_ICI_MAX:
            continue
        dominante = siennes.sort_values("part", ascending=False).iloc[0]
        if float(dominante["part"]) < PART_DOMINANTE_MIN:
            continue
        eloignement = float(
            distances_km(
                np.array([vol["latitude"]]),
                np.array([vol["longitude"]]),
                np.array([dominante["latitude"]]),
                np.array([dominante["longitude"]]),
            )[0, 0]
        )
        if eloignement < ELOIGNEMENT_MIN_KM:
            continue
        retenus.append(
            {
                "aircraft_icao24": vol["aircraft_icao24"],
                "callsign": str(vol["callsign"]).strip(),
                "latitude": vol["latitude"],
                "longitude": vol["longitude"],
                "airport_id": vol["airport_id"],
                "habituel_id": dominante["airport_id"],
                "habituel_iata": dominante.get("airport_iata_code"),
                "habituel_icao": dominante.get("airport_icao_code"),
                "habituel_label": dominante.get("airport_label"),
                "habituel_ville": dominante.get("airport_municipality"),
                "jours": int(dominante["jours"]),
                "jours_indicatif": int(dominante["jours_indicatif"]),
                "part": float(dominante["part"]),
                "eloignement_km": eloignement,
            }
        )
    return pd.DataFrame(retenus, columns=colonnes)


def confirme(deroutement: dict | pd.Series, itineraire, approche: dict | pd.Series) -> bool:
    """Le déroutement probable est-il confirmé par l'itinéraire publié ?

    L'historique seul se trompe sur les indicatifs réutilisés : une compagnie
    régionale donne le même numéro à trois étapes d'une journée, et l'avion
    en approche de l'étape 1 semble "dérouté" loin de l'étape 3. Essayé sur
    le trafic réel du 6 décembre 2026, ce cas faisait les sept candidats.
    Le déroutement n'est donc retenu que si deux sources indépendantes
    s'accordent ET que l'aéroport approché est plausible :

      * l'itinéraire publié (adsbdb) va bien vers la destination habituelle ;
      * l'aéroport approché n'en est ni le départ ni l'arrivée ;
      * il se trouve sur le chemin, à un détour raisonnable près (un
        dégagement se fait vers un aéroport voisin de la route).
    """
    from skytrace.routes import est_coherent

    if itineraire is None:
        return False
    icao_approche = str(approche.get("icao_code") or "")
    if itineraire.arrivee.icao != str(deroutement.get("habituel_icao") or ""):
        return False
    if icao_approche in {itineraire.depart.icao, itineraire.arrivee.icao}:
        return False
    return est_coherent(itineraire, float(approche["latitude"]), float(approche["longitude"]))
