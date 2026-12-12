"""L'indice carbone des compagnies : qui fait mieux que sa catégorie."""

from __future__ import annotations

import html

import duckdb
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import recherche
from socle.cadre import choix_obligatoire
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.theme import jetons
from vues.filtres import active_filters

#: Categories de comparaison de l'indice carbone, dans l'ordre de l'onglet.
CATEGORIES_CARBONE = {
    "monocouloir": "Monocouloirs",
    "gros_porteur": "Gros porteurs",
    "jet_regional": "Jets régionaux",
    "turbopropulseur": "Turbopropulseurs",
}

#: Compagnies montrees de chaque cote du classement, quand il est replie.
EXTREMITES_CARBONE = 10


def extremes_carbone(indice: pd.DataFrame) -> tuple[str, pd.DataFrame] | None:
    """La categorie comparee et ses compagnies, de la plus sobre a la moins sobre.

    Monocouloirs de preference : c'est la categorie la plus fournie et la plus
    comparable d'une compagnie a l'autre. None s'il n'y a pas au moins deux
    compagnies classees.
    """
    if indice.empty:
        return None
    vols = indice.groupby("aircraft_category")["vols"].sum()
    categorie = "monocouloir" if "monocouloir" in vols.index else vols.idxmax()
    ici = indice[indice["aircraft_category"] == categorie].sort_values("indice_efficacite")
    if len(ici) < 2:
        return None
    return categorie, ici


def charger_indice_carbone() -> pd.DataFrame | None:
    """L'indice classable, ou None tant que l'entrepot ne le porte pas."""
    try:
        return load(
            """
            select airline_name, aircraft_category, vols, indice_efficacite
            from marts.fct_efficacite_compagnies
            where classable
            """
        )
    except duckdb.CatalogException:
        return None  # l'indice arrive avec la prochaine mise a jour de l'entrepot


def phrase_carbone(indice: pd.DataFrame) -> str | None:
    """La phrase de l'en-tete : la plus sobre et la moins sobre d'une categorie.

    Monocouloirs de preference : c'est la categorie la plus fournie et la plus
    comparable d'une compagnie a l'autre. Rend None s'il n'y a pas au moins
    deux compagnies classees. Les noms viennent d'OpenFlights : echappes.
    """
    extremes = extremes_carbone(indice)
    if extremes is None:
        return None
    categorie, ici = extremes
    sobre, gourmande = ici.iloc[0], ici.iloc[-1]
    nombre = f"{int(indice['vols'].sum()):,}".replace(",", "\u00a0")
    libelle = CATEGORIES_CARBONE.get(categorie, categorie).lower()
    return (
        f"<b>Indice carbone.</b> Sur {nombre} vols estimés, parmi les "
        f"{len(ici)} compagnies classées en {libelle}, "
        f"<b>{html.escape(str(sobre['airline_name']))}</b> émet le moins de CO₂ "
        f"par siège-kilomètre (indice {sobre['indice_efficacite']:.0f}) et "
        f"<b>{html.escape(str(gourmande['airline_name']))}</b> le plus "
        f"({gourmande['indice_efficacite']:.0f}). 100, c'est la moyenne de la "
        "catégorie à distance égale. Méthode et classement complet dans "
        "l'onglet Carbone."
    )


def render_carbone_entete() -> None:
    """L'indice carbone en une phrase, sous les indicateurs du radar."""
    indice = charger_indice_carbone()
    if indice is None:
        return
    phrase = phrase_carbone(indice)
    if phrase:
        st.markdown(f'<div class="carbone-band">{phrase}</div>', unsafe_allow_html=True)


