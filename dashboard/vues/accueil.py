"""La page Radar : ce qu'elle montre, dans quel ordre, et quand elle se redessine."""

from __future__ import annotations

import time
from datetime import UTC, datetime

import duckdb
import pandas as pd
import streamlit as st

import copilote
import hall
import liens
from skytrace import live
from socle.cadre import hero_card, stat_card, status_chip
from socle.chargement import Composition
from socle.entrepot import assurer_entrepot, gardien, load, version_des_donnees
from socle.reconstruction import schema_drift
from socle.reglages import SETTINGS, logger
from socle.texte import anciennete, moment_lisible
from vues.air import render_air_quality
from vues.carbone import (
    charger_indice_carbone,
    extremes_carbone,
    render_carbone,
    render_carbone_entete,
)
from vues.filtres import LIBELLES_FILTRES, active_filters
from vues.flotte import render_fleet
from vues.globe import render_ciel
from vues.journal import render_journal
from vues.methode import render_method
from vues.modele import render_collection_footprint, render_model_drift
from vues.normale import render_ecarts
from vues.prevision import render_prevision
from vues.radar import lecteur_direct, render_radar
from vues.sante import (
    render_collection_punctuality,
    render_coverage,
    render_pipeline_health,
    render_signal_section,
)
from vues.trafic import (
    render_diurnal_cycle,
    render_hourly_trend,
    render_liaisons,
    render_rankings,
    render_snapshot_series,
)

#: Seuils de fraîcheur, calibrés sur le comportement observé et non sur la
#: cadence nominale : GitHub diffère fréquemment les crons (écarts mesurés
#: ici entre 50 min et 3 h). Alerter dès la cadence nominale reviendrait à
#: alerter en permanence, donc à ne plus rien signaler du tout. Les seuils
#: suivent le doublement de la cadence.
NOMINAL_MAX_MINUTES = 150

DEGRADED_MAX_MINUTES = 420

#: Cadence a laquelle le radar guette un nouvel entrepot (`veiller_les_donnees`).
#: La collecte est horaire ; une minute suffit pour qu'un releve tout juste
#: publie apparaisse sans que le lecteur ait a recharger. Guetter ne coute
#: qu'un `stat` : la page n'est redessinee que si les donnees ont change.
#:
#: Il y avait ici un panneau lateral (interrupteur, neuf intervalles de 15 s a
#: 24 h, bouton de rechargement) : des reglages de developpeur, exposes au
#: visiteur, qui encombraient l'ecran sans rien lui apprendre.
RAFRAICHISSEMENT_S = 60


def render_departs(en_vol: int, aeroports: int) -> None:
    """Le tableau des departs, puis le bandeau d'embarquement qui le relaie."""
    sobre = gourmande = None
    indice = charger_indice_carbone()
    extremes = extremes_carbone(indice) if indice is not None else None
    if extremes is not None:
        ici = extremes[1]
        sobre, gourmande = str(ici.iloc[0]["airline_name"]), str(ici.iloc[-1]["airline_name"])
    textes = hall.apercus(en_vol, aeroports, sobre, gourmande)
    st.markdown(hall.tableau_departs(textes), unsafe_allow_html=True)
    st.markdown(hall.bandeau(), unsafe_allow_html=True)


#: Les sections de chaque onglet, dans l'ordre de `hall.ONGLETS`. Plusieurs
#: sections dans un onglet sont séparées par un filet.
SECTIONS = (
    (("Radar", render_radar),),
    (("Indice carbone", render_carbone),),
    (("Journal du ciel", render_journal),),
    (
        ("Prévision à 24 heures", render_prevision),
        ("Série des relevés", render_snapshot_series),
        ("Tendance horaire", render_hourly_trend),
        ("Cycle diurne", render_diurnal_cycle),
        ("Classements", render_rankings),
        ("Liaisons", render_liaisons),
    ),
    (("Flotte", render_fleet),),
    (("Qualité de l'air", render_air_quality),),
    (
        ("Santé du pipeline", render_pipeline_health),
        ("Signal et détresses", render_signal_section),
        ("Ponctualité de la collecte", render_collection_punctuality),
        ("Couverture du réseau", render_coverage),
        ("Empreinte de collecte", render_collection_footprint),
        ("Dérive du modèle", render_model_drift),
        ("Méthode", render_method),
    ),
)
#: Celles du premier écran, avant les onglets (voir `_render_body`).
SECTIONS_DE_TETE = 5


