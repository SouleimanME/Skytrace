"""Consommation de carburant par type d'avion et distance : guide EMEP/EEA 2023.

Quatrieme referentiel du projet, socle de l'indice carbone des compagnies.

LA SOURCE. Le guide europeen des inventaires d'emissions (EMEP/EEA, edition
2023, chapitre 1.A.3.a Aviation, annexe 1) publie, pour 283 types d'avions,
le carburant brule par un vol selon sa distance. Les valeurs viennent des
modeles d'EUROCONTROL : un cycle atterrissage-decollage (LTO, sous 3 000 ft)
et une phase montee-croisiere-descente (CCD) tabulee de 125 a 9 000 milles
nautiques. C'est la reference des inventaires nationaux europeens.

POURQUOI PAS OpenAP. Le prototype a d'abord utilise OpenAP (TU Delft). Face
a cette table, il s'ecartait de -36 % a +66 % selon les types, et donnait
aux A320neo 40 % de carburant en moins que les A320, contre 14 % ici et 15 a
20 % annonces par Airbus. Un ecart de modele de cette taille deciderait seul
du classement.

LES DROITS. La table est la propriete d'EUROCONTROL, diffusee par l'Agence
europeenne pour l'environnement. Elle est telechargee a la source et gardee
dans le lac ; le depot ne la republie pas, et le tableau de bord n'expose
que des indicateurs calcules, source citee.

LE FORMAT. Un classeur .xlsx, lu avec la bibliotheque standard (une archive
zip de fichiers XML) : rien n'y est execute, et l'archive est bornee en
taille avant d'etre ouverte.
"""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET  # noqa: S405 - XML d'une source publique, borne en taille
import zipfile

import httpx
import pyarrow as pa

from skytrace.config import Settings, get_settings
from skytrace.ingestion.fleet import IngestedReference
from skytrace.logging_conf import get_logger
from skytrace.storage import write_parquet

logger = get_logger(__name__)

EEA_URL = (
    "https://www.eea.europa.eu/en/analysis/publications/emep-eea-guidebook-2023/"
    "part-b-sectoral-guidance-chapters/1-energy/1-a-combustion/1-a-3-a-aviation.3/"
    "@@download/file"
)
EDITION = "EMEP/EEA 2023, 1.A.3.a Aviation, annexe 1, v1.5 (EUROCONTROL)"
CLE = "eea_carburant/carburant_par_type.parquet"
FEUILLE = "database"

#: Le classeur fait 0,8 Mo : au-dela de ces bornes, ce n'est plus lui.
TAILLE_MAX = 20 * 1024 * 1024
DECOMPRESSE_MAX = 100 * 1024 * 1024
TYPES_MIN = 100

#: En-tetes de la feuille `database` -> colonne du lac. Reperes par leur
#: libelle, pas par leur lettre : une colonne inseree ne decale rien.
EN_TETES = {
    "IMPACT ACFT ID": "type",
    "Engine Type": "moteur",
    "LTO or CCD": "phase",
    "ADES": "distance_nm",
    "FORECAST DURATION": "duree_j",
    "FORECAST FUEL BURNT KG": "carburant_kg",
}

SCHEMA = pa.schema(
    [
        pa.field("type", pa.string(), nullable=False),
        pa.field("moteur", pa.string()),
        pa.field("phase", pa.string(), nullable=False),
        pa.field("distance_nm", pa.float64()),
        pa.field("duree_h", pa.float64()),
        pa.field("carburant_kg", pa.float64(), nullable=False),
        pa.field("edition", pa.string(), nullable=False),
    ]
)

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_COLONNE = re.compile(r"[A-Z]+")


def _normaliser(texte: str | None) -> str:
    return " ".join((texte or "").split())


