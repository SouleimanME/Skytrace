"""Le fond de carte aéronautique et l'icône des avions, pour deck.gl."""

from __future__ import annotations

import math

import pydeck as pdk
import streamlit as st
from pydeck.types import String as PdkString

import client
from skytrace import routes
from socle.theme import jetons, rgb

#: Taille des silhouettes d'avion, en pixels (constante quel que soit le
#: zoom). Volontairement petite : en vue monde, 8 000 appareils se recouvrent
#: dès que l'icône dépasse une dizaine de pixels, et la carte devient une
#: tache illisible. Le détail se lit en zoomant.
AIRCRAFT_ICON_SIZE = 11

#: Adresse des couches du fond de carte, servies par Streamlit depuis
#: `dashboard/static/carte` (`enableStaticServing`). Le navigateur les
#: telecharge une fois et les garde en cache ; les envoyer dans la
#: description de la carte les ferait repartir a chaque rafraichissement.
FOND_URL = "app/static/carte"

#: Zoom maximal : au-dela, le trait au 1:50 000 000 de Natural Earth devient
#: grossier. Le zoom 7 montre deja une region et ses aeroports.
FOND_ZOOM_MAX = 7

#: Largeur maximale de la carte sur un écran de bureau, en pixels : la
#: colonne de gauche d'un conteneur plafonné à 1 280 px. Sert au cadrage.
CARTE_LARGEUR_MAX_PX = 860


def longitude_cadree(
    longitude: float, zoom: float, largeur_px: float = CARTE_LARGEUR_MAX_PX
) -> float:
    """Centre la carte de sorte que le planisphère en couvre toute la largeur.

    deck.gl ne dessine qu'UN exemplaire du monde, et Streamlit ne laisse pas
    choisir la vue (`repeat`) : il impose la sienne. Centrée sur la médiane
    des avions, vers l'Atlantique, la carte s'arrêtait à l'antiméridien et
    laissait un pan vide à l'ouest de l'Alaska. On décale donc le centre
    juste assez pour que les bords tombent sur ±180°.
    """
    demi = (largeur_px / 2) / (512 * 2**zoom) * 360
    if demi >= 180:
        return 0.0
    return min(max(longitude, -180 + demi), 180 - demi)


#: La molette au-dessus de la carte fait défiler la page ; Ctrl + molette zoome.
#:
#: deck.gl capturait la molette pour zoomer : en descendant la page, dès
#: que le pointeur passait sur la carte, on restait bloqué à zoomer. La vue
#: pydeck ne peut pas couper ce réglage, Streamlit impose `controller: true`.
#: Ce script, posé une fois, arrête l'évènement avant deck.gl sans annuler
#: le défilement. Code fixe, aucune donnée de visiteur n'y entre.
MOLETTE_JS = client.lire("molette.html")


def _canevas(pas: int = 15) -> list[dict]:
    """Meridiens et paralleles tous les `pas` degres, comme sur une carte."""
    lignes = [{"path": [[lon, -80], [lon, 80]]} for lon in range(-180, 181, pas)]
    lignes += [{"path": [[-180, lat], [180, lat]]} for lat in range(-75, 76, pas)]
    return lignes


def fond_de_carte() -> list[pdk.Layer]:
    """Le fond du radar : terres, lacs, frontieres et canevas, sans tuiles.

    Il remplace les tuiles de CARTO, faites d'OpenStreetMap : routes,
    quartiers et parcs, utiles a un automobiliste et a personne qui regarde
    des avions. Ce fond-ci est dessine par deck.gl a partir de Natural Earth
    (domaine public), aux couleurs du theme, et ne depend d'aucun serveur de
    tuiles tiers. La mer est le fond CSS du conteneur.
    """
    commun = {"pickable": False, "stroked": True}
    return [
        pdk.Layer(
            "PathLayer",
            data=_canevas(),
            id="fond-canevas",
            get_path="path",
            get_color=rgb(jetons()["canevas"]),
            width_min_pixels=1,
            get_width=1,
            pickable=False,
        ),
        pdk.Layer(
            "GeoJsonLayer",
            data=f"{FOND_URL}/terres.geojson",
            id="fond-terres",
            filled=True,
            get_fill_color=rgb(jetons()["terre"]),
            get_line_color=rgb(jetons()["cote"]),
            line_width_min_pixels=1,
            **commun,
        ),
        pdk.Layer(
            "GeoJsonLayer",
            data=f"{FOND_URL}/lacs.geojson",
            id="fond-lacs",
            filled=True,
            get_fill_color=rgb(jetons()["eau"]),
            get_line_color=rgb(jetons()["cote"]),
            line_width_min_pixels=0.6,
            **commun,
        ),
        pdk.Layer(
            "GeoJsonLayer",
            data=f"{FOND_URL}/frontieres.geojson",
            id="fond-frontieres",
            filled=False,
            get_line_color=rgb(jetons()["frontiere"]),
            line_width_min_pixels=0.8,
            **commun,
        ),
    ]


