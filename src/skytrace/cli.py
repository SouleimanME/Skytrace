"""Point d'entree en ligne de commande de SkyTrace.

Une seule commande pour tout le pipeline, de facon que le projet se pilote
de la meme maniere depuis un terminal, depuis Dagster ou depuis la CI.

    skytrace ingest-states       # un snapshot du trafic -> couche bronze
    skytrace ingest-airports     # rafraichit le referentiel aeroports
    skytrace ingest-air-quality  # qualite de l'air autour des aeroports
    skytrace ingest-weather      # meteo des journees inhabituelles
    skytrace ingest-fleet        # base aeronefs + compagnies (type, operateur)
    skytrace dbt build           # transforme + teste (dbt est appele ici)
    skytrace pipeline            # ingestion + transformation, en une fois
    skytrace dagster             # orchestrateur, avec etat persistant
    skytrace info                # etat de l'entrepot et des quotas
    skytrace dashboard           # lance le tableau de bord Streamlit
    skytrace watchdog            # echoue si la collecte s'est arretee
    skytrace publier-sante       # publie l'etat du pipeline en JSON sur le lac
    skytrace prevoir             # prevision du trafic a 24 h, archivee sur le lac
    skytrace journal             # redige le Journal du ciel des journees refermees
    skytrace backfill            # comble les trous de la serie (compte OpenSky requis)
    skytrace model train         # entraine et enregistre le classifieur
    skytrace model info          # decrit la version en service
    skytrace model predict <adresses OACI>
    skytrace ask "question"      # interroge l'entrepot via l'agent Claude
    skytrace agent-eval          # note l'agent sur le jeu evals/cas.yaml
    skytrace mcp                 # expose l'entrepot en serveur MCP (stdio)
"""

from __future__ import annotations

import argparse

from skytrace.commandes import agent, collecte, exploitation, modele, outils, pipeline
from skytrace.config import get_settings
from skytrace.logging_conf import configure_logging

#: Dans l'ordre de l'aide.
THEMES = (collecte, exploitation, modele, pipeline, outils, agent)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="skytrace",
        description="Pipeline de donnees sur le trafic aerien (OpenSky Network).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Verbosite des journaux (defaut : SKYTRACE_LOG_LEVEL).",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    for theme in THEMES:
        theme.declarer(subparsers)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(args.log_level or settings.log_level)

    return int(args.handler(args))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
