"""Entrepot de SERVICE : ce que la demo publique telecharge au lieu de le construire.

POURQUOI. La demo tourne sur un conteneur gratuit (Streamlit Community Cloud)
qui s'endort, redemarre a chaque deploiement, et n'a ni la memoire ni le temps
de reconstruire l'entrepot. En decembre 2026, avec 109 jours de lac, cette
reconstruction prenait plus de trente minutes : un recruteur qui ouvrait le
lien voyait un sablier. Le travail lourd appartient au collecteur, qui
dispose de 16 Go et de tout son temps. La demo, elle, ne doit que lire.

CE QUE CONTIENT L'ENTREPOT DE SERVICE. Toutes les tables du schema `marts`,
copiees telles quelles, a deux exceptions : les tables detaillees
`fct_aircraft_positions` (une ligne par appareil et par releve) et
`fct_flights` (une ligne par vol) ne gardent que leurs `jours` derniers
jours. A elles deux, elles font l'essentiel du volume (37 et 11 millions de
lignes) alors que la demo n'en lit que la periode recente ; toutes les tables
agregees, elles, couvrent l'historique entier. Les schemas `staging` et `intermediate`, internes a dbt,
ne sont pas copies. S'y ajoute `journal.editions` : les editions du Journal du
ciel, dont l'original vit sur le bucket (voir src/skytrace/agent/journal.py),
et `pipeline.passages` : les derniers passages de la collecte, une ligne par
execution (voir src/skytrace/passages.py), et le schema `prevision` : les
previsions du trafic archivees, la derniere avec son backtest, et la serie
observee recente pour les juger (voir src/skytrace/prevision.py).

COMMENT IL EST PUBLIE, POUR QUE LA DEMO NE LISE JAMAIS UN FICHIER A MOITIE
ECRIT. Le fichier est televerse sous un nom unique, horodate ; le manifeste
qui le designe n'est ecrit qu'ensuite. Un lecteur suit le manifeste : il voit
l'ancien fichier ou le nouveau, jamais un melange. Le manifeste porte
l'empreinte SHA-256 du fichier, verifiee apres telechargement : un fichier
tronque par une coupure reseau est rejete au lieu d'etre ouvert.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from skytrace.logging_conf import get_logger

if TYPE_CHECKING:
    from pyarrow.fs import FileSystem

    from skytrace.config import Settings

logger = get_logger(__name__)

#: Prefixe des objets de service dans le bucket (hors du lac brut `raw/`).
PREFIXE = "service"
MANIFESTE = f"{PREFIXE}/manifeste.json"

#: Jours de positions detaillees conserves. Mesure du 5 decembre 2026 : 345 Mo
#: pour 7 jours (3,7 millions de positions), 567 Mo pour 14. Une semaine couvre
#: ce que la demo montre au niveau du releve (carte, series recentes,
#: ponctualite) ; au-dela, les tables agregees prennent le relais.
JOURS_PAR_DEFAUT = 7

#: Versions gardees sur le bucket : la courante et la precedente, au cas ou un
#: lecteur serait en train de telecharger celle que l'on remplace.
VERSIONS_GARDEES = 2

TABLE_DETAILLEE = "fct_aircraft_positions"

#: Tables reduites a leurs derniers jours, et la colonne qui les date. La date
#: de reference est le maximum de CHAQUE table : les deux restent alignees sur
#: le dernier releve, meme si l'entrepot n'a pas ete mis a jour depuis.
TABLES_DATEES = {
    TABLE_DETAILLEE: "snapshot_at",
    "fct_flights": "last_seen",
    "fct_open_positions": "heure",
}
_BLOC = 8 * 1024 * 1024
_IDENTIFIANT = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_CLE = re.compile(rf"{PREFIXE}/skytrace-[0-9]{{8}}T[0-9]{{6}}Z\.duckdb")
_SHA = re.compile(r"[0-9a-f]{64}")


def _identifiant(nom: str) -> str:
    """Nom de table admis dans une requete, ou ValueError.

    Les noms viennent du catalogue de DuckDB, pas d'un visiteur. Ils sont
    neanmoins valides strictement avant d'etre places dans du SQL : une table
    au nom inattendu fait echouer la publication au lieu d'etre interpolee.
    """
    if not _IDENTIFIANT.fullmatch(nom):
        raise ValueError(f"nom de table inattendu : {nom!r}")
    return nom


# ---------------------------------------------------------------------------
# Construction (cote collecteur)
# ---------------------------------------------------------------------------
def _copier_la_serie_observee(connexion) -> None:
    """Ecrit `prevision.observe` a partir de l'entrepot attache sous `source`."""
    import duckdb

    # La serie que la prevision cherche a predire, heure par heure : la
    # demo y compare les previsions publiees, une fois l'heure passee.
    from skytrace import prevision

    connexion.execute("create schema prevision")
    try:
        connexion.execute(
            "create table prevision.observe as "
            "select date_trunc('hour', snapshot_at) as heure, median(en_vol) as en_vol "
            "from (select snapshot_at, count(*) filter ("
            "  where flight_phase <> 'sol' and not is_position_stale) as en_vol "
            "  from source.marts.fct_aircraft_positions where ingestion_region = 'world' "
            "  and snapshot_at > (select max(snapshot_at) "
            "  from source.marts.fct_aircraft_positions) - to_days(cast(? as integer)) "
            "  group by snapshot_at) group by 1 order by 1",
            [prevision.OBSERVE_JOURS],
        )
    except duckdb.Error as exc:
        # Un supplement : son absence ne prive pas la demo du reste.
        logger.warning("Serie observee non copiee : %s", exc)
        connexion.execute(
            "create or replace table prevision.observe (heure timestamptz, en_vol double)"
        )


