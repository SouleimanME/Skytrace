"""Réglages communs : secrets de l'hébergeur, configuration et journal.

Importer ce module suffit : les secrets sont recopiés dans l'environnement
AVANT que `skytrace.config` ne les lise."""

from __future__ import annotations

import os

import streamlit as st

from skytrace.config import get_settings
from skytrace.logging_conf import get_logger

#: Ce que l'hébergeur peut fournir. Streamlit Community Cloud passe ses secrets
#: par `st.secrets` (TOML), pas par l'environnement où la configuration les lit.
SECRETS = (
    "SKYTRACE_REGION",
    "SKYTRACE_R2_ACCOUNT_ID",
    "SKYTRACE_R2_BUCKET",
    "SKYTRACE_R2_ACCESS_KEY_ID",
    "SKYTRACE_R2_SECRET_ACCESS_KEY",
    # Couche agent : clé d'API et réglages de coût, facultatifs. Sans clé,
    # le copilote et le briefing restent en veille, le reste fonctionne.
    "ANTHROPIC_API_KEY",
    "SKYTRACE_AGENT_MODEL",
    "SKYTRACE_AGENT_EFFORT",
    "SKYTRACE_AGENT_SESSION_LIMIT",
    "SKYTRACE_AGENT_DAILY_LIMIT",
    "SKYTRACE_BRIEFING",
    "SKYTRACE_BRIEFING_MODEL",
)


def _recopier_les_secrets() -> None:
    """Passe les secrets de l'hébergeur dans l'environnement, sans rien écraser."""
    for cle in SECRETS:
        try:
            if cle in st.secrets:
                os.environ.setdefault(cle, str(st.secrets[cle]))
        except Exception:  # noqa: BLE001 - pas de fichier de secrets en local
            return


_recopier_les_secrets()

SETTINGS = get_settings()

logger = get_logger("skytrace.dashboard")

#: Cadence NOMINALE du collecteur déployé (cron GitHub Actions).
#:
#: Passée de 30 à 60 minutes. Demander deux fois plus ne collectait pas
#: davantage : GitHub n'honorait qu'une quinzaine des 48 exécutions
#: quotidiennes demandées, pour un écart médian de 80 minutes. Une heure est
#: par ailleurs la résolution de l'analyse trafic / NO2.
SCHEDULE_MINUTES = 60

#: Bornes des lectures du tableau de bord. Sans plafond, DuckDB vise 80 % de
#: la memoire de l'HOTE, pas du conteneur : une requete lourde ferait tuer le
#: processus, donc la page de tous les visiteurs. Aucune lecture de fichier
#: hors de l'entrepot, aucune extension installee a la volee.
LECTURE_DUCKDB = {
    "memory_limit": os.environ.get("SKYTRACE_DUCKDB_READ_MEMORY", "600MB"),
    "threads": 2,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}
