"""L'onglet Flotte : constructeurs, modèles et âge des appareils."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import streamlit as st

import recherche
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.texte import virgule
from socle.theme import jetons
from vues.filtres import active_filters


def render_fleet_age() -> None:
    """Age des flottes par compagnie.

    Deuxième question chiffrée du projet, après la corrélation trafic / NO2.
    Elle n'était pas exploitable tant que le rattachement aux compagnies
    reposait sur le seul préfixe d'indicatif : le classement sortait des
    compagnies disparues depuis 1989.

    Le biais de sélection est réel et affiche : l'année de construction n'est
    connue que pour la moitié de la base aéronefs, et rien ne garantit que
    les appareils datés soient représentatifs des autres.
    """
    ages = load(
        """
        select
            airline_name                            as compagnie,
            count(*)                                as appareils,
            -- L'annee courante vient de la BASE, pas d'une constante.
            -- Elle etait ecrite en dur (2026) : au 1er janvier 2027, tous
            -- les ages affiches auraient ete sous-estimes d'un an, sans
            -- rien casser et sans que personne ne le voie. Un tableau de
            -- bord cense tourner des annees ne peut pas contenir l'annee
            -- de sa propre ecriture.
            round(extract(year from current_date) - avg(built_year), 1) as age_moyen
        from marts.dim_aircraft
        where airline_name is not null and built_year is not null
        group by 1
        having count(*) >= 25
        order by age_moyen desc
        """
    )
    if len(ages) < 6:
        st.caption(
            "Pas encore assez d'appareils datés par compagnie pour comparer "
            "les flottes. La base se remplit avec la collecte."
        )
        return

    st.subheader("Âge des flottes")

    extremes = pd.concat([ages.head(6), ages.tail(6)]).drop_duplicates(subset="compagnie")
    graphe = px.bar(
        extremes.sort_values("age_moyen"),
        x="age_moyen",
        y="compagnie",
        orientation="h",
        labels={"age_moyen": "Âge moyen de la flotte (années)", "compagnie": ""},
        text="appareils",
    )
    # Les deux extremes racontent l'histoire : le fret vole vieux, le
    # low-cost vole neuf. Une couleur par groupe le rend lisible d'un coup.
    mediane = ages["age_moyen"].median()
    graphe.update_traces(
        marker={
            "color": [
                jetons()["warn"] if a > mediane else jetons()["ok"]
                for a in extremes.sort_values("age_moyen")["age_moyen"]
            ]
        },
        texttemplate="%{text} appareils",
        textposition="outside",
        textfont={"color": jetons()["muted"], "size": 10},
        cliponaxis=False,
    )
    style_fig(graphe, height=430)
    graphe.update_layout(margin={"l": 8, "r": 70, "t": 8, "b": 6})
    graphique(graphe, "age_flottes", "Âge des flottes")

    plus_vieille = ages.iloc[0]
    plus_jeune = ages.iloc[-1]
    st.caption(
        f"Sur {len(ages)} compagnies d'au moins 25 appareils datés, l'écart va "
        f"de **{plus_jeune['age_moyen']:.0f} ans** ({plus_jeune['compagnie']}) à "
        f"**{plus_vieille['age_moyen']:.0f} ans** ({plus_vieille['compagnie']}), "
        + (
            f"soit un facteur {virgule(plus_vieille['age_moyen'] / plus_jeune['age_moyen'])}. "
            if plus_jeune["age_moyen"]
            else ""
        )
        + "Le fret et le régional exploitent des appareils convertis en fin de "
        "vie ; le low-cost renouvelle pour la consommation de carburant. "
        "**Biais à connaître** : l'année de construction n'est renseignée que "
        "pour la moitié de la base aéronefs, et les appareils datés ne sont "
        "pas forcément représentatifs des autres."
    )


def render_fleet() -> None:
    """Compagnies, constructeurs, âge des flottes et modèles."""
    st.subheader("Compagnies et flotte")
    airline_rows = load(
        "select count(*) as n from marts.fct_airline_airport_activity "
        "where airline_name is not null"
    ).iloc[0]["n"]

    if not airline_rows:
        st.info(
            "Pas encore de données compagnies. La troisième source (base "
            "aéronefs OpenSky + compagnies OpenFlights) se remplit avec le pipeline.",
        )
    else:
        fleet_left, fleet_right = st.columns(2)

        with fleet_left:
            top_airports = load(
                """
                select airport_iata_code, airport_label, sum(distinct_aircraft) as n
                from marts.fct_airline_airport_activity
                where airline_name is not null and airport_iata_code is not null
                group by 1, 2
                order by n desc
                limit 12
                """
            )
            labels = dict(
                zip(
                    top_airports["airport_iata_code"],
                    top_airports["airport_label"],
                    strict=False,
                )
            )
            choice = st.selectbox(
                "Part de marché des compagnies à l'aéroport",
                options=list(labels.keys()),
                format_func=lambda code: labels.get(code, code),
            )
            here = load(
                "select airline_name, sum(distinct_aircraft) as aeronefs "
                "from marts.fct_airline_airport_activity "
                "where airport_iata_code = ? and airline_name is not null "
                "group by 1 order by 2 desc limit 10",
                (choice,),
            )
            bar = px.bar(
                here.sort_values("aeronefs"),
                x="aeronefs",
                y="airline_name",
                orientation="h",
                labels={"aeronefs": "Aéronefs distincts", "airline_name": ""},
            )
            selected_airline = active_filters().get("airline_name")
            bar.update_traces(
                marker={
                    "color": [
                        jetons()["accent"]
                        if recherche.correspond(a, selected_airline)
                        else jetons()["blue"]
                        for a in here.sort_values("aeronefs")["airline_name"]
                    ],
                    "opacity": 0.9,
                }
            )
            style_fig(bar, height=360)
            graphique(bar, "compagnies", "Compagnies les plus présentes")

        with fleet_right:
            # DEUX FACONS DE COMPTER, ET ELLES NE DISENT PAS LA MEME CHOSE.
            #
            # La premiere version comptait les CELLULES : tous les appareils
            # observes, confondus. Elle donnait Airbus et Boeing a 19 % a eux
            # deux, ce qui semble absurde pour un duopole - jusqu'a regarder
            # ce qu'il y avait dans "Autre" : des Cessna, des Piper, des
            # Beechcraft. De l'aviation generale, innombrable en cellules et
            # surtout tres presente au-dessus des Etats-Unis.
            #
            # 36 726 appareils sans compagnie sont vus 2,8 fois chacun, contre
            # 27 195 avec compagnie vus 9,2 fois : les petits appareils sont
            # nombreux mais volent peu, les avions de ligne sont moins
            # nombreux et volent en permanence.
            #
            # On compte donc les POSITIONS des appareils rattaches a une
            # compagnie : c'est le trafic commercial, ce que l'on veut dire
            # quand on parle de parts de marche. L'autre lecture n'est pas
            # fausse, elle repond a une autre question - elle est donnee en
            # legende.
            makers = load(
                """
                select
                    a.manufacturer_group as constructeur,
                    count(*)             as positions
                from marts.fct_aircraft_positions p
                join marts.dim_aircraft a using (aircraft_icao24)
                where a.manufacturer_group <> 'Inconnu'
                  and a.airline_name is not null
                group by 1
                order by positions desc
                """
            )
            cellules = load(
                """
                select manufacturer_group as constructeur, count(*) as aeronefs
                from marts.dim_aircraft
                where manufacturer_group <> 'Inconnu'
                group by 1
                """
            )

            total = int(makers["positions"].sum())
            makers["part"] = makers["positions"] / max(total, 1)
            selected_maker = active_filters().get("manufacturer_group")

            barres = px.bar(
                makers.sort_values("positions"),
                x="positions",
                y="constructeur",
                orientation="h",
                color_discrete_sequence=[jetons()["accent"]],
                labels={"positions": "", "constructeur": ""},
                text=[f"{virgule(100 * p)} %" for p in makers.sort_values("positions")["part"]],
            )
            barres.update_traces(
                textposition="outside",
                textfont={"family": "Archivo, sans-serif", "size": 10},
                marker={
                    "opacity": [
                        1.0 if (selected_maker is None or m == selected_maker) else 0.35
                        for m in makers.sort_values("positions")["constructeur"]
                    ]
                },
                cliponaxis=False,
            )
            style_fig(barres, height=360)
            barres.update_layout(
                showlegend=False,
                title={"text": "Constructeurs, part du trafic commercial", "y": 0.97},
                margin={"l": 8, "r": 52, "t": 46, "b": 6},
                bargap=0.35,
            )
            barres.update_xaxes(visible=False)
            graphique(barres, "constructeurs", "Constructeurs, part du trafic commercial")

            duopole = makers.loc[makers["constructeur"].isin(["Airbus", "Boeing"]), "part"].sum()
            duopole_cellules = cellules.loc[
                cellules["constructeur"].isin(["Airbus", "Boeing"]), "aeronefs"
            ].sum() / max(int(cellules["aeronefs"].sum()), 1)
            st.caption(
                f"Part des **positions observées**, pour les seuls appareils "
                f"rattachés à une compagnie : Airbus et Boeing y pèsent "
                f"**{100 * duopole:.0f} %**. Compté en cellules et toute aviation "
                f"confondue, le duopole tombe à **{100 * duopole_cellules:.0f} %** - non "
                "parce qu'il serait plus faible, mais parce que les Cessna et "
                "les Piper sont innombrables et volent peu. Les deux chiffres "
                "sont exacts ; ils répondent à deux questions différentes."
            )

        render_fleet_age()

        # Top modèles d'avions (tous les types répertoriés dans la base).
        models = load(
            """
            select
                aircraft_type,
                any_value(manufacturer) as manufacturer,
                count(*)                as aeronefs
            from marts.dim_aircraft
            where aircraft_type is not null
            group by aircraft_type
            order by aeronefs desc
            limit 15
            """
        )
        if not models.empty:
            # Étiquette lisible : "Boeing B738" plutôt que le code seul.
            models["label"] = [
                f"{m} {t}" if m else t
                for m, t in zip(models["manufacturer"], models["aircraft_type"], strict=False)
            ]
            model_chart = px.bar(
                models.sort_values("aeronefs"),
                x="aeronefs",
                y="label",
                orientation="h",
                labels={"aeronefs": "Aéronefs distincts", "label": ""},
                text="aeronefs",
            )
            model_chart.update_traces(
                marker={"color": jetons()["blue"], "opacity": 0.9},
                textposition="outside",
                textfont={"color": jetons()["muted"], "family": "Archivo, sans-serif"},
                cliponaxis=False,
            )
            style_fig(model_chart, height=480)
            model_chart.update_layout(
                title={"text": "Modèles d'avions les plus vus", "y": 0.97},
                margin={"l": 8, "r": 44, "t": 48, "b": 6},
            )
            graphique(model_chart, "modeles", "Modèles d'avions les plus vus")
