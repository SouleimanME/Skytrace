"""Météo des écarts : ingestion (réseau simulé) et phrases du tableau de bord."""

from __future__ import annotations

from datetime import date
from urllib.parse import parse_qs, urlparse

import duckdb
import httpx
import pyarrow.parquet as pq
import pytest

from skytrace import meteo
from skytrace.ingestion import weather

AUJOURD_HUI = date(2026, 12, 6)


def _serie(code: int, rafale: float = 20.0) -> dict:
    return {
        "hourly": {
            "time": [f"2026-12-04T{h:02d}:00" for h in range(24)],
            "weather_code": [code] * 24,
            "precipitation": [0.0] * 24,
            "snowfall": [0.0] * 24,
            "wind_gusts_10m": [rafale] * 24,
        }
    }


VIDE = {"hourly": {"time": [], "weather_code": []}}


@pytest.fixture
def entrepot(tmp_path):
    """Trois écarts : deux le 4 décembre, un ancien (septembre)."""
    chemin = tmp_path / "w.duckdb"
    with duckdb.connect(str(chemin)) as c:
        c.execute("create schema marts")
        c.execute(
            """
            create table marts.fct_airport_daily_deviation as
            select * from (values
                (1, 'LFPG', 49.0, 2.5, date '2026-12-04', true),
                (2, 'KATL', 33.6, -84.4, date '2026-12-04', true),
                (3, 'LFPO', 48.7, 2.4, date '2026-12-04', false),
                (4, 'EGLL', 51.5, -0.5, date '2026-09-10', true)
            ) t(airport_id, airport_icao_code, latitude, longitude, jour, est_inhabituel)
            """
        )
    return chemin


class Faux:
    """Transport simulé : note chaque appel, rend la réponse choisie par `repondre`."""

    def __init__(self, repondre):
        self.appels: list[tuple[str, dict]] = []
        self.repondre = repondre

    def __call__(self, requete: httpx.Request) -> httpx.Response:
        params = {k: v[0] for k, v in parse_qs(urlparse(str(requete.url)).query).items()}
        self.appels.append((requete.url.host, params))
        return httpx.Response(200, json=self.repondre(requete.url.host, params))


def _client(faux: Faux) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(faux))


class TestIngestion:
    def test_une_requete_par_journee_et_rien_au_second_passage(self, settings, entrepot):
        def repondre(hote, params):
            n = len(params["latitude"].split(","))
            if hote.startswith("archive"):
                return _serie(3)
            return [_serie(95, 40), _serie(0)] if n == 2 else _serie(0)

        faux = Faux(repondre)
        resultat = weather.ingest_weather(
            settings, entrepot, http=_client(faux), aujourd_hui=AUJOURD_HUI
        )

        # Le 4 décembre : une seule requête pour deux aéroports, sur la prévision
        # archivée. Septembre : la réanalyse. L'écart non retenu (3) est ignoré.
        hotes = sorted(h for h, _ in faux.appels)
        assert hotes == ["api.open-meteo.com", "archive-api.open-meteo.com"]
        assert resultat.aeroports_jours == 3 and resultat.lignes == 72

        table = pq.read_table(settings.raw_dir / weather.CLE).to_pylist()
        atlanta = [ligne for ligne in table if ligne["airport_id"] == 2]
        assert {ligne["weather_code"] for ligne in atlanta} == {0}
        assert {ligne["airport_id"] for ligne in table} == {1, 2, 4}

        faux.appels.clear()
        weather.ingest_weather(settings, entrepot, http=_client(faux), aujourd_hui=AUJOURD_HUI)
        assert faux.appels == [], "une journée documentée n'est plus demandée"

    def test_prevision_vide_redemandee_a_la_reanalyse(self, settings, entrepot):
        def repondre(hote, params):
            n = len(params["latitude"].split(","))
            if hote.startswith("archive"):
                return [_serie(71)] * n if n > 1 else _serie(71)
            return [VIDE] * n if n > 1 else VIDE

        faux = Faux(repondre)
        resultat = weather.ingest_weather(
            settings, entrepot, http=_client(faux), aujourd_hui=date(2026, 12, 10)
        )
        assert resultat.aeroports_jours == 3
        archives = sorted(p["start_date"] for h, p in faux.appels if h.startswith("archive"))
        assert archives == ["2026-09-10", "2026-12-04"]

    def test_journee_trop_recente_attendue(self, settings, entrepot):
        """La veille : prévision encore vide, pas de repli, on attend le passage suivant."""
        faux = Faux(lambda hote, params: [VIDE, VIDE] if "," in params["latitude"] else VIDE)
        weather.ingest_weather(
            settings, entrepot, http=_client(faux), aujourd_hui=date(2026, 12, 5)
        )
        assert not any(
            h.startswith("archive") and p["start_date"] == "2026-12-04" for h, p in faux.appels
        )

    def test_reponse_incoherente_ne_casse_rien(self, settings, entrepot):
        faux = Faux(lambda hote, params: _serie(0))  # un lieu rendu pour deux demandés
        resultat = weather.ingest_weather(
            settings, entrepot, http=_client(faux), aujourd_hui=AUJOURD_HUI
        )
        assert resultat.aeroports_jours == 1, "seule la journée cohérente est écrite"

    def test_entrepot_absent(self, settings, tmp_path):
        resultat = weather.ingest_weather(settings, tmp_path / "absent.duckdb")
        assert resultat.aeroports_jours == 0

    def test_choix_de_l_api(self):
        assert weather.url_pour(date(2026, 12, 4), AUJOURD_HUI) == weather.PREVISION_URL
        assert weather.url_pour(date(2026, 9, 1), AUJOURD_HUI) == weather.ARCHIVE_URL


