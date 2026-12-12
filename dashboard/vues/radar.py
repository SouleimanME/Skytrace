"""La carte du radar : relevé ou direct, sélection d'un avion, phases de vol."""

from __future__ import annotations

import math
import time
import zlib
from datetime import UTC, datetime

import pandas as pd
import plotly.express as px
import pydeck as pdk
import streamlit as st
from pydeck.types import String as PdkString

import pays
import recherche
from skytrace import live
from socle.cadre import choix_obligatoire, section
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.reglages import SETTINGS
from socle.texte import phase_label
from socle.theme import couleurs_phases, is_handheld, jetons, rgb_phases
from vues.fiche import render_aircraft_card
from vues.filtres import active_filters, apply_filters, noms_de_compagnies, render_filters
from vues.fond import (
    AIRCRAFT_ICON_ATLAS,
    AIRCRAFT_ICON_MAPPING,
    AIRCRAFT_ICON_SIZE,
    FOND_URL,
    FOND_ZOOM_MAX,
    ICON_NAME,
    MOLETTE_JS,
    cadrage_selection,
    calques_selection,
    fond_de_carte,
    longitude_cadree,
)
from vues.normale import render_habitudes
from vues.parcours import vol_de


def selection_scope(positions: pd.DataFrame) -> str | None:
    """Empreinte du contenu affiché sur la carte.

    Sert de clé au composant. Streamlit mémorise une sélection comme un RANG
    dans le tableau transmis, pas comme un identifiant d'aéronef : dès que ce
    tableau change - nouveau relevé, ou filtre modifié - le même rang
    désignerait un autre appareil, et la fiche afficherait tranquillement les
    informations d'un avion que personne n'a cliqué. Deux contenus différents
    donnent donc deux composants distincts, et la sélection est remise à zéro
    plutôt que faussée.
    """
    if positions.empty:
        return None
    snapshot = positions["snapshot_at"].iloc[0]
    # Les appareils eux-memes, pas seulement leur nombre : deux compagnies de
    # quarante avions donnaient la meme cle, donc la fiche d'un autre avion.
    appareils = zlib.crc32("".join(positions["aircraft_icao24"].astype(str)).encode())
    return f"{snapshot:%Y%m%d%H%M%S}_{len(positions)}_{appareils:08x}"


def _picked_aircraft(selection) -> dict | None:
    """Extrait l'appareil cliqué d'un événement de sélection deck.gl."""
    try:
        objects = selection.selection["objects"]
    except (AttributeError, KeyError, TypeError):
        return None
    for rows in objects.values():
        if rows:
            return rows[0]
    return None


def avion_choisi(cle_carte: str, positions: pd.DataFrame) -> dict | None:
    """Appareil dont la fiche est ouverte : dernier clic sur la carte, ou recherche.

    L'appareil choisi est retenu par son adresse OACI, hors du composant :
    la fiche survit ainsi au rafraichissement de la minute suivante, qui
    remplace la carte (nouvelle cle, donc selection vide). Seul un clic sur
    CETTE carte la modifie : sur un appareil, il ouvre sa fiche ; dans le
    vide, il la ferme. La recherche par indicatif ecrit au meme endroit.
    """
    etat = st.session_state
    pick = _picked_aircraft(etat.get(cle_carte))
    icao_carte = pick.get("aircraft_icao24") if pick else None
    precedent = etat.get("_clic_carte")
    if precedent is None or precedent[0] != cle_carte:
        etat["_clic_carte"] = (cle_carte, icao_carte)
        if icao_carte:
            etat["avion_choisi"] = icao_carte
    elif precedent[1] != icao_carte:
        etat["_clic_carte"] = (cle_carte, icao_carte)
        etat["avion_choisi"] = icao_carte

    icao = etat.get("avion_choisi")
    ligne = positions.loc[positions["aircraft_icao24"] == icao] if icao else positions.iloc[0:0]
    if ligne.empty:
        return None
    # Une colonne vide devient NaN en sortie de pandas, et NaN est "vrai" au
    # sens booleen : sans cette normalisation, `airline or operator` rendrait
    # le NaN et la fiche afficherait "nan" comme nom de compagnie.
    return {
        cle: None if isinstance(val, float) and pd.isna(val) else val
        for cle, val in ligne.iloc[0].to_dict().items()
    }


#: Les deux sources de la carte. Le reste de la page lit toujours l'entrepot.
SOURCES_CARTE = {"direct": "En direct", "stocke": "Dernier relevé stocké"}

