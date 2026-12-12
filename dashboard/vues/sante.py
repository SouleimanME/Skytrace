"""La santé du pipeline : passages, coût de l'IA, ponctualité, couverture, signal."""

from __future__ import annotations

import json

import duckdb
import pandas as pd
import plotly.express as px
import streamlit as st

import copilote
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.reglages import SCHEDULE_MINUTES
from socle.texte import decimal, dollars, duree_lisible, virgule
from socle.theme import jetons


def _styles_detresse() -> dict:
    """Libellé et couleur de chaque code d'urgence."""
    return {
        "urgence generale": ("Urgence", jetons()["err"]),
        "panne radio": ("Panne radio", jetons()["warn"]),
        "detournement": ("Détournement", jetons()["blue"]),
    }


def render_signal_section() -> None:
    """Détresses déclarées et qualité du signal reçu.

    Deux choses que la donnée porte depuis le début sans que rien ne les
    montre : le code transpondeur, et l'age de la position transmise. La
    seconde est une mesure de la qualité de notre propre donnée - c'est
    rarement affiche, et c'est pourtant ce qui dit si la carte est fiable.
    """
    gauche, droite = st.columns([1, 1])

    with gauche:
        st.subheader("Détresses déclarées")
        detresses = load(
            """
            select
                p.emergency_kind, p.snapshot_at, p.callsign, p.origin_country,
                p.aircraft_icao24, a.airline_name, a.aircraft_type
            from marts.fct_aircraft_positions p
            left join marts.dim_aircraft a using (aircraft_icao24)
            where p.emergency_kind is not null
            order by p.snapshot_at desc
            """
        )
        if detresses.empty:
            st.info("Aucun code de détresse observé sur la fenêtre de collecte.")
        else:
            compte = detresses.groupby("emergency_kind")["aircraft_icao24"].nunique()
            colonnes = st.columns(len(_styles_detresse()))
            for colonne, (code, (libelle, _)) in zip(
                colonnes, _styles_detresse().items(), strict=True
            ):
                colonne.metric(libelle, int(compte.get(code, 0)))

            table = detresses.assign(
                Code=detresses["emergency_kind"].map(lambda k: _styles_detresse()[k][0]),
                Indicatif=detresses["callsign"].fillna("(sans indicatif)"),
                Compagnie=detresses["airline_name"].fillna("-"),
            )[["Code", "Indicatif", "Compagnie", "snapshot_at"]]
            st.dataframe(
                table.rename(columns={"snapshot_at": "Relevé"}),
                width="stretch",
                hide_index=True,
                height=210,
            )
        st.caption(
            "Les codes 7500, 7600 et 7700 sont les trois codes de détresse "
            "normalisés par l'OACI. **À lire comme un signal, pas comme un "
            "fait** : un 7500 résulte presque toujours d'une erreur de "
            "sélection sur le transpondeur, pas d'un détournement."
        )

    with droite:
        st.subheader("Qualité du signal reçu")
        fraicheur = load(
            """
            select
                median(position_age_seconds)              as mediane,
                quantile(position_age_seconds, 0.90)      as p90,
                quantile(position_age_seconds, 0.99)      as p99,
                max(position_age_seconds)                 as maximum,
                avg(case when is_position_stale then 1.0 else 0.0 end) as part_perimee
            from marts.fct_aircraft_positions
            """
        ).iloc[0]

        haut, bas = st.columns(2)
        haut.metric("Âge médian", f"{fraicheur['mediane']:.0f} s")
        bas.metric("9e décile", f"{fraicheur['p90']:.0f} s")
        haut, bas = st.columns(2)
        haut.metric("99e centile", f"{fraicheur['p99']:.0f} s")
        bas.metric("Écartées", f"{virgule(100 * fraicheur['part_perimee'], 2)} %")

        distribution = load(
            """
            select
                case
                    when position_age_seconds <= 5   then '5 s'
                    when position_age_seconds <= 30  then '30 s'
                    when position_age_seconds <= 60  then '1 min'
                    when position_age_seconds <= 300 then '5 min'
                    else '> 5 min'
                end as tranche,
                count(*) as positions
            from marts.fct_aircraft_positions
            group by 1
            """
        )
        ordre = ["5 s", "30 s", "1 min", "5 min", "> 5 min"]
        distribution["tranche"] = pd.Categorical(distribution["tranche"], ordre, ordered=True)
        barres = px.bar(
            distribution.sort_values("tranche"),
            x="tranche",
            y="positions",
            labels={"tranche": "Position transmise il y à moins de", "positions": ""},
        )
        # La dernière tranche est celle qu'on ecarte de la carte : elle se
        # distingue, sinon le graphe ne dit pas ce qui a ete decide.
        barres.update_traces(
            marker={
                "color": [
                    jetons()["err"] if t == "> 5 min" else jetons()["accent"]
                    for t in distribution.sort_values("tranche")["tranche"]
                ]
            }
        )
        style_fig(barres, height=240)
        graphique(barres, "qualite_signal", "Qualité du signal reçu")
        st.caption(
            f"Écart entre l'instant du relevé et la dernière position émise par "
            f"l'appareil. La médiane est d'une seconde, mais la queue de "
            f"distribution monte à {fraicheur['maximum'] / 3600:.0f} h : OpenSky "
            "conserve le dernier point connu d'un appareil sorti de couverture. "
            "Ces positions sont **écartées de la carte** plutôt que dessinées "
            "comme du trafic courant."
        )


