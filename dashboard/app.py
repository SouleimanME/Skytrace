"""Tableau de bord SkyTrace : le point d'entrée.

Ce script ne fait que trois choses : préparer le processus, s'assurer qu'il y
a des données à montrer, et donner la main à la page demandée.

- `socle/`  : données, thème, textes, briques de mise en page ;
- `vues/`   : ce que le visiteur voit, un module par onglet ;
- `client/` : le JavaScript, le CSS et le HTML servis au navigateur.

Le tableau de bord ne connaît que les tables `marts`. Il n'ouvre jamais un
fichier Parquet et ne recalcule jamais une agrégation : c'est le contrat de
la couche gold. Si une définition métier change, on la corrige dans un modèle
dbt, testé et versionné, pas dans une page.

Streamlit rejoue ce fichier à chaque interaction, mais garde les modules
importés : rien de propre à un visiteur ne doit vivre dans une constante de
module (voir `socle.theme`).

Lancement : `skytrace dashboard` (ou `streamlit run dashboard/app.py`).
"""

from __future__ import annotations

import sys
from pathlib import Path

import streamlit as st

DEPOT = Path(__file__).resolve().parents[1]
# Permet un lancement direct par Streamlit, qui ne connaît pas `src/`.
if str(DEPOT / "src") not in sys.path:
    sys.path.insert(0, str(DEPOT / "src"))

# Avant tout import du projet : une poussée met le dépôt à jour sans
# redémarrer le processus, et du code neuf appellerait un module périmé.
from socle import fraicheur  # noqa: E402

fraicheur.rafraichir(DEPOT / "src" / "skytrace", DEPOT / "dashboard")

from socle import entrepot, theme  # noqa: E402

entrepot.gardien().passer()

st.set_page_config(
    page_title="SkyTrace · radar ADS-B et copilote IA",
    page_icon=":material/flight:",
    layout="wide",
    initial_sidebar_state="collapsed",
)
theme.poser_le_theme()

entrepot.attendre_des_donnees()

from vues import pages  # noqa: E402

pages.naviguer()
