"""L'habillage de la page : jetons de couleur, feuille de style, thème clair ou sombre.

Le thème dépend du LECTEUR, pas du processus : les couleurs se demandent donc
par une fonction (`jetons()`, `palette()`), jamais par une constante de module,
qui resterait celle du premier visiteur."""

from __future__ import annotations

import streamlit as st

import client

#: Les mêmes jetons que la feuille de style, côté Python. Plotly et deck.gl
#: rendent sans voir les variables CSS : sans cette table, les graphes
#: garderaient leur propre palette et dériveraient du reste de la page. Toute
#: modification ici doit se refléter dans le bloc `:root` de THEME_CSS et dans
#: `.streamlit/config.toml`, et réciproquement.
TOKENS_CARTE = {
    "bg": "#F2F4F1",
    "surface": "#FAFBF9",
    "raised": "#FFFFFF",
    "text": "#16212C",
    "muted": "#4E5A66",
    "dim": "#66717B",
    "line": "#D3D9D8",
    "line_strong": "#A9B3B5",
    # Magenta des cartes VFR : la donnée et l'élément actif, rien d'autre.
    "accent": "#A1185A",
    "accent_soft": "rgba(161,24,90,0.12)",
    # Bleu OACI : ce qu'un modèle a rédigé, et la série secondaire.
    "blue": "#1C5A9C",
    # Couleurs de statut : elles portent un sens, donc elles subsistent.
    "ok": "#2E7A4E",
    "warn": "#9A6514",
    "err": "#B3261E",
    # Hors de la feuille de style : grille des graphes, fond du code.
    "grid": "#E1E6E5",
    "code_bg": "#E8ECE8",
    "plotly": "plotly_white",
    # Fond de carte, dessine par deck.gl et Plotly a partir de Natural Earth
    # (voir `fond_de_carte`). Les couleurs d'une carte OACI : mer bleu pale,
    # terre papier, trait de cote bleu, frontieres d'un mauve discret.
    "eau": "#D5E2E8",
    "terre": "#F8F9F5",
    "cote": "#8FA9B8",
    "frontiere": "#C4A6B8",
    "canevas": "#BCCED7",
}

#: La CARTE DE NUIT : les memes encres sous l'eclairage d'un poste de
#: pilotage. Fond bleu ardoise profond plutot que noir (le noir pur fait
#: vibrer le texte clair), papier devenu encre claire, et un magenta et un
#: bleu remontes en luminosite pour garder leur sens. Chaque couleur de texte
#: depasse 5,3:1 sur le fond le plus clair (`surface`).
TOKENS_NUIT = {
    "bg": "#0E1720",
    "surface": "#15212B",
    "raised": "#1A2833",
    "text": "#E3E7E1",
    "muted": "#A9B4BC",
    "dim": "#8A96A0",
    "line": "#283642",
    "line_strong": "#42515D",
    "accent": "#E46AA2",
    "accent_soft": "rgba(228,106,162,0.16)",
    "blue": "#7DAAE3",
    "ok": "#6CC08F",
    "warn": "#DDAA4E",
    "err": "#F2837A",
    "grid": "#22303B",
    "code_bg": "#1A2833",
    "plotly": "plotly_dark",
    "eau": "#09121A",
    "terre": "#172530",
    "cote": "#3A5A70",
    "frontiere": "#4E4458",
    "canevas": "#1B2C39",
}

#: Sonde de theme : un composant sans rendu qui lit, dans le navigateur, la
#: couleur de fond REELLEMENT affichee.
#:
#: POURQUOI. Le lecteur choisit son theme dans le menu de Streamlit, et le
#: serveur ne l'apprend que par `st.context.theme`, que Streamlit documente
#: comme faux pendant un changement (issue 11920) : passer de Sombre a Clair
#: laissait les encres de nuit sur une page claire, texte blanc sur blanc.
#:
#: La sonde fait deux choses. Elle pose `data-skytrace` sur la page, et la
#: feuille de style bascule aussitot, sans attendre le serveur. Et si le
#: serveur a rendu l'autre theme, elle lui renvoie le bon, ce qui relance le
#: script : Plotly et deck.gl, qui ne lisent pas le CSS, suivent alors.
SONDE_THEME_JS = client.lire("sonde_theme.js")


def mode_nuit() -> bool:
    """Vrai si la page affiche le theme sombre (choix du lecteur ou du systeme).

    La sonde fait foi des qu'elle a parle ; avant, au tout premier rendu,
    `st.context.theme` donne une premiere estimation que la sonde corrige.
    """
    sonde = st.session_state.get("sonde_theme") or {}
    if sonde.get("theme") in {"dark", "light"}:
        return sonde["theme"] == "dark"
    try:
        return st.context.theme.type == "dark"
    except Exception:  # noqa: BLE001 - hors contexte de requete
        return False


