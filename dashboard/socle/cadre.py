"""Les briques de mise en page : section isolée, carte de chiffre, étiquette d'état."""

from __future__ import annotations

import duckdb
import streamlit as st

from socle.reglages import logger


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


def status_chip(level: str, text: str) -> None:
    st.markdown(
        f'<div class="hud-status {level}"><span class="dot"></span>{text}</div>',
        unsafe_allow_html=True,
    )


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