def construire(
    source: Path,
    cible: Path,
    jours: int = JOURS_PAR_DEFAUT,
    editions: list[dict] | None = None,
    passages: list[dict] | None = None,
    previsions: list[dict] | None = None,
) -> dict:
    """Ecrit dans `cible` un entrepot de service tire de `source`. Rend un resume.

    `editions` : les editions du Journal du ciel, copiees dans
    `journal.editions` (une ligne par journee, l'edition en JSON).
    `passages` : les passages de la collecte, mis a plat dans `pipeline.passages`.
    `previsions` : les previsions archivees, de la plus ancienne a la plus recente.

    `source` n'est ouvert qu'en lecture. Les noms de tables viennent du
    catalogue de DuckDB, pas d'une entree exterieure ; ils sont tout de meme
    cites, par principe.
    """
    import duckdb

    from skytrace import prevision

    if jours < 1:
        raise ValueError("il faut garder au moins un jour de positions")
    cible.unlink(missing_ok=True)
    chemin_source = str(source).replace("'", "''")

    with duckdb.connect(str(cible)) as connexion:
        connexion.execute(f"attach '{chemin_source}' as source (read_only)")
        tables = [
            _identifiant(ligne[0])
            for ligne in connexion.execute(
                "select table_name from duckdb_tables() "
                "where database_name = 'source' and schema_name = 'marts' order by 1"
            ).fetchall()
        ]
        if TABLE_DETAILLEE not in tables:
            raise ValueError(f"l'entrepot source n'a pas de table marts.{TABLE_DETAILLEE}")

        connexion.execute("create schema marts")
        for table in tables:
            origine = f'source.marts."{table}"'
            if table in TABLES_DATEES:
                colonne = _identifiant(TABLES_DATEES[table])
                connexion.execute(
                    f'create table marts."{table}" as select * from {origine} '  # noqa: S608
                    f'where "{colonne}" > (select max("{colonne}") from {origine}) '
                    f"- to_days(?)",
                    [jours],
                )
            else:
                connexion.execute(
                    f'create table marts."{table}" as select * from {origine}'  # noqa: S608
                )

        positions, dernier = connexion.execute(
            f'select count(*), max(snapshot_at) from marts."{TABLE_DETAILLEE}"'  # noqa: S608
        ).fetchone()
        _copier_la_serie_observee(connexion)
        connexion.execute("detach source")

        connexion.execute("create schema journal")
        connexion.execute("create table journal.editions (jour date primary key, edition varchar)")
        for edition in editions or []:
            connexion.execute(
                "insert or replace into journal.editions values (?, ?)",
                [edition["jour"], json.dumps(edition, ensure_ascii=False)],
            )
        from skytrace import passages as journal_des_passages

        colonnes = ", ".join(f"{nom} {genre}" for nom, genre in journal_des_passages.COLONNES)
        connexion.execute("create schema pipeline")
        connexion.execute(f"create table pipeline.passages ({colonnes})")
        lignes = [
            ligne
            for passage in passages or []
            if (ligne := journal_des_passages.ligne(passage)) is not None
        ]
        if lignes:
            # Seuls des `?` sont assembles : les valeurs passent en parametres.
            marques = ", ".join("?" for _ in journal_des_passages.COLONNES)
            requete = f"insert into pipeline.passages values ({marques})"  # noqa: S608
            connexion.executemany(requete, lignes)
        colonnes = ", ".join(f"{nom} {genre}" for nom, genre in prevision.POINTS)
        connexion.execute(f"create table prevision.points ({colonnes})")
        points = prevision.lignes_points(previsions or [])
        if points:
            # Seuls des `?` sont assembles : les valeurs passent en parametres.
            marques = ", ".join("?" for _ in prevision.POINTS)
            requete = f"insert into prevision.points values ({marques})"  # noqa: S608
            connexion.executemany(requete, points)
        connexion.execute(
            "create table prevision.derniere (emise_le timestamptz, document varchar)"
        )
        if previsions:
            derniere = previsions[-1]
            connexion.execute(
                "insert into prevision.derniere values (?, ?)",
                [derniere.get("emise_le"), json.dumps(derniere, ensure_ascii=False)],
            )
        connexion.execute("checkpoint")

    return {
        "tables": len(tables),
        "positions_detaillees": int(positions),
        "jours_detail": jours,
        "dernier_releve": dernier.isoformat() if dernier else None,
        "editions_journal": len(editions or []),
        "passages": len(lignes),
        "previsions": len(previsions or []),
    }


