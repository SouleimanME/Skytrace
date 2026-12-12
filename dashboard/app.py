"""Tableau de bord SkyTrace.

Le tableau de bord ne connaît que les tables `marts`. Il n'ouvre jamais un
fichier Parquet et ne recalcule jamais une agrégation : c'est le contrat de
la couche gold. Conséquence pratique - si une définition métier change, on
la corrige dans un modèle dbt, testé et versionné, pas dans une page.

Le pipeline est batch, pas streaming : la série temporelle ne se
"rafraîchit" pas, elle s'accumule. Chaque exécution planifiée ajoute un
point. La page se recharge donc périodiquement pour afficher les points
nouvellement arrivés, et signale explicitement si plus rien n'arrive.

Le rendu emprunte aux cartes aéronautiques : papier clair, encre bleu nuit,
magenta pour la donnée, Archivo à chasse variable. Le style vit dans
THEME_CSS ; la logique de données n'en dépend pas.

Lancement : `skytrace dashboard` (ou `streamlit run dashboard/app.py`).
"""

from __future__ import annotations

import dataclasses
import html
import json
import math
import os
import sys
import zlib
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pydeck as pdk
import streamlit as st
from pydeck.types import String as PdkString

# Permet un lancement direct par Streamlit, qui ne connaît pas `src/`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# Une poussee met le depot a jour sans redemarrer le processus, et Streamlit
# ne recharge pas `src/` : sans ce controle, du code neuf du tableau de bord
# appelait un `skytrace` reste en memoire dans sa version precedente.
import fraicheur  # noqa: E402

fraicheur.rafraichir(
    Path(__file__).resolve().parents[1] / "src" / "skytrace", voisins=("copilote", "donnees")
)

# Streamlit Community Cloud fournit les secrets via st.secrets (TOML), pas via
# l'environnement. On les recopie dans os.environ AVANT get_settings() pour que
# la configuration (région, R2...) les prenne en compte.
for _key in (
    "SKYTRACE_REGION",
    "SKYTRACE_R2_ACCOUNT_ID",
    "SKYTRACE_R2_BUCKET",
    "SKYTRACE_R2_ACCESS_KEY_ID",
    "SKYTRACE_R2_SECRET_ACCESS_KEY",
    # Couche agent : cle d'API et reglages de cout, facultatifs. Sans cle,
    # le copilote et le briefing restent en veille, le reste fonctionne.
    "ANTHROPIC_API_KEY",
    "SKYTRACE_AGENT_MODEL",
    "SKYTRACE_AGENT_EFFORT",
    "SKYTRACE_AGENT_SESSION_LIMIT",
    "SKYTRACE_AGENT_DAILY_LIMIT",
    "SKYTRACE_BRIEFING",
    "SKYTRACE_BRIEFING_MODEL",
):
    try:
        if _key in st.secrets:
            os.environ.setdefault(_key, str(st.secrets[_key]))
    except Exception:  # noqa: BLE001 - pas de fichier secrets en local : sans effet
        break

import ciel  # noqa: E402
import couches  # noqa: E402
import hall  # noqa: E402
import liens  # noqa: E402
import memoire  # noqa: E402
import pays  # noqa: E402
import recherche  # noqa: E402

from skytrace import edition, habitudes, live, meteo, routes, traces, vols  # noqa: E402
from skytrace.config import get_settings  # noqa: E402
from skytrace.logging_conf import get_logger  # noqa: E402
from skytrace.photos import fetch_photo, looks_military  # noqa: E402
from skytrace.stats import estimate  # noqa: E402
from skytrace.warehouse.duck import WAREHOUSE_TIMEZONE  # noqa: E402

SETTINGS = get_settings()
logger = get_logger("skytrace.dashboard")


@st.cache_resource(show_spinner=False)
def _gardien() -> memoire.Gardien:
    """Le gardien de la memoire, un seul pour tous les visiteurs."""
    memoire.regler_allocateur()
    return memoire.Gardien(st.cache_data.clear, logger)


_gardien().passer()

st.set_page_config(
    page_title="SkyTrace · radar ADS-B et copilote IA",
    page_icon=":material/flight:",
    layout="wide",
    initial_sidebar_state="collapsed",
)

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
SONDE_THEME_JS = """
// Streamlit rappelle le composant quand ses donnees changent sans nettoyer
// l'appel precedent : on arrete soi-meme l'observateur et le minuteur.
let precedente = null;

export default function (component) {
  const { data, setStateValue } = component;
  if (precedente) { precedente(); precedente = null; }
  const app = document.querySelector('.stApp');
  if (!app) return;
  const lire = () => {
    const rgb = (getComputedStyle(app).backgroundColor.match(/[0-9]+/g) || [255, 255, 255])
      .slice(0, 3).map(Number);
    const luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
    return luminance < 128 ? 'dark' : 'light';
  };
  let dernier = null;
  const accorder = () => {
    const mode = lire();
    document.documentElement.dataset.skytrace = mode;
    if (mode !== data.serveur && mode !== dernier) {
      dernier = mode;
      setStateValue('theme', mode);
    }
  };
  accorder();
  // Le changement de theme remplace la classe d'Emotion sur .stApp ; le
  // minuteur rattrape un changement qui passerait par un autre chemin.
  const observateur = new MutationObserver(accorder);
  observateur.observe(app, { attributes: true, attributeFilter: ['class', 'style'] });
  const minuteur = setInterval(accorder, 1000);
  const nettoyer = () => { observateur.disconnect(); clearInterval(minuteur); };
  precedente = nettoyer;
  return () => { nettoyer(); if (precedente === nettoyer) precedente = null; };
}
"""

sonde_theme = st.components.v2.component("sonde_theme", js=SONDE_THEME_JS)
hall_navigation = st.components.v2.component("hall_navigation", js=hall.NAVIGATION_JS)
lien_partageable = st.components.v2.component("lien_partageable", js=liens.JS)
ciel_rejoue = st.components.v2.component("ciel_rejoue", html=ciel.HTML, css=ciel.CSS, js=ciel.JS)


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


NUIT = mode_nuit()
sonde_theme(
    key="sonde_theme",
    data={"serveur": "dark" if NUIT else "light"},
    on_theme_change=lambda: None,
)
TOKENS = TOKENS_NUIT if NUIT else TOKENS_CARTE

#: Ordre des couleurs des graphes : les deux encres de sens d'abord, puis des
#: teintes de carte (ocre du relief, vert des terrains, ardoise).
PALETTE = (
    ["#E46AA2", "#7DAAE3", "#DDAA4E", "#6CC08F", "#8C98A2", "#F2A9C9", "#B9D0EE"]
    if NUIT
    else ["#A1185A", "#1C5A9C", "#B0761A", "#2E7A4E", "#66727C", "#D47FA6", "#7FA3CC"]
)

#: Une phase de vol = une couleur. La croisière, phase majoritaire, prend le
#: magenta : c'est elle qui dessine les couloirs aériens sur la carte. Montée
#: et descente se distinguent aussi par la luminosité (bleu sombre, ocre
#: clair), donc restent lisibles pour un daltonisme rouge-vert.
PHASE_COLOURS = {
    "croisiere": PALETTE[0],
    "montee": PALETTE[1],
    "descente": PALETTE[2],
    "sol": PALETTE[4],
    "inconnu": "#566370" if NUIT else "#AEB7BC",
}

#: Cadence NOMINALE du collecteur déployé (cron GitHub Actions).
#:
#: Passée de 30 à 60 minutes. Demander deux fois plus ne collectait pas
#: davantage : GitHub n'honorait qu'une quinzaine des 48 exécutions
#: quotidiennes demandées, pour un écart médian de 80 minutes. Une heure est
#: par ailleurs la résolution de l'analyse trafic / NO2.
SCHEDULE_MINUTES = 60

#: Seuils de fraîcheur, calibrés sur le comportement observé et non sur la
#: cadence nominale : GitHub diffère fréquemment les crons (écarts mesurés
#: ici entre 50 min et 3 h). Alerter dès la cadence nominale reviendrait à
#: alerter en permanence, donc à ne plus rien signaler du tout. Les seuils
#: suivent le doublement de la cadence.
NOMINAL_MAX_MINUTES = 150
DEGRADED_MAX_MINUTES = 420

#: Les phases de vol restent en ASCII dans l'entrepôt : ce sont des clés de
#: jointure entre le modèle dbt, les tests de données et l'interface. Un
#: accent dans une valeur stockée finirait tôt ou tard par ne plus
#: correspondre. L'accent appartient donc à l'affichage, et à lui seul.
PHASE_LABELS = {
    "croisiere": "croisière",
    "montee": "montée",
    "descente": "descente",
    "sol": "sol",
    "inconnu": "inconnu",
}


def virgule(valeur: float, decimales: int = 1, signe: str = "") -> str:
    """Un nombre a la francaise : virgule decimale, jamais le point.

    `signe="+"` force le signe, pour un ecart ou une correlation.
    """
    return f"{valeur:{signe}.{decimales}f}".replace(".", ",")


def duree_lisible(minutes: int) -> str:
    """Une duree en minutes, ecrite comme on la lit.

    Sert aux etiquettes de tranches, qui doivent rester lisibles quelle que
    soit la cadence : "120 min" se lit moins bien que "2 h".
    """
    if minutes < 60:
        return f"{minutes} min"
    heures = minutes / 60
    return f"{heures:.0f} h" if heures.is_integer() else f"{virgule(heures)} h"


def cadence_lisible(minutes: int) -> str:
    """Formule une cadence comme on la dit, pas comme on la stocke.

    "toutes les 60 min" se lit mal la ou "une fois par heure" se lit seul.
    La constante reste en minutes parce que les seuils s'y comparent.
    """
    if minutes % 60:
        return f"toutes les {minutes} min"
    heures = minutes // 60
    return "une fois par heure" if heures == 1 else f"toutes les {heures} heures"


#: Mois abreges a la francaise, pour les dates lues dans une phrase.
MOIS = (
    "janv.", "févr.", "mars", "avr.", "mai", "juin",
    "juil.", "août", "sept.", "oct.", "nov.", "déc.",
)  # fmt: skip


def moment_lisible(moment) -> str:
    """Un horodatage UTC ecrit comme dans une phrase : "14 sept. à 23 h 43 UTC"."""
    return f"{moment.day} {MOIS[moment.month - 1]} à {moment:%H} h {moment:%M} UTC"


def anciennete(minutes: float) -> str:
    """Une duree ecoulee, a la granularite qui se lit : minutes, heures, jours."""
    if minutes < 90:
        return f"{minutes:.0f} min"
    heures = minutes / 60
    if heures < 48:
        return f"{heures:.0f} h"
    return f"{heures / 24:.0f} jours"


def phase_label(value: str) -> str:
    """Libellé affichable d'une phase de vol (identité si inconnue)."""
    return PHASE_LABELS.get(value, value)


#: Couleurs des phases de vol en RGB, pour deck.gl (qui ne lit pas
#: l'hexadécimal). Mêmes teintes que PHASE_COLOURS, pour que la carte et les
#: graphes racontent la même chose.
PHASE_RGB = {
    phase: tuple(int(teinte[i : i + 2], 16) for i in (1, 3, 5))
    for phase, teinte in PHASE_COLOURS.items()
}

#: Taille des silhouettes d'avion, en pixels (constante quel que soit le
#: zoom). Volontairement petite : en vue monde, 8 000 appareils se recouvrent
#: dès que l'icône dépasse une dizaine de pixels, et la carte devient une
#: tache illisible. Le détail se lit en zoomant.
AIRCRAFT_ICON_SIZE = 11

#: Valeurs qui signalent une absence de donnée. La fiche détaillée ne
#: consacre pas une ligne à dire qu'elle ne sait pas : elle omet la ligne.
UNKNOWN = {"-", "Inconnu"}


