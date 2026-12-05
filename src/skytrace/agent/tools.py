"""Les outils de l'agent : ce qu'il peut faire, et rien de plus.

Quatre outils, choisis pour que chaque reponse soit VERIFIABLE :

- `run_sql`         interroger les marts (lecture seule, voir sql.py)
- `render_chart`    faire tracer un graphe a partir d'une requete
- `describe_table`  regarder des lignes reelles avant d'ecrire une requete
- `pipeline_status` connaitre la fraicheur et la profondeur de la donnee

Pourquoi pas un outil par question metier ("top aeroports", "urgences") ?
Parce que l'entrepot est deja la couche semantique : des marts nommes,
documentes, testes. Un outil SQL generique sur un modele en etoile propre
couvre toutes les questions, quand une collection d'outils specialises ne
couvre que celles qu'on a prevues.

Chaque execution rend deux choses distinctes : un TEXTE pour le modele
(compact, en CSV) et un ARTEFACT pour l'interface (le DataFrame complet, la
requete, la specification de graphe). Le modele ne voit jamais plus que ce
dont il a besoin pour raisonner ; l'utilisateur voit tout ce qui a ete fait.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from skytrace.agent.catalog import EXPOSED_SCHEMA, Table, read_catalog, render_catalog
from skytrace.agent.sql import QueryFailedError, Sandbox, UnsafeQueryError, frame_to_text

CHART_TYPES = ("bar", "line", "area", "scatter", "map")


@dataclass
class Artifact:
    """Ce que l'interface affiche d'un appel d'outil."""

    kind: str  # "table" | "chart" | "status"
    sql: str = ""
    frame: pd.DataFrame | None = None
    spec: dict[str, Any] = field(default_factory=dict)
    truncated: bool = False


@dataclass
class ToolOutcome:
    content: str
    is_error: bool = False
    artifact: Artifact | None = None
    elapsed_ms: float = 0.0


def _schema(properties: dict, required: list[str]) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


