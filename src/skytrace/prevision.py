"""Prévision du trafic mondial pour les 24 prochaines heures, jugée contre une référence naïve.

LA QUESTION. Combien d'avions seront en vol dans le monde, heure par heure,
d'ici demain à la même heure ? La mesure est celle du mode direct et de la
normale horaire : appareils hors sol, positions non périmées, relevés `world`.

TROIS MODÈLES, ET LE PLUS SIMPLE D'ABORD.

  * `veille` : la même heure, la veille. La référence naïve : un modèle qui
    ne la bat pas n'apporte rien.
  * `saisonniere` : la médiane de la même heure sur les quatre semaines
    précédentes. Le trafic a un cycle journalier et un cycle hebdomadaire ;
    cette normale les porte tous les deux.
  * `boosting` : un gradient boosting qui prédit l'ÉCART à cette normale,
    à partir du calendrier (heure, jour, échéance) et des écarts récents
    (à l'instant de la prévision, sur six et vingt-quatre heures, la veille
    et la semaine précédente à l'heure visée, lissées sur trois heures).
    Prédire un rapport plutôt qu'un nombre d'avions laisse la normale porter
    le cycle, et le modèle ne corriger que ce qui s'en écarte : un jour
    férié, un changement d'horaires.

LE MODÈLE PUBLIÉ EST CELUI QUI GAGNE LE BACKTEST, recalculé à chaque
prévision : quatre semaines glissantes, chacune prédite par un modèle qui
n'a vu que ce qui la précède. Les trois scores sont publiés, y compris quand
le boosting perd. Mesure faite en décembre 2026 sur 105 jours : erreur
relative moyenne de 6,3 % pour le boosting, 7,6 % pour la veille et 8,4 %
pour la normale saisonnière. Les écarts d'une semaine à l'autre sont plus
grands que ceux entre modèles : la semaine de Thanksgiving (26 novembre,
19 % de trafic sous la normale) coûte 12 % d'erreur à tous les trois.

LA PLAGE affichée autour de la prévision n'est pas une hypothèse : ce sont
les 10e et 90e centiles des erreurs relatives du modèle retenu en backtest,
à la même échéance.

UN RELEVÉ TRONQUÉ N'EST PAS UNE HEURE CALME. Une réponse partielle de la
source a donné 521 avions un mardi à 13 h, contre 9 000 d'habitude. Une
heure sous la moitié de sa normale est traitée comme manquante : elle
fausserait la normale des quatre semaines suivantes.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd

from skytrace.logging_conf import get_logger

logger = get_logger(__name__)

VERSION = 1
PREFIXE = "previsions"
HORIZON = 24
SEMAINES_NORMALE = 4
PLIS = 4
JOURS_PAR_PLI = 7
#: Sous cette fraction de sa normale, une heure est un relevé tronqué.
PLANCHER = 0.5
#: Historique minimal : la normale et un pli de backtest au moins.
HEURES_MIN = 24 * 7 * (SEMAINES_NORMALE + 2)
#: Jours de série observée copiés dans l'entrepôt de service, pour comparer
#: les prévisions publiées au réalisé.
OBSERVE_JOURS = 30

MODELES = ("veille", "saisonniere", "boosting")
LIBELLES = {
    "veille": "même heure la veille",
    "saisonniere": "normale des quatre semaines",
    "boosting": "gradient boosting",
}
VARIABLES = ("horizon", "heure", "jour", "r24", "r168", "niveau", "n6", "n24")
PARAMETRES = {
    "max_iter": 200,
    "learning_rate": 0.05,
    # Arbres sobres. Avec quinze semaines d'historique, chaque couple (jour,
    # heure) n'est vu qu'une quinzaine de fois : des arbres plus fins
    # apprenaient par coeur une semaine particuliere et faisaient sauter la
    # prevision de dix points d'une heure a l'autre.
    "max_leaf_nodes": 8,
    "min_samples_leaf": 300,
    "l2_regularization": 1.0,
    "random_state": 20261207,
}

SERIE_SQL = """
select snapshot_at,
       count(*) filter (where flight_phase <> 'sol' and not is_position_stale) as en_vol
