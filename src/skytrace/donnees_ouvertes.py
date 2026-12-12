"""Données ouvertes : ce que la démo a le droit de republier, et rien d'autre.

LA LISTE EST FERMÉE. Une table n'est téléchargeable, ni interrogeable en
SQL, que si elle figure dans `TABLES` avec sa source et sa licence. Les
positions OpenSky n'y sont pas : leurs conditions interdisent de les
redistribuer (article 3(iii)). Ce qui y est :

  * le relevé ouvert adsb.lol, publié sous Open Database License ;
  * les aéroports OurAirports, versés au domaine public ;
  * les compagnies OpenFlights, publiées sous Open Database License.

ISOLER PLUTÔT QUE FILTRER. La console SQL n'interroge pas l'entrepôt de la
démo avec une liste de tables interdites : elle interroge une AUTRE base,
construite en n'y copiant que les tables de la liste. Une requête ne peut
pas atteindre ce qui n'existe pas dans le fichier qu'elle lit, quelle que
soit l'astuce de syntaxe. Les verrous du bac à sable (une seule instruction
SELECT vérifiée par le parseur, lecture seule, aucun accès aux fichiers ni au
réseau, délai, plafond de lignes) s'ajoutent à cette séparation.
"""

from __future__ import annotations

import io
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import duckdb
import pyarrow.parquet as pq

ODBL = "https://opendatacommons.org/licenses/odbl/1-0/"


@dataclass(frozen=True)
class TableOuverte:
    nom: str
    titre: str
    #: Pour le lecteur de la page ; le dictionnaire des colonnes vient de dbt.
    resume: str
    source: str
    source_url: str
    licence: str
    licence_url: str
    attribution: str
    #: Au-delà, le CSV pèserait des dizaines de mégaoctets : Parquet seul.
    csv: bool = True


TABLES: tuple[TableOuverte, ...] = (
    TableOuverte(
        nom="fct_open_zone_hourly",
        titre="Trafic visible par zone et par heure",
        resume=(
            "Combien d'appareils le réseau adsb.lol entend dans chacune des vingt zones, "
            "heure après heure. Une zone qui a répondu sans aucun avion vaut zéro ; une "
            "zone non interrogée n'a pas de ligne."
        ),
        source="adsb.lol",
        source_url="https://adsb.lol",
        licence="ODbL 1.0",
        licence_url=ODBL,
        attribution="© contributeurs adsb.lol, ODbL",
    ),
    TableOuverte(
        nom="fct_open_positions",
        titre="Positions relevées chaque heure (7 derniers jours)",
        resume=(
            "Un appareil par ligne et par heure : position, altitude, vitesse, type, "
            "indicatif. Les appareils dont le propriétaire a demandé la confidentialité "
            "(programmes FAA LADD et PIA) sont retirés avant toute écriture."
        ),
        source="adsb.lol",
        source_url="https://adsb.lol",
        licence="ODbL 1.0",
        licence_url=ODBL,
        attribution="© contributeurs adsb.lol, ODbL",
        csv=False,
    ),
    TableOuverte(
        nom="dim_airport",
        titre="Aérodromes du monde",
        resume=(
            "Tous les aérodromes recensés par OurAirports, des grands aéroports aux "
            "hélistations : codes OACI et IATA, position, altitude, pays, desserte régulière."
        ),
        source="OurAirports",
        source_url="https://ourairports.com/data/",
        licence="Domaine public",
        licence_url="https://ourairports.com/data/",
        attribution="OurAirports, domaine public",
    ),
    TableOuverte(
        nom="dim_airline",
        titre="Compagnies aériennes",
        resume=(
            "Les compagnies connues d'OpenFlights, par code OACI à trois lettres : "
            "nom, code IATA, pays, activité."
        ),
        source="OpenFlights",
        source_url="https://openflights.org/data.php",
        licence="ODbL 1.0",
        licence_url=ODBL,
        attribution="© OpenFlights, ODbL",
    ),
)
PAR_NOM = {t.nom: t for t in TABLES}


def table(nom: str) -> TableOuverte:
    """La table ouverte de ce nom, ou KeyError : rien hors de la liste."""
    return PAR_NOM[nom]


