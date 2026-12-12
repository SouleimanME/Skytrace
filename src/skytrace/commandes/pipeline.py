"""Collecte puis transformation, en une commande : le passage horaire."""

from __future__ import annotations

import argparse
import subprocess

from skytrace.commandes.codes import CODE_ECHEC_PASSAGER, CODE_OK, CODE_VERDICT_QUALITE
from skytrace.commandes.collecte import cmd_ingest_airports, cmd_ingest_states
from skytrace.commandes.outils import cmd_dbt
from skytrace.config import get_settings
from skytrace.logging_conf import get_logger

logger = get_logger(__name__)


def cmd_pipeline(args: argparse.Namespace) -> int:
    """Enchaine ingestion + transformation, et consigne le passage quoi qu'il arrive.

    Le passage est consigne meme en cas d'echec ou d'exception : un journal
    qui ne garde que les reussites ne dirait rien de la tenue du pipeline.
    La consignation elle-meme ne peut jamais changer le code de sortie.
    """
    from skytrace import passages

    passages.en_cours = passage = passages.Passage()
    code, exception = CODE_ECHEC_PASSAGER, None
    try:
        code = _pipeline(args)
        return code
    except BaseException as exc:
        exception = exc
        raise
    finally:
        passages.en_cours = None
        _consigner_passage(passage, code, exception)


def _releve_recent(args: argparse.Namespace) -> bool:
    """Vrai si le lac a deja recu un releve dans les `--sauter-si-recent` minutes.

    POURQUOI. Le workflow rejoue `pipeline` quand il echoue. Or une tentative
    qui echoue a la transformation a DEJA ecrit son releve : la rejouer
    collectait un deuxieme puis un troisieme releve pour la meme heure. En
    decembre 2026, cela faisait soixante releves par jour au lieu de vingt-
    quatre, des credits OpenSky depenses pour rien et un lac gonfle d'autant,
    donc une transformation encore plus lourde.

    Une lecture impossible du lac ne doit pas empecher la collecte : on
    collecte alors, comme avant.
    """
    minutes = getattr(args, "sauter_si_recent", 0) or 0
    if minutes <= 0:
        return False
    from skytrace.storage import newest_snapshot_age_seconds

    try:
        age = newest_snapshot_age_seconds(get_settings())
    except Exception as exc:  # noqa: BLE001 - dans le doute, on collecte
        logger.warning("Fraicheur du lac illisible (%s) : collecte maintenue.", exc)
        return False
    return age is not None and age < minutes * 60


def _consigner_passage(passage, code: int, exception: BaseException | None) -> None:
    from skytrace import passages

    settings = get_settings()
    try:
        doc = passages.document(
            passage,
            code,
            dbt=passages.resume_dbt(settings.dbt_project_dir / "target" / "run_results.json"),
            exception=exception,
        )
        logger.info("Passage consigne -> %s", passages.consigner(settings, doc))
    except Exception as exc:  # noqa: BLE001 - le journal ne casse jamais la collecte
        logger.warning("Passage non consigne : %s", exc)