# ---------------------------------------------------------------------------
# Phrases
# ---------------------------------------------------------------------------
def ligne(**kw):
    base = {
        "meteo_connue": True,
        "ecart_relatif": -0.6,
        "presence_moyenne": 3.0,
        "phenomene": None,
        "phenomene_debut_h": None,
        "phenomene_fin_h": None,
        "rafale_max_kmh": 30.0,
        "neige_cm": 0.0,
        "precipitation_mm": 0.0,
        "meteo_explique_probablement": False,
    }
    return base | kw


class TestPhrases:
    def test_plage(self):
        assert meteo.plage(14, 19) == "de 14 h à 20 h UTC"
        assert meteo.plage(3, 23) == "de 3 h à minuit UTC"
        assert meteo.plage(9, 9) == "vers 9 h UTC"
        assert meteo.plage(None, 3) == ""
        assert meteo.plage(float("nan"), 3) == ""

    def test_baisse_expliquee(self):
        texte = meteo.explication(
            ligne(
                phenomene="orages",
                phenomene_debut_h=3,
                phenomene_fin_h=22,
                rafale_max_kmh=107.0,
                precipitation_mm=68.7,
                meteo_explique_probablement=True,
            )
        )
        assert texte == (
            "Orages de 3 h à 23 h UTC, 68,7 mm de pluie, rafales jusqu'à 107 km/h : "
            "explication probable de la baisse."
        )

    def test_vent(self):
        texte = meteo.explication(
            ligne(phenomene="vent", phenomene_debut_h=1, phenomene_fin_h=1, rafale_max_kmh=94.0)
        )
        assert texte.startswith("Rafales jusqu'à 94 km/h vers 1 h UTC")

    def test_journee_sans_appareil_jamais_imputee_au_temps(self):
        texte = meteo.explication(
            ligne(presence_moyenne=0.0, ecart_relatif=-1.0, phenomene="orages",
                  phenomene_debut_h=18, phenomene_fin_h=18)
        )  # fmt: skip
        assert "récepteur hors service" in texte and "explication probable" not in texte

    def test_hausse_jamais_imputee_au_temps(self):
        texte = meteo.explication(
            ligne(ecart_relatif=1.2, phenomene="neige", phenomene_debut_h=8,
                  phenomene_fin_h=23, neige_cm=5.9)
        )  # fmt: skip
        assert texte.startswith("Neige de 8 h à minuit UTC, 5,9 cm.")
        assert "peuvent gonfler" in texte and "probable" not in texte

    def test_sans_phenomene(self):
        assert "cause est sans doute ailleurs" in meteo.explication(ligne())
        assert meteo.explication(ligne(ecart_relatif=0.5)) == "Pas de météo marquante sur place."
        assert "pas encore disponible" in meteo.explication(ligne(meteo_connue=False))
