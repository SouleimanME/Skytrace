"""L'onglet Trafic : relevés, tendance, cycle du jour, classements et liaisons."""

from __future__ import annotations

import html

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

import pays
from skytrace import vols
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.reglages import SCHEDULE_MINUTES
from socle.texte import nombre, virgule
from socle.theme import jetons
from vues.filtres import active_filters


def render_snapshot_series() -> None:
    """Trafic relevé par relevé : la granularité réelle de la collecte."""
    # -- Série par snapshot ------------------------------------------------
    st.subheader("Trafic relevé par relevé")

    per_snapshot = load(
        """
        select
            snapshot_at,
            count(*)                                                       as positions,
            count(distinct aircraft_icao24)                                as aeronefs,
            count(distinct case when is_on_ground then aircraft_icao24 end) as au_sol
        from marts.fct_aircraft_positions
        group by snapshot_at
        order by snapshot_at
        """
    )

    if len(per_snapshot) < 2:
        st.info(
            "Un seul relevé pour l'instant. La courbe apparaît dès le "
            f"deuxième, soit environ {SCHEDULE_MINUTES} min après le premier.",
        )
    else:
        # px.line nomme les traces d'après les COLONNES : `labels` ne les
        # renomme pas. On renomme donc les colonnes, sur une copie qui ne
        # sert qu'à l'affichage.
        courbe = per_snapshot.rename(columns={"aeronefs": "tous appareils", "au_sol": "au sol"})
        series = px.line(
            courbe,
            x="snapshot_at",
            y=["tous appareils", "au sol"],
            markers=True,
            labels={
                "snapshot_at": "Instant du relevé (UTC)",
                "value": "Aéronefs",
                "variable": "",
            },
            color_discrete_map={"tous appareils": jetons()["accent"], "au sol": jetons()["dim"]},
        )
        series.update_traces(
            line={"width": 2.6},
            hovertemplate="<b>%{y:.0f}</b> %{fullData.name}<extra></extra>",
        )
        style_fig(series, height=340)
        series.update_layout(legend={"orientation": "h", "y": 1.14, "x": 0}, hovermode="x unified")
        # Pas de "spike" vertical : `hovermode="x unified"` désigne déjà le
        # relevé survolé et en affiche les valeurs. Une barre en plus est
        # redondante, et Plotly la dessine large et opaque.
        series.update_xaxes(showspikes=False)
        graphique(series, "trafic_par_releve", "Trafic relevé par relevé")
        st.caption(
            f"{len(per_snapshot)} relevés. Chaque point est une exécution du "
            "pipeline : la granularité réelle de la collecte."
        )


def render_hourly_trend() -> None:
    """Agrégat horaire : le creux nocturne et le pic du matin."""
    # -- Série horaire -----------------------------------------------------
    st.subheader("Tendance horaire")

    hourly = load(
        """
        select traffic_hour, sum(position_count) as positions
        from marts.fct_traffic_hourly
        group by traffic_hour
        order by traffic_hour
        """
    )

    if len(hourly) < 2:
        st.info(
            "L'agrégat horaire demande au moins deux heures de collecte. "
            "En attendant, la courbe relevé par relevé ci-dessus fait le travail.",
        )
    else:
        trend = px.area(
            hourly,
            x="traffic_hour",
            y="positions",
            labels={"traffic_hour": "Heure (UTC)", "positions": "Positions collectées"},
        )
        trend.update_traces(
            line={"color": jetons()["accent"], "width": 2.2},
            fillcolor=jetons()["accent_soft"],
        )
        style_fig(trend, height=300)
        graphique(trend, "tendance_horaire", "Tendance horaire du trafic")
        st.caption(
            "Agrégat issu de `fct_traffic_hourly`. C'est ici que le creux "
            "nocturne et le pic du matin deviennent visibles."
        )


