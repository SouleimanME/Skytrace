"""Pages IA du tableau de bord : copilote, briefing horaire, architecture.

Ce module ne contient que de l'AFFICHAGE. Toute la logique - bac a sable
SQL, outils, boucle agent, quotas, evaluation - vit dans `skytrace.agent`,
testee sans Streamlit. Le theme (jetons de couleur, mise en forme Plotly) est
recu du tableau de bord plutot que redefini : une seule source de verite pour
l'apparence.
"""

from __future__ import annotations

import html
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.express as px
import streamlit as st

from skytrace.agent.loop import (
    CopilotAgent,
    Failed,
    Finished,
    TextDelta,
    ThinkingDelta,
    ToolCall,
    ToolResult,
)
from skytrace.agent.quota import (
    DEFAULT_DAILY_LIMIT,
    DEFAULT_SESSION_LIMIT,
    DailyQuota,
    DailySpend,
)
from skytrace.agent.tools import Artifact, Toolbox
from socle.chargement import attente

PROJECT_ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Theme:
    tokens: dict[str, str]
    style_fig: Callable
    chart_config: Callable
    palette: list[str]


#: Questions proposees au premier affichage. Elles couvrent les quatre
#: familles d'outils : classement, serie temporelle (graphe), carte, alerte.
SUGGESTIONS = [
    ("Aéroports", "Quels aéroports ont vu passer le plus d'avions ces dernières 24 heures ?"),
    ("Compagnies", "Quelles compagnies ont le plus d'appareils en vol au dernier relevé ?"),
    ("Tendance", "Trace l'évolution du nombre d'avions en vol sur les trois derniers jours."),
    (
        "Alertes",
        "Y a-t-il eu des codes d'urgence ces dernières 24 heures ? Montre-les sur une carte.",
    ),
    (
        "Écarts",
        "Quels aéroports ont eu une activité inhabituelle cette semaine, et dans quel sens ?",
    ),
    ("Couverture", "Dans quels pays d'immatriculation SkyTrace voit-il le plus d'avions ?"),
]

TOOL_LABELS = {
    "run_sql": "Requête SQL",
    "render_chart": "Graphique",
    "describe_table": "Lecture d'une table",
    "pipeline_status": "État du pipeline",
}

#: Signature des textes rediges par le modele. Le bleu (voir THEME_CSS)
#: distingue partout ce qui est redige de ce qui est calcule.
BYLINE = '<p class="byline">Réponse rédigée par Claude</p>'


def agent_available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _int_env(nom: str, defaut: int) -> int:
    try:
        return int(os.environ.get(nom, defaut))
    except ValueError:
        return defaut


SESSION_LIMIT = _int_env("SKYTRACE_AGENT_SESSION_LIMIT", DEFAULT_SESSION_LIMIT)


@st.cache_resource(show_spinner=False)
def daily_quota() -> DailyQuota:
    """Un compteur pour tout le processus, donc pour toutes les sessions."""
    return DailyQuota(_int_env("SKYTRACE_AGENT_DAILY_LIMIT", DEFAULT_DAILY_LIMIT))


@st.cache_resource(show_spinner=False)
def daily_spend() -> DailySpend:
    """Dépense du jour en appels au modèle, partagée par toutes les sessions."""
    return DailySpend()


@st.cache_resource(show_spinner=False)
def anthropic_client() -> Any:
    import anthropic

    return anthropic.Anthropic()


@st.cache_resource(show_spinner=False)
def toolbox(database: str, dbt_dir: str, epoch: int) -> Toolbox:
    """Outils de l'agent. `epoch` suit l'entrepot : un catalogue rebati apres reconstruction."""
    _ = epoch
    return Toolbox(Path(database), Path(dbt_dir))