#: Ordre des couleurs des graphes : les deux encres de sens d'abord, puis des
#: teintes de carte (ocre du relief, vert des terrains, ardoise).
PALETTE_CARTE = ["#A1185A", "#1C5A9C", "#B0761A", "#2E7A4E", "#66727C", "#D47FA6", "#7FA3CC"]
PALETTE_NUIT = ["#E46AA2", "#7DAAE3", "#DDAA4E", "#6CC08F", "#8C98A2", "#F2A9C9", "#B9D0EE"]


def jetons() -> dict[str, str]:
    """Les encres du thème que voit CE lecteur."""
    return TOKENS_NUIT if mode_nuit() else TOKENS_CARTE


def palette() -> list[str]:
    """Les couleurs des séries, dans l'ordre, pour le thème de ce lecteur."""
    return PALETTE_NUIT if mode_nuit() else PALETTE_CARTE


def couleurs_phases() -> dict[str, str]:
    """Une phase de vol = une couleur.

    La croisière, phase majoritaire, prend le magenta : c'est elle qui dessine
    les couloirs aériens sur la carte. Montée et descente se distinguent aussi
    par la luminosité (bleu sombre, ocre clair), donc restent lisibles pour un
    daltonisme rouge-vert.
    """
    teintes = palette()
    return {
        "croisiere": teintes[0],
        "montee": teintes[1],
        "descente": teintes[2],
        "sol": teintes[4],
        "inconnu": "#566370" if mode_nuit() else "#AEB7BC",
    }


def rgb_phases() -> dict[str, tuple[int, ...]]:
    """Les mêmes teintes en RGB, pour deck.gl, qui ne lit pas l'hexadécimal."""
    return {phase: tuple(rgb(teinte)) for phase, teinte in couleurs_phases().items()}


THEME_CSS = client.lire("theme.css") + client.lire("chargement.css")

#: Fragments d'agent utilisateur des terminaux tenus en main.
HANDHELD_HINTS = ("android", "iphone", "ipod", "ipad", "windows phone", "mobile")


def is_handheld() -> bool:
    """Vrai si la page est servie à un telephone ou une tablette.

    La mise en forme se règle en CSS, mais deux choses ne s'y pretent pas :
    le zoom initial de la carte et sa hauteur sont des valeurs passées a
    deck.gl, pas des propriétés de style. L'agent utilisateur est une
    approximation - il se falsifie et se trompe sur les cas limites - mais
    l'erreur reste sans conséquence : au pire, un cadrage un peu large.
    """
    try:
        agent = (st.context.headers.get("User-Agent") or "").lower()
    except Exception:  # noqa: BLE001 - hors contexte de requête
        return False
    return any(hint in agent for hint in HANDHELD_HINTS)


def _variables_css(tokens: dict[str, str], selecteur: str) -> str:
    """Bloc de variables qui remplace les encres de la carte par celles d'un jeu."""
    correspondance = {
        "bg": "bg", "surface": "surface", "raised": "raised", "ink": "text", "text": "text",
        "muted": "muted", "dim": "dim", "line": "line", "line-strong": "line_strong",
        "accent": "accent", "accent-soft": "accent_soft", "ai": "blue",
        "ok": "ok", "warn": "warn", "err": "err", "code-bg": "code_bg",
        "eau": "eau",
    }  # fmt: skip
    lignes = [f"--{nom}:{tokens[cle]};" for nom, cle in correspondance.items()]
    if tokens is TOKENS_NUIT:
        lignes.append("--ai-soft:rgba(125,170,227,0.10);")
    return selecteur + "{" + "".join(lignes) + "}"


def inject_theme() -> None:
    # Les encres de nuit dependent de l'attribut pose par la sonde, pas du
    # theme que le serveur croit actif : la page bascule a l'instant meme ou
    # le lecteur change de theme, et jamais a moitie.
    nuit = _variables_css(TOKENS_NUIT, 'html[data-skytrace="dark"]')
    cache = ".st-key-sonde_theme,.st-key-hall_navigation,.st-key-lien_partageable{display:none}"
    st.markdown(f"<style>{THEME_CSS}{nuit}{cache}</style>", unsafe_allow_html=True)


def rgb(teinte: str) -> list[int]:
    return [int(teinte[i : i + 2], 16) for i in (1, 3, 5)]


def poser_le_theme() -> None:
    """Installe la feuille de style et la sonde qui suit le choix du lecteur."""
    sonde = st.components.v2.component("sonde_theme", js=SONDE_THEME_JS)
    sonde(
        key="sonde_theme",
        data={"serveur": "dark" if mode_nuit() else "light"},
        on_theme_change=lambda: None,
    )
    inject_theme()