def render_rankings() -> None:
    """Classements par pays d'immatriculation et par aéroport."""
    countries_column, airports_column = st.columns(2)

    with countries_column:
        st.subheader("Pays d'immatriculation")
        countries = load(
            """
            select origin_country, sum(position_count) as positions
            from marts.fct_traffic_hourly
            group by origin_country
            order by positions desc
            limit 12
            """
        )
        selected_country = pays.en_francais(active_filters().get("origin_country"))
        countries["origin_country"] = countries["origin_country"].map(pays.en_francais)
        chart = px.bar(
            countries.sort_values("positions"),
            x="positions",
            y="origin_country",
            orientation="h",
            labels={"positions": "Positions", "origin_country": ""},
        )
        # La barre filtrée passe en vert : le filtre actif se repère d'un
        # coup d'œil sur le graphe, sans lire le bandeau.
        chart.update_traces(
            marker={
                "color": [
                    jetons()["text"] if c == selected_country else jetons()["accent"]
                    for c in countries.sort_values("positions")["origin_country"]
                ],
                "opacity": 0.9,
            }
        )
        style_fig(chart, height=420)
        graphique(chart, "pays_immatriculation", "Pays d'immatriculation")

    with airports_column:
        st.subheader("Aéroports les plus actifs")
        airports = load(
            """
            select
                airport_label                   as aeroport,
                airport_municipality            as ville,
                sum(distinct_aircraft)          as aeronefs,
                sum(descending_aircraft)        as en_approche,
                sum(climbing_aircraft)          as en_montee,
                round(avg(avg_distance_km), 2)  as distance_moy_km
            from marts.fct_airport_activity
            group by airport_label, airport_municipality
            order by aeronefs desc
            limit 15
            """
        )
        # Les en-tetes viennent des alias SQL : on les renomme pour
        # l'affichage plutôt que d'accentuer la requête, dont les noms de
        # colonnes servent aussi de clés côté Python.
        st.dataframe(
            airports.rename(
                columns={
                    "aeroport": "Aéroport",
                    "ville": "Ville",
                    "aeronefs": "Aéronefs",
                    "en_approche": "En approche",
                    "en_montee": "En montée",
                    "distance_moy_km": "Distance moy. (km)",
                }
            ),
            width="stretch",
            hide_index=True,
            height=420,
        )
        st.caption(
            "Les colonnes *en approche* et *en montée* sont inférées du taux "
            "de montée : ADS-B ne publié pas de plan de vol."
        )


#: Liaisons listees, et fenetre : celle que garde l'entrepot de service.
LIAISONS_MAX = 12

LIAISONS_JOURS = 7


def render_liaisons() -> None:
    """Les liaisons les plus frequentees, d'apres les vols reconstitues."""
    st.subheader("Liaisons les plus fréquentées")
    try:
        bilan = load(
            """
            select count(*) as vols,
                   count(*) filter (where statut = 'complet') as complets
            from marts.fct_flights
            where first_seen >= (select max(last_seen) from marts.fct_flights) - to_days(?)
            """,
            (LIAISONS_JOURS,),
        )
    except duckdb.CatalogException:
        st.caption("Les vols reconstitués arrivent avec la prochaine mise à jour de l'entrepôt.")
        return

    liaisons = load(
        """
        select
            vol.departure_iata                         as depart,
            vol.arrival_iata                           as arrivee,
            any_value(depart.municipality)             as ville_depart,
            any_value(arrivee.municipality)            as ville_arrivee,
            count(*)                                   as vols,
            count(distinct vol.aircraft_icao24)        as appareils,
            median(vol.duree_estimee_min)              as duree_min,
            any_value(vol.distance_km)                 as distance_km
        from marts.fct_flights as vol
        left join marts.dim_airport as depart on depart.airport_id = vol.departure_airport_id
        left join marts.dim_airport as arrivee on arrivee.airport_id = vol.arrival_airport_id
        where vol.statut = 'complet'
          and vol.departure_iata is not null
          and vol.arrival_iata is not null
          and vol.first_seen >= (select max(last_seen) from marts.fct_flights) - to_days(?)
        group by vol.departure_iata, vol.arrival_iata
        order by vols desc
        limit ?
        """,
        (LIAISONS_JOURS, LIAISONS_MAX),
    )
    if liaisons.empty:
        st.caption("Aucune liaison complète sur la période.")
        return

    plus_haut = int(liaisons["vols"].max())
    lignes = []
    for _, liaison in liaisons.iterrows():
        villes = " – ".join(
            html.escape(str(v))
            for v in (liaison["ville_depart"], liaison["ville_arrivee"])
            if not pd.isna(v)
        )
        duree = vols.duree(liaison["duree_min"]) or "-"
        largeur = 100 * int(liaison["vols"]) / plus_haut
        lignes.append(
            f"<tr><td class='etape'>{html.escape(liaison['depart'])} → {html.escape(liaison['arrivee'])}</td>"
            f"<td class='villes'>{villes}</td>"
            f"<td class='barre'><span style='width:{largeur:.0f}%'></span></td>"
            f"<td class='nombre'>{nombre(liaison['vols'])} vols</td>"
            f"<td class='nombre'>{html.escape(duree)}</td></tr>"
        )
    st.markdown(f"<table class='liaisons'>{''.join(lignes)}</table>", unsafe_allow_html=True)

    total, complets = int(bilan["vols"].iloc[0]), int(bilan["complets"].iloc[0])
    st.caption(
        f"{nombre(total)} vols reconstitués sur les {LIAISONS_JOURS} derniers jours, dont "
        f"{nombre(complets)} ({round(100 * complets / total) if total else 0} %) avec départ "
        "et arrivée identifiés. Un relevé toutes les demi-heures environ ne surprend pas "
        "chaque avion près d'un aéroport : ce classement compte les vols *observés* de bout "
        "en bout, et favorise les régions bien couvertes (Australie, Amérique du Nord, "
        "Europe). La durée est la médiane, du milieu de la fourchette de décollage au "
        "milieu de celle d'atterrissage."
    )


