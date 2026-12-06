"""Page « Données ouvertes » : télécharger, comprendre, interroger.

Tout ce qui est logique (liste des tables, base isolée, export, débit) vit
dans `skytrace.donnees_ouvertes`, testé sans navigateur. Ce module ne fait
que l'afficher.
"""

from __future__ import annotations

import html
import tempfile
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from skytrace import donnees_ouvertes as ouvert
from skytrace.agent.sql import QueryFailedError, Sandbox, UnsafeQueryError

#: Requêtes par session de navigateur. Au-delà, la console se tait jusqu'au
#: rechargement ; le seau partagé (`LIMITEUR`) borne, lui, l'ensemble.
REQUETES_PAR_SESSION = 40
LIGNES_MAX = 500
DELAI_S = 5.0

EXEMPLES = {
    "Couverture par continent": (
        "select continent,\n"
        "       round(median(appareils), 1) as appareils_medians,\n"
        "       count(distinct zone) as zones\n"
        "from fct_open_zone_hourly\n"
        "group by continent\n"
        "order by appareils_medians desc"
    ),
    "Types les plus vus": (
        "select type_code, count(distinct hex) as appareils\n"
        "from fct_open_positions\n"
        "where type_code is not null\n"
        "group by type_code\n"
        "order by appareils desc\n"
        "limit 15"
    ),
    "Aéroports africains desservis": (
        "select iso_country, count(*) as aeroports\n"
        "from dim_airport\n"
        "where continent = 'AF' and has_scheduled_service\n"
        "group by iso_country\n"
        "order by aeroports desc\n"
        "limit 15"
    ),
}


@st.cache_resource(show_spinner=False)
def _limiteur() -> ouvert.Limiteur:
    # Rafale de 30 requêtes, puis une toutes les deux secondes, tous
    # visiteurs confondus.
    return ouvert.Limiteur(capacite=30, par_minute=30)


@st.cache_resource(show_spinner="Préparation des tables ouvertes…", max_entries=2)
def _base(entrepot: str, version: int) -> tuple[str, dict[str, int]]:
    """La base isolée de cette version de l'entrepôt (sa date de modification)."""
    dossier = Path(tempfile.gettempdir()) / "skytrace-ouvert"
    cible = dossier / f"ouvert-{version}.duckdb"
    comptes = ouvert.construire_base(Path(entrepot), cible)
    for ancien in dossier.glob("ouvert-*.duckdb"):
        if ancien != cible:
            ancien.unlink(missing_ok=True)
    return str(cible), comptes


@st.cache_data(show_spinner=False, max_entries=8)
def _export(base: str, nom: str, format_: str) -> bytes:
    return ouvert.exporter(Path(base), nom, format_)


@st.cache_data(show_spinner=False, max_entries=16)
def _lire(base: str, sql: str, params: tuple = ()) -> pd.DataFrame:
    """Lectures du code de la page (pas du visiteur) sur la base isolée."""
    import duckdb

    with duckdb.connect(base, read_only=True, config={"enable_external_access": False}) as c:
        c.execute("SET TimeZone = 'UTC'")
        return c.execute(sql, list(params)).df()


def page_donnees(entrepot: Path, dbt_project_dir: Path, theme, graphique: Callable) -> None:
    st.markdown(
        """
        <div class="page-head">
          <div class="page-title" role="heading" aria-level="1">Données ouvertes</div>
          <p class="page-lede">Les tables que SkyTrace a le droit de republier, avec leur
          dictionnaire, en téléchargement et en SQL. Les positions OpenSky qui nourrissent
          le radar n'y figurent pas : leurs conditions d'utilisation interdisent de les
          redistribuer. Le relevé ouvert vient d'adsb.lol, un réseau de récepteurs bénévoles
          qui publie ses données sous licence ODbL.</p>
        </div>
        <div class="page-note"><b>Licence.</b> Les tables adsb.lol et OpenFlights sont
        sous <a href="https://opendatacommons.org/licenses/odbl/1-0/">Open Database
        License</a> : vous pouvez les réutiliser, à condition de citer la source et de
        publier sous la même licence toute base qui en dérive. Les aérodromes OurAirports
        sont dans le domaine public.</div>
        """,
        unsafe_allow_html=True,
    )

    if not entrepot.exists():
        st.info("L'entrepôt de la démo n'est pas encore disponible. Revenez dans un instant.")
        return
    base, comptes = _base(str(entrepot), entrepot.stat().st_mtime_ns)

    _couverture(base, comptes, theme, graphique)
    _tables(base, comptes, dbt_project_dir)
    _console(base, comptes)


