"""Les outils du projet lances avec son environnement : dbt, Dagster, Streamlit."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from skytrace.config import PROJECT_ROOT, Settings, get_settings
from skytrace.logging_conf import get_logger

logger = get_logger(__name__)


def _arguments_dbt(demandes: list[str], settings: Settings) -> list[str]:
    """Complete les arguments de dbt, sans jamais remplacer ceux de l'appelant.

    dbt retient la DERNIERE occurrence d'une option repetee. Le projet du depot
    etait ajoute d'office apres les arguments demandes : le test de migration
    de la CI, qui vise les modeles du commit precedent, construisait donc son
    entrepot « ancien » avec les modeles du jour, et ne verifiait rien.
    """
    projet = str(settings.dbt_project_dir)
    complets = list(demandes)
    for noms, valeur in (
        (("--project-dir",), projet),
        (("--profiles-dir",), projet),
        # Cible r2 quand le lac est sur R2, dev sinon.
        (("--target", "-t"), settings.dbt_target),
    ):
        donnee = any(a == nom or a.startswith(nom + "=") for a in demandes for nom in noms)
        if not donnee:
            complets += [noms[0], valeur]
    return complets


def cmd_dbt(args: argparse.Namespace) -> int:
    """Passe-plat vers dbt, avec l'environnement correctement prepare.

    dbt ne lit ni le `.env` du projet ni la configuration Python : les
    chemins du lac et de l'entrepot doivent lui etre transmis en absolu,
    et le repertoire de travail doit etre celui du projet dbt.
    """
    settings = get_settings()
    settings.ensure_directories()

    env = {**os.environ, **settings.dbt_env()}
    command = [sys.executable, "-m", "dbt.cli.main", *_arguments_dbt(args.dbt_args, settings)]

    logger.info("dbt %s (cible %s)", " ".join(args.dbt_args), settings.dbt_target)
    return subprocess.run(
        command, env=env, cwd=str(settings.dbt_project_dir), check=False
    ).returncode


def cmd_dagster(args: argparse.Namespace) -> int:
    """Lance l'interface Dagster avec un etat persistant.

    `dagster dev` lance sans `DAGSTER_HOME` cree un repertoire temporaire
    qu'il supprime en sortant : l'historique des materialisations, l'etat
    actif/inactif des plannings et les journaux de run sont perdus a chaque
    redemarrage. On force donc un repertoire du projet.
    """
    settings = get_settings()
    settings.ensure_directories()

    dagster_home = PROJECT_ROOT / ".dagster_home"
    dagster_home.mkdir(parents=True, exist_ok=True)

    env = {
        **os.environ,
        **settings.dbt_env(),
        "DAGSTER_HOME": str(dagster_home),
        # `orchestration` est un paquet a la racine, pas dans `src/`.
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(PROJECT_ROOT), os.environ.get("PYTHONPATH", "")])
        ),
    }
    # Sous Windows, Dagster n'archive pas la sortie des etapes sans cette
    # variable - les journaux restent alors introuvables depuis l'interface.
    env.setdefault("PYTHONLEGACYWINDOWSSTDIO", "1")

    command = [
        sys.executable,
        "-m",
        "dagster",
        "dev",
        "-m",
        "orchestration.definitions",
        "--port",
        str(args.port),
    ]

    logger.info("Interface Dagster : http://localhost:%d", args.port)
    logger.info("Etat persistant   : %s", dagster_home)
    return subprocess.run(command, env=env, cwd=str(PROJECT_ROOT), check=False).returncode


def cmd_info(_: argparse.Namespace) -> int:
    from skytrace.opensky.client import CreditLedger
    from skytrace.warehouse import describe_warehouse

    settings = get_settings()
    ledger = CreditLedger(
        settings.resolved_data_dir / ".credit_ledger.json",
        settings.resolved_credit_budget,
    )

    print("=== Configuration ===")
    print(f"  zone          : {settings.region} ({settings.bbox.credit_cost} credits/appel)")
    print(f"  authentifie   : {'non (mode anonyme)' if settings.is_anonymous else 'oui (OAuth2)'}")
    print(f"  lac de donnees: {settings.resolved_data_dir}")
    print(f"  entrepot      : {settings.resolved_duckdb_path}")

    print("\n=== Quotas OpenSky (aujourd'hui) ===")
    print(
        f"  {ledger.spent_today()} / {settings.resolved_credit_budget} credits consommes"
        f"  ({ledger.remaining_today()} restants)"
    )

    snapshots = sorted(settings.states_dir.rglob("*.parquet"))
    total_bytes = sum(path.stat().st_size for path in snapshots)
    print("\n=== Couche bronze ===")
    print(f"  {len(snapshots)} snapshots | {total_bytes / 1_048_576:.1f} Mo")
    if snapshots:
        print(f"  plus ancien : {snapshots[0].name}")
        print(f"  plus recent : {snapshots[-1].name}")

    tables = describe_warehouse(settings)
    print("\n=== Entrepot DuckDB ===")
    if not tables:
        print("  (vide - lancer `skytrace dbt build`)")
    else:
        width = max(len(f"{t.schema}.{t.name}") for t in tables)
        for table in tables:
            label = f"{table.schema}.{table.name}"
            print(f"  {label:<{width}}  {table.rows:>12,} lignes".replace(",", " "))
    return 0


def cmd_dashboard(args: argparse.Namespace) -> int:
    app = PROJECT_ROOT / "dashboard" / "app.py"
    if not app.exists():
        logger.error("Tableau de bord introuvable : %s", app)
        return 1

    command = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(app),
        "--server.port",
        str(args.port),
    ]

    # Le mode headless (voir .streamlit/config.toml) supprime l'invite
    # e-mail de Streamlit mais n'ouvre plus le navigateur : on affiche
    # l'adresse nous-memes.
    logger.info("Tableau de bord : http://localhost:%d", args.port)
    return subprocess.run(command, cwd=str(PROJECT_ROOT), check=False).returncode


def declarer(commandes) -> None:
    """Ajoute ces commandes a l'analyseur `argparse`."""
    dbt = commandes.add_parser(
        "dbt",
        help="Execute dbt avec l'environnement du projet (ex : skytrace dbt build).",
    )
    dbt.add_argument("dbt_args", nargs=argparse.REMAINDER, help="Arguments passes a dbt.")
    dbt.set_defaults(handler=cmd_dbt)

    dagster = commandes.add_parser(
        "dagster",
        help="Lance l'orchestrateur Dagster avec un etat persistant.",
    )
    dagster.add_argument("--port", type=int, default=3000)
    dagster.set_defaults(handler=cmd_dagster)

    info = commandes.add_parser("info", help="Etat du lac, de l'entrepot et des quotas.")
    info.set_defaults(handler=cmd_info)

    dashboard = commandes.add_parser("dashboard", help="Lance le tableau de bord Streamlit.")
    dashboard.add_argument("--port", type=int, default=8501)
    dashboard.set_defaults(handler=cmd_dashboard)