# ---------------------------------------------------------------------------
# La base isolée
# ---------------------------------------------------------------------------
def construire_base(entrepot: Path, cible: Path) -> dict[str, int]:
    """Copie dans `cible` les seules tables ouvertes présentes dans `entrepot`.

    Rend {table: lignes}. L'écriture passe par un fichier voisin renommé à la
    fin : un lecteur ne voit jamais une base à moitié copiée. Les noms placés
    dans le SQL viennent de `TABLES`, une constante du code.
    """
    cible.parent.mkdir(parents=True, exist_ok=True)
    provisoire = cible.with_name(f"{cible.stem}.{os.getpid()}.{threading.get_ident()}.tmp")
    provisoire.unlink(missing_ok=True)
    comptes: dict[str, int] = {}
    try:
        # Sans plafond, DuckDB vise 80 % de la memoire de la machine HOTE et
        # un fil par coeur : bien plus que le conteneur de la demo.
        with duckdb.connect(
            str(provisoire), config={"memory_limit": "400MB", "threads": 2}
        ) as connexion:
            connexion.execute("SET preserve_insertion_order = false")
            # ATTACH n'accepte pas de parametre lie. Le chemin vient de la
            # configuration, jamais d'un visiteur ; il est echappe par principe.
            chemin = str(entrepot).replace("'", "''")
            connexion.execute(f"attach '{chemin}' as entrepot (read_only)")
            presentes = {
                ligne[0]
                for ligne in connexion.execute(
                    "select table_name from duckdb_tables() "
                    "where database_name = 'entrepot' and schema_name = 'marts'"
                ).fetchall()
            }
            for t in TABLES:
                if t.nom not in presentes:
                    continue
                connexion.execute(
                    f'create table main."{t.nom}" as select * from entrepot.marts."{t.nom}"'  # noqa: S608
                )
                (comptes[t.nom],) = connexion.execute(
                    f'select count(*) from main."{t.nom}"'  # noqa: S608
                ).fetchone()
            connexion.execute("detach entrepot")
        os.replace(provisoire, cible)
    finally:
        provisoire.unlink(missing_ok=True)
    return comptes


def lecture(base: Path | str) -> duckdb.DuckDBPyConnection:
    """Une lecture seule de la base isolee, pour TOUT le code de la page.

    DuckDB refuse deux configurations differentes sur un meme fichier dans un
    meme processus : le telechargement d'un visiteur faisait tomber la page du
    suivant quand chacun ouvrait la base a sa facon. Une seule porte, donc.
    """
    connexion = duckdb.connect(
        str(base),
        read_only=True,
        config={"enable_external_access": False, "threads": 2, "memory_limit": "400MB"},
    )
    connexion.execute("SET TimeZone = 'UTC'")
    return connexion


def colonnes(base: Path, nom: str) -> list[tuple[str, str]]:
    """(colonne, type) d'une table ouverte, dans l'ordre de la table."""
    table(nom)
    with lecture(base) as connexion:
        return connexion.execute(
            "select column_name, data_type from duckdb_columns() "
            "where table_name = ? order by column_index",
            [nom],
        ).fetchall()


def exporter(base: Path, nom: str, format_: str) -> bytes:
    """La table entière en Parquet ou en CSV. Seules les tables de la liste."""
    t = table(nom)
    if format_ not in ("parquet", "csv") or (format_ == "csv" and not t.csv):
        raise ValueError(f"format non proposé pour {nom} : {format_}")
    with lecture(base) as connexion:
        # `to_arrow_table` et non `fetch_arrow_table`, retire de DuckDB 2.0 :
        # l'export tombait au clic, et la CI etait rouge depuis le 6 decembre.
        donnees = connexion.execute(f'select * from main."{t.nom}"').to_arrow_table()  # noqa: S608
    tampon = io.BytesIO()
    if format_ == "parquet":
        pq.write_table(donnees, tampon, compression="zstd")
    else:
        donnees.to_pandas().to_csv(tampon, index=False)
    return tampon.getvalue()


# ---------------------------------------------------------------------------
# Dictionnaire
# ---------------------------------------------------------------------------
def dictionnaire(dbt_project_dir: Path) -> dict[str, dict]:
    """Descriptions complètes des tables ouvertes, tirées de `_marts.yml`.

    {table: {"description": str, "colonnes": {colonne: str}}}. Le
    catalogue de l'agent n'en garde que la première phrase ; ici le lecteur
    est humain et dispose de la place.
    """
    import yaml

    chemin = Path(dbt_project_dir) / "models" / "marts" / "_marts.yml"
    try:
        contenu = yaml.safe_load(chemin.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    resultat: dict[str, dict] = {}
    for modele in contenu.get("models") or []:
        if not isinstance(modele, dict) or modele.get("name") not in PAR_NOM:
            continue
        resultat[modele["name"]] = {
            "description": " ".join(str(modele.get("description") or "").split()),
            "colonnes": {
                str(c.get("name")): " ".join(str(c.get("description") or "").split())
                for c in modele.get("columns") or []
                if isinstance(c, dict) and c.get("name")
            },
        }
    return resultat


# ---------------------------------------------------------------------------
# Débit de la console
# ---------------------------------------------------------------------------
class Limiteur:
    """Seau à jetons partagé par tout le processus, sûr entre fils.

    Le plafond par session se contourne en rechargeant la page ; celui-ci
    non. Il protège la machine de la démo, pas un visiteur d'un autre.
    """

    def __init__(self, capacite: int, par_minute: float, horloge=time.monotonic) -> None:
        self.capacite = capacite
        self.debit_s = par_minute / 60
        self._horloge = horloge
        self._jetons = float(capacite)
        self._dernier = horloge()
        self._verrou = threading.Lock()

    def prendre(self) -> bool:
        with self._verrou:
            maintenant = self._horloge()
            self._jetons = min(
                self.capacite, self._jetons + (maintenant - self._dernier) * self.debit_s
            )
            self._dernier = maintenant
            if self._jetons < 1:
                return False
            self._jetons -= 1
            return True