#: Fenetre de la page de sante : deux semaines montrent une tendance sans
#: noyer les incidents d'hier.
SANTE_JOURS = 14

INCIDENTS_MAX = 8


def _categorie_passage(ligne) -> str:
    if ligne["issue"] != "réussi":
        return "échec"
    if (ligne["tests_avert"] or 0) > 0:
        return "réussi, avec avertissements"
    return "réussi"


def render_pipeline_health() -> None:
    """Le pipeline juge sur pieces : chaque passage, ses tests, ses credits, son cout.

    Lit `pipeline.passages`, ecrite par la collecte elle-meme a chaque
    execution (voir src/skytrace/passages.py), et `journal.editions` pour le
    cout du modele. Les echecs y figurent au meme titre que les reussites :
    une page de sante qui ne montrerait que le vert ne prouverait rien.
    """
    st.subheader("Santé du pipeline")
    try:
        passages = load(
            "select * from pipeline.passages "
            "where debut > now() - to_days(cast(? as integer)) order by debut",
            (SANTE_JOURS,),
        )
    except duckdb.CatalogException:
        passages = pd.DataFrame()

    if passages.empty:
        st.caption(
            "Chaque exécution de la collecte consigne désormais ce qu'elle a fait : issue, "
            "durée, tests dbt, crédits OpenSky restants. Les premiers passages apparaîtront "
            "ici après la prochaine publication de l'entrepôt."
        )
    else:
        _render_passages(passages)
    _render_cout_ia()