def _cellules(contenu: bytes, feuille: str) -> list[dict[str, str | None]]:
    """Lignes d'une feuille, cellule par lettre de colonne. Texte brut, rien d'execute."""
    with zipfile.ZipFile(io.BytesIO(contenu)) as archive:
        if sum(info.file_size for info in archive.infolist()) > DECOMPRESSE_MAX:
            raise ValueError("classeur EMEP/EEA : archive trop volumineuse une fois decompressee")
        noms = set(archive.namelist())
        classeur = ET.fromstring(archive.read("xl/workbook.xml"))  # noqa: S314
        liens = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))  # noqa: S314
        cibles = {lien.get("Id"): lien.get("Target", "") for lien in liens}
        chemins = {
            f.get("name"): "xl/" + cibles.get(f.get(_REL), "").lstrip("/").removeprefix("xl/")
            for f in classeur.iter(f"{_NS}sheet")
        }
        if feuille not in chemins or chemins[feuille] not in noms:
            raise ValueError(f"classeur EMEP/EEA : feuille {feuille!r} introuvable")
        partages: list[str] = []
        if "xl/sharedStrings.xml" in noms:
            chaines = ET.fromstring(archive.read("xl/sharedStrings.xml"))  # noqa: S314
            partages = [
                "".join(t.text or "" for t in si.iter(f"{_NS}t")) for si in chaines.iter(f"{_NS}si")
            ]
        racine = ET.fromstring(archive.read(chemins[feuille]))  # noqa: S314

    lignes = []
    for ligne in racine.iter(f"{_NS}row"):
        valeurs: dict[str, str | None] = {}
        for cellule in ligne.iter(f"{_NS}c"):
            colonne = _COLONNE.match(cellule.get("r", ""))
            valeur = cellule.find(f"{_NS}v")
            if colonne is None or valeur is None or valeur.text is None:
                continue
            texte = valeur.text
            if cellule.get("t") == "s":
                texte = partages[int(texte)]
            valeurs[colonne.group()] = texte
        lignes.append(valeurs)
    return lignes


def _nombre(texte: str | None) -> float | None:
    try:
        return float(texte) if texte not in (None, "") else None
    except ValueError:
        return None


def lire_classeur(contenu: bytes) -> pa.Table:
    """Table carburant du classeur EMEP/EEA : une ligne par type, phase et distance."""
    lignes = _cellules(contenu, FEUILLE)
    entete = next(
        (
            i
            for i, ligne in enumerate(lignes[:10])
            if any(_normaliser(v) == "IMPACT ACFT ID" for v in ligne.values())
        ),
        None,
    )
    if entete is None:
        raise ValueError("classeur EMEP/EEA : ligne d'en-tetes introuvable")
    colonnes = {}
    for lettre, libelle in lignes[entete].items():
        nom = _normaliser(libelle)
        for attendu, cible in EN_TETES.items():
            if nom.upper().startswith(attendu.upper()):
                colonnes.setdefault(cible, lettre)
    manquantes = set(EN_TETES.values()) - set(colonnes)
    if manquantes:
        raise ValueError(f"classeur EMEP/EEA : colonnes absentes {sorted(manquantes)}")

    sortie = []
    for ligne in lignes[entete + 1 :]:
        type_ = _normaliser(ligne.get(colonnes["type"])).upper()
        phase = _normaliser(ligne.get(colonnes["phase"])).upper()
        carburant = _nombre(ligne.get(colonnes["carburant_kg"]))
        if not type_ or phase not in {"LTO", "LTO-2", "CCD"} or carburant is None:
            continue
        duree_j = _nombre(ligne.get(colonnes["duree_j"]))
        sortie.append(
            {
                "type": type_,
                "moteur": _normaliser(ligne.get(colonnes["moteur"])).upper() or None,
                "phase": phase,
                "distance_nm": _nombre(ligne.get(colonnes["distance_nm"])),
                "duree_h": duree_j * 24 if duree_j is not None else None,
                "carburant_kg": carburant,
                "edition": EDITION,
            }
        )
    table = pa.Table.from_pylist(sortie, schema=SCHEMA)
    types = len(set(table["type"].to_pylist()))
    if types < TYPES_MIN:
        raise ValueError(f"classeur EMEP/EEA : {types} types seulement, {TYPES_MIN} attendus")
    return table


def ingest_carburant(
    settings: Settings | None = None,
    *,
    url: str = EEA_URL,
    http: httpx.Client | None = None,
) -> IngestedReference:
    """Telecharge le classeur EMEP/EEA et ecrit la table carburant dans le lac."""
    settings = settings or get_settings()
    settings.ensure_directories()
    owns_http = http is None
    http = http or httpx.Client(timeout=settings.request_timeout, follow_redirects=True)
    try:
        with http.stream("GET", url, follow_redirects=True) as reponse:
            reponse.raise_for_status()
            morceaux, taille = [], 0
            for morceau in reponse.iter_bytes():
                taille += len(morceau)
                if taille > TAILLE_MAX:
                    raise ValueError("classeur EMEP/EEA : telechargement trop volumineux")
                morceaux.append(morceau)
    finally:
        if owns_http:
            http.close()

    table = lire_classeur(b"".join(morceaux))
    result = write_parquet(CLE, table, settings)
    logger.info(
        "Carburant EMEP/EEA ecrit : %d lignes, %d types -> %s",
        table.num_rows,
        len(set(table["type"].to_pylist())),
        result.uri,
    )
    return IngestedReference(uri=result.uri, rows=table.num_rows)
