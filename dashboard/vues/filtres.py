"""Les filtres du radar : compagnie, constructeur, pays, phase, et la recherche de vol."""

from __future__ import annotations

import pandas as pd
import streamlit as st

import liens
import pays
import recherche
from socle.entrepot import load
from socle.texte import PHASE_LABELS, phase_label

#: Libellés lisibles des dimensions filtrables, affichés dans le bandeau.
FILTER_LABELS = {
    "flight_phase": "Phase",
    "manufacturer_group": "Constructeur",
    "origin_country": "Pays",
    "airline_name": "Compagnie ou constructeur",
}


def active_filters() -> dict[str, str]:
    """Filtres en cours, conserves entre deux rendus du fragment.

    Passer par `session_state` est indispensable : le fragment se rejoue tout
    seul (`run_every`), et l'événement de sélection d'un graphe est vide lors
    de ces rejeux automatiques. Sans état persistant, tout filtre disparaîtrait
    à la minute suivante.
    """
    return st.session_state.setdefault("filters", {})


#: Libelle de la valeur "aucun filtre" dans les listes longues.
TOUS = {"origin_country": "Tous les pays"}


def _options_de_filtre() -> dict[str, list[str]]:
    """Valeurs proposees pour chaque dimension filtrable."""
    options = load(
        """
        select
            list_sort(list_distinct(list(flight_phase)))          as phases,
            list_sort(list_distinct(list(origin_country)))        as pays
        from marts.fct_aircraft_positions
        where snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
        """
    ).iloc[0]
    makers = load(
        "select manufacturer_group from marts.dim_aircraft "
        "where manufacturer_group is not null "
        "group by 1 order by manufacturer_group in ('Autre', 'Inconnu'), count(*) desc"
    )["manufacturer_group"].tolist()
    choix = {
        # Dans l'ordre de la legende de la carte, pas dans l'ordre alphabetique.
        "flight_phase": sorted(
            (v for v in options["phases"] if v is not None),
            key=lambda v: list(PHASE_LABELS).index(v) if v in PHASE_LABELS else 99,
        ),
        "manufacturer_group": makers,
        "origin_country": sorted((v for v in options["pays"] if v), key=pays.cle_de_tri),
    }
    return {k: [v for v in valeurs if v is not None] for k, valeurs in choix.items()}


@st.cache_data(ttl=3600, show_spinner=False)
def noms_de_compagnies() -> dict[str, str]:
    """Trois lettres OACI -> compagnie, pour lire celle d'un vol dans son indicatif."""
    lignes = load(
        "select airline_icao, airline_name from marts.dim_airline "
        "where airline_icao is not null and airline_name is not null"
    )
    return dict(zip(lignes["airline_icao"], lignes["airline_name"], strict=True))


def render_recherche_compagnie(positions: pd.DataFrame) -> None:
    """Champ « Compagnie ou constructeur » : toutes celles du relevé affiché.

    La liste se limitait aux quarante premières compagnies : Dassault, ou une
    petite compagnie, n'y figuraient pas. Elle porte désormais tous les noms
    présents sur la carte, du plus au moins fréquent, et retrouve « Air
    France » quand on tape « AirFrance ».
    """
    filters = active_filters()
    presents = recherche.noms_presents(positions)
    courant = filters.get("airline_name")
    choix = list(presents)
    # La compagnie choisie peut quitter le ciel d'un relevé à l'autre : le
    # filtre reste celui que le visiteur a posé, il ne disparaît pas seul.
    if courant and courant not in presents:
        choix.insert(0, courant)

    def libelle(nom: str) -> str:
        genre = presents.get(nom)
        return nom if genre in (None, "compagnie") else f"{nom} ({genre})"

    st.selectbox(
        FILTER_LABELS["airline_name"],
        options=choix,
        index=choix.index(courant) if courant else None,
        format_func=libelle,
        placeholder="Air France, Dassault, KLM…",
        key="filter_airline_name",
    )
    valeur = st.session_state.get("filter_airline_name")
    if valeur is None:
        filters.pop("airline_name", None)
    else:
        filters["airline_name"] = valeur


#: Comment chaque dimension filtree se dit en francais, a l'ecran et dans un lien.
LIBELLES_FILTRES = {
    "origin_country": pays.en_francais,
    "flight_phase": phase_label,
    "manufacturer_group": phase_label,
}


def _filtres_du_lien(filters: dict, choix: dict[str, list[str]], positions) -> None:
    """Pose, une seule fois, les filtres que l'adresse d'arrivee demandait.

    Seule une valeur que la page propose elle-meme est retenue : un lien ne
    peut pas faire afficher un texte de son cru dans un filtre.
    """
    lien = st.session_state.get("lien") or {}
    if st.session_state.get("lien_filtres_poses") or not lien:
        return
    st.session_state["lien_filtres_poses"] = True
    for cle, dimension in liens.FILTRES.items():
        if cle not in lien:
            continue
        if dimension == "airline_name":
            # Une compagnie connue peut n'avoir aucun avion a cette heure.
            options = [*recherche.noms_presents(positions), *noms_de_compagnies().values()]
        else:
            options = choix[dimension]
        trouve = liens.retrouver(lien[cle], options, LIBELLES_FILTRES.get(dimension, str))
        if trouve is not None:
            filters[dimension] = trouve


