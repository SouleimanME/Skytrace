"""Les liens partageables : l'adresse de la page dit ce qu'elle montre.

« ?avion=3944ed » suit un avion sur le globe, « ?cherche=Air France » met une
compagnie en avant, « ?onglet=carbone » ouvre une rubrique ; « compagnie »,
« pays », « constructeur » et « phase » posent les filtres de la carte.

LE PARTAGE DES ROLES. A l'arrivee, Python lit l'adresse et la valide. Ensuite,
le navigateur seul la tient a jour (`replaceState`) : ni rejeu de la page, ni
etapes en plus dans le bouton Precedent.

SECURITE. Une adresse est ecrite par n'importe qui. Un avion est six chiffres
hexadecimaux ; un filtre ou un onglet n'est retenu que s'il figure parmi les
choix de la page, et c'est la valeur de la PAGE qui sert ensuite, jamais celle
du lien ; une recherche est un texte court, compare et affiche comme du texte.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping

import client
from ciel import icao_valide
from recherche import LONGUEUR_MAX, normaliser

#: Parametre de l'adresse -> colonne filtree de la carte.
FILTRES = {
    "compagnie": "airline_name",
    "pays": "origin_country",
    "constructeur": "manufacturer_group",
    "phase": "flight_phase",
}

#: Tous les parametres, dans l'ordre ou l'adresse les ecrit.
CLES = ("avion", "cherche", "onglet", *FILTRES)

#: Ce qu'un nom de compagnie, de pays ou un numero de vol peut contenir.
_TEXTE = re.compile(r"[\w .,'’&/()+-]+")


def lire(parametres: Mapping[str, str]) -> dict[str, str]:
    """Les parametres connus et bien formes ; les autres sont ignores."""
    lus: dict[str, str] = {}
    for cle in CLES:
        valeur = parametres.get(cle)
        if not isinstance(valeur, str):
            continue
        valeur = valeur.strip()
        if cle == "avion":
            valeur = icao_valide(valeur) or ""
        elif len(valeur) > LONGUEUR_MAX or not _TEXTE.fullmatch(valeur):
            continue
        if valeur:
            lus[cle] = valeur
    return lus


def retrouver(
    valeur: str | None, choix: Iterable[str], libelle: Callable[[str], str] = str
) -> str | None:
    """Le choix de la page que designe `valeur`, par sa valeur ou son libelle."""
    cle = normaliser(valeur)
    if not cle:
        return None
    for option in choix:
        if cle in (normaliser(option), normaliser(libelle(option))):
            return option
    return None


def decrire(
    filtres: Mapping[str, str], libelles: Mapping[str, Callable[[str], str]]
) -> dict[str, str]:
    """Les filtres poses, tels que l'adresse les ecrit : en francais."""
    return {
        cle: libelles.get(colonne, str)(filtres[colonne])
        for cle, colonne in FILTRES.items()
        if filtres.get(colonne)
    }


#: Composant sans rendu. Le globe (`ciel.JS`) et le hall deposent dans
#: `window.skytraceLien` l'avion suivi, la recherche et l'onglet ouvert, puis
#: emettent `skytrace:lien` ; Python donne les filtres. Ici, on ecrit.
JS = client.lire("liens.js").replace("__CLES__", json.dumps(CLES))