# ---------------------------------------------------------------------------
# Couverture
# ---------------------------------------------------------------------------
def _couverture(base: str, comptes: dict[str, int], theme, graphique: Callable) -> None:
    st.markdown(
        '<div class="section-title" role="heading" aria-level="2">'
        "Ce que voit un réseau bénévole</div>",
        unsafe_allow_html=True,
    )
    if not comptes.get("fct_open_zone_hourly"):
        st.caption("Le premier relevé ouvert n'a pas encore été publié.")
        return

    zones = _lire(
        base,
        "select zone, nom, continent, median(appareils) as appareils, "
        "count(*) as heures, max(heure) as dernier "
        "from fct_open_zone_hourly "
        "where heure > (select max(heure) from fct_open_zone_hourly) - interval 7 day "
        "group by all order by appareils",
    )
    t = theme.tokens
    afrique = zones["continent"] == "Afrique"
    fig = go.Figure(
        go.Bar(
            x=zones["appareils"],
            y=[f"{n} ({z})" for n, z in zip(zones["nom"], zones["zone"], strict=True)],
            orientation="h",
            marker_color=[t["accent"] if a else t["line_strong"] for a in afrique],
            customdata=zones[["continent", "heures"]],
            hovertemplate=(
                "%{y}<br>%{x:.0f} appareils en médiane<br>%{customdata[0]}, "
                "%{customdata[1]} relevés<extra></extra>"
            ),
        )
    )
    theme.style_fig(fig, height=max(320, 26 * len(zones)))
    fig.update_layout(
        xaxis_title="Appareils visibles dans un rayon de 250 milles nautiques (médiane horaire)",
        yaxis_title=None,
        showlegend=False,
    )

    par_continent = zones.groupby("continent")["appareils"].median()
    if "Afrique" in par_continent and len(par_continent) > 1:
        reste = zones.loc[~afrique, "appareils"].median()
        st.markdown(
            f"Sur les sept derniers jours, une zone africaine compte en médiane "
            f"**{par_continent['Afrique']:.0f}** appareils visibles, contre "
            f"**{reste:.0f}** ailleurs. Le trou n'est pas dans le ciel, il est dans le "
            "réseau : peu de récepteurs bénévoles au sol, donc peu d'avions entendus. "
            "Le combler demande l'ADS-B par satellite, payant chez tous les fournisseurs."
        )
    graphique(fig, "ouvert_couverture", "Appareils visibles par zone, réseau adsb.lol")


