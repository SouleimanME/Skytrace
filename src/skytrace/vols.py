"""Les vols reconstitués (`fct_flights`), mis en mots pour le tableau de bord.

Le modèle dbt fait le travail : découper les relevés en vols et leur trouver
un départ et une arrivée. Ce module ne fait que les écrire, avec une règle :
une extrémité VUE (l'appareil était au sol) ne s'écrit pas comme une
extrémité DÉDUITE (une montée, une descente, une escale). La différence est
dans la donnée, elle doit rester visible à l'écran.
"""

from __future__ import annotations

import html
from collections.abc import Callable

import pandas as pd

#: Méthodes d'extrémité qui sont des faits ; les autres sont des inférences.
METHODES_OBSERVEES = {"sol"}

METHODES_LISIBLES = {
    "sol": "vu au sol",
    "escale": "déduit d'une escale",
    "montee": "déduit d'une montée",
    "descente": "déduit d'une approche",
}


def _absent(valeur) -> bool:
    """None, NaN, pd.NA (colonnes entieres nullables) ou chaine vide."""
    if valeur is None:
        return True
    try:
        if pd.isna(valeur):
            return True
    except (TypeError, ValueError):
        return False
    return isinstance(valeur, str) and valeur.strip() == ""


def code_aeroport(iata, icao) -> str | None:
    """Le code que lit un voyageur (IATA), à défaut celui de l'aviation (OACI)."""
    for code in (iata, icao):
        if not _absent(code):
            return str(code)
    return None


def duree(minutes) -> str | None:
    """Une durée de vol : "45 min", "1 h 05", "11 h"."""
    if _absent(minutes):
        return None
    minutes = round(float(minutes))
    if minutes < 60:
        return f"{minutes} min"
    heures, reste = divmod(minutes, 60)
    return f"{heures} h" if reste == 0 else f"{heures} h {reste:02d}"


def extremite_html(iata, icao, methode) -> str:
    """Un code d'aéroport en HTML : plein s'il est observé, estompé s'il est déduit."""
    code = code_aeroport(iata, icao)
    if code is None:
        return "<span class='inconnu' title='extrémité non observée'>?</span>"
    texte = html.escape(code)
    if methode in METHODES_OBSERVEES:
        return f"<b title='{METHODES_LISIBLES['sol']}'>{texte}</b>"
    titre = html.escape(METHODES_LISIBLES.get(str(methode), "déduit"))
    return f"<b class='deduit' title='{titre}'>{texte}</b>"


def duree_du_vol(vol: dict | pd.Series) -> str | None:
    """La meilleure durée disponible, et ce qu'elle vaut.

    L'estimée (milieu des deux fourchettes) quand elle existe ; sinon la durée
    observée, qui n'est qu'un minimum : "au moins 1 h 10".
    """
    estimee = duree(vol.get("duree_estimee_min"))
    if estimee:
        return f"environ {estimee}"
    observee = vol.get("duree_observee_min")
    if _absent(observee) or float(observee) <= 0:
        return None
    return f"au moins {duree(observee)}"


def rotations_html(liste: pd.DataFrame, moment: Callable) -> str:
    """Liste HTML des vols d'un appareil, du plus récent au plus ancien.

    `moment` écrit un horodatage (le tableau de bord passe le sien, pour que
    toutes les dates de la page se lisent de la même façon). Tout ce qui vient
    de la donnée est échappé : un indicatif est une chaîne émise par l'avion.
    """
    lignes = []
    for _, vol in liste.iterrows():
        etape = (
            extremite_html(vol["departure_iata"], vol["departure_icao"], vol["depart_methode"])
            + " → "
            + extremite_html(vol["arrival_iata"], vol["arrival_icao"], vol["arrivee_methode"])
        )
        indicatif = "" if _absent(vol["callsign"]) else f"{html.escape(str(vol['callsign']))}, "
        if bool(vol["en_cours"]):
            duree_txt = "<span class='en-cours'>en vol</span>"
        else:
            duree_txt = html.escape(duree_du_vol(vol) or "")
        lignes.append(
            f"<li><span class='etape'>{etape}</span>"
            f"<span class='quand'>{indicatif}{html.escape(moment(vol['first_seen']))}</span>"
            f"<span class='duree'>{duree_txt}</span></li>"
        )
    return f"<ul class='rotations'>{''.join(lignes)}</ul>"
