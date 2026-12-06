"""Une édition du Journal du ciel, mise en page pour le tableau de bord.

Tout le texte vient d'un modèle ou de l'entrepôt (indicatifs émis par les
avions, noms d'aéroports d'une base collaborative) : tout est échappé, sans
exception. Le `$` l'est aussi, parce que Streamlit lit `$...$` comme du LaTeX.
"""

from __future__ import annotations

import html
from datetime import date
from typing import Any

MOIS = (
    "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
)  # fmt: skip
JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def echapper(texte: Any) -> str:
    return html.escape("" if texte is None else str(texte)).replace("$", "&#36;")


def jour_lisible(jour: date | str) -> str:
    """ "vendredi 4 décembre 2026"."""
    if isinstance(jour, str):
        jour = date.fromisoformat(jour)
    premier = "1er" if jour.day == 1 else str(jour.day)
    return f"{JOURS[jour.weekday()]} {premier} {MOIS[jour.month - 1]} {jour.year}"


def _valeur(valeur: Any) -> str:
    if valeur is None:
        return "–"
    if isinstance(valeur, bool):
        return "oui" if valeur else "non"
    if isinstance(valeur, int):
        return f"{valeur:,}".replace(",", " ")
    if isinstance(valeur, float):
        if valeur.is_integer() and abs(valeur) >= 1000:
            return f"{int(valeur):,}".replace(",", " ")
        return f"{valeur:g}".replace(".", ",")
    return str(valeur)


def table_html(lignes: list[dict[str, Any]]) -> str:
    """Le résultat d'une requête, tel qu'elle l'a rendu."""
    if not lignes:
        return "<p class='src-vide'>Aucune ligne.</p>"
    colonnes = list(lignes[0].keys())
    tete = "".join(f"<th>{echapper(c)}</th>" for c in colonnes)
    corps = "".join(
        "<tr>" + "".join(f"<td>{echapper(_valeur(ligne.get(c)))}</td>" for c in colonnes) + "</tr>"
        for ligne in lignes
    )
    return f"<table class='src-table'><thead><tr>{tete}</tr></thead><tbody>{corps}</tbody></table>"


def sources_html(ids: list[str], faits: dict[str, dict[str, Any]]) -> str:
    """Sous un paragraphe : les requêtes dont il tire ses chiffres, repliées."""
    presents = [i for i in ids if i in faits]
    if not presents:
        return ""
    n = len(presents)
    resume = "La requête de ce paragraphe" if n == 1 else f"Les {n} requêtes de ce paragraphe"
    blocs = "".join(
        "<div class='src'>"
        f"<p class='src-titre'>{echapper(faits[i].get('titre', i))}</p>"
        f"<pre><code>{echapper(faits[i].get('sql', ''))}</code></pre>"
        f"{table_html(faits[i].get('lignes') or [])}"
        "</div>"
        for i in presents
    )
    return f"<details class='journal-sources'><summary>{resume}</summary>{blocs}</details>"


def _note_verification(edition: dict[str, Any]) -> str:
    verif = edition.get("verification") or {}
    n = int(verif.get("chiffres_verifies") or 0)
    phrase = (
        f"{n} chiffre{'s' if n > 1 else ''} vérifié{'s' if n > 1 else ''} un à un contre "
        "les résultats des requêtes avant parution"
    )
    retires = verif.get("paragraphes_retires") or []
    if retires:
        phrase += (
            f" ; {len(retires)} paragraphe{'s' if len(retires) > 1 else ''} retiré"
            f"{'s' if len(retires) > 1 else ''} parce qu'un chiffre n'y était pas justifié"
        )
    if int(verif.get("tentatives") or 1) > 1:
        phrase += " ; une correction a été demandée au rédacteur"
    return phrase + "."


def edition_html(edition: dict[str, Any]) -> str:
    """L'édition complète. Une seule chaîne, sans ligne vide (Markdown la couperait)."""
    faits = edition.get("faits") or {}
    paragraphes = "".join(
        "<section class='journal-par'>"
        f"<div class='journal-inter' role='heading' aria-level='3'>{echapper(p.get('intertitre'))}</div>"
        f"<p>{echapper(p.get('texte'))}</p>"
        f"{sources_html(list(p.get('sources') or []), faits)}"
        "</section>"
        for p in edition.get("paragraphes") or []
    )
    chapeau = edition.get("chapeau")
    chapeau_html = f"<p class='journal-chapeau'>{echapper(chapeau)}</p>" if chapeau else ""
    modele = echapper(edition.get("modele") or "Claude")
    return (
        "<article class='journal'>"
        f"<p class='journal-date'>{echapper(jour_lisible(edition['jour']))}, journée UTC</p>"
        f"<div class='journal-titre' role='heading' aria-level='2'>{echapper(edition.get('titre'))}</div>"
        f"{chapeau_html}{paragraphes}"
        f"<p class='journal-note'>Rédigé par {modele} à partir de {len(faits)} requêtes SQL "
        f"fixes sur l'entrepôt. {echapper(_note_verification(edition))}</p>"
        "</article>"
    )
