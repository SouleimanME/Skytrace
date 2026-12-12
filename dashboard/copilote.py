"""Pages IA du tableau de bord : copilote, briefing horaire, architecture.

Ce module ne contient que de l'AFFICHAGE. Toute la logique - bac a sable
SQL, outils, boucle agent, quotas, evaluation - vit dans `skytrace.agent`,
testee sans Streamlit. Le theme (jetons de couleur, mise en forme Plotly) est
recu du tableau de bord plutot que redefini : une seule source de verite pour
l'apparence.
"""

from __future__ import annotations

import html
import json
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
    texte = f"{valeur:,.{decimales}f}".replace(",", " ").replace(".", ",")
    return texte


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

    if vers_globe is not None and not turn.get("error"):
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

    if turn.get("meta"):
        st.markdown(_meta_html(turn["meta"]), unsafe_allow_html=True)

    if turn.get("steps") or turn.get("thinking"):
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
# Page : copilote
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
    with st.spinner("Rédaction de la lecture du relevé"):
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
            with st.spinner("Lecture du graphique"):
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


# ---------------------------------------------------------------------------
# Page : architecture
# ---------------------------------------------------------------------------
ARCHITECTURE_SVG = """
<svg class="arch" viewBox="0 0 1100 440" xmlns="http://www.w3.org/2000/svg" role="img"
     aria-label="Architecture de SkyTrace, des sources de données aux usages">
  <defs>
    <marker id="fl" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7"
            orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--muted)"/></marker>
    <marker id="fl-ia" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7"
            orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="var(--ai)"/></marker>
  </defs>
  <style>
    .b{fill:var(--raised);stroke:var(--ink);stroke-width:1}
    .ia{fill:var(--raised);stroke:var(--ai);stroke-width:1.6}
    .t{font:600 14px Archivo,sans-serif;fill:var(--ink)}
    .t-ia{font:600 14px Archivo,sans-serif;fill:var(--ai)}
    .s{font:400 12px Archivo,sans-serif;font-stretch:85%;fill:var(--muted)}
    .k{font:600 13px Archivo,sans-serif;font-stretch:112%;fill:var(--ink)}
    .rule{stroke:var(--ink);stroke-width:1}
    .l{stroke:var(--muted);stroke-width:1.2;fill:none;marker-end:url(#fl)}
    .l-ia{stroke:var(--ai);stroke-width:1.4;fill:none;marker-end:url(#fl-ia)}
  </style>
  <text class="k" x="20" y="22">Sources</text>
  <text class="k" x="250" y="22">Collecte et lac</text>
  <text class="k" x="500" y="22">Transformation</text>
  <text class="k" x="760" y="22">Usages</text>
  <line class="rule" x1="20" y1="32" x2="210" y2="32"/>
  <line class="rule" x1="250" y1="32" x2="460" y2="32"/>
  <line class="rule" x1="500" y1="32" x2="720" y2="32"/>
  <line class="rule" x1="760" y1="32" x2="1080" y2="32"/>

  <rect class="b" x="20" y="48" width="190" height="52" rx="2"/>
  <text class="t" x="34" y="70">OpenSky Network</text><text class="s" x="34" y="88">positions ADS-B, OAuth2</text>
  <rect class="b" x="20" y="110" width="190" height="52" rx="2"/>
  <text class="t" x="34" y="132">OurAirports</text><text class="s" x="34" y="150">48 000 aérodromes</text>
  <rect class="b" x="20" y="172" width="190" height="52" rx="2"/>
  <text class="t" x="34" y="194">Open-Météo</text><text class="s" x="34" y="212">qualité de l'air</text>
  <rect class="b" x="20" y="234" width="190" height="52" rx="2"/>
  <text class="t" x="34" y="256">OpenFlights</text><text class="s" x="34" y="274">compagnies aériennes</text>

  <rect class="b" x="250" y="78" width="210" height="76" rx="2"/>
  <text class="t" x="264" y="104">Collecteur Python</text>
  <text class="s" x="264" y="122">httpx, reprises, budget de quota</text>
  <text class="s" x="264" y="138">GitHub Actions, chaque heure</text>
  <rect class="b" x="250" y="178" width="210" height="76" rx="2"/>
  <text class="t" x="264" y="204">Lac bronze</text>
  <text class="s" x="264" y="222">Parquet zstd partitionné</text>
  <text class="s" x="264" y="238">Cloudflare R2, immuable</text>

  <rect class="b" x="500" y="48" width="220" height="238" rx="2"/>
  <text class="t" x="514" y="74">dbt et DuckDB</text>
  <text class="s" x="514" y="100">staging : typage, nettoyage</text>
  <text class="s" x="514" y="118">intermediate : dédoublonnage,</text>
  <text class="s" x="514" y="134">jointure spatiale</text>
  <text class="s" x="514" y="152">marts : modèle en étoile</text>
  <text class="s" x="514" y="182">table de faits incrémentale</text>
  <text class="s" x="514" y="200">tests de qualité à chaque build</text>
  <text class="s" x="514" y="218">classifieur scikit-learn</text>
  <text class="s" x="514" y="236">Dagster en local</text>

  <rect class="b" x="760" y="48" width="320" height="64" rx="2"/>
  <text class="t" x="774" y="74">Tableau de bord Streamlit</text>
  <text class="s" x="774" y="94">carte deck.gl, trafic, flotte, analyse</text>

  <rect class="ia" x="760" y="130" width="320" height="96" rx="2"/>
  <text class="t-ia" x="774" y="156">Copilote Claude</text>
  <text class="s" x="774" y="176">boucle d'outils, SQL en lecture seule</text>
  <text class="s" x="774" y="194">graphiques, démarche consultable</text>
  <text class="s" x="774" y="212">quotas, jeu d'évaluation</text>

  <rect class="ia" x="760" y="244" width="150" height="62" rx="2"/>
  <text class="t-ia" x="774" y="270">Lecture du relevé</text>
  <text class="s" x="774" y="290">sortie JSON structurée</text>
  <rect class="ia" x="930" y="244" width="150" height="62" rx="2"/>
  <text class="t-ia" x="944" y="270">Serveur MCP</text>
  <text class="s" x="944" y="290">Claude Desktop et Code</text>

  <path class="l" d="M210 74 C230 74 230 116 248 116"/>
  <path class="l" d="M210 136 C230 136 230 120 248 120"/>
  <path class="l" d="M210 198 C230 198 230 124 248 124"/>
  <path class="l" d="M210 260 C230 260 230 128 248 128"/>
  <path class="l" d="M355 154 L355 176"/>
  <path class="l" d="M460 216 L498 188"/>
  <path class="l" d="M720 80 L758 80"/>
  <path class="l-ia" d="M720 178 L758 178"/>
  <path class="l-ia" d="M720 248 C740 248 740 274 758 274"/>
  <path class="l-ia" d="M720 278 H734 Q742 278 742 286 V318 Q742 326 750 326 H997 Q1005 326 1005 318 V308"/>

  <line class="rule" x1="20" y1="350" x2="1080" y2="350"/>
  <text class="k" x="20" y="376">Garanties communes</text>
  <text class="s" x="20" y="400">Lecture seule de bout en bout. Aucun accès aux fichiers depuis l'agent. Requêtes
  analysées par le parseur de DuckDB. Délais et plafonds de lignes.</text>
  <text class="s" x="20" y="420">Cache de prompt, repli serveur en cas d'indisponibilité, coût affiché pour
  chaque question, surveillance externe de la collecte.</text>
</svg>
"""


