"""D'où vient un avion, où il va, et à quelle heure : le raisonnement, sans affichage."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

import pandas as pd
import streamlit as st

from skytrace import habitudes, routes, traces
from socle.entrepot import load


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def itineraire(indicatif: str) -> routes.Itineraire | None:
    """Itineraire publie pour un indicatif, garde six heures : une ligne
    reguliere ne change pas d'un releve a l'autre."""
    return routes.fetch_route(indicatif)


def itineraire_de(avion: dict | None) -> tuple[routes.Itineraire | None, bool]:
    """Itineraire publie de l'appareil, et s'il passe par sa position observee."""
    if not avion or routes.indicatif_valide(avion.get("callsign")) is None:
        return None, False
    trajet = itineraire(routes.indicatif_valide(avion["callsign"]))
    if trajet is None:
        return None, False
    return trajet, routes.est_coherent(trajet, avion["latitude"], avion["longitude"])


#: Un decollage vu a plus de cette distance de tout aeroport commercial
#: (aerodrome prive, base militaire) n'est rattache a aucun.
RAYON_DECOLLAGE_KM = 12.0

#: Au-dela, le depart publie n'est pas celui d'ou l'avion a ete vu decoller.
ECART_DEPART_KM = 40.0

#: Sous cette vitesse, une heure d'arrivee « a vitesse constante » ne veut rien dire.
VITESSE_ESTIMATION_KT = 150


@st.cache_data(ttl=600, show_spinner=False)
def decollage_de(icao24: str) -> dict | None:
    """Le decollage du vol en cours selon adsb.lol, garde dix minutes : la
    trace est comptee dans un quota journalier (voir `traces.Budget`)."""
    trouve = traces.decollage(traces.fetch_trace(icao24))
    return None if trouve is None else dataclasses.asdict(trouve)


def aeroport_proche(lat: float, lon: float, rayon_km: float = RAYON_DECOLLAGE_KM) -> dict | None:
    """L'aeroport commercial le plus proche d'un point, s'il est dans le rayon."""
    aeroports = aeroports_commerciaux()
    if aeroports.empty:
        return None
    distances = habitudes.distances_km(
        pd.Series([lat]).to_numpy(),
        pd.Series([lon]).to_numpy(),
        aeroports["latitude"].to_numpy(),
        aeroports["longitude"].to_numpy(),
    )[0]
    i = int(distances.argmin())
    if not distances[i] <= rayon_km:
        return None
    ligne = aeroports.iloc[i]
    code = ligne["iata_code"] if isinstance(ligne["iata_code"], str) else ligne["icao_code"]
    ville = ligne["municipality"] if isinstance(ligne["municipality"], str) else None
    return {"code": str(code), "ville": ville or str(ligne["airport_label"])}


def _posterieur(decollage: datetime, releve) -> bool:
    """Le décollage est-il postérieur au relevé affiché ?

    La trace est celle de maintenant, la position peut dater d'une heure : un
    avion posé puis reparti entre les deux porterait, sur sa fiche, l'heure de
    décollage du vol SUIVANT. Deux minutes de tolérance, l'écart des horloges.
    """
    if releve is None or pd.isna(releve):
        return False
    instant = pd.Timestamp(releve)
    instant = instant.tz_localize(UTC) if instant.tzinfo is None else instant
    return pd.Timestamp(decollage) > instant + timedelta(minutes=2)


def depart_observe(avion: dict | None) -> dict | None:
    """Le decollage du vol en cours vu par adsb.lol, et son aeroport s'il est reconnu."""
    icao = traces.icao_valide(avion.get("aircraft_icao24")) if avion else None
    if not icao or avion.get("flight_phase") == "sol":
        return None
    trouve = decollage_de(icao)
    if not trouve or _posterieur(trouve["instant"], avion.get("snapshot_at")):
        return None
    vu = trouve["vu"]
    return {
        **trouve,
        "aeroport": aeroport_proche(trouve["latitude"], trouve["longitude"]) if vu else None,
    }


