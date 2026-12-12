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

Et le tout dans un PROCESSUS A PART, sans les cles du deploiement, dont la
memoire est surveillee de l'exterieur : celle que DuckDB ne compte pas
(`repeat('a', 1000000000)`) emporterait sinon le site. Voir `isole.py`.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa

from skytrace.agent import isole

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
SESSION_MEMORY_LIMIT = "512MB"
SESSION_THREADS = 2

#: Memoire RESIDENTE au-dela de laquelle le processus de la requete est tue.
#: Au-dessus de la limite de DuckDB, qui doit avoir le temps de refuser
#: proprement une requete seulement trop gourmande.
PROCESSUS_OCTETS_MAX = 750_000_000

#: Taille d'un resultat. Le visiteur en lit quelques ecrans, le modele moins.
RESULTAT_OCTETS_MAX = 16_000_000

#: Temps accorde au demarrage du processus, en plus du delai de la requete.
DEMARRAGE_SECONDES = 15.0

#: Une requete a la fois, tous visiteurs confondus ; les autres attendent leur
#: tour. Le conteneur de la demo tient le site ET un plafond, pas plusieurs.
PLACES = threading.BoundedSemaphore(1)

#: Les petites bases en memoire du site (analyse, conversion) : sans reglage,
#: DuckDB lancerait un fil par coeur de la machine hote a chaque appel.
PETITE_BASE = {"memory_limit": "256MB", "threads": 1}

MESSAGE_MEMOIRE = (
    "Mémoire insuffisante pour cette requête. Agréger avant de joindre, ou restreindre la période."
)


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
        raise UnsafeQueryError("Requête vide.")

    texte = sql.strip()
    # Un point-virgule final est une habitude d'ecriture, pas une seconde
    # instruction. Les autres sont examines par le parseur.
    while texte.endswith(";"):
        texte = texte[:-1].rstrip()

    if len(texte) > MAX_QUERY_CHARS:
        raise UnsafeQueryError(
            f"Requête trop longue ({len(texte)} caractères, maximum {MAX_QUERY_CHARS})."
        )

    with duckdb.connect(config=PETITE_BASE) as analyseur:
        brut = analyseur.execute("select json_serialize_sql(?)", [texte]).fetchone()[0]
    analyse = json.loads(brut)

    if analyse.get("error"):
        raise UnsafeQueryError(
            "Seules les requêtes de lecture (SELECT, WITH ... SELECT) sont "
            f"autorisées. Détail du parseur : {analyse.get('error_message', 'inconnu')}"
        )
    if len(analyse.get("statements", [])) != 1:
        raise UnsafeQueryError("Une seule instruction par appel.")
    return texte