# ---------------------------------------------------------------------------
# Thème (carte aéronautique)
# ---------------------------------------------------------------------------
THEME_CSS = """
/* Feuille de style du tableau de bord : la CARTE AERONAUTIQUE.

   La version precedente habillait le projet en ecran sombre, degrades cyan
   et violet, pastilles et etincelles : le costume de n'importe quel produit
   "IA" de l'annee, qui ne disait rien du sujet. Celle-ci emprunte au
   vocabulaire des cartes VFR et des fiches de controle : papier clair,
   encre bleu nuit, filets fins, magenta pour la donnee, etiquettes en
   caracteres etroits comme les annotations d'une carte.

   Quatre regles.

   1. TOUT passe par un jeton. Si une taille manque, on la choisit dans
      l'echelle, on n'en invente pas une.
   2. Deux couleurs de SENS, pas de decor. Le magenta marque la donnee et
      l'element actif ; le bleu OACI marque ce qu'un modele a REDIGE. Le
      lecteur distingue ainsi toujours le calcule du redige.
   3. La hierarchie se fait par la taille, la chasse et la graisse :
      Archivo large pour les titres, normal pour le texte, etroit pour les
      etiquettes. Pas de capitales espacees, pas de monospace hors du code.
   4. Les filets structurent, les boites sont rares. Un filet d'encre ouvre
      une section, un filet gris separe ses parties.
*/

@import url('https://fonts.googleapis.com/css2?family=Archivo:ital,wdth,wght@0,62..125,100..900;1,62..125,100..900&family=JetBrains+Mono:wght@400;500&display=swap');

:root{
  /* -- echelle typographique classique (12, 14, 16, 18, 24, 36, 52) ---- */
  --t-xs:   0.75rem;
  --t-sm:   0.875rem;
  --t-base: 1rem;
  --t-md:   1.125rem;
  --t-lg:   1.5rem;
  --t-xl:   2.25rem;
  --t-hero: 3.25rem;

  /* -- chasse d'Archivo (axe variable wdth) ---------------------------- */
  --wide: 125%;
  --semi: 112%;
  --cond: 85%;

  /* -- espacement : une echelle de 4 ----------------------------------- */
  --s-0: 2px;  --s-1: 4px;  --s-2: 8px;  --s-3: 12px;
  --s-4: 16px; --s-5: 24px; --s-6: 32px; --s-7: 48px;

  /* -- un seul rayon, presque droit : une carte n'a pas de coins ronds -- */
  --r: 3px;

  /* -- papier et encre -------------------------------------------------- */
  --bg:      #F2F4F1;
  --surface: #FAFBF9;
  --raised:  #FFFFFF;
  --ink:     #16212C;
  --text:    #16212C;
  --muted:   #4E5A66;
  --dim:     #66717B;
  --line:        #D3D9D8;
  --line-strong: #A9B3B5;

  /* -- sens -------------------------------------------------------------- */
  --accent:      #A1185A;
  --accent-soft: rgba(161,24,90,0.08);
  --ai:          #1C5A9C;
  --ai-soft:     rgba(28,90,156,0.07);
  --ok:   #2E7A4E;
  --warn: #9A6514;
  --err:  #B3261E;
  --code-bg: #E8ECE8;
  --eau: #D5E2E8;
}

/* ------------------------------------------------------------------ */
/* Fond et gabarit                                                     */
/* ------------------------------------------------------------------ */
/* Le fond de .stApp n'est PAS impose ici : c'est le theme de Streamlit qui le
   pose (memes valeurs dans config.toml), et la sonde de theme le lit pour
   savoir lequel est affiche. L'imposer, c'etait faire lire a la sonde sa
   propre reponse. */
[data-testid="stHeader"]{ background:var(--bg); border-bottom:1px solid var(--line); }
.block-container{
  max-width:1280px; padding-top:calc(60px + var(--s-6)); padding-bottom:var(--s-7);
}

/* ------------------------------------------------------------------ */
/* Typographie                                                         */
/* ------------------------------------------------------------------ */
.stApp{ color:var(--text); font-family:'Archivo',sans-serif; }
p, li{ font-size:var(--t-base); line-height:1.55; }
h1,h2,h3{
  font-family:'Archivo',sans-serif !important; color:var(--ink);
  text-transform:none; letter-spacing:-0.01em;
}
h2{ font-size:var(--t-lg) !important; font-weight:650; font-stretch:var(--semi);
  line-height:1.2; margin:0 0 var(--s-3); }
h3{ font-size:var(--t-md) !important; font-weight:600; line-height:1.3;
  margin:0 0 var(--s-3); }
code{ font-family:'JetBrains Mono',monospace; }
/* La console SQL des donnees ouvertes : du code, donc la meme fonte. */
.st-key-ouvert_sql textarea{ font-family:'JetBrains Mono',monospace; font-size:var(--t-sm); }
/* Un st.html qui ne porte qu'un script ne prend pas de place dans la pile. */
[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] > script:only-child){ display:none; }

/* Le titre de la page est une PHRASE, composee en grand : c'est le chiffre
   du releve dit en francais, pas un indicateur sous une etiquette. */
.lead-title{
  font-stretch:var(--wide); font-weight:650; font-size:var(--t-hero);
  line-height:1.04; letter-spacing:-0.025em; color:var(--ink);
  max-width:20ch; margin:0 0 var(--s-4);
  font-variant-numeric:lining-nums tabular-nums;
}

/* ------------------------------------------------------------------ */
/* Etat de la collecte : un carre de couleur, comme un symbole de carte */
/* ------------------------------------------------------------------ */
.hud-status{
  max-width:76ch; margin:0 0 var(--s-6);
  color:var(--muted); font-size:var(--t-sm); line-height:1.5;
}
.hud-status .dot{ display:inline-block; width:9px; height:9px; margin-right:var(--s-2); }
.hud-status b{ color:var(--ink); font-weight:600; }
.hud-status.ok .dot{ background:var(--ok); }
.hud-status.warn .dot{ background:var(--warn); }
.hud-status.err .dot{ background:var(--err); }
.hud-status.err b{ color:var(--err); }

/* L'indice carbone, dit en une phrase sous les indicateurs : un filet    */
/* vertical, pas une carte - il renvoie vers son onglet sans le copier.  */
.carbone-band{
  max-width:76ch; margin:var(--s-4) 0 var(--s-6);
  padding:var(--s-2) 0 var(--s-2) var(--s-4);
  border-left:3px solid var(--ok);
  color:var(--muted); font-size:var(--t-sm); line-height:1.55;
}
.carbone-band b{ color:var(--ink); font-weight:600; }

/* ------------------------------------------------------------------ */
/* Bandes d'indicateurs : des cases sur un filet, comme une fiche de    */
/* progression de vol. Pas de cartes, pas d'ombres.                    */
/* ------------------------------------------------------------------ */
.kpi-band{
  display:grid; grid-template-columns:minmax(260px,1.2fr) 3fr;
  border-top:1px solid var(--ink); border-bottom:1px solid var(--line);
  margin-bottom:var(--s-2);
}
.card-grid{
  display:grid; grid-template-columns:repeat(4,1fr);
  border-top:1px solid var(--ink); border-bottom:1px solid var(--line);
  margin-bottom:var(--s-3);
}
.kpi-band .card-grid{ border:none; border-left:1px solid var(--line); margin:0; }
.card{
  display:flex; flex-direction:column; gap:var(--s-1); min-width:0;
  padding:var(--s-3) var(--s-4) var(--s-4);
}
.card + .card{ border-left:1px solid var(--line); }
.card-grid > .card:first-child, .kpi-band > .card:first-child{ padding-left:0; }
.kpi-band .card-grid > .card:first-child{ padding-left:var(--s-4); }
.card-label{ color:var(--muted); font-size:var(--t-sm); font-stretch:var(--cond);
  font-weight:500; }
.card-row{ display:flex; align-items:baseline; gap:var(--s-3); flex-wrap:wrap; }
.card-value{
  color:var(--ink); font-stretch:var(--semi); font-weight:600;
  font-size:var(--t-xl); line-height:1.1; letter-spacing:-0.02em;
  font-variant-numeric:tabular-nums;
}
.card-value-sm{ font-size:var(--t-lg); }
.card-note{ color:var(--dim); font-size:var(--t-xs); line-height:1.4; }
.delta{ font-size:var(--t-sm); font-weight:600; font-variant-numeric:tabular-nums; }
.delta.up{ color:var(--accent); }
.delta.down{ color:var(--muted); }
.spark{ width:100%; height:36px; display:block; margin-top:var(--s-1); }

[data-testid="stMetric"]{
  border-top:1px solid var(--ink); padding:var(--s-3) 0 0; background:none;
}
[data-testid="stMetricValue"]{
  color:var(--ink); font-stretch:var(--semi); font-weight:600;
  font-size:var(--t-lg); line-height:1.15; font-variant-numeric:tabular-nums;
}
[data-testid="stMetricLabel"] p{
  color:var(--muted) !important; font-size:var(--t-sm); font-stretch:var(--cond);
}

/* ------------------------------------------------------------------ */
/* Lecture redigee par Claude (bleu = redige par un modele)             */
/* ------------------------------------------------------------------ */
.brief{
  display:grid; grid-template-columns:minmax(0,5fr) minmax(0,7fr); gap:var(--s-6);
  margin:var(--s-6) 0 var(--s-7); padding-top:var(--s-4);
  border-top:1px solid var(--ink);
}
.byline{ color:var(--ai); font-size:var(--t-sm); font-weight:600; margin:0 0 var(--s-2); }
.brief-title{
  font-stretch:var(--semi); font-weight:650; font-size:var(--t-lg); line-height:1.2;
  letter-spacing:-0.015em; color:var(--ink); margin:0 0 var(--s-3);
}
.brief-lede{ color:var(--muted); margin:0; max-width:52ch; }
.brief-note{ color:var(--dim); font-size:var(--t-xs); line-height:1.45;
  margin:var(--s-4) 0 0; max-width:56ch; }
.brief-points{ display:grid; grid-template-columns:1fr 1fr; column-gap:var(--s-5); margin:0; }
.brief-point{ border-top:1px solid var(--line); padding:var(--s-3) 0 var(--s-4); }
.brief-point:nth-child(-n+2){ border-top:none; padding-top:0; }
.brief-point dt{ color:var(--muted); font-size:var(--t-sm); font-stretch:var(--cond);
  font-weight:500; }
.brief-point .v{ display:block; color:var(--ink); font-stretch:var(--semi); font-weight:600;
  font-size:var(--t-lg); font-variant-numeric:tabular-nums; margin:var(--s-0) 0 var(--s-1); }
.brief-point dd{ margin:0; color:var(--muted); font-size:var(--t-sm); line-height:1.45; }

/* ------------------------------------------------------------------ */
/* Journal du ciel : une colonne de lecture, sources repliees dessous   */
/* ------------------------------------------------------------------ */
/* Lecture d'un graphique par Claude : bleu = redige par un modele. */
.lecture{ border-left:2px solid var(--ai); padding:var(--s-1) 0 var(--s-1) var(--s-3);
  margin:0 0 var(--s-4); max-width:72ch; }
.lecture .byline{ font-size:var(--t-xs); margin:0 0 var(--s-1); }
.lecture ul{ margin:0; padding-left:1.1em; }
.lecture li{ margin:0 0 var(--s-1); line-height:1.5; }
.lecture-note{ color:var(--dim); font-size:var(--t-xs); margin:var(--s-1) 0 0; }
.sante-ia{ border-left:2px solid var(--ai); padding:var(--s-1) 0 var(--s-1) var(--s-3); margin:var(--s-3) 0 var(--s-1); }
.sante-ia p{ margin:0 0 var(--s-1); line-height:1.5; max-width:72ch; }

.ecart-meteo{ display:block; margin-top:var(--s-1); color:var(--text); }

.journal{ max-width:68ch; margin:var(--s-4) 0 var(--s-6); }
.journal-date{ color:var(--ai); font-size:var(--t-sm); font-weight:600; margin:0 0 var(--s-2); }
.journal-titre{ font-stretch:var(--semi); font-weight:650; font-size:var(--t-xl);
  line-height:1.15; letter-spacing:-0.02em; color:var(--ink); margin:0 0 var(--s-3); }
.journal-chapeau{ color:var(--text); font-size:var(--t-md); line-height:1.5; margin:0 0 var(--s-5); }
.journal-par{ border-top:1px solid var(--line); padding:var(--s-3) 0 var(--s-2); }
.journal-inter{ font-stretch:var(--cond); font-weight:600; font-size:var(--t-sm);
  color:var(--muted); margin:0 0 var(--s-1); padding:0; }
.journal-par p{ margin:0 0 var(--s-2); line-height:1.55; }
.journal-sources summary{ cursor:pointer; color:var(--ai); font-size:var(--t-xs);
  list-style-position:inside; }
.journal-sources summary:focus-visible{ outline:2px solid var(--ai); outline-offset:2px; }
.journal-sources .src{ margin:var(--s-2) 0 var(--s-3); }
.journal-sources .src-titre{ font-size:var(--t-xs); color:var(--muted); margin:0 0 var(--s-1); }
.journal-sources pre{ font-size:11px; line-height:1.4; max-height:16rem; overflow:auto;
  background:var(--ai-soft); padding:var(--s-2); margin:0 0 var(--s-2); }
.src-table{ display:block; max-width:100%; overflow-x:auto; border-collapse:collapse; font-size:var(--t-xs); font-variant-numeric:tabular-nums; }
.src-table th, .src-table td{ border:none; border-bottom:1px solid var(--line);
  padding:2px var(--s-2) 2px 0; text-align:left; vertical-align:top; }
.src-table th{ color:var(--muted); font-weight:500; }
.journal-note{ color:var(--dim); font-size:var(--t-xs); line-height:1.45;
  border-top:1px solid var(--line); padding-top:var(--s-3); margin:var(--s-2) 0 0; }

/* ------------------------------------------------------------------ */
/* Elements Streamlit                                                  */
/* ------------------------------------------------------------------ */
hr{ border:none; height:1px; background:var(--line); margin:var(--s-6) 0; }

/* Pas de barre laterale : filtres et reglages vivent pres de ce qu'ils
   touchent. Le bouton de repli que Streamlit garde affiche est masque. */
[data-testid="stSidebarCollapsedControl"], [data-testid="stExpandSidebarButton"]{ display:none; }

/* -- Filtres du releve, au-dessus de la carte ---------------------------
   Des pastilles a coins francs, comme les cases d'une legende de carte ;
   la valeur choisie prend l'encre magenta de la donnee. Les listes longues
   sont des champs soulignes, sans boite. */
.st-key-filtres{ gap:var(--s-3); margin-bottom:var(--s-4); }
.st-key-filtres [data-testid="stWidgetLabel"] p{
  font-size:var(--t-xs); font-stretch:88%; color:var(--muted); font-weight:500;
}
.st-key-filtres button[data-variant="pills"]{
  border-radius:2px; min-height:0; padding:3px 10px; font-size:var(--t-sm);
  font-stretch:92%; background:transparent; border:1px solid var(--line-strong); color:var(--ink);
}
.st-key-filtres button[data-variant="pills"]:hover{ border-color:var(--ink); color:var(--ink); }
.st-key-filtres button[data-variant="pills"][aria-checked="true"]{
  background:var(--accent-soft); border-color:var(--accent); color:var(--accent); font-weight:600;
}
.st-key-filtres .react-aria-ComboBox > [role="group"]{
  background:transparent; border:none; border-bottom:1px solid var(--line-strong);
  border-radius:0; padding-left:0;
}
.st-key-filtres .react-aria-ComboBox > [role="group"]:hover,
.st-key-filtres .react-aria-ComboBox > [role="group"]:focus-within{ border-bottom-color:var(--ink); }

/* Actions secondaires ("Retirer les filtres", "Nouvelle conversation") : un lien
   d'encre bleue, pas un bouton de plus a cote des filtres. */
.st-key-filtres_raz .stButton > button, .st-key-copilote_raz .stButton > button,
[class*="st-key-deroute_"] .stButton > button,
.st-key-fiche_fermer .stButton > button{
  background:transparent; border:none; padding:0; min-height:0; color:var(--ai);
  font-weight:500; text-decoration:underline; text-underline-offset:3px;
}
.st-key-filtres_raz .stButton > button:hover, .st-key-copilote_raz .stButton > button:hover,
.st-key-fiche_fermer .stButton > button:hover{ color:var(--accent); background:transparent; }

/* Depart et arrivee dans la fiche : deux codes d'aeroport et, entre eux,
   le trajet, trait plein pour la part parcourue, l'avion en losange. */
.itineraire{ display:flex; align-items:center; gap:var(--s-3); margin:var(--s-2) 0 var(--s-1); }
.itineraire .bout{ display:flex; flex-direction:column; min-width:0; }
.itineraire .bout.arrivee{ text-align:right; }
.itineraire .bout b{ font-size:var(--t-lg); font-stretch:112%; color:var(--ink); line-height:1.1; }
.itineraire .bout span{ font-size:var(--t-xs); color:var(--muted); white-space:nowrap;
  overflow:hidden; text-overflow:ellipsis; max-width:16ch; }
.itineraire .trajet{ position:relative; flex:1; height:2px; background:var(--line-strong); }
.itineraire .trajet span{ position:absolute; left:0; top:0; height:2px; background:var(--accent); }
.itineraire .trajet i{ position:absolute; top:50%; width:9px; height:9px; background:var(--accent);
  transform:translate(-50%,-50%) rotate(45deg); }

/* Comparaison aux habitudes : une phrase, puis une jauge. La plage
   habituelle en gris, la normale en trait d'encre, la mesure en losange
   magenta, comme l'avion sur la barre d'itineraire. */
.habitude-phrase{ font-size:var(--t-md); max-width:70ch; margin:0 0 var(--s-3); }
.jauge{ position:relative; height:18px; max-width:560px; margin:0 0 var(--s-2);
  border-bottom:1px solid var(--line-strong); }
.jauge .plage{ position:absolute; top:5px; height:8px; background:var(--line); }
.jauge .normale{ position:absolute; top:1px; width:2px; height:16px; background:var(--ink);
  transform:translateX(-1px); }
.jauge .mesure{ position:absolute; top:4px; width:10px; height:10px; background:var(--accent);
  transform:translateX(-50%) rotate(45deg); }
.habitude-liste{ list-style:none; padding:0; margin:var(--s-2) 0; }
.habitude-liste li{ padding:var(--s-1) 0; border-bottom:1px solid var(--line); }
.habitude-liste .lieu{ color:var(--muted); }
.habitude-liste .plus{ color:var(--accent); }
.habitude-liste .moins{ color:var(--ai); }
.deroute{ margin:var(--s-2) 0 0; }

/* Vols : un code plein est vu au sol, un code estompe est deduit. */
.rotations{ list-style:none; padding:0; margin:var(--s-2) 0 var(--s-1); }
.rotations li{ display:flex; gap:var(--s-3); align-items:baseline; padding:var(--s-1) 0;
  border-bottom:1px solid var(--line); font-size:var(--t-sm); }
.rotations .etape{ min-width:9ch; white-space:nowrap; font-stretch:112%; }
.rotations .etape b{ color:var(--ink); }
.rotations .quand{ color:var(--muted); flex:1; }
.rotations .duree{ white-space:nowrap; }
.rotations .deduit, .liaisons .deduit{ color:var(--muted); font-weight:500; }
.rotations .inconnu{ color:var(--muted); }
.rotations .en-cours{ color:var(--accent); font-weight:600; }
table.liaisons{ width:100%; border-collapse:collapse; font-size:var(--t-sm); border:0; }
table.liaisons td{ padding:var(--s-1) var(--s-2) var(--s-1) 0; border:0;
  border-bottom:1px solid var(--line); vertical-align:middle; background:none; }
.liaisons .etape{ white-space:nowrap; font-stretch:112%; color:var(--ink); font-weight:600; }
.liaisons .villes{ color:var(--muted); }
.liaisons .nombre{ text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }
.liaisons .barre{ width:28%; }
.liaisons .barre span{ display:block; height:6px; background:var(--accent); border-radius:1px; }

.copilote-quota{ color:var(--muted); font-size:var(--t-sm); margin:0 0 var(--s-5); }

[data-testid="stDataFrame"]{ border:1px solid var(--line); border-radius:var(--r); overflow:hidden; }
/* La mer est le fond du conteneur, en CSS : elle bascule avec le theme a
   l'instant meme, avant que deck.gl ne redessine les terres. */
[data-testid="stDeckGlJsonChart"]{ border:1px solid var(--ink); background:var(--eau); }

.stButton>button{
  background:var(--raised); border:1px solid var(--line-strong); color:var(--ink);
  font-weight:600; font-size:var(--t-sm); border-radius:var(--r);
  padding:var(--s-2) var(--s-4);
}
.stButton>button:hover{ border-color:var(--ink); color:var(--ink); background:var(--raised); }
.stButton>button:focus-visible{ outline:2px solid var(--accent); outline-offset:2px; }

[data-testid="stAlert"]{ border-radius:var(--r); }
[data-testid="stCaptionContainer"] p{
  color:var(--muted); font-size:var(--t-sm); line-height:1.5; max-width:96ch;
}
[data-testid="stCaptionContainer"] code{
  font-size:var(--t-xs); color:var(--ink); background:var(--code-bg);
  padding:var(--s-0) var(--s-1); border-radius:var(--r);
}
[data-testid="stElementToolbar"]{ display:none; }

/* Onglets : un souligne magenta sous l'onglet actif, rien d'autre. */
[data-testid="stTabs"] [role="tablist"]{
  gap:var(--s-5); border-bottom:1px solid var(--line); margin-bottom:var(--s-5);
}
[data-testid="stTabs"] [role="tab"]{
  font-stretch:var(--semi); font-weight:600; font-size:var(--t-base);
  color:var(--muted); padding:var(--s-2) 0; background:none;
}
[data-testid="stTabs"] [role="tab"] p{ font-size:var(--t-base); }
[data-testid="stTabs"] [role="tab"]:hover{ color:var(--ink); }
[data-testid="stTabs"] [role="tab"][aria-selected="true"]{ color:var(--ink); }
[data-testid="stTabs"] [data-baseweb="tab-highlight"]{ background:var(--accent); height:3px; }
[data-testid="stTabs"] [data-baseweb="tab-border"]{ background:transparent; }

[data-testid="stExpander"] details{
  border:1px solid var(--line); border-radius:var(--r); background:var(--surface);
}
[data-testid="stExpander"] summary p{ font-weight:600; font-size:var(--t-sm); color:var(--ink); }

/* Navigation en tete : souligne magenta sur la page courante. */
[data-testid="stTopNavLink"], [data-testid="stNavLink"]{ border-radius:var(--r); }
[data-testid="stTopNavLink"][aria-current="page"],
[data-testid="stNavLink"][aria-current="page"]{
  background:none; box-shadow:inset 0 -2px 0 var(--accent); border-radius:0;
}

/* Signes de la plateforme : ils annoncent le framework avant le projet. */
[data-testid="stDecoration"]{ display:none; }
[data-testid="stStatusWidget"]{ display:none; }
[data-testid="stAppViewBlockContainer"] > div:empty{ display:none; }
.viewerBadge_container__1QSob,
[class*="viewerBadge"]{ display:none !important; }

/* ------------------------------------------------------------------ */
/* Pages Copilote et Architecture                                      */
/* ------------------------------------------------------------------ */
.page-head{ margin:0 0 var(--s-7); padding-bottom:var(--s-5); border-bottom:2px solid var(--ink); }
.page-title{
  font-stretch:var(--wide); font-weight:650; font-size:2.75rem; line-height:1.06;
  letter-spacing:-0.025em; color:var(--ink); margin:0 0 var(--s-3); max-width:22ch;
}
.page-lede{ color:var(--muted); font-size:var(--t-md); line-height:1.55; margin:0; max-width:64ch; }
.page-note{
  border-left:3px solid var(--line-strong); background:var(--surface);
  padding:var(--s-3) var(--s-4); margin:0 0 var(--s-6); max-width:76ch;
  color:var(--muted); font-size:var(--t-sm);
}
.page-note b{ color:var(--ink); }
.page-note code, .panel code{ font-size:var(--t-xs); background:var(--code-bg); color:var(--ink);
  padding:var(--s-0) var(--s-1); border-radius:var(--r); }
.list-label{ font-weight:600; font-size:var(--t-sm); color:var(--muted); margin:0 0 var(--s-1); }

/* Questions proposees : une liste a filets, pas une grille de cartes. */
[class*="st-key-suggestion_"] button{
  background:none; border:none; border-top:1px solid var(--line); border-radius:0;
  justify-content:flex-start; align-items:flex-start; text-align:left;
  min-height:0; padding:var(--s-3) 0 var(--s-4); color:var(--ink); font-weight:400;
}
[class*="st-key-suggestion_"] button > div,
[class*="st-key-suggestion_"] button > div > span,
[class*="st-key-suggestion_"] button [data-testid="stMarkdownContainer"]{
  width:100%; justify-content:flex-start; text-align:left;
}
[class*="st-key-suggestion_"] button p{ text-align:left; font-size:var(--t-base); line-height:1.45; }
/* La question entiere : Streamlit coupe les libelles de bouton a une ligne. */
[class*="st-key-suggestion_"] button :is(div, span, p){
  white-space:normal; overflow:visible; text-overflow:clip; }
[class*="st-key-suggestion_"] button strong{
  display:block; color:var(--muted); font-size:var(--t-sm); font-weight:500;
  font-stretch:var(--cond); margin-bottom:var(--s-1);
}
[class*="st-key-suggestion_"] button:hover:not(:disabled){
  background:none; border-top-color:var(--ink); color:var(--accent);
}
[class*="st-key-suggestion_"] button:hover:not(:disabled) p{ color:var(--accent); }

/* Un echange : la question composee comme un intertitre, la reponse en
   texte courant, signee en bleu. */
.turn-q{
  font-stretch:var(--semi); font-weight:620; font-size:var(--t-lg); line-height:1.25;
  letter-spacing:-0.01em; color:var(--ink);
  border-top:1px solid var(--line); padding-top:var(--s-4); margin:var(--s-6) 0 var(--s-2);
}
.turn-meta{ color:var(--dim); font-size:var(--t-xs); font-variant-numeric:tabular-nums;
  margin:var(--s-3) 0 var(--s-3); }
.turn-error{ color:var(--err); border-left:3px solid var(--err); padding:var(--s-2) var(--s-3);
  margin:0 0 var(--s-3); }
[data-testid="stChatMessage"]{ background:transparent; padding:0; gap:0; }
[data-testid="stChatMessageAvatarUser"],
[data-testid="stChatMessageAvatarAssistant"],
[data-testid="stChatMessageAvatarCustom"]{ display:none; }
[data-testid="stChatInput"]{
  border-radius:var(--r) !important; border:1px solid var(--ink) !important;
  background:var(--raised) !important;
}
[data-testid="stBottomBlockContainer"]{ background:var(--bg); max-width:1280px; margin:0 auto; }

/* Demarche de l'agent : une suite reelle d'actions, donc numerotee. */
.step{
  display:grid; grid-template-columns:2ch 10rem minmax(0,1fr) auto; gap:var(--s-3);
  align-items:baseline; border-top:1px solid var(--line);
  padding:var(--s-2) 0; margin-top:var(--s-3); font-size:var(--t-sm);
}
.step-n, .step-time{ color:var(--dim); font-variant-numeric:tabular-nums; }
.step-label{ font-weight:600; color:var(--ink); }
.step.err .step-label{ color:var(--err); }
.step-detail{ color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.thinking-label{ font-weight:600; font-size:var(--t-sm); color:var(--muted); margin-bottom:var(--s-1); }
.thinking{
  color:var(--muted); font-size:var(--t-sm); white-space:pre-wrap; max-height:220px; overflow:auto;
  border-left:2px solid var(--line-strong); padding-left:var(--s-3); margin-bottom:var(--s-3);
}

/* Architecture */
.arch-wrap{ background:var(--raised); border:1px solid var(--line); padding:var(--s-5);
  margin:0 0 var(--s-7); overflow-x:auto; }
.arch{ width:100%; min-width:760px; height:auto; display:block; }
.panel{ border-top:1px solid var(--ink); padding-top:var(--s-3); margin-bottom:var(--s-5); }
.panel-title{ font-stretch:var(--semi); font-weight:650; font-size:var(--t-md); color:var(--ink);
  margin:0 0 var(--s-3); }
.panel p, .panel li{ color:var(--muted); font-size:var(--t-sm); }
.panel ul{ margin:0; padding-left:var(--s-4); }
.panel li{ margin-bottom:var(--s-2); }
.panel li b{ color:var(--ink); font-weight:600; }
.section-title{ font-stretch:var(--semi); font-weight:650; font-size:var(--t-lg); color:var(--ink);
  border-top:1px solid var(--ink); padding-top:var(--s-3); margin:var(--s-6) 0 var(--s-4); }

/* ------------------------------------------------------------------ */
/* Ecarts a la normale (calcul statistique, encre de donnee)           */
/* ------------------------------------------------------------------ */
.ecarts{
  display:grid; grid-template-columns:minmax(0,5fr) minmax(0,7fr); gap:var(--s-6);
  margin:0 0 var(--s-6); padding-top:var(--s-4); border-top:1px solid var(--ink);
}
.ecarts .byline{ color:var(--muted); }
.ecart-list{ list-style:none; margin:0; padding:0; }
.ecart{
  display:grid; grid-template-columns:minmax(0,1fr) auto; column-gap:var(--s-4);
  border-top:1px solid var(--line); padding:var(--s-3) 0;
}
.ecart:first-child{ border-top:none; padding-top:0; }
.ecart-nom{ color:var(--ink); font-weight:600; font-stretch:var(--semi); }
.ecart-lieu{ color:var(--dim); font-size:var(--t-sm); font-stretch:var(--cond); }
.ecart-detail{ grid-column:1 / -1; color:var(--muted); font-size:var(--t-sm); line-height:1.45; }
.ecart-val{ font-stretch:var(--semi); font-weight:650; font-size:var(--t-lg);
  font-variant-numeric:tabular-nums; text-align:right; line-height:1.1; }
.ecart-val.haut{ color:var(--accent); }
.ecart-val.bas{ color:var(--ink); }
.ecart-val small{ display:block; font-size:var(--t-xs); font-weight:500; color:var(--dim);
  font-stretch:var(--cond); }

/* ------------------------------------------------------------------ */
/* Petits ecrans                                                       */
/* ------------------------------------------------------------------ */
@media (max-width: 640px){
  .block-container{ padding-top:calc(60px + var(--s-4)); padding-left:var(--s-3); padding-right:var(--s-3); }
  .lead-title{ font-size:2.125rem; }
  .page-title{ font-size:var(--t-xl); }
  h2{ font-size:var(--t-md) !important; }
  .kpi-band{ grid-template-columns:1fr; }
  .kpi-band .card-grid{ border-left:none; border-top:1px solid var(--line); }
  .card-grid{ grid-template-columns:repeat(2,1fr); }
  .card-grid > .card:nth-child(3){ border-left:none; padding-left:0; }
  .card-grid > .card:nth-child(n+3){ border-top:1px solid var(--line); }
  .kpi-band .card-grid > .card:first-child{ padding-left:0; }
  .card-value{ font-size:var(--t-lg); }
  .card-value-sm{ font-size:var(--t-md); }
  .brief, .ecarts{ grid-template-columns:1fr; gap:var(--s-4); }
  .brief-points{ grid-template-columns:1fr; }
  .brief-point:nth-child(2){ border-top:1px solid var(--line); padding-top:var(--s-3); }
  [data-testid="stDataFrame"]{ overflow-x:auto; }
  [data-testid="stTabs"] [role="tablist"]{ overflow-x:auto; flex-wrap:nowrap; gap:var(--s-4); }
  [data-testid="stTabs"] [role="tab"]{ white-space:nowrap; }
  .step{ grid-template-columns:2ch minmax(0,1fr) auto; }
  .step-detail{ display:none; }
}
@media (prefers-reduced-motion: reduce){
  *{ transition:none !important; animation:none !important; }
}
/* Pendant un rejeu, Streamlit passe chaque element deja affiche a un tiers
   d'opacite jusqu'a ce qu'il soit redessine. Ici les donnees affichees restent
   justes tant que les nouvelles n'ont pas remplace les anciennes : la page
   reste lisible et l'element se met a jour sur place. Le temoin d'activite de
   Streamlit, en haut a droite, signale toujours qu'un calcul est en cours. */
.stElementContainer[data-stale="true"]{ opacity:1 !important; transition:none !important; }

/* ------------------------------------------------------------------ */
/* Le HALL DE DEPARTS                                                  */
/* ------------------------------------------------------------------ */
/* Trois pieces empruntees a l'aerogare, et a elle seule : les volets du
   tableau Solari pour le chiffre du releve, le tableau des departs pour
   le sommaire, un bandeau d'embarquement qui suit le lecteur. Le tableau
   est la seule surface sombre de la page claire : c'est la piece forte,
   tout le reste garde la carte aeronautique. */
:root{
  --board:      #16212C;
  --board-cell: #22303B;
  --board-ink:  #F2F4F1;
  --board-dim:  #A9B4BC;
  --board-hot:  #F08DBB;
  --board-line: #2E3D49;
}
html[data-skytrace="dark"]{
  --board:      #070D13;
  --board-cell: #15212B;
  --board-line: #22303B;
}

/* -- Tableau des departs : le sommaire du projet ----------------------- */
.departs{ background:var(--board); color:var(--board-ink); border-radius:6px;
  padding:var(--s-5) var(--s-5) var(--s-3); margin:var(--s-6) 0 var(--s-7); }
.departs-tete{ display:flex; align-items:baseline; justify-content:space-between;
  flex-wrap:wrap; gap:var(--s-2) var(--s-5); margin:0 0 var(--s-4); }
.departs-titre{ font-stretch:var(--wide); font-weight:750; font-size:var(--t-xl);
  letter-spacing:-0.02em; line-height:1; color:var(--board-ink); margin:0; }
.departs-chapeau{ color:var(--board-dim); font-size:var(--t-sm); margin:0; max-width:56ch; }
.departs-cols, .depart{
  display:grid; grid-template-columns:minmax(11rem,15rem) minmax(0,1fr) 9.5rem;
  column-gap:var(--s-5); align-items:center;
}
.departs-cols{ color:var(--board-dim); font-size:var(--t-xs); font-stretch:var(--cond);
  padding:0 var(--s-2) var(--s-2); border-bottom:1px solid var(--board-line); }
.departs-groupe{ color:var(--board-dim); font-size:var(--t-xs); font-stretch:var(--cond);
  padding:var(--s-4) var(--s-2) var(--s-1); margin:0; }
a.depart{
  padding:var(--s-2); border-bottom:1px solid var(--board-line);
  color:var(--board-ink) !important; text-decoration:none !important; border-radius:3px;
}
.depart .dest{
  position:relative; display:block; padding:var(--s-2) var(--s-3);
  background:var(--board-cell); border-radius:3px;
  font-stretch:var(--semi); font-weight:700; font-size:var(--t-md); line-height:1.2;
  transform-origin:50% 50%; isolation:isolate;
}
/* La charniere passe DERRIERE les lettres : devant, elle se lirait barree. */
.depart .dest::after{ content:""; position:absolute; left:0; right:0; top:50%; height:1px;
  background:var(--board); z-index:-1; }
.depart .voir{ color:var(--board-dim); font-size:var(--t-sm); line-height:1.45; }
.depart .voir b{ color:var(--board-ink); font-weight:600; font-variant-numeric:tabular-nums; }
.depart .porte{ justify-self:end; font-size:var(--t-sm); font-weight:600;
  color:var(--board-dim); white-space:nowrap; }
a.depart:hover, a.depart:focus-visible{ background:rgba(240,141,187,0.10); }
a.depart:hover .porte, a.depart:focus-visible .porte{ color:var(--board-hot); }
a.depart:hover .dest, a.depart:focus-visible .dest{ animation:volet-bascule 320ms ease-out; }
a.depart:focus-visible{ outline:2px solid var(--board-hot); outline-offset:-2px; }
@keyframes volet-bascule{ 0%{ transform:rotateX(0); } 45%{ transform:rotateX(-80deg); }
  100%{ transform:rotateX(0); } }

/* -- Bandeau d'embarquement : il suit le lecteur une fois le tableau passe */
.dock{
  position:fixed; left:50%; bottom:var(--s-4); z-index:999990;
  transform:translate(-50%, calc(100% + var(--s-5))); transition:transform 260ms ease;
  display:flex; align-items:center; gap:var(--s-1); max-width:calc(100vw - var(--s-5));
  overflow-x:auto; scrollbar-width:none; padding:var(--s-1);
  background:var(--board); border:1px solid var(--board-line); border-radius:8px;
  box-shadow:0 12px 32px rgba(9,18,26,.28);
}
.dock::-webkit-scrollbar{ display:none; }
.dock.visible{ transform:translate(-50%, 0); }
.dock a{ flex:none; padding:var(--s-2) var(--s-3); border-radius:5px; white-space:nowrap;
  color:var(--board-dim) !important; text-decoration:none !important;
  font-size:var(--t-sm); font-weight:600; font-stretch:var(--semi); }
.dock a:hover{ color:var(--board-ink) !important; background:var(--board-cell); }
.dock a[aria-current="true"]{ color:var(--board-ink) !important; background:var(--board-cell);
  box-shadow:inset 0 -2px 0 var(--board-hot); }
.dock a:focus-visible{ outline:2px solid var(--board-hot); outline-offset:1px; }
.dock .dock-nom{ color:var(--board-ink) !important; font-stretch:var(--wide); font-weight:800; }
.dock .dock-sep{ flex:none; width:1px; align-self:stretch; margin:var(--s-1) var(--s-1);
  background:var(--board-line); }
.dock a.dock-chercher{ color:var(--board-ink) !important; }
/* Trop etroit pour tout montrer, le bandeau defile : la recherche, elle,
   reste collee au bord, sans quoi rien ne disait qu'elle existe. */
@media (max-width: 1330px){
  .dock{ padding-right:0; }
  .dock a.dock-chercher{ position:sticky; right:0; padding-right:var(--s-4); border-radius:0;
    background:var(--board); box-shadow:-14px 0 14px var(--board); }
  .dock a.dock-chercher:hover{ background:var(--board-cell); }
}
/* Sur un ecran de 1280, tout tient en serrant un peu les liens. */
@media (min-width: 1200px) and (max-width: 1330px){
  .dock a{ padding-left:9px; padding-right:9px; }
}
/* Sur telephone : pas de clavier, donc pas de raccourci ; et la place va aux
   rubriques plutot qu'au nom du site. */
@media (max-width: 640px){
  .dock kbd, .dock .dock-nom, .dock .dock-nom + .dock-sep{ display:none; }
}
.departs-chercher{ display:inline-flex; align-items:center; gap:var(--s-2);
  color:var(--board-ink) !important; text-decoration:none !important;
  font-size:var(--t-sm); font-weight:600; padding:var(--s-1) var(--s-3);
  border:1px solid var(--board-line); border-radius:5px; }
.departs-chercher:hover{ background:var(--board-cell); }
.departs-chercher:focus-visible{ outline:2px solid var(--board-hot); outline-offset:2px; }
.dock kbd, .departs-chercher kbd, .palette kbd{
  font-family:inherit; font-size:var(--t-xs); font-weight:600; color:var(--board-dim);
  border:1px solid var(--board-line); border-radius:3px; padding:0 var(--s-1);
  margin-left:var(--s-1); background:transparent; }

/* -- Palette : Ctrl K, ou /, ouvre une recherche sur toutes les rubriques */
.palette{ position:fixed; inset:0; z-index:999995; display:flex; justify-content:center;
  align-items:flex-start; padding:14vh var(--s-4) var(--s-4);
  background:rgba(7,13,19,.55); backdrop-filter:blur(3px); }
.palette[hidden]{ display:none; }
.palette-boite{ width:min(640px, 100%); background:var(--board); color:var(--board-ink);
  border:1px solid var(--board-line); border-radius:10px; overflow:hidden;
  box-shadow:0 24px 64px rgba(0,0,0,.45); animation:palette-entree 140ms ease-out; }
@keyframes palette-entree{ from{ opacity:0; transform:translateY(-6px) scale(.985); } }
.palette input{ width:100%; box-sizing:border-box; border:0; outline:none;
  background:transparent; color:var(--board-ink); font:inherit; font-size:var(--t-lg);
  font-stretch:var(--semi); padding:var(--s-4) var(--s-5);
  border-bottom:1px solid var(--board-line); }
.palette input::placeholder{ color:var(--board-dim); }
.palette ul{ list-style:none; margin:0; padding:var(--s-2); max-height:min(56vh, 460px);
  overflow-y:auto; }
.palette li{ display:grid; grid-template-columns:minmax(8rem, 11rem) minmax(0,1fr) auto;
  gap:var(--s-4); align-items:baseline; padding:var(--s-2) var(--s-3); border-radius:6px;
  cursor:pointer; }
.palette li[aria-selected="true"]{ background:var(--board-cell);
  box-shadow:inset 2px 0 0 var(--board-hot); }
.palette .p-nom{ font-weight:700; font-stretch:var(--semi); }
.palette .p-voir{ color:var(--board-dim); font-size:var(--t-sm); line-height:1.4;
  overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.palette .p-genre{ color:var(--board-dim); font-size:var(--t-xs); }
.palette .p-vide{ display:block; color:var(--board-dim); cursor:default; }
.palette-pied{ margin:0; padding:var(--s-2) var(--s-5) var(--s-3); color:var(--board-dim);
  font-size:var(--t-xs); border-top:1px solid var(--board-line); }
@media (max-width: 640px){
  .palette{ padding-top:var(--s-5); }
  .palette li{ grid-template-columns:minmax(0,1fr) auto; }
  .palette .p-voir{ grid-column:1 / -1; grid-row:2; white-space:normal; }
}

/* Les pastilles de filtre passent a la ligne : elles defilaient dans une
   rangee sans barre, et « inconnu » restait hors de vue. */
.st-key-filtres [data-testid="stButtonGroup"] [role="radiogroup"],
.st-key-filtres [data-testid="stButtonGroup"] [role="group"]{
  flex-wrap:wrap; overflow:visible; -webkit-mask-image:none; mask-image:none; }

/* Un saut vers les onglets ou le titre s'arrete sous l'en-tete fixe. */
[data-testid="stTabs"], .st-key-ciel, .st-key-fiche_globe{ scroll-margin-top:84px; }
/* Le bandeau ne doit jamais masquer le bas de la page. */
.block-container{ padding-bottom:calc(var(--s-7) + 56px); }

@media (max-width: 640px){
  .departs{ padding:var(--s-4) var(--s-3) var(--s-2); margin-left:calc(-1 * var(--s-1));
    margin-right:calc(-1 * var(--s-1)); }
  .departs-cols{ display:none; }
  .depart{ grid-template-columns:minmax(0,1fr) auto; row-gap:var(--s-2); }
  .depart .voir{ grid-column:1 / -1; grid-row:2; }
}
@media (prefers-reduced-motion: reduce){
  .dock{ transition:none; }
  .palette-boite{ animation:none; }
}
"""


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
MOLETTE_JS = """
<script>
(() => {
  if (window.__skytraceMolette) return;
  window.__skytraceMolette = true;
  window.addEventListener("wheel", (e) => {
    if (e.ctrlKey || e.metaKey) return;
    const carte = e.target.closest && e.target.closest('[data-testid="stDeckGlJsonChart"]');
    if (carte) e.stopPropagation();
  }, { capture: true });
})();
</script>
"""


