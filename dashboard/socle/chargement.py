"""L'attente, montrée par un avion qui décolle.

Quand l'avancement est connu (octets reçus, sections affichées), la position
de l'avion EST cet avancement : il roule, lève le nez à 65 % et quitte la
piste à 100 %. Quand il ne l'est pas, l'animation tourne en boucle et ne
prétend rien. Le dessin vit dans `client/chargement.css`.
"""

from __future__ import annotations

import html
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import streamlit as st

from socle.cadre import section
from socle.texte import decimal

#: Part de l'avancement à laquelle l'avion lève le nez.
ROTATION = 0.65
#: Hauteur atteinte à 100 %, en pixels : il sort par le haut de la scène.
MONTEE_PX = 60


def _position(part: float) -> str:
    """Le style de l'avion pour un avancement de 0 à 1."""
    envol = max(0.0, (part - ROTATION) / (1 - ROTATION))
    hauteur = 4 + MONTEE_PX * envol**1.5
    angle = -12 * min(1.0, envol * 4)
    return f"left:{4 + 94 * part:.1f}%;bottom:{hauteur:.0f}px;transform:rotate({angle:.0f}deg)"


def piste(titre: str, part: float | None = None, detail: str = "", classe: str = "") -> str:
    """Le dessin, en HTML. `part` va de 0 à 1 ; None quand l'avancement est inconnu."""
    titre, detail = html.escape(titre), html.escape(detail)
    if part is None:
        classes, mesure = f"decollage continu {classe}", ""
        avion = feux = ""
    else:
        part = min(1.0, max(0.0, part))
        classes = f"decollage {classe}"
        mesure = f' aria-valuemin="0" aria-valuemax="100" aria-valuenow="{100 * part:.0f}"'
        avion = f' style="{_position(part)}"'
        feux = f' style="width:{4 + 94 * part:.1f}%"'
    return (
        f'<div class="{classes.strip()}" role="progressbar" aria-label="{titre}"{mesure}>'
        f'<div class="scene"><span class="roule"{feux}></span>'
        f'<span class="avion"{avion}></span></div>'
        f'<div class="legende"><b>{titre}</b><span>{detail}</span></div></div>'
    )


@contextmanager
def attente(titre: str, detail: str = "") -> Iterator[None]:
    """Le temps du bloc `with`, l'avion décolle en boucle à cet endroit de la page."""
    zone = st.empty()
    zone.markdown(piste(titre, detail=detail), unsafe_allow_html=True)
    try:
        yield
    finally:
        zone.empty()


def suivre_le_telechargement(fond, attendre: bool, pas_s: float = 0.4) -> None:
    """Attend la fin du téléchargement de l'entrepôt, en montrant les octets reçus.

    Sans rien à attendre, ne laisse qu'une zone vide : toujours présente, elle
    ne décale pas la suite de la page d'un passage à l'autre.
    """
    zone = st.empty()
    while attendre and fond.en_cours:
        recu, total = fond.recu, fond.total
        if total:
            # Tout est là, mais l'empreinte du fichier se vérifie encore.
            detail = (
                f"{decimal(recu / 1e6, 0)} Mo sur {decimal(total / 1e6, 0)}"
                if recu < total
                else "vérification du fichier"
            )
            dessin = piste("Les données du dernier relevé arrivent", recu / total, detail)
        else:
            dessin = piste("Préparation des données")
        zone.markdown(dessin, unsafe_allow_html=True)
        fond.attendre(pas_s)
    zone.empty()


class Composition:
    """L'avancement de la page qui se compose, section après section.

    Le bandeau est hors du flux (voir le CSS) et sa zone existe à CHAQUE
    passage, même vide : une zone tantôt présente, tantôt absente décalerait
    les éléments suivants, et Streamlit remonterait le globe de zéro.
    """

    def __init__(self, total: int, visible: bool) -> None:
        self._total = max(1, total)
        self._faites = 0
        self._visible = visible

    def __enter__(self) -> Composition:
        with st.container(key="avancement"):
            self._zone = st.empty()
        return self

    def __exit__(self, erreur: type[BaseException] | None, *_detail) -> None:
        if not self._visible or erreur is not None:
            self._zone.empty()
            return
        # L'avion s'envole et le bandeau s'efface (voir le CSS). Il n'y a plus
        # rien à annoncer : le dessin est caché aux lecteurs d'écran.
        adieu = piste("", 1.0, classe="bandeau envol")
        self._zone.markdown(f'<div aria-hidden="true">{adieu}</div>', unsafe_allow_html=True)

    def section(self, titre: str, rendu: Callable, *args) -> bool:
        """Nomme la section sur le bandeau, puis la rend (voir `cadre.section`)."""
        if self._visible:
            detail = f"{min(self._faites + 1, self._total)} sur {self._total}"
            part = min(self._faites / self._total, 1.0)
            self._zone.markdown(piste(titre, part, detail, "bandeau"), unsafe_allow_html=True)
        self._faites += 1
        return section(titre, rendu, *args)
