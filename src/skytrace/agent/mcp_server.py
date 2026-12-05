"""Serveur MCP : l'entrepot SkyTrace comme source de donnees pour n'importe quel agent.

Le copilote du tableau de bord est UN client de ces outils. Le Model Context
Protocol permet d'en brancher d'autres sans rien reecrire : Claude Desktop,
Claude Code, ou tout agent compatible interroge alors les memes marts, a
travers le meme bac a sable, avec les memes garanties (lecture seule, sans
acces fichier, bornes de temps et de lignes).

    skytrace mcp                            # transport stdio
    claude mcp add skytrace -- skytrace mcp # l'ajouter a Claude Code

Les outils sont ceux de `tools.py`, sauf le trace de graphe, qui n'a de sens
que dans l'interface du tableau de bord : un client MCP recoit des donnees,
il les met en forme lui-meme.
"""

from __future__ import annotations

from typing import Any

from skytrace.agent.prompts import build_system_prompt
from skytrace.agent.tools import Toolbox
from skytrace.config import Settings, get_settings

INSTRUCTIONS = (
    "Entrepot analytique SkyTrace : positions ADS-B mondiales collectees chaque "
    "heure, modelisees en etoile (schema marts). Lire la ressource "
    "skytrace://catalogue avant d'ecrire du SQL. Requetes DuckDB en lecture "
    "seule, tables qualifiees (marts.xxx), horodatages UTC."
)


def build_server(settings: Settings | None = None, toolbox: Toolbox | None = None) -> Any:
    """Construit le serveur MCP. Le Toolbox est injectable pour les tests."""
    from mcp.server.mcpserver import MCPServer

    settings = settings or get_settings()
    boite = toolbox or Toolbox(settings.resolved_duckdb_path, settings.dbt_project_dir)
    serveur = MCPServer(name="skytrace", instructions=INSTRUCTIONS)

    def _texte(nom: str, arguments: dict[str, Any]) -> str:
        resultat = boite.execute(nom, arguments)
        # Une erreur de requete est une information pour le client, qui
        # corrigera sa requete : elle est rendue, pas levee.
        return ("ERREUR : " if resultat.is_error else "") + resultat.content

    @serveur.tool(
        description=(
            "Execute une requete SQL DuckDB en lecture seule sur le schema marts et "
            "rend le resultat en CSV (200 lignes au plus)."
        )
    )
    def run_sql(sql: str, intent: str = "") -> str:
        return _texte("run_sql", {"sql": sql, "intent": intent})

    @serveur.tool(description="Colonnes d'une table des marts et trois lignes d'exemple.")
    def describe_table(table: str) -> str:
        return _texte("describe_table", {"table": table})

    @serveur.tool(description="Fraicheur et profondeur de la donnee (dernier releve, periode).")
    def pipeline_status() -> str:
        return _texte("pipeline_status", {})

    @serveur.resource(
        "skytrace://catalogue",
        name="catalogue",
        description="Tables, colonnes et definitions metier des marts.",
        mime_type="text/markdown",
    )
    def catalogue() -> str:
        return boite.catalog_text()

    @serveur.resource(
        "skytrace://consigne",
        name="consigne",
        description="La consigne du copilote : methode, pieges connus de la donnee.",
        mime_type="text/markdown",
    )
    def consigne() -> str:
        return build_system_prompt(boite.catalog_text())

    return serveur


def main() -> None:
    build_server().run("stdio")
