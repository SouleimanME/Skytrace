"""La prévision du trafic à 24 heures, et ce qu'elle valait les jours passés."""

from __future__ import annotations

import json

import duckdb
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from socle.entrepot import load
from socle.graphes import graphique, style_fig
from socle.texte import pourcent
from socle.theme import jetons, mode_nuit

#: Heures observees tracees avant la prevision : deux jours situent la courbe.
PREVISION_CONTEXTE_H = 48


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
        pourcent(modeles[retenu]["erreur_moyenne"]),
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
        fillcolor="rgba(120,170,230,0.16)" if mode_nuit() else "rgba(28,90,156,0.14)",
        line={"width": 0},
        hoverinfo="skip",
        name="plage habituelle (80 %)",
    )
    fig.add_scatter(
        x=points["heure"],
        y=points["normale"],
        name="normale des 4 semaines",
        line={"color": jetons()["dim"], "width": 1.3, "dash": "dot"},
        hovertemplate="%{y:,.0f}<extra>normale</extra>",
    )
    fig.add_scatter(
        x=observe["heure"],
        y=observe["en_vol"],
        name="observé",
        line={"color": jetons()["text"], "width": 1.8},
        hovertemplate="%{y:,.0f}<extra>observé</extra>",
    )
    fig.add_scatter(
        x=points["heure"],
        y=points["prevision"],
        name="prévision",
        line={"color": jetons()["blue"], "width": 2.2},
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
                "Erreur moyenne": pourcent(m["erreur_moyenne"]),
                **{s: pourcent(v) for s, v in zip(semaines, m["erreur_par_pli"], strict=False)},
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
            f"**{pourcent(r['erreur'])}** d'erreur en moyenne sur {int(r['heures'])} "
            f"heures-échéances, et l'observé est tombé dans la plage annoncée "
            f"**{pourcent(r['dans_plage'])}** du temps (80 % attendus)."
        )
    st.caption(texte)


LIBELLES_PREVISION = {
    "veille": "même heure la veille",
    "saisonniere": "normale des 4 semaines",
    "boosting": "gradient boosting",
}
