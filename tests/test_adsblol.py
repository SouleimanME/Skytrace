"""Relevé ouvert adsb.lol : vie privée, déduplication, quota, une écriture par heure."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pyarrow.parquet as pq
import pytest
from pydantic import SecretStr

from skytrace.ingestion import adsblol

MAINTENANT = datetime(2026, 12, 7, 11, 17, tzinfo=UTC)
NOW_MS = int(MAINTENANT.timestamp() * 1000)


def avion(hex_, **champs):
    base = {"hex": hex_, "lat": 48.9, "lon": 2.4, "alt_baro": 35000, "gs": 450.2,
            "track": 91.0, "seen_pos": 1.2, "dst": 50.0, "type": "adsb_icao",
            "flight": "AFR123  ", "r": "F-GKXA", "t": "A320"}  # fmt: skip
    return base | champs


class TestLignes:
    def test_filtre_vie_privee_et_perimes(self):
        reponse = {
            "now": NOW_MS,
            "ac": [
                avion("39AC45"),
                avion("a00001", dbFlags=8),  # LADD
                avion("a00002", dbFlags=4),  # PIA
                avion("~2f0001"),  # pas une adresse OACI
                avion("3c0001", seen_pos=300),  # périmé
                avion("3c0002", lat=None),  # sans position
                avion("3c0003", alt_baro="ground", gs=None),
                "pas un avion",
            ],
        }
        lignes = adsblol.lignes_de_zone(reponse, adsblol.ZONES[1], MAINTENANT)
        assert [ligne["hex"] for ligne in lignes] == ["39ac45", "3c0003"]
        vol, sol = lignes
        assert vol["callsign"] == "AFR123" and vol["altitude_ft"] == 35000 and not vol["au_sol"]
        assert sol["au_sol"] and sol["altitude_ft"] is None and sol["vitesse_kt"] is None
        assert vol["snapshot_at"] == MAINTENANT

    def test_valeurs_douteuses_ignorees(self):
        reponse = {"now": NOW_MS, "ac": [avion("3c0004", gs="vite", track=True, dbFlags="x")]}
        (ligne,) = adsblol.lignes_de_zone(reponse, adsblol.ZONES[0], MAINTENANT)
        assert ligne["vitesse_kt"] is None and ligne["cap_deg"] is None


def client(repondre):
    return httpx.Client(base_url="https://adsb.example", transport=httpx.MockTransport(repondre))


class TestReleve:
    @pytest.fixture
    def local(self, settings):
        assert not settings.uses_r2
        return settings

    def test_ecrit_dedoublonne_et_saute_l_heure_suivante(self, local):
        appels = []

        def repondre(requete):
            appels.append(requete.url.path)
            # Le même appareil vu de Londres (180 NM) et de Paris (40 NM).
            if "/51.47/" in requete.url.path:
                return httpx.Response(200, json={"now": NOW_MS, "ac": [avion("39ac45", dst=180.0)]})
            if "/49.01/" in requete.url.path:
                return httpx.Response(200, json={"now": NOW_MS, "ac": [avion("39ac45", dst=40.0)]})
            return httpx.Response(200, json={"now": NOW_MS, "ac": []})

        releve = adsblol.ingest_adsblol(
            local, http=client(repondre), maintenant=MAINTENANT, pause_s=0
        )
        assert releve.zones == len(adsblol.ZONES) and releve.lignes == 1
        assert releve.cle == "adsblol/ingest_date=2026-12-07/zones_11.parquet"
        assert appels[0] == "/v2/point/51.47/-0.45/250"

        table = pq.read_table(local.resolved_data_dir / "raw" / releve.cle)
        assert table.column("zone").to_pylist() == ["CDG"], "rattaché à la zone la plus proche"
        zones = pq.read_table(local.resolved_data_dir / "raw" / adsblol.CLE_ZONES)
        assert zones.num_rows == len(adsblol.ZONES)
        cle = adsblol.cle_horaire(MAINTENANT, adsblol.PREFIXE_INTERROGATIONS)
        interrogations = pq.read_table(local.resolved_data_dir / "raw" / cle).to_pylist()
        assert len(interrogations) == len(adsblol.ZONES)
        assert interrogations[0]["appareils_recus"] == 1
        assert interrogations[0]["heure"] == MAINTENANT.replace(minute=0, second=0)

        appels.clear()
        encore = adsblol.ingest_adsblol(local, http=client(repondre), maintenant=MAINTENANT)
        assert encore.saute and not appels, "rejouer dans l'heure ne redemande rien"

    def test_quota_atteint_ecrit_un_releve_partiel(self, local):
        def repondre(requete):
            if "/51.47/" in requete.url.path:
                return httpx.Response(200, json={"now": NOW_MS, "ac": [avion("39ac45")]})
            return httpx.Response(429, headers={"Retry-After": "3600"})

        releve = adsblol.ingest_adsblol(
            local, http=client(repondre), maintenant=MAINTENANT, pause_s=0
        )
        assert releve.zones == 1 and releve.lignes == 1
        cle = adsblol.cle_horaire(MAINTENANT, adsblol.PREFIXE_INTERROGATIONS)
        interrogees = pq.read_table(local.resolved_data_dir / "raw" / cle).column("zone")
        assert interrogees.to_pylist() == ["LHR"], "une zone refusée n'est pas une zone vide"

    def test_rafale_attendue_puis_zone_redemandee(self, local):
        vus = []

        def repondre(requete):
            vus.append(requete.url.path)
            if len(vus) == 2:
                return httpx.Response(429, headers={"Retry-After": "2"})
            return httpx.Response(200, json={"now": NOW_MS, "ac": []})

        releve = adsblol.ingest_adsblol(
            local, http=client(repondre), maintenant=MAINTENANT, pause_s=0
        )
        assert releve.zones == len(adsblol.ZONES)
        assert vus[1] == vus[2], "la zone refusée pour rafale est redemandée"

    def test_panne_totale_n_ecrit_rien(self, local):
        releve = adsblol.ingest_adsblol(
            local, http=client(lambda _r: httpx.Response(503)), maintenant=MAINTENANT, pause_s=0
        )
        assert releve.cle is None
        assert not (local.resolved_data_dir / "raw" / "adsblol").exists()

    def test_cle_envoyee_en_en_tete_jamais_vide(self, local, monkeypatch):
        vues = []

        class Espion(httpx.Client):
            def __init__(self, **kwargs):
                vues.append(kwargs["headers"])
                super().__init__(
                    transport=httpx.MockTransport(lambda _r: httpx.Response(503)), **kwargs
                )

        monkeypatch.setattr(adsblol.httpx, "Client", Espion)
        for valeur in ("", "cle-de-test"):
            reglages = local.model_copy(update={"adsblol_api_key": SecretStr(valeur)})
            adsblol.ingest_adsblol(reglages, maintenant=MAINTENANT, pause_s=0)
        assert "x-api-key" not in vues[0] and vues[1]["x-api-key"] == "cle-de-test"


def test_pipeline_ne_l_appelle_pas_si_desactive(settings, monkeypatch):
    from skytrace.commandes import pipeline

    assert not settings.adsblol_enabled, "la suite de tests coupe adsb.lol"
    monkeypatch.setattr(adsblol, "ingest_adsblol", lambda *_a, **_k: pytest.fail("appel réseau"))
    pipeline._maybe_ingest_adsblol(settings)
