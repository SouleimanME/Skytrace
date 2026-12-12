"""Les collectes : chaque source vers la couche bronze."""

from __future__ import annotations

import argparse

from skytrace.commandes.codes import CODE_OK, CODE_QUOTA_EPUISE
from skytrace.config import get_settings
from skytrace.logging_conf import get_logger

logger = get_logger(__name__)


def cmd_ingest_states(_: argparse.Namespace) -> int:
    from skytrace.ingestion import ingest_states
    from skytrace.opensky.client import CreditBudgetExceededError

    settings = get_settings()
    try:
        result = ingest_states(settings)
    except CreditBudgetExceededError as exc:
        logger.error("%s", exc)
        return CODE_QUOTA_EPUISE

    from skytrace import passages

    if passages.en_cours is not None:
        passages.en_cours.releve = "écrit"
        passages.en_cours.avions = result.rows
        passages.en_cours.credits_depenses += result.credits_spent
        passages.en_cours.credits_restants = result.credits_remaining

    print(
        f"{result.rows} aeronefs | {result.snapshot_at:%Y-%m-%d %H:%M:%S} UTC "
        f"| {result.size_bytes / 1024:.1f} Ko -> {result.path}"
    )
    return 0


def cmd_ingest_airports(_: argparse.Namespace) -> int:
    from skytrace.ingestion import ingest_airports

    result = ingest_airports(get_settings())
    print(f"{result.rows} aeroports -> {result.path}")
    return 0


def cmd_ingest_air_quality(_: argparse.Namespace) -> int:
    from skytrace.ingestion import ingest_air_quality

    result = ingest_air_quality(get_settings())
    print(
        f"{result.rows} lignes | {result.airports} aeroports "
        f"| {result.start_date} -> {result.end_date} | {len(result.uris)} fichiers quotidiens"
        + (f", {result.repris} jour(s) repris de l'ancien fichier" if result.repris else "")
    )
    return 0


def cmd_ingest_weather(_: argparse.Namespace) -> int:
    from skytrace.ingestion.weather import ingest_weather

    resultat = ingest_weather()
    print(
        f"{resultat.aeroports_jours} aeroport(s)-jour(s) sur {resultat.journees} journee(s), "
        f"{resultat.lignes} heures -> {resultat.uri or 'rien de nouveau'}"
    )
    return CODE_OK


def cmd_ingest_adsblol(_: argparse.Namespace) -> int:
    from skytrace.ingestion.adsblol import ingest_adsblol

    releve = ingest_adsblol()
    if releve.saute:
        print(f"Releve de l'heure deja ecrit -> {releve.cle}")
    else:
        print(f"{releve.lignes} appareil(s) sur {releve.zones} zone(s) -> {releve.cle or 'rien'}")
    return CODE_OK


def cmd_ingest_fleet(_: argparse.Namespace) -> int:
    from skytrace.ingestion import ingest_aircraft_db, ingest_airlines

    settings = get_settings()
    airlines = ingest_airlines(settings)
    aircraft = ingest_aircraft_db(settings)
    print(f"{aircraft.rows} aeronefs | {airlines.rows} compagnies")
    return 0


def declarer(commandes) -> None:
    """Ajoute ces commandes a l'analyseur `argparse`."""
    states = commandes.add_parser(
        "ingest-states", help="Recupere un snapshot du trafic vers la couche bronze."
    )
    states.set_defaults(handler=cmd_ingest_states)

    airports = commandes.add_parser(
        "ingest-airports", help="Rafraichit le referentiel aeroports OurAirports."
    )
    airports.set_defaults(handler=cmd_ingest_airports)

    air_quality = commandes.add_parser(
        "ingest-air-quality",
        help="Rafraichit la qualite de l'air (Open-Meteo) autour des aeroports.",
    )
    air_quality.set_defaults(handler=cmd_ingest_air_quality)

    weather = commandes.add_parser(
        "ingest-weather",
        help="Recupere la meteo (Open-Meteo) des journees ou un aeroport s'est ecarte de sa normale.",
    )
    weather.set_defaults(handler=cmd_ingest_weather)

    adsblol = commandes.add_parser(
        "ingest-adsblol",
        help="Releve ouvert de l'heure (adsb.lol, licence ODbL) sur vingt zones du monde.",
    )
    adsblol.set_defaults(handler=cmd_ingest_adsblol)

    fleet = commandes.add_parser(
        "ingest-fleet",
        help="Rafraichit la base aeronefs (OpenSky) et les compagnies (OpenFlights).",
    )
    fleet.set_defaults(handler=cmd_ingest_fleet)
