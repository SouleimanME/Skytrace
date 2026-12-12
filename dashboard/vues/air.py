"""L'onglet Analyse : le trafic et la qualité de l'air, avec leur incertitude."""

from __future__ import annotations

import plotly.express as px
import streamlit as st

from skytrace.stats import estimate
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.texte import virgule


@st.cache_data(ttl=600, show_spinner=False)
def air_quality_uncertainty() -> dict | None:
    """Intervalle et p-valeur du resultat phare, par bootstrap sur grappes.

    Deux mille reechantillonnages sur un panel de quelques centaines de
    lignes : moins de trois secondes, mise en cache dix minutes.
    """
    panel = load(
        """
        select airport_iata_code, distinct_aircraft, no2_ugm3
        from marts.fct_airport_hourly_air_quality
        where no2_ugm3 is not null
        """
    )
    if len(panel) < 30 or panel["airport_iata_code"].nunique() < 3:
        return None
    res = estimate(panel, "distinct_aircraft", "no2_ugm3", "airport_iata_code")
    return {
        "r": res.correlation,
        "bas": res.low,
        "haut": res.high,
        "p": res.p_value,
        "grappes": res.clusters,
        "observations": res.observations,
        "exclut_zero": res.excludes_zero,
    }


def render_uncertainty() -> None:
    """Ce que vaut le resultat phare, au-dela du nombre.

    Un coefficient publie nu ne dit pas s'il est distinguable du hasard.
    Deux precautions sont imposees par la structure du panel : les heures
    d'un meme aeroport ne sont pas independantes, et il n'y a qu'une
    quinzaine d'aeroports. L'intervalle et le test raisonnent donc tous deux
    par AEROPORT : l'un les reechantillonne, l'autre inverse le signe de
    leur contribution.
    """
    mesure = air_quality_uncertainty()
    if mesure is None:
        return

    st.markdown("**Ce que vaut ce chiffre**")

    gauche, milieu, droite = st.columns(3)
    gauche.metric(
        "IC à 95 %",
        f"[{virgule(mesure['bas'], 2, '+')} ; {virgule(mesure['haut'], 2, '+')}]",
        help=(
            "Bootstrap par grappes : on retire des AÉROPORTS avec remise, pas "
            "des heures. Les heures d'un même aéroport se ressemblent trop "
            "pour compter comme des témoignages indépendants."
        ),
    )
    milieu.metric(
        "p (par aéroport)",
        virgule(mesure["p"], 3) if mesure["p"] >= 0.001 else "< 0,001",
        help=(
            "Chaque aéroport apporte sa part du lien. Sans lien réel, cette "
            "part serait aussi souvent positive que négative : on inverse son "
            "signe pour toutes les combinaisons d'aéroports, et on compte "
            "celles qui font au moins aussi fort que la donnée réelle. Les "
            "heures d'un même aéroport ne comptent pas comme des témoins "
            "indépendants : le NO2 d'une heure ressemble trop à celui de la "
            "suivante."
        ),
    )
    droite.metric("Grappes", int(mesure["grappes"]))

    significatif = mesure["p"] < 0.05
    if mesure["exclut_zero"] and significatif:
        verdict = (
            "L'intervalle **exclut zéro** et le hasard reproduit rarement un "
            "lien aussi marqué : l'inversion de signe n'est pas un accident "
            "d'échantillonnage."
        )
    elif not mesure["exclut_zero"] and not significatif:
        verdict = (
            "L'intervalle **contient zéro** et le test le confirme : à ce stade "
            "de la collecte, on ne peut pas distinguer ce lien du hasard."
        )
    else:
        verdict = (
            "**Résultat à la limite** : l'intervalle et le test ne tranchent pas "
            "dans le même sens. On ne conclut pas."
        )
    st.caption(
        f"{verdict} Sur {int(mesure['observations'])} heures-aéroport réparties "
        f"en {int(mesure['grappes'])} aéroports. **La limite à garder en tête** : "
        f"{int(mesure['grappes'])} grappes, c'est peu, et un intervalle calculé "
        "sur si peu de groupes est lui-même incertain. Il vaut mieux que le "
        "chiffre nu qui figurait ici auparavant, il ne vaut pas une étude."
    )


def render_air_quality() -> None:
    """Deuxième source : le trafic se lit-il dans le NO2 au sol ?"""
    st.subheader("Trafic et qualité de l'air")
    air_quality = load(
        """
        with panel as (
            select
                distinct_aircraft,
                no2_ugm3,
                distinct_aircraft
                    - avg(distinct_aircraft) over (partition by airport_id) as ac_within,
                no2_ugm3
                    - avg(no2_ugm3) over (partition by airport_id) as no2_within
            from marts.fct_airport_hourly_air_quality
            where no2_ugm3 is not null
        )
        select
            count(*)                          as n,
            corr(distinct_aircraft, no2_ugm3) as r_naive,
            corr(ac_within, no2_within)       as r_within
        from panel
        """
    ).iloc[0]

    if not air_quality["n"] or air_quality["n"] < 10:
        st.info(
            "Pas encore assez de données croisées trafic / qualité de l'air. "
            "La deuxième source (Open-Météo) se remplit avec le pipeline.",
        )
    else:
        left, right = st.columns([1, 2])
        with left:
            st.metric(
                "r brut",
                virgule(air_quality["r_naive"], 2, "+"),
                help=(
                    "Coefficient de corrélation de Pearson entre le nombre "
                    "d'avions et le NO2, par heure. Sans unité, de -1 à +1 "
                    "(0 = aucun lien). Le NO2 est mesuré en µg/m³."
                ),
            )
            st.metric(
                "r intra-aéroport",
                virgule(air_quality["r_within"], 2, "+"),
                help=(
                    "Même coefficient, après retrait de la moyenne de chaque "
                    "aéroport. La corrélation brute, positive, tombe à presque "
                    "rien : elle venait surtout des différences entre aéroports."
                ),
            )
            st.caption(
                "r = coefficient de corrélation de Pearson (sans unité, -1 à +1). "
                "À l'échelle horaire, le trafic aérien n'explique qu'une part "
                "négligeable du NO2 au sol, une fois retirés aussi le cycle "
                "jour/nuit et l'effet du jour. Analyse complète : "
                "`docs/analyse_trafic_qualite_air.md`."
            )
        with right:
            panel = load(
                """
                select distinct_aircraft, no2_ugm3, airport_iata_code
                from marts.fct_airport_hourly_air_quality
                where no2_ugm3 is not null
                """
            )
            scatter = px.scatter(
                panel,
                x="distinct_aircraft",
                y="no2_ugm3",
                color="airport_iata_code",
                labels={
                    "distinct_aircraft": "Avions distincts par heure",
                    "no2_ugm3": "NO2 au sol (µg/m³)",
                    "airport_iata_code": "Aéroport",
                },
            )
            scatter.update_traces(marker={"size": 7, "opacity": 0.75})
            style_fig(scatter, height=360)
            graphique(scatter, "trafic_no2", "Trafic et NO2 autour des aéroports")

        render_uncertainty()