def render_diurnal_cycle() -> None:
    """Cycle jour/nuit du trafic, en heure solaire locale.

    La tendance horaire est en UTC, ce qui melange tous les fuseaux : le
    matin japonais y tombe au même endroit que la nuit americaine, et le
    cycle s'annule. En ramenant chaque position à l'heure SOLAIRE de sa
    longitude - quinze degrés par heure - le rythme reapparait.

    C'est une approximation : l'heure solaire ignore les fuseaux
    administratifs et l'heure d'été. Pour lire un cycle jour/nuit, c'est
    justement ce qu'il faut, puisque le soleil ne connaît pas les decrets.
    """
    st.subheader("Cycle jour / nuit")

    cycle = load(
        """
        select
            cast(floor(((extract(hour from snapshot_at) + longitude / 15.0) + 24) % 24) as int)
                     as heure_locale,
            count(*) as positions
        from marts.fct_aircraft_positions
        where not is_position_stale
        group by 1
        order by 1
        """
    )
    if len(cycle) < 12:
        st.caption("Pas encore assez d'heures couvertes pour dessiner le cycle.")
        return

    courbe = px.area(
        cycle,
        x="heure_locale",
        y="positions",
        labels={"heure_locale": "Heure solaire locale", "positions": "Positions"},
    )
    courbe.update_traces(
        line={"color": jetons()["accent"], "width": 2.4},
        fillcolor=jetons()["accent_soft"],
    )
    style_fig(courbe, height=300)
    courbe.update_xaxes(dtick=3, ticksuffix=" h")
    graphique(courbe, "cycle_diurne", "Cycle jour / nuit du trafic")

    pic = cycle.loc[cycle["positions"].idxmax()]
    creux = cycle.loc[cycle["positions"].idxmin()]
    st.caption(
        f"Le trafic culmine vers **{int(pic['heure_locale'])} h** locale et "
        f"tombe au plus bas vers **{int(creux['heure_locale'])} h**, dans un "
        + (
            f"rapport de **{virgule(pic['positions'] / creux['positions'])} pour 1**. "
            if creux["positions"]
            else "le creux ne portant aucune position mesurable. "
        )
        + "L'heure est déduite de la longitude (quinze degrés par heure), pas "
        "du fuseau administratif. Comme la couverture ADS-B est très "
        "majoritairement européenne et nord-américaine, ce cycle est d'abord "
        "celui de ces deux régions."
    )
