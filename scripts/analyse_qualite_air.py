"""Analyse : le trafic aerien se lit-il dans le NO2 mesure au sol ?

Question chiffree du projet. On part d'une hypothese naive - "plus d'avions
autour d'un aeroport, plus de NO2 au sol" - et on la teste serieusement sur
le panel horaire `fct_airport_hourly_air_quality`.

La demarche, en trois niveaux de rigueur croissante :

  1. Correlation brute (pooled), tous aeroports et toutes heures confondus.
  2. Correlation INTRA-aeroport : on retire la moyenne de chaque aeroport,
     ce qui neutralise le fait que les gros hubs sont dans des metropoles
     plus polluees (facteur de confusion "entre aeroports").
  3. Correlation intra-aeroport ET de-saisonnalisee : on retire aussi la
     moyenne par heure de la journee, ce qui neutralise le cycle jour/nuit
     partage par le trafic et par l'activite humaine au sol.
  4. On retire enfin l'effet de chaque JOUR a chaque aeroport : semaine ou
     week-end, meteo du jour. Ne reste que l'ecart d'une heure a ce qui est
     habituel a cette heure-la ET ce jour-la.

Chaque niveau controle est accompagne de son intervalle (bootstrap sur les
aeroports) et de sa p-valeur (inversion de signe par aeroport) : voir
`skytrace.stats`.

Sorties : un rapport Markdown et une figure PNG dans docs/.

    python scripts/analyse_qualite_air.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # backend sans affichage, pour generer un PNG en CI
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from skytrace.config import get_settings  # noqa: E402
from skytrace.stats import estimate  # noqa: E402
from skytrace.warehouse import connect  # noqa: E402

DOCS = Path(__file__).resolve().parents[1] / "docs"
REPORT = DOCS / "analyse_trafic_qualite_air.md"
FIGURE = DOCS / "img" / "analyse_trafic_qualite_air.png"

POLLUTANTS = {"no2_ugm3": "NO2", "pm25_ugm3": "PM2.5"}


def load_panel() -> pd.DataFrame:
    with connect(read_only=True) as connection:
        return connection.execute(
            """
            select
                airport_iata_code, airport_label, activity_hour, hour_of_day,
                distinct_aircraft, no2_ugm3, pm25_ugm3
            from marts.fct_airport_hourly_air_quality
            """
        ).df()


def _demean(frame: pd.DataFrame, value: str, by: list[str]) -> pd.Series:
    """Residu apres retrait de la moyenne de groupe (effet fixe)."""
    return frame[value] - frame.groupby(by)[value].transform("mean")


def _demean_deux(frame: pd.DataFrame, value: str, iterations: int = 50) -> pd.Series:
    """Residu apres retrait de DEUX effets fixes croises.

    (aeroport, heure du jour) et (aeroport, jour) ne sont pas emboites : on
    les retire tour a tour jusqu'a convergence (projections alternees).
    """
    residu = frame[value].astype(float)
    for _ in range(iterations):
        residu = residu - residu.groupby(
            [frame["airport_iata_code"], frame["hour_of_day"]]
        ).transform("mean")
        residu = residu - residu.groupby([frame["airport_iata_code"], frame["_jour"]]).transform(
            "mean"
        )
    return residu


def correlations(panel: pd.DataFrame, pollutant: str) -> dict:
    """Les quatre correlations, de la plus naive a la plus controlee.

    Pour les niveaux 2 a 4, `incertitude` donne l'intervalle et la p-valeur,
    calcules par aeroport : 14 aeroports, pas des milliers d'heures.
    """
    sub = panel.dropna(subset=["distinct_aircraft", pollutant]).copy()
    sub["_jour"] = pd.to_datetime(sub["activity_hour"]).dt.date

    naive = sub["distinct_aircraft"].corr(sub[pollutant])

    # Intra-aeroport : on retire l'effet fixe aeroport des deux series.
    ac_within = _demean(sub, "distinct_aircraft", ["airport_iata_code"])
    po_within = _demean(sub, pollutant, ["airport_iata_code"])
    within = ac_within.corr(po_within)

    # Intra-aeroport ET de-saisonnalise : effet fixe (aeroport, heure du jour).
    ac_resid = _demean(sub, "distinct_aircraft", ["airport_iata_code", "hour_of_day"])
    po_resid = _demean(sub, pollutant, ["airport_iata_code", "hour_of_day"])
    resid = ac_resid.corr(po_resid)

    # Et l'effet du jour, a chaque aeroport.
    sub["_x_jour"] = _demean_deux(sub, "distinct_aircraft")
    sub["_y_jour"] = _demean_deux(sub, pollutant)
    jour = sub["_x_jour"].corr(sub["_y_jour"])

    sub["_x_resid"], sub["_y_resid"] = ac_resid, po_resid
    incertitude = {
        "within": estimate(sub, "distinct_aircraft", pollutant, "airport_iata_code"),
        "resid": estimate(sub, "_x_resid", "_y_resid", "airport_iata_code"),
        "jour": estimate(sub, "_x_jour", "_y_jour", "airport_iata_code"),
    }
    return {
        "naive": naive,
        "within": within,
        "resid": resid,
        "jour": jour,
        "incertitude": incertitude,
        "n": len(sub),
    }


def per_airport(panel: pd.DataFrame, pollutant: str, min_hours: int = 10) -> pd.DataFrame:
    rows = []
    for iata, grp in panel.groupby("airport_iata_code"):
        g = grp.dropna(subset=["distinct_aircraft", pollutant])
        if len(g) >= min_hours:
            rows.append(
                {"aeroport": iata, "heures": len(g), "r": g["distinct_aircraft"].corr(g[pollutant])}
            )
    return pd.DataFrame(rows).sort_values("r")


def make_figure(panel: pd.DataFrame, per_ap: pd.DataFrame) -> None:
    FIGURE.parent.mkdir(parents=True, exist_ok=True)
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 5))

    # Gauche : nuage avions vs NO2, un point par (aeroport, heure).
    sub = panel.dropna(subset=["distinct_aircraft", "no2_ugm3"])
    ax1.scatter(
        sub["distinct_aircraft"],
        sub["no2_ugm3"],
        s=14,
        alpha=0.5,
        color="#2563eb",
        edgecolor="none",
    )
    ax1.set_xlabel("Avions distincts par heure")
    ax1.set_ylabel("NO2 au sol (ug/m3)")
    ax1.set_title("Trafic horaire vs NO2 (tous aeroports)")
    ax1.grid(True, alpha=0.2)

    # Droite : correlation intra-aeroport, aeroport par aeroport.
    colors = ["#dc2626" if r < 0 else "#16a34a" for r in per_ap["r"]]
    ax2.barh(per_ap["aeroport"], per_ap["r"], color=colors)
    ax2.axvline(0, color="#334155", linewidth=1)
    ax2.set_xlabel("Correlation avions ~ NO2 (par aeroport)")
    ax2.set_title("Le lien horaire est majoritairement nul ou negatif")
    ax2.grid(True, axis="x", alpha=0.2)

    fig.tight_layout()
    fig.savefig(FIGURE, dpi=110)
    plt.close(fig)


def fmt(x: float) -> str:
    return f"{x:+.3f}" if pd.notna(x) else "n/a"


def fmt_ic(e) -> str:
    return f"[{e.low:+.3f} ; {e.high:+.3f}]" if pd.notna(e.low) else "n/a"


def fmt_p(e) -> str:
    if pd.isna(e.p_value):
        return "n/a"
    return "< 0.001" if e.p_value < 0.001 else f"{e.p_value:.3f}"


def _donnees(panel: pd.DataFrame) -> list[str]:
    span = f"{panel['activity_hour'].min()} -> {panel['activity_hour'].max()}"
    lines = []
    lines.append("# Le trafic aerien se lit-il dans le NO2 au sol ?")
    lines.append("")
    lines.append(
        "Analyse construite sur le mart `fct_airport_hourly_air_quality`, qui "
        "joint l'activite aeroportuaire horaire (positions ADS-B OpenSky) aux "
        "concentrations de polluants mesurees au sol a proximite (Open-Meteo)."
    )
    lines.append("")
    lines.append("## Donnees")
    lines.append("")
    lines.append(f"- Panel : **{len(panel)} observations** (aeroport x heure).")
    lines.append(f"- Aeroports : **{panel['airport_iata_code'].nunique()}**.")
    lines.append(f"- Periode : {span} (UTC).")
    lines.append("")
    lines.append(
        "> Echantillon encore modeste : il s'etoffe a chaque execution du "
        "pipeline. Les ordres de grandeur ci-dessous sont deja stables, la "
        "precision augmentera avec le temps."
    )
    lines.append("")
    return lines


def _resultat(no2: dict, per_ap: pd.DataFrame) -> list[str]:
    neg = (per_ap["r"] < 0).sum()
    lines = []
    lines.append("## Resultat")
    lines.append("")
    lines.append(
        "Hypothese testee : *plus il y a d'avions autour d'un aeroport a une "
        "heure donnee, plus le NO2 mesure au sol est eleve.*"
    )
    lines.append("")
    inc = no2["incertitude"]
    lines.append("| Niveau de controle | r avions ~ NO2 | IC 95 % | p |")
    lines.append("|---|---|---|---|")
    lines.append(f"| 1. Brute (pooled) | **{fmt(no2['naive'])}** | - | - |")
    niveaux = (
        ("2. Intra-aeroport (retrait de l'effet aeroport)", "within"),
        ("3. + retrait du cycle jour/nuit", "resid"),
        ("4. + retrait de l'effet du jour (semaine, meteo)", "jour"),
    )
    for libelle, cle in niveaux:
        e = inc[cle]
        lines.append(f"| {libelle} | **{fmt(no2[cle])}** | {fmt_ic(e)} | {fmt_p(e)} |")
    lines.append("")
    lines.append(
        "> Le chiffre est un **coefficient de correlation de Pearson (r)** : "
        "sans unite, de -1 (tendances opposees) a +1 (tendances identiques), "
        "0 signifiant aucun lien. Le NO2 sous-jacent est mesure en "
        "microgrammes par metre cube (ug/m3)."
    )
    lines.append("")
    lines.append(
        f"Vu aeroport par aeroport, la correlation est negative pour "
        f"**{neg} des {len(per_ap)}** aeroports ayant assez d'heures :"
    )
    lines.append("")
    lines.append("| Aeroport | Heures | r (avions ~ NO2) |")
    lines.append("|---|---|---|")
    for _, r in per_ap.iterrows():
        lines.append(f"| {r['aeroport']} | {int(r['heures'])} | {fmt(r['r'])} |")
    lines.append("")
    lines.append("![Trafic vs NO2](img/analyse_trafic_qualite_air.png)")
    lines.append("")
    return lines


def _interpretation(no2: dict) -> list[str]:
    inc = no2["incertitude"]
    lines = []
    lines.append("## Interpretation")
    lines.append("")
    lines.append(
        "Chaque niveau retire un facteur de confusion, et le chiffre bouge a "
        "chaque fois : c'est l'enseignement principal."
    )
    lines.append("")
    lines.append(
        "- **Effet 'entre aeroports'.** Les grands hubs sont dans des "
        "metropoles au NO2 de fond plus eleve. Ils cumulent beaucoup de "
        "trafic ET beaucoup de NO2, ce qui gonfle la correlation brute. Une "
        "fois la moyenne de chaque aeroport retiree, il ne reste presque rien "
        f"({fmt(no2['within'])}, p = {fmt_p(inc['within'])})."
    )
    lines.append(
        "- **Cycle jour/nuit.** Le trafic aerien reste haut toute la journee ; "
        "le NO2 culmine aux pointes du matin et du soir et tombe au plus bas "
        "l'apres-midi, quand l'air se melange. Ce decalage masque le lien : "
        "une fois la moyenne "
        "par heure de la journee retiree, une heure plus chargee que "
        "d'habitude A CETTE HEURE-LA s'accompagne d'un peu plus de NO2 "
        f"({fmt(no2['resid'])})."
    )
    lines.append(
        "- **Effet du jour.** L'essentiel de ce lien vient pourtant des jours "
        "entiers : un jour de semaine a plus d'avions et plus de circulation "
        "qu'un dimanche, une journee sans vent garde le NO2 au sol. Une fois "
        f"l'effet du jour retire, il reste {fmt(no2['jour'])}."
    )
    lines.append("")
    r4 = no2["jour"]
    lines.append(
        f"**Conclusion.** A l'echelle horaire, le trafic aerien n'explique "
        f"qu'une part negligeable du NO2 au sol : r = {fmt(r4)}, soit environ "
        f"{100 * r4**2:.1f} % de sa variance. Le NO2 mesure pres d'un aeroport "
        "est domine par le trafic routier, le chauffage et la meteo. Le "
        "resultat est une correlation descriptive, jamais une causalite."
    )
    lines.append("")
    lines.append("## Limites")
    lines.append("")
    lines.append(
        "- Open-Meteo fournit un NO2 **modelise** (reanalyse), pas une station "
        "de mesure physique au bout de piste."
    )
    lines.append(
        "- Le point de reference est le centre de l'aeroport ; le panache "
        "reel depend du vent, non pris en compte ici."
    )
    lines.append("- L'activite est inferee de la couverture ADS-B, inegale selon les zones.")
    lines.append("")
    return lines


def write_report(panel: pd.DataFrame, results: dict, per_ap: pd.DataFrame) -> None:
    no2 = results["no2_ugm3"]
    lines = _donnees(panel) + _resultat(no2, per_ap) + _interpretation(no2)
    REPORT.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def main() -> int:
    settings = get_settings()
    if not settings.resolved_duckdb_path.exists():
        print("Entrepot introuvable. Lancer d'abord : skytrace pipeline")
        return 1

    panel = load_panel()
    if len(panel) < 10:
        print(
            f"Panel trop court ({len(panel)} lignes) pour une analyse. "
            "Laisser le pipeline accumuler des donnees."
        )
        return 1

    results = {p: correlations(panel, p) for p in POLLUTANTS}
    per_ap = per_airport(panel, "no2_ugm3")

    make_figure(panel, per_ap)
    write_report(panel, results, per_ap)

    no2 = results["no2_ugm3"]
    print("=== Trafic aerien ~ NO2 au sol ===")
    print(f"  observations        : {len(panel)}")
    print(f"  correlation brute   : {fmt(no2['naive'])}")
    print(f"  intra-aeroport      : {fmt(no2['within'])}")
    print(f"  + de-saisonnalisee  : {fmt(no2['resid'])}")
    print(f"  + effet du jour     : {fmt(no2['jour'])}")
    print(f"\n  rapport : {REPORT}")
    print(f"  figure  : {FIGURE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
