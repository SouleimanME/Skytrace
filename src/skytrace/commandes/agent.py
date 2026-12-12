"""L'agent Claude : question, evaluation, serveur MCP."""

from __future__ import annotations

import argparse
import sys

from skytrace.config import PROJECT_ROOT, get_settings


def _toolbox():
    from skytrace.agent.tools import Toolbox

    settings = get_settings()
    return Toolbox(settings.resolved_duckdb_path, settings.dbt_project_dir)


def cmd_ask(args: argparse.Namespace) -> int:
    """Pose une question a l'agent et affiche sa demarche, etape par etape."""
    from skytrace.agent.loop import (
        CopilotAgent,
        Failed,
        Finished,
        TextDelta,
        ToolCall,
        ToolResult,
    )

    agent = CopilotAgent(_toolbox(), model=args.model, effort=args.effort)
    for evenement in agent.run(args.question):
        if isinstance(evenement, TextDelta):
            print(evenement.text, end="", flush=True)
        elif isinstance(evenement, ToolCall):
            detail = evenement.arguments.get("intent") or evenement.arguments.get("title") or ""
            print(f"\n  -> {evenement.name} {detail}", flush=True)
            if args.verbose and "sql" in evenement.arguments:
                print("     " + evenement.arguments["sql"].strip().replace("\n", "\n     "))
        elif isinstance(evenement, ToolResult):
            etat = "ERREUR" if evenement.outcome.is_error else "ok"
            print(f"     [{etat}, {evenement.outcome.elapsed_ms:.0f} ms]", flush=True)
        elif isinstance(evenement, Finished):
            cout = f"{evenement.cost_usd:.4f} $" if evenement.cost_usd is not None else "?"
            print(
                f"\n\n--- {evenement.turns} etape(s), {evenement.tool_calls} appel(s) d'outil, "
                f"{evenement.elapsed_s:.1f} s, {cout} ({evenement.model})"
            )
        elif isinstance(evenement, Failed):
            print(f"\n[echec] {evenement.message}", file=sys.stderr)
            return 1
    return 0


def cmd_agent_eval(args: argparse.Namespace) -> int:
    """Note l'agent sur le jeu d'evaluation, contre les requetes de reference."""
    from skytrace.agent.evals import load_cases, run_eval, save_report
    from skytrace.agent.loop import CopilotAgent

    cas = load_cases(PROJECT_ROOT / "evals" / "cas.yaml")
    if args.only:
        retenus = set(args.only.split(","))
        cas = [c for c in cas if c.id in retenus]

    boite = _toolbox()
    if args.dry_run:
        # Affiche les valeurs attendues sans appeler l'API : verifie que les
        # requetes de reference tournent sur l'entrepot courant.
        for c in cas:
            valeur = boite.sandbox.run(c.reference_sql, max_rows=1).frame.iloc[0, 0]
            print(f"  {c.id:<30} {c.attendu:<10} {valeur}")
        return 0

    agent = CopilotAgent(boite, model=args.model, effort=args.effort)

    def afficher(r) -> None:
        marque = "OK  " if r.passed else "RATE"
        print(f"  {marque} {r.id:<30} {r.turns} etapes  {r.elapsed_s:>5.1f} s  {r.detail}")

    rapport = run_eval(agent, boite.sandbox, cas, on_result=afficher)
    chemin = save_report(rapport, PROJECT_ROOT / "evals" / "resultats")
    resume = rapport.summary()
    print(
        f"\n{resume['passed']}/{resume['cases']} reussis ({resume['pass_rate']:.0%}), "
        f"cout {resume['cost_usd']} $, {resume['mean_turns']} etapes en moyenne"
    )
    print(f"Rapport : {chemin}")
    return 0 if rapport.pass_rate >= args.seuil else 1


def cmd_mcp(_: argparse.Namespace) -> int:
    """Serveur MCP sur stdio. Les journaux partent sur stderr : stdout est le protocole."""
    from skytrace.agent.mcp_server import main as serveur_mcp

    serveur_mcp()
    return 0


def declarer(commandes) -> None:
    """Ajoute ces commandes a l'analyseur `argparse`."""
    ask = commandes.add_parser(
        "ask", help="Pose une question en francais a l'agent (cle API Anthropic requise)."
    )
    ask.add_argument("question")
    ask.add_argument("--model", default=None, help="Identifiant de modele Claude.")
    ask.add_argument("--effort", default=None, choices=["low", "medium", "high", "xhigh", "max"])
    ask.add_argument("-v", "--verbose", action="store_true", help="Affiche le SQL execute.")
    ask.set_defaults(handler=cmd_ask)

    evaluation = commandes.add_parser(
        "agent-eval", help="Note l'agent sur evals/cas.yaml contre les requetes de reference."
    )
    evaluation.add_argument("--model", default=None)
    evaluation.add_argument(
        "--effort", default=None, choices=["low", "medium", "high", "xhigh", "max"]
    )
    evaluation.add_argument("--only", default="", help="Identifiants de cas, separes par virgule.")
    evaluation.add_argument(
        "--dry-run", action="store_true", help="Valeurs attendues seulement, sans appel a l'API."
    )
    evaluation.add_argument(
        "--seuil", type=float, default=0.8, help="Taux de reussite minimal (code de sortie)."
    )
    evaluation.set_defaults(handler=cmd_agent_eval)

    mcp = commandes.add_parser("mcp", help="Expose l'entrepot en serveur MCP (stdio).")
    mcp.set_defaults(handler=cmd_mcp)