def _render_passages(passages: pd.DataFrame) -> None:
    passages = passages.copy()
    passages["categorie"] = passages.apply(_categorie_passage, axis=1)
    semaine = passages[passages["debut"] > passages["debut"].max() - pd.Timedelta(days=7)]
    reussis = int((semaine["issue"] == "réussi").sum())
    dernier = passages.iloc[-1]
    avec_tests = passages.dropna(subset=["tests_ok"])
    restants = passages["credits_restants"].dropna()

    a, b, c, d = st.columns(4)
    a.metric(
        "Passages réussis, 7 j",
        f"{reussis} / {len(semaine)}",
        help="Une tentative rejouée par le workflow compte comme un passage.",
    )
    a.caption(f"Dernier : {dernier['issue']}, {dernier['debut']:%d/%m à %H:%M} UTC")
    if avec_tests.empty:
        b.metric("Tests dbt, dernier build", "n. d.")
    else:
        t = avec_tests.iloc[-1]
        total = int(t["tests_ok"] + t["tests_avert"] + t["tests_echec"] + t["tests_erreur"])
        b.metric("Tests dbt passés, dernier build", f"{int(t['tests_ok'])} / {total}")
        b.caption(
            f"{int(t['modeles_ok'])} modèles construits en {decimal(t['dbt_duree_s'] / 60)} min"
            if pd.notna(t["dbt_duree_s"])
            else f"{int(t['modeles_ok'])} modèles construits"
        )
    c.metric(
        "Crédits OpenSky restants",
        f"{int(restants.iloc[-1]):,}".replace(",", "\u00a0") if len(restants) else "n. d.",
        help="Solde annoncé par OpenSky dans sa réponse (en-tête X-Rate-Limit-Remaining).",
    )
    c.caption(f"{int(passages['credits_depenses'].fillna(0).sum())} dépensés en {SANTE_JOURS} j")
    duree = passages.loc[passages["issue"] == "réussi", "duree_s"].median()
    d.metric(
        "Durée médiane d'un passage",
        f"{decimal(duree / 60)} min" if pd.notna(duree) else "n. d.",
    )
    d.caption("collecte, transformation et tests")

    # Un passage par jour et par issue : la tendance se lit d'un coup d'oeil,
    # et un avertissement dbt qui s'installe se voit avant de devenir un echec.
    par_jour = (
        passages.assign(jour=passages["debut"].dt.strftime("%Y-%m-%d"))
        .groupby(["jour", "categorie"])
        .size()
        .rename("passages")
        .reset_index()
    )
    couleurs = {
        "réussi": jetons()["ok"],
        "réussi, avec avertissements": jetons()["warn"],
        "échec": jetons()["err"],
    }
    barres = px.bar(
        par_jour,
        x="jour",
        y="passages",
        color="categorie",
        color_discrete_map=couleurs,
        category_orders={"categorie": list(couleurs)},
        labels={"jour": "Jour (UTC)", "passages": "Passages", "categorie": "Issue"},
    )
    style_fig(barres, height=260)
    barres.update_layout(margin={"l": 8, "r": 8, "t": 18, "b": 6}, legend_title_text="")
    graphique(barres, "passages_par_jour", "Passages de la collecte par jour et par issue")

    if len(restants) >= 2:
        solde = passages.dropna(subset=["credits_restants"])
        courbe = px.line(
            solde,
            x="debut",
            y="credits_restants",
            labels={"debut": "Passage (UTC)", "credits_restants": "Crédits restants"},
        )
        courbe.update_traces(line={"color": jetons()["accent"], "width": 2})
        style_fig(courbe, height=220)
        courbe.update_layout(margin={"l": 8, "r": 8, "t": 18, "b": 6})
        graphique(courbe, "credits_opensky", "Solde de crédits OpenSky au fil des passages")

    incidents = passages[passages["categorie"] != "réussi"].tail(INCIDENTS_MAX).iloc[::-1]
    if incidents.empty:
        st.caption(f"Aucun échec ni avertissement en {SANTE_JOURS} jours.")
        return
    tableau = pd.DataFrame(
        {
            "Passage (UTC)": incidents["debut"].dt.strftime("%d/%m %H:%M"),
            "Issue": [
                ligne["issue"] if ligne["categorie"] == "échec" else ligne["categorie"]
                for _, ligne in incidents.iterrows()
            ],
            # Une valeur absente vaut NaN, qui est VRAI pour `or` : on teste
            # donc explicitement la presence.
            "Cause": [
                next(
                    (
                        str(ligne[c])
                        # Les erreurs d'abord : `tests_fautifs` mêle les
                        # avertissements habituels, qui ne sont pas la cause.
                        for c in ("erreurs", "exception", "tests_fautifs")
                        if c in ligne and pd.notna(ligne[c]) and ligne[c]
                    ),
                    "voir l'exécution",
                )
                for _, ligne in incidents.iterrows()
            ],
            "Exécution": incidents["execution"],
        }
    )
    st.dataframe(
        tableau,
        hide_index=True,
        width="stretch",
        column_config={
            "Exécution": st.column_config.LinkColumn("Exécution", display_text="journal GitHub")
        },
    )
    st.caption(
        "Les tests en avertissement signalent sans bloquer ; un test en échec arrête la "
        "publication, et le workflow ne rejoue pas un verdict de qualité."
    )