def memoire_residente(processus: subprocess.Popen) -> int | None:
    """Octets occupes par le processus, ou None si on ne sait pas le lire."""
    try:
        if sys.platform == "win32":
            return _memoire_windows(int(processus._handle))
        with open(f"/proc/{processus.pid}/status", encoding="ascii", errors="replace") as statut:
            for ligne in statut:
                if ligne.startswith("VmRSS:"):
                    return int(ligne.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def _memoire_windows(poignee: int) -> int | None:
    import ctypes

    class Compteurs(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("defauts", ctypes.c_uint32)] + [
            (nom, ctypes.c_size_t) for nom in ("pic", "residente", "a", "b", "c", "d", "e", "f")
        ]

    compteurs = Compteurs()
    compteurs.cb = ctypes.sizeof(compteurs)
    lu = ctypes.windll.kernel32.K32GetProcessMemoryInfo(
        ctypes.c_void_p(poignee), ctypes.byref(compteurs), compteurs.cb
    )
    return int(compteurs.residente) if lu else None


def _environnement() -> dict[str, str]:
    """L'environnement de la requete : rien des cles ni des reglages du site."""
    utiles = ("SYSTEMROOT", "TEMP", "TMP", "LD_LIBRARY_PATH", "LANG")
    return {nom: os.environ[nom] for nom in utiles if nom in os.environ}


#: Les erreurs que le processus isole designe par un mot (voir `isole.py`).
MESSAGES_ISOLE = {
    "memoire": MESSAGE_MEMOIRE,
    "volume": "Résultat trop volumineux. Choisir moins de colonnes, ou agréger.",
}


def _executer(base: str, sql: str, delai: float) -> pd.DataFrame:
    """Le resultat de `sql`, calcule par un processus surveille (`isole.py`)."""
    demande = json.dumps(
        {
            "base": os.path.abspath(base),
            "sql": sql,
            "delai": delai,
            "memoire": SESSION_MEMORY_LIMIT,
            "fils": SESSION_THREADS,
            "octets": RESULTAT_OCTETS_MAX,
            "chemins": [os.path.abspath(p) for p in sys.path if p],
        }
    ).encode("utf-8")
    trop_long = QueryFailedError(
        f"Requête interrompue après {delai:g} s. "
        "Agréger davantage ou filtrer sur une période plus courte."
    )

    if not PLACES.acquire(timeout=delai + DEMARRAGE_SECONDES):
        raise QueryFailedError("Trop de requêtes en cours. Réessayer dans un instant.")
    try:
        # Sous Windows, le python d'un environnement virtuel n'est qu'un
        # lanceur : c'est son enfant qu'il faudrait surveiller.
        python = getattr(sys, "_base_executable", None) if sys.platform == "win32" else None
        processus = subprocess.Popen(  # noqa: S603 - notre interpreteur, notre script
            [python or sys.executable, "-I", "-W", "ignore", isole.__file__],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_environnement(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        fini, trop_gros = threading.Event(), threading.Event()

        def surveiller() -> None:
            while not fini.wait(0.02):
                if (memoire_residente(processus) or 0) > PROCESSUS_OCTETS_MAX:
                    trop_gros.set()
                    processus.kill()
                    return

        garde = threading.Thread(target=surveiller, daemon=True)
        garde.start()
        try:
            sortie, _ = processus.communicate(demande, timeout=delai + DEMARRAGE_SECONDES)
        except subprocess.TimeoutExpired:
            raise trop_long from None
        finally:
            fini.set()
            # La page du visiteur peut avoir ete coupee en route : aucune
            # requete ne survit a celui qui l'a posee.
            if processus.poll() is None:
                with contextlib.suppress(OSError):
                    processus.kill()
            garde.join()
            processus.wait()
            processus.stdout.close()
    except OSError as exc:
        raise QueryFailedError("Exécution impossible pour le moment.") from exc
    finally:
        PLACES.release()

    if trop_gros.is_set():
        raise QueryFailedError(MESSAGE_MEMOIRE)
    return _lire_reponse(sortie, trop_long)


def _lire_reponse(sortie: bytes, trop_long: QueryFailedError) -> pd.DataFrame:
    """Le tableau rendu par le processus isole, ou l'erreur qu'il annonce."""
    entete, _, corps = sortie.partition(b"\n")
    try:
        reponse = json.loads(entete)
    except ValueError:
        # Tue par le systeme avant d'avoir repondu : presque toujours la memoire.
        raise QueryFailedError(MESSAGE_MEMOIRE) from None
    erreur = reponse["erreur"]
    if erreur == "delai":
        raise trop_long
    if erreur:
        raise QueryFailedError(
            MESSAGES_ISOLE.get(erreur) or reponse.get("message", "Requête impossible.")
        )

    with pa.ipc.open_stream(corps) as flux:
        table = flux.read_all()
    # DuckDB convertit, et non pyarrow : les types du tableau restent ceux que
    # rendait `execute(...).df()`.
    with duckdb.connect(config=PETITE_BASE) as conversion:
        conversion.execute("SET TimeZone = 'UTC'")
        return conversion.from_arrow(table).df()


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
        """La meme connexion fermee, DANS ce processus : pour le SQL du code seul."""
        if not self.database.exists():
            raise QueryFailedError(f"Entrepôt introuvable : {self.database.name}")
        return isole.ouvrir(str(self.database), memoire=SESSION_MEMORY_LIMIT, fils=SESSION_THREADS)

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

        if not self.database.exists():
            raise QueryFailedError(f"Entrepôt introuvable : {self.database.name}")
        debut = time.perf_counter()
        frame = _executer(str(self.database), enveloppe, self.timeout_seconds)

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