def render() -> None:
    """Corps du tableau de bord.

    Isolé dans un fragment (voir `page_radar`) : changer un filtre ne rejoue
    que cette fonction, sans recalculer l'en-tête.

    Il ne se rejoue PLUS tout seul. Il était relancé chaque minute
    (`run_every`) alors que l'entrepôt ne change qu'une fois par heure :
    chaque relance grisait la page plusieurs secondes pour redessiner les
    mêmes chiffres. C'est `veiller_les_donnees` qui guette désormais un
    nouvel entrepôt, et relance la page entière quand il y en a un.
    """
    # Deuxième filet. Si la reconstruction a échoué, l'entrepôt peut être à
    # moitié à jour : les colonnes lues par le code n'existent pas encore, et
    # la requête lèverait une BinderException brute au visiteur. Un message
    # qui dit ce qui se passe vaut mieux qu'une trace d'exception.
    manquantes = schema_drift()
    if manquantes:
        st.warning(
            "L'entrepôt est en retard sur le code : "
            f"{', '.join(manquantes)} manque(nt). Une reconstruction complète "
            "est nécessaire ; elle se déclenche au prochain cycle."
        )
        st.session_state["version_affichee"] = None
        return

    # Version affichée, notée AVANT de lire l'entrepôt : si un nouveau arrive
    # pendant le rendu, la veille verra la différence et relancera la page.
    # En cas d'échec, elle est effacée pour que la veille retente à la minute.
    st.session_state["version_affichee"] = version_des_donnees()
    try:
        # Le bandeau d'avancement ne sert qu'à la première composition de la
        # visite : ensuite les caches répondent, et l'en-tête suffit.
        premiere = not st.session_state.get("page_composee")
        total = SECTIONS_DE_TETE + sum(map(len, SECTIONS))
        with Composition(total, visible=premiere) as page:
            _render_body(page)
        st.session_state["page_composee"] = True
    except duckdb.IOException:
        st.session_state["version_affichee"] = None
        st.info("Mise à jour de l'entrepôt en cours, affichage dans un instant.")
    except duckdb.BinderException as exc:
        st.session_state["version_affichee"] = None
        # Colonne absente malgré la vérification : le schéma a bougé entre les
        # deux. On le dit, on ne montre pas la trace.
        logger.warning("Schéma inattendu dans l'entrepôt : %s", exc)
        st.warning("Les données sont en cours de mise à niveau, affichage dans quelques minutes.")


def _render_fraicheur(last_seen: pd.Timestamp, age_minutes: float) -> None:
    """L'état de la collecte, en une ligne."""
    # Seuils calibrés sur le comportement RÉEL du cron GitHub Actions, pas sur
    # sa cadence théorique : mesure faite sur ce dépôt, les écarts entre deux
    # collectes vont de 50 min à plus de 3 h (GitHub exécute les crons "au
    # mieux"). Des seuils calqués sur la cadence nominale afficheraient une
    # alerte en permanence, ce qui reviendrait à n'alerter sur rien.
    quand = moment_lisible(last_seen)
    if age_minutes <= NOMINAL_MAX_MINUTES:
        status_chip(
            "ok",
            f"<b>Collecte à jour.</b> Dernier relevé il y a {anciennete(age_minutes)}, le {quand}.",
        )
    elif age_minutes <= DEGRADED_MAX_MINUTES:
        status_chip(
            "warn",
            f"<b>Collecte en retard.</b> Dernier relevé il y a {anciennete(age_minutes)}, "
            f"le {quand}. GitHub Actions diffère souvent les tâches planifiées.",
        )
    else:
        status_chip(
            "err",
            f"<b>Collecte interrompue depuis {anciennete(age_minutes)}.</b> Les chiffres "
            f"de cette page datent du dernier relevé reçu, le {quand}. Vérifier le "
            "workflow « Collecte planifiée » dans GitHub Actions.",
        )


def _render_indicateurs(overview: pd.Series, en_vol: list[int], airports_active: int) -> None:
    """Une bande de cases sur un filet.

    L'évolution du nombre d'appareils en vol, seule valeur qui respire, puis
    quatre cumuls qui ne peuvent que monter. `en_vol` va du relevé le plus
    ancien au dernier.
    """
    dernier, variation = en_vol[-1] if en_vol else 0, None
    if len(en_vol) >= 2:
        precedent = en_vol[-2]
        # Un releve precedent vide donnerait une division par zero, et un
        # pourcentage de variation n'aurait de toute facon aucun sens.
        if precedent:
            variation = 100 * (dernier - precedent) / precedent

    cartes = (
        hero_card(
            "En vol, sur les derniers relevés",
            f"{dernier:,}".replace(",", " "),
            courbe=en_vol,
            delta=variation,
            note=f"Variation par rapport au relevé précédent. Courbe sur {len(en_vol)} relevés.",
        )
        + '<div class="card-grid">'
        + "".join(
            [
                stat_card(
                    "Positions collectées",
                    f"{int(overview['positions']):,}".replace(",", " "),
                    "depuis le début",
                ),
                stat_card(
                    "Aéronefs distincts",
                    f"{int(overview['aeronefs']):,}".replace(",", " "),
                    "chaque appareil compté une fois",
                ),
                stat_card(
                    "Relevés",
                    f"{int(overview['snapshots']):,}".replace(",", " "),
                    "collectes abouties",
                ),
                stat_card(
                    "Aéroports actifs",
                    f"{int(airports_active):,}".replace(",", " "),
                    "au moins un passage",
                ),
            ]
        )
        + "</div>"
    )

    st.markdown(f'<div class="kpi-band">{cartes}</div>', unsafe_allow_html=True)