#: Attente maximale du direct par la page. Au-dela, la carte montre le dernier
#: releve stocke ; la lecture continue en tache de fond et servira au suivant.
ATTENTE_DIRECT_S = 4.0


@st.cache_resource(show_spinner=False)
def lecteur_direct() -> live.LecteurDirect:
    """Lecteur du direct PARTAGE par tous les visiteurs (voir `live.LecteurDirect`).

    Une lecture par tranche (`live.intervalle_s`) pour tout le monde : aucune
    session ne rappelle OpenSky tant que la tranche ne change pas, et un echec
    est garde de meme, pour ne pas marteler une source en panne.
    """
    return live.LecteurDirect(lambda: live.lire(SETTINGS))


@st.cache_data(ttl=600, show_spinner=False)
def _enrichir_direct(lu_le: str, _direct: live.Direct) -> pd.DataFrame:
    """Positions en direct + constructeur et compagnie de `dim_aircraft`.

    Comme pour le releve stocke : filtres et fiche fonctionnent a l'identique.
    `lu_le` identifie la lecture ; le `_direct`, non hache, l'accompagne.
    """
    _ = lu_le
    aeronefs = load(
        """
        select a.aircraft_icao24,
            coalesce(a.manufacturer_group, 'Inconnu') as manufacturer_group,
            a.airline_name, a.registration, a.aircraft_type, a.manufacturer,
            a.model, a.operator, a.built_year, a.airline_country, a.airline_source
        from marts.dim_aircraft a
        where a.aircraft_icao24 in (select unnest(?::varchar[]))
        """,
        (_direct.positions["aircraft_icao24"].tolist(),),
    )
    positions = _direct.positions.merge(aeronefs, on="aircraft_icao24", how="left")
    positions["manufacturer_group"] = positions["manufacturer_group"].fillna("Inconnu")
    return positions


