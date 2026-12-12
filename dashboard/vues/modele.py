"""Le modèle et sa collecte : empreinte du relevé, dérive de la classification."""

from __future__ import annotations

import plotly.express as px
import streamlit as st

from socle.cadre import stat_card
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.texte import virgule
from socle.theme import jetons


def render_collection_footprint() -> None:
    """La zone REELLEMENT interrogee a chaque relevé, et pourquoi elle compte.

    Le collecteur interroge une fenêtre géographique. Elle a changé au cours
    du projet, et rien ne le montrait : l'historique mélange trois empreintes,
    `france`, `europe` et `world`. Un relevé France compte forcément moins
    d'aéronefs qu'un relevé mondial, sans que le trafic ait bougé.

    Conséquence directe sur toute lecture de cette page : **un creux dans une
    série peut n'être qu'un cadrage plus étroit**. C'est le genre d'artefact
    qui se prend pour une tendance, et qui ne se voit que si on le montre.

    Cette section existe parce que le cas s'est produit. Un relevé a été
    collecté par erreur en zone `europe` alors que la production interroge le
    monde : la carte n'affichait que l'Europe, et rien dans le tableau de bord
    ne l'expliquait. La donnée portait pourtant la réponse depuis le début.
    """
    empreintes = load(
        """
        select
            ingestion_region                     as zone,
            count(distinct snapshot_at)          as releves,
            min(snapshot_at)                     as debut,
            max(snapshot_at)                     as fin,
            median(positions)                    as aeronefs_median
        from (
            select ingestion_region, snapshot_at, count(*) as positions
            from marts.fct_aircraft_positions
            group by 1, 2
        )
        group by 1
        order by releves desc
        """
    )
    if empreintes.empty:
        return

    st.subheader("Empreinte de collecte")

    st.markdown(
        '<div class="card-grid">'
        + "".join(
            stat_card(
                str(ligne["zone"] or "non renseignée").capitalize(),
                f"{int(ligne['aeronefs_median']):,}".replace(",", " "),
                f"{int(ligne['releves'])} relevés · médiane d'aéronefs",
            )
            for _, ligne in empreintes.iterrows()
        )
        + "</div>",
        unsafe_allow_html=True,
    )

    if len(empreintes) > 1:
        st.warning(
            "**L'historique mélange plusieurs fenêtres de collecte.** Les "
            "écarts d'effectif entre relevés de zones différentes ne mesurent "
            "pas le trafic, ils mesurent le cadrage. Toute série temporelle "
            "lue sur cette page doit être interprétée avec cette réserve, ou "
            "restreinte à une seule zone.",
        )

    lignes = []
    for _, ligne in empreintes.iterrows():
        lignes.append(
            f"- **{str(ligne['zone'] or 'non renseignée')}** : "
            f"{int(ligne['releves'])} relevés, du {str(ligne['debut'])[:10]} "
            f"au {str(ligne['fin'])[:10]}, "
            f"{int(ligne['aeronefs_median']):,} aéronefs en médiane".replace(",", " ")
        )
    st.markdown("\n".join(lignes))

    derniere = load(
        """
        select ingestion_region as zone, count(*) as aeronefs
        from marts.fct_aircraft_positions
        where snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
        group by 1
        """
    )
    if not derniere.empty:
        zone = str(derniere.iloc[0]["zone"])
        if zone != "world":
            st.error(
                f"Le dernier relevé a été collecté en zone **{zone}**, et non "
                "sur le monde. La carte du radar ne montre donc qu'une partie "
                "du trafic observable : ce n'est pas une baisse d'activité.",
            )
        else:
            st.caption(
                f"Dernier relevé collecté sur la zone **{zone}**, "
                f"{int(derniere.iloc[0]['aeronefs']):,} aéronefs.".replace(",", " ")
            )