def render_filters(positions: pd.DataFrame) -> None:
    """Filtres du dernier releve, poses au-dessus de la carte qu'ils restreignent.

    Ils vivaient dans la barre laterale, en quatre listes deroulantes
    identiques ouvertes sur "(tous)" : il fallait ouvrir chaque liste pour
    savoir ce qu'elle contenait. Les dimensions courtes (cinq phases, sept
    constructeurs) sont desormais des pastilles, toutes visibles d'un coup ;
    les longues (pays, compagnies) restent des listes, vides tant que rien
    n'est choisi. Rien de choisi veut dire tout : pas de valeur "(tous)".

    Pourquoi pas un clic sur les graphes : `st.plotly_chart(on_select=...)`
    ne recoit rien d'un camembert, quel que soit le `selection_mode`.
    """
    filters = active_filters()
    choix = _options_de_filtre()
    _filtres_du_lien(filters, choix, positions)

    def lire(dimension: str) -> None:
        valeur = st.session_state.get(f"filter_{dimension}")
        if valeur is None:
            filters.pop(dimension, None)
        else:
            filters[dimension] = valeur

    with st.container(key="filtres"):
        courtes = st.columns([5, 7], gap="large")
        for colonne, dimension in zip(courtes, ("flight_phase", "manufacturer_group"), strict=True):
            with colonne:
                st.pills(
                    FILTER_LABELS[dimension],
                    options=choix[dimension],
                    selection_mode="single",
                    default=filters.get(dimension)
                    if filters.get(dimension) in choix[dimension]
                    else None,
                    format_func=phase_label,
                    key=f"filter_{dimension}",
                )
                lire(dimension)

        longues = st.columns(3, gap="large", vertical_alignment="bottom")
        with longues[0]:
            render_recherche_compagnie(positions)
        with longues[1]:
            dimension = "origin_country"
            courant = filters.get(dimension)
            if courant and courant not in choix[dimension]:
                choix[dimension].insert(0, courant)
            st.selectbox(
                FILTER_LABELS[dimension],
                options=choix[dimension],
                index=choix[dimension].index(courant) if courant else None,
                format_func=pays.en_francais,
                placeholder=TOUS[dimension],
                key=f"filter_{dimension}",
            )
            lire(dimension)
        with longues[2]:
            render_recherche_vol(apply_filters(positions))
        if filters and st.button(
            "Retirer les filtres" if len(filters) > 1 else "Retirer le filtre",
            type="tertiary",
            key="filtres_raz",
        ):
            # Effacer les cles plutot que d'y ecrire None : les widgets
            # repartent de leur valeur par defaut, sans l'avertissement
            # de Streamlit sur une valeur fixee a la fois des deux facons.
            for dimension in FILTER_LABELS:
                st.session_state.pop(f"filter_{dimension}", None)
            filters.clear()
            st.rerun(scope="fragment")


def render_recherche_vol(positions: pd.DataFrame) -> None:
    """Champ "Trouver un vol" : ouvre la fiche d'un appareil par son indicatif.

    Viser une silhouette de onze pixels parmi neuf mille reste un exercice
    d'adresse, surtout sur l'Europe ou l'Amerique du Nord. Taper "AFR4"
    puis choisir AFR470 ouvre la meme fiche, sans viser.
    """
    indicatifs = positions.dropna(subset=["callsign"])
    indicatifs = indicatifs[indicatifs["callsign"].str.strip() != ""]
    par_indicatif = dict(
        zip(indicatifs["callsign"].str.strip(), indicatifs["aircraft_icao24"], strict=True)
    )

    def choisir() -> None:
        # Rappel AVANT le script : on y retient l'appareil, puis on vide le
        # champ, qui redevient pret pour une autre recherche.
        icao = par_indicatif.get(st.session_state.get("recherche_vol"))
        if icao:
            st.session_state["avion_choisi"] = icao
        st.session_state["recherche_vol"] = None

    st.selectbox(
        "Trouver un vol",
        options=sorted(par_indicatif),
        index=None,
        placeholder="Indicatif, par exemple AFR470",
        key="recherche_vol",
        on_change=choisir,
    )


def apply_filters(frame: pd.DataFrame, sauf: str | None = None) -> pd.DataFrame:
    """Restreint un tableau de positions aux filtres actifs (hormis `sauf`)."""
    for dimension, value in active_filters().items():
        if dimension == sauf or dimension not in frame.columns:
            continue
        if dimension == "airline_name":
            # Compagnie, exploitant ou constructeur : voir `recherche`.
            frame = frame[recherche.masque(frame, value)]
        else:
            frame = frame[frame[dimension] == value]
    return frame