def _rgb(teinte: str) -> list[int]:
    return [int(teinte[i : i + 2], 16) for i in (1, 3, 5)]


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
            get_color=_rgb(TOKENS["canevas"]),
            width_min_pixels=1,
            get_width=1,
            pickable=False,
        ),
        pdk.Layer(
            "GeoJsonLayer",
            data=f"{FOND_URL}/terres.geojson",
            id="fond-terres",
            filled=True,
            get_fill_color=_rgb(TOKENS["terre"]),
            get_line_color=_rgb(TOKENS["cote"]),
            line_width_min_pixels=1,
            **commun,
        ),
        pdk.Layer(
            "GeoJsonLayer",
            data=f"{FOND_URL}/lacs.geojson",
            id="fond-lacs",
            filled=True,
            get_fill_color=_rgb(TOKENS["eau"]),
            get_line_color=_rgb(TOKENS["cote"]),
            line_width_min_pixels=0.6,
            **commun,
        ),
        pdk.Layer(
            "GeoJsonLayer",
            data=f"{FOND_URL}/frontieres.geojson",
            id="fond-frontieres",
            filled=False,
            get_line_color=_rgb(TOKENS["frontiere"]),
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


def sparkline(valeurs: list[float], *, largeur: int = 240, hauteur: int = 40) -> str:
    """Courbe miniature en SVG, a inserer dans une carte.

    Pas de bibliotheque : une polyligne suffit, et un graphe Plotly de
    quarante pixels de haut couterait un conteneur, une infobulle et une
    barre d'outils pour dessiner une ligne.

    Aucun axe, aucune graduation, aucune valeur. Une sparkline ne se lit pas,
    elle se percoit : elle dit "ca monte", "ca oscille", "c'est plat". Y
    ajouter des reperes en ferait un mauvais graphe plutot qu'une bonne
    vignette.
    """
    if len(valeurs) < 2:
        return ""

    bas, haut = min(valeurs), max(valeurs)
    amplitude = haut - bas
    marge = 3

    def y(valeur: float) -> float:
        if amplitude == 0:
            return hauteur / 2
        # SVG compte vers le bas : on inverse pour que le haut soit le maximum.
        return marge + (hauteur - 2 * marge) * (1 - (valeur - bas) / amplitude)

    pas = largeur / (len(valeurs) - 1)
    points = [(i * pas, y(v)) for i, v in enumerate(valeurs)]
    trace = " ".join(f"{x:.1f},{p:.1f}" for x, p in points)
    # L'aire sous la courbe ferme le trace jusqu'a la ligne de base.
    aire = f"{trace} {largeur:.1f},{hauteur} 0,{hauteur}"
    fin_x, fin_y = points[-1]

    return (
        f'<svg class="spark" viewBox="0 0 {largeur} {hauteur}" '
        f'preserveAspectRatio="none" aria-hidden="true">'
        f'<polygon points="{aire}" fill="var(--accent-soft)"/>'
        f'<polyline points="{trace}" fill="none" stroke="var(--accent)" '
        f'stroke-width="1.5" vector-effect="non-scaling-stroke" '
        f'stroke-linejoin="round" stroke-linecap="round"/>'
        f'<circle cx="{fin_x:.1f}" cy="{fin_y:.1f}" r="2.5" fill="var(--accent)"/>'
        f"</svg>"
    )


def hero_card(
    titre: str,
    valeur: str,
    *,
    courbe: list[float] | None = None,
    delta: float | None = None,
    note: str = "",
) -> str:
    """Carte principale : un chiffre, son evolution, sa courbe.

    Les indicateurs cumules - positions collectees, nombre de releves - ne
    peuvent que monter : leur montrer une variation n'apprend rien. Celui-ci
    est le seul qui respire, puisqu'il compte les appareils en vol a l'instant
    du dernier releve. C'est donc lui qui merite la place et la courbe.
    """
    fleche, classe = "", "flat"
    if delta is not None and abs(delta) >= 0.1:
        fleche = "▲" if delta > 0 else "▼"
        # Ni bon ni mauvais : plus d'avions la nuit n'est pas un progres.
        # La couleur dit le SENS de la variation, pas un jugement.
        classe = "up" if delta > 0 else "down"

    variation = (
        f'<span class="delta {classe}">{fleche} {abs(delta):.1f} %</span>'.replace(".", ",")
        if delta is not None and abs(delta) >= 0.1
        else ""
    )
    return (
        '<div class="card card-hero">'
        f'<div class="card-label">{titre}</div>'
        f'<div class="card-row"><span class="card-value">{valeur}</span>{variation}</div>'
        f"{sparkline(courbe or [])}"
        f'<div class="card-note">{note}</div>'
        "</div>"
    )


def stat_card(titre: str, valeur: str, note: str = "") -> str:
    """Carte secondaire : un cumul, sans variation ni courbe."""
    return (
        '<div class="card">'
        f'<div class="card-label">{titre}</div>'
        f'<div class="card-value card-value-sm">{valeur}</div>'
        f'<div class="card-note">{note}</div>'
        "</div>"
    )


def chart_config() -> dict:
    """Options du rendu Plotly.

    La barre d'outils est retirée partout, et non plus seulement sur écran
    tactile. Ses boutons - zoom, lasso, capture d'écran - n'ont d'utilité sur
    aucun de ces graphes : ils servent à explorer une figure qu'on aurait
    produite pour soi. Ici les graphes sont des conclusions, pas des bacs à
    sable. Et flottant au-dessus du coin supérieur droit, elle recouvrait les
    légendes tout en annonçant la bibliothèque avant d'annoncer la donnée.
    """
    return {"displayModeBar": False, "responsive": True}


#: Plotly ecrit ses dates en anglais (« Oct 18 »), et Streamlit ne livre pas
#: sa traduction : des dates en chiffres, dans l'ordre francais, s'en passent.
DATES_FRANCAISES = [
    {"dtickrange": [None, 86_399_999], "value": "%H h\n%d/%m"},
    {"dtickrange": [86_400_000, "M1"], "value": "%d/%m\n%Y"},
    {"dtickrange": ["M1", None], "value": "%m/%Y"},
]


def dates_en_francais(fig) -> None:
    """Axe horizontal et infobulles en « 18/10 », quand l'axe porte des dates."""

    def est_une_date(valeurs) -> bool:
        if valeurs is None or len(valeurs) == 0:
            return False
        premiere = next((v for v in valeurs if not pd.isna(v)), None)
        return isinstance(premiere, date | np.datetime64)

    if not any(est_une_date(getattr(trace, "x", None)) for trace in fig.data):
        return
    if fig.layout.xaxis.tickformat or fig.layout.xaxis.type == "category":
        return
    fig.update_xaxes(tickformatstops=DATES_FRANCAISES, hoverformat="%d/%m/%Y %H:%M")


def style_fig(fig, height: int | None = None):
    """Applique le thème du tableau de bord à une figure Plotly.

    Choix de lisibilité plutôt que d'effet : grille discrète (elle guide sans
    concurrencer la donnée), tout en Archivo, et infobulle blanche cerclée
    d'encre, comme une étiquette de carte.
    """
    axis = {
        "gridcolor": TOKENS["grid"],
        "zerolinecolor": TOKENS["line_strong"],
        "linecolor": TOKENS["line_strong"],
        "tickfont": {"family": "Archivo, sans-serif", "size": 12, "color": TOKENS["muted"]},
        "title": {"font": {"family": "Archivo, sans-serif", "size": 12, "color": TOKENS["dim"]}},
    }
    fig.update_layout(
        template=TOKENS["plotly"],
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        colorway=PALETTE,
        font={"family": "Archivo, sans-serif", "color": TOKENS["muted"], "size": 12},
        margin={"l": 8, "r": 8, "t": 14, "b": 6},
        xaxis=axis,
        yaxis=axis,
        legend={
            "bgcolor": "rgba(0,0,0,0)",
            "font": {"family": "Archivo, sans-serif", "size": 12, "color": TOKENS["muted"]},
        },
        hoverlabel={
            "bgcolor": TOKENS["raised"],
            "bordercolor": TOKENS["text"],
            "font": {"family": "Archivo, sans-serif", "size": 13, "color": TOKENS["text"]},
        },
        # Virgule decimale et espace des milliers, sur les axes et au survol.
        separators=", ",
    )
    dates_en_francais(fig)
    # Le titre n'est stylé QUE s'il existe. Toucher au titre d'une figure qui
    # n'en a pas (via `title_font` ou `title={"text": None}`) fait afficher à
    # Plotly le littéral "undefined" au-dessus du graphe : côté JavaScript,
    # l'absence de texte est sérialisée en `undefined` puis rendue telle quelle.
    if fig.layout.title.text:
        fig.update_layout(
            title_font={"family": "Archivo, sans-serif", "size": 14, "color": TOKENS["text"]}
        )

    if height:
        # Les hauteurs sont calibrees pour un écran large. Sur telephone,
        # les conserver telles quelles ferait de la page un couloir : chaque
        # graphe occuperait la moitié de l'écran, et il y en a huit.
        fig.update_layout(height=int(height * 0.72) if is_handheld() else height)
    return fig


# ---------------------------------------------------------------------------
# Accès aux données
# ---------------------------------------------------------------------------
#: Bornes des lectures du tableau de bord. Sans plafond, DuckDB vise 80 % de
#: la memoire de l'HOTE, pas du conteneur : une requete lourde ferait tuer le
#: processus, donc la page de tous les visiteurs. Aucune lecture de fichier
#: hors de l'entrepot, aucune extension installee a la volee.
LECTURE_DUCKDB = {
    "memory_limit": os.environ.get("SKYTRACE_DUCKDB_READ_MEMORY", "600MB"),
    "threads": 2,
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
}


@st.cache_data(ttl=90, show_spinner=False)
def load(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Exécute une requête sur l'entrepôt en lecture seule.

    `params` lie des valeurs aux marqueurs `?` de la requête. TOUTE valeur
    qui ne vient pas du code source doit passer par là plutôt que par une
    f-string : une apostrophe dans un libellé suffirait à casser la requête,
    et une valeur choisie ailleurs pourrait en changer le sens. Les
    paramètres sont un tuple pour rester hachables, donc compatibles avec le
    cache.

    Lecture seule volontairement : DuckDB n'autorise qu'un seul écrivain,
    et le tableau de bord ne doit jamais bloquer un run dbt en cours.

    Cache de 90 s : la donnée amont ne change qu'à chaque collecte (une heure au
    mieux), donc interroger DuckDB à chaque interaction de widget était du
    gaspillage pur - c'était la principale source de latence perçue.

    Le fuseau est force en UTC : DuckDB rend sinon les TIMESTAMPTZ dans le
    fuseau de la machine, et la page afficherait des heures locales sous
    des libellés "UTC".
    """
    with duckdb.connect(
        str(SETTINGS.resolved_duckdb_path), read_only=True, config=LECTURE_DUCKDB
    ) as connection:
        connection.execute(f"SET TimeZone = '{WAREHOUSE_TIMEZONE}'")
        return connection.execute(sql, list(params)).df()


#: Sans donnees a montrer, la page retente a ce rythme.
REESSAI_S = 15


def warehouse_is_ready() -> tuple[bool, str]:
    path = SETTINGS.resolved_duckdb_path
    if not path.exists():
        # Le chemin va au journal, pas au visiteur.
        logger.warning("Entrepôt introuvable : %s", path)
        return False, "Les données ne sont pas encore là."
    try:
        load("select 1 from marts.fct_aircraft_positions limit 1")
    except duckdb.IOException:
        return False, "Entrepôt verrouillé par une écriture en cours. Réessayer dans un instant."
    except duckdb.CatalogException:
        return False, "Les tables `marts` n'existent pas encore."
    return True, ""


#: Sur R2, le collecteur n'écrit pas dans git : Streamlit ne se redéploie
#: donc pas tout seul. Le dashboard reconstruit l'entrepôt depuis R2 à
#: intervalle régulier (le `bucket` temporel casse le cache).
REBUILD_INTERVAL_SECONDS = 600

#: Plafond de duree de CHAQUE etape d'une reconstruction (une tranche, ou le
#: `dbt build` final). Il n'existe que pour garantir que la page rend la main.
#:
#: Mesure le 18 septembre 2026 sur 509 Mo de lac : environ 100 s pour un
#: `dbt build` d'un seul bloc, et 300 s en tout pour une construction complete
#: par tranches. L'ancienne valeur (300 s pour l'ensemble) ne laissait plus
#: aucune marge, et sa justification ("une dizaine de secondes") etait fausse
#: depuis longtemps.
REBUILD_TIMEOUT_SECONDS = 900

#: Plafond de memoire donne a DuckDB pendant la reconstruction.
#:
#: Sans lui, DuckDB prend 80 % de la RAM qu'il voit, ce qui n'a aucun rapport
#: avec le plafond du conteneur : le processus est tue sans trace avant que
#: DuckDB ne cherche a deborder sur disque, et la page affiche seulement
#: "Oh no. Error running app". Avec ce plafond, la reconstruction complete
#: mesuree culmine a 2,0 Go pour le processus entier, contre 6,7 Go avant.
#: Surchargeable par la variable d'environnement du meme nom.
DUCKDB_MEMORY_LIMIT = "1500MB"

#: Modeles dbt executes en parallele pendant la reconstruction.
#:
#: Le plafond ci-dessus est PARTAGE entre les modeles concurrents. Mesure sous
#: 1,5 Go : avec 2 threads la reconstruction complete passe 5 fois sur 5, avec
#: 4 threads elle echoue 2 fois sur 2 en `Out of Memory` (fct_airport_activity
#: et fct_airline_airport_activity, qui agregent tous deux l'historique en meme
#: temps). Le gain de vitesse des 4 threads n'existe donc pas : un build qui
#: echoue ne va pas plus vite qu'un build qui reussit.
DBT_THREADS = "2"


#: Colonnes que le tableau de bord LIT et que l'entrepot doit donc porter.
#: Cette liste est la contrepartie de la promesse faite par les marts : si
#: l'une manque, ce n'est pas une requete a corriger, c'est un entrepot en
#: retard sur le code.
REQUIRED_COLUMNS = {
    "marts.fct_aircraft_positions": (
        "emergency_kind",
        "is_position_stale",
        "ingestion_region",
    ),
    "marts.dim_aircraft": ("airline_source",),
    "marts.fct_aircraft_predictions": (
        "predicted_commercial",
        "training_commercial_share",
        "score_for_this_aircraft",
    ),
}


def schema_drift() -> list[str]:
    """Colonnes attendues par le code et absentes de l'entrepot.

    POURQUOI CETTE VERIFICATION EXISTE. `fct_aircraft_positions` est
    incremental. Quand une colonne y est ajoutee, `on_schema_change =
    'append_new_columns'` l'ajoute bien a la table, mais laisse a NULL toutes
    les lignes deja presentes : dbt ne retro-remplit pas. Un test `not_null`
    sur cette colonne echoue alors sur l'historique entier, `dbt build`
    s'arrete, et TOUT l'aval est ignore - y compris les dimensions, qui
    restent a l'ancien schema.

    Le tableau de bord se retrouve alors devant un entrepôt à moitié à jour et
    plante sur une colonne manquante. C'est arrive en production : le code
    etait deploye, l'entrepot ne l'etait pas.

    La reponse est une reconstruction COMPLETE, pas un rattrapage : le lac est
    immuable et tout rebatir coute une dizaine de secondes.
    """
    chemin = SETTINGS.resolved_duckdb_path
    if not chemin.exists():
        return []

    manquantes: list[str] = []
    try:
        # La configuration de `load` : deux reglages differents sur un meme
        # fichier sont refuses par DuckDB, et la derive passerait inapercue.
        with duckdb.connect(str(chemin), read_only=True, config=LECTURE_DUCKDB) as connection:
            for table, colonnes in REQUIRED_COLUMNS.items():
                presentes = {
                    ligne[0]
                    for ligne in connection.execute(
                        "select column_name from information_schema.columns "
                        "where table_schema || '.' || table_name = ?",
                        [table],
                    ).fetchall()
                }
                if not presentes:
                    # Table absente : la reconstruction normale s'en charge.
                    continue
                manquantes += [f"{table}.{c}" for c in colonnes if c not in presentes]
    except duckdb.Error:
        # Entrepot verrouille ou illisible : ce n'est pas a cette fonction de
        # le diagnostiquer, elle repond simplement qu'elle ne sait pas.
        return []
    return manquantes


def _needs_rebuild() -> bool:
    duckdb_path = SETTINGS.resolved_duckdb_path
    # Reconstruire seulement si un fichier source est plus récent.
    states = sorted(SETTINGS.states_dir.rglob("*.parquet"))
    if not states:
        return False
    newest = max(path.stat().st_mtime for path in states)
    return (not duckdb_path.exists()) or duckdb_path.stat().st_mtime < newest


@st.cache_resource(show_spinner="Mise à jour des données...")
def ensure_warehouse_built(bucket: int) -> None:
    """Reconstruit les marts à partir du lac LOCAL si nécessaire.

    Jamais sur la démo publique : l'entrepôt y est construit par le collecteur
    et téléchargé (voir `assurer_entrepot`). Le rebâtir prend de 2 à 4 Go, et
    le conteneur en a moins de 3 : le site était coupé pour tout le monde.

    `bucket` est un compteur temporel : quand il change (toutes les
    REBUILD_INTERVAL_SECONDS), st.cache_resource rejoue la fonction.
    Il fait partie de la clé de cache - ne pas le préfixer d'un underscore.
    """
    _ = bucket  # sert uniquement de clé de cache
    import os
    import subprocess
    import sys

    manquantes = schema_drift()
    if not manquantes and not _needs_rebuild():
        return

    from skytrace.warehouse import tranches

    SETTINGS.ensure_directories()
    plafond = {
        "SKYTRACE_DUCKDB_MEMORY_LIMIT": os.environ.get(
            "SKYTRACE_DUCKDB_MEMORY_LIMIT", DUCKDB_MEMORY_LIMIT
        )
    }

    # La table de faits est le seul modele qui lit l'historique entier en une
    # instruction : 4,4 Go de pic sur 11,8 millions de lignes, et un echec
    # `Out of Memory` sous 3 Go meme avec le debordement sur disque. Quand elle
    # doit etre construite en entier (entrepot neuf, ou colonne manquante),
    # elle l'est par tranches : la memoire ne depend plus que de la tranche.
    # Voir src/skytrace/warehouse/tranches.py.
    par_tranches = bool(manquantes) or tranches.faits_absents(SETTINGS)
    if par_tranches:
        tranches.pre_remplir(
            SETTINGS,
            reconstruction_complete=bool(manquantes),
            env=plafond,
            timeout=REBUILD_TIMEOUT_SECONDS,
        )

    # Une colonne attendue et absente signifie que l'entrepot est en retard
    # sur le code. Une reconstruction incrementale ne rattraperait pas :
    # l'historique resterait a NULL sur les nouvelles colonnes, et le test
    # `not_null` ferait echouer le build, donc ignorer tout l'aval. On
    # reconstruit entierement, mais c'est `pre_remplir` qui s'en charge : le
    # `--full-refresh` ne doit PAS etre repete ici, sans quoi tout serait
    # relu d'un coup, ce que le decoupage existe pour eviter.
    complet = ["--full-refresh"] if manquantes and not par_tranches else []

    subprocess.run(
        [
            sys.executable,
            "-m",
            "dbt.cli.main",
            "build",
            *complet,
            "--threads",
            DBT_THREADS,
            "--project-dir",
            str(SETTINGS.dbt_project_dir),
            "--profiles-dir",
            str(SETTINGS.dbt_project_dir),
            "--target",
            SETTINGS.dbt_target,
        ],
        env={**os.environ, **SETTINGS.dbt_env(), **plafond},
        cwd=str(SETTINGS.dbt_project_dir),
        check=True,
        # SANS DELAI, UNE RECONSTRUCTION QUI COINCE FIGE LA PAGE POUR TOUJOURS.
        # dbt lit un lac distant : une connexion R2 qui pend ne rend jamais la
        # main, et Streamlit attend le sous-processus sans rien afficher.
        # L'utilisateur voit une page blanche eternelle, pire qu'une erreur.
        timeout=REBUILD_TIMEOUT_SECONDS,
    )


#: Une verification du manifeste au plus toutes les deux minutes, quel que
#: soit le nombre de visiteurs : une lecture R2 de quelques centaines d'octets.
VERIFICATION_ENTREPOT_S = 120


@st.cache_resource
def _telechargement_de_fond():
    """Le telechargeur partage par toutes les sessions (un seul fil a la fois)."""
    from skytrace.warehouse import service

    return service.TelechargementDeFond(
        lambda: service.telecharger(SETTINGS, SETTINGS.resolved_duckdb_path),
        intervalle_s=VERIFICATION_ENTREPOT_S,
    )


@st.cache_resource
def _version_des_caches() -> dict:
    """Version de l'entrepot sur laquelle reposent les caches de requetes."""
    return {}


def version_des_donnees() -> int | None:
    """Empreinte de l'entrepôt en place : elle change quand un nouveau le remplace.

    Le téléchargement (`service.telecharger`) comme la reconstruction locale
    réécrivent le fichier ; les lectures du tableau de bord, en lecture seule,
    n'y touchent pas.
    """
    try:
        return SETTINGS.resolved_duckdb_path.stat().st_mtime_ns
    except OSError:
        return None


def assurer_entrepot() -> None:
    """Un entrepot a lire, sans faire attendre le visiteur s'il en existe deja un.

    Sur R2, la mise a jour part en tache de fond (voir
    `service.TelechargementDeFond`) : la page sert le fichier en place. On
    n'attend que s'il n'y a encore rien a montrer, au demarrage du conteneur.
    En local, c'est `ensure_warehouse_built` qui construit. Sur R2, jamais : si
    rien n'est encore lisible, la page le dit et reessaie d'elle-meme.
    """
    import time as _time

    creneau = int(_time.time() // REBUILD_INTERVAL_SECONDS)
    if not SETTINGS.uses_r2:
        ensure_warehouse_built(creneau)
        return

    fond = _telechargement_de_fond()
    if SETTINGS.resolved_duckdb_path.exists():
        fond.demander()
    else:
        with st.spinner("Téléchargement des données..."):
            fond.demander()
            fond.attendre()

    # Un nouvel entrepot est en place : les resultats mis en cache decrivent
    # l'ancien. Une seule session vide les caches, une fois par version.
    version = version_des_donnees()
    caches = _version_des_caches()
    if version is not None and caches.get("version") != version:
        if caches.get("version") is not None:
            st.cache_data.clear()
        caches["version"] = version


# ---------------------------------------------------------------------------
# En-tête et commandes
# ---------------------------------------------------------------------------
def section(titre: str, rendu, *args, **kwargs) -> bool:
    """Rend une section, et l'ISOLE du reste de la page si elle echoue.

    LA RAISON D'ETRE DE CETTE FONCTION. Streamlit execute le script de haut
    en bas : une exception non rattrapee dans n'importe quelle section
    interrompt tout ce qui suit ET efface ce qui precede, remplaces par une
    page d'erreur. Une borne de tranche mal calculee dans un graphe de
    ponctualite suffisait donc a faire disparaitre la carte, les indicateurs
    et l'analyse. C'est arrive.

    Le rapport degats/cause est absurde : la panne d'un panneau accessoire
    coute la totalite du tableau de bord. Chaque section est desormais
    autonome. Si l'une tombe, elle affiche son propre message et les autres
    continuent - le comportement qu'on attend d'une page composee de
    plusieurs vues independantes.

    Ce n'est PAS un moyen d'ignorer les bogues : l'erreur reste visible, elle
    est nommee, et le detail technique reste consultable. Elle cesse
    seulement d'etre contagieuse.
    """
    try:
        rendu(*args, **kwargs)
        return True
    except duckdb.IOException:
        # L'entrepot est en cours de reecriture par une autre session. Ce
        # n'est pas une panne, c'est une seconde a attendre.
        st.info(f"« {titre} » : entrepôt en cours de mise à jour, réessayer dans un instant.")
    except Exception as exc:  # noqa: BLE001 - la contagion est le vrai danger
        # Le type de l'erreur pour le visiteur, la trace pour le journal du
        # serveur. Une trace affichee publiquement donnerait chemins, versions
        # et requetes a qui voudrait sonder l'application.
        st.warning(f"Section « {titre} » indisponible : {type(exc).__name__}.")
        logger.exception("Section %s en echec", titre)
    return False


def display_region() -> str:
    """Zone du dernier relevé, lue dans la donnée plutôt que dans la config.

    Le collecteur peut changer de zone ; le header doit refléter ce qui a
    réellement ete collecte, pas un paramètre. Repli sur la config si
    l'entrepôt n'est pas encore lisible.
    """
    try:
        df = load(
            "select ingestion_region from marts.fct_aircraft_positions "
            "order by snapshot_at desc limit 1"
        )
        if not df.empty and df.iloc[0]["ingestion_region"]:
            return str(df.iloc[0]["ingestion_region"])
    except Exception:  # noqa: BLE001, S110 - repli volontaire, voir plus bas
        # L'entrepot peut ne pas etre encore lisible au premier rendu. La
        # zone affichee dans l'en-tete n'est pas une information critique :
        # on retombe sur la configuration plutot que d'empecher la page.
        pass
    return SETTINGS.region


inject_theme()


def graphique(figure, cle: str, titre: str) -> None:
    """Un graphique, et sous lui le bouton « Expliquer ce graphique ».

    `cle` identifie le graphique (stable d'une page à l'autre) ; `titre` est
    ce que le modèle lit en premier. La lecture part des données de la figure
    elle-même : voir src/skytrace/agent/lecture.py.
    """
    # Une clef explicite : sans elle, Streamlit en tire une du contenu, et deux
    # graphiques identiques (le meme avion suivi sur le globe ET choisi sur la
    # carte) faisaient echouer toute la section.
    st.plotly_chart(figure, width="stretch", config=chart_config(), key=f"graphique_{cle}")
    copilote.render_lecture(figure, cle, titre)


#: Cadence a laquelle le radar guette un nouvel entrepot (`veiller_les_donnees`).
#: La collecte est horaire ; une minute suffit pour qu'un releve tout juste
#: publie apparaisse sans que le lecteur ait a recharger. Guetter ne coute
#: qu'un `stat` : la page n'est redessinee que si les donnees ont change.
#:
#: Il y avait ici un panneau lateral (interrupteur, neuf intervalles de 15 s a
#: 24 h, bouton de rechargement) : des reglages de developpeur, exposes au
#: visiteur, qui encombraient l'ecran sans rien lui apprendre.
RAFRAICHISSEMENT_S = 60


# Construction INITIALE, indispensable avant la vérification d'état qui suit :
# sur un environnement neuf (Streamlit Cloud), l'entrepôt n'existe pas encore
# et la page s'arrêterait avant même d'avoir tenté de le bâtir. Le
# rafraîchissement périodique, lui, se fait dans le fragment `render()`.
# `st.cache_resource` rend ce second appel gratuit tant que le créneau de
# reconstruction n'a pas changé.
try:
    assurer_entrepot()
except Exception as exc:  # noqa: BLE001 - dégradation douce, pas de trace
    logger.exception("Construction de l'entrepôt impossible")
    st.warning(f"Entrepôt pas encore disponible ({type(exc).__name__}).")

ready, message = warehouse_is_ready()
if not ready:
    st.info(f"{message} La page réessaie toute seule, dans quelques secondes.")

    def _reessayer() -> None:
        try:
            assurer_entrepot()
        except Exception as exc:  # noqa: BLE001 - la tentative suivante dira
            logger.warning("Entrepôt toujours indisponible : %s", exc)
        if warehouse_is_ready()[0]:
            st.rerun()

    st.fragment(run_every=REESSAI_S)(_reessayer)()
    st.stop()

# ---------------------------------------------------------------------------
# Filtres interactifs
# ---------------------------------------------------------------------------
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
def _noms_de_compagnies() -> dict[str, str]:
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
            options = [*recherche.noms_presents(positions), *_noms_de_compagnies().values()]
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


@st.cache_data(ttl=86400, show_spinner=False)
def aircraft_photo(icao24: str) -> dict | None:
    """Photo de l'appareil, mise en cache 24 h.

    Une photographie ne change pas d'un jour à l'autre : un cache long évite
    de solliciter Planespotters à chaque clic, et garde la fiche instantanée
    quand on revient sur le même appareil.
    """
    photo = fetch_photo(icao24)
    return None if photo is None else photo.__dict__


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


@st.cache_data(ttl=90, show_spinner=False)
def aircraft_history(icao24: str) -> pd.DataFrame:
    """Relevés successifs d'un appareil donné.

    Un appareil n'est pas vu une fois : la médiane est de cinq relevés, et le
    plus suivi en compte quarante-trois. La fiche montrait pourtant un
    instant isolé, alors que la profondeur temporelle est justement ce que ce
    projet accumule. La requête est bornée à l'adresse OACI, donc elle lit
    quelques dizaines de lignes.
    """
    return load(
        """
        select snapshot_at, barometric_altitude_ft, ground_speed_kt, flight_phase
        from marts.fct_aircraft_positions
        where aircraft_icao24 = ?
        order by snapshot_at
        """,
        (icao24,),
    )


def render_history(icao24: str, cle: str = "carte") -> None:
    """Courbe d'altitude de l'appareil, sur toute la fenêtre d'observation."""
    # Une adresse OACI 24 bits est SIX caractères hexadecimaux et rien
    # d'autre. La valeur vient d'une sélection sur la carte, donc de notre
    # propre donnée, mais elle finit dans une requête : on la valide plutôt
    # que de faire confiance a sa provenance.
    if len(icao24) != 6 or any(c not in "0123456789abcdef" for c in icao24.lower()):
        return

    historique = aircraft_history(icao24.lower())
    if len(historique) < 2:
        st.caption(
            "Un seul relevé pour cet appareil : la courbe apparaît dès le "
            "deuxième passage du collecteur."
        )
        return

    courbe = px.line(
        historique,
        x="snapshot_at",
        y="barometric_altitude_ft",
        markers=True,
        labels={"snapshot_at": "", "barometric_altitude_ft": "Altitude (ft)"},
    )
    courbe.update_traces(line={"width": 2.2, "color": TOKENS["accent"]}, marker={"size": 5})
    style_fig(courbe, height=190)
    courbe.update_layout(margin={"l": 8, "r": 8, "t": 6, "b": 4}, showlegend=False)
    graphique(
        courbe,
        "altitude_appareil" if cle == "carte" else f"altitude_appareil_{cle}",
        "Altitude de l'appareil sur ses derniers relevés",
    )
    st.caption(
        f"{len(historique)} relevés de cet appareil depuis le début de la "
        "collecte. Les points ne sont pas une trajectoire : entre deux "
        "relevés, l'appareil a parcouru des centaines de kilomètres dont rien "
        "n'est observé."
    )


#: Vols listes dans la fiche d'un appareil.
ROTATIONS_MAX = 6


@st.cache_data(ttl=90, show_spinner=False)
def vols_de(icao24: str) -> pd.DataFrame:
    """Derniers vols reconstitues d'un appareil (`fct_flights`)."""
    return load(
        """
        select first_seen, callsign, departure_iata, departure_icao, depart_methode,
               arrival_iata, arrival_icao, arrivee_methode,
               duree_estimee_min, duree_observee_min, en_cours
        from marts.fct_flights
        where aircraft_icao24 = ?
          -- Un seul releve "en vol" entre deux releves au sol sur le meme
          -- terrain : le drapeau sol a clignote pendant le roulage.
          and not (statut = 'local' and observations = 1)
        order by first_seen desc
        limit ?
        """,
        (icao24, ROTATIONS_MAX),
    )


def render_rotations(icao24: str) -> None:
    """Les dernieres rotations de l'appareil : d'ou il venait, ou il est alle."""
    if len(icao24) != 6 or any(c not in "0123456789abcdef" for c in icao24.lower()):
        return
    try:
        liste = vols_de(icao24.lower())
    except duckdb.CatalogException:
        # Entrepot anterieur aux vols reconstitues : la fiche s'en passe.
        return
    if liste.empty:
        return

    st.markdown("**Derniers vols**")
    st.markdown(vols.rotations_html(liste, moment_lisible), unsafe_allow_html=True)
    st.caption(
        "Vols reconstitués à partir des relevés. Un code plein a été vu au sol ; un code "
        "estompé est déduit d'une montée, d'une approche ou d'une escale ; « ? » n'a pas "
        "été observé. L'heure est celle du premier relevé en vol."
    )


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


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def itineraire(indicatif: str) -> routes.Itineraire | None:
    """Itineraire publie pour un indicatif, garde six heures : une ligne
    reguliere ne change pas d'un releve a l'autre."""
    return routes.fetch_route(indicatif)


def itineraire_de(avion: dict | None) -> tuple[routes.Itineraire | None, bool]:
    """Itineraire publie de l'appareil, et s'il passe par sa position observee."""
    if not avion or routes.indicatif_valide(avion.get("callsign")) is None:
        return None, False
    trajet = itineraire(routes.indicatif_valide(avion["callsign"]))
    if trajet is None:
        return None, False
    return trajet, routes.est_coherent(trajet, avion["latitude"], avion["longitude"])


#: Un decollage vu a plus de cette distance de tout aeroport commercial
#: (aerodrome prive, base militaire) n'est rattache a aucun.
RAYON_DECOLLAGE_KM = 12.0
#: Au-dela, le depart publie n'est pas celui d'ou l'avion a ete vu decoller.
ECART_DEPART_KM = 40.0
#: Sous cette vitesse, une heure d'arrivee « a vitesse constante » ne veut rien dire.
VITESSE_ESTIMATION_KT = 150


@st.cache_data(ttl=600, show_spinner=False)
def decollage_de(icao24: str) -> dict | None:
    """Le decollage du vol en cours selon adsb.lol, garde dix minutes : la
    trace est comptee dans un quota journalier (voir `traces.Budget`)."""
    trouve = traces.decollage(traces.fetch_trace(icao24))
    return None if trouve is None else dataclasses.asdict(trouve)


def aeroport_proche(lat: float, lon: float, rayon_km: float = RAYON_DECOLLAGE_KM) -> dict | None:
    """L'aeroport commercial le plus proche d'un point, s'il est dans le rayon."""
    aeroports = aeroports_commerciaux()
    if aeroports.empty:
        return None
    distances = habitudes.distances_km(
        pd.Series([lat]).to_numpy(),
        pd.Series([lon]).to_numpy(),
        aeroports["latitude"].to_numpy(),
        aeroports["longitude"].to_numpy(),
    )[0]
    i = int(distances.argmin())
    if not distances[i] <= rayon_km:
        return None
    ligne = aeroports.iloc[i]
    code = ligne["iata_code"] if isinstance(ligne["iata_code"], str) else ligne["icao_code"]
    ville = ligne["municipality"] if isinstance(ligne["municipality"], str) else None
    return {"code": str(code), "ville": ville or str(ligne["airport_label"])}


def _posterieur(decollage: datetime, releve) -> bool:
    """Le décollage est-il postérieur au relevé affiché ?

    La trace est celle de maintenant, la position peut dater d'une heure : un
    avion posé puis reparti entre les deux porterait, sur sa fiche, l'heure de
    décollage du vol SUIVANT. Deux minutes de tolérance, l'écart des horloges.
    """
    if releve is None or pd.isna(releve):
        return False
    instant = pd.Timestamp(releve)
    instant = instant.tz_localize(UTC) if instant.tzinfo is None else instant
    return pd.Timestamp(decollage) > instant + timedelta(minutes=2)


def depart_observe(avion: dict | None) -> dict | None:
    """Le decollage du vol en cours vu par adsb.lol, et son aeroport s'il est reconnu."""
    icao = traces.icao_valide(avion.get("aircraft_icao24")) if avion else None
    if not icao or avion.get("flight_phase") == "sol":
        return None
    trouve = decollage_de(icao)
    if not trouve or _posterieur(trouve["instant"], avion.get("snapshot_at")):
        return None
    vu = trouve["vu"]
    return {
        **trouve,
        "aeroport": aeroport_proche(trouve["latitude"], trouve["longitude"]) if vu else None,
    }


def depart_contredit(trajet, depart: dict | None) -> bool:
    """L'itineraire publie part-il d'ailleurs que de l'endroit du decollage vu ?"""
    if trajet is None or not depart or not depart["vu"]:
        return False
    d = trajet.depart
    ecart = routes.distance_km(depart["latitude"], depart["longitude"], d.latitude, d.longitude)
    return ecart > ECART_DEPART_KM


def vol_de(avion: dict | None):
    """Itineraire publie, s'il est coherent, decollage observe, et si les deux se contredisent."""
    trajet, coherent = itineraire_de(avion)
    depart = depart_observe(avion)
    contredit = depart_contredit(trajet, depart)
    return trajet, coherent and not contredit, depart, contredit


def arrivee_estimee(avion: dict, trajet, coherent: bool) -> datetime | None:
    """Heure d'arrivee si l'avion garde sa vitesse : distance restante / vitesse sol."""
    if trajet is None or not coherent or avion.get("flight_phase") == "sol":
        return None
    vitesse = avion.get("ground_speed_kt")
    instant = avion.get("snapshot_at")
    if (
        not isinstance(vitesse, int | float)
        or not vitesse >= VITESSE_ESTIMATION_KT
        or instant is None
    ):
        return None
    a = trajet.arrivee
    reste = routes.distance_km(
        float(avion["latitude"]), float(avion["longitude"]), a.latitude, a.longitude
    )
    depuis = pd.Timestamp(instant)
    depuis = depuis.tz_localize(UTC) if depuis.tzinfo is None else depuis.tz_convert(UTC)
    arrivee = depuis.to_pydatetime() + timedelta(hours=reste / (vitesse * 1.852))
    # Deja passee : l'avion est sans doute pose, l'estimation n'apprend rien.
    if arrivee < datetime.now(UTC) - timedelta(minutes=15):
        return None
    return arrivee


def _heure(instant: datetime) -> str:
    return f"{instant:%H} h {instant:%M} UTC"


def _ecoule(minutes: float) -> str:
    minutes = max(0, round(minutes))
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def _lieu(aeroport) -> str | None:
    """« Francfort (FRA) » pour un aeroport de `routes` ou de `aeroport_proche`."""
    if aeroport is None:
        return None
    if isinstance(aeroport, dict):
        ville, code = aeroport.get("ville"), aeroport.get("code")
    else:
        ville, code = aeroport.ville or aeroport.nom, aeroport.code
    return f"{ville} ({code})" if ville else code


def lignes_horaires(avion: dict, trajet, coherent: bool, depart: dict | None) -> dict[str, str]:
    """Decollage et arrivee estimee, en phrases courtes ; vide si rien n'est connu."""
    lignes: dict[str, str] = {}
    if depart:
        instant = depart["instant"]
        if depart["vu"]:
            lieu = _lieu(trajet.depart) if trajet is not None and coherent else None
            lieu = lieu or _lieu(depart.get("aeroport"))
            ecoule = (datetime.now(UTC) - instant).total_seconds() / 60
            lignes["Décollage"] = (
                f"{lieu}, " if lieu else ""
            ) + f"{_heure(instant)}, il y a {_ecoule(ecoule)}"
        else:
            lignes["Suivi depuis"] = f"{_heure(instant)} (décollage non capté)"
    arrivee = arrivee_estimee(avion, trajet, coherent)
    if arrivee is not None:
        lieu = _lieu(trajet.arrivee)
        lignes["Arrivée estimée"] = f"{lieu}, vers {_heure(arrivee)}"
    return lignes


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
    accent = _rgb(TOKENS["accent"])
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
                get_fill_color=_rgb(TOKENS["raised"]),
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
                get_color=_rgb(TOKENS["text"]),
                get_size=14,
                font_family=PdkString("Archivo, sans-serif"),
                font_weight=700,
                get_pixel_offset=[0, -16],
                outline_width=3,
                outline_color=_rgb(TOKENS["bg"]),
                font_settings={"sdf": True},
            ),
        ]
    dessus = [
        pdk.Layer(
            "ScatterplotLayer",
            data=[{"position": [lon, lat]}],
            id="avion-choisi",
            get_position="position",
            get_line_color=_rgb(TOKENS["text"]),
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


def _html_itineraire(avion: dict, trajet, coherent: bool) -> str | None:
    """Bandeau depart / arrivee de la fiche, avec l'avancement du vol."""
    if trajet is None:
        return None
    d, a = trajet.depart, trajet.arrivee
    e = html.escape

    def bout(aeroport, cote: str) -> str:
        lieu = aeroport.ville or aeroport.nom
        return (
            f'<div class="bout {cote}"><b>{e(aeroport.code)}</b>'
            f'<span title="{e(aeroport.nom)}">{e(lieu)}</span></div>'
        )

    if not coherent:
        return None
    part = routes.avancement(trajet, avion["latitude"], avion["longitude"])
    pct = round(100 * part)
    return (
        '<div class="itineraire">'
        + bout(d, "depart")
        + f'<div class="trajet" role="img" aria-label="{pct} % du trajet parcouru">'
        f'<span style="width:{pct}%"></span><i style="left:{pct}%"></i></div>'
        + bout(a, "arrivee")
        + "</div>"
    )


def render_aircraft_card(
    aircraft: dict | None,
    trajet=None,
    coherent: bool = False,
    *,
    depart: dict | None = None,
    contredit: bool = False,
    cle: str = "carte",
) -> None:
    """Fiche detaillee de l'appareil choisi (clic sur la carte, recherche, ou globe).

    `cle` distingue la fiche du globe de celle de la carte : les deux peuvent
    etre ouvertes ensemble, et leurs widgets ne doivent pas se confondre.
    Seule la fiche de la carte a son bouton « Fermer » : celle du globe se
    ferme en arretant le suivi, sur le globe.

    Rien ne s'affiche tant qu'aucun appareil n'est choisi : la fiche est un
    approfondissement, pas un element permanent qui occuperait la page.
    `aircraft` est la ligne du DERNIER releve (voir `avion_choisi`) : altitude
    et vitesse suivent le rafraichissement au lieu de rester figees au clic.
    """
    if not aircraft:
        return

    def value(key: str, fallback: str = "-") -> str:
        raw = aircraft.get(key)
        if raw is None or (isinstance(raw, float) and pd.isna(raw)) or raw == "":
            return fallback
        return str(raw)

    def number(key: str, unit: str, decimals: int = 0) -> str:
        raw = aircraft.get(key)
        if raw is None or (isinstance(raw, float) and pd.isna(raw)):
            # Une valeur absente s'affiche comme absente : écrire "0 ft" pour
            # une altitude non transmise inventerait une donnée.
            return "-"
        # Le degré se colle au nombre ; les autres unités s'en séparent.
        espace = "" if unit.startswith("°") else " "
        return f"{float(raw):,.{decimals}f}{espace}{unit}".replace(",", " ")

    def year() -> str:
        raw = aircraft.get("built_year")
        if raw is None or (isinstance(raw, float) and pd.isna(raw)):
            return "-"
        # La jointure avec les positions rend la colonne flottante dès qu'un
        # appareil n'a pas d'année connue : sans conversion, 2011 s'afficherait
        # "2011.0", et un séparateur de milliers en ferait "2 011".
        return str(int(raw))

    icao24 = value("aircraft_icao24", "")
    operator = aircraft.get("operator")
    airline = aircraft.get("airline_name")
    military = looks_military(operator, airline)

    st.divider()
    photo_column, info_column = st.columns([1, 2])

    with photo_column:
        photo = aircraft_photo(icao24) if icao24 else None
        if photo:
            st.image(photo["thumbnail_url"], width="stretch")
            credit = photo.get("photographer") or "photographe inconnu"
            link = photo.get("page_url")
            # Le crédit n'est pas optionnel : les photos ont un auteur.
            st.caption(
                f"Photo : {credit} - [Planespotters]({link})"
                if link
                else f"Photo : {credit} (Planespotters)"
            )
        else:
            st.caption(
                "Aucune photo de cet appareil dans la base Planespotters. "
                "La couverture est bonne pour les avions de ligne, plus rare "
                "pour l'aviation d'affaires et les appareils d'État."
            )

    with info_column:
        # Indicatif et nom d'exploitant viennent des sources externes et sont
        # insérés dans du HTML brut : ils sont échappés, faute de quoi une
        # valeur mal formée - ou malveillante - s'exécuterait dans la page.
        title = html.escape(value("callsign", "(sans indicatif)"))
        subtitle = html.escape(str(airline or operator or "Exploitant inconnu"))
        # Le fragment HTML de la fiche puise dans les mêmes variables CSS que
        # le reste : une valeur écrite en dur ici dériverait au premier
        # ajustement de la palette.
        badge = (
            "<span style='color:var(--warn);border:1px solid var(--warn);"
            "border-radius:var(--r-pill);padding:var(--s-0) var(--s-2);"
            "font-size:var(--t-xs);margin-left:var(--s-2)'>"
            "ÉTAT / MILITAIRE ?</span>"
            if military
            else ""
        )
        st.markdown(
            "<div style='font-family:Archivo,sans-serif;"
            "font-size:var(--t-lg);color:var(--text)'>"
            f"{title}{badge}</div>"
            f"<div style='color:var(--muted);margin-bottom:var(--s-3)'>{subtitle}</div>",
            unsafe_allow_html=True,
        )
        bandeau = _html_itineraire(aircraft, trajet, coherent)
        if bandeau:
            st.markdown(bandeau, unsafe_allow_html=True)
            st.caption(
                f"Itinéraire publié pour l'indicatif {html.escape(trajet.indicatif)} "
                "([adsbdb](https://www.adsbdb.com)), vérifié : il passe par la position "
                "observée. Le signal ADS-B ne transporte ni départ ni destination."
            )
        elif trajet is not None and contredit:
            st.caption(
                f"L'itinéraire publié pour cet indicatif part de {html.escape(trajet.depart.code)}, "
                "mais adsb.lol a vu l'avion décoller ailleurs : indicatif réaffecté ou base "
                "en retard. Il n'est pas affiché."
            )
        elif trajet is not None:
            st.caption(
                f"L'itinéraire publié pour cet indicatif ({html.escape(trajet.depart.code)} "
                f"vers {html.escape(trajet.arrivee.code)}) ne passe pas par la position "
                "observée : indicatif réaffecté ou base en retard. Il n'est pas affiché."
            )
        elif depart and depart["vu"]:
            st.caption(
                "Destination inconnue : le signal ADS-B ne la transporte pas, et aucun "
                "itinéraire n'est publié pour cet indicatif (vol privé, militaire, ou "
                "indicatif non référencé)."
            )
        else:
            st.caption(
                "Départ et destination inconnus : le signal ADS-B ne les transporte pas, "
                "et aucun itinéraire n'est publié pour cet indicatif (vol privé, "
                "militaire, ou indicatif non référencé)."
            )

        horaires = lignes_horaires(aircraft, trajet, coherent, depart)
        if horaires:
            # Sans `unsafe_allow_html` : un nom de ville venu d'une source
            # exterieure s'affiche tel quel, il ne s'execute pas.
            st.markdown("\n".join(f"- **{k}** : {v}" for k, v in horaires.items()))
            sources = []
            if depart:
                sources.append(
                    (
                        "décollage lu dans la trace du jour d'[adsb.lol](https://adsb.lol), "
                        "à la minute près"
                        if depart["vu"]
                        else "première position de ce vol dans la trace du jour "
                        "d'[adsb.lol](https://adsb.lol) : l'avion a décollé hors de portée "
                        "de ses récepteurs"
                    )
                    + " (licence ODbL)"
                )
            if "Arrivée estimée" in horaires:
                sources.append("arrivée estimée si l'avion garde sa vitesse actuelle")
            phrase = " ; ".join(sources)
            st.caption(phrase[0].upper() + phrase[1:] + ".")

        left, middle, right = st.columns(3)
        left.metric("Immatriculation", value("registration"))
        middle.metric("Type", value("aircraft_type"))
        right.metric("Année", year())

        left, middle, right = st.columns(3)
        left.metric("Altitude", number("barometric_altitude_ft", "ft"))
        middle.metric("Vitesse", number("ground_speed_kt", "kt"))
        right.metric("Cap", number("heading_deg", "°"))

        details = {
            # `manufacturer` est absent pour environ quatre appareils sur dix ;
            # le groupe constructeur, lui, est toujours renseigné.
            "Constructeur": value("manufacturer", "") or value("manufacturer_group"),
            "Modèle": value("model"),
            "Exploitant": operator or "-",
            "Pays d'immatriculation": pays.en_francais(value("origin_country")),
            "Phase de vol": phase_label(value("flight_phase")),
            "Adresse OACI 24 bits": icao24 or "-",
        }
        st.markdown("\n".join(f"- **{k}** : {v}" for k, v in details.items() if v not in UNKNOWN))
        if military:
            st.caption(
                "L'étiquette État / militaire est une heuristique fondée sur le "
                "nom de l'exploitant : elle peut se tromper dans les deux sens."
            )

    if icao24:
        render_rotations(icao24)
        render_history(icao24, cle)
    if cle == "carte" and st.button("Fermer la fiche", type="tertiary", key="fiche_fermer"):
        st.session_state["avion_choisi"] = None
        st.rerun(scope="fragment")


#: Ce que chaque code de detresse signifie, et la couleur qui va avec.
EMERGENCY_STYLE = {
    "urgence generale": ("Urgence", TOKENS["err"]),
    "panne radio": ("Panne radio", TOKENS["warn"]),
    "detournement": ("Détournement", TOKENS["blue"]),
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
            colonnes = st.columns(len(EMERGENCY_STYLE))
            for colonne, (code, (libelle, _)) in zip(
                colonnes, EMERGENCY_STYLE.items(), strict=True
            ):
                colonne.metric(libelle, int(compte.get(code, 0)))

            table = detresses.assign(
                Code=detresses["emergency_kind"].map(lambda k: EMERGENCY_STYLE[k][0]),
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
                    TOKENS["err"] if t == "> 5 min" else TOKENS["accent"]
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
                TOKENS["warn"] if a > mediane else TOKENS["ok"]
                for a in extremes.sort_values("age_moyen")["age_moyen"]
            ]
        },
        texttemplate="%{text} appareils",
        textposition="outside",
        textfont={"color": TOKENS["muted"], "size": 10},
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


# ---------------------------------------------------------------------------
# Rendu
# ---------------------------------------------------------------------------
def status_chip(level: str, text: str) -> None:
    st.markdown(
        f'<div class="hud-status {level}"><span class="dot"></span>{text}</div>',
        unsafe_allow_html=True,
    )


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
            color_discrete_map={"tous appareils": TOKENS["accent"], "au sol": TOKENS["dim"]},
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


#: Les deux sources de la carte. Le reste de la page lit toujours l'entrepot.
SOURCES_CARTE = {"direct": "En direct", "stocke": "Dernier relevé stocké"}


#: Attente maximale du direct par la page. Au-dela, la carte montre le dernier
#: releve stocke ; la lecture continue en tache de fond et servira au suivant.
ATTENTE_DIRECT_S = 4.0


@st.cache_resource(show_spinner=False)
def _lecteur_direct() -> live.LecteurDirect:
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
    import time

    tranche = int(time.time() // live.intervalle_s(SETTINGS))
    direct = _lecteur_direct().obtenir(tranche, attente_s=ATTENTE_DIRECT_S)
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


def choix_obligatoire(libelle: str, options: dict[str, str], key: str, **reglages) -> str:
    """Un choix segmenté dont une option reste toujours active.

    Recliquer l'option active la désélectionnait : plus rien n'était allumé,
    alors que la page continuait d'afficher la première. Le clic est annulé.
    """
    valeurs = list(options)
    memoire = f"_{key}_choisi"

    def garder() -> None:
        if st.session_state.get(key) is None:
            st.session_state[key] = st.session_state.get(memoire, valeurs[0])

    if st.session_state.get(key) not in valeurs:
        st.session_state[key] = valeurs[0]
    choix = st.segmented_control(
        libelle, options=valeurs, format_func=options.get, key=key, on_change=garder, **reglages
    )
    choix = choix if choix in valeurs else valeurs[0]
    st.session_state[memoire] = choix
    return choix


def render_radar() -> None:
    """Carte du trafic (en direct ou dernier relevé), fiche appareil, phases."""
    source = choix_obligatoire(
        "Source de la carte",
        SOURCES_CARTE,
        key="source_carte",
        label_visibility="collapsed",
    )

    direct_info: live.Direct | None = None
    latest_all = None
    if source == "direct":
        latest_all, direct_info = positions_en_direct()
        if latest_all is None:
            st.caption(
                f"Direct indisponible ({direct_info.erreur}) : la carte montre le "
                "dernier relevé stocké."
            )
    st.subheader("Trafic en direct" if latest_all is not None else "Dernier relevé")

    # Jointure avec la dimension aéronef : elle apporte le constructeur et la
    # compagnie, qui servent de dimensions de filtrage sur la carte.
    # Les positions perimees sont ECARTEES de la carte. OpenSky conserve le
    # dernier point connu d'un appareil sorti de couverture : dessiner sur une
    # carte du trafic courant un point vieux de plusieurs heures, c'est
    # affirmer une presence qui n'a pas ete observée. Le compte des positions
    # ecartees est affiche sous la carte plutôt que passe sous silence.
    if latest_all is not None:
        ecartees = direct_info.ecartees
    else:
        latest_all = load(
            """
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
        )
        ecartees = load(
            """
            select count(*) as n
            from marts.fct_aircraft_positions
            where snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
              and is_position_stale
            """
        ).iloc[0]["n"]
    latest_all = latest_all.assign(
        compagnie_du_vol=recherche.compagnies_du_vol(latest_all["callsign"], _noms_de_compagnies())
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
            # Chaque appareil est dessine comme une silhouette d'avion orientée
            # selon son cap réel : l'image donne alors les flux (couloirs
            # transatlantiques, approches d'aéroport) qu'un simple point ne
            # montre pas. La couleur reste la phase de vol.
            #
            # deck.gl dessine sur GPU : les 8 000 aéronefs d'un relevé mondial
            # passent sans peine, là où Plotly (rendu SVG) imposait un
            # échantillonnage. On affiche donc la totalité du relevé.
            # Le calque ne transporte QUE le strict nécessaire au rendu et à
            # l'infobulle. Tout le reste - immatriculation, modèle, année... -
            # est relu côté serveur dans `latest` au moment du clic : inutile
            # d'expédier au navigateur, treize mille fois, des informations
            # dont une seule ligne servira.
            plotted = pd.DataFrame(
                {
                    "longitude": latest["longitude"],
                    "latitude": latest["latitude"],
                    "angle": -latest["heading_deg"].fillna(0),
                    "colour": [PHASE_RGB.get(p, (150, 160, 180)) for p in latest["flight_phase"]],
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
                plotted[column] = (
                    plotted[column].astype(object).where(plotted[column].notna(), None)
                )

            # Cadrage automatique sur la donnée réelle plutôt qu'un zoom fixe :
            # la même page reste lisible que la zone soit la France ou le monde.
            #
            # Le plancher de zoom dépend de la largeur disponible. Une tuile
            # deck.gl fait 512 pixels : au zoom 1 le globe en occupe 1 024, ce
            # qui tient sur un écran de bureau mais déborde très largement des
            # 343 pixels d'un téléphone - on n'y voyait que les Amériques,
            # l'Europe, pourtant la zone la plus dense, restait hors champ.
            handheld = is_handheld()
            lat_span = plotted["latitude"].max() - plotted["latitude"].min()
            lon_span = plotted["longitude"].max() - plotted["longitude"].min()
            span = max(lat_span, lon_span / 1.8, 1.0)
            zoom_floor = -0.6 if handheld else 1.0
            zoom = max(zoom_floor, min(6.5, 7.2 - math.log2(span)))
            map_height = 400 if handheld else 560

            # Attention : pydeck transforme toute CHAÎNE de caractères en
            # accesseur de colonne. Passer `size_units="pixels"` produisait
            # `sizeUnits: @@=pixels`, soit "lis la colonne pixels" - colonne
            # inexistante, d'où un dimensionnement aberrant. Les unités en
            # pixels étant déjà le défaut de deck.gl, on ne les précise pas ;
            # seules des valeurs NUMÉRIQUES sont passées ici.
            # L'appareil choisi et son itineraire sont connus AVANT de
            # construire la carte : l'itineraire s'y dessine.
            cle_carte = f"carte_{selection_scope(latest)}"
            avion = avion_choisi(cle_carte, latest)
            trajet, coherent, depart, contredit = vol_de(avion)
            dessous, dessus = calques_selection(avion, trajet, coherent)

            layer = pdk.Layer(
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
            # `on_select` rend le calque cliquable : contrairement aux
            # camemberts Plotly, deck.gl expose bien l'objet sélectionné.
            deck = pdk.Deck(
                layers=[*fond_de_carte(), *dessous, layer, *dessus],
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
                tooltip={
                    "html": (
                        "<b>{callsign}</b><br/>{origin_country}"
                        "<br/>{altitude_txt}, {vitesse_txt}"
                        "<br/><span style='opacity:.7'>{flight_phase}</span>"
                    ),
                    "style": {
                        "backgroundColor": TOKENS["raised"],
                        "color": TOKENS["text"],
                        "fontFamily": "Archivo, sans-serif",
                        "fontSize": "13px",
                        "border": f"1px solid {TOKENS['text']}",
                        "borderRadius": "3px",
                    },
                },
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
                height=map_height,
                on_select="rerun",
                selection_mode="single-object",
                key=cle_carte,
            )
            if direct_info is not None and direct_info.positions is not None:
                compte = (
                    f"{len(plotted):,}".replace(",", " ")
                    + " aéronefs en ce moment, lus chez OpenSky à "
                    f"{direct_info.lu_le:%H h %M} UTC, mis à jour toutes les "
                    f"{-(-live.intervalle_s(SETTINGS) // 60)} minutes environ. "
                )
            else:
                compte = f"{len(plotted):,} aéronefs du dernier relevé. ".replace(",", " ")
            if ecartees:
                compte += (
                    f"{int(ecartees)} position(s) écartée(s), transmises il y a "
                    "plus de cinq minutes. "
                )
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
            render_aircraft_card(avion, trajet, coherent, depart=depart, contredit=contredit)

    with phase_column:
        if not latest.empty:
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
                color_discrete_map=PHASE_COLOURS,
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

    en_direct = direct_info is not None and direct_info.positions is not None
    section("Comparé à d'habitude", render_habitudes, latest_all, en_direct)


JOURS_SEMAINE = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

#: Au-delà, les candidats au déroutement ne sont pas tous recoupés avec leur
#: itinéraire publié : un appel par candidat, à une source gratuite.
DEROUTEMENTS_RECOUPES_MAX = 12


@st.cache_data(ttl=86400, show_spinner=False)
def aeroports_commerciaux() -> pd.DataFrame:
    """Grands et moyens aéroports : ceux vers lesquels un vol de ligne peut dégager."""
    return load(
        """
        select airport_id, icao_code, iata_code, airport_label, municipality,
               latitude, longitude
        from marts.dim_airport
        where airport_type in ('large_airport', 'medium_airport')
          and latitude is not null and longitude is not null
        """
    )


def _nombre(n: float) -> str:
    return f"{n:,.0f}".replace(",", " ")


def _pourcentage(x: float) -> str:
    # Espaces insecables : "− 22 %" ne doit jamais se couper en fin de ligne.
    return f"{x:+.0%}".replace("+", "+ ").replace("-", "− ").replace("%", " %")


def _barre_plage(comparaison) -> str:
    """Jauge horizontale : la plage habituelle, la normale, et la mesure."""
    bas = min(comparaison.bas, comparaison.mesure) * 0.92
    haut = max(comparaison.haut, comparaison.mesure) * 1.04
    etendue = max(haut - bas, 1.0)

    def x(v: float) -> float:
        return round(100 * (v - bas) / etendue, 2)

    return (
        '<div class="jauge" role="img" aria-label="Mesure comparée à la plage habituelle">'
        f'<span class="plage" style="left:{x(comparaison.bas)}%;'
        f'width:{x(comparaison.haut) - x(comparaison.bas)}%"></span>'
        f'<span class="normale" style="left:{x(comparaison.normale)}%"></span>'
        f'<span class="mesure" style="left:{x(comparaison.mesure)}%"></span>'
        "</div>"
    )


def render_habitudes(positions: pd.DataFrame, en_direct: bool) -> None:
    """Le relevé affiché comparé à ses habitudes : volume, aéroports, déroutements.

    Le nombre d'avions en vol ne dit rien seul : il faut le comparer au même
    jour de semaine, à la même heure (`fct_normale_horaire`). Et un vol de
    ligne en approche d'un aéroport qui n'est pas sa destination habituelle
    (`fct_destinations_habituelles`), confirmé par son itinéraire publié,
    est probablement dérouté.
    """
    import duckdb

    if positions is None or positions.empty:
        return
    instant = pd.Timestamp(positions["snapshot_at"].iloc[0])
    instant = instant.tz_localize("UTC") if instant.tzinfo is None else instant.tz_convert("UTC")
    jour, heure = instant.isoweekday(), instant.hour
    try:
        normales = load(
            "select * from marts.fct_normale_horaire where jour_semaine = ? and heure_utc = ?",
            (jour, heure),
        )
    except duckdb.CatalogException:
        st.caption(
            "La comparaison aux habitudes apparaîtra après la prochaine construction de l'entrepôt."
        )
        return

    st.divider()
    st.subheader("Comparé à d'habitude")
    quand = "maintenant" if en_direct else "au dernier relevé"
    moment = f"un {JOURS_SEMAINE[jour - 1]} à {heure} h UTC"

    comparaison = habitudes.comparer_monde(positions, normales)
    if comparaison is not None and comparaison.ecart is not None:
        verdict = {
            "au-dessus": "au-dessus de la plage habituelle",
            "en dessous": "en dessous de la plage habituelle",
            "dans la plage": "dans la plage habituelle",
        }[comparaison.verdict]
        st.markdown(
            f'<p class="habitude-phrase"><b>{_nombre(comparaison.mesure)}</b> avions en vol '
            f"{quand}. {moment[0].upper() + moment[1:]}, il y en a d'habitude "
            f"<b>{_nombre(comparaison.normale)}</b> ({_pourcentage(comparaison.ecart)}) : "
            f"{verdict}, qui va de {_nombre(comparaison.bas)} à {_nombre(comparaison.haut)}."
            "</p>" + _barre_plage(comparaison),
            unsafe_allow_html=True,
        )
        st.caption(
            f"Normale : médiane des {comparaison.releves} relevés de {moment} sur les huit "
            "dernières semaines ; plage : du 10e au 90e centile. Une heure de semaine "
            "comparée à elle-même, car le trafic suit le jour et la nuit des continents."
        )

    gauche, droite = st.columns(2, gap="large")
    with gauche:
        st.markdown("**Aéroports hors de leurs habitudes**")
        inhabituels = habitudes.aeroports_inhabituels(positions, normales).head(6)
        if inhabituels.empty:
            st.caption(f"Aucun aéroport actif ne sort nettement de sa plage {quand}.")
        else:
            lignes = []
            for _, a in inhabituels.iterrows():
                code = html.escape(str(a["airport_iata_code"] or a["airport_icao_code"]))
                ville = html.escape(str(a["airport_municipality"] or a["airport_label"] or ""))
                sens = "plus" if a["ecart"] > 0 else "moins"
                lignes.append(
                    f'<li><b>{code}</b> <span class="lieu">{ville}</span> : '
                    f"{_nombre(a['mesure'])} appareil{'s' if a['mesure'] > 1 else ''}, "
                    f"d'habitude {_nombre(a['normale'])} "
                    f'<span class="{sens}">({_pourcentage(a["ecart"])})</span></li>'
                )
            st.markdown(
                f'<ul class="habitude-liste">{"".join(lignes)}</ul>', unsafe_allow_html=True
            )
            st.caption(
                "Appareils au sol ou en approche dans un rayon de 8 km. Une heure isolée est "
                "bruitée : ne sont listés que les écarts de 40 % au moins, hors de la plage "
                "habituelle, sur une normale d'au moins cinq appareils."
            )

    with droite:
        st.markdown("**Déroutements probables**")
        render_deroutements(positions, quand)


def render_deroutements(positions: pd.DataFrame, quand: str) -> None:
    aeroports = aeroports_commerciaux()
    candidats = habitudes.candidats_deroutement(positions, aeroports)
    indicatifs = candidats["callsign"].str.strip().dropna().unique().tolist()
    destinations = (
        load(
            """
            select * from marts.fct_destinations_habituelles
            where callsign in (select unnest(?::varchar[]))
            """,
            (indicatifs,),
        )
        if indicatifs
        else pd.DataFrame()
    )
    ecarts = habitudes.deroutements_probables(candidats, destinations)
    par_id = aeroports.set_index("airport_id")

    confirmes = []
    for _, d in ecarts.head(DEROUTEMENTS_RECOUPES_MAX).iterrows():
        approche = par_id.loc[d["airport_id"]]
        trajet = itineraire(d["callsign"])
        if habitudes.confirme(d, trajet, approche):
            confirmes.append((d, approche, trajet))

    if not confirmes:
        st.caption(
            f"Aucun {quand}. {len(candidats)} vols en approche finale ont été comparés à "
            f"leurs destinations habituelles ; {len(ecarts)} écart(s), aucun confirmé par "
            "l'itinéraire publié. Un déroutement est rare : quelques-uns par jour dans le monde."
        )
    for d, approche, trajet in confirmes:
        code = html.escape(str(approche["iata_code"] or approche["icao_code"]))
        ville = html.escape(str(approche["municipality"] or approche["airport_label"]))
        st.markdown(
            f"<p class='deroute'><b>{html.escape(d['callsign'])}</b> en approche de "
            f"<b>{code}</b> ({ville}), au lieu de {html.escape(trajet.arrivee.code)} "
            f"({html.escape(trajet.arrivee.ville or trajet.arrivee.nom)}), à "
            f"{_nombre(d['eloignement_km'])} km. Vu {d['jours']} jours sur "
            f"{d['jours_indicatif']} en approche de sa destination habituelle.</p>",
            unsafe_allow_html=True,
        )
        st.button(
            "Voir sur la carte",
            key=f"deroute_{d['aircraft_icao24']}",
            type="tertiary",
            on_click=lambda icao=d["aircraft_icao24"]: st.session_state.update(avion_choisi=icao),
        )
    st.caption(
        "Deux sources doivent s'accorder : l'historique (où cet indicatif atterrit "
        "d'habitude) et l'itinéraire publié. L'aéroport approché doit aussi se trouver sur "
        "le chemin. Une approche n'est pas un atterrissage : l'avion peut remettre les gaz."
    )


#: Heures observees tracees avant la prevision : deux jours situent la courbe.
PREVISION_CONTEXTE_H = 48


def _pourcent(valeur: float) -> str:
    return f"{_decimal(100 * valeur)} %"


def render_prevision() -> None:
    """Les 24 prochaines heures du trafic mondial, et ce que vaut la prevision.

    Rien n'est calcule ici : la collecte prevoit, archive, et l'entrepot de
    service porte la derniere prevision, son backtest, les previsions passees
    et la serie observee (voir src/skytrace/prevision.py). La page ne fait
    que confronter les unes a l'autre.
    """
    st.subheader("Les 24 prochaines heures")
    try:
        derniere = load("select document from prevision.derniere")
    except duckdb.CatalogException:
        derniere = pd.DataFrame()
    if derniere.empty:
        st.caption(
            "La collecte prévoit le trafic à chaque passage ; la première prévision "
            "apparaîtra ici après la prochaine publication de l'entrepôt."
        )
        return

    doc = json.loads(derniere["document"].iloc[0])
    points = pd.DataFrame(doc["points"])
    points["heure"] = pd.to_datetime(points["heure"], utc=True)
    origine = pd.Timestamp(doc["origine"])
    modeles = doc["evaluation"]["modeles"]
    retenu = doc["modele"]
    observe = load(
        "select heure, en_vol from prevision.observe where heure > ? order by heure",
        (origine - pd.Timedelta(hours=PREVISION_CONTEXTE_H),),
    )

    a, b, c = st.columns(3)
    dernier_point = points.iloc[-1]
    a.metric(
        f"Dans {int(dernier_point['horizon'])} h, à {dernier_point['heure']:%H} h UTC",
        f"{dernier_point['prevision']:,.0f}".replace(",", "\u00a0") + " avions",
    )
    a.caption(
        f"plage habituelle {dernier_point['bas']:,.0f} à {dernier_point['haut']:,.0f}".replace(
            ",", "\u00a0"
        )
    )
    # Le pic, sauf s'il tombe a la derniere heure : il repeterait la carte
    # voisine. Le creux de la nuit dit alors davantage.
    pic = points.loc[points["prevision"].idxmax()]
    titre_extreme = "Pic attendu"
    if int(pic["horizon"]) == len(points):
        pic, titre_extreme = points.loc[points["prevision"].idxmin()], "Creux attendu"
    b.metric(titre_extreme, f"{pic['prevision']:,.0f}".replace(",", " "))
    b.caption(f"vers {pic['heure']:%H} h UTC, le {pic['heure']:%d/%m}")
    c.metric(
        "Erreur en backtest",
        _pourcent(modeles[retenu]["erreur_moyenne"]),
        help="Erreur relative moyenne sur les quatre dernières semaines, chacune prédite "
        "sans rien voir d'elle-même.",
    )
    c.caption(f"modèle retenu : {LIBELLES_PREVISION.get(retenu, retenu)}")

    fig = go.Figure()
    fig.add_scatter(
        x=pd.concat([points["heure"], points["heure"][::-1]]),
        y=pd.concat([points["haut"], points["bas"][::-1]]),
        fill="toself",
        # Le bleu du modele, attenue : la plage appartient a la prevision.
        fillcolor="rgba(120,170,230,0.16)" if NUIT else "rgba(28,90,156,0.14)",
        line={"width": 0},
        hoverinfo="skip",
        name="plage habituelle (80 %)",
    )
    fig.add_scatter(
        x=points["heure"],
        y=points["normale"],
        name="normale des 4 semaines",
        line={"color": TOKENS["dim"], "width": 1.3, "dash": "dot"},
        hovertemplate="%{y:,.0f}<extra>normale</extra>",
    )
    fig.add_scatter(
        x=observe["heure"],
        y=observe["en_vol"],
        name="observé",
        line={"color": TOKENS["text"], "width": 1.8},
        hovertemplate="%{y:,.0f}<extra>observé</extra>",
    )
    fig.add_scatter(
        x=points["heure"],
        y=points["prevision"],
        name="prévision",
        line={"color": TOKENS["blue"], "width": 2.2},
        hovertemplate="%{y:,.0f}<extra>prévision</extra>",
    )
    style_fig(fig, height=320)
    fig.update_layout(
        legend={"orientation": "h", "y": 1.14, "x": 0},
        yaxis_title="avions en vol",
        hovermode="x unified",
        separators=", ",
    )
    graphique(fig, "prevision_24h", "Trafic mondial : observé, puis prévu pour 24 heures")

    # Le bilan du backtest, modele par modele et semaine par semaine : le
    # boosting n'est publie que s'il bat la reference naive, et la page le
    # montre meme quand il perd une semaine.
    semaines = [f"sem. du {pd.Timestamp(p['debut']):%d/%m}" for p in doc["evaluation"]["plis"]]
    bilan = pd.DataFrame(
        [
            {
                "Modèle": LIBELLES_PREVISION.get(nom, nom),
                "Erreur moyenne": _pourcent(m["erreur_moyenne"]),
                **{s: _pourcent(v) for s, v in zip(semaines, m["erreur_par_pli"], strict=False)},
                "Publié": "oui" if nom == retenu else "",
            }
            for nom, m in sorted(modeles.items(), key=lambda kv: kv[1]["erreur_moyenne"])
        ]
    )
    st.dataframe(bilan, hide_index=True, width="stretch")

    reel = load(
        """
        select
            count(*) as heures,
            avg(abs(p.prevision - o.en_vol) / o.en_vol) as erreur,
            avg(case when o.en_vol between p.bas and p.haut then 1.0 else 0.0 end) as dans_plage,
            min(p.emise_le) as depuis
        from prevision.points as p
        join prevision.observe as o on o.heure = p.heure
        where o.en_vol > 0
        """
    )
    texte = (
        "Prévision émise à chaque collecte, à partir de la dernière heure observée "
        f"({origine:%d/%m à %H} h UTC). Erreur relative : écart entre prévu et observé, "
        "rapporté à l'observé. La plage est celle des erreurs du backtest à la même échéance."
    )
    if len(reel) and reel["heures"].iloc[0] >= 24:
        r = reel.iloc[0]
        texte += (
            f" Depuis le {pd.Timestamp(r['depuis']):%d/%m}, les prévisions publiées ont fait "
            f"**{_pourcent(r['erreur'])}** d'erreur en moyenne sur {int(r['heures'])} "
            f"heures-échéances, et l'observé est tombé dans la plage annoncée "
            f"**{_pourcent(r['dans_plage'])}** du temps (80 % attendus)."
        )
    st.caption(texte)


LIBELLES_PREVISION = {
    "veille": "même heure la veille",
    "saisonniere": "normale des 4 semaines",
    "boosting": "gradient boosting",
}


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
            line={"color": TOKENS["accent"], "width": 2.2},
            fillcolor=TOKENS["accent_soft"],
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
                    TOKENS["text"] if c == selected_country else TOKENS["accent"]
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
            f"<td class='nombre'>{_nombre(liaison['vols'])} vols</td>"
            f"<td class='nombre'>{html.escape(duree)}</td></tr>"
        )
    st.markdown(f"<table class='liaisons'>{''.join(lignes)}</table>", unsafe_allow_html=True)

    total, complets = int(bilan["vols"].iloc[0]), int(bilan["complets"].iloc[0])
    st.caption(
        f"{_nombre(total)} vols reconstitués sur les {LIAISONS_JOURS} derniers jours, dont "
        f"{_nombre(complets)} ({round(100 * complets / total) if total else 0} %) avec départ "
        "et arrivée identifiés. Un relevé toutes les demi-heures environ ne surprend pas "
        "chaque avion près d'un aéroport : ce classement compte les vols *observés* de bout "
        "en bout, et favorise les régions bien couvertes (Australie, Amérique du Nord, "
        "Europe). La durée est la médiane, du milieu de la fourchette de décollage au "
        "milieu de celle d'atterrissage."
    )


#: Editions proposees dans le selecteur : deux mois d'archive.
JOURNAL_ARCHIVE_MAX = 60


def render_journal() -> None:
    """Le Journal du ciel : une edition par journee, redigee par la collecte.

    Rien n'est redige ici : la page ne fait que lire `journal.editions`,
    copiee dans l'entrepot de service a chaque publication. Aucune visite
    ne declenche d'appel au modele.
    """
    try:
        editions = load(
            "select jour, edition from journal.editions order by jour desc limit ?",
            (JOURNAL_ARCHIVE_MAX,),
        )
    except duckdb.CatalogException:
        editions = pd.DataFrame()
    if editions.empty:
        st.markdown(
            "<p class='brief-lede'>Le premier numéro paraîtra le lendemain de la première "
            "journée refermée après la mise en service : la collecte le rédige une fois par "
            "jour, puis il s'ajoute à l'archive.</p>",
            unsafe_allow_html=True,
        )
        return

    jours = [pd.Timestamp(j).date() for j in editions["jour"]]
    rang = st.selectbox(
        "Édition",
        options=range(len(jours)),
        format_func=lambda i: edition.jour_lisible(jours[i]).capitalize(),
        key="journal_edition",
        help="Une édition par journée UTC, la plus récente en premier.",
    )
    st.markdown(
        edition.edition_html(json.loads(editions["edition"].iloc[rang])),
        unsafe_allow_html=True,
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
                        TOKENS["accent"]
                        if recherche.correspond(a, selected_airline)
                        else TOKENS["blue"]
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
                color_discrete_sequence=[TOKENS["accent"]],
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
                marker={"color": TOKENS["blue"], "opacity": 0.9},
                textposition="outside",
                textfont={"color": TOKENS["muted"], "family": "Archivo, sans-serif"},
                cliponaxis=False,
            )
            style_fig(model_chart, height=480)
            model_chart.update_layout(
                title={"text": "Modèles d'avions les plus vus", "y": 0.97},
                margin={"l": 8, "r": 44, "t": 48, "b": 6},
            )
            graphique(model_chart, "modeles", "Modèles d'avions les plus vus")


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
        line={"color": TOKENS["accent"], "width": 2.4},
        fillcolor=TOKENS["accent_soft"],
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


#: Fenetre de la page de sante : deux semaines montrent une tendance sans
#: noyer les incidents d'hier.
SANTE_JOURS = 14
INCIDENTS_MAX = 8


def _dollars(valeur: float) -> str:
    """Un petit montant lisible : trois decimales sous le dollar, deux au-dela."""
    return f"{valeur:.{3 if valeur < 1 else 2}f} $".replace(".", ",")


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
            f"{int(t['modeles_ok'])} modèles construits en {_decimal(t['dbt_duree_s'] / 60)} min"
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
        f"{_decimal(duree / 60)} min" if pd.notna(duree) else "n. d.",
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
        "réussi": TOKENS["ok"],
        "réussi, avec avertissements": TOKENS["warn"],
        "échec": TOKENS["err"],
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
        courbe.update_traces(line={"color": TOKENS["accent"], "width": 2})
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
            f"{_dollars(cout)} au total. "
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
            f"({_dollars(v['cout_usd'])})"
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
            "color": [TOKENS["ok"]] + [TOKENS["accent"]] * (len(etiquettes) - 1),
            "opacity": 0.9,
        },
        textposition="outside",
        textfont={"color": TOKENS["muted"], "size": 10},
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
    barres.update_traces(marker={"color": TOKENS["accent"], "opacity": 0.9})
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


ARCHITECTURE = """
Le tableau de bord ne lit que la couche **marts** d'un entrepôt DuckDB. Il
n'ouvre jamais un fichier brut et ne recalcule jamais une agrégation : si une
définition métier change, elle est corrigée dans un modèle dbt, testée et
versionnée, pas dans une page.

```
OpenSky      ---.                bronze         silver             gold
OurAirports  ---|  ingestion --> Parquet --> staging --> intermediate --> marts --> ici
Open-Météo   ---|  (Python)      sur R2      (vues)        (vues)       (tables)
OpenFlights  ---'
```

- **Ingestion** en Python, un instantané par exécution, écrit en Parquet sur
  un stockage objet compatible S3. Le lac est immuable : on peut rejouer
  n'importe quelle transformation sans rappeler les sources.
- **Transformation** avec dbt. Les couches intermédiaires sont des vues, qui
  ne coûtent rien en stockage ; seules les tables de faits et de dimensions
  sont matérialisées, car le tableau de bord les lit en boucle.
- **La table de faits est incrémentale**, en `delete+insert` sur la clé
  (appareil, instant) : rejouer un relevé remplace ses lignes au lieu de les
  dupliquer, donc chaque exécution est idempotente.
- **Orchestration** par Dagster en local, par GitHub Actions en production.
  Le graphe de lignée va du fichier Parquet jusqu'aux marts.
"""

CONTROLES = """
- unicité et non-nullité des clés à chaque couche ;
- plages de plausibilité physique (altitude, vitesse, coordonnées), en
  avertissement et non en erreur : une valeur aberrante de capteur est un
  fait, pas un bogue du pipeline ;
- intégrité référentielle entre les faits et les dimensions ;
- fraîcheur des sources, qui alerte si l'ingestion s'est arrêtée.

Un test dur en échec fait passer le workflow au rouge et interrompt la
publication : la donnée fausse ne remplace pas la donnée juste.
"""

LIMITES = """
- **Ce n'est pas du temps réel.** Le pipeline est en lots : la série ne se
  rafraîchit pas, elle s'accumule. Chaque point est une exécution.
- **Ce ne sont pas des trajectoires.** Entre deux relevés, un appareil
  parcourt des centaines de kilomètres dont rien n'est observé.
- **Ce n'est pas un recensement.** La couverture ADS-B est très inégale, et
  les volumes ne se comparent pas d'une région à l'autre.

Chacune de ces limites est mesurée ailleurs dans cet onglet plutôt
qu'affirmée.
"""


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
        barres.update_traces(marker={"color": TOKENS["warn"], "opacity": 0.9})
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


def render_departs(en_vol: int, aeroports: int) -> None:
    """Le tableau des departs, puis le bandeau d'embarquement qui le relaie."""
    sobre = gourmande = None
    indice = charger_indice_carbone()
    extremes = extremes_carbone(indice) if indice is not None else None
    if extremes is not None:
        ici = extremes[1]
        sobre, gourmande = str(ici.iloc[0]["airline_name"]), str(ici.iloc[-1]["airline_name"])
    textes = hall.apercus(en_vol, aeroports, sobre, gourmande)
    st.markdown(hall.tableau_departs(textes), unsafe_allow_html=True)
    st.markdown(hall.bandeau(), unsafe_allow_html=True)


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
                    TOKENS["ok"] if v < 100 else TOKENS["warn"]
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
    barres.add_vline(x=100, line_width=1, line_color=TOKENS["line_strong"])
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
            color_discrete_sequence=[TOKENS["blue"]],
            labels={
                "part_nouvelle_generation": "Part des sièges-km en avions de nouvelle génération",
                "indice_efficacite": "Indice",
                "vols": "Vols",
            },
        )
        nuage.add_hline(y=100, line_width=1, line_color=TOKENS["line_strong"])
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


def render_method() -> None:
    """Ce qu'il y a sous le tableau de bord.

    Un tableau de bord montre des resultats ; il ne montre pas comment ils
    sont produits. Pour un projet dont l'objet EST la chaîne de données,
    c'est l'essentiel qui manque.
    """
    st.subheader("Comment c'est construit")
    st.markdown(ARCHITECTURE)

    gauche, droite = st.columns(2)
    with gauche:
        st.markdown("**Ce qui est vérifié à chaque exécution**")
        st.markdown(CONTROLES)
    with droite:
        st.markdown("**Ce que ce tableau de bord ne prétend pas être**")
        st.markdown(LIMITES)


def render() -> None:
    """Corps du tableau de bord.

    Isolé dans un fragment (voir `page_radar`) : changer un filtre ne rejoue
    que cette fonction, sans recalculer l'en-tête.

    Il ne se rejoue PLUS tout seul. Il était relancé chaque minute
    (`run_every`) alors que l'entrepôt ne change qu'une fois par heure :
    chaque relance grisait la page plusieurs secondes pour redessiner les
    mêmes chiffres. C'est `veiller_les_donnees` qui guette désormais un
    nouvel entrepôt, et relance la page entière quand il y en a un.
    """
    # Deuxième filet. Si la reconstruction a échoué, l'entrepôt peut être à
    # moitié à jour : les colonnes lues par le code n'existent pas encore, et
    # la requête lèverait une BinderException brute au visiteur. Un message
    # qui dit ce qui se passe vaut mieux qu'une trace d'exception.
    manquantes = schema_drift()
    if manquantes:
        st.warning(
            "L'entrepôt est en retard sur le code : "
            f"{', '.join(manquantes)} manque(nt). Une reconstruction complète "
            "est nécessaire ; elle se déclenche au prochain cycle."
        )
        st.session_state["version_affichee"] = None
        return

    # Version affichée, notée AVANT de lire l'entrepôt : si un nouveau arrive
    # pendant le rendu, la veille verra la différence et relancera la page.
    # En cas d'échec, elle est effacée pour que la veille retente à la minute.
    st.session_state["version_affichee"] = version_des_donnees()
    try:
        _render_body()
    except duckdb.IOException:
        st.session_state["version_affichee"] = None
        st.info("Mise à jour de l'entrepôt en cours, affichage dans un instant.")
    except duckdb.BinderException as exc:
        st.session_state["version_affichee"] = None
        # Colonne absente malgré la vérification : le schéma a bougé entre les
        # deux. On le dit, on ne montre pas la trace.
        logger.warning("Schéma inattendu dans l'entrepôt : %s", exc)
        st.warning("Les données sont en cours de mise à niveau, affichage dans quelques minutes.")


def _ciel_etat(cle: str):
    """Une valeur d'etat du globe, telle que le navigateur l'a posee."""
    etat = st.session_state.get("ciel")
    try:
        return etat.get(cle) if etat is not None else None
    except (AttributeError, KeyError, TypeError):
        return None


def _ciel_demande_temps() -> None:
    # Seul `True` compte : le navigateur n'impose rien d'autre que d'ajouter
    # le timelapse a la page de CETTE session.
    if _ciel_etat("temps") is True:
        st.session_state["ciel_temps"] = True


def _ciel_demande_suivi() -> None:
    # Valide ici, avant toute requete : six chiffres hexadecimaux ou rien.
    st.session_state["ciel_suivi"] = ciel.icao_valide(_ciel_etat("suivi"))


def _ciel_efface_surligne() -> None:
    if _ciel_etat("surligne_efface") is not None:
        st.session_state.pop("ciel_surligne", None)


def _couche(requete: str, mise_en_forme):
    """Une couche du globe, ou None : une couche absente n'emporte pas le globe."""
    try:
        return mise_en_forme(load(requete))
    except Exception:  # noqa: BLE001 - une couche est un ajout
        logger.exception("Couche du globe indisponible")
        return None


#: L'avion suivi sur le globe, a son dernier releve (un parametre : l'icao24).
#: Memes colonnes que la carte : la fiche complete est la meme fonction.
REQUETE_AVION = """
select
    p.latitude, p.longitude, p.callsign, p.origin_country, p.heading_deg,
    p.barometric_altitude_ft, p.ground_speed_kt, p.flight_phase,
    p.aircraft_icao24, p.snapshot_at, p.emergency_kind,
    coalesce(a.manufacturer_group, 'Inconnu') as manufacturer_group,
    a.airline_name, a.registration, a.aircraft_type, a.manufacturer,
    a.model, a.operator, a.built_year, a.airline_country, a.airline_source
from marts.fct_aircraft_positions p
left join marts.dim_aircraft a using (aircraft_icao24)
where p.aircraft_icao24 = ?
order by p.snapshot_at desc
limit 1
"""


def avion_du_globe(icao24: str) -> dict | None:
    """La ligne du dernier releve de l'avion suivi, comme `avion_choisi` la rend."""
    ligne = load(REQUETE_AVION, (icao24,))
    if ligne.empty:
        return None
    return {
        cle: None if isinstance(val, float) and pd.isna(val) else val
        for cle, val in ligne.iloc[0].to_dict().items()
    }


def render_avion_pose(icao24: str) -> None:
    """L'avion d'un lien partage, qui n'est plus en vol : son dernier releve."""
    avion = avion_du_globe(icao24)
    if avion is None:
        st.info("L'avion de ce lien n'a été vu par aucun relevé de ces derniers jours.")
        return
    with st.container(key="fiche_globe"):
        st.info(
            "L'avion de ce lien n'est pas en vol au dernier relevé. Voici sa dernière "
            f"position connue, le {moment_lisible(avion['snapshot_at'])}."
        )
        render_aircraft_card(avion, None, False, cle="globe")
        if st.button("Fermer la fiche", type="tertiary", key="fiche_pose_fermer"):
            st.session_state["ciel_suivi"] = None
            st.rerun(scope="fragment")


def render_ciel(en_vol: int, last_seen) -> None:
    """Le globe, avec ce que le visiteur lui a demande dans cette session :
    le timelapse des 24 heures, la fiche de l'avion qu'il suit."""
    # Le timelapse et la fiche sont des ajouts : s'ils echouent, le globe
    # reste, sans eux (le bouton des 24 h disparait, la fiche dit ce qu'elle
    # ne sait pas) plutot que de tomber avec eux.
    temps = None
    if st.session_state.get("ciel_temps"):
        try:
            temps = ciel.charge_temps(load(ciel.REQUETE_TEMPS))
        except Exception:  # noqa: BLE001 - un ajout ne doit pas emporter le globe
            logger.exception("Timelapse du globe indisponible")
            temps = ciel.charge_temps(pd.DataFrame())
    fiche = None
    complete = None
    suivi = ciel.icao_valide(st.session_state.get("ciel_suivi"))
    positions = load(ciel.REQUETE)
    lien = st.session_state.get("lien") or {}
    # Un lien survit au vol qu'il montrait : l'avion a pu se poser depuis.
    pose = None
    if suivi and suivi == lien.get("avion") and suivi not in set(positions["aircraft_icao24"]):
        pose, suivi = suivi, None
    st.session_state["lien_avion_pose"] = pose is not None
    if suivi:
        try:
            details = load(ciel.REQUETE_FICHE, (suivi, suivi))
            piste = load(ciel.REQUETE_PISTE, (suivi,))
        except Exception:  # noqa: BLE001 - idem
            logger.exception("Fiche du globe indisponible")
            details, piste = pd.DataFrame(), pd.DataFrame()
        fiche = ciel.fiche(suivi, details, piste)
        # La fiche complete, sous le globe : la meme que celle de la carte.
        # Son decollage et son arrivee s'affichent aussi dans le globe.
        try:
            avion = avion_du_globe(suivi)
            if avion:
                trajet, coherent, depart, contredit = vol_de(avion)
                complete = (avion, trajet, coherent, depart, contredit)
                fiche.update(ciel.horaires(lignes_horaires(avion, trajet, coherent, depart)))
        except Exception:  # noqa: BLE001 - idem
            logger.exception("Fiche complete du globe indisponible")
    heures = load(ciel.REQUETE_TEMPS_DISPO)
    indices = _couche(couches.REQUETE_CARBONE, couches.indices_carbone)
    ciel_rejoue(
        key="ciel",
        data=ciel.charge_utile(
            positions,
            en_vol,
            moment_lisible(last_seen),
            instant=last_seen.timestamp(),
            temps_dispo=bool(len(heures)) and int(heures["heures"].iloc[0]) >= 2,
            temps=temps,
            fiche=fiche,
            co2=couches.co2_par_avion(positions, indices) if indices else None,
            aeroports=_couche(couches.REQUETE_AEROPORTS, couches.charge_aeroports),
            routes=_couche(couches.REQUETE_ROUTES, couches.charge_routes),
            surligne=st.session_state.get("ciel_surligne"),
            lien={cle: lien[cle] for cle in ("avion", "cherche") if cle in lien} or None,
        ),
        on_temps_change=_ciel_demande_temps,
        on_suivi_change=_ciel_demande_suivi,
        on_surligne_efface_change=_ciel_efface_surligne,
    )
    if pose is not None:
        render_avion_pose(pose)
    if complete is not None:
        avion, trajet, coherent, depart, contredit = complete
        with st.container(key="fiche_globe"):
            render_aircraft_card(
                avion, trajet, coherent, depart=depart, contredit=contredit, cle="globe"
            )


def _render_body() -> None:
    # -- Fraîcheur ---------------------------------------------------------
    # Les cumuls viennent des tables agregees, qui couvrent tout l'historique.
    # La table detaillee, elle, peut n'en garder que les derniers jours (la
    # demo en ligne telecharge un entrepot de service reduit) : compter ses
    # lignes afficherait une semaine sous le libelle "depuis le debut".
    overview = load(
        """
        select
            (select sum(position_count) from marts.fct_traffic_hourly)   as positions,
            (select count(*) from marts.dim_aircraft)                    as aeronefs,
            (select sum(releves) from (
                select max(snapshot_count) as releves
                from marts.fct_traffic_hourly group by traffic_hour
            ))                                                           as snapshots,
            (select min(traffic_hour) from marts.fct_traffic_hourly)     as debut,
            (select max(snapshot_at) from marts.fct_aircraft_positions)  as fin
        """
    ).iloc[0]

    airports_active = load(
        "select count(distinct airport_id) as n from marts.fct_airport_activity"
    ).iloc[0]["n"]

    # Entrepot vide : le cas du tout premier demarrage, et celui d'une
    # reconstruction qui a echoue. `max()` rend alors NULL, et tout calcul
    # d'age en aval leve - depuis l'en-tete, donc avant meme les onglets.
    last_seen = overview["fin"]
    if last_seen is None or pd.isna(last_seen):
        st.warning(
            "L'entrepôt ne contient aucun relevé. La collecte n'a pas encore "
            "abouti, ou la reconstruction depuis le lac a échoué."
        )
        return

    age_minutes = (datetime.now(UTC) - last_seen.to_pydatetime()).total_seconds() / 60
    span_hours = (overview["fin"] - overview["debut"]).total_seconds() / 3600

    # "En vol" au sens strict : en l'air ET position fraiche. C'est la
    # definition du jeu d'evaluation et de la lecture redigee par Claude ; le
    # titre de la page ne peut pas en annoncer une autre.
    vol = load(
        """
        select snapshot_at, count(*) filter (where not is_on_ground) as aeronefs
        from marts.fct_aircraft_positions
        where not is_position_stale
        group by 1
        order by snapshot_at desc
        limit 24
        """
    ).sort_values("snapshot_at")
    en_vol = int(vol["aeronefs"].iloc[-1]) if len(vol) else 0

    # Le premier ecran : le globe du dernier releve, rejoue a l'estime sous
    # le vrai soleil, et le titre de la page en volets. Voir dashboard/ciel.py.
    section("Le globe", render_ciel, en_vol, last_seen)

    # Seuils calibrés sur le comportement RÉEL du cron GitHub Actions, pas sur
    # sa cadence théorique : mesure faite sur ce dépôt, les écarts entre deux
    # collectes vont de 50 min à plus de 3 h (GitHub exécute les crons "au
    # mieux"). Des seuils calqués sur la cadence nominale afficheraient une
    # alerte en permanence, ce qui reviendrait à n'alerter sur rien.
    quand = moment_lisible(last_seen)
    if age_minutes <= NOMINAL_MAX_MINUTES:
        status_chip(
            "ok",
            f"<b>Collecte à jour.</b> Dernier relevé il y a {anciennete(age_minutes)}, le {quand}.",
        )
    elif age_minutes <= DEGRADED_MAX_MINUTES:
        status_chip(
            "warn",
            f"<b>Collecte en retard.</b> Dernier relevé il y a {anciennete(age_minutes)}, "
            f"le {quand}. GitHub Actions diffère souvent les tâches planifiées.",
        )
    else:
        status_chip(
            "err",
            f"<b>Collecte interrompue depuis {anciennete(age_minutes)}.</b> Les chiffres "
            f"de cette page datent du dernier relevé reçu, le {quand}. Vérifier le "
            "workflow « Collecte planifiée » dans GitHub Actions.",
        )

    # -- Indicateurs -------------------------------------------------------
    # Une bande de cases sur un filet : l'evolution du nombre d'appareils en
    # vol, seule valeur qui respire, puis quatre cumuls qui ne peuvent que
    # monter.
    variation = None
    if len(vol) >= 2:
        precedent = int(vol["aeronefs"].iloc[-2])
        # Un releve precedent vide donnerait une division par zero, et un
        # pourcentage de variation n'aurait de toute facon aucun sens.
        if precedent:
            variation = 100 * (en_vol - precedent) / precedent

    cartes = (
        hero_card(
            "En vol, sur les derniers relevés",
            f"{en_vol:,}".replace(",", " "),
            courbe=vol["aeronefs"].tolist(),
            delta=variation,
            note=f"Variation par rapport au relevé précédent. Courbe sur {len(vol)} relevés.",
        )
        + '<div class="card-grid">'
        + "".join(
            [
                stat_card(
                    "Positions collectées",
                    f"{int(overview['positions']):,}".replace(",", " "),
                    "depuis le début",
                ),
                stat_card(
                    "Aéronefs distincts",
                    f"{int(overview['aeronefs']):,}".replace(",", " "),
                    "chaque appareil compté une fois",
                ),
                stat_card(
                    "Relevés",
                    f"{int(overview['snapshots']):,}".replace(",", " "),
                    "collectes abouties",
                ),
                stat_card(
                    "Aéroports actifs",
                    f"{int(airports_active):,}".replace(",", " "),
                    "au moins un passage",
                ),
            ]
        )
        + "</div>"
    )

    st.markdown(f'<div class="kpi-band">{cartes}</div>', unsafe_allow_html=True)
    st.caption(f"Historique couvert : {anciennete(span_hours * 60)} de relevés.")

    # -- Indice carbone ----------------------------------------------------
    # L'analyse la plus originale du projet, dite en une phrase ici ; son
    # onglet suit directement le radar.
    section("Indice carbone", render_carbone_entete)

    # -- Departs -----------------------------------------------------------
    # Le sommaire des dix rubriques, avant tout le reste : ce qui se cache
    # sous les onglets et dans les autres pages se voit des le premier ecran.
    section("Départs", render_departs, en_vol, int(airports_active))

    # -- Briefing IA -------------------------------------------------------
    # Une redaction par releve, partagee par toutes les sessions : la cle de
    # cache est l'horodatage du dernier releve, pas l'heure de la page.
    section("Lecture du relevé", render_briefing_card, f"{last_seen:%d/%m %H:%M}")

    # -- Ecarts a la normale -----------------------------------------------
    # Le briefing dit ce qui est grand ; cette section dit ce qui est
    # inhabituel. Calcul SQL pur (fct_airport_daily_deviation), sans modele.
    section("Écarts à la normale", render_ecarts)

    # -- Onglets -----------------------------------------------------------
    # La page atteignait six mille pixels de haut : tout y était, mais il
    # fallait faire défiler huit écrans pour atteindre le résultat chiffré du
    # projet. Les onglets ne retirent rien, ils rendent la profondeur
    # atteignable - le plus lourd fait désormais 2 400 pixels.
    #
    # Le Python de TOUS les onglets s'exécute à chaque passage ; seul le
    # panneau actif est installé dans le navigateur. Le coût de calcul est
    # donc inchangé, et c'est voulu : les requêtes sont mises en cache, et
    # découvrir un onglet vide le temps qu'il se remplisse serait pire que
    # de tout préparer d'avance.
    radar, carbone, journal, trafic, flotte, analyse, coulisses = st.tabs(list(hall.ONGLETS))

    # Chaque section est isolee : voir `section()`. Une seule d'entre elles
    # qui echoue ne doit plus emporter la page entiere.
    with radar:
        section("Radar", render_radar)
    # Apres le radar, qui vient de poser les filtres.
    _tenir_le_lien()

    with journal:
        section("Journal du ciel", render_journal)

    with trafic:
        for titre, rendu in (
            ("Prévision à 24 heures", render_prevision),
            ("Série des relevés", render_snapshot_series),
            ("Tendance horaire", render_hourly_trend),
            ("Cycle diurne", render_diurnal_cycle),
            ("Classements", render_rankings),
            ("Liaisons", render_liaisons),
        ):
            section(titre, rendu)
            st.divider()

    with flotte:
        section("Flotte", render_fleet)

    with carbone:
        section("Indice carbone", render_carbone)

    with analyse:
        section("Qualité de l'air", render_air_quality)

    with coulisses:
        for titre, rendu in (
            ("Santé du pipeline", render_pipeline_health),
            ("Signal et détresses", render_signal_section),
            ("Ponctualité de la collecte", render_collection_punctuality),
            ("Couverture du réseau", render_coverage),
            ("Empreinte de collecte", render_collection_footprint),
            ("Dérive du modèle", render_model_drift),
            ("Méthode", render_method),
        ):
            section(titre, rendu)
            st.divider()

    # -- Pied de page ------------------------------------------------------
    st.divider()
    st.caption(
        f"Dernier relevé : {last_seen:%Y-%m-%d %H:%M:%S} UTC | "
        f"Page rafraîchie à {datetime.now(UTC):%H:%M:%S} UTC | "
        f"Entrepôt : {SETTINGS.resolved_duckdb_path.name} | "
        "Sources : OpenSky Network (Schäfer et al., IPSN 2014) + adsb.lol (ODbL) + "
        "OurAirports + Open-Météo + OpenFlights + EMEP/EEA (© EUROCONTROL)"
    )


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
# Le module des pages IA est voisin de ce script : Streamlit place le
# repertoire du script en tete du chemin d'import.
import copilote  # noqa: E402

THEME = copilote.Theme(
    tokens=TOKENS, style_fig=style_fig, chart_config=chart_config, palette=PALETTE
)


#: Fenetre des ecarts listes : une semaine de jours complets. Un seul jour
#: laisserait la section vide la plupart du temps, ce qui est vrai mais
#: n'apprend rien ; une semaine montre le fonctionnement sans noyer la liste.
ECARTS_JOURS = 7
ECARTS_MAX = 6


def _decimal(valeur: float, decimales: int = 1) -> str:
    return f"{valeur:,.{decimales}f}".replace(",", "\u00a0").replace(".", ",")


def _jour_lisible(jour) -> str:
    jour = pd.Timestamp(jour)
    return f"{jour.day}{'er' if jour.day == 1 else ''} {MOIS[jour.month - 1]}"


def render_ecarts() -> None:
    """Aeroports dont l'activite s'est nettement ecartee de leur normale.

    Le modele (fct_airport_daily_deviation) porte la statistique ; cette
    fonction ne fait que choisir quoi montrer et le dire en francais.
    """
    try:
        try:
            # Les ecarts et la meteo du jour sur place (fct_ecarts_meteo).
            ecarts = load(
                """
                select *
                from marts.fct_ecarts_meteo
                where jour > (select max(jour) from marts.fct_airport_daily_deviation)
                            - ?::integer
                order by jour desc, abs(score_ecart) desc
                """,
                (ECARTS_JOURS,),
            )
        except duckdb.CatalogException:
            # Entrepot anterieur au croisement meteo : les ecarts seuls.
            ecarts = load(
                """
                select airport_id, airport_label, airport_municipality, airport_iso_country,
                       jour, presence_moyenne, presence_normale, ecart_relatif, score_ecart
                from marts.fct_airport_daily_deviation
                where est_inhabituel
                  and jour > (select max(jour) from marts.fct_airport_daily_deviation)
                            - ?::integer
                order by jour desc, abs(score_ecart) desc
                """,
                (ECARTS_JOURS,),
            )
        dernier = load("select max(jour) as j from marts.fct_airport_daily_deviation").iloc[0]["j"]
    except duckdb.CatalogException:
        # Entrepot construit avant l'ajout du modele : la section attend la
        # prochaine reconstruction plutot que d'afficher une erreur.
        return
    if dernier is None or pd.isna(dernier):
        return

    # Un aeroport, une ligne : son ecart le plus recent, et le nombre de
    # jours de la semaine ou il s'est ecarte. Une ligne par jour repetait les
    # memes aeroports et noyait les autres.
    jours_par_aeroport = ecarts.groupby("airport_id")["jour"].transform("count")
    ecarts = ecarts.assign(jours=jours_par_aeroport).drop_duplicates("airport_id")

    n = len(ecarts)
    if n:
        lede = (
            f"Sur les sept jours complets jusqu'au {_jour_lisible(dernier)}, "
            + (
                f"{n} aéroports se sont nettement écartés de leur normale"
                if n > 1
                else "un aéroport s'est nettement écarté de sa normale"
            )
            + " des 28 jours précédents."
        )
    else:
        lede = (
            f"Sur les sept jours complets jusqu'au {_jour_lisible(dernier)}, aucun "
            "aéroport ne s'est nettement écarté de sa normale des 28 jours précédents."
        )

    lignes = []
    for ligne in ecarts.head(ECARTS_MAX).itertuples():
        hausse = ligne.ecart_relatif > 0
        if ligne.presence_moyenne == 0:
            valeur, mot = "0", "aucun appareil"
        else:
            valeur = f"{'+' if hausse else '−'}{abs(ligne.ecart_relatif) * 100:.0f}\u00a0%"
            mot = "plus chargé" if hausse else "plus calme"
        lieu = ", ".join(
            str(v) for v in (ligne.airport_municipality, ligne.airport_iso_country) if v
        )
        detail = (
            f"Le {_jour_lisible(ligne.jour)} : {_decimal(ligne.presence_moyenne)} appareils "
            f"par relevé dans son rayon, contre {_decimal(ligne.presence_normale)} d'habitude."
        )
        if ligne.jours > 1:
            detail += f" Écart retenu {ligne.jours} jours sur sept."
        if "phenomene" in ecarts.columns:
            detail += f'<span class="ecart-meteo">{html.escape(meteo.explication(ligne._asdict()))}</span>'
        lignes.append(
            f'<li class="ecart"><div><div class="ecart-nom">{html.escape(str(ligne.airport_label))}</div>'
            f'<div class="ecart-lieu">{html.escape(lieu)}</div></div>'
            f'<div class="ecart-val {"haut" if hausse else "bas"}">{valeur}<small>{mot}</small></div>'
            f'<div class="ecart-detail">{detail}</div></li>'
        )
    liste = (
        f'<ul class="ecart-list">{"".join(lignes)}</ul>'
        if lignes
        else '<p class="brief-lede">Rien à signaler : le trafic suit son rythme habituel.</p>'
    )

    st.markdown(
        '<section class="ecarts" aria-labelledby="ecarts-titre">'
        "<div>"
        '<p class="byline">Détection statistique, sans modèle de langage</p>'
        '<div class="brief-title" id="ecarts-titre">Ce qui sort de l\'ordinaire</div>'
        f'<p class="brief-lede">{lede}</p>'
        '<p class="brief-note">Normale : médiane des 28 jours précédents ; écart retenu '
        "au-delà de 3,5 écarts robustes et de 30\u00a0%. Un écart peut venir du trafic "
        "réel ou de la couverture des récepteurs OpenSky : une présence nulle signale "
        "le plus souvent un récepteur en panne, pas un aéroport fermé. Météo : "
        "Open-Météo sur place, le phénomène le plus gênant du jour ; une coïncidence "
        "dans le temps, pas une preuve de cause.</p>"
        f"</div><div>{liste}</div></section>",
        unsafe_allow_html=True,
    )

    if not n:
        return
    choix = ecarts.head(ECARTS_MAX)
    libelles = dict(zip(choix["airport_id"], choix["airport_label"], strict=True))
    aeroport = st.selectbox(
        "Voir les 60 derniers jours d'un aéroport",
        list(libelles),
        format_func=libelles.get,
        key="ecarts_aeroport",
    )
    serie = load(
        """
        select jour, presence_moyenne, presence_normale, est_inhabituel
        from marts.fct_airport_daily_deviation
        where airport_id = ?
        order by jour desc
        limit 60
        """,
        (aeroport,),
    ).sort_values("jour")
    fig = go.Figure()
    fig.add_scatter(
        x=serie["jour"],
        y=serie["presence_normale"],
        name="normale (médiane 28 j)",
        line={"color": TOKENS["dim"], "width": 1.5, "dash": "dot"},
        hovertemplate="%{y:.1f}<extra>normale</extra>",
    )
    fig.add_scatter(
        x=serie["jour"],
        y=serie["presence_moyenne"],
        name="observé",
        line={"color": TOKENS["text"], "width": 1.6},
        hovertemplate="%{y:.1f}<extra>observé</extra>",
    )
    inhabituels = serie[serie["est_inhabituel"]]
    fig.add_scatter(
        x=inhabituels["jour"],
        y=inhabituels["presence_moyenne"],
        mode="markers",
        name="écart retenu",
        marker={"color": TOKENS["accent"], "size": 9},
        hovertemplate="%{y:.1f}<extra>écart retenu</extra>",
    )
    style_fig(fig, height=300)
    fig.update_layout(
        legend={"orientation": "h", "y": 1.12, "x": 0},
        yaxis_title="appareils par relevé",
        hovermode="x unified",
    )
    graphique(fig, "ecart_aeroport", "Présence autour de l'aéroport face à sa normale")


def render_briefing_card(snapshot_key: str) -> None:
    copilote.render_briefing(SETTINGS.resolved_duckdb_path, snapshot_key)


def veiller_les_donnees() -> None:
    """Chaque minute : ne relance la page que si ce qu'elle montre a vieilli.

    Ce fragment n'affiche rien. La page entière n'est relancée que dans deux
    cas : un nouvel entrepôt est en place (une fois par heure, au rythme de la
    collecte), ou la carte est en direct et une lecture plus récente que celle
    affichée est prête (toutes les `live.intervalle_s` secondes). Sinon le
    rejeu ne coûte qu'un `stat` de fichier.
    """
    import time as _time

    _gardien().passer()
    # Passage exécuté au sein du rendu complet de la page : celle-ci vient
    # d'être dessinée, rien à comparer. Relancer d'ici, quand le corps a
    # échoué, relancerait la page en boucle.
    if st.session_state.pop("rendu_complet", False):
        return
    try:
        # Ne bloque pas : sur R2, le telechargement part en tache de fond, et
        # c'est le passage suivant qui verra la nouvelle version.
        assurer_entrepot()
    except Exception as exc:  # noqa: BLE001 - l'affichage en place reste juste,
        # simplement moins frais ; le créneau suivant retentera.
        logger.warning("Rafraîchissement de l'entrepôt impossible : %s", exc)
        return
    if version_des_donnees() != st.session_state.get("version_affichee"):
        st.rerun()
    if (st.session_state.get("source_carte") or "direct") == "direct":
        # Lance aussi, sans l'attendre, la lecture de la tranche qui commence.
        tranche = int(_time.time() // live.intervalle_s(SETTINGS))
        direct = _lecteur_direct().obtenir(tranche, attente_s=0)
        if (
            direct is not None
            and direct.positions is not None
            and direct.lu_le != st.session_state.get("direct_affiche")
        ):
            st.rerun()


def _ouvrir_le_lien() -> None:
    """Lit l'adresse, une seule fois par visite (voir `liens`)."""
    if "lien" in st.session_state:
        return
    lien = liens.lire(st.query_params)
    st.session_state["lien"] = lien
    if "avion" in lien:
        st.session_state["ciel_suivi"] = lien["avion"]


def _tenir_le_lien() -> None:
    """L'adresse suit ce que la page montre : elle se copie et se partage."""
    lien = st.session_state.get("lien") or {}
    onglet = liens.retrouver(lien.get("onglet"), hall.ONGLETS)
    if onglet is None and any(cle in lien for cle in liens.FILTRES):
        onglet = hall.ONGLETS[0]  # les filtres se voient sur la carte
    suivi = st.session_state.get("ciel_suivi")
    lien_partageable(
        key="lien_partageable",
        data={
            "onglet": onglet,
            "premier": hall.ONGLETS[0],
            "filtres": liens.decrire(active_filters(), LIBELLES_FILTRES),
            # Un avion pose n'est pas sur le globe, qui ne peut pas l'annoncer.
            "avion": suivi if suivi and suivi == lien.get("avion") else None,
            "pose": bool(st.session_state.get("lien_avion_pose")),
        },
    )


def page_radar() -> None:
    _ouvrir_le_lien()
    # Le script du tableau des departs et du bandeau ; sans rendu propre.
    hall_navigation(key="hall_navigation")
    # Les filtres sont DANS le fragment, au-dessus de la carte : en changer
    # ne rejoue que ce bloc, et tout ce qu'ils restreignent s'y trouve.
    st.fragment(render)()
    # Après le corps, qui vient de noter la version qu'il affiche.
    st.session_state["rendu_complet"] = True
    st.fragment(run_every=RAFRAICHISSEMENT_S)(veiller_les_donnees)()


def _vers_globe(cibles: dict) -> None:
    """Une reponse du copilote montree sur le globe de la page Radar."""
    st.session_state["ciel_surligne"] = cibles
    st.switch_page(PAGE_RADAR)


def page_copilot() -> None:
    copilote.page_copilot(
        SETTINGS.resolved_duckdb_path, SETTINGS.dbt_project_dir, THEME, vers_globe=_vers_globe
    )


def page_architecture() -> None:
    copilote.page_architecture(THEME)


def page_donnees() -> None:
    import donnees

    donnees.page_donnees(SETTINGS.resolved_duckdb_path, SETTINGS.dbt_project_dir, THEME, graphique)


PAGE_RADAR = st.Page(page_radar, title="Radar", icon=":material/radar:", default=True)

st.navigation(
    [
        PAGE_RADAR,
        st.Page(
            page_copilot, title="Copilote IA", icon=":material/auto_awesome:", url_path="copilote"
        ),
        st.Page(
            page_donnees,
            title="Données ouvertes",
            icon=":material/dataset:",
            url_path="donnees",
        ),
        st.Page(
            page_architecture,
            title="Architecture",
            icon=":material/account_tree:",
            url_path="architecture",
        ),
    ],
    position="top",
).run()
