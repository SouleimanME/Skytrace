"""Le hall de departs : le sommaire de la page Radar, et son bandeau.

La page Radar tenait dix rubriques - sept onglets et trois pages - derriere
une rangee d'onglets placee a mi-hauteur, sous la lecture et les ecarts. Un
visiteur qui ne descendait pas jusque-la ne savait pas qu'il existait un
indice carbone detaille, un journal redige ou une console SQL.

Ce module emprunte deux pieces a l'aerogare (la troisieme, les volets du
titre, est dans `ciel.py`) :

- le TABLEAU DES DEPARTS comme sommaire : chaque rubrique, ce qu'elle
  montre en ce moment, et l'action qu'ouvre la ligne. Ses lettres
  claquent comme celles d'un tableau Solari quand il entre a l'ecran ;
- un BANDEAU D'EMBARQUEMENT qui suit le lecteur une fois le tableau passe.

S'y ajoute une PALETTE (Ctrl K, Cmd K ou /) : une recherche sur les
memes rubriques, pour qui prefere le clavier a la souris.

Le HTML est produit ici, sans Streamlit, pour etre teste tel quel. Les
textes recus sont du HTML deja sur : chaque valeur venue des donnees passe
par `html.escape` dans `apercus`, et nulle part ailleurs.
"""

from __future__ import annotations

import html
import json

import client

#: Onglets de la page Radar, dans leur ordre d'affichage. Le libelle est
#: aussi la cle : le script du hall retrouve l'onglet a son texte.
ONGLETS = ("Radar", "Carbone", "Journal", "Trafic", "Flotte", "Analyse", "Coulisses")

#: Les autres pages : libelle du lien de navigation, et chemin de la page.
PAGES = {
    "Copilote IA": "copilote",
    "Données ouvertes": "donnees",
    "Architecture": "architecture",
}


def _nombre(valeur: int) -> str:
    return f"{valeur:,}".replace(",", "\u00a0")


def apercus(
    en_vol: int,
    aeroports: int,
    sobre: str | None = None,
    gourmande: str | None = None,
) -> dict[str, str]:
    """Ce que montre chaque rubrique, dit en une ligne, en HTML sur.

    Trois lignes portent un chiffre du releve ; les autres disent ce qu'on
    trouvera, pas comment c'est construit. Les noms de compagnies viennent
    d'OpenFlights : echappes ici.
    """
    if sobre and gourmande:
        carbone = (
            f"<b>{html.escape(sobre)}</b> émet le moins de CO₂ par siège-kilomètre, "
            f"<b>{html.escape(gourmande)}</b> le plus, à avion et distance égaux"
        )
    else:
        carbone = "Quelles compagnies émettent le moins de CO₂ par siège-kilomètre"
    return {
        "Radar": (
            f"<b>{_nombre(en_vol)}</b> appareils sur la carte, à filtrer par phase, "
            "constructeur, pays ou compagnie"
        ),
        "Carbone": carbone,
        "Journal": "Le récit de la journée du ciel, rédigé par Claude, sources jointes",
        "Trafic": (
            f"Prévision à 24 heures, cycle jour et nuit, liaisons entre "
            f"<b>{_nombre(aeroports)}</b> aéroports actifs"
        ),
        "Flotte": "Compagnies, constructeurs et âge des appareils observés",
        "Analyse": "Trafic aérien et dioxyde d'azote mesuré près des aéroports",
        "Coulisses": "Santé du pipeline, ponctualité de la collecte, dérive du modèle",
        "Copilote IA": "Posez une question en français : Claude écrit le SQL et répond",
        "Données ouvertes": "Les tables republiables, à télécharger ou à interroger en SQL",
        "Architecture": "Du collecteur au tableau de bord, le schéma complet",
    }


def _ligne(nom: str, apercu: str, genre: str, chemin: str) -> str:
    porte = "Ouvrir l'onglet" if genre == "onglet" else "Ouvrir la page"
    return (
        f'<a class="depart" href="{chemin}" data-hall="{genre}" data-cible="{nom}">'
        f'<span class="dest">{nom}</span>'
        f'<span class="voir">{apercu}</span>'
        f'<span class="porte">{porte}</span>'
        "</a>"
    )


def _chercher(classe: str, libelle: str) -> str:
    """Le bouton qui ouvre la palette ; le raccourci est ecrit a cote."""
    return (
        f'<a class="{classe}" href="#" data-hall="palette">'
        f"{libelle}<kbd data-touche>Ctrl K</kbd></a>"
    )