def _render_cout_ia() -> None:
    """Ce que coûte le modèle : le journal (archivé) et la démo (en mémoire)."""
    lignes = []
    try:
        editions = load("select edition from journal.editions order by jour desc limit ?", (30,))
    except duckdb.CatalogException:
        editions = pd.DataFrame()
    if not editions.empty:
        docs = [json.loads(e) for e in editions["edition"]]
        cout = sum(float(e.get("cout_usd") or 0) for e in docs)
        verifies = sum(int(e.get("verification", {}).get("chiffres_verifies") or 0) for e in docs)
        # Les intertitres des paragraphes retires : on en compte le nombre.
        retires = sum(len(e.get("verification", {}).get("paragraphes_retires") or []) for e in docs)
        lignes.append(
            f"<b>Journal du ciel</b> : {len(docs)} édition{'s' if len(docs) > 1 else ''}, "
            f"{dollars(cout)} au total. "
            f"{verifies} chiffres vérifiés contre les tables, {retires} paragraphe"
            f"{'s' if retires > 1 else ''} retiré{'s' if retires > 1 else ''} faute de preuve."
        )
    depenses = copilote.daily_spend().snapshot()
    noms = {
        "questions": ("question au copilote", "questions au copilote"),
        "lectures": ("lecture de graphique", "lectures de graphique"),
        "briefings": ("briefing", "briefings"),
    }
    if depenses:
        detail = ", ".join(
            f"{int(v['appels'])} {noms.get(k, (k, k))[int(v['appels']) > 1]} "
            f"({dollars(v['cout_usd'])})"
            for k, v in depenses.items()
        )
        lignes.append(f"<b>Aujourd'hui sur la démo</b> : {detail}.")
    else:
        lignes.append("<b>Aujourd'hui sur la démo</b> : aucun appel au modèle pour l'instant.")
    st.markdown(
        '<div class="sante-ia">' + "".join(f"<p>{ligne}</p>" for ligne in lignes) + "</div>",
        unsafe_allow_html=True,
    )
    st.caption(
        "Le coût de la démo est compté en mémoire depuis le dernier redémarrage de "
        "l'application ; il est borné par le plafond journalier du copilote."
    )


