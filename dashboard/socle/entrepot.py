"""L'accès aux données : lire l'entrepôt, savoir s'il est prêt, le tenir à jour.

Toute requête du tableau de bord passe par `load`. Ce module ne construit
rien : voir `reconstruction` pour le lac local."""

from __future__ import annotations

import time

import duckdb
import pandas as pd
import streamlit as st

import memoire
from skytrace.warehouse.duck import WAREHOUSE_TIMEZONE
from socle import chargement
from socle.reconstruction import ensure_warehouse_built
from socle.reglages import LECTURE_DUCKDB, SETTINGS, logger


@st.cache_resource(show_spinner=False)
def gardien() -> memoire.Gardien:
    """Le gardien de la memoire, un seul pour tous les visiteurs."""
    memoire.regler_allocateur()
    return memoire.Gardien(st.cache_data.clear, logger)


@st.cache_data(ttl=90, show_spinner=False)
def load(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Exécute une requête sur l'entrepôt en lecture seule.

    `params` lie des valeurs aux marqueurs `?` de la requête. TOUTE valeur
    qui ne vient pas du code source doit passer par là plutôt que par une
    f-string : une apostrophe dans un libellé suffirait à casser la requête,
    et une valeur choisie ailleurs pourrait en changer le sens. Les
    paramètres sont un tuple pour rester hachables, donc compatibles avec le
    cache.

    Lecture seule volontairement : DuckDB n'autorise qu'un seul écrivain,
    et le tableau de bord ne doit jamais bloquer un run dbt en cours.

    Cache de 90 s : la donnée amont ne change qu'à chaque collecte (une heure au
    mieux), donc interroger DuckDB à chaque interaction de widget était du
    gaspillage pur - c'était la principale source de latence perçue.

    Le fuseau est force en UTC : DuckDB rend sinon les TIMESTAMPTZ dans le
    fuseau de la machine, et la page afficherait des heures locales sous
    des libellés "UTC".
    """
    with duckdb.connect(
        str(SETTINGS.resolved_duckdb_path), read_only=True, config=LECTURE_DUCKDB
    ) as connection:
        connection.execute(f"SET TimeZone = '{WAREHOUSE_TIMEZONE}'")
        return connection.execute(sql, list(params)).df()


#: Sans donnees a montrer, la page retente a ce rythme.
REESSAI_S = 15


def warehouse_is_ready() -> tuple[bool, str]:
    path = SETTINGS.resolved_duckdb_path
    if not path.exists():
        # Le chemin va au journal, pas au visiteur.
        logger.warning("Entrepôt introuvable : %s", path)
        return False, "Les données ne sont pas encore là."
    try:
        load("select 1 from marts.fct_aircraft_positions limit 1")
    except duckdb.IOException:
        return False, "Entrepôt verrouillé par une écriture en cours. Réessayer dans un instant."
    except duckdb.CatalogException:
        return False, "Les tables `marts` n'existent pas encore."
    return True, ""


#: Sur R2, le collecteur n'écrit pas dans git : Streamlit ne se redéploie
#: donc pas tout seul. Le dashboard reconstruit l'entrepôt depuis R2 à
#: intervalle régulier (le `bucket` temporel casse le cache).
REBUILD_INTERVAL_SECONDS = 600

#: Une verification du manifeste au plus toutes les deux minutes, quel que
#: soit le nombre de visiteurs : une lecture R2 de quelques centaines d'octets.
VERIFICATION_ENTREPOT_S = 120


@st.cache_resource
def telechargement_de_fond():
    """Le telechargeur partage par toutes les sessions (un seul fil a la fois)."""
    from skytrace.warehouse import service

    fond = service.TelechargementDeFond(
        lambda: service.telecharger(SETTINGS, SETTINGS.resolved_duckdb_path, avancement=fond.noter),
        intervalle_s=VERIFICATION_ENTREPOT_S,
    )
    return fond


@st.cache_resource
def _version_des_caches() -> dict:
    """Version de l'entrepot sur laquelle reposent les caches de requetes."""
    return {}


def version_des_donnees() -> int | None:
    """Empreinte de l'entrepôt en place : elle change quand un nouveau le remplace.

    Le téléchargement (`service.telecharger`) comme la reconstruction locale
    réécrivent le fichier ; les lectures du tableau de bord, en lecture seule,
    n'y touchent pas.
    """
    try:
        return SETTINGS.resolved_duckdb_path.stat().st_mtime_ns
    except OSError:
        return None


def assurer_entrepot() -> None:
    """Un entrepot a lire, sans faire attendre le visiteur s'il en existe deja un.

    Sur R2, la mise a jour part en tache de fond (voir
    `service.TelechargementDeFond`) : la page sert le fichier en place. On
    n'attend que s'il n'y a encore rien a montrer, au demarrage du conteneur.
    En local, c'est `ensure_warehouse_built` qui construit. Sur R2, jamais : si
    rien n'est encore lisible, la page le dit et reessaie d'elle-meme.
    """
    creneau = int(time.time() // REBUILD_INTERVAL_SECONDS)
    if not SETTINGS.uses_r2:
        with chargement.attente("Mise à jour des données"):
            ensure_warehouse_built(creneau)
        return

    fond = telechargement_de_fond()
    rien_a_montrer = not SETTINGS.resolved_duckdb_path.exists()
    fond.demander()
    chargement.suivre_le_telechargement(fond, attendre=rien_a_montrer)

    # Un nouvel entrepot est en place : les resultats mis en cache decrivent
    # l'ancien. Une seule session vide les caches, une fois par version.
    version = version_des_donnees()
    caches = _version_des_caches()
    if version is not None and caches.get("version") != version:
        if caches.get("version") is not None:
            st.cache_data.clear()
        caches["version"] = version


def attendre_des_donnees() -> None:
    """Rend la main quand la page a de quoi s'afficher, sinon l'arrête proprement.

    Sur un environnement neuf, l'entrepôt n'existe pas encore. Si la première
    tentative échoue, un fragment réessaie tout seul et relance la page dès
    que les données sont là.
    """
    try:
        assurer_entrepot()
    except Exception as exc:  # noqa: BLE001 - dégradation douce, pas de trace
        logger.exception("Construction de l'entrepôt impossible")
        st.warning(f"Entrepôt pas encore disponible ({type(exc).__name__}).")

    pret, message = warehouse_is_ready()
    if pret:
        return
    st.info(f"{message} La page réessaie toute seule, dans quelques secondes.")
    st.fragment(run_every=REESSAI_S)(_reessayer)()
    st.stop()


def _reessayer() -> None:
    try:
        assurer_entrepot()
    except Exception as exc:  # noqa: BLE001 - la tentative suivante dira
        logger.warning("Entrepôt toujours indisponible : %s", exc)
    if warehouse_is_ready()[0]:
        st.rerun()