# ---------------------------------------------------------------------------
# Tables et dictionnaire
# ---------------------------------------------------------------------------
def _tables(base: str, comptes: dict[str, int], dbt_project_dir: Path) -> None:
    st.markdown(
        '<div class="section-title" role="heading" aria-level="2">Tables</div>',
        unsafe_allow_html=True,
    )
    docs = ouvert.dictionnaire(dbt_project_dir)
    st.caption("Téléchargement : la table entière, telle que publiée à la dernière collecte.")
    for t in ouvert.TABLES:
        lignes = comptes.get(t.nom)
        doc = docs.get(t.nom, {})
        st.markdown(
            f"""
            <div class="panel">
              <div class="panel-title" role="heading" aria-level="3">{html.escape(t.titre)}
              <code>{html.escape(t.nom)}</code></div>
              <p>{html.escape(t.resume)}</p>
              <p>Source : <a href="{html.escape(t.source_url)}">{html.escape(t.source)}</a>.
              Licence : <a href="{html.escape(t.licence_url)}">{html.escape(t.licence)}</a>.
              À citer : « {html.escape(t.attribution)} ».
              {f"{lignes:,} lignes.".replace(",", " ") if lignes else "Pas encore publiée."}
              </p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if not lignes:
            continue

        parquet, csv, _ = st.columns([1, 1, 2])
        with parquet:
            st.download_button(
                "Parquet",
                icon=":material/download:",
                data=lambda nom=t.nom: _export(base, nom, "parquet"),
                file_name=f"{t.nom}.parquet",
                mime="application/vnd.apache.parquet",
                key=f"ouvert_parquet_{t.nom}",
                on_click="ignore",
            )
        with csv:
            if t.csv:
                st.download_button(
                    "CSV",
                    icon=":material/download:",
                    data=lambda nom=t.nom: _export(base, nom, "csv"),
                    file_name=f"{t.nom}.csv",
                    mime="text/csv",
                    key=f"ouvert_csv_{t.nom}",
                    on_click="ignore",
                )
            else:
                st.caption("CSV trop lourd : Parquet seul.")

        with st.expander("Dictionnaire des colonnes"):
            descriptions = doc.get("colonnes", {})
            dictionnaire = pd.DataFrame(
                [
                    {"Colonne": nom, "Type": type_, "Signification": descriptions.get(nom, "")}
                    for nom, type_ in ouvert.colonnes(Path(base), t.nom)
                ]
            )
            # Toutes les lignes visibles : un dictionnaire ne se lit pas par
            # une fenêtre de quatre lignes.
            st.dataframe(
                dictionnaire,
                hide_index=True,
                width="stretch",
                height=35 * (len(dictionnaire) + 1) + 3,
                column_config={"Signification": st.column_config.TextColumn(width="large")},
            )


# ---------------------------------------------------------------------------
# Console SQL
# ---------------------------------------------------------------------------
def _console(base: str, comptes: dict[str, int]) -> None:
    st.markdown(
        '<div class="section-title" role="heading" aria-level="2">Interroger en SQL</div>',
        unsafe_allow_html=True,
    )
    disponibles = ", ".join(f"<code>{html.escape(n)}</code>" for n in comptes) or "aucune"
    st.markdown(
        f"""
        <div class="page-note">Une requête <b>SELECT</b> (DuckDB) sur une base qui ne
        contient que les tables ouvertes : {disponibles}. Lecture seule, sans accès aux
        fichiers ni au réseau, {DELAI_S:.0f} secondes au plus, {LIGNES_MAX} lignes
        affichées.</div>
        """,
        unsafe_allow_html=True,
    )

    if "ouvert_sql" not in st.session_state:
        st.session_state["ouvert_sql"] = next(iter(EXEMPLES.values()))
    colonnes_exemples = st.columns(len(EXEMPLES))
    for colonne, (titre, requete) in zip(colonnes_exemples, EXEMPLES.items(), strict=True):
        with colonne:
            if st.button(titre, key=f"ouvert_exemple_{titre}", width="stretch"):
                st.session_state["ouvert_sql"] = requete

    with st.form("ouvert_console", border=False):
        sql = st.text_area("Requête", key="ouvert_sql", height=170, max_chars=4000)
        lancer = st.form_submit_button("Exécuter la requête", type="primary")
    if not lancer:
        return

    faites = st.session_state.get("ouvert_requetes", 0)
    if faites >= REQUETES_PAR_SESSION:
        st.warning(
            f"{REQUETES_PAR_SESSION} requêtes dans cette session : c'est le plafond. "
            "Téléchargez les tables pour aller plus loin, sans limite."
        )
        return
    if not _limiteur().prendre():
        st.warning("La console est très sollicitée. Réessayez dans quelques secondes.")
        return
    st.session_state["ouvert_requetes"] = faites + 1

    try:
        resultat = Sandbox(Path(base), max_rows=LIGNES_MAX, timeout_seconds=DELAI_S).run(sql)
    except UnsafeQueryError as exc:
        st.error(str(exc))
        return
    except QueryFailedError as exc:
        st.error(f"La requête a échoué. {exc}")
        return

    note = f"{resultat.row_count} ligne(s) en {resultat.elapsed_ms:.0f} ms"
    if resultat.truncated:
        note += f", limitées aux {LIGNES_MAX} premières"
    st.caption(note + ".")
    st.dataframe(resultat.frame, hide_index=True, width="stretch")
    st.download_button(
        "Télécharger ce résultat en CSV",
        data=resultat.frame.to_csv(index=False).encode("utf-8"),
        file_name="resultat.csv",
        mime="text/csv",
        key="ouvert_resultat_csv",
        on_click="ignore",
    )