class Toolbox:
    """Outils de l'agent, lies a un entrepot.

    Le catalogue est lu une fois a la construction : il entre dans la consigne
    systeme, qui doit rester identique d'une question a l'autre pour que le
    cache de prompt serve (voir loop.py).
    """

    def __init__(self, database: Path, dbt_project_dir: Path) -> None:
        self.sandbox = Sandbox(database)
        with self.sandbox.connect() as connection:
            self.tables: list[Table] = read_catalog(connection, dbt_project_dir)
        self.table_names = sorted(t.name for t in self.tables)

    # -- Description pour l'API --------------------------------------------
    def catalog_text(self) -> str:
        return render_catalog(self.tables)

    def definitions(self) -> list[dict]:
        """Definitions d'outils pour la Messages API.

        `strict` garantit des entrees conformes au schema : l'executeur n'a
        pas a deviner un champ manquant. Les champs facultatifs sont donc
        tous presents, et vides quand ils ne servent pas.
        """
        return [
            {
                "name": "run_sql",
                "description": (
                    "Execute UNE requete SQL DuckDB en lecture seule sur le schema "
                    f"`{EXPOSED_SCHEMA}` et rend le resultat en CSV (200 lignes au plus). "
                    "Toujours qualifier les tables (marts.xxx). Agreger cote SQL plutot "
                    "que rapatrier des lignes brutes. Les horodatages sont en UTC."
                ),
                "strict": True,
                "input_schema": _schema(
                    {
                        "sql": {"type": "string", "description": "Requete SELECT ou WITH."},
                        "intent": {
                            "type": "string",
                            "description": "Ce que la requete cherche a etablir, en une phrase.",
                        },
                    },
                    ["sql", "intent"],
                ),
            },
            {
                "name": "render_chart",
                "description": (
                    "Fait afficher un graphe a l'utilisateur a partir d'une requete SQL. "
                    "Utiliser quand une tendance, un classement ou une repartition se lit "
                    "mieux en image qu'en tableau. `map` exige des colonnes latitude et "
                    "longitude. Les colonnes x, y et color doivent exister dans le resultat ; "
                    "laisser color vide si inutile."
                ),
                "strict": True,
                "input_schema": _schema(
                    {
                        "sql": {"type": "string"},
                        "chart_type": {"type": "string", "enum": list(CHART_TYPES)},
                        "x": {"type": "string", "description": "Colonne en abscisse."},
                        "y": {"type": "string", "description": "Colonne en ordonnee."},
                        "color": {"type": "string", "description": "Colonne de couleur, ou ''."},
                        "title": {"type": "string", "description": "Titre court, en francais."},
                    },
                    ["sql", "chart_type", "x", "y", "color", "title"],
                ),
            },
            {
                "name": "describe_table",
                "description": (
                    "Rend les colonnes d'une table des marts et trois lignes reelles. "
                    "Utile pour voir le format des valeurs (codes, libelles) avant de filtrer."
                ),
                "strict": True,
                "input_schema": _schema(
                    {"table": {"type": "string", "enum": self.table_names}},
                    ["table"],
                ),
            },
            {
                "name": "pipeline_status",
                "description": (
                    "Fraicheur et profondeur de la donnee : dernier releve, nombre de "
                    "releves, periode couverte. A appeler quand la question porte sur "
                    "'maintenant', 'aujourd'hui' ou une periode recente."
                ),
                "strict": True,
                "input_schema": _schema({}, []),
            },
        ]

    # -- Execution ----------------------------------------------------------
    def execute(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        """Execute un outil. Ne leve jamais : une erreur est un resultat.

        Une exception remontee couperait la boucle agent ; un resultat en
        erreur, lui, laisse le modele corriger sa requete - ce qu'il fait tres
        bien quand le message dit precisement ce qui ne va pas.
        """
        debut = time.perf_counter()
        handler = {
            "run_sql": self._run_sql,
            "render_chart": self._render_chart,
            "describe_table": self._describe_table,
            "pipeline_status": self._pipeline_status,
        }.get(name)

        if handler is None:
            outcome = ToolOutcome(f"Outil inconnu : {name}", is_error=True)
        elif not isinstance(arguments, dict):
            outcome = ToolOutcome("Arguments invalides : objet JSON attendu.", is_error=True)
        else:
            try:
                outcome = handler(**arguments)
            except TypeError as exc:
                outcome = ToolOutcome(f"Arguments invalides : {exc}", is_error=True)
            except (UnsafeQueryError, QueryFailedError) as exc:
                outcome = ToolOutcome(str(exc), is_error=True)

        outcome.elapsed_ms = (time.perf_counter() - debut) * 1000
        return outcome

    def _run_sql(self, sql: str, intent: str = "") -> ToolOutcome:
        resultat = self.sandbox.run(sql)
        texte = f"{resultat.row_count} ligne(s), {resultat.elapsed_ms:.0f} ms\n" + frame_to_text(
            resultat.frame, truncated=resultat.truncated
        )
        return ToolOutcome(
            texte,
            artifact=Artifact(
                "table",
                sql=resultat.sql,
                frame=resultat.frame,
                spec={"intent": intent},
                truncated=resultat.truncated,
            ),
        )

    def _render_chart(
        self, sql: str, chart_type: str, x: str, y: str, color: str = "", title: str = ""
    ) -> ToolOutcome:
        if chart_type not in CHART_TYPES:
            return ToolOutcome(f"Type de graphe inconnu : {chart_type}", is_error=True)

        resultat = self.sandbox.run(sql, max_rows=5_000)
        colonnes = set(resultat.columns)
        attendues = {"latitude", "longitude"} if chart_type == "map" else {x, y}
        if color:
            attendues.add(color)
        manquantes = sorted(attendues - colonnes)
        if manquantes:
            return ToolOutcome(
                f"Colonnes absentes du resultat : {', '.join(manquantes)}. "
                f"Colonnes disponibles : {', '.join(resultat.columns)}.",
                is_error=True,
            )
        if resultat.frame.empty:
            return ToolOutcome("La requete ne rend aucune ligne : rien a tracer.", is_error=True)

        spec = {"chart_type": chart_type, "x": x, "y": y, "color": color, "title": title}
        apercu = frame_to_text(resultat.frame, max_rows=12, truncated=resultat.truncated)
        return ToolOutcome(
            f"Graphe '{title}' affiche a l'utilisateur ({resultat.row_count} points). "
            f"Apercu des donnees tracees :\n{apercu}",
            artifact=Artifact(
                "chart",
                sql=resultat.sql,
                frame=resultat.frame,
                spec=spec,
                truncated=resultat.truncated,
            ),
        )

    def _describe_table(self, table: str) -> ToolOutcome:
        cible = next((t for t in self.tables if t.name == table), None)
        if cible is None:
            return ToolOutcome(
                f"Table inconnue : {table}. Tables : {', '.join(self.table_names)}.",
                is_error=True,
            )
        # Le nom vient de la liste des tables lue dans le catalogue, jamais
        # directement du modele : l'interpolation est donc sure.
        echantillon = self.sandbox.run(
            "select * from " + cible.qualified + " using sample 3 rows",  # noqa: S608
            max_rows=3,
        )
        colonnes = "\n".join(
            f"- {c.name} {c.type.lower()}" + (f" : {c.description}" if c.description else "")
            for c in cible.columns
        )
        return ToolOutcome(
            f"{cible.qualified} (~{cible.rows} lignes)\n{colonnes}\n\nExemples :\n"
            + frame_to_text(echantillon.frame),
            artifact=Artifact("table", sql=echantillon.sql, frame=echantillon.frame),
        )

    def _pipeline_status(self) -> ToolOutcome:
        resultat = self.sandbox.run(
            """
            select
                max(snapshot_at)                                   as dernier_releve,
                min(snapshot_at)                                   as premier_releve,
                count(distinct snapshot_at)                        as releves,
                count(distinct snapshot_at) filter (
                    where snapshot_at >= (select max(snapshot_at) from marts.fct_aircraft_positions)
                                         - interval 24 hour
                )                                                  as releves_24h,
                count(*)                                           as positions
            from marts.fct_aircraft_positions
            """
        )
        ligne = resultat.frame.iloc[0]
        dernier = ligne["dernier_releve"]
        age = ""
        if pd.notna(dernier):
            minutes = (datetime.now(UTC) - pd.Timestamp(dernier).to_pydatetime()).total_seconds()
            age = f"\nage du dernier releve : {minutes / 60:.0f} min (heure actuelle UTC)"
        return ToolOutcome(
            frame_to_text(resultat.frame) + age,
            artifact=Artifact("status", sql=resultat.sql, frame=resultat.frame),
        )
