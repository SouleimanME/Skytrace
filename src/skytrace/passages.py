"""Journal des passages de la collecte : ce que chaque exécution a réellement fait.

POURQUOI UN JOURNAL ET PAS SEULEMENT `sante.json`. Le document de santé dit
l'état à l'instant de sa publication, et rien d'autre. Il ne répond pas aux
questions qui disent si un pipeline est tenu dans la durée : combien de
passages ont échoué cette semaine, et pourquoi ; depuis quand tel test dbt
rend un avertissement ; combien de crédits OpenSky il reste réellement. Pour
cela il faut garder une trace de chaque passage, réussi ou non.

CE QU'UN PASSAGE RETIENT. L'issue (le code de sortie de `skytrace pipeline`,
traduit), la durée, le relevé (écrit, sauté, absent) et son nombre
d'avions, les crédits OpenSky dépensés et ceux qui restent selon OpenSky
lui-même, et le compte rendu de dbt : modèles construits, tests passés, en
avertissement, en échec, et le nom des tests fautifs.

CE QU'IL NE RETIENT PAS. Aucun message d'erreur : il peut contenir une
adresse, un en-tête, un fragment de requête. Seul le TYPE d'une exception
est gardé. Le document est publié tel quel sur la démo.

OÙ IL VIT. Un fichier JSON par jour sous `pipeline/passages/` à la racine du
lac, à côté du journal et non sous `raw/` (ce n'est pas de la donnée
métier). Le fichier du jour est relu puis réécrit à chaque passage : R2 ne
sait pas ajouter à un objet, et la collecte n'a qu'un écrivain à la fois
(groupe de concurrence `collecte` du workflow).

UNE LIMITE ASSUMÉE. Un passage tué de l'extérieur (mémoire du runner,
délai de GitHub) ne consigne rien. Il se voit autrement : comme un trou
entre deux passages, et dans la ponctualité de la collecte.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from skytrace.config import Settings
from skytrace.logging_conf import get_logger

logger = get_logger(__name__)

PREFIXE = "pipeline/passages"

#: Fenêtre relue pour l'entrepôt de service : assez pour voir une tendance.
JOURS_PAR_DEFAUT = 30
#: Tests fautifs nommés au plus : au-delà, le compte suffit.
ECHECS_MAX = 10

#: Erreurs gardées avec leur message, au plus, et longueur de chaque message.
#:
#: Le 8 décembre 2026, la collecte a échoué six heures de suite sur un
#: « Out of Memory » de DuckDB. Le journal disait « 2 modèles en erreur » sans
#: dire lesquels ni pourquoi : les avertissements habituels remplissaient la
#: liste des tests fautifs, et les modèles n'y figuraient pas. Il a fallu lire
#: les journaux GitHub, réservés aux comptes connectés. Les erreurs ont
#: désormais leur propre liste, message compris, avant tout avertissement.
ERREURS_MAX = 5
MESSAGE_MAX = 200

#: Codes de sortie de `skytrace pipeline` (voir `commandes/codes.py`).
ISSUES = {0: "réussi", 1: "échec passager", 2: "quota épuisé", 3: "verdict de qualité"}

_DEPOT = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")


@dataclass
class Passage:
    """Ce qu'un passage a fait, rempli au fil de `skytrace pipeline`."""

    debut: datetime = field(default_factory=lambda: datetime.now(UTC))
    releve: str = "absent"  # écrit, sauté, absent
    avions: int | None = None
    credits_depenses: int = 0
    credits_restants: int | None = None


#: Le passage en cours, s'il y en a un : `cmd_ingest_states` y note son relevé.
en_cours: Passage | None = None


# ---------------------------------------------------------------------------
# Compte rendu dbt
# ---------------------------------------------------------------------------
def resume_dbt(chemin: Path) -> dict[str, Any] | None:
    """Les comptes de `run_results.json` ; rien si dbt n'est pas allé jusqu'au bout.

    Le fichier est effacé avant chaque build (voir `cmd_pipeline`) : son
    absence veut dire que dbt n'a rendu aucun compte, pas que tout va bien.
    """
    try:
        compte_rendu = json.loads(chemin.read_text(encoding="utf-8"))
        resultats = compte_rendu["results"]
    except (OSError, ValueError, KeyError, TypeError):
        return None

    comptes = {
        "modeles_ok": 0,
        "modeles_erreur": 0,
        "tests_ok": 0,
        "tests_avert": 0,
        "tests_echec": 0,
        "tests_erreur": 0,
        "ignores": 0,
    }
    echecs: list[str] = []
    erreurs: list[str] = []
    for resultat in resultats:
        morceaux = str(resultat.get("unique_id", "")).split(".")
        genre, statut = morceaux[0], resultat.get("status")
        if statut in {"error", "fail"} and len(erreurs) < ERREURS_MAX:
            nom = (
                morceaux[-2]
                if genre in {"test", "unit_test"} and len(morceaux) >= 3
                else morceaux[-1]
            )
            erreurs.append(f"{nom} : {_cause(resultat.get('message'))}")
        if statut == "skipped":
            comptes["ignores"] += 1
        elif genre in {"model", "seed", "snapshot"}:
            comptes["modeles_ok" if statut == "success" else "modeles_erreur"] += 1
        elif genre in {"test", "unit_test"}:
            cle = {"pass": "tests_ok", "warn": "tests_avert", "fail": "tests_echec"}
            comptes[cle.get(statut, "tests_erreur")] += 1
            if statut != "pass" and len(echecs) < ECHECS_MAX:
                # `test.<paquet>.<nom>.<empreinte>` : le nom est l'avant-dernier.
                echecs.append(morceaux[-2] if len(morceaux) >= 3 else morceaux[-1])
    duree = compte_rendu.get("elapsed_time")
    return comptes | {
        "duree_s": round(float(duree), 1) if isinstance(duree, int | float) else None,
        "tests_fautifs": echecs,
        "erreurs": erreurs,
    }


