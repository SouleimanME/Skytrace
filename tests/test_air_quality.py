"""Tests de l'ingestion qualite de l'air (Open-Meteo), reseau simule."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import respx

from skytrace.ingestion.air_quality import (
    AIR_QUALITY_SCHEMA,
    AIR_QUALITY_URL,
    ANCIEN_FICHIER,
    Airport,
    cle_du_jour,
    ingest_air_quality,
    reprendre_ancien_fichier,
)

TWO_AIRPORTS = (
    Airport("LFPG", "CDG", 49.0128, 2.55),
    Airport("LSZH", "ZRH", 47.4647, 8.5492),
)


def hourly_payload(n: int = 24, jour: str = "2026-08-19") -> dict:
    times = [f"{jour}T{h:02d}:00" for h in range(n)]
    return {
        "hourly": {
            "time": times,
            "nitrogen_dioxide": [10.0 + h for h in range(n)],
            "pm2_5": [5.0 + h * 0.5 for h in range(n)],
            "pm10": [8.0 for _ in range(n)],
            "ozone": [40.0 for _ in range(n)],
        }
    }


class TestIngestAirQuality:
    @respx.mock
    def test_end_to_end_writes_one_row_per_airport_hour(self, settings):
        respx.get(AIR_QUALITY_URL).mock(return_value=httpx.Response(200, json=hourly_payload(24)))
        result = ingest_air_quality(settings, airports=TWO_AIRPORTS, lookback_days=1)

        # 2 aeroports x 24 heures.
        assert result.rows == 48
        assert result.airports == 2

        (fichier,) = result.uris
        table = pq.read_table(fichier)
        assert set(table.column("airport_icao").to_pylist()) == {"LFPG", "LSZH"}

    @respx.mock
    def test_bounding_dates_are_sent(self, settings):
        route = respx.get(AIR_QUALITY_URL).mock(
            return_value=httpx.Response(200, json=hourly_payload(2))
        )
        ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=7)

        params = route.calls.last.request.url.params
        assert "start_date" in params
        assert "end_date" in params
        assert params["timezone"] == "UTC"
        assert "nitrogen_dioxide" in params["hourly"]

    @respx.mock
    def test_timestamps_are_utc_aware(self, settings):
        respx.get(AIR_QUALITY_URL).mock(return_value=httpx.Response(200, json=hourly_payload(3)))
        result = ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)
        row = pq.read_table(result.uris[0]).to_pylist()[0]
        assert row["measured_at"].tzinfo is not None
        assert row["source"] == "open-meteo/air-quality"

    @respx.mock
    def test_missing_values_become_null(self, settings):
        payload = hourly_payload(3)
        payload["hourly"]["nitrogen_dioxide"][1] = None
        respx.get(AIR_QUALITY_URL).mock(return_value=httpx.Response(200, json=payload))

        result = ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)
        no2 = pq.read_table(result.uris[0]).column("nitrogen_dioxide").to_pylist()
        assert no2[1] is None

    @respx.mock
    def test_http_error_is_surfaced(self, settings):
        respx.get(AIR_QUALITY_URL).mock(return_value=httpx.Response(500))
        with pytest.raises(httpx.HTTPStatusError):
            ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)


def _lire_tout(settings) -> pa.Table:
    fichiers = sorted((settings.raw_dir / "open_meteo_air_quality").glob("jour=*/*.parquet"))
    return pa.concat_tables(pq.read_table(f) for f in fichiers)


class TestHistorique:
    """L'historique s'accumule : un fichier par jour de mesure."""

    @respx.mock
    def test_un_fichier_par_jour(self, settings):
        deux_jours = hourly_payload(24, "2026-12-07")
        deux_jours["hourly"] = {
            k: v + hourly_payload(24, "2026-12-08")["hourly"][k]
            for k, v in deux_jours["hourly"].items()
        }
        respx.get(AIR_QUALITY_URL).mock(return_value=httpx.Response(200, json=deux_jours))
        result = ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)
        assert len(result.uris) == 2
        for jour, attendu in (("2026-12-07", 24), ("2026-12-08", 24)):
            chemin = settings.raw_dir / cle_du_jour(datetime.fromisoformat(jour).date())
            assert pq.read_table(chemin).num_rows == attendu

    @respx.mock
    def test_un_rafraichissement_n_efface_pas_les_jours_anciens(self, settings):
        """Le defaut corrige : chaque rafraichissement ecrasait tout l'historique."""
        route = respx.get(AIR_QUALITY_URL)
        route.mock(return_value=httpx.Response(200, json=hourly_payload(24, "2026-12-01")))
        ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)
        route.mock(return_value=httpx.Response(200, json=hourly_payload(24, "2026-12-08")))
        ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)

        jours = {r.date() for r in _lire_tout(settings).column("measured_at").to_pylist()}
        assert {str(j) for j in jours} == {"2026-12-01", "2026-12-08"}

    @respx.mock
    def test_le_jour_en_cours_se_complete(self, settings):
        route = respx.get(AIR_QUALITY_URL)
        route.mock(return_value=httpx.Response(200, json=hourly_payload(6, "2026-12-08")))
        ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)
        route.mock(return_value=httpx.Response(200, json=hourly_payload(18, "2026-12-08")))
        ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)
        assert _lire_tout(settings).num_rows == 18


class TestRepriseAncienFichier:
    @staticmethod
    def _ancien(settings, jours: list[str]) -> None:
        lignes = [
            {
                "airport_icao": "LFPG",
                "airport_iata": "CDG",
                "latitude": 49.0,
                "longitude": 2.5,
                "measured_at": datetime.fromisoformat(f"{jour}T{h:02d}:00+00:00"),
                "nitrogen_dioxide": 1.0,
                "pm2_5": None,
                "pm10": None,
                "ozone": None,
                "ingested_at": datetime(2026, 12, 8, tzinfo=UTC),
                "source": "open-meteo/air-quality",
            }
            for jour in jours
            for h in range(24)
        ]
        chemin = settings.raw_dir / ANCIEN_FICHIER
        chemin.parent.mkdir(parents=True, exist_ok=True)
        pq.write_table(pa.Table.from_pylist(lignes, schema=AIR_QUALITY_SCHEMA), chemin)

    @respx.mock
    def test_les_jours_hors_fenetre_sont_repris(self, settings):
        self._ancien(settings, ["2026-11-28", "2026-12-07"])
        respx.get(AIR_QUALITY_URL).mock(
            return_value=httpx.Response(200, json=hourly_payload(24, "2026-12-07"))
        )
        result = ingest_air_quality(settings, airports=TWO_AIRPORTS[:1], lookback_days=1)

        # Le 28 novembre n'etait que dans l'ancien fichier : il est repris.
        # Le 7 decembre vient de l'API, plus recente : l'ancien ne l'ecrase pas.
        assert result.repris == 1
        table = _lire_tout(settings)
        jours = {r.date().isoformat() for r in table.column("measured_at").to_pylist()}
        assert jours == {"2026-11-28", "2026-12-07"}
        assert table.num_rows == 48

    def test_reprise_seule_sans_reseau_puis_idempotente(self, settings):
        self._ancien(settings, ["2026-12-05", "2026-12-06"])
        assert reprendre_ancien_fichier(settings) == 2
        assert reprendre_ancien_fichier(settings) == 0

    def test_sans_ancien_fichier(self, settings):
        assert reprendre_ancien_fichier(settings) == 0
