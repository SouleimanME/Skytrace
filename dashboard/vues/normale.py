"""Ce qui sort de l'ordinaire : le trafic comparé à sa normale, écarts et déroutements."""

from __future__ import annotations

import html

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from skytrace import habitudes, meteo
from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.texte import decimal, jour_lisible, nombre, pourcentage
from socle.theme import jetons
from vues.parcours import aeroports_commerciaux, itineraire

JOURS_SEMAINE = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

#: Au-delà, les candidats au déroutement ne sont pas tous recoupés avec leur
#: itinéraire publié : un appel par candidat, à une source gratuite.
DEROUTEMENTS_RECOUPES_MAX = 12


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
            f'<p class="habitude-phrase"><b>{nombre(comparaison.mesure)}</b> avions en vol '
            f"{quand}. {moment[0].upper() + moment[1:]}, il y en a d'habitude "
            f"<b>{nombre(comparaison.normale)}</b> ({pourcentage(comparaison.ecart)}) : "
            f"{verdict}, qui va de {nombre(comparaison.bas)} à {nombre(comparaison.haut)}."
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
                    f"{nombre(a['mesure'])} appareil{'s' if a['mesure'] > 1 else ''}, "
                    f"d'habitude {nombre(a['normale'])} "
                    f'<span class="{sens}">({pourcentage(a["ecart"])})</span></li>'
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
            f"{nombre(d['eloignement_km'])} km. Vu {d['jours']} jours sur "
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


#: Fenetre des ecarts listes : une semaine de jours complets. Un seul jour
#: laisserait la section vide la plupart du temps, ce qui est vrai mais
#: n'apprend rien ; une semaine montre le fonctionnement sans noyer la liste.
ECARTS_JOURS = 7

ECARTS_MAX = 6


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
            f"Sur les sept jours complets jusqu'au {jour_lisible(dernier)}, "
            + (
                f"{n} aéroports se sont nettement écartés de leur normale"
                if n > 1
                else "un aéroport s'est nettement écarté de sa normale"
            )
            + " des 28 jours précédents."
        )
    else:
        lede = (
            f"Sur les sept jours complets jusqu'au {jour_lisible(dernier)}, aucun "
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
            f"Le {jour_lisible(ligne.jour)} : {decimal(ligne.presence_moyenne)} appareils "
            f"par relevé dans son rayon, contre {decimal(ligne.presence_normale)} d'habitude."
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
        line={"color": jetons()["dim"], "width": 1.5, "dash": "dot"},
        hovertemplate="%{y:.1f}<extra>normale</extra>",
    )
    fig.add_scatter(
        x=serie["jour"],
        y=serie["presence_moyenne"],
        name="observé",
        line={"color": jetons()["text"], "width": 1.6},
        hovertemplate="%{y:.1f}<extra>observé</extra>",
    )
    inhabituels = serie[serie["est_inhabituel"]]
    fig.add_scatter(
        x=inhabituels["jour"],
        y=inhabituels["presence_moyenne"],
        mode="markers",
        name="écart retenu",
        marker={"color": jetons()["accent"], "size": 9},
        hovertemplate="%{y:.1f}<extra>écart retenu</extra>",
    )
    style_fig(fig, height=300)
    fig.update_layout(
        legend={"orientation": "h", "y": 1.12, "x": 0},
        yaxis_title="appareils par relevé",
        hovermode="x unified",
    )
    graphique(fig, "ecart_aeroport", "Présence autour de l'aéroport face à sa normale")
