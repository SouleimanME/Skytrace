"""Les liens partageables : l'adresse de la page dit ce qu'elle montre.

« ?avion=3944ed » suit un avion sur le globe, « ?cherche=Air France » met une
compagnie en avant, « ?onglet=carbone » ouvre une rubrique ; « compagnie »,
« pays », « constructeur » et « phase » posent les filtres de la carte.

LE PARTAGE DES ROLES. A l'arrivee, Python lit l'adresse et la valide. Ensuite,
le navigateur seul la tient a jour (`replaceState`) : ni rejeu de la page, ni
etapes en plus dans le bouton Precedent.

SECURITE. Une adresse est ecrite par n'importe qui. Un avion est six chiffres
hexadecimaux ; un filtre ou un onglet n'est retenu que s'il figure parmi les
choix de la page, et c'est la valeur de la PAGE qui sert ensuite, jamais celle
du lien ; une recherche est un texte court, compare et affiche comme du texte.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping

from ciel import icao_valide
from recherche import LONGUEUR_MAX, normaliser

#: Parametre de l'adresse -> colonne filtree de la carte.
FILTRES = {
    "compagnie": "airline_name",
    "pays": "origin_country",
    "constructeur": "manufacturer_group",
    "phase": "flight_phase",
}

#: Tous les parametres, dans l'ordre ou l'adresse les ecrit.
CLES = ("avion", "cherche", "onglet", *FILTRES)

#: Ce qu'un nom de compagnie, de pays ou un numero de vol peut contenir.
_TEXTE = re.compile(r"[\w .,'’&/()+-]+")


def lire(parametres: Mapping[str, str]) -> dict[str, str]:
    """Les parametres connus et bien formes ; les autres sont ignores."""
    lus: dict[str, str] = {}
    for cle in CLES:
        valeur = parametres.get(cle)
        if not isinstance(valeur, str):
            continue
        valeur = valeur.strip()
        if cle == "avion":
            valeur = icao_valide(valeur) or ""
        elif len(valeur) > LONGUEUR_MAX or not _TEXTE.fullmatch(valeur):
            continue
        if valeur:
            lus[cle] = valeur
    return lus


def retrouver(
    valeur: str | None, choix: Iterable[str], libelle: Callable[[str], str] = str
) -> str | None:
    """Le choix de la page que designe `valeur`, par sa valeur ou son libelle."""
    cle = normaliser(valeur)
    if not cle:
        return None
    for option in choix:
        if cle in (normaliser(option), normaliser(libelle(option))):
            return option
    return None


def decrire(
    filtres: Mapping[str, str], libelles: Mapping[str, Callable[[str], str]]
) -> dict[str, str]:
    """Les filtres poses, tels que l'adresse les ecrit : en francais."""
    return {
        cle: libelles.get(colonne, str)(filtres[colonne])
        for cle, colonne in FILTRES.items()
        if filtres.get(colonne)
    }


#: Composant sans rendu. Le globe (`ciel.JS`) et le hall deposent dans
#: `window.skytraceLien` l'avion suivi, la recherche et l'onglet ouvert, puis
#: emettent `skytrace:lien` ; Python donne les filtres. Ici, on ecrit.
JS = r"""
const CLES = __CLES__;

export default function (component) {
  const data = component.data || {};
  const vue = (window.skytraceLien = window.skytraceLien || {});

  // Ce que le lien montrait est amene a l'ecran, et y reste pendant que le
  // haut de la page finit de se remplir, sauf si le visiteur prend la main.
  let minuteur = 0;
  const amener = (selecteur) => {
    const fin = performance.now() + 5000;
    const gestes = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
    let libre = false;
    const lacher = () => { libre = true; };
    gestes.forEach((g) => window.addEventListener(g, lacher, { capture: true, passive: true, once: true }));
    const caler = () => {
      const bloc = document.querySelector(selecteur);
      if (bloc && !libre) bloc.scrollIntoView({ behavior: 'auto', block: 'start' });
      if (!libre && performance.now() < fin) { setTimeout(caler, 300); return; }
      gestes.forEach((g) => window.removeEventListener(g, lacher, { capture: true }));
    };
    caler();
  };

  // L'onglet du lien, une seule fois. Il attend que les onglets soient la.
  if (data.onglet && !vue.ouvert) {
    vue.onglet = data.onglet;
    const fin = performance.now() + 20000;
    const ouvrir = () => {
      const prets = [...document.querySelectorAll('[data-testid="stTabs"] [role="tab"]')]
        .some((t) => t.textContent.trim() === data.onglet);
      if (prets) {
        vue.ouvert = true;
        document.dispatchEvent(new CustomEvent('skytrace:onglet', { detail: data.onglet }));
        amener('[data-testid="stTabs"]');
      } else if (performance.now() < fin) minuteur = setTimeout(ouvrir, 250);
    };
    ouvrir();
  } else {
    // Un avion pose depuis n'est pas sur le globe : sa fiche est dessous.
    if (data.pose && !vue.ouvert) amener('.st-key-fiche_globe');
    vue.ouvert = true;
  }

  const ecrire = () => {
    // Les autres pages ont leur propre adresse.
    if (!document.querySelector('.st-key-ciel')) return;
    const voulu = {
      ...(data.filtres || {}), avion: vue.avion || data.avion, cherche: vue.cherche,
      onglet: vue.onglet === data.premier ? '' : vue.onglet,
    };
    const p = new URLSearchParams(window.location.search);
    for (const cle of CLES) {
      p.delete(cle);
      if (voulu[cle]) p.set(cle, voulu[cle]);
    }
    const suite = p.toString();
    const adresse = window.location.pathname + (suite ? '?' + suite : '') + window.location.hash;
    if (adresse !== window.location.pathname + window.location.search + window.location.hash) {
      window.history.replaceState(window.history.state, '', adresse);
    }
  };
  document.addEventListener('skytrace:lien', ecrire);
  ecrire();
  return () => {
    clearTimeout(minuteur);
    document.removeEventListener('skytrace:lien', ecrire);
  };
}
""".replace("__CLES__", json.dumps(CLES))