def depart_contredit(trajet, depart: dict | None) -> bool:
    """L'itineraire publie part-il d'ailleurs que de l'endroit du decollage vu ?"""
    if trajet is None or not depart or not depart["vu"]:
        return False
    d = trajet.depart
    ecart = routes.distance_km(depart["latitude"], depart["longitude"], d.latitude, d.longitude)
    return ecart > ECART_DEPART_KM


def vol_de(avion: dict | None):
    """Itineraire publie, s'il est coherent, decollage observe, et si les deux se contredisent."""
    trajet, coherent = itineraire_de(avion)
    depart = depart_observe(avion)
    contredit = depart_contredit(trajet, depart)
    return trajet, coherent and not contredit, depart, contredit


def arrivee_estimee(avion: dict, trajet, coherent: bool) -> datetime | None:
    """Heure d'arrivee si l'avion garde sa vitesse : distance restante / vitesse sol."""
    if trajet is None or not coherent or avion.get("flight_phase") == "sol":
        return None
    vitesse = avion.get("ground_speed_kt")
    instant = avion.get("snapshot_at")
    if (
        not isinstance(vitesse, int | float)
        or not vitesse >= VITESSE_ESTIMATION_KT
        or instant is None
    ):
        return None
    a = trajet.arrivee
    reste = routes.distance_km(
        float(avion["latitude"]), float(avion["longitude"]), a.latitude, a.longitude
    )
    depuis = pd.Timestamp(instant)
    depuis = depuis.tz_localize(UTC) if depuis.tzinfo is None else depuis.tz_convert(UTC)
    arrivee = depuis.to_pydatetime() + timedelta(hours=reste / (vitesse * 1.852))
    # Deja passee : l'avion est sans doute pose, l'estimation n'apprend rien.
    if arrivee < datetime.now(UTC) - timedelta(minutes=15):
        return None
    return arrivee


def _heure(instant: datetime) -> str:
    return f"{instant:%H} h {instant:%M} UTC"


def _ecoule(minutes: float) -> str:
    minutes = max(0, round(minutes))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def _lieu(aeroport) -> str | None:
    """« Francfort (FRA) » pour un aeroport de `routes` ou de `aeroport_proche`."""
    if aeroport is None:
        return None
    if isinstance(aeroport, dict):
        ville, code = aeroport.get("ville"), aeroport.get("code")
    else:
        ville, code = aeroport.ville or aeroport.nom, aeroport.code
    return f"{ville} ({code})" if ville else code


def lignes_horaires(avion: dict, trajet, coherent: bool, depart: dict | None) -> dict[str, str]:
    """Decollage et arrivee estimee, en phrases courtes ; vide si rien n'est connu."""
    lignes: dict[str, str] = {}
    if depart:
        instant = depart["instant"]
        if depart["vu"]:
            lieu = _lieu(trajet.depart) if trajet is not None and coherent else None
            lieu = lieu or _lieu(depart.get("aeroport"))
            ecoule = (datetime.now(UTC) - instant).total_seconds() / 60
            lignes["Décollage"] = (
                f"{lieu}, " if lieu else ""
            ) + f"{_heure(instant)}, il y a {_ecoule(ecoule)}"
        else:
            lignes["Suivi depuis"] = f"{_heure(instant)} (décollage non capté)"
    arrivee = arrivee_estimee(avion, trajet, coherent)
    if arrivee is not None:
        lieu = _lieu(trajet.arrivee)
        lignes["Arrivée estimée"] = f"{lieu}, vers {_heure(arrivee)}"
    return lignes


@st.cache_data(ttl=86400, show_spinner=False)
def aeroports_commerciaux() -> pd.DataFrame:
    """Grands et moyens aéroports : ceux vers lesquels un vol de ligne peut dégager."""
    return load(
        """
        select airport_id, icao_code, iata_code, airport_label, municipality,
               latitude, longitude
        from marts.dim_airport
        where airport_type in ('large_airport', 'medium_airport')
          and latitude is not null and longitude is not null
        """
    )