def render_collection_punctuality() -> None:
    """Ponctualité réelle de la collecte, mesurée et non supposée.

    Le cron est déclaré une fois par heure. GitHub exécute les tâches
    planifiées "au mieux", et l'écart entre deux relevés est une donnée que
    le pipeline produit sur lui-même. L'afficher plutôt que la cadence
    nominale, c'est la difference entre un tableau de bord qui decrit ce qui
    devrait arriver et un qui decrit ce qui arrive.
    """
    st.subheader("Ponctualité de la collecte")

    ecarts = load(
        """
        with releves as (
            select distinct snapshot_at from marts.fct_aircraft_positions
        )
        select epoch(snapshot_at - lag(snapshot_at) over (order by snapshot_at)) / 60 as minutes
        from releves
        qualify minutes is not null
        """
    )
    if len(ecarts) < 5:
        st.caption("Trop peu de relevés pour mesurer la régularité.")
        return

    gauche, milieu, droite = st.columns(3)
    gauche.metric("Écart médian", f"{ecarts['minutes'].median():.0f} min")
    milieu.metric("9e décile", f"{ecarts['minutes'].quantile(0.90):.0f} min")
    droite.metric("Dans les 45 min", f"{100 * (ecarts['minutes'] <= 45).mean():.0f} %")

    # Des TRANCHES et non un histogramme. Les écarts vont de la minute à
    # plusieurs dizaines d'heures : une échelle linéaire écrase tout le corps
    # de la distribution contre l'axe, et un axe logarithmique ne sauve rien
    # puisque Plotly bine en linéaire AVANT de tracer - les barres tombent
    # alors à côté de leur place, jusqu'à disparaître.
    ponctuel = min(SCHEDULE_MINUTES + 5, 2 * SCHEDULE_MINUTES - 1)
    paliers = [2 * SCHEDULE_MINUTES, 4 * SCHEDULE_MINUTES, 8 * SCHEDULE_MINUTES]
    bornes = [0, ponctuel, *paliers, float("inf")]
    etiquettes = [
        f"moins de {ponctuel} min",
        f"{ponctuel} min - {duree_lisible(paliers[0])}",
        f"{duree_lisible(paliers[0])} - {duree_lisible(paliers[1])}",
        f"{duree_lisible(paliers[1])} - {duree_lisible(paliers[2])}",
        f"plus de {duree_lisible(paliers[2])}",
    ]
    tranches = (
        pd.cut(ecarts["minutes"], bins=bornes, labels=etiquettes, right=False)
        .value_counts()
        .reindex(etiquettes)
        .reset_index()
    )
    tranches.columns = ["tranche", "intervalles"]

    barres = px.bar(
        tranches,
        x="tranche",
        y="intervalles",
        labels={"tranche": "Écart entre deux relevés", "intervalles": "Intervalles"},
        text="intervalles",
    )
    # La première tranche est la seule conforme à la cadence annoncee : elle
    # se distingue, sinon le graphe ne dit pas ou est la cible.
    barres.update_traces(
        marker={
            "color": [jetons()["ok"]] + [jetons()["accent"]] * (len(etiquettes) - 1),
            "opacity": 0.9,
        },
        textposition="outside",
        textfont={"color": jetons()["muted"], "size": 10},
        cliponaxis=False,
    )
    style_fig(barres, height=280)
    barres.update_layout(margin={"l": 8, "r": 8, "t": 18, "b": 6})
    graphique(barres, "ponctualite", "Ponctualité de la collecte : écarts entre relevés")
    st.caption(
        f"Cadence déclarée : {SCHEDULE_MINUTES} min. Écart médian réellement "
        f"observé : **{ecarts['minutes'].median():.0f} min**, soit plus du "
        "double. GitHub exécute les tâches planifiées au mieux, et dépriorise "
        "les dépôts publics peu actifs. Ce n'est pas une panne, c'est le prix "
        "d'un ordonnanceur gratuit : les seuils du bandeau de fraîcheur sont "
        "calibrés sur cette distribution et non sur la cadence théorique."
    )


def render_coverage() -> None:
    """Couverture géographique du réseau ADS-B, chiffrée.

    Le biais d'observation est repete en légende sous la carte, mais une
    phrase ne se vérifie pas. Ces chiffres-la, si.
    """
    st.subheader("Couverture du réseau")

    couverture = load(
        """
        select
            case
                when longitude between -30 and 45   and latitude between 35 and 72  then 'Europe'
                when longitude between -170 and -50 and latitude between 15 and 72  then 'Amérique du Nord'
                when longitude between 45 and 150   and latitude between 0 and 55   then 'Asie'
                when longitude between -90 and -30  and latitude between -60 and 15 then 'Amérique du Sud'
                when longitude between 110 and 180  and latitude between -50 and 0  then 'Océanie'
                when longitude between -20 and 55   and latitude between -40 and 35 then 'Afrique'
                else 'Autre'
            end      as region,
            count(*) as positions
        from marts.fct_aircraft_positions
        where not is_position_stale
        group by 1
        order by positions desc
        """
    )
    barres = px.bar(
        couverture.sort_values("positions"),
        x="positions",
        y="region",
        orientation="h",
        labels={"positions": "Positions collectées", "region": ""},
    )
    barres.update_traces(marker={"color": jetons()["accent"], "opacity": 0.9})
    style_fig(barres, height=290)
    graphique(barres, "couverture", "Couverture du réseau de récepteurs")

    total = couverture["positions"].sum()
    deux_premieres = couverture.head(2)["positions"].sum()
    st.caption(
        f"**{100 * deux_premieres / total:.0f} % des positions viennent de deux "
        "régions**, l'Europe et l'Amérique du Nord. OpenSky repose sur des "
        "récepteurs installés par des bénévoles : la carte mesure autant la "
        "densité des récepteurs que celle du trafic. **Conséquence directe** : "
        "comparer des volumes entre régions n'a pas de sens ici, et les "
        "analyses de ce projet restent valables à l'intérieur d'une région, "
        "pas entre elles."
    )