def _latest_eval() -> dict[str, Any] | None:
    chemin = PROJECT_ROOT / "evals" / "resultats" / "latest.json"
    if not chemin.exists():
        return None
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def page_architecture(theme: Theme) -> None:
    _ = theme
    st.markdown(
        """
        <div class="page-head">
          <div class="page-title" role="heading" aria-level="1">Comment SkyTrace
          est construit</div>
          <p class="page-lede">Un pipeline de données d'abord : collecte horaire, lac
          immuable, modèles dbt testés. Le copilote vient ensuite, et ne lit que les tables
          finales, documentées pour les humains comme pour le modèle.</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.markdown(f'<div class="arch-wrap">{ARCHITECTURE_SVG}</div>', unsafe_allow_html=True)

    gauche, droite = st.columns(2, gap="large")
    with gauche:
        st.markdown(
            """
            <div class="panel">
              <div class="panel-title" role="heading" aria-level="2">Ce que l'agent peut
              faire, et rien de plus</div>
              <ul>
                <li><b>Quatre outils</b> : requête SQL, graphique, lecture d'une table, état
                du pipeline, avec des schémas stricts côté API.</li>
                <li><b>Quatre verrous sur le SQL</b> : une seule instruction SELECT vérifiée
                par le parseur de DuckDB, une connexion en lecture seule sans accès aux
                fichiers ni au réseau, un délai et un plafond de lignes, et un processus
                à part, borné en mémoire et sans aucune clé.</li>
                <li><b>Aucun chiffre inventé</b> : la consigne l'interdit, et chaque requête
                exécutée reste consultable sous la réponse.</li>
                <li><b>Un coût suivi</b> : cache de prompt, effort de raisonnement réglé,
                quotas par session et par jour, coût affiché à chaque réponse.</li>
              </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with droite:
        st.markdown(
            """
            <div class="panel">
              <div class="panel-title" role="heading" aria-level="2">Interroger l'entrepôt
              depuis Claude (MCP)</div>
              <p>Les mêmes outils, avec les mêmes verrous, sont exposés en serveur Model
              Context Protocol. Claude Code ou Claude Desktop interrogent alors les tables
              directement :</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        st.code("claude mcp add skytrace -- skytrace mcp", language="bash", wrap_lines=True)
        st.code(
            'skytrace ask "Quelle compagnie domine le ciel européen ce soir ?" -v',
            language="bash",
            wrap_lines=True,
        )

    st.markdown(
        '<div class="section-title" role="heading" aria-level="2">Évaluation de l\'agent</div>',
        unsafe_allow_html=True,
    )
    rapport = _latest_eval()
    if rapport:
        resume = rapport["summary"]
        a, b, c, d = st.columns(4)
        a.metric("Réussite", f"{resume['passed']}/{resume['cases']}")
        b.metric("Étapes moyennes", f"{resume['mean_turns']}".replace(".", ","))
        c.metric("Durée moyenne", f"{resume['mean_seconds']} s".replace(".", ","))
        d.metric(
            "Coût du jeu complet",
            f"{resume['cost_usd']} $".replace(".", ",") if resume.get("cost_usd") else "n. d.",
        )
        lignes = pd.DataFrame(rapport["results"])[
            ["id", "passed", "expected", "turns", "tool_calls", "elapsed_s", "detail"]
        ]
        st.dataframe(lignes, hide_index=True, width="stretch")
        st.caption(
            f"Modèle `{resume['model']}`, effort `{resume['effort']}`, "
            f"exécuté le {resume['started_at'][:16].replace('T', ' ')} UTC."
        )
    else:
        st.caption(
            "Chaque question du jeu `evals/cas.yaml` est posée à l'agent, puis confrontée à "
            "une requête SQL de référence exécutée sur le même entrepôt : notation "
            "déterministe, sans modèle juge. Lancer `skytrace agent-eval` publie ici le "
            "dernier rapport."
        )
        try:
            from skytrace.agent.evals import load_cases

            cas = load_cases(PROJECT_ROOT / "evals" / "cas.yaml")
            st.dataframe(
                pd.DataFrame(
                    [{"cas": c.id, "question": c.question, "notation": c.attendu} for c in cas]
                ),
                hide_index=True,
                width="stretch",
            )
        except Exception:  # noqa: BLE001, S110 - un jeu illisible n'empeche pas la page
            pass
