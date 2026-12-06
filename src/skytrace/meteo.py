"""La météo d'un écart à la normale, dite en une phrase.

Le modèle `fct_ecarts_meteo` décide : quel phénomène, à quelles heures, et
s'il explique probablement une baisse. Ce module ne fait que l'écrire, en
respectant une règle de prudence : une co-occurrence se dit « probable »,
jamais « à cause de », et une hausse n'est jamais imputée au temps local.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

#: Phénomènes qui retiennent des avions au sol, et pourquoi : ils peuvent
#: GONFLER la présence comptée autour d'un aéroport.
RETIENNENT_AU_SOL = {
    "neige": "dégivrage, déneigement des pistes",
    "pluie verglacante": "dégivrage",
    "brouillard": "cadences réduites par faible visibilité",
    "orages": "départs suspendus",
}


def _absent(valeur: Any) -> bool:
    if valeur is None:
        return True
    try:
        return bool(math.isnan(valeur))
    except TypeError:
        return False


def _nombre(valeur: Any) -> str:
    return (
        f"{float(valeur):.0f}"
        if float(valeur).is_integer()
        else f"{float(valeur):.1f}".replace(".", ",")
    )


def plage(debut: Any, fin: Any) -> str:
    """Heures UTC d'un épisode, fin incluse : de 14 à 19 se lit "de 14 h à 20 h UTC"."""
    if _absent(debut) or _absent(fin):
        return ""
    debut, fin = int(debut), int(fin) + 1
    if fin - debut <= 1:
        return f"vers {debut} h UTC"
    return f"de {debut} h à {'minuit' if fin == 24 else f'{fin} h'} UTC"


def phenomene_lisible(ligne: Mapping[str, Any]) -> str | None:
    """ "Orages de 14 h à 20 h UTC, rafales jusqu'à 85 km/h"."""
    phenomene = ligne.get("phenomene")
    if _absent(phenomene):
        return None
    heures = plage(ligne.get("phenomene_debut_h"), ligne.get("phenomene_fin_h"))
    rafale = ligne.get("rafale_max_kmh")
    neige = ligne.get("neige_cm")
    pluie = ligne.get("precipitation_mm")

    if phenomene == "vent":
        texte = f"Rafales jusqu'à {_nombre(rafale)} km/h {heures}".rstrip()
    else:
        noms = {
            "orages": "Orages",
            "neige": "Neige",
            "pluie verglacante": "Pluie verglaçante",
            "brouillard": "Brouillard",
            "fortes pluies": "Fortes pluies",
        }
        texte = f"{noms.get(str(phenomene), str(phenomene).capitalize())} {heures}".rstrip()
        details = []
        if phenomene == "neige" and not _absent(neige) and float(neige) >= 1:
            details.append(f"{_nombre(neige)} cm")
        if phenomene in {"fortes pluies", "orages"} and not _absent(pluie) and float(pluie) >= 10:
            details.append(f"{_nombre(pluie)} mm de pluie")
        if not _absent(rafale) and float(rafale) >= 70:
            details.append(f"rafales jusqu'à {_nombre(rafale)} km/h")
        if details:
            texte += ", " + ", ".join(details)
    return texte


def explication(ligne: Mapping[str, Any]) -> str:
    """La phrase météo d'un écart : le temps sur place, et ce qu'on peut en dire."""
    if not ligne.get("meteo_connue"):
        return "Météo du jour pas encore disponible."
    baisse = float(ligne.get("ecart_relatif") or 0) < 0
    nulle = float(ligne.get("presence_moyenne") or 0) == 0
    phenomene = phenomene_lisible(ligne)

    if phenomene is None:
        if nulle:
            return (
                "Aucun appareil vu de la journée, sans météo marquante : "
                "sans doute un récepteur hors service."
            )
        if baisse:
            return (
                "Pas de météo marquante sur place : la cause est sans doute ailleurs "
                "(couverture du réseau, fermeture, grève)."
            )
        return "Pas de météo marquante sur place."

    if ligne.get("meteo_explique_probablement"):
        return f"{phenomene} : explication probable de la baisse."
    if baisse and nulle:
        return (
            f"{phenomene}. Mais aucun appareil vu de la journée : un récepteur hors "
            "service reste plus probable qu'une fermeture."
        )
    if not baisse and (raison := RETIENNENT_AU_SOL.get(str(ligne.get("phenomene")))):
        return (
            f"{phenomene}. Des avions retenus au sol ({raison}) peuvent gonfler "
            "la présence comptée."
        )
    return f"{phenomene}."