def _cause(message: Any) -> str:
    """La ligne qui dit POURQUOI, tirée du message d'erreur de dbt.

    dbt commence par « Runtime Error in model x (chemin) » : on le sait déjà.
    La cause est la ligne suivante, par exemple « Out of Memory Error: ... ».
    Les adresses sont retirées : le journal est affiché sur la démo publique.
    """
    lignes = [
        ligne.strip()
        for ligne in str(message or "").splitlines()
        if ligne.strip()
        and not re.match(r"^(Runtime|Database|Compilation) Error in ", ligne.strip())
    ]
    cause = re.sub(
        r"(?:s3|https?|gs|az)://\S+", "<adresse>", lignes[0] if lignes else "sans message"
    )
    return cause if len(cause) <= MESSAGE_MAX else cause[: MESSAGE_MAX - 1] + "…"


# ---------------------------------------------------------------------------
# Document d'un passage
# ---------------------------------------------------------------------------
def lien_execution(env: dict[str, str] | None = None) -> str | None:
    """L'adresse de l'exécution GitHub Actions, seulement si chaque morceau est sûr.

    Le lien est affiché sur la démo : on n'y met que ce qui a la forme
    attendue, jamais une valeur d'environnement brute.
    """
    env = os.environ if env is None else env
    depot, numero = env.get("GITHUB_REPOSITORY", ""), env.get("GITHUB_RUN_ID", "")
    serveur = env.get("GITHUB_SERVER_URL", "https://github.com")
    if serveur != "https://github.com" or not _DEPOT.fullmatch(depot) or not numero.isdigit():
        return None
    return f"https://github.com/{depot}/actions/runs/{numero}"


