"""Ce que l'agent sait de l'entrepot, et d'ou il le tient.

Deux sources, et aucune n'est ecrite a la main pour l'agent :

- DuckDB, pour ce qui EXISTE : tables, colonnes, types, volumes. Un catalogue
  redige a part finirait par decrire une colonne supprimee, et l'agent
  ecrirait des requetes qui echouent.
- la documentation dbt (`_marts.yml`), pour ce que les colonnes VEULENT DIRE.
  C'est la meme doc que celle des tests et du lignage : la definition metier
  n'a qu'un seul endroit.

Les descriptions dbt de ce projet sont longues - elles racontent pourquoi
chaque choix a ete fait. L'agent n'a besoin que de la premiere phrase ; le
reste couterait des jetons a chaque question sans changer une requete.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import yaml

#: Schema expose a l'agent. Les couches staging et intermediate existent dans
#: l'entrepot, mais le contrat du projet est que l'on ne consomme que la
#: couche gold - l'agent pas plus que le tableau de bord.
EXPOSED_SCHEMA = "marts"

#: Longueur maximale d'une description dans la consigne systeme.
DESCRIPTION_CHARS = 220


@dataclass
class Column:
    name: str
    type: str
    description: str = ""


@dataclass
class Table:
    name: str
    rows: int
    description: str = ""
    columns: list[Column] = field(default_factory=list)

    @property
    def qualified(self) -> str:
        return f"{EXPOSED_SCHEMA}.{self.name}"


def first_sentence(texte: str | None, limite: int = DESCRIPTION_CHARS) -> str:
    """Premiere phrase d'une description dbt, sur une seule ligne."""
    if not texte:
        return ""
    ligne = " ".join(texte.split())
    # Les paragraphes en capitales ("POURQUOI ...") sont du recit de
    # conception : ce qui precede est la definition.
    ligne = re.split(r"\s(?=[A-Z]{4,}[ A-Z']*\.)", ligne)[0]
    fin = re.search(r"(?<=[a-z0-9\)`])\.\s", ligne)
    if fin:
        ligne = ligne[: fin.start() + 1]
    if len(ligne) > limite:
        ligne = ligne[: limite - 1].rstrip() + "…"
    return ligne


def load_descriptions(dbt_project_dir: Path) -> dict[str, dict]:
    """Descriptions dbt des marts : {table: {"description", "columns": {col: desc}}}."""
    chemin = Path(dbt_project_dir) / "models" / "marts" / "_marts.yml"
    if not chemin.exists():
        return {}
    contenu = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    descriptions: dict[str, dict] = {}
    for modele in contenu.get("models", []):
        colonnes = {
            c["name"]: first_sentence(c.get("description"))
            for c in modele.get("columns", []) or []
            if c.get("name")
        }
        descriptions[modele["name"]] = {
            "description": first_sentence(modele.get("description"), 320),
            "columns": colonnes,
        }
    return descriptions


def read_catalog(connection: duckdb.DuckDBPyConnection, dbt_project_dir: Path) -> list[Table]:
    """Catalogue des marts, tel que l'entrepot le porte aujourd'hui."""
    docs = load_descriptions(dbt_project_dir)
    lignes = connection.execute(
        """
        select t.table_name, t.estimated_size, c.column_name, c.data_type
        from duckdb_tables() t
        join information_schema.columns c
          on c.table_schema = t.schema_name and c.table_name = t.table_name
        where t.schema_name = ?
        order by t.table_name, c.ordinal_position
        """,
        [EXPOSED_SCHEMA],
    ).fetchall()

    tables: dict[str, Table] = {}
    for nom, taille, colonne, type_ in lignes:
        doc = docs.get(nom, {})
        table = tables.setdefault(
            nom,
            Table(name=nom, rows=int(taille or 0), description=doc.get("description", "")),
        )
        table.columns.append(Column(colonne, str(type_), doc.get("columns", {}).get(colonne, "")))
    return list(tables.values())


def render_catalog(tables: list[Table]) -> str:
    """Catalogue en texte compact, pour la consigne systeme.

    Format retenu : une ligne par colonne, type abrege. C'est ce que le modele
    relit a chaque requete qu'il ecrit, il doit donc etre dense et sans
    ambiguite sur les noms exacts.
    """
    blocs = []
    for table in tables:
        entete = f"### {table.qualified}  (~{table.rows:,} lignes)".replace(",", " ")
        lignes = [entete]
        if table.description:
            lignes.append(table.description)
        for colonne in table.columns:
            texte = f"- {colonne.name} {colonne.type.lower()}"
            if colonne.description:
                texte += f" : {colonne.description}"
            lignes.append(texte)
        blocs.append("\n".join(lignes))
    return "\n\n".join(blocs)