from marts.fct_aircraft_positions
where ingestion_region = 'world'
group by snapshot_at
"""


# ---------------------------------------------------------------------------
# Série
# ---------------------------------------------------------------------------
def serie_horaire(releves: pd.DataFrame) -> pd.Series:
    """Avions en vol par heure UTC (médiane des relevés de l'heure), heures manquantes en NaN."""
    if releves.empty:
        return pd.Series(dtype=float)
    instants = pd.to_datetime(releves["snapshot_at"], utc=True)
    serie = pd.Series(releves["en_vol"].to_numpy(float), index=instants).sort_index()
    return serie.resample("h").median()


def normale(serie: pd.Series) -> pd.Series:
    """Médiane de la même heure sur les semaines précédentes : connue à l'avance."""
    decalees = pd.concat({k: serie.shift(168 * k) for k in range(1, SEMAINES_NORMALE + 1)}, axis=1)
    return decalees.median(axis=1, skipna=True)


def nettoyer(serie: pd.Series) -> pd.Series:
    """Retire les heures tronquées (sous la moitié de leur normale)."""
    rapport = serie / normale(serie)
    return serie.mask(rapport < PLANCHER)


# ---------------------------------------------------------------------------
# Jeu de données : une ligne par (instant de prévision, échéance)
# ---------------------------------------------------------------------------
def jeu(serie: pd.Series, *, origines: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """Les lignes d'apprentissage ou de prévision.

    Chaque ligne n'utilise que ce qui est connu à l'instant `origine` : la
    normale de l'heure visée (semaines passées), les écarts jusqu'à
    l'origine, et ceux de la veille et de la semaine précédente à l'heure
    visée, toujours antérieurs puisque l'échéance ne dépasse pas 24 h.

    Sans `origines`, toutes les heures observées servent d'origine et seules
    les cibles observées sont gardées (apprentissage). Avec, les cibles
    futures sont produites sans valeur observée (prévision).
    """
    futur = origines is not None
    if futur:
        fin = origines.max() + pd.Timedelta(hours=HORIZON)
        serie = serie.reindex(pd.date_range(serie.index.min(), fin, freq="h"))
    norme = normale(serie).to_numpy()
    valeurs = serie.to_numpy(float)
    rapport = valeurs / norme
    # La veille et la semaine precedente sont LISSEES sur trois heures : un
    # releve isole bruite ne doit pas se recopier dans la prevision. Fenetre
    # finissant a la cible - 24 h pour la veille (rien apres l'origine), et
    # centree sur la cible - 168 h pour la semaine (cible - 167 h reste
    # anterieure a l'origine pour une echeance de 24 h au plus).
    serie_rapport = pd.Series(rapport)
    veille = serie_rapport.rolling(3, min_periods=1).mean().to_numpy()
    semaine = serie_rapport.rolling(3, center=True, min_periods=1).mean().to_numpy()
    index = serie.index
    rang = {t: i for i, t in enumerate(index)}
    a_parcourir = [rang[t] for t in origines if t in rang] if futur else range(len(index))

    lignes = []
    for i in a_parcourir:
        if np.isnan(rapport[i]):
            continue
        n6 = np.nanmean(rapport[max(0, i - 5) : i + 1])
        n24 = np.nanmean(rapport[max(0, i - 23) : i + 1])
        for k in range(1, HORIZON + 1):
            j = i + k
            if j >= len(index) or np.isnan(norme[j]):
                continue
            if not futur and np.isnan(valeurs[j]):
                continue
            cible = index[j]
            lignes.append(
                (
                    index[i], cible, k, cible.hour, cible.dayofweek, norme[j],
                    veille[j - 24] if j >= 24 else np.nan,
                    semaine[j - 168] if j >= 168 else np.nan,
                    rapport[i], n6, n24, valeurs[j - 24] if j >= 24 else np.nan,
                    valeurs[j],
                )
            )  # fmt: skip
    colonnes = ["origine", "cible", "horizon", "heure", "jour", "normale",
                "r24", "r168", "niveau", "n6", "n24", "veille", "y"]  # fmt: skip
    return pd.DataFrame(lignes, columns=colonnes)


def entrainer(lignes: pd.DataFrame):
    from sklearn.ensemble import HistGradientBoostingRegressor

    modele = HistGradientBoostingRegressor(**PARAMETRES)
    modele.fit(lignes[list(VARIABLES)], lignes["y"] / lignes["normale"])
    return modele


def predire(nom: str, lignes: pd.DataFrame, modele=None) -> np.ndarray:
    if nom == "veille":
        return lignes["veille"].to_numpy(float)
    if nom == "saisonniere":
        return lignes["normale"].to_numpy()
    return modele.predict(lignes[list(VARIABLES)]) * lignes["normale"].to_numpy()


# ---------------------------------------------------------------------------
# Backtest
# ---------------------------------------------------------------------------
def backtest(lignes: pd.DataFrame) -> dict[str, Any]:
    """Quatre semaines glissantes, chacune prédite sans rien voir d'elle ni de la suite.

    L'apprentissage s'arrête aux cibles antérieures au début du pli : une
    origine juste avant le pli ne fuit pas dedans.
    """
    fin = lignes["origine"].max()
    plis, erreurs = [], {nom: [] for nom in MODELES}
    for rang in range(PLIS, 0, -1):
        debut = fin - pd.Timedelta(days=JOURS_PAR_PLI * rang)
        borne = debut + pd.Timedelta(days=JOURS_PAR_PLI)
        apprentissage = lignes[lignes["cible"] <= debut]
        test = lignes[(lignes["origine"] > debut) & (lignes["origine"] <= borne)]
        if len(apprentissage) < 1000 or test.empty:
            continue
        modele = entrainer(apprentissage)
        plis.append({"debut": debut.isoformat(), "fin": borne.isoformat()})
        for nom in MODELES:
            prevu = predire(nom, test, modele)
            erreurs[nom].append(
                pd.DataFrame(
                    {
                        "pli": len(plis) - 1,
                        "horizon": test["horizon"].to_numpy(),
                        "relative": (prevu - test["y"].to_numpy()) / test["y"].to_numpy(),
                    }
                ).dropna()
            )
    if not plis:
        return {"plis": [], "modeles": {}}

    resultats: dict[str, Any] = {}
    for nom in MODELES:
        e = pd.concat(erreurs[nom])
        par_pli = e.groupby("pli")["relative"].apply(lambda r: r.abs().mean())
        par_horizon = e.groupby("horizon")["relative"]
        resultats[nom] = {
            "erreur_moyenne": round(float(par_pli.mean()), 4),
            "erreur_par_pli": [round(float(v), 4) for v in par_pli],
            "erreur_par_horizon": [
                round(float(v), 4) for v in par_horizon.apply(lambda r: r.abs().mean())
            ],  # fmt: skip
            "quantile_bas": [round(float(v), 4) for v in par_horizon.quantile(0.1)],
            "quantile_haut": [round(float(v), 4) for v in par_horizon.quantile(0.9)],
            "points": int(len(e)),
        }
    return {"plis": plis, "modeles": resultats}


# ---------------------------------------------------------------------------
# Prévision
# ---------------------------------------------------------------------------
def prevoir(releves: pd.DataFrame, *, maintenant: datetime | None = None) -> dict[str, Any] | None:
    """La prévision des 24 prochaines heures et son backtest.

    Rien si l'historique est trop court pour une normale et un backtest.
    """
    serie = nettoyer(serie_horaire(releves))
    if serie.notna().sum() < HEURES_MIN:
        logger.info("Prévision sautée : %d heures observées, %d requises.",
                    int(serie.notna().sum()), HEURES_MIN)  # fmt: skip
        return None

    apprentissage = jeu(serie)
    evaluation = backtest(apprentissage)
    scores = {n: m["erreur_moyenne"] for n, m in evaluation["modeles"].items()}
    retenu = min(scores, key=scores.get) if scores else "saisonniere"

    origine = serie.last_valid_index()
    futur = jeu(serie, origines=pd.DatetimeIndex([origine]))
    modele = entrainer(apprentissage) if retenu == "boosting" else None
    prevu = predire(retenu, futur, modele)
    bas = evaluation["modeles"].get(retenu, {}).get("quantile_bas") or [0.0] * HORIZON
    haut = evaluation["modeles"].get(retenu, {}).get("quantile_haut") or [0.0] * HORIZON

    points = []
    for ligne, valeur in zip(futur.itertuples(), prevu, strict=True):
        if np.isnan(valeur):
            continue
        k = int(ligne.horizon)
        # L'erreur relative e = (prevu - reel) / reel donne reel = prevu / (1 + e).
        points.append(
            {
                "heure": ligne.cible.isoformat(),
                "horizon": k,
                "prevision": round(float(valeur)),
                "bas": round(float(valeur / (1 + haut[k - 1]))),
                "haut": round(float(valeur / (1 + bas[k - 1]))),
                "normale": round(float(ligne.normale)),
            }
        )

    return {
        "version": VERSION,
        "emise_le": (maintenant or datetime.now(UTC)).isoformat(timespec="seconds"),
        "origine": origine.isoformat(),
        "derniere_valeur": round(float(serie[origine])),
        "modele": retenu,
        "points": points,
        "evaluation": evaluation,
        "heures_d_historique": int(serie.notna().sum()),
    }


# ---------------------------------------------------------------------------
# Archive
# ---------------------------------------------------------------------------
def archiver(settings, doc: dict[str, Any]) -> str:
    """Ajoute la prévision au fichier de son jour : l'archive sert à juger le modèle après coup."""
    from skytrace.passages import ajouter_au_jour

    jour = datetime.fromisoformat(doc["emise_le"]).date()
    return ajouter_au_jour(settings, PREFIXE, jour, doc)


def lire(settings, *, jours: int = 30) -> list[dict[str, Any]]:
    from skytrace.passages import lire_jours

    docs = lire_jours(settings, PREFIXE, jours=jours)
    return sorted(docs, key=lambda d: str(d.get("emise_le", "")))


# ---------------------------------------------------------------------------
# Tables de l'entrepôt de service
# ---------------------------------------------------------------------------
POINTS = (
    ("emise_le", "timestamptz"),
    ("origine", "timestamptz"),
    ("heure", "timestamptz"),
    ("horizon", "integer"),
    ("prevision", "double"),
    ("bas", "double"),
    ("haut", "double"),
    ("normale", "double"),
    ("modele", "varchar"),
)


def lignes_points(docs: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    """Les points de toutes les prévisions archivées ; un document abîmé est ignoré."""
    lignes = []
    for doc in docs:
        try:
            emise = datetime.fromisoformat(str(doc["emise_le"]))
            origine = datetime.fromisoformat(str(doc["origine"]))
            modele = str(doc["modele"]) if doc.get("modele") in MODELES else None
            lignes += [
                (
                    emise, origine, datetime.fromisoformat(str(p["heure"])),
                    int(p["horizon"]), float(p["prevision"]), float(p["bas"]),
                    float(p["haut"]), float(p["normale"]), modele,
                )
                for p in doc["points"]
            ]  # fmt: skip
        except (KeyError, TypeError, ValueError):
            logger.warning("Prévision archivée illisible, ignorée : %s", doc.get("emise_le"))
    return lignes
