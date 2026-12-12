"""Le décollage lu dans la trace adsb.lol, et ce que la fiche en écrit."""

from __future__ import annotations

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pandas as pd
import pytest

from skytrace import routes, traces

T0 = 1_797_000_000.0  # 10 déc. 2026, 18 h 40 UTC


def point(decalage: float, alt, *, lat: float = 50.0, lon: float = 8.5, drapeaux: int = 0):
    return [decalage, lat, lon, alt, 450.0, 90.0, drapeaux, 0, None, "adsb_icao"]


def trace(*points, **champs) -> dict:
    return {"icao": "3c6444", "timestamp": T0, "trace": list(points), **champs}


def fin(t: dict) -> float:
    return T0 + max(p[0] for p in t["trace"]) + 60


# -- Le décollage -----------------------------------------------------------
def test_le_passage_du_sol_a_l_air_date_le_decollage():
    t = trace(point(0, "ground"), point(60, "ground"), point(120, 400), point(3600, 35000))
    d = traces.decollage(t, fin(t))
    assert d.vu
    assert d.instant == datetime.fromtimestamp(T0 + 120, tz=UTC)
    assert (d.latitude, d.longitude) == (50.0, 8.5)


def test_un_premier_point_bas_suffit_meme_sans_le_sol():
    t = trace(point(0, 375, drapeaux=3), point(600, 12000), point(3600, 35000))
    assert traces.decollage(t, fin(t)).vu


def test_un_vol_capte_deja_haut_dit_depuis_quand_il_est_suivi():
    t = trace(point(0, 34000), point(600, 35000))
    d = traces.decollage(t, fin(t))
    assert not d.vu
    assert d.instant == datetime.fromtimestamp(T0, tz=UTC)


def test_un_trou_au_dessus_de_l_ocean_ne_coupe_pas_le_vol():
    t = trace(point(0, "ground"), point(60, 900), point(3600, 35000), point(5 * 3600, 35000))
    assert traces.decollage(t, fin(t)).instant == datetime.fromtimestamp(T0 + 60, tz=UTC)


def test_le_marqueur_de_nouveau_vol_separe_deux_vols():
    """Atterrissage non capté au sol, puis nouveau vol : on date le second."""
    t = trace(point(0, 30000), point(600, 3000), point(9000, 500, drapeaux=2), point(9600, 20000))
    assert traces.decollage(t, fin(t)).instant == datetime.fromtimestamp(T0 + 9000, tz=UTC)


def test_un_long_sejour_au_sol_n_est_pas_le_roulage():
    t = trace(point(0, "ground"), point(7 * 3600, 30000), point(7 * 3600 + 60, 31000))
    assert not traces.decollage(t, fin(t)).vu


def test_au_sol_ou_perdu_de_vue_il_n_y_a_pas_de_vol_en_cours():
    au_sol = trace(point(0, 30000), point(600, "ground"))
    assert traces.decollage(au_sol, fin(au_sol)) is None
    perdu = trace(point(0, "ground"), point(60, 900))
    assert traces.decollage(perdu, fin(perdu) + 3 * 3600) is None


@pytest.mark.parametrize("drapeaux", [4, 8, 12])
def test_un_appareil_confidentiel_n_est_pas_decrit(drapeaux):
    t = trace(point(0, "ground"), point(60, 900), dbFlags=drapeaux)
    assert traces.decollage(t, fin(t)) is None


@pytest.mark.parametrize(
    "brut",
    [None, [], "x", {"timestamp": "x", "trace": []}, {"timestamp": T0, "trace": "x"}],
)
def test_une_reponse_mal_formee_ne_leve_pas(brut):
    assert traces.decollage(brut, T0) is None


def test_les_points_mal_formes_sont_ignores():
    t = trace(
        "x",
        [1],
        [2, "48", 2.0, 100],
        [3, 95.0, 2.0, 100],
        [4, 48.0, 2.0, "haut"],
        [5, float("nan"), 2.0, 100],
        point(60, "ground"),
        point(120, 800),
    )
    assert traces.decollage(t, T0 + 200).instant == datetime.fromtimestamp(T0 + 120, tz=UTC)


