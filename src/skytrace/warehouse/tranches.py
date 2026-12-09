"""Construction de la table de faits par tranches de temps.

POURQUOI. La premiere construction de `fct_aircraft_positions` lit tout
l'historique du lac en une seule instruction. Mesure le 18 septembre 2026, sur
11,8 millions de lignes : 4,4 Go de pic pour ce seul modele, et un echec
`Out of Memory` des que DuckDB est plafonne a 3 Go, meme avec le debordement
sur disque et `preserve_insertion_order = false`. Le besoin croit avec la
retention (180 jours), donc sans limite.

Sur un conteneur neuf, cette premiere construction a lieu a chaque
deploiement. C'est ce qui a rendu le tableau de bord inaccessible : la panne de
collecte du 5 au 15 septembre avait triplement gonfle le lac, et la correction
du test en echec a debloque un modele que celui-ci empechait jusque-la de
tourner.

CE QUE FAIT CE MODULE. Il decoupe l'historique en tranches de volume borne et
lance `dbt run` une fois par tranche, avec deux bornes :

  * `snapshot_limite` : ne garder que les lignes dont l'instant est anterieur ;
  * `lac_debut` / `lac_fin` : ne lire que les partitions Hive concernees.

La seconde borne compte autant que la premiere. Sans elle, chaque tranche
relirait le lac entier pour n'en garder qu'une part, et le temps total croitrait
comme le carre de l'historique.

La memoire ne depend plus que de la taille d'une tranche. La derniere tranche
n'est PAS construite ici : le `dbt build` qui suit la traite de facon
incrementale, en meme temps qu'il execute les tests.

CE QUE CE MODULE NE FAIT PAS. Il ne touche pas au chemin de collecte du
workflow : le runner GitHub dispose de 16 Go et n'a pas ce probleme aujourd'hui.
Le meme mur l'attend pourtant plus tard : 6,7 Go de pic mesures pour
11,8 millions de lignes, soit environ 125 jours de collecte horaire avant
de saturer 16 Go.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING

from skytrace.logging_conf import get_logger

if TYPE_CHECKING:
    from skytrace.config import Settings

logger = get_logger(__name__)

#: Volume de lac (Parquet compresse) par tranche, en octets.
#:
#: Le volume et non un nombre de jours, parce que les jours ne se valent pas :
#: du 5 au 14 septembre 2026 les reessais du workflow ecrivaient trois releves
#: par heure, et un jour pesait 36 Mo au lieu de 12. Mesure sous un plafond
#: DuckDB de 1,5 Go : des tranches de 112 Mo passent, une de 173 Mo echoue en
#: `Out of Memory`. Le budget garde une marge sous la premiere valeur.
#:
#: Plus petit, on multiplie les executions de dbt, dont chacune coute une
#: douzaine de secondes fixes (creation de la vue, qui lit les pieds de page de
#: tous les fichiers) sans rien gagner en memoire qui serve.
OCTETS_PAR_TRANCHE = 100 * 1000 * 1000

#: Table dont l'absence declenche la construction par tranches.
TABLE_DE_FAITS = ("marts", "fct_aircraft_positions")


@dataclass(frozen=True)
class Tranche:
    """Une fenetre de l'historique, avec les bornes a transmettre a dbt."""

    lac_debut: date | None
    """Premiere partition du lac a lire. `None` pour la toute premiere tranche."""

    lac_fin: date
    """Derniere partition a lire."""

    snapshot_limite: datetime
    """Borne EXCLUE : les lignes de cet instant ou plus tard appartiennent a la suite."""

    def variables(self) -> dict[str, str]:
        variables = {
            "lac_fin": self.lac_fin.isoformat(),
            "snapshot_limite": self.snapshot_limite.isoformat(),
        }
        if self.lac_debut is not None:
            variables["lac_debut"] = self.lac_debut.isoformat()
        return variables


def planifier(volumes: dict[date, int], budget_octets: int = OCTETS_PAR_TRANCHE) -> list[Tranche]:
    """Decoupe le lac en tranches d'un volume borne, SANS la derniere.

    `volumes` associe chaque date de partition au poids de ses fichiers.

    Fonction pure : c'est la que se trouvent les erreurs de bornes, donc c'est
    ce qui se teste.

    Les jours sont regroupes tant que le cumul reste sous le budget. Un jour qui
    le depasse a lui seul forme sa propre tranche : on ne coupe pas une
    partition, l'unite d'elagage du lac.

    La derniere tranche est laissee au `dbt build` qui suit : il la traite en
    incremental, et c'est lui qui execute les tests. L'inclure ici la
    construirait deux fois.

    Pourquoi ces bornes ne perdent aucune ligne : la partition `ingest_date=`
    est calculee depuis `snapshot_ts` lui-meme (`partition_key`, en UTC), et non
    depuis l'heure d'ecriture. Une ligne dont l'instant est le jour J est donc
    TOUJOURS dans la partition J. Une tranche qui garde les instants
    strictement anterieurs a minuit apres son dernier jour n'a besoin de lire
    que les partitions de ses propres jours, et la suivante commence a minuit.
    """
    if budget_octets < 1:
        raise ValueError("le budget d'une tranche doit etre positif")

    groupes: list[list[date]] = []
    poids = 0
    for jour in sorted(volumes):
        if groupes and poids + volumes[jour] <= budget_octets:
            groupes[-1].append(jour)
            poids += volumes[jour]
        else:
            groupes.append([jour])
            poids = volumes[jour]

    tranches = []
    for rang, groupe in enumerate(groupes[:-1]):
        dernier = groupe[-1]
        minuit = datetime(dernier.year, dernier.month, dernier.day, tzinfo=UTC) + timedelta(days=1)
        tranches.append(
            Tranche(
                lac_debut=None if rang == 0 else groupe[0],
                lac_fin=dernier,
                snapshot_limite=minuit,
            )
        )
    return tranches


