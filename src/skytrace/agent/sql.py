"""Bac a sable SQL de l'agent.

LE RISQUE. Donner a un modele de langage le droit d'executer du SQL, c'est
donner ce droit a quiconque ecrit dans la fenetre de discussion - et a tout
texte que le modele lit en chemin. Une requete n'a pas besoin d'etre un
`DROP TABLE` pour nuire : `select * from read_csv('.env')` est un SELECT
parfaitement valide, et il rendrait les cles R2 du deploiement.

LA DEFENSE, EN TROIS COUCHES INDEPENDANTES. Chacune suffirait presque seule ;
aucune n'est laissee seule.

1. Analyse syntaxique par DuckDB lui-meme (`json_serialize_sql`), qui ne sait
   serialiser qu'un SELECT : DDL, DML, PRAGMA, SET, ATTACH, COPY, EXPORT sont
   refuses avant toute execution, et une seule instruction est admise. Pas
   d'expression reguliere maison : un parseur maison se contourne, celui du
   moteur est par definition celui qui executera.
2. Connexion en lecture seule, avec `enable_external_access = false` : plus
   aucune lecture de fichier, d'URL ni d'extension. Ce reglage ne peut pas
   etre reactive par la session (DuckDB le refuse une fois la base ouverte).
3. Bornes d'execution : memoire, fils, delai (la requete est interrompue),
   nombre de lignes rendues. Une jointure cartesienne coute une erreur,
   pas le conteneur.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd

#: Longueur maximale d'une requete. Une requete legitime sur ces marts tient
#: en quelques centaines de caracteres ; au-dela, c'est un abus ou une boucle.
MAX_QUERY_CHARS = 6_000

#: Lignes rendues au plus. Le modele n'a pas a lire dix mille lignes pour
#: repondre : il doit agreger. Le plafond l'y oblige, et le lui dit.
DEFAULT_MAX_ROWS = 200

#: Delai d'une requete, en secondes. L'entrepot repond en moins d'une seconde
#: aux agregations usuelles sur onze millions de lignes.
DEFAULT_TIMEOUT_SECONDS = 20.0

#: Bornes du moteur pour une session d'agent. Volontairement basses : le
#: tableau de bord tourne dans le meme conteneur, et c'est lui qui compte.
SESSION_MEMORY_LIMIT = "768MB"
SESSION_THREADS = 2


class UnsafeQueryError(ValueError):
    """Requete refusee avant execution. Le message est destine au modele."""


class QueryFailedError(RuntimeError):
    """Requete admise mais en echec a l'execution (colonne, delai, memoire)."""


@dataclass
class QueryResult:
    sql: str
    frame: pd.DataFrame
    truncated: bool
    elapsed_ms: float
    columns: list[str] = field(default_factory=list)

    @property
    def row_count(self) -> int:
        return len(self.frame)


def validate(sql: str) -> str:
    """Rend la requete normalisee, ou leve `UnsafeQueryError` avec la raison.

    Le parseur utilise est celui de DuckDB, sur une base en memoire vide :
    analyser n'execute rien et ne touche pas a l'entrepot.
    """
    if not isinstance(sql, str) or not sql.strip():
        raise UnsafeQueryError("Requete vide.")

    texte = sql.strip()
    # Un point-virgule final est une habitude d'ecriture, pas une seconde
    # instruction. Les autres sont examines par le parseur.
    while texte.endswith(";"):
        texte = texte[:-1].rstrip()

    if len(texte) > MAX_QUERY_CHARS:
        raise UnsafeQueryError(
            f"Requete trop longue ({len(texte)} caracteres, maximum {MAX_QUERY_CHARS})."
        )

    with duckdb.connect() as analyseur:
        brut = analyseur.execute("select json_serialize_sql(?)", [texte]).fetchone()[0]
    analyse = json.loads(brut)

    if analyse.get("error"):
        raise UnsafeQueryError(
            "Seules les requetes de lecture (SELECT, WITH ... SELECT) sont "
            f"autorisees. Detail du parseur : {analyse.get('error_message', 'inconnu')}"
        )
    if len(analyse.get("statements", [])) != 1:
        raise UnsafeQueryError("Une seule instruction par appel.")
    return texte