def positions_en_direct() -> tuple[pd.DataFrame | None, live.Direct]:

    tranche = int(time.time() // live.intervalle_s(SETTINGS))
    direct = lecteur_direct().obtenir(tranche, attente_s=ATTENTE_DIRECT_S)
    # Lecture affichée : la veille relance la page quand une plus récente est prête.
    st.session_state["direct_affiche"] = (
        direct.lu_le if direct is not None and direct.positions is not None else None
    )
    if direct is None:
        return None, live.Direct(
            positions=None, lu_le=datetime.now(UTC), erreur="OpenSky tarde à répondre"
        )
    if direct.positions is None:
        return None, direct
    return _enrichir_direct(direct.lu_le.isoformat(), direct), direct


#: La jointure avec la dimension aéronef apporte le constructeur et la
#: compagnie, qui servent de filtres sur la carte.
REQUETE_DERNIER_RELEVE = """
    select
        p.latitude, p.longitude, p.callsign, p.origin_country, p.heading_deg,
        p.barometric_altitude_ft, p.ground_speed_kt, p.flight_phase,
        p.aircraft_icao24, p.snapshot_at, p.emergency_kind,
        coalesce(a.manufacturer_group, 'Inconnu') as manufacturer_group,
        a.airline_name, a.registration, a.aircraft_type, a.manufacturer,
        a.model, a.operator, a.built_year, a.airline_country, a.airline_source
    from marts.fct_aircraft_positions p
    left join marts.dim_aircraft a using (aircraft_icao24)
    where p.snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
      and not p.is_position_stale
"""

REQUETE_ECARTEES = """
    select count(*) as n
    from marts.fct_aircraft_positions
    where snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
      and is_position_stale
"""


def _positions_affichees(source: str) -> tuple[pd.DataFrame, int, live.Direct | None]:
    """Les positions à dessiner, le nombre d'écartées, et la lecture directe s'il y en a une.

    Les positions périmées sont ÉCARTÉES de la carte. OpenSky conserve le
    dernier point connu d'un appareil sorti de couverture : dessiner sur une
    carte du trafic courant un point vieux de plusieurs heures, c'est affirmer
    une présence qui n'a pas été observée. Leur compte est affiché sous la
    carte plutôt que passé sous silence.
    """
    if source == "direct":
        positions, direct = positions_en_direct()
        if positions is not None:
            return positions, direct.ecartees, direct
        st.caption(
            f"Direct indisponible ({direct.erreur}) : la carte montre le dernier relevé stocké."
        )
    return load(REQUETE_DERNIER_RELEVE), int(load(REQUETE_ECARTEES).iloc[0]["n"]), None


def _donnees_du_calque(latest: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par silhouette d'avion, orientée selon son cap réel.

    L'image donne alors les flux (couloirs transatlantiques, approches
    d'aéroport) qu'un simple point ne montre pas. deck.gl dessine sur GPU :
    les milliers d'aéronefs d'un relevé mondial passent sans échantillonnage.

    Le calque ne transporte QUE le strict nécessaire au rendu et à
    l'infobulle. Tout le reste (immatriculation, modèle, année) est relu côté
    serveur au moment du clic : inutile d'expédier au navigateur, treize mille
    fois, des informations dont une seule ligne servira.
    """
    couleurs = rgb_phases()
    plotted = pd.DataFrame(
        {
            "longitude": latest["longitude"],
            "latitude": latest["latitude"],
            "angle": -latest["heading_deg"].fillna(0),
            "colour": [couleurs.get(p, (150, 160, 180)) for p in latest["flight_phase"]],
            "icon": ICON_NAME,
            "callsign": latest["callsign"].fillna("(sans indicatif)"),
            "origin_country": latest["origin_country"].map(pays.en_francais),
            "flight_phase": latest["flight_phase"].map(phase_label),
            "aircraft_icao24": latest["aircraft_icao24"],
            "altitude_txt": latest["barometric_altitude_ft"].map(
                lambda v: "-" if pd.isna(v) else f"{v:,.0f} ft".replace(",", " ")
            ),
            "vitesse_txt": latest["ground_speed_kt"].map(
                lambda v: "-" if pd.isna(v) else f"{v:.0f} kt"
            ),
        }
    )

    # deck.gl reçoit le calque sous forme de JSON strict, analyse par le
    # navigateur. Or une colonne vide en base devient un NaN pandas, que
    # Python sérialise en littéral `NaN` - refusé par JSON.parse, ce qui
    # ferait disparaître la carte entière. On repasse donc les colonnes
    # facultatives en `null` avant l'envoi.
    for column in ("callsign", "origin_country", "flight_phase", "aircraft_icao24"):
        plotted[column] = plotted[column].astype(object).where(plotted[column].notna(), None)
    return plotted


def _cadrage(plotted: pd.DataFrame, handheld: bool) -> tuple[float, float]:
    """Le zoom qui montre toute la donnée, et le plancher de zoom de l'écran.

    Cadrer sur la donnée réelle plutôt qu'à un zoom fixe garde la page lisible
    que la zone soit la France ou le monde. Le plancher dépend de la largeur
    disponible : une tuile deck.gl fait 512 pixels, donc au zoom 1 le globe en
    occupe 1 024. Cela tient sur un écran de bureau, mais déborde des 343
    pixels d'un téléphone, où l'on ne voyait que les Amériques.
    """
    lat_span = plotted["latitude"].max() - plotted["latitude"].min()
    lon_span = plotted["longitude"].max() - plotted["longitude"].min()
    span = max(lat_span, lon_span / 1.8, 1.0)
    zoom_floor = -0.6 if handheld else 1.0
    return max(zoom_floor, min(6.5, 7.2 - math.log2(span))), zoom_floor


def _calque_avions(plotted: pd.DataFrame) -> pdk.Layer:
    # Attention : pydeck transforme toute CHAÎNE de caractères en
    # accesseur de colonne. Passer `size_units="pixels"` produisait
    # `sizeUnits: @@=pixels`, soit "lis la colonne pixels" - colonne
    # inexistante, d'où un dimensionnement aberrant. Les unités en
    # pixels étant déjà le défaut de deck.gl, on ne les précise pas ;
    # seules des valeurs NUMÉRIQUES sont passées ici.
    return pdk.Layer(
        "IconLayer",
        data=plotted,
        get_icon="icon",
        # `PdkString` marque une chaîne LITTÉRALE. Sans elle, pydeck
        # applique sa règle habituelle - toute chaîne devient un
        # accesseur de colonne - et émet `iconAtlas: @@=data:image/png...`,
        # que deck.gl tente alors d'évaluer comme une expression. Même
        # piège que `size_units="pixels"` en son temps.
        icon_atlas=PdkString(AIRCRAFT_ICON_ATLAS),
        icon_mapping=AIRCRAFT_ICON_MAPPING,
        get_position=["longitude", "latitude"],
        get_angle="angle",
        get_color="colour",
        # Identifiant FIXE. pydeck en génère un aléatoire à chaque
        # construction ; la sélection étant rattachée à l'identifiant
        # du calque, elle serait perdue à chaque rechargement de page.
        id="aeronefs",
        get_size=AIRCRAFT_ICON_SIZE,
        size_min_pixels=5,
        size_max_pixels=AIRCRAFT_ICON_SIZE,
        opacity=0.9,
        pickable=True,
        # Surbrillance au survol, calculée sur le GPU : le retour est
        # immédiat, sans aller-retour avec le serveur. On sait ce que
        # l'on s'apprête à sélectionner avant de cliquer.
        auto_highlight=True,
        highlight_color=[22, 33, 44, 255],
    )


def _infobulle() -> dict:
    encres = jetons()
    return {
        "html": (
            "<b>{callsign}</b><br/>{origin_country}"
            "<br/>{altitude_txt}, {vitesse_txt}"
            "<br/><span style='opacity:.7'>{flight_phase}</span>"
        ),
        "style": {
            "backgroundColor": encres["raised"],
            "color": encres["text"],
            "fontFamily": "Archivo, sans-serif",
            "fontSize": "13px",
            "border": f"1px solid {encres['text']}",
            "borderRadius": "3px",
        },
    }


def _render_legende(n: int, ecartees: int, direct: live.Direct | None, handheld: bool) -> None:
    """Ce que la carte montre, ce qu'elle écarte, et pourquoi elle a des vides."""
    if direct is not None:
        compte = (
            f"{n:,}".replace(",", " ") + " aéronefs en ce moment, lus chez OpenSky à "
            f"{direct.lu_le:%H h %M} UTC, mis à jour toutes les "
            f"{-(-live.intervalle_s(SETTINGS) // 60)} minutes environ. "
        )
    else:
        compte = f"{n:,} aéronefs du dernier relevé. ".replace(",", " ")
    if ecartees:
        compte += f"{ecartees} position(s) écartée(s), transmises il y a plus de cinq minutes. "
    biais = (
        "**Les zones vides ne sont pas des zones sans trafic** : le "
        "réseau OpenSky repose sur des récepteurs bénévoles, denses en "
        "Europe et en Amérique du Nord, rares ailleurs. Les volumes ne "
        "sont pas comparables d'une région à l'autre."
    )
    if handheld:
        # Six lignes de légende sous une carte de 400 pixels, c'est un
        # mur de texte. On garde l'avertissement sur le biais - il
        # conditionne la lecture de la carte, on ne peut pas le
        # supprimer - et on renvoie le reste à la version large.
        st.caption(compte + "Toucher un appareil affiche sa fiche.")
        st.caption(biais)
    else:
        st.caption(
            compte + "Cliquer sur un appareil affiche sa fiche ; Ctrl + molette "
            "zoome. Chaque "
            "silhouette est orientée selon le cap réel ; la couleur "
            "indique la phase de vol. " + biais
        )


def _render_carte(latest: pd.DataFrame, ecartees: int, direct: live.Direct | None) -> None:
    """La carte, sa légende, et la fiche de l'avion choisi."""
    plotted = _donnees_du_calque(latest)
    handheld = is_handheld()
    zoom, zoom_floor = _cadrage(plotted, handheld)

    # L'appareil choisi et son itineraire sont connus AVANT de construire la
    # carte : l'itineraire s'y dessine.
    cle_carte = f"carte_{selection_scope(latest)}"
    avion = avion_choisi(cle_carte, latest)
    trajet, coherent, depart, contredit = vol_de(avion)
    dessous, dessus = calques_selection(avion, trajet, coherent)

    # `on_select` rend le calque cliquable : contrairement aux
    # camemberts Plotly, deck.gl expose bien l'objet sélectionné.
    deck = pdk.Deck(
        layers=[*fond_de_carte(), *dessous, _calque_avions(plotted), *dessus],
        initial_view_state=pdk.ViewState(
            **cadrage_selection(avion, trajet, coherent, zoom_floor)
            or {
                "latitude": float(plotted["latitude"].median()),
                "longitude": longitude_cadree(
                    float(plotted["longitude"].median()), min(zoom, FOND_ZOOM_MAX)
                ),
                "zoom": min(zoom, FOND_ZOOM_MAX),
            },
            max_zoom=FOND_ZOOM_MAX,
        ),
        # Style VIDE plutot que None : avec None, Streamlit remet les
        # tuiles de CARTO. Le fond est fait des calques ci-dessus.
        map_style=f"{FOND_URL}/style.json",
        tooltip=_infobulle(),
    )
    # Tolérance de visée. Une silhouette fait neuf pixels : exiger le
    # pixel exact rend la sélection frustrante. deck.gl cherche dans un
    # rayon autour du point désigné et retient l'appareil le plus
    # proche. Un doigt couvre une quarantaine de pixels contre deux ou
    # trois pour un curseur : viser au pixel près y est impossible, le
    # rayon est donc nettement plus large sur écran tactile.
    deck.picking_radius = 24 if handheld else 14

    st.html(MOLETTE_JS, unsafe_allow_javascript=True)
    st.pydeck_chart(
        deck,
        height=400 if handheld else 560,
        on_select="rerun",
        selection_mode="single-object",
        key=cle_carte,
    )
    _render_legende(len(plotted), ecartees, direct, handheld)
    render_aircraft_card(avion, trajet, coherent, depart=depart, contredit=contredit)


def _render_phases(latest_all: pd.DataFrame, latest: pd.DataFrame) -> None:
    """La répartition par phase de vol, et deux médianes."""
    # Le camembert se calculé sur les données NON filtrées par phase :
    # sinon, cliquer sur "croisiere" ne laisserait qu'une seule part et
    # l'on ne pourrait plus revenir en arriere depuis le graphe.
    phase_source = apply_filters(latest_all, sauf="flight_phase")

    phases = phase_source.groupby("flight_phase").size().reset_index(name="aeronefs")
    phases["libelle"] = phases["flight_phase"].map(phase_label)
    selected_phase = active_filters().get("flight_phase")
    # BARRES HORIZONTALES PLUTOT QU'UN CAMEMBERT. Cinq parts dans une
    # colonne étroite obligeaient Plotly à incliner les étiquettes,
    # qui finissaient par se chevaucher et déborder du cercle - c'était
    # l'élément le plus laid de la page. Des barres alignées se lisent
    # mieux : l'œil compare des longueurs sur une base commune, pas des
    # angles. Et le libellé tient à côté, horizontal, toujours lisible.
    phases = phases.sort_values("aeronefs")
    total = int(phases["aeronefs"].sum())
    phases["part"] = phases["aeronefs"] / max(total, 1)
    barres = px.bar(
        phases,
        x="aeronefs",
        y="libelle",
        orientation="h",
        color="flight_phase",
        color_discrete_map=couleurs_phases(),
        labels={"aeronefs": "", "libelle": ""},
        text=[
            f"{n:,}".replace(",", " ") + f"  ({100 * p:.0f} %)"
            for n, p in zip(phases["aeronefs"], phases["part"], strict=True)
        ],
    )
    barres.update_traces(
        textposition="outside",
        textfont={"family": "Archivo, sans-serif", "size": 10},
        # La part filtrée garde son opacité pleine, les autres
        # s'effacent : le filtre actif se voit sur le graphe lui-même.
        marker={
            "opacity": [
                1.0 if (selected_phase is None or p == selected_phase) else 0.35
                for p in phases["flight_phase"]
            ]
        },
        cliponaxis=False,
    )
    style_fig(barres, height=240)
    barres.update_layout(
        showlegend=False,
        margin={"l": 4, "r": 72, "t": 4, "b": 0},
        bargap=0.35,
    )
    barres.update_xaxes(visible=False)
    barres.update_yaxes(automargin=True, ticklabelstandoff=6)
    graphique(barres, "phases_de_vol", "Phases de vol au relevé affiché")

    st.metric(
        "Altitude médiane",
        f"{latest['barometric_altitude_ft'].median():,.0f} ft".replace(",", " "),
    )
    st.metric("Vitesse médiane", f"{latest['ground_speed_kt'].median():.0f} kt")


def render_radar() -> None:
    """Carte du trafic (en direct ou dernier relevé), fiche appareil, phases."""
    source = choix_obligatoire(
        "Source de la carte",
        SOURCES_CARTE,
        key="source_carte",
        label_visibility="collapsed",
    )
    latest_all, ecartees, direct = _positions_affichees(source)
    st.subheader("Trafic en direct" if direct is not None else "Dernier relevé")

    latest_all = latest_all.assign(
        compagnie_du_vol=recherche.compagnies_du_vol(latest_all["callsign"], noms_de_compagnies())
    )
    render_filters(latest_all)
    latest = apply_filters(latest_all)

    map_column, phase_column = st.columns([3, 1])
    with map_column:
        if latest.empty:
            st.info(
                "Aucun avion de ce relevé ne correspond à ces filtres. "
                "« Retirer les filtres » remet tout le trafic sur la carte."
                if active_filters()
                else "Aucune position dans ce relevé."
            )
        else:
            _render_carte(latest, ecartees, direct)
    with phase_column:
        if not latest.empty:
            _render_phases(latest_all, latest)

    section("Comparé à d'habitude", render_habitudes, latest_all, direct is not None)