def _render_body(page: Composition) -> None:
    # -- Fraîcheur ---------------------------------------------------------
    # Les cumuls viennent des tables agregees, qui couvrent tout l'historique.
    # La table detaillee, elle, peut n'en garder que les derniers jours (la
    # demo en ligne telecharge un entrepot de service reduit) : compter ses
    # lignes afficherait une semaine sous le libelle "depuis le debut".
    overview = load(
        """
        select
            (select sum(position_count) from marts.fct_traffic_hourly)   as positions,
            (select count(*) from marts.dim_aircraft)                    as aeronefs,
            (select sum(releves) from (
                select max(snapshot_count) as releves
                from marts.fct_traffic_hourly group by traffic_hour
            ))                                                           as snapshots,
            (select min(traffic_hour) from marts.fct_traffic_hourly)     as debut,
            (select max(snapshot_at) from marts.fct_aircraft_positions)  as fin
        """
    ).iloc[0]

    airports_active = load(
        "select count(distinct airport_id) as n from marts.fct_airport_activity"
    ).iloc[0]["n"]

    # Entrepot vide : le cas du tout premier demarrage, et celui d'une
    # reconstruction qui a echoue. `max()` rend alors NULL, et tout calcul
    # d'age en aval leve - depuis l'en-tete, donc avant meme les onglets.
    last_seen = overview["fin"]
    if last_seen is None or pd.isna(last_seen):
        st.warning(
            "L'entrepôt ne contient aucun relevé. La collecte n'a pas encore "
            "abouti, ou la reconstruction depuis le lac a échoué."
        )
        return

    age_minutes = (datetime.now(UTC) - last_seen.to_pydatetime()).total_seconds() / 60
    span_hours = (overview["fin"] - overview["debut"]).total_seconds() / 3600

    # "En vol" au sens strict : en l'air ET position fraiche. C'est la
    # definition du jeu d'evaluation et de la lecture redigee par Claude ; le
    # titre de la page ne peut pas en annoncer une autre.
    vol = load(
        """
        select snapshot_at, count(*) filter (where not is_on_ground) as aeronefs
        from marts.fct_aircraft_positions
        where not is_position_stale
        group by 1
        order by snapshot_at desc
        limit 24
        """
    ).sort_values("snapshot_at")
    en_vol = int(vol["aeronefs"].iloc[-1]) if len(vol) else 0

    # Le premier ecran : le globe du dernier releve, rejoue a l'estime sous
    # le vrai soleil, et le titre de la page en volets. Voir dashboard/ciel.py.
    page.section("Le globe", render_ciel, en_vol, last_seen)

    _render_fraicheur(last_seen, age_minutes)
    _render_indicateurs(overview, vol["aeronefs"].tolist(), int(airports_active))
    st.caption(f"Historique couvert : {anciennete(span_hours * 60)} de relevés.")

    # -- Indice carbone ----------------------------------------------------
    # L'analyse la plus originale du projet, dite en une phrase ici ; son
    # onglet suit directement le radar.
    page.section("Indice carbone", render_carbone_entete)

    # -- Departs -----------------------------------------------------------
    # Le sommaire des dix rubriques, avant tout le reste : ce qui se cache
    # sous les onglets et dans les autres pages se voit des le premier ecran.
    page.section("Départs", render_departs, en_vol, int(airports_active))

    # -- Briefing IA -------------------------------------------------------
    # Une redaction par releve, partagee par toutes les sessions : la cle de
    # cache est l'horodatage du dernier releve, pas l'heure de la page.
    page.section("Lecture du relevé", render_briefing_card, f"{last_seen:%d/%m %H:%M}")

    # -- Ecarts a la normale -----------------------------------------------
    # Le briefing dit ce qui est grand ; cette section dit ce qui est
    # inhabituel. Calcul SQL pur (fct_airport_daily_deviation), sans modele.
    page.section("Écarts à la normale", render_ecarts)

    # -- Onglets -----------------------------------------------------------
    # Le Python de TOUS les onglets s'exécute à chaque passage ; seul le
    # panneau actif est installé dans le navigateur. C'est voulu : les
    # requêtes sont mises en cache, et découvrir un onglet vide le temps qu'il
    # se remplisse serait pire que de tout préparer d'avance.
    for onglet, sections in zip(st.tabs(list(hall.ONGLETS)), SECTIONS, strict=True):
        with onglet:
            for titre, rendu in sections:
                page.section(titre, rendu)
                if len(sections) > 1:
                    st.divider()
        if sections[0][1] is render_radar:
            # Apres le radar, qui vient de poser les filtres.
            _tenir_le_lien()

    # -- Pied de page ------------------------------------------------------
    st.divider()
    st.caption(
        f"Dernier relevé : {last_seen:%Y-%m-%d %H:%M:%S} UTC | "
        f"Page rafraîchie à {datetime.now(UTC):%H:%M:%S} UTC | "
        f"Entrepôt : {SETTINGS.resolved_duckdb_path.name} | "
        "Sources : OpenSky Network (Schäfer et al., IPSN 2014) + adsb.lol (ODbL) + "
        "OurAirports + Open-Météo + OpenFlights + EMEP/EEA (© EUROCONTROL)"
    )