def tableau_departs(textes: dict[str, str]) -> str:
    """Le sommaire du projet, compose comme un tableau des departs."""
    onglets = "".join(_ligne(nom, textes.get(nom, ""), "onglet", "#") for nom in ONGLETS)
    pages = "".join(
        _ligne(nom, textes.get(nom, ""), "page", chemin) for nom, chemin in PAGES.items()
    )
    return (
        '<nav class="departs" aria-label="Rubriques de SkyTrace">'
        '<div class="departs-tete">'
        '<p class="departs-titre" role="heading" aria-level="2">Départs</p>'
        '<p class="departs-chapeau">Chaque rubrique du projet, avec ce qu\'elle montre '
        "en ce moment.</p>"
        f"{_chercher('departs-chercher', 'Tout chercher')}</div>"
        '<div class="departs-cols" aria-hidden="true">'
        "<span>Destination</span><span>À voir</span><span></span></div>"
        f"{onglets}"
        '<p class="departs-groupe">Autres pages</p>'
        f"{pages}"
        "</nav>"
    )


def bandeau() -> str:
    """Le bandeau d'embarquement : cache tant que le tableau est a l'ecran."""
    onglets = "".join(
        f'<a href="#" data-hall="onglet" data-cible="{nom}">{nom}</a>' for nom in ONGLETS
    )
    pages = "".join(
        f'<a href="{chemin}" data-hall="page" data-cible="{nom}">{nom}</a>'
        for nom, chemin in PAGES.items()
    )
    return (
        '<nav class="dock" aria-label="Aller à une rubrique" aria-hidden="true">'
        '<a class="dock-nom" href="#" data-hall="haut">SkyTrace</a>'
        '<span class="dock-sep"></span>'
        f"{onglets}"
        '<span class="dock-sep"></span>'
        f"{pages}"
        '<span class="dock-sep"></span>'
        f"{_chercher('dock-chercher', 'Rechercher')}"
        "</nav>"
    )


#: Mots que la palette reconnait en plus du nom et de l'apercu : ceux
#: qu'un visiteur taperait sans connaitre le nom de la rubrique.
MOTS_CLES = {
    "Radar": "carte avions positions filtres ads-b",
    "Carbone": "co2 emissions empreinte climat compagnies sobriete",
    "Journal": "recit resume journee ia",
    "Trafic": "prevision aeroports liaisons routes jour nuit",
    "Flotte": "avions appareils compagnies constructeurs age",
    "Analyse": "pollution no2 air qualite",
    "Coulisses": "pipeline qualite tests derive monitoring collecte",
    "Copilote IA": "claude question sql chat ia",
    "Données ouvertes": "telecharger csv parquet sql open data",
    "Architecture": "schema pipeline dbt duckdb r2 infrastructure",
}

#: Ce que la palette propose quand le tableau n'est pas a l'ecran (sur les
#: autres pages) : les rubriques, sans leur apercu du moment.
_RUBRIQUES = [{"nom": nom, "genre": "onglet", "chemin": "#", "voir": ""} for nom in ONGLETS] + [
    {"nom": nom, "genre": "page", "chemin": chemin, "voir": ""} for nom, chemin in PAGES.items()
]

#: Le script du hall : un composant sans rendu, comme la sonde de theme.
#: Il s'installe une seule fois par page (voir le commentaire en tete).
#:
#: Les liens du tableau et du bandeau portent `data-hall` ; un seul
#: ecouteur, pose sur le document, les sert tous, y compris ceux que
#: Streamlit redessine. Un onglet s'ouvre en cliquant son bouton, une page
#: en cliquant son lien de navigation : la session reste la meme, rien ne
#: se recharge. Sans script, un lien de page reste un lien.
#:
#: La PALETTE (Ctrl K, Cmd K ou /) cherche dans les memes rubriques que le
#: tableau, avec leur apercu du moment, plus deux actions. Elle est
#: construite avec `createElement` et `textContent` : les apercus y entrent
#: comme du texte, jamais comme du HTML.
_NAVIGATION_JS = client.lire("hall.js")

NAVIGATION_JS = _NAVIGATION_JS.replace(
    "__RUBRIQUES__", json.dumps(_RUBRIQUES, ensure_ascii=False)
).replace("__MOTS__", json.dumps(MOTS_CLES, ensure_ascii=False))