class Sandbox:
    """Execute des requetes validees sur l'entrepot, sous bornes.

    Une connexion par requete : DuckDB n'autorise qu'un ecrivain, et la
    reconstruction de l'entrepot doit pouvoir le reprendre entre deux
    questions. Ouvrir une base en lecture seule coute quelques millisecondes.
    """

    def __init__(
        self,
        database: Path,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self.database = Path(database)
        self.max_rows = max_rows
        self.timeout_seconds = timeout_seconds

    def connect(self) -> duckdb.DuckDBPyConnection:
        if not self.database.exists():
            raise QueryFailedError(f"Entrepot introuvable : {self.database.name}")
        connection = duckdb.connect(
            str(self.database),
            read_only=True,
            config={
                "enable_external_access": False,
                # Une fonction inconnue declenchait l'installation automatique
                # d'une extension (httpfs pour `current_setting('s3_...')`).
                # L'acces externe coupe la faisait echouer ; on ne la tente
                # plus du tout.
                "autoinstall_known_extensions": False,
                "autoload_known_extensions": False,
                "allow_community_extensions": False,
                "allow_persistent_secrets": False,
                "memory_limit": SESSION_MEMORY_LIMIT,
                "threads": SESSION_THREADS,
            },
        )
        connection.execute("SET TimeZone = 'UTC'")
        # Plus aucun reglage modifiable pour le reste de la session.
        connection.execute("SET lock_configuration = true")
        return connection

    def run(self, sql: str, *, max_rows: int | None = None) -> QueryResult:
        requete = validate(sql)
        plafond = max_rows or self.max_rows
        # La requete est enveloppee plutot que modifiee : ajouter un LIMIT au
        # texte casserait les requetes qui en ont deja un, ou qui finissent
        # par une union. Une ligne de plus que le plafond suffit a savoir
        # s'il y a eu troncature. Le plafond est un entier du code, pas une
        # valeur recue. S608 : la seule partie variable est `requete`, qui
        # sort de `validate` (un SELECT unique, analyse par DuckDB).
        enveloppe = (
            "select * from (\n" + requete + "\n) as resultat limit " + str(plafond + 1)  # noqa: S608
        )

        debut = time.perf_counter()
        with self.connect() as connection:
            minuterie = threading.Timer(self.timeout_seconds, connection.interrupt)
            minuterie.start()
            try:
                frame = connection.execute(enveloppe).df()
            except duckdb.InterruptException as exc:
                raise QueryFailedError(
                    f"Requete interrompue apres {self.timeout_seconds:.0f} s. "
                    "Agreger davantage ou filtrer sur une periode plus courte."
                ) from exc
            except duckdb.OutOfMemoryException as exc:
                raise QueryFailedError(
                    "Memoire insuffisante pour cette requete. Agreger avant de joindre, "
                    "ou restreindre la periode."
                ) from exc
            except duckdb.Error as exc:
                raise QueryFailedError(f"{type(exc).__name__}: {exc}") from exc
            finally:
                minuterie.cancel()

        tronque = len(frame) > plafond
        if tronque:
            frame = frame.head(plafond)
        return QueryResult(
            sql=requete,
            frame=frame,
            truncated=tronque,
            elapsed_ms=(time.perf_counter() - debut) * 1000,
            columns=[str(c) for c in frame.columns],
        )


def frame_to_text(frame: pd.DataFrame, *, max_rows: int = 60, truncated: bool = False) -> str:
    """Rendu compact d'un resultat, pour le modele.

    Du CSV plutot que du JSON : deux a trois fois moins de jetons pour la
    meme information, et un format que le modele lit sans peine. Les
    flottants sont arrondis - six decimales de vitesse n'apprennent rien et
    coutent des jetons a chaque tour.
    """
    if frame.empty:
        return "(aucune ligne)"

    vue = frame.head(max_rows).copy()
    for colonne in vue.columns:
        serie = vue[colonne]
        if pd.api.types.is_float_dtype(serie):
            vue[colonne] = serie.round(3)
        elif pd.api.types.is_datetime64_any_dtype(serie):
            vue[colonne] = serie.dt.strftime("%Y-%m-%d %H:%M")

    texte = vue.to_csv(index=False, lineterminator="\n").strip()
    reste = len(frame) - len(vue)
    notes = []
    if reste > 0:
        notes.append(f"{reste} lignes supplementaires non affichees")
    if truncated:
        notes.append("resultat tronque au plafond de lignes : agreger davantage")
    if notes:
        texte += "\n(" + " ; ".join(notes) + ")"
    return texte