def volumes_du_lac(settings: Settings) -> dict[date, int]:
    """Poids, en octets, des fichiers de chaque partition `ingest_date=` du lac.

    Le listing donne la taille de chaque objet : aucune lecture de donnees.
    """
    from collections import defaultdict

    from skytrace.storage import _date_from_key, _s3_filesystem

    if settings.uses_r2:
        from pyarrow.fs import FileSelector

        fs = _s3_filesystem(settings)
        prefixe = f"{settings.r2_bucket}/raw/opensky_states"
        try:
            fichiers = [
                (i.path, i.size) for i in fs.get_file_info(FileSelector(prefixe, recursive=True))
            ]
        except OSError:
            return {}
    else:
        base = settings.raw_dir / "opensky_states"
        fichiers = [(str(p), p.stat().st_size) for p in base.rglob("*.parquet")]

    volumes: dict[date, int] = defaultdict(int)
    for chemin, taille in fichiers:
        jour = _date_from_key(chemin)
        if chemin.endswith(".parquet") and jour and taille:
            volumes[jour] += taille
    return dict(volumes)


def faits_absents(settings: Settings) -> bool:
    """Vrai si l'entrepot n'existe pas encore ou n'a pas la table de faits.

    Une base verrouillee par un autre processus n'est PAS un entrepot vide : on
    repond faux, pour ne pas lancer une seconde construction par-dessus la
    premiere.
    """
    import duckdb

    chemin = settings.resolved_duckdb_path
    if not chemin.exists():
        return True
    try:
        with duckdb.connect(str(chemin), read_only=True) as connexion:
            n = connexion.execute(
                "select count(*) from information_schema.tables "
                "where table_schema = ? and table_name = ?",
                list(TABLE_DE_FAITS),
            ).fetchone()[0]
    except (duckdb.IOException, duckdb.ConnectionException):
        # Deux verrous distincts, meme reponse. Un autre PROCESSUS (le dbt en
        # cours) leve `IOException` ; une autre connexion du MEME processus,
        # ouverte avec une configuration differente, leve `ConnectionException`.
        return False
    return n == 0


def pre_remplir(
    settings: Settings,
    *,
    reconstruction_complete: bool = False,
    budget_octets: int = OCTETS_PAR_TRANCHE,
    env: dict[str, str] | None = None,
    timeout: int = 900,
    executer: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    """Construit la table de faits tranche par tranche. Rend le nombre de tranches.

    `reconstruction_complete` ajoute `--full-refresh` a la PREMIERE tranche
    seulement : la table est alors recreee avec la premiere, puis completee par
    les suivantes. Le `dbt build` qui suit ne doit surtout pas le repeter, sans
    quoi il reconstruirait tout d'un coup, ce que ce module existe pour eviter.

    Les tranches sont reprenables : chacune part du dernier instant charge.
    Une construction interrompue reprend la ou elle s'est arretee.
    """
    plan = planifier(volumes_du_lac(settings), budget_octets)
    if not plan:
        return 0

    settings.ensure_directories()
    environnement = {**os.environ, **settings.dbt_env(), **(env or {})}

    for rang, tranche in enumerate(plan, start=1):
        commande = [
            sys.executable,
            "-m",
            "dbt.cli.main",
            "run",
            # `+` : les vues amont sont recreees avec les bornes de la tranche.
            # Le rapprochement avions-aeroports suit la table de faits : lui
            # aussi incremental, sa premiere construction sur tout l'historique
            # remplissait le disque du runner (9 decembre 2026).
            "--select",
            "+fct_aircraft_positions +int_positions_near_airports",
            "--vars",
            json.dumps(tranche.variables()),
            "--project-dir",
            str(settings.dbt_project_dir),
            "--profiles-dir",
            str(settings.dbt_project_dir),
            "--target",
            settings.dbt_target,
        ]
        if reconstruction_complete and rang == 1:
            commande.append("--full-refresh")

        logger.info(
            "Tranche %d/%d : snapshots jusqu'a %s", rang, len(plan), tranche.snapshot_limite
        )
        executer(
            commande,
            env=environnement,
            cwd=str(settings.dbt_project_dir),
            check=True,
            timeout=timeout,
        )
    return len(plan)