def _pipeline(args: argparse.Namespace) -> int:
    from skytrace import passages

    if _releve_recent(args):
        logger.info(
            "Releve de moins de %d min deja ecrit : collecte sautee.", args.sauter_si_recent
        )
        if passages.en_cours is not None:
            passages.en_cours.releve = "sauté"
    elif (code := cmd_ingest_states(args)) != 0:
        return code

    from skytrace.storage import object_age_seconds

    airports_age = object_age_seconds("ourairports/airports.parquet", get_settings())
    airports_stale = airports_age is None or airports_age > 86400
    # Absent ou vieux de plus d'un jour : (re)telecharge le referentiel.
    if (args.with_reference or airports_stale) and (code := cmd_ingest_airports(args)) != 0:
        return code

    # Qualite de l'air : dimension a evolution lente. On la rafraichit si elle
    # est absente ou perimee (plus de 6 h), pas a chaque cycle de 15/30 min -
    # les valeurs passees ne changent plus. Un echec ici n'interrompt pas le
    # pipeline : la source air quality est secondaire.
    _maybe_refresh_air_quality(get_settings())

    # Referentiels flotte (base aeronefs + compagnies) : evolution tres lente,
    # rafraichissement mensuel. Le telechargement de la base fait ~95 Mo, on
    # evite donc de le refaire a chaque cycle.
    _maybe_refresh_fleet(get_settings())

    # Carburant par type d'avion (EMEP/EEA) : la table change une fois par an.
    # Absente, ou vieille de trois mois : on la (re)telecharge. Secondaire :
    # sans elle, seul l'indice carbone attend le passage suivant.
    _maybe_refresh_carburant(get_settings())

    # Meteo des journees inhabituelles : lue AVANT le build, a partir des
    # ecarts de l'entrepot tel que l'execution precedente l'a laisse. Le
    # build qui suit les croise aussitot (fct_ecarts_meteo). Source
    # secondaire : un echec ne fait que repousser au passage suivant.
    _maybe_refresh_weather(get_settings())

    # Releve ouvert adsb.lol (licence ODbL) : la seule source que la page des
    # donnees ouvertes a le droit de republier. Secondaire : un echec ou un
    # quota atteint ne touche pas au releve OpenSky deja ecrit.
    _maybe_ingest_adsblol(get_settings())

    # Retention : borne le stockage (rester sous le palier gratuit R2).
    from skytrace.storage import prune_old_states

    settings = get_settings()
    try:
        prune_old_states(settings.retention_days, settings)
    except Exception as exc:  # noqa: BLE001 - la purge ne doit pas casser la collecte
        logger.warning("Retention ignoree : %s", exc)

    # Le compte rendu de la derniere execution est efface AVANT celle-ci. Sans
    # cela, un build qui echoue trop tot pour en ecrire un (lac injoignable,
    # erreur de compilation) laisserait lire celui de la veille : une coupure
    # reseau passerait pour un verdict de qualite, et le workflow cesserait de
    # reessayer precisement quand reessayer avait un sens.
    compte_rendu = settings.dbt_project_dir / "target" / "run_results.json"
    compte_rendu.unlink(missing_ok=True)

    # Entrepot neuf (runner ephemere sans cache) : la table de faits est
    # construite par tranches AVANT le build. Lue d'un coup, l'histoire entiere
    # ne tenait plus dans les 16 Go du runner a partir de decembre 2026 : trois
    # tentatives de 13 minutes, toutes tuees, a chaque heure. Le build qui suit
    # ne traite plus que la derniere tranche, en incremental.
    from skytrace.warehouse import tranches

    if tranches.faits_absents(settings):
        try:
            n = tranches.pre_remplir(settings)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            logger.error("Construction par tranches interrompue : %s", exc)
            return CODE_ECHEC_PASSAGER
        logger.info("Table de faits pre-remplie en %d tranche(s).", n)

    build_args = argparse.Namespace(dbt_args=["build"])
    code = cmd_dbt(build_args)
    if code == CODE_OK:
        return CODE_OK

    # L'ingestion a reussi : le snapshot est ecrit, les credits sont depenses.
    # Si ce qui a echoue est un VERDICT sur ces donnees, le rejouer ne fera que
    # recommencer la depense pour obtenir le meme verdict. On le dit au workflow
    # par le code de sortie, plutot que de le laisser deviner.
    verdicts = _verdicts_de_qualite(settings)
    if verdicts:
        logger.error(
            "Verdict de qualite sur des donnees deja ecrites : %s. "
            "Rejouer la collecte rendra le meme verdict ; corriger la donnee "
            "ou la regle.",
            ", ".join(verdicts),
        )
        return CODE_VERDICT_QUALITE
    return code


def _verdicts_de_qualite(settings) -> list[str]:
    """Tests dbt ayant rendu `fail` au dernier build, s'il y en a.

    dbt separe deux issues dans `run_results.json`, et cette separation est
    exactement celle qui nous manque :

      * `error` : l'execution n'a pas abouti (lac injoignable, memoire,
        compilation). La cause peut ne plus etre la au prochain essai.
      * `fail`  : le test s'est execute et a rendu un VERDICT sur des donnees
        deja ecrites. Le meme build sur les memes donnees rendra le meme.

    Lire ce fichier plutot que le code de sortie de dbt est la seule facon
    d'obtenir la distinction : dbt rend 1 dans les deux cas.

    Le fichier est efface avant chaque build : son absence signifie donc que
    dbt n'est pas alle jusqu'a rendre un verdict, pas qu'il n'y en a pas.

    Une lecture impossible n'est pas une erreur : on rend une liste vide, le
    pipeline retombe sur le code de dbt, et le comportement est celui d'avant.
    Un diagnostic ne doit pas pouvoir aggraver la panne qu'il decrit.
    """
    import json

    chemin = settings.dbt_project_dir / "target" / "run_results.json"
    try:
        resultats = json.loads(chemin.read_text(encoding="utf-8"))["results"]
    except (OSError, ValueError, KeyError, TypeError):
        logger.info("Aucun compte rendu dbt exploitable (%s) : cause indeterminee.", chemin)
        return []

    noms: list[str] = []
    for resultat in resultats:
        if resultat.get("status") != "fail":
            continue
        # `test.<paquet>.<nom du test>.<empreinte>` : le nom est l'avant-dernier.
        morceaux = str(resultat.get("unique_id", "")).split(".")
        noms.append(morceaux[-2] if len(morceaux) >= 2 else "test inconnu")
    return noms


