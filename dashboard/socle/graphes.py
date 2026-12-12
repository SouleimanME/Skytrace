"""Le style commun des graphiques Plotly, et leur bouton « Expliquer »."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import streamlit as st

import copilote
from socle.theme import is_handheld, jetons, palette


def chart_config() -> dict:
    """Options du rendu Plotly.

    La barre d'outils est retirée partout, et non plus seulement sur écran
    tactile. Ses boutons - zoom, lasso, capture d'écran - n'ont d'utilité sur
    aucun de ces graphes : ils servent à explorer une figure qu'on aurait
    produite pour soi. Ici les graphes sont des conclusions, pas des bacs à
    sable. Et flottant au-dessus du coin supérieur droit, elle recouvrait les
    légendes tout en annonçant la bibliothèque avant d'annoncer la donnée.
    """
    return {"displayModeBar": False, "responsive": True}


#: Plotly ecrit ses dates en anglais (« Oct 18 »), et Streamlit ne livre pas
#: sa traduction : des dates en chiffres, dans l'ordre francais, s'en passent.
DATES_FRANCAISES = [
    {"dtickrange": [None, 86_399_999], "value": "%H h\n%d/%m"},
    {"dtickrange": [86_400_000, "M1"], "value": "%d/%m\n%Y"},
    {"dtickrange": ["M1", None], "value": "%m/%Y"},
]


def dates_en_francais(fig) -> None:
    """Axe horizontal et infobulles en « 18/10 », quand l'axe porte des dates."""

    def est_une_date(valeurs) -> bool:
        if valeurs is None or len(valeurs) == 0:
            return False
        premiere = next((v for v in valeurs if not pd.isna(v)), None)
        return isinstance(premiere, date | np.datetime64)

    if not any(est_une_date(getattr(trace, "x", None)) for trace in fig.data):
        return
    if fig.layout.xaxis.tickformat or fig.layout.xaxis.type == "category":
        return
    fig.update_xaxes(tickformatstops=DATES_FRANCAISES, hoverformat="%d/%m/%Y %H:%M")


def style_fig(fig, height: int | None = None):
    """Applique le thème du tableau de bord à une figure Plotly.

    Choix de lisibilité plutôt que d'effet : grille discrète (elle guide sans
    concurrencer la donnée), tout en Archivo, et infobulle blanche cerclée
    d'encre, comme une étiquette de carte.
    """
    axis = {
        "gridcolor": jetons()["grid"],
        "zerolinecolor": jetons()["line_strong"],
        "linecolor": jetons()["line_strong"],
        "tickfont": {"family": "Archivo, sans-serif", "size": 12, "color": jetons()["muted"]},
        "title": {"font": {"family": "Archivo, sans-serif", "size": 12, "color": jetons()["dim"]}},
    }
    fig.update_layout(
        template=jetons()["plotly"],
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        colorway=palette(),
        font={"family": "Archivo, sans-serif", "color": jetons()["muted"], "size": 12},
        margin={"l": 8, "r": 8, "t": 14, "b": 6},
        xaxis=axis,
        yaxis=axis,
        legend={
            "bgcolor": "rgba(0,0,0,0)",
            "font": {"family": "Archivo, sans-serif", "size": 12, "color": jetons()["muted"]},
        },
        hoverlabel={
            "bgcolor": jetons()["raised"],
            "bordercolor": jetons()["text"],
            "font": {"family": "Archivo, sans-serif", "size": 13, "color": jetons()["text"]},
        },
        # Virgule decimale et espace des milliers, sur les axes et au survol.
        separators=", ",
    )
    dates_en_francais(fig)
    # Le titre n'est stylé QUE s'il existe. Toucher au titre d'une figure qui
    # n'en a pas (via `title_font` ou `title={"text": None}`) fait afficher à
    # Plotly le littéral "undefined" au-dessus du graphe : côté JavaScript,
    # l'absence de texte est sérialisée en `undefined` puis rendue telle quelle.
    if fig.layout.title.text:
        fig.update_layout(
            title_font={"family": "Archivo, sans-serif", "size": 14, "color": jetons()["text"]}
        )

    if height:
        # Les hauteurs sont calibrees pour un écran large. Sur telephone,
        # les conserver telles quelles ferait de la page un couloir : chaque
        # graphe occuperait la moitié de l'écran, et il y en a huit.
        fig.update_layout(height=int(height * 0.72) if is_handheld() else height)
    return fig


def graphique(figure, cle: str, titre: str) -> None:
    """Un graphique, et sous lui le bouton « Expliquer ce graphique ».

    `cle` identifie le graphique (stable d'une page à l'autre) ; `titre` est
    ce que le modèle lit en premier. La lecture part des données de la figure
    elle-même : voir src/skytrace/agent/lecture.py.
    """
    # Une clef explicite : sans elle, Streamlit en tire une du contenu, et deux
    # graphiques identiques (le meme avion suivi sur le globe ET choisi sur la
    # carte) faisaient echouer toute la section.
    st.plotly_chart(figure, width="stretch", config=chart_config(), key=f"graphique_{cle}")
    copilote.render_lecture(figure, cle, titre)


def theme_copilote() -> copilote.Theme:
    """Ce que les pages voisines (copilote, données ouvertes) empruntent au style."""
    return copilote.Theme(
        tokens=jetons(), style_fig=style_fig, chart_config=chart_config, palette=palette()
    )
