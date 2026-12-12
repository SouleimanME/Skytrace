"""Les quatre pages du site et la barre qui mène de l'une à l'autre."""

from __future__ import annotations

import streamlit as st

import copilote
import donnees
from socle.graphes import graphique, theme_copilote
from socle.reglages import SETTINGS
from vues.accueil import page_radar
from vues.architecture import page_architecture

ENTREPOT, PROJET_DBT = SETTINGS.resolved_duckdb_path, SETTINGS.dbt_project_dir


def _page_accueil() -> st.Page:
    return st.Page(page_radar, title="Radar", icon=":material/radar:", default=True)


def _vers_globe(cibles: dict) -> None:
    """Une réponse du copilote montrée sur le globe de la page Radar."""
    st.session_state["ciel_surligne"] = cibles
    st.switch_page(_page_accueil())


def page_copilote() -> None:
    copilote.page_copilot(ENTREPOT, PROJET_DBT, theme_copilote(), vers_globe=_vers_globe)


def page_donnees() -> None:
    donnees.page_donnees(ENTREPOT, PROJET_DBT, theme_copilote(), graphique)


def naviguer() -> None:
    """Déclare les pages et affiche celle que demande l'adresse."""
    st.navigation(
        [
            _page_accueil(),
            st.Page(
                page_copilote,
                title="Copilote IA",
                icon=":material/auto_awesome:",
                url_path="copilote",
            ),
            st.Page(
                page_donnees,
                title="Données ouvertes",
                icon=":material/dataset:",
                url_path="donnees",
            ),
            st.Page(
                page_architecture,
                title="Architecture",
                icon=":material/account_tree:",
                url_path="architecture",
            ),
        ],
        position="top",
    ).run()