def _maybe_refresh_air_quality(settings, *, max_age_hours: float = 6.0) -> None:
    from datetime import UTC, datetime

    from skytrace.ingestion import ingest_air_quality
    from skytrace.ingestion.air_quality import cle_du_jour, reprendre_ancien_fichier
    from skytrace.storage import object_age_seconds

    # Le fichier du jour en cours : absent a minuit UTC, il declenche le
    # rafraichissement qui l'ouvre.
    age = object_age_seconds(cle_du_jour(datetime.now(UTC).date()), settings)
    if age is not None and age < max_age_hours * 3600:
        return
    try:
        result = ingest_air_quality(settings)
        logger.info("Qualite de l'air rafraichie : %d lignes", result.rows)
    except Exception as exc:  # noqa: BLE001 - source secondaire, on n'interrompt pas
        logger.warning("Rafraichissement qualite de l'air ignore : %s", exc)
        # Sans reseau, l'ancien fichier suffit a ouvrir les fichiers quotidiens :
        # dbt ne trouve pas un lac vide au premier passage apres la migration.
        try:
            reprendre_ancien_fichier(settings)
        except Exception as exc2:  # noqa: BLE001
            logger.warning("Reprise de l'ancien fichier qualite de l'air ignoree : %s", exc2)


def _maybe_refresh_weather(settings) -> None:
    from skytrace.ingestion.weather import ingest_weather

    try:
        resultat = ingest_weather(settings)
    except Exception as exc:  # noqa: BLE001 - source secondaire, on n'interrompt pas
        logger.warning("Meteo des ecarts ignoree : %s", exc)
        return
    if resultat.aeroports_jours:
        logger.info(
            "Meteo des ecarts : %d aeroport(s)-jour(s) documente(s)", resultat.aeroports_jours
        )


def _maybe_ingest_adsblol(settings) -> None:
    from skytrace.ingestion.adsblol import ingest_adsblol

    try:
        if not settings.adsblol_enabled:
            return
        releve = ingest_adsblol(settings)
    except Exception as exc:  # noqa: BLE001 - source secondaire, on n'interrompt pas
        logger.warning("Releve adsb.lol ignore : %s", type(exc).__name__)
        return
    if not releve.saute:
        logger.info("Releve adsb.lol : %d appareil(s), %d zone(s)", releve.lignes, releve.zones)


def _maybe_refresh_fleet(settings, *, max_age_days: float = 25.0) -> None:
    from skytrace.ingestion import ingest_aircraft_db, ingest_airlines
    from skytrace.storage import object_age_seconds

    aircraft_age = object_age_seconds("opensky_aircraft_db/aircraft_database.parquet", settings)
    airlines_age = object_age_seconds("openflights_airlines/airlines.parquet", settings)
    fresh = (
        aircraft_age is not None
        and airlines_age is not None
        and aircraft_age < max_age_days * 86400
    )
    if fresh:
        return
    try:
        ingest_airlines(settings)
        result = ingest_aircraft_db(settings)
        logger.info("Referentiels flotte rafraichis : %d aeronefs", result.rows)
    except Exception as exc:  # noqa: BLE001 - source secondaire, on n'interrompt pas
        logger.warning("Rafraichissement flotte ignore : %s", exc)


def _maybe_refresh_carburant(settings, *, max_age_days: float = 90.0) -> None:
    from skytrace.ingestion import ingest_carburant
    from skytrace.ingestion.carburant import CLE
    from skytrace.storage import object_age_seconds

    age = object_age_seconds(CLE, settings)
    if age is not None and age < max_age_days * 86400:
        return
    try:
        result = ingest_carburant(settings)
        logger.info("Table carburant EMEP/EEA rafraichie : %d lignes", result.rows)
    except Exception as exc:  # noqa: BLE001 - source secondaire, on n'interrompt pas
        logger.warning("Rafraichissement carburant ignore : %s", exc)


def declarer(commandes) -> None:
    """Ajoute ces commandes a l'analyseur `argparse`."""
    pipeline = commandes.add_parser(
        "pipeline", help="Ingestion puis transformation et tests, en une commande."
    )
    pipeline.add_argument(
        "--with-reference",
        action="store_true",
        help="Force le rafraichissement du referentiel aeroports.",
    )
    pipeline.add_argument(
        "--sauter-si-recent",
        type=int,
        default=0,
        metavar="MINUTES",
        help=(
            "Ne collecte pas si le lac a recu un releve depuis moins de MINUTES "
            "(un reessai ne redepense pas de credits). 0 : toujours collecter."
        ),
    )
    pipeline.set_defaults(handler=cmd_pipeline)