# -- L'appel ------------------------------------------------------------------
def client(reponse: httpx.Response | Exception, vus: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if vus is not None:
            vus.append(str(request.url))
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_la_trace_est_lue():
    vus: list = []
    corps = trace(point(0, 34000))
    lu = traces.fetch_trace(
        "3C6444", http=client(httpx.Response(200, json=corps), vus), budget=traces.Budget()
    )
    assert lu == corps
    assert vus == ["https://api.adsb.lol/1/trace/full/3c6444"]


@pytest.mark.parametrize("icao", ["", "3c644", "3c64444", "../../x", "3c644g", None, 123])
def test_une_adresse_mal_formee_n_est_pas_envoyee(icao):
    vus: list = []
    reponse = httpx.Response(200, json={})
    assert traces.fetch_trace(icao, http=client(reponse, vus), budget=traces.Budget()) is None
    assert vus == []


@pytest.mark.parametrize(
    "reponse",
    [
        httpx.Response(404),
        httpx.Response(500),
        httpx.Response(200, text="pas du json"),
        httpx.Response(200, json=[1, 2]),
        httpx.ConnectError("panne"),
    ],
)
def test_absence_ou_panne_ne_leve_jamais(reponse):
    assert traces.fetch_trace("3c6444", http=client(reponse), budget=traces.Budget()) is None


def test_un_refus_suspend_les_appels():
    budget = traces.Budget()
    refus = httpx.Response(429, headers={"Retry-After": "120"})
    assert traces.fetch_trace("3c6444", http=client(refus), budget=budget) is None
    vus: list = []
    ok = httpx.Response(200, json=trace(point(0, 34000)))
    assert traces.fetch_trace("3c6444", http=client(ok, vus), budget=budget) is None
    assert vus == []


def test_le_plafond_du_jour_est_respecte_puis_remis_a_zero():
    budget = traces.Budget(par_jour=2)
    assert budget.prendre(T0) and budget.prendre(T0 + 1)
    assert not budget.prendre(T0 + 2)
    assert budget.prendre(T0 + 86400)


def test_une_pause_demandee_est_bornee_a_un_jour():
    budget = traces.Budget()
    budget.reposer(10**9, T0)
    assert not budget.prendre(T0 + 3600)
    assert budget.prendre(T0 + 86400 + 1)


def test_une_reponse_demesuree_est_abandonnee_en_route():
    """Compressee, elle tient en quelques ko : la taille se compte une fois lue."""
    lus = []

    def morceaux():
        for _ in range(200):
            lus.append(1)
            yield b" " * 1_000_000

    reponse = httpx.Response(200, content=morceaux())
    assert traces.fetch_trace("3c6444", http=client(reponse), budget=traces.Budget()) is None
    assert len(lus) < 20


@pytest.mark.parametrize(
    ("entete", "attendu"),
    [("120", 120), (None, 600), ("demain", 600), ("inf", 600), ("nan", 600)],
)
def test_la_pause_demandee_est_lue_sans_lever(entete, attendu):
    assert traces._attente(entete) == attendu


# -- Ce que la fiche en écrit (fonctions de dashboard/app.py) -----------------
APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"
ARBRE = ast.parse(APP.read_text(encoding="utf-8"))
NOMS = (
    "ECART_DEPART_KM",
    "VITESSE_ESTIMATION_KT",
    "depart_contredit",
    "arrivee_estimee",
    "_heure",
    "_ecoule",
    "_lieu",
    "lignes_horaires",
)


def _charger() -> dict:
    noeuds = []
    for n in ARBRE.body:
        nom = getattr(n, "name", None)
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            nom = n.targets[0].id
        if nom in NOMS:
            noeuds.append(n)
    assert len(noeuds) == len(NOMS)
    espace = {
        "routes": routes,
        "pd": pd,
        "UTC": UTC,
        "datetime": datetime,
        "timedelta": timedelta,
    }
    exec(compile(ast.Module(body=noeuds, type_ignores=[]), str(APP), "exec"), espace)  # noqa: S102
    return espace


FICHE = _charger()


def aeroport(icao, iata, ville, lat, lon) -> routes.Aeroport:
    return routes.Aeroport(icao, iata, ville, ville, None, lat, lon)


FRA = aeroport("EDDF", "FRA", "Francfort", 50.03, 8.57)
IAD = aeroport("KIAD", "IAD", "Washington", 38.94, -77.46)
TRAJET = routes.Itineraire("UAL933", FRA, IAD)


def avion(**champs) -> dict:
    base = {
        "latitude": 50.8,
        "longitude": -66.8,
        "ground_speed_kt": 470.0,
        "flight_phase": "croisiere",
        "snapshot_at": pd.Timestamp(datetime.now(UTC)),
    }
    return {**base, **champs}


def depart(lat=50.04, lon=8.56, vu=True, il_y_a_h=7.0) -> dict:
    instant = datetime.now(UTC).replace(microsecond=0) - timedelta(hours=il_y_a_h)
    return {"instant": instant, "latitude": lat, "longitude": lon, "vu": vu, "aeroport": None}


def test_le_decollage_et_l_arrivee_sont_ecrits():
    lignes = FICHE["lignes_horaires"](avion(), TRAJET, True, depart())
    assert lignes["Décollage"].startswith("Francfort (FRA), ")
    assert lignes["Décollage"].endswith("il y a 7 h 00")
    assert lignes["Arrivée estimée"].startswith("Washington (IAD), vers ")


def test_un_decollage_non_capte_n_est_pas_date():
    lignes = FICHE["lignes_horaires"](avion(), None, False, depart(vu=False))
    assert lignes["Suivi depuis"].endswith("(décollage non capté)")
    assert "Décollage" not in lignes and "Arrivée estimée" not in lignes


def test_un_depart_publie_loin_du_decollage_vu_contredit_l_itineraire():
    assert not FICHE["depart_contredit"](TRAJET, depart())
    assert FICHE["depart_contredit"](TRAJET, depart(lat=48.72, lon=2.38))  # Orly
    assert not FICHE["depart_contredit"](TRAJET, depart(lat=48.72, lon=2.38, vu=False))
    assert not FICHE["depart_contredit"](None, depart())


@pytest.mark.parametrize(
    "champs",
    [
        {"ground_speed_kt": 90.0},
        {"ground_speed_kt": None},
        {"flight_phase": "sol"},
        {"snapshot_at": pd.Timestamp(datetime.now(UTC) - timedelta(days=1))},
    ],
)
def test_pas_d_arrivee_estimee_sans_vitesse_ou_deja_passee(champs):
    assert FICHE["arrivee_estimee"](avion(**champs), TRAJET, True) is None


def test_l_arrivee_estimee_suit_la_distance_restante():
    maintenant = pd.Timestamp(datetime.now(UTC))
    pres = avion(latitude=39.5, longitude=-77.0, ground_speed_kt=360.0, snapshot_at=maintenant)
    arrivee = FICHE["arrivee_estimee"](pres, TRAJET, True)
    restant = routes.distance_km(39.5, -77.0, IAD.latitude, IAD.longitude)
    attendu = maintenant + timedelta(hours=restant / (360 * 1.852))
    assert abs((arrivee - attendu.to_pydatetime()).total_seconds()) < 1
    assert FICHE["arrivee_estimee"](pres, TRAJET, False) is None