def empreinte(chemin: Path) -> str:
    sha = hashlib.sha256()
    with chemin.open("rb") as flux:
        while bloc := flux.read(_BLOC):
            sha.update(bloc)
    return sha.hexdigest()


def _stockage(settings: Settings) -> tuple[FileSystem, str]:
    """Systeme de fichiers et racine : le bucket R2, ou le dossier de donnees local."""
    if settings.uses_r2:
        from skytrace.storage import _s3_filesystem

        return _s3_filesystem(settings), settings.r2_bucket or ""
    from pyarrow.fs import LocalFileSystem

    racine = settings.resolved_data_dir
    (racine / PREFIXE).mkdir(parents=True, exist_ok=True)
    return LocalFileSystem(), racine.as_posix()


def publier(
    settings: Settings,
    source: Path | None = None,
    *,
    jours: int = JOURS_PAR_DEFAUT,
    maintenant: datetime | None = None,
) -> dict:
    """Construit, televerse puis designe le nouvel entrepot de service. Rend le manifeste."""
    source = source or settings.resolved_duckdb_path
    fs, racine = _stockage(settings)
    horodatage = (maintenant or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    cle = f"{PREFIXE}/skytrace-{horodatage}.duckdb"

    with tempfile.TemporaryDirectory() as dossier:
        fichier = Path(dossier) / "service.duckdb"
        resume = construire(
            source, fichier, jours, _editions(settings), _passages(settings), _previsions(settings)
        )
        manifeste = {
            "cle": cle,
            "sha256": empreinte(fichier),
            "octets": fichier.stat().st_size,
            "construit_le": (maintenant or datetime.now(UTC)).isoformat(),
            **resume,
        }
        with fichier.open("rb") as entree, fs.open_output_stream(f"{racine}/{cle}") as sortie:
            while bloc := entree.read(_BLOC):
                sortie.write(bloc)

    # Le manifeste EN DERNIER : avant cette ligne, aucun lecteur ne connait
    # le nouveau fichier.
    with fs.open_output_stream(
        f"{racine}/{MANIFESTE}", metadata={"Content-Type": "application/json"}
    ) as sortie:
        sortie.write(json.dumps(manifeste, indent=2).encode("utf-8"))

    _elaguer(fs, racine, garder=cle)
    logger.info(
        "Entrepot de service publie : %s (%.0f Mo, %d positions detaillees sur %d jours)",
        cle,
        manifeste["octets"] / 1e6,
        manifeste["positions_detaillees"],
        jours,
    )
    return manifeste


def _editions(settings: Settings) -> list[dict]:
    """Les editions du Journal du ciel ; aucune si l'archive est illisible.

    Le journal est un supplement : son absence ne doit jamais empecher de
    publier les donnees.
    """
    from skytrace.agent import journal

    try:
        return journal.lire_editions(settings)
    except Exception as exc:  # noqa: BLE001 - le journal ne bloque pas la publication
        logger.warning("Editions du journal illisibles, publiees sans elles : %s", exc)
        return []


def _passages(settings: Settings) -> list[dict]:
    """Les derniers passages de la collecte ; aucun si le journal est illisible."""
    from skytrace import passages

    try:
        return passages.lire(settings)
    except Exception as exc:  # noqa: BLE001 - le journal ne bloque pas la publication
        logger.warning("Passages illisibles, publies sans eux : %s", exc)
        return []


def _previsions(settings: Settings) -> list[dict]:
    """Les previsions archivees ; aucune si l'archive est illisible."""
    from skytrace import prevision

    try:
        return prevision.lire(settings)
    except Exception as exc:  # noqa: BLE001 - la prevision ne bloque pas la publication
        logger.warning("Previsions illisibles, publiees sans elles : %s", exc)
        return []


def _elaguer(fs: FileSystem, racine: str, *, garder: str) -> None:
    """Supprime les anciennes versions, sauf les VERSIONS_GARDEES plus recentes."""
    from pyarrow.fs import FileSelector, FileType

    versions = sorted(
        info.path
        for info in fs.get_file_info(FileSelector(f"{racine}/{PREFIXE}"))
        if info.type == FileType.File and info.path.endswith(".duckdb")
    )
    a_garder = set(versions[-VERSIONS_GARDEES:]) | {f"{racine}/{garder}"}
    for chemin in versions:
        if chemin not in a_garder:
            try:
                fs.delete_file(chemin)
            except OSError as exc:  # l'elagage ne doit jamais faire echouer la publication
                logger.warning("Ancienne version non supprimee (%s) : %s", chemin, exc)


# ---------------------------------------------------------------------------
# Telechargement (cote tableau de bord)
# ---------------------------------------------------------------------------
def lire_manifeste(settings: Settings) -> dict | None:
    """Manifeste publie, ou None si aucun entrepot de service n'a encore ete publie.

    Une panne de lecture LEVE : la confondre avec « rien n'est publie » faisait
    reconstruire tout l'entrepot par le site, qui n'en a pas la memoire.
    """
    fs, racine = _stockage(settings)
    try:
        with fs.open_input_stream(f"{racine}/{MANIFESTE}") as flux:
            return json.loads(flux.read())
    except FileNotFoundError:
        return None


def telecharger(
    settings: Settings,
    destination: Path,
    avancement: Callable[[int, int], None] | None = None,
) -> str:
    """Met `destination` a jour depuis le manifeste. Rend "absent", "a_jour" ou "telecharge".

    Le fichier est telecharge a cote de la destination, verifie, puis mis en
    place par un renommage atomique : les connexions deja ouvertes finissent
    sur l'ancien fichier, les suivantes ouvrent le nouveau. Une empreinte
    fausse leve `ValueError` et laisse l'ancien fichier en place.

    `avancement(recu, total)`, en octets, est appele a chaque bloc ecrit. Le
    total vient du manifeste ; il vaut 0 s'il n'y figure pas.
    """
    manifeste = lire_manifeste(settings)
    if manifeste is None:
        return "absent"
    # Le manifeste est une donnee lue sur le reseau : sa cle doit avoir la
    # forme que `publier` ecrit, rien d'autre (pas de chemin arbitraire).
    if not _CLE.fullmatch(str(manifeste.get("cle", ""))) or not _SHA.fullmatch(
        str(manifeste.get("sha256", ""))
    ):
        raise ValueError("manifeste de service mal forme")

    marque = destination.with_name(destination.name + ".manifeste.json")
    if destination.exists() and marque.exists():
        try:
            if json.loads(marque.read_text(encoding="utf-8")).get("sha256") == manifeste["sha256"]:
                return "a_jour"
        except (ValueError, OSError):
            pass  # marque illisible : on retelecharge

    fs, racine = _stockage(settings)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporaire = destination.with_name(destination.name + ".telechargement")
    sha = hashlib.sha256()
    recu, total = 0, int(manifeste.get("octets") or 0)
    try:
        with (
            fs.open_input_stream(f"{racine}/{manifeste['cle']}") as entree,
            temporaire.open("wb") as sortie,
        ):
            while bloc := entree.read(_BLOC):
                sha.update(bloc)
                sortie.write(bloc)
                recu += len(bloc)
                if avancement is not None:
                    avancement(recu, total)
        if sha.hexdigest() != manifeste["sha256"]:
            raise ValueError(
                f"empreinte inattendue pour {manifeste['cle']} : fichier tronque ou altere"
            )
        os.replace(temporaire, destination)
    finally:
        temporaire.unlink(missing_ok=True)

    marque.write_text(json.dumps(manifeste), encoding="utf-8")
    logger.info("Entrepot de service telecharge : %s", manifeste["cle"])
    return "telecharge"


#: Apres un echec, une nouvelle tentative est permise au bout de ce delai.
REESSAI_S = 10.0


class TelechargementDeFond:
    """Tient l'entrepot du tableau de bord a jour SANS faire attendre un visiteur.

    POURQUOI. Le tableau de bord verifiait le manifeste au debut de chaque
    page. Toutes les dix minutes, le premier visiteur tombait sur la
    verification ; une fois par heure, apres chaque publication, il attendait
    le telechargement entier (342 Mo en decembre 2026) avant de voir quoi que
    ce soit, et les visiteurs arrives pendant ce temps avec lui.

    Desormais la verification part dans un fil a part : la page sert tout de
    suite le fichier en place, et le nouveau prend sa place par un renommage
    atomique (voir `telecharger`). La veille du tableau de bord voit la
    version changer et redessine la page.

    Un seul fil a la fois, et pas plus d'une verification par `intervalle_s` :
    cent visiteurs simultanes ne declenchent qu'une lecture du manifeste.
    """

    def __init__(
        self,
        telecharger: Callable[[], str],
        intervalle_s: float,
        horloge: Callable[[], float] = time.monotonic,
    ) -> None:
        self._telecharger = telecharger
        self._intervalle_s = intervalle_s
        self._horloge = horloge
        self._verrou = threading.Lock()
        self._fil: threading.Thread | None = None
        self._derniere: float | None = None
        #: Resultat de la derniere verification : "absent", "a_jour" ou
        #: "telecharge" ; None tant qu'aucune n'a abouti.
        self.etat: str | None = None
        #: Cause du dernier echec, None si la derniere verification a abouti.
        self.erreur: str | None = None
        #: Octets recus et attendus du telechargement en cours, pour l'affichage.
        self.recu = 0
        self.total = 0

    @property
    def en_cours(self) -> bool:
        """Vrai tant qu'un fil verifie ou telecharge."""
        fil = self._fil
        return fil is not None and fil.is_alive()

    def noter(self, recu: int, total: int) -> None:
        """A passer a `telecharger` : garde l'avancement du fil en cours."""
        self.recu, self.total = recu, total

    def demander(self) -> bool:
        """Lance une verification si l'intervalle est ecoule. Ne bloque jamais.

        Rend True si un fil vient d'etre lance.
        """
        with self._verrou:
            if self._fil is not None and self._fil.is_alive():
                return False
            maintenant = self._horloge()
            if self._derniere is not None and maintenant - self._derniere < self._intervalle_s:
                return False
            self._derniere = maintenant
            self.recu = self.total = 0
            self._fil = threading.Thread(
                target=self._executer, name="telechargement-entrepot", daemon=True
            )
            self._fil.start()
            return True

    def attendre(self, delai_s: float | None = None) -> None:
        """Attend la fin de la verification en cours, s'il y en a une."""
        with self._verrou:
            fil = self._fil
        if fil is not None:
            fil.join(delai_s)

    def _executer(self) -> None:
        try:
            self.etat = self._telecharger()
            self.erreur = None
        except Exception as exc:  # noqa: BLE001 - un fil ne doit pas mourir en silence
            self.erreur = f"{type(exc).__name__}: {exc}"
            # Un hoquet de R2 ne doit pas laisser une page sans donnees deux
            # minutes : on pourra reessayer vite.
            self._derniere = self._horloge() - max(0.0, self._intervalle_s - REESSAI_S)
            logger.warning("Telechargement de l'entrepot de service impossible : %s", exc)
