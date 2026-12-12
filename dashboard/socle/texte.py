"""Écrire un nombre, une durée ou une date comme on les lit en français.

Aucune dépendance à Streamlit : tout s'essaie dans un interpréteur."""

from __future__ import annotations

import pandas as pd

#: Les phases de vol restent en ASCII dans l'entrepôt : ce sont des clés de
#: jointure entre le modèle dbt, les tests de données et l'interface. Un
#: accent dans une valeur stockée finirait tôt ou tard par ne plus
#: correspondre. L'accent appartient donc à l'affichage, et à lui seul.
PHASE_LABELS = {
    "croisiere": "croisière",
    "montee": "montée",
    "descente": "descente",
    "sol": "sol",
    "inconnu": "inconnu",
}


def virgule(valeur: float, decimales: int = 1, signe: str = "") -> str:
    """Un nombre a la francaise : virgule decimale, jamais le point.

    `signe="+"` force le signe, pour un ecart ou une correlation.
    """
    return f"{valeur:{signe}.{decimales}f}".replace(".", ",")


def duree_lisible(minutes: int) -> str:
    """Une duree en minutes, ecrite comme on la lit.

    Sert aux etiquettes de tranches, qui doivent rester lisibles quelle que
    soit la cadence : "120 min" se lit moins bien que "2 h".
    """
    if minutes < 60:
        return f"{minutes} min"
    heures = minutes / 60
    return f"{heures:.0f} h" if heures.is_integer() else f"{virgule(heures)} h"


#: Mois abreges a la francaise, pour les dates lues dans une phrase.
MOIS = (
    "janv.", "févr.", "mars", "avr.", "mai", "juin",
    "juil.", "août", "sept.", "oct.", "nov.", "déc.",
)  # fmt: skip


def moment_lisible(moment) -> str:
    """Un horodatage UTC ecrit comme dans une phrase : "14 sept. à 23 h 43 UTC"."""
    return f"{moment.day} {MOIS[moment.month - 1]} à {moment:%H} h {moment:%M} UTC"


def anciennete(minutes: float) -> str:
    """Une duree ecoulee, a la granularite qui se lit : minutes, heures, jours."""
    if minutes < 90:
        return f"{minutes:.0f} min"
    heures = minutes / 60
    if heures < 48:
        return f"{heures:.0f} h"
    return f"{heures / 24:.0f} jours"


def phase_label(value: str) -> str:
    """Libellé affichable d'une phase de vol (identité si inconnue)."""
    return PHASE_LABELS.get(value, value)


def nombre(n: float) -> str:
    return f"{n:,.0f}".replace(",", " ")


def pourcentage(x: float) -> str:
    # Espaces insecables : "− 22 %" ne doit jamais se couper en fin de ligne.
    return f"{x:+.0%}".replace("+", "+ ").replace("-", "− ").replace("%", " %")


def pourcent(valeur: float) -> str:
    return f"{decimal(100 * valeur)} %"


def dollars(valeur: float) -> str:
    """Un petit montant lisible : trois decimales sous le dollar, deux au-dela."""
    return f"{valeur:.{3 if valeur < 1 else 2}f} $".replace(".", ",")


def decimal(valeur: float, decimales: int = 1) -> str:
    return f"{valeur:,.{decimales}f}".replace(",", "\u00a0").replace(".", ",")


def jour_lisible(jour) -> str:
    jour = pd.Timestamp(jour)
    return f"{jour.day}{'er' if jour.day == 1 else ''} {MOIS[jour.month - 1]}"