def render_model_drift() -> None:
    """Ce que vaut le modele AUJOURD'HUI, et non le jour de son entrainement.

    Un score de test est une photographie. Il decrit le modele face aux
    donnees qu'il a connues, et vieillit sans prevenir : le trafic change avec
    les saisons, la base aeronefs se remplit, la couverture ADS-B evolue. Un
    modele qu'on ne surveille pas se degrade en silence, et c'est ce silence
    qui separe un modele en production d'un modele simplement publie.

    Deux signaux, faute de pouvoir mesurer la performance en continu : cela
    demanderait des etiquettes fraiches, qui n'arrivent pas.

      * L'ACCORD avec la donnee declaree, la ou elle existe. Il ne remplace
        pas un score de test, puisqu'il porte aussi sur des appareils vus a
        l'entrainement. Mais s'il baisse, quelque chose a bouge.
      * La PART PREDITE commerciale, comparee a celle de l'entrainement. Un
        ecart marque signale que la population observee n'est plus la meme.

    Un troisieme bloc dit ce que le modele vaut SELON L'APPAREIL. Le
    classifieur exigeait trois releves et ecartait ainsi 43 % de la flotte ;
    il accepte desormais un seul releve. Sa fiabilite cesse donc d'etre
    uniforme, et publier le seul score global reviendrait a promettre 0.94 a
    un appareil pour lequel le modele vaut 0.82. Le detail n'est pas une
    reserve d'usage : c'est la contrepartie assumee de la couverture.

    Tout vient de `marts.fct_aircraft_predictions`, jamais du fichier du
    modele : le conteneur qui sert cette page est neuf a chaque reveil et ne
    contient aucun artefact. C'est pourquoi le score de test, la part
    commerciale d'entrainement et la fiabilite par cohorte voyagent avec les
    predictions, recopies sur chaque ligne.
    """
    etat = load(
        """
        select
            max(model_trained_at)          as version,
            max(model_score)               as score_test,
            max(training_commercial_share) as part_entrainement,
            max(scored_at)                 as score_le,
            count(*)                       as appareils,
            avg(predicted_commercial)      as part_predite,
            avg(case when agrees_with_declared then 1.0 else 0.0 end)
                filter (where agrees_with_declared is not null)   as accord,
            count(*) filter (where agrees_with_declared is null)  as sans_etiquette
        from marts.fct_aircraft_predictions
        """
    ).iloc[0]

    st.subheader("Dérive du modèle")

    if not int(etat["appareils"]):
        st.caption(
            "Aucun appareil scoré. Lancer `skytrace model train`, puis `skytrace model score`."
        )
        return

    ecart = float(etat["part_predite"]) - float(etat["part_entrainement"])

    # `st.metric` tronque tout libelle un peu long des que sa colonne se
    # resserre : "Part commerciale predite" devenait "PART COMMER...". Les
    # cartes du projet laissent le libelle passer a la ligne, et ce sont
    # celles du bandeau d'entete : meme composant, meme rendu partout.
    st.markdown(
        '<div class="card-grid">'
        + "".join(
            [
                stat_card(
                    "Accord avec la base",
                    f"{virgule(100 * float(etat['accord']))} %",
                    "là où le constructeur est déclaré",
                ),
                stat_card(
                    "Part commerciale prédite",
                    f"{virgule(100 * float(etat['part_predite']))} %",
                    f"{virgule(100 * ecart, 1, '+')} pts vs entraînement",
                ),
                stat_card(
                    "Trous comblés",
                    f"{int(etat['sans_etiquette']):,}".replace(",", " "),
                    "appareils sans constructeur déclaré",
                ),
            ]
        )
        + "</div>",
        unsafe_allow_html=True,
    )

    st.caption(
        "L'accord n'est **pas** un score de test : il porte aussi sur des "
        "appareils vus à l'entraînement, donc il est optimiste. Sa valeur est "
        "dans son évolution. S'il baisse, ou si la part prédite s'écarte de "
        "celle de l'entraînement, la population observée n'est plus celle sur "
        "laquelle le modèle a appris."
    )

    # Ce que vaut le modele selon combien l'appareil a ete vu. Sans ce
    # decoupage, la page annoncerait une exactitude moyenne a des populations
    # qui ne la partagent pas.
    cohortes = load(
        """
        select
            case
                when observations = 1 then 'Vu 1 fois'
                when observations = 2 then 'Vu 2 fois'
                else 'Vu 3 fois ou plus'
            end                             as cohorte,
            count(*)                        as appareils,
            max(score_for_this_aircraft)    as fiabilite,
            avg(predicted_commercial)       as part_commerciale
        from marts.fct_aircraft_predictions
        group by 1
        order by min(observations)
        """
    )
    if not cohortes.empty:
        total = int(cohortes["appareils"].sum())
        st.markdown(
            '<div class="card-grid">'
            + "".join(
                stat_card(
                    str(ligne["cohorte"]),
                    virgule(float(ligne["fiabilite"]), 3),
                    f"{int(ligne['appareils']):,}".replace(",", " ")
                    + f" appareils · {100 * int(ligne['appareils']) / total:.0f} % de la flotte",
                )
                for _, ligne in cohortes.iterrows()
            )
            + "</div>",
            unsafe_allow_html=True,
        )
        st.caption(
            "Exactitude équilibrée mesurée **sur chaque population séparément**, "
            "au même entraînement. Le classifieur exigeait auparavant trois "
            "relevés et refusait donc les deux premières colonnes, soit 43 % de "
            "la flotte. Ce refus n'était pas de la prudence mais de "
            "l'abstention : classer un appareil peu vu **en disant ce que cela "
            "vaut** informe davantage que ne rien en dire."
        )

    desaccords = load(
        """
        select declared_group, count(*) as appareils
        from marts.fct_aircraft_predictions
        where agrees_with_declared = false
          and (probability_commercial > 0.9 or probability_commercial < 0.1)
        group by 1
        order by appareils desc
        limit 6
        """
    )
    if not desaccords.empty:
        barres = px.bar(
            desaccords.sort_values("appareils"),
            x="appareils",
            y="declared_group",
            orientation="h",
            labels={"appareils": "Appareils", "declared_group": ""},
        )
        barres.update_traces(marker={"color": jetons()["warn"], "opacity": 0.9})
        style_fig(barres, height=240)
        barres.update_layout(
            title={"text": "Désaccords francs avec la base déclarée", "y": 0.97},
            margin={"l": 8, "r": 8, "t": 46, "b": 6},
        )
        graphique(barres, "derive_modele", "Désaccords francs avec la base déclarée")

    st.caption(
        f"Modèle entraîné le **{str(etat['version'])[:10]}**, exactitude "
        f"équilibrée sur son jeu de test : **{virgule(float(etat['score_test']), 3)}** "
        "toutes cohortes confondues. "
        f"Dernier scoring : {str(etat['score_le'])[:16]} UTC, sur une population "
        f"commerciale à **{virgule(100 * float(etat['part_entrainement']))} %** lors "
        "de l'entraînement. **Les désaccords francs ne sont pas tous des erreurs "
        "du modèle** : ils portent surtout sur des hélicoptères Airbus et des "
        "jets d'affaires Embraer, que la base range chez les constructeurs "
        "d'avions de ligne. Le modèle a raison de ne pas les y mettre."
    )