@st.cache_resource(show_spinner=False)
def aircraft_icon() -> tuple[str, dict]:
    """Silhouette d'avion, générée puis embarquée en data URI.

    Dessinée à la volée plutôt que chargée depuis un fichier ou un CDN : pas
    d'actif binaire à versionner, et rien à télécharger au rendu (une règle
    de sécurité stricte côté Streamlit Cloud bloquerait un hôte externe).

    L'icône est peinte en blanc et déclarée `mask: true` : deck.gl s'en sert
    alors comme pochoir et applique la couleur de chaque appareil, ce qui
    évite de générer une icône par phase de vol.

    Renvoie un PLANCHIER (`iconAtlas` + `iconMapping`) et non une icône par
    appareil. La nuance est tout sauf cosmétique : attachée à chaque ligne,
    l'image encodée - 1 130 caractères - repartait 13 000 fois à chaque
    rechargement, soit 15 Mo de JSON pour redessiner la même silhouette.
    Déclarée une seule fois au niveau du calque, chaque appareil ne
    transporte plus qu'un nom.
    """
    import base64
    from io import BytesIO

    from PIL import Image, ImageDraw

    size = 128
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # Nez vers le HAUT : deck.gl considère 0 degré comme pointant vers le nord.
    draw.polygon(
        [
            (64, 5),
            (69, 26),
            (71, 48),
            (124, 78),
            (124, 92),
            (71, 78),
            (69, 101),
            (83, 115),
            (83, 123),
            (64, 116),
            (45, 123),
            (45, 115),
            (59, 101),
            (57, 78),
            (4, 92),
            (4, 78),
            (57, 48),
            (59, 26),
        ],
        fill=(255, 255, 255, 255),
    )

    buffer = BytesIO()
    image.save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    atlas = f"data:image/png;base64,{encoded}"
    mapping = {
        ICON_NAME: {
            "x": 0,
            "y": 0,
            "width": size,
            "height": size,
            "anchorX": size // 2,
            "anchorY": size // 2,
            "mask": True,
        }
    }
    return atlas, mapping


#: Nom de l'unique icône du planchier. Chaque appareil ne transporte que ce
#: nom : le PNG, lui, n'est transmis qu'une fois (voir `aircraft_icon`).
ICON_NAME = "avion"

AIRCRAFT_ICON_ATLAS, AIRCRAFT_ICON_MAPPING = aircraft_icon()


def calques_selection(avion: dict | None, trajet, coherent: bool) -> tuple[list, list]:
    """Calques de l'appareil choisi : (sous les avions, au-dessus des avions).

    Sous les avions, l'itineraire sur le grand cercle : la partie deja
    parcourue en trait plein, le reste plus pale, et les deux aeroports
    nommes par leur code. Au-dessus, un cercle autour de l'appareil, pour le
    retrouver parmi les autres. Un itineraire incoherent avec la position
    n'est pas dessine (voir `routes.est_coherent`).
    """
    if not avion:
        return [], []
    lat, lon = float(avion["latitude"]), float(avion["longitude"])
    accent = rgb(jetons()["accent"])
    dessous: list = []
    if trajet is not None and coherent:
        d, a = trajet.depart, trajet.arrivee
        fait = routes.grand_cercle(d.latitude, d.longitude, lat, lon)
        reste = routes.grand_cercle(lat, lon, a.latitude, a.longitude)
        # Le reste repart de la position, dont la longitude a pu etre
        # "deroulee" dans le premier trace : on l'aligne pour rester continu.
        decalage = fait[-1][0] - reste[0][0]
        reste = [[x + decalage, y] for x, y in reste]
        bouts = [
            {"position": fait[0], "code": d.code},
            {"position": reste[-1], "code": a.code},
        ]
        dessous = [
            pdk.Layer(
                "PathLayer",
                data=[{"path": reste}],
                id="itineraire-reste",
                get_path="path",
                get_color=[*accent, 90],
                width_min_pixels=2,
                get_width=2,
            ),
            pdk.Layer(
                "PathLayer",
                data=[{"path": fait}],
                id="itineraire-fait",
                get_path="path",
                get_color=[*accent, 230],
                width_min_pixels=2.5,
                get_width=2,
            ),
            pdk.Layer(
                "ScatterplotLayer",
                data=bouts,
                id="itineraire-aeroports",
                get_position="position",
                get_fill_color=rgb(jetons()["raised"]),
                get_line_color=accent,
                stroked=True,
                filled=True,
                get_radius=1,
                radius_min_pixels=5,
                line_width_min_pixels=2,
            ),
            pdk.Layer(
                "TextLayer",
                data=bouts,
                id="itineraire-codes",
                get_position="position",
                get_text="code",
                get_color=rgb(jetons()["text"]),
                get_size=14,
                font_family=PdkString("Archivo, sans-serif"),
                font_weight=700,
                get_pixel_offset=[0, -16],
                outline_width=3,
                outline_color=rgb(jetons()["bg"]),
                font_settings={"sdf": True},
            ),
        ]
    dessus = [
        pdk.Layer(
            "ScatterplotLayer",
            data=[{"position": [lon, lat]}],
            id="avion-choisi",
            get_position="position",
            get_line_color=rgb(jetons()["text"]),
            stroked=True,
            filled=False,
            get_radius=1,
            radius_min_pixels=13,
            line_width_min_pixels=2,
        )
    ]
    return dessous, dessus


def cadrage_selection(avion: dict | None, trajet, coherent: bool, plancher: float) -> dict | None:
    """Vue centree sur le vol choisi : tout son itineraire, ou l'appareil seul.

    Sans ce recadrage, choisir AFR283 depuis la recherche dessinait
    Paris-Tokyo hors du cadre, la carte restant centree sur les Ameriques.
    """
    if not avion:
        return None
    lat, lon = float(avion["latitude"]), float(avion["longitude"])
    if trajet is None or not coherent:
        return {"latitude": lat, "longitude": lon, "zoom": 5.0}
    d, a = trajet.depart, trajet.arrivee
    points = routes.grand_cercle(d.latitude, d.longitude, a.latitude, a.longitude)
    lons, lats = [x for x, _ in points], [y for _, y in points]
    span = max(max(lats) - min(lats), (max(lons) - min(lons)) / 1.8, 1.0)
    return {
        "latitude": (max(lats) + min(lats)) / 2,
        "longitude": (max(lons) + min(lons)) / 2,
        "zoom": max(plancher, min(FOND_ZOOM_MAX, 6.6 - math.log2(span))),
    }