def document(
    passage: Passage,
    code: int,
    *,
    dbt: dict[str, Any] | None,
    exception: BaseException | None = None,
    fin: datetime | None = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    fin = fin or datetime.now(UTC)
    tentative = (os.environ if env is None else env).get("GITHUB_RUN_ATTEMPT", "")
    return {
        "debut": passage.debut.isoformat(timespec="seconds"),
        "fin": fin.isoformat(timespec="seconds"),
        "duree_s": round((fin - passage.debut).total_seconds(), 1),
        "code": code,
        "issue": "exception" if exception is not None else ISSUES.get(code, "échec"),
        "exception": type(exception).__name__ if exception is not None else None,
        "releve": passage.releve,
        "avions": passage.avions,
        "credits_depenses": passage.credits_depenses,
        "credits_restants": passage.credits_restants,
        "dbt": dbt,
        "execution": lien_execution(env),
        "tentative": int(tentative) if tentative.isdigit() else None,
    }


# ---------------------------------------------------------------------------
# Archive (R2, ou le dossier de données en local)
# ---------------------------------------------------------------------------
# Un fichier JSON par jour, liste de documents : relu puis réécrit à chaque
# ajout, R2 ne sachant pas ajouter à un objet. Sert aussi aux prévisions.
def cle(jour: date, prefixe: str = PREFIXE) -> str:
    return f"{prefixe}/{jour.isoformat()}.json"


def _lire_jour(fs, chemin: str) -> list[dict[str, Any]]:
    from pyarrow.fs import FileType

    if fs.get_file_info(chemin).type != FileType.File:
        return []
    with fs.open_input_stream(chemin) as flux:
        contenu = json.loads(flux.read())
    if not isinstance(contenu, list):
        raise ValueError("le fichier du jour n'est pas une liste de documents")
    return [p for p in contenu if isinstance(p, dict)]


def ajouter_au_jour(settings: Settings, prefixe: str, jour: date, doc: dict[str, Any]) -> str:
    """Ajoute un document au fichier de son jour, sous `prefixe`."""
    from skytrace.warehouse.service import _stockage

    fs, racine = _stockage(settings)
    fs.create_dir(f"{racine}/{prefixe}", recursive=True)
    chemin = f"{racine}/{cle(jour, prefixe)}"
    try:
        documents = _lire_jour(fs, chemin)
    except (OSError, ValueError) as exc:
        # Un fichier abîmé ne doit pas empêcher d'écrire les suivants.
        logger.warning("%s illisible, fichier recommencé : %s", chemin, exc)
        documents = []
    documents.append(doc)
    corps = json.dumps(documents, ensure_ascii=False, indent=1).encode("utf-8")
    with fs.open_output_stream(chemin, metadata={"Content-Type": "application/json"}) as sortie:
        sortie.write(corps)
    return chemin


def lire_jours(
    settings: Settings, prefixe: str, *, jours: int, aujourd_hui: date | None = None
) -> list[dict[str, Any]]:
    """Les documents des `jours` derniers jours sous `prefixe`, fichier par fichier."""
    from pyarrow.fs import FileSelector, FileType

    from skytrace.warehouse.service import _stockage

    motif = re.compile(rf"{re.escape(prefixe)}/(\d{{4}}-\d{{2}}-\d{{2}})\.json")
    fs, racine = _stockage(settings)
    limite = (aujourd_hui or datetime.now(UTC).date()) - timedelta(days=jours)
    documents: list[dict[str, Any]] = []
    for info in fs.get_file_info(FileSelector(f"{racine}/{prefixe}", allow_not_found=True)):
        relatif = info.path[len(racine) :].lstrip("/")
        m = motif.fullmatch(relatif)
        if info.type != FileType.File or not m or date.fromisoformat(m.group(1)) < limite:
            continue
        try:
            documents += _lire_jour(fs, info.path)
        except (OSError, ValueError) as exc:
            logger.warning("Documents illisibles, ignorés : %s (%s)", relatif, exc)
    return documents


def consigner(settings: Settings, doc: dict[str, Any]) -> str:
    """Ajoute un passage au fichier de son jour."""
    return ajouter_au_jour(settings, PREFIXE, datetime.fromisoformat(doc["debut"]).date(), doc)


def lire(
    settings: Settings, *, jours: int = JOURS_PAR_DEFAUT, aujourd_hui: date | None = None
) -> list[dict[str, Any]]:
    """Les passages des `jours` derniers jours, du plus ancien au plus récent."""
    passages = lire_jours(settings, PREFIXE, jours=jours, aujourd_hui=aujourd_hui)
    return sorted(passages, key=lambda p: str(p.get("debut", "")))


# ---------------------------------------------------------------------------
# Table de l'entrepôt de service
# ---------------------------------------------------------------------------
COLONNES = (
    ("debut", "timestamptz"),
    ("duree_s", "double"),
    ("issue", "varchar"),
    ("exception", "varchar"),
    ("releve", "varchar"),
    ("avions", "integer"),
    ("credits_depenses", "integer"),
    ("credits_restants", "integer"),
    ("modeles_ok", "integer"),
    ("modeles_erreur", "integer"),
    ("tests_ok", "integer"),
    ("tests_avert", "integer"),
    ("tests_echec", "integer"),
    ("tests_erreur", "integer"),
    ("dbt_duree_s", "double"),
    ("tests_fautifs", "varchar"),
    ("erreurs", "varchar"),
    ("execution", "varchar"),
)


def ligne(doc: dict[str, Any]) -> tuple[Any, ...] | None:
    """Une ligne de `pipeline.passages`, ou rien si le passage est inexploitable."""
    try:
        debut = datetime.fromisoformat(str(doc["debut"]))
    except (KeyError, ValueError):
        return None
    dbt = doc.get("dbt") if isinstance(doc.get("dbt"), dict) else {}

    def entier(valeur: Any) -> int | None:
        return (
            int(valeur)
            if isinstance(valeur, int | float) and not isinstance(valeur, bool)
            else None
        )

    def reel(valeur: Any) -> float | None:
        return (
            float(valeur)
            if isinstance(valeur, int | float) and not isinstance(valeur, bool)
            else None
        )

    fautifs = dbt.get("tests_fautifs") or []
    erreurs = dbt.get("erreurs") or []
    execution = doc.get("execution")
    return (
        debut,
        reel(doc.get("duree_s")),
        str(doc.get("issue") or "inconnue"),
        doc.get("exception") if isinstance(doc.get("exception"), str) else None,
        str(doc.get("releve") or "absent"),
        entier(doc.get("avions")),
        entier(doc.get("credits_depenses")),
        entier(doc.get("credits_restants")),
        entier(dbt.get("modeles_ok")),
        entier(dbt.get("modeles_erreur")),
        entier(dbt.get("tests_ok")),
        entier(dbt.get("tests_avert")),
        entier(dbt.get("tests_echec")),
        entier(dbt.get("tests_erreur")),
        reel(dbt.get("duree_s")),
        ", ".join(str(f) for f in fautifs if isinstance(f, str)) or None,
        " ; ".join(str(e) for e in erreurs if isinstance(e, str)) or None,
        execution
        if isinstance(execution, str) and execution.startswith("https://github.com/")
        else None,
    )