def render_briefing_card(snapshot_key: str) -> None:
    copilote.render_briefing(SETTINGS.resolved_duckdb_path, snapshot_key)


def veiller_les_donnees() -> None:
    """Chaque minute : ne relance la page que si ce qu'elle montre a vieilli.

    Ce fragment n'affiche rien. La page entière n'est relancée que dans deux
    cas : un nouvel entrepôt est en place (une fois par heure, au rythme de la
    collecte), ou la carte est en direct et une lecture plus récente que celle
    affichée est prête (toutes les `live.intervalle_s` secondes). Sinon le
    rejeu ne coûte qu'un `stat` de fichier.
    """
    gardien().passer()
    # Passage exécuté au sein du rendu complet de la page : celle-ci vient
    # d'être dessinée, rien à comparer. Relancer d'ici, quand le corps a
    # échoué, relancerait la page en boucle.
    if st.session_state.pop("rendu_complet", False):
        return
    try:
        # Ne bloque pas : sur R2, le telechargement part en tache de fond, et
        # c'est le passage suivant qui verra la nouvelle version.
        assurer_entrepot()
    except Exception as exc:  # noqa: BLE001 - l'affichage en place reste juste,
        # simplement moins frais ; le créneau suivant retentera.
        logger.warning("Rafraîchissement de l'entrepôt impossible : %s", exc)
        return
    if version_des_donnees() != st.session_state.get("version_affichee"):
        st.rerun()
    if (st.session_state.get("source_carte") or "direct") == "direct":
        # Lance aussi, sans l'attendre, la lecture de la tranche qui commence.
        tranche = int(time.time() // live.intervalle_s(SETTINGS))
        direct = lecteur_direct().obtenir(tranche, attente_s=0)
        if (
            direct is not None
            and direct.positions is not None
            and direct.lu_le != st.session_state.get("direct_affiche")
        ):
            st.rerun()


def _ouvrir_le_lien() -> None:
    """Lit l'adresse, une seule fois par visite (voir `liens`)."""
    if "lien" in st.session_state:
        return
    lien = liens.lire(st.query_params)
    st.session_state["lien"] = lien
    if "avion" in lien:
        st.session_state["ciel_suivi"] = lien["avion"]


def _tenir_le_lien() -> None:
    """L'adresse suit ce que la page montre : elle se copie et se partage."""
    lien = st.session_state.get("lien") or {}
    onglet = liens.retrouver(lien.get("onglet"), hall.ONGLETS)
    if onglet is None and any(cle in lien for cle in liens.FILTRES):
        onglet = hall.ONGLETS[0]  # les filtres se voient sur la carte
    suivi = st.session_state.get("ciel_suivi")
    _composant_lien()(
        key="lien_partageable",
        data={
            "onglet": onglet,
            "premier": hall.ONGLETS[0],
            "filtres": liens.decrire(active_filters(), LIBELLES_FILTRES),
            # Un avion pose n'est pas sur le globe, qui ne peut pas l'annoncer.
            "avion": suivi if suivi and suivi == lien.get("avion") else None,
            "pose": bool(st.session_state.get("lien_avion_pose")),
        },
    )


def page_radar() -> None:
    _ouvrir_le_lien()
    # Le script du tableau des departs et du bandeau ; sans rendu propre.
    _composant_navigation()(key="hall_navigation")
    # Les filtres sont DANS le fragment, au-dessus de la carte : en changer
    # ne rejoue que ce bloc, et tout ce qu'ils restreignent s'y trouve.
    st.fragment(render)()
    # Après le corps, qui vient de noter la version qu'il affiche.
    st.session_state["rendu_complet"] = True
    st.fragment(run_every=RAFRAICHISSEMENT_S)(veiller_les_donnees)()


def _composant_lien():
    return st.components.v2.component("lien_partageable", js=liens.JS)


def _composant_navigation():
    return st.components.v2.component("hall_navigation", js=hall.NAVIGATION_JS)