def warehouse_epoch(database: Path) -> int:
    try:
        return int(database.stat().st_mtime // 3600)
    except OSError:
        return 0


def _fmt_nombre(valeur: float, decimales: int = 0) -> str:
    return f"{valeur:,.{decimales}f}".replace(",", " ").replace(".", ",")


# ---------------------------------------------------------------------------
# Graphes produits par l'agent
# ---------------------------------------------------------------------------
def figure_for(artifact: Artifact, theme: Theme):
    spec, frame = artifact.spec, artifact.frame
    if frame is None or frame.empty:
        return None
    genre = spec.get("chart_type")
    x, y = spec.get("x"), spec.get("y")
    couleur = spec.get("color") or None
    palette = theme.palette

    if genre == "map":
        survol = [c for c in frame.columns if c not in {"latitude", "longitude"}][:4]
        # Carte GEOGRAPHIQUE de Plotly plutot qu'une carte a tuiles : meme
        # fond que le radar (Natural Earth, couleurs du theme, canevas tous
        # les 15 degres), cadree sur les points, et sans serveur de tuiles.
        t = theme.tokens
        fig = px.scatter_geo(
            frame,
            lat="latitude",
            lon="longitude",
            color=couleur,
            hover_data=survol,
            projection="natural earth",
            color_discrete_sequence=palette,
        )
        canevas = {"showgrid": True, "gridcolor": t["canevas"], "gridwidth": 0.6, "dtick": 15}
        fig.update_geos(
            fitbounds="locations",
            resolution=50,
            showframe=False,
            bgcolor="rgba(0,0,0,0)",
            showocean=True,
            oceancolor=t["eau"],
            showland=True,
            landcolor=t["terre"],
            showlakes=True,
            lakecolor=t["eau"],
            coastlinecolor=t["cote"],
            coastlinewidth=0.8,
            showcountries=True,
            countrycolor=t["frontiere"],
            countrywidth=0.6,
            lataxis=canevas,
            lonaxis=canevas,
        )
        fig.update_traces(marker={"size": 8, "opacity": 0.85})
        theme.style_fig(fig, height=420)
        fig.update_layout(margin={"l": 0, "r": 0, "t": 36, "b": 0})
    elif genre == "bar":
        categoriel = not pd.api.types.is_numeric_dtype(frame[x]) and not (
            pd.api.types.is_datetime64_any_dtype(frame[x])
        )
        if categoriel and pd.api.types.is_numeric_dtype(frame[y]):
            # Libelles longs (aeroports, compagnies) : barres horizontales,
            # triees, la plus grande en haut.
            ordre = frame.sort_values(y)
            fig = px.bar(
                ordre, x=y, y=x, color=couleur, orientation="h", color_discrete_sequence=palette
            )
            fig.update_layout(yaxis_title=None)
        else:
            fig = px.bar(frame, x=x, y=y, color=couleur, color_discrete_sequence=palette)
        theme.style_fig(fig, height=max(280, min(560, 34 * len(frame) + 80)))
    elif genre == "line":
        fig = px.line(frame, x=x, y=y, color=couleur, color_discrete_sequence=palette)
        fig.update_traces(line={"width": 2.2})
        theme.style_fig(fig, height=340)
    elif genre == "area":
        fig = px.area(frame, x=x, y=y, color=couleur, color_discrete_sequence=palette)
        theme.style_fig(fig, height=340)
    else:
        fig = px.scatter(frame, x=x, y=y, color=couleur, color_discrete_sequence=palette)
        theme.style_fig(fig, height=340)

    if spec.get("title"):
        fig.update_layout(
            title={"text": spec["title"], "x": 0, "xanchor": "left", "y": 0.98},
            title_font={"family": "Archivo, sans-serif", "size": 15, "color": theme.tokens["text"]},
        )
        if genre != "map":
            fig.update_layout(margin={"l": 8, "r": 8, "t": 44, "b": 6})
    return fig


# ---------------------------------------------------------------------------
# Rendu d'un echange
# ---------------------------------------------------------------------------
def _meta_html(meta: dict[str, Any]) -> str:
    """Une ligne de faits sur la reponse : etapes, outils, duree, cout, modele."""
    parties = [
        f"{meta['turns']} étape{'s' if meta['turns'] > 1 else ''}",
        f"{meta['tool_calls']} appel{'s' if meta['tool_calls'] > 1 else ''} d'outil",
        f"{meta['elapsed_s']:.1f} s".replace(".", ","),
    ]
    if meta.get("cost_usd") is not None:
        parties.append(f"{meta['cost_usd']:.3f} $".replace(".", ","))
    if meta.get("model"):
        parties.append(f"modèle {html.escape(meta['model'])}")
    return f'<p class="turn-meta">{", ".join(parties)}</p>'


def _question_html(question: str) -> str:
    return f'<div class="turn-q" role="heading" aria-level="2">{html.escape(question)}</div>'


def _render_step(index: int, step: dict[str, Any]) -> None:
    libelle = TOOL_LABELS.get(step["name"], step["name"])
    arguments = step.get("arguments", {})
    precision = arguments.get("intent") or arguments.get("title") or arguments.get("table") or ""
    etat = "err" if step["is_error"] else "ok"
    st.markdown(
        f'<div class="step {etat}"><span class="step-n">{index}</span>'
        f'<span class="step-label">{html.escape(libelle)}</span>'
        f'<span class="step-detail">{html.escape(precision)}</span>'
        f'<span class="step-time">{step["elapsed_ms"]:.0f} ms</span></div>',
        unsafe_allow_html=True,
    )
    sql = arguments.get("sql")
    if sql:
        st.code(sql.strip(), language="sql", wrap_lines=True)
    if step["is_error"]:
        st.caption(f"Erreur renvoyée à l'agent, qui a corrigé sa requête : {step['content'][:300]}")
    else:
        artefact: Artifact | None = step.get("artifact")
        if artefact is not None and artefact.frame is not None and artefact.kind != "chart":
            st.dataframe(
                artefact.frame.head(50),
                hide_index=True,
                width="stretch",
                height=min(38 * (min(len(artefact.frame), 50) + 1) + 4, 300),
            )


def _render_figures(turn: dict[str, Any], theme: Theme, cle: str) -> None:
    for rang, step in enumerate(turn.get("steps", [])):
        artefact = step.get("artifact")
        if artefact is not None and artefact.kind == "chart" and not step["is_error"]:
            fig = figure_for(artefact, theme)
            if fig is not None:
                # La meme question posee deux fois donne deux fois la meme figure.
                st.plotly_chart(
                    fig,
                    width="stretch",
                    config=theme.chart_config(),
                    key=f"figure_{cle}_{rang}",
                )


def _bouton_globe(turn: dict[str, Any], vers_globe: Callable[[dict], None], cle: str) -> None:
    """Le bouton qui montre sur le globe les avions et les lieux de la réponse."""
    import couches

    tables = [
        step["artifact"].frame
        for step in turn.get("steps", [])
        if not step["is_error"]
        and step.get("artifact") is not None
        and step["artifact"].frame is not None
    ]
    cibles = couches.cibles_copilote(tables, turn["question"])
    if cibles is not None:
        n_avions, n_lieux = len(cibles["avions"]), len(cibles["points"])
        parties = []
        if n_avions:
            parties.append(f"{n_avions} avion{'s' if n_avions > 1 else ''}")
        if n_lieux:
            parties.append(f"{n_lieux} lieu{'x' if n_lieux > 1 else ''}")
        if st.button(
            f"Voir sur le globe ({' et '.join(parties)})",
            key=f"globe_{cle}",
            icon=":material/public:",
        ):
            vers_globe(cibles)


def _render_demarche(turn: dict[str, Any]) -> None:
    """Les requêtes et le raisonnement, repliés sous la réponse."""
    n = len(turn.get("steps", []))
    with st.expander(f"Comment cette réponse a été obtenue ({n} action{'s' if n > 1 else ''})"):
        if turn.get("thinking"):
            st.markdown(
                '<div class="thinking-label">Raisonnement résumé</div>',
                unsafe_allow_html=True,
            )
            st.markdown(
                f'<div class="thinking">{html.escape(turn["thinking"][:3000])}</div>',
                unsafe_allow_html=True,
            )
        for i, step in enumerate(turn.get("steps", []), start=1):
            if step.get("note"):
                st.caption(step["note"])
            _render_step(i, step)


def render_turn(
    turn: dict[str, Any],
    theme: Theme,
    vers_globe: Callable[[dict], None] | None = None,
    cle: str = "",
) -> None:
    """Un echange relu : la question en intertitre, la reponse signee, la demarche repliee.

    `vers_globe` recoit les avions et les lieux de la reponse (deja filtres
    par `couches.cibles_copilote`) : la page Radar les surligne sur le globe.
    """
    st.markdown(_question_html(turn["question"]), unsafe_allow_html=True)

    if turn.get("error"):
        st.markdown(
            f'<div class="turn-error">{html.escape(turn["error"])}</div>',
            unsafe_allow_html=True,
        )
    if turn.get("answer"):
        st.markdown(BYLINE, unsafe_allow_html=True)
        st.markdown(turn["answer"])

    _render_figures(turn, theme, cle)
    if vers_globe is not None and not turn.get("error"):
        _bouton_globe(turn, vers_globe, cle)
    if turn.get("meta"):
        st.markdown(_meta_html(turn["meta"]), unsafe_allow_html=True)
    if turn.get("steps") or turn.get("thinking"):
        _render_demarche(turn)


def _run_question(question: str, agent: CopilotAgent) -> dict[str, Any]:
    """Execute une question en affichant la progression en direct.

    L'affichage en direct est ephemere : une fois la reponse obtenue, la
    page est rejouee et l'echange est rendu depuis l'etat de session, avec
    ses graphes et sa demarche repliee. Le direct sert a voir l'agent
    travailler ; l'etat final sert a lire.
    """
    tour: dict[str, Any] = {"question": question, "steps": [], "thinking": ""}
    historique = st.session_state.setdefault("copilot_messages", [])

    st.markdown(_question_html(question), unsafe_allow_html=True)

    with st.container():
        statut = st.status("Claude lit la question", expanded=True)
        zone_texte = st.empty()
        tampon, en_cours = "", {}

        for evenement in agent.run(question, historique):
            if isinstance(evenement, TextDelta):
                tampon += evenement.text
                zone_texte.markdown(tampon + " ▍")
            elif isinstance(evenement, ThinkingDelta):
                tour["thinking"] += evenement.text
            elif isinstance(evenement, ToolCall):
                libelle = TOOL_LABELS.get(evenement.name, evenement.name)
                intention = evenement.arguments.get("intent") or evenement.arguments.get(
                    "title", ""
                )
                en_cours[evenement.tool_id] = {
                    "name": evenement.name,
                    "arguments": evenement.arguments,
                    "note": tampon.strip(),
                }
                tampon = ""
                zone_texte.empty()
                statut.update(label=f"{libelle} : {intention}" if intention else libelle)
                with statut:
                    st.markdown(f"**{libelle}** {html.escape(intention)}")
                    if evenement.arguments.get("sql"):
                        st.code(evenement.arguments["sql"].strip(), language="sql")
            elif isinstance(evenement, ToolResult):
                etape = en_cours.pop(evenement.tool_id, {"name": evenement.name, "arguments": {}})
                resultat = evenement.outcome
                etape.update(
                    content=resultat.content,
                    is_error=resultat.is_error,
                    artifact=resultat.artifact,
                    elapsed_ms=resultat.elapsed_ms,
                )
                tour["steps"].append(etape)
                with statut:
                    if resultat.is_error:
                        st.caption("Erreur renvoyée à l'agent pour correction.")
                    elif resultat.artifact is not None and resultat.artifact.frame is not None:
                        n = len(resultat.artifact.frame)
                        st.caption(
                            f"{n} ligne{'s' if n > 1 else ''} en {resultat.elapsed_ms:.0f} ms."
                        )
            elif isinstance(evenement, Finished):
                tour["answer"] = evenement.answer
                tour["meta"] = {
                    "turns": evenement.turns,
                    "tool_calls": evenement.tool_calls,
                    "elapsed_s": evenement.elapsed_s,
                    "cost_usd": evenement.cost_usd,
                    "model": evenement.model,
                }
                daily_spend().add("questions", evenement.cost_usd)
                statut.update(label="Réponse prête", state="complete", expanded=False)
                zone_texte.markdown(evenement.answer)
            elif isinstance(evenement, Failed):
                tour["error"] = evenement.message
                statut.update(label="Réponse interrompue", state="error", expanded=False)
    return tour


# ---------------------------------------------------------------------------
# La page du copilote
# ---------------------------------------------------------------------------
def page_copilot(
    database: Path,
    dbt_dir: Path,
    theme: Theme,
    vers_globe: Callable[[dict], None] | None = None,
) -> None:
    turns: list[dict] = st.session_state.setdefault("copilot_turns", [])
    actif = agent_available()

    st.markdown(
        """
        <div class="page-head">
          <div class="page-title" role="heading" aria-level="1">Posez une question
          sur le trafic aérien</div>
          <p class="page-lede">Claude lit la description des tables, écrit la requête SQL,
          l'exécute sur l'entrepôt en lecture seule, puis répond en citant les chiffres
          obtenus. Sous chaque réponse, les requêtes exécutées restent consultables.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Quota, modele et remise a zero sous le titre, et non dans une barre
    # laterale : ce sont des informations sur la conversation, lues avec elle.
    restantes = max(0, SESSION_LIMIT - len(turns))
    pluriel = "s" if restantes > 1 else ""
    infos, action = st.columns([5, 1], vertical_alignment="center")
    with infos:
        st.markdown(
            f'<p class="copilote-quota">{restantes} question{pluriel} restante{pluriel} '
            f"dans cette session, {daily_quota().remaining()} aujourd'hui sur la démo.</p>",
            unsafe_allow_html=True,
        )
    with action:
        if turns and st.button("Nouvelle conversation", type="tertiary", key="copilote_raz"):
            for cle in ("copilot_turns", "copilot_messages"):
                st.session_state.pop(cle, None)
            st.rerun()

    if not actif:
        st.markdown(
            """
            <div class="page-note"><b>Le copilote n'est pas activé sur ce déploiement.</b>
            Aucune clé d'API Anthropic n'y est configurée. Le reste du tableau de bord
            fonctionne normalement. Pour l'activer, ajoutez <code>ANTHROPIC_API_KEY</code>
            aux secrets de l'application, ou lancez en local
            <code>skytrace ask "votre question"</code>.</div>
            """,
            unsafe_allow_html=True,
        )

    question = None
    if not turns:
        st.markdown('<p class="list-label">Exemples de questions</p>', unsafe_allow_html=True)
        colonnes = st.columns(2, gap="large")
        for i, (titre, texte) in enumerate(SUGGESTIONS):
            with colonnes[i % 2]:
                if st.button(
                    f"**{titre}** {texte}",
                    key=f"suggestion_{i}",
                    width="stretch",
                    disabled=not actif,
                ):
                    question = texte

    for i, turn in enumerate(turns):
        render_turn(turn, theme, vers_globe, cle=str(i))

    # Posee a la racine, la saisie s'epingle en bas et Streamlit fait defiler la
    # page jusqu'a elle : utile pour suivre une conversation, mais une page sans
    # question s'ouvrait alors titre cache. Dans un bloc, elle reste a sa place.
    hote = st if turns else st.container()
    saisie = hote.chat_input(
        "Votre question sur le trafic aérien"
        if actif
        else "Copilote non activé sur ce déploiement",
        disabled=not actif or len(turns) >= SESSION_LIMIT,
        max_chars=500,
    )
    question = saisie or question
    if not question:
        if turns and len(turns) >= SESSION_LIMIT:
            st.info("Limite de questions atteinte pour cette session de démonstration.")
        return

    if not daily_quota().try_consume():
        st.warning("Le plafond quotidien de la démonstration est atteint. Revenez demain.")
        return

    agent = CopilotAgent(
        toolbox(str(database), str(dbt_dir), warehouse_epoch(database)),
        client=anthropic_client(),
    )
    turns.append(_run_question(question, agent))
    st.rerun()


# ---------------------------------------------------------------------------
# Briefing horaire (page Radar)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner=False, max_entries=8)
def cached_briefing(snapshot_key: str, database: str) -> dict[str, Any]:
    """Un briefing par releve : au plus un appel au modele par heure, toutes sessions confondues.

    Une exception n'est PAS mise en cache par Streamlit : un echec passager
    sera retente au rendu suivant au lieu d'etre fige pour une heure.
    """
    from skytrace.agent.briefing import collect_facts, write_briefing
    from skytrace.agent.sql import Sandbox

    _ = snapshot_key
    briefing = write_briefing(collect_facts(Sandbox(Path(database))), client=anthropic_client())
    daily_spend().add("briefings", briefing.cost_usd)
    return asdict(briefing)


def render_briefing(database: Path, snapshot_key: str) -> None:
    if not agent_available() or os.environ.get("SKYTRACE_BRIEFING", "1") == "0":
        return
    with attente("Claude rédige la lecture du relevé"):
        briefing = cached_briefing(snapshot_key, str(database))

    points = "".join(
        '<div class="brief-point">'
        f"<dt>{html.escape(p['etiquette'])}</dt>"
        f'<dd><span class="v">{html.escape(p["chiffre"])}</span>{html.escape(p["texte"])}</dd>'
        "</div>"
        for p in briefing["points"]
    )
    vigilance = (
        f'<p class="brief-note">À garder en tête : {html.escape(briefing["vigilance"])}</p>'
        if briefing.get("vigilance")
        else ""
    )
    st.markdown(
        f"""
        <section class="brief">
          <div>
            <p class="byline">Lecture rédigée par Claude, à partir de six requêtes SQL fixes
            sur le relevé du {html.escape(snapshot_key)} UTC</p>
            <div class="brief-title" role="heading" aria-level="2">{html.escape(briefing["titre"])}</div>
            <p class="brief-lede">{html.escape(briefing["resume"])}</p>
            {vigilance}
          </div>
          <dl class="brief-points">{points}</dl>
        </section>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# « Expliquer ce graphique » (sous chaque graphique)
# ---------------------------------------------------------------------------
#: Lectures gardées en mémoire, toutes sessions confondues.
LECTURES_MAX = 300


@st.cache_resource(show_spinner=False)
def lectures() -> dict[str, dict[str, Any]]:
    """Lectures déjà rédigées, par graphique ET par données.

    Deux visiteurs devant le même graphique, sur les mêmes données, partagent
    la même lecture : un seul appel au modèle par graphique et par mise à
    jour de l'entrepôt, quel que soit le nombre de clics.
    """
    return {}


def render_lecture(figure: Any, cle: str, titre: str) -> None:
    """Le bouton sous un graphique, puis les trois lignes de lecture une fois demandées."""
    if not agent_available() or os.environ.get("SKYTRACE_LECTURE", "1") == "0":
        return
    from skytrace.agent.lecture import donnees_de_la_figure, empreinte, expliquer

    donnees = donnees_de_la_figure(figure, titre)
    if not donnees["series"]:
        return
    identifiant = f"{cle}:{empreinte(donnees)}"
    ouvertes = st.session_state.setdefault("lectures_ouvertes", set())
    if identifiant not in ouvertes:
        if not st.button(
            "Expliquer ce graphique",
            key=f"lecture_{cle}",
            type="tertiary",
            help="Trois lignes rédigées par Claude d'après les données exactes du graphique.",
        ):
            return
        ouvertes.add(identifiant)

    memoire = lectures()
    if identifiant not in memoire:
        # Une lecture nouvelle compte dans le plafond du jour du copilote.
        if not daily_quota().try_consume():
            st.caption("Plafond de lectures du jour atteint sur la démo. Revenez demain.")
            return
        try:
            with attente("Claude lit le graphique"):
                memoire[identifiant] = expliquer(donnees, client=anthropic_client())
            daily_spend().add("lectures", memoire[identifiant].get("cout_usd"))
        except Exception:  # noqa: BLE001 - une lecture manquée ne casse pas la page
            ouvertes.discard(identifiant)
            st.caption("Lecture indisponible pour le moment.")
            return
        while len(memoire) > LECTURES_MAX:
            memoire.pop(next(iter(memoire)))

    lecture = memoire[identifiant]
    if not lecture["lignes"]:
        st.caption("Aucune phrase n'a passé la vérification des chiffres : rien à afficher.")
        return
    n = lecture["chiffres_verifies"]
    note = (
        f"{n} chiffre{'s' if n > 1 else ''} vérifié{'s' if n > 1 else ''} contre les "
        "données du graphique"
        if n
        else "Aucun chiffre cité"
    )
    if lecture["retirees"]:
        note += f" ; {lecture['retirees']} phrase(s) retirée(s), un chiffre n'y était pas justifié"
    points = "".join(f"<li>{html.escape(ligne)}</li>" for ligne in lecture["lignes"])
    st.markdown(
        '<div class="lecture">'
        '<p class="byline">Lecture rédigée par Claude, d’après les '
        f"{lecture['points']} points du graphique</p>"
        f"<ul>{points}</ul>"
        f'<p class="lecture-note">{html.escape(note)}.</p>'
        "</div>",
        unsafe_allow_html=True,
    )
