"""La page Architecture : le schéma, les garanties du copilote et son évaluation."""

from __future__ import annotations

import json
from typing import Any

import pandas as pd
import streamlit as st

import client
from skytrace.config import PROJECT_ROOT


def _latest_eval() -> dict[str, Any] | None:
    chemin = PROJECT_ROOT / "evals" / "resultats" / "latest.json"
    if not chemin.exists():
        return None
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def page_architecture() -> None:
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
    st.markdown(
        f'<div class="arch-wrap">{client.lire("architecture.svg")}</div>', unsafe_allow_html=True
    )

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
    _render_evaluation()


def _render_evaluation() -> None:
    """Le dernier rapport publié, ou à défaut les questions du jeu."""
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