def render_carbone() -> None:
    """Indice carbone des compagnies : qui fait mieux que sa catégorie, à distance égale."""
    st.subheader("Indice carbone des compagnies")
    try:
        indice = load(
            """
            select airline_icao, airline_name, aircraft_category, vols,
                   distance_moyenne_km, co2_tonnes, g_co2_siege_km,
                   indice_efficacite, part_nouvelle_generation, type_principal,
                   couverture, debut, fin
            from marts.fct_efficacite_compagnies
            where classable
            """
        )
    except duckdb.CatalogException:
        st.caption("L'indice carbone arrive avec la prochaine mise à jour de l'entrepôt.")
        return
    if indice.empty:
        st.info(
            "Pas encore assez de vols complets pour classer une compagnie "
            "(300 par catégorie d'avion au moins)."
        )
        return

    st.markdown(
        "Le CO₂ de chaque vol complet est estimé d'après son type d'avion et sa "
        "distance, puis rapporté à la moyenne des avions de la même catégorie "
        "sur des vols de même longueur. **100, c'est la moyenne ; 90, 10 % de "
        "CO₂ en moins par siège-kilomètre.** L'indice mesure la sobriété de la "
        "flotte, pas un bilan carbone : il ne voit ni le remplissage, ni la "
        "densité des cabines."
    )

    presentes = [c for c in CATEGORIES_CARBONE if c in set(indice["aircraft_category"])]
    categorie = choix_obligatoire(
        "Catégorie d'avion",
        {c: CATEGORIES_CARBONE[c] for c in presentes},
        key="categorie_carbone",
    )
    ici = indice[indice["aircraft_category"] == categorie].sort_values("indice_efficacite")

    debut, fin = indice["debut"].min(), indice["fin"].max()
    col_vols, col_cie, col_co2, col_periode = st.columns(4)
    col_vols.metric("Vols estimés", f"{int(ici['vols'].sum()):,}".replace(",", " "))
    col_cie.metric("Compagnies classées", len(ici))
    kt = f"{ici['co2_tonnes'].sum() / 1000:,.1f}".replace(",", " ").replace(".", ",")
    col_co2.metric("CO₂ estimé", f"{kt} kt")
    col_periode.metric("Période", f"{debut:%d/%m} – {fin:%d/%m}")

    # Replie, le classement montre ses deux bouts ; l'interrupteur n'apparait
    # que s'il y a un milieu a cacher.
    repliable = len(ici) > 2 * EXTREMITES_CARBONE
    tout = not repliable or st.toggle("Afficher toutes les compagnies", key="carbone_tout")
    montrees = (
        ici if tout else pd.concat([ici.head(EXTREMITES_CARBONE), ici.tail(EXTREMITES_CARBONE)])
    )
    # Du meilleur (en haut) au moins bon : Plotly dessine la premiere barre en bas.
    montrees = montrees.iloc[::-1]
    selection = active_filters().get("airline_name")
    # Une selection absente du classement (un constructeur) n'estompe rien.
    if not any(recherche.correspond(n, selection) for n in montrees["airline_name"]):
        selection = None
    barres = go.Figure(
        go.Bar(
            x=montrees["indice_efficacite"] - 100,
            base=100,
            y=montrees["airline_name"],
            orientation="h",
            marker={
                "color": [
                    jetons()["ok"] if v < 100 else jetons()["warn"]
                    for v in montrees["indice_efficacite"]
                ],
                "opacity": [
                    1.0 if selection is None or recherche.correspond(n, selection) else 0.35
                    for n in montrees["airline_name"]
                ],
            },
            text=[f"{v:.0f}" for v in montrees["indice_efficacite"]],
            textposition="outside",
            cliponaxis=False,
            customdata=montrees[
                ["g_co2_siege_km", "vols", "type_principal", "part_nouvelle_generation"]
            ],
            hovertemplate=(
                "<b>%{y}</b><br>indice %{text}<br>%{customdata[0]:.0f} g CO₂ / siège-km"
                "<br>%{customdata[1]:,} vols, surtout en %{customdata[2]}"
                "<br>nouvelle génération : %{customdata[3]:.0%}<extra></extra>"
            ),
        )
    )
    barres.add_vline(x=100, line_width=1, line_color=jetons()["line_strong"])
    style_fig(barres, height=max(260, 24 * len(montrees) + 70))
    barres.update_layout(
        xaxis={"title": "Indice (100 = moyenne de la catégorie à distance égale)"},
        yaxis={"title": "", "type": "category"},
        showlegend=False,
    )
    graphique(
        barres,
        "indice_carbone",
        f"Indice carbone des compagnies : {CATEGORIES_CARBONE[categorie].lower()}",
    )
    if not tout:
        st.caption(
            f"Les {EXTREMITES_CARBONE} meilleures et les {EXTREMITES_CARBONE} moins bonnes "
            f"sur {len(ici)} compagnies classées."
        )

    # POURQUOI UNE COMPAGNIE FAIT MIEUX. A distance et categorie egales, ce
    # qui reste est surtout l'age des moteurs : un A320neo brule environ 14 %
    # de moins qu'un A320 sur la meme etape, d'apres la table EMEP/EEA. Sans
    # avion de nouvelle generation dans la categorie (les turbopropulseurs),
    # le nuage n'aurait qu'une colonne : il n'est pas trace.
    if ici["part_nouvelle_generation"].max() > 0.05:
        st.markdown(
            "**Ce qui sépare les compagnies**, à catégorie et distance égales : "
            "surtout l'âge de leurs avions. Chaque point est une compagnie, sa "
            "taille le nombre de vols estimés."
        )
        nuage = px.scatter(
            ici,
            x="part_nouvelle_generation",
            y="indice_efficacite",
            size="vols",
            hover_name="airline_name",
            color_discrete_sequence=[jetons()["blue"]],
            labels={
                "part_nouvelle_generation": "Part des sièges-km en avions de nouvelle génération",
                "indice_efficacite": "Indice",
                "vols": "Vols",
            },
        )
        nuage.add_hline(y=100, line_width=1, line_color=jetons()["line_strong"])
        nuage.update_xaxes(tickformat=".0%")
        style_fig(nuage, height=340)
        graphique(nuage, "carbone_generation", "Indice carbone et renouvellement de la flotte")

    with st.expander("Détail par compagnie"):
        st.dataframe(
            ici[
                [
                    "airline_name",
                    "indice_efficacite",
                    "g_co2_siege_km",
                    "vols",
                    "distance_moyenne_km",
                    "type_principal",
                    "part_nouvelle_generation",
                    "couverture",
                ]
            ],
            hide_index=True,
            width="stretch",
            column_config={
                "airline_name": "Compagnie",
                "indice_efficacite": st.column_config.NumberColumn("Indice", format="%.1f"),
                "g_co2_siege_km": st.column_config.NumberColumn("g CO₂ / siège-km", format="%.0f"),
                "vols": st.column_config.NumberColumn("Vols", format="%d"),
                "distance_moyenne_km": st.column_config.NumberColumn(
                    "Distance moyenne (km)", format="%.0f"
                ),
                "type_principal": "Type principal",
                "part_nouvelle_generation": st.column_config.ProgressColumn(
                    "Nouvelle génération", format="percent", min_value=0, max_value=1
                ),
                "couverture": st.column_config.NumberColumn(
                    "Vols estimables",
                    format="percent",
                    help="Part des vols complets de la compagnie dont le type d'avion est estimé.",
                ),
            },
        )

    st.caption(
        "Méthode : carburant du cycle atterrissage-décollage et de la croisière "
        "interpolée à la distance orthodromique, d'après le guide EMEP/EEA 2023 "
        "(chapitre 1.A.3.a, annexe 1 ; valeurs © EUROCONTROL), 3,15 kg de CO₂ "
        "par kg de kérosène. Sièges : configuration typique de chaque type, la "
        "même pour toutes les compagnies. Seuls les vols complets (départ et "
        "arrivée observés) de compagnies de passagers sont comptés ; jets "
        "d'affaires et cargos sont exclus. Une compagnie est classée à partir "
        "de 300 vols dans la catégorie."
    )
