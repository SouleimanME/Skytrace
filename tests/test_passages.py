"""Journal des passages : ce que chaque exécution de la collecte a fait."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, date, datetime, timedelta

import duckdb
import httpx
import pytest

from skytrace import passages
from skytrace.agent.quota import DailySpend
from skytrace.commandes import pipeline
from skytrace.opensky.client import OpenSkyClient

DEBUT = datetime(2026, 12, 6, 14, 5, tzinfo=UTC)
GITHUB = {
    "GITHUB_REPOSITORY": "SouleimanME/skytrace",
    "GITHUB_RUN_ID": "19876543210",
    "GITHUB_RUN_ATTEMPT": "2",
    "GITHUB_SERVER_URL": "https://github.com",
}


def _compte_rendu(chemin, resultats, duree=212.4):
    chemin.write_text(json.dumps({"results": resultats, "elapsed_time": duree}), encoding="utf-8")
    return chemin


class TestResumeDbt:
    def test_comptes_et_tests_fautifs(self, tmp_path):
        chemin = _compte_rendu(
            tmp_path / "run_results.json",
            [
                {"unique_id": "model.skytrace.fct_flights", "status": "success"},
                {"unique_id": "model.skytrace.fct_x", "status": "error"},
                {"unique_id": "seed.skytrace.pays", "status": "success"},
                {"unique_id": "test.skytrace.not_null_x.ab12", "status": "pass"},
                {"unique_id": "test.skytrace.plausible_y.cd34", "status": "warn"},
                {"unique_id": "test.skytrace.grain_z.ef56", "status": "fail"},
                {"unique_id": "test.skytrace.autre.0000", "status": "skipped"},
                {"unique_id": "operation.skytrace.on-run-start-0", "status": "success"},
            ],
        )
        assert passages.resume_dbt(chemin) == {
            "modeles_ok": 2,
            "modeles_erreur": 1,
            "tests_ok": 1,
            "tests_avert": 1,
            "tests_echec": 1,
            "tests_erreur": 0,
            "ignores": 1,
            "duree_s": 212.4,
            "tests_fautifs": ["plausible_y", "grain_z"],
            "erreurs": ["fct_x : sans message", "grain_z : sans message"],
        }

    def test_erreurs_avec_leur_cause_avant_les_avertissements(self, tmp_path):
        """Le cas du 8 décembre 2026 : la cause doit se lire dans le journal."""
        message = (
            "Runtime Error in model dim_aircraft (models/marts/dim_aircraft.sql)\n"
            "  Out of Memory Error: failed to offload data block of size 256.0 KiB "
            "(74.0 GiB/74.0 GiB used).\n  This limit was set by ..."
        )
        avertissements = [
            {"unique_id": f"test.skytrace.accepted_range_{i}.ab", "status": "warn"}
            for i in range(12)
        ]
        chemin = _compte_rendu(
            tmp_path / "run_results.json",
            [
                *avertissements,
                {"unique_id": "model.skytrace.dim_aircraft", "status": "error", "message": message},
                {
                    "unique_id": "test.skytrace.lecture.cd",
                    "status": "error",
                    "message": "IO Error: lecture de s3://seau-prive/lac/x.parquet impossible",
                },
            ],
        )
        resume = passages.resume_dbt(chemin)
        # La liste des tests fautifs est pleine d'avertissements...
        assert len(resume["tests_fautifs"]) == passages.ECHECS_MAX
        # ...mais les erreurs ont la leur, cause comprise, adresses retirees.
        assert resume["erreurs"] == [
            "dim_aircraft : Out of Memory Error: failed to offload data block of size "
            "256.0 KiB (74.0 GiB/74.0 GiB used).",
            "lecture : IO Error: lecture de <adresse> impossible",
        ]

    def test_message_trop_long_coupe(self, tmp_path):
        chemin = _compte_rendu(
            tmp_path / "run_results.json",
            [{"unique_id": "model.skytrace.m", "status": "error", "message": "x" * 500}],
        )
        (erreur,) = passages.resume_dbt(chemin)["erreurs"]
        assert len(erreur) <= len("m : ") + passages.MESSAGE_MAX

    def test_absent_ou_illisible(self, tmp_path):
        assert passages.resume_dbt(tmp_path / "absent.json") is None
        (tmp_path / "abime.json").write_text("{ pas du json", encoding="utf-8")
        assert passages.resume_dbt(tmp_path / "abime.json") is None


class TestDocument:
    def test_reussite(self):
        p = passages.Passage(debut=DEBUT, releve="écrit", avions=9876, credits_depenses=4)
        p.credits_restants = 3712
        doc = passages.document(
            p, 0, dbt={"tests_ok": 3}, fin=DEBUT + timedelta(minutes=6), env=GITHUB
        )
        assert doc["issue"] == "réussi" and doc["duree_s"] == 360.0
        assert doc["credits_restants"] == 3712 and doc["tentative"] == 2
        assert doc["execution"] == (
            "https://github.com/SouleimanME/skytrace/actions/runs/19876543210"
        )

    def test_exception_sans_son_message(self):
        """Le message d'une exception peut contenir une adresse ou un secret : seul le type reste."""
        erreur = RuntimeError("https://compte:secret@r2.example/bucket")
        doc = passages.document(passages.Passage(debut=DEBUT), 1, dbt=None, exception=erreur)
        assert doc["issue"] == "exception" and doc["exception"] == "RuntimeError"
        assert "secret" not in json.dumps(doc)

    @pytest.mark.parametrize(
        "env",
        [
            {},
            GITHUB | {"GITHUB_RUN_ID": "12; rm -rf /"},
            GITHUB | {"GITHUB_REPOSITORY": "a/b/../../evil"},
            GITHUB | {"GITHUB_SERVER_URL": "https://ailleurs.example"},
        ],
    )
    def test_lien_seulement_s_il_est_sur(self, env):
        assert passages.lien_execution(env) is None


class TestArchive:
    @pytest.fixture
    def local(self, settings):
        assert not settings.uses_r2
        return settings

    def test_consigner_puis_lire(self, local):
        for heure in (1, 2):
            p = passages.Passage(debut=DEBUT.replace(hour=heure))
            passages.consigner(local, passages.document(p, 0, dbt=None, env={}))
        veille = passages.Passage(debut=DEBUT - timedelta(days=1))
        passages.consigner(local, passages.document(veille, 3, dbt=None, env={}))
        ancien = passages.Passage(debut=DEBUT - timedelta(days=40))
        passages.consigner(local, passages.document(ancien, 0, dbt=None, env={}))

        lus = passages.lire(local, aujourd_hui=DEBUT.date())
        assert [p["issue"] for p in lus] == ["verdict de qualité", "réussi", "réussi"]
        assert (local.resolved_data_dir / "pipeline" / "passages" / "2026-12-06.json").exists()

    def test_fichier_abime_recommence(self, local):
        dossier = local.resolved_data_dir / "pipeline" / "passages"
        dossier.mkdir(parents=True)
        (dossier / "2026-12-06.json").write_text("{ abime", encoding="utf-8")
        passages.consigner(local, passages.document(passages.Passage(debut=DEBUT), 0, dbt=None))
        assert len(passages.lire(local, aujourd_hui=date(2026, 12, 6))) == 1

    def test_ligne_a_plat_et_valeurs_douteuses(self):
        doc = passages.document(
            passages.Passage(debut=DEBUT, avions=12),
            0,
            dbt={"tests_ok": 5, "tests_avert": True, "tests_fautifs": ["a", 3, "b"]},
            env={},
        )
        doc["execution"] = "javascript:alert(1)"
        ligne = dict(zip([n for n, _ in passages.COLONNES], passages.ligne(doc), strict=True))
        assert ligne["tests_ok"] == 5 and ligne["tests_avert"] is None
        assert ligne["tests_fautifs"] == "a, b"
        assert ligne["execution"] is None, "seul un lien GitHub est affiché"
        assert passages.ligne({"debut": "pas une date"}) is None


class TestPipeline:
    def _preparer(self, settings, monkeypatch, tmp_path, *, code_dbt=0, exception=None):
        monkeypatch.setattr(pipeline, "get_settings", lambda: settings)
        monkeypatch.setattr(
            type(settings), "dbt_project_dir", property(lambda _s: tmp_path / "dbt")
        )
        (tmp_path / "dbt" / "target").mkdir(parents=True)

        def ingestion(_args):
            if exception:
                raise exception
            passages.en_cours.releve = "écrit"
            passages.en_cours.avions = 42
            return 0

        def dbt(_args):
            _compte_rendu(
                tmp_path / "dbt" / "target" / "run_results.json",
                [{"unique_id": "test.skytrace.t.0", "status": "pass" if code_dbt == 0 else "fail"}],
            )
            return code_dbt

        monkeypatch.setattr(pipeline, "cmd_ingest_states", ingestion)
        monkeypatch.setattr(pipeline, "cmd_dbt", dbt)
        for nom in ("_maybe_refresh_air_quality", "_maybe_refresh_fleet", "_maybe_refresh_weather"):
            monkeypatch.setattr(pipeline, nom, lambda _s: None)
        monkeypatch.setattr("skytrace.storage.object_age_seconds", lambda *_a, **_k: 0)
        monkeypatch.setattr("skytrace.storage.prune_old_states", lambda *_a, **_k: None)
        monkeypatch.setattr("skytrace.warehouse.tranches.faits_absents", lambda _s: False)

    def test_reussite_consignee(self, settings, monkeypatch, tmp_path):
        self._preparer(settings, monkeypatch, tmp_path)
        assert pipeline.cmd_pipeline(argparse.Namespace(with_reference=False)) == 0
        (doc,) = passages.lire(settings)
        assert doc["issue"] == "réussi" and doc["avions"] == 42
        assert doc["dbt"]["tests_ok"] == 1
        assert passages.en_cours is None

    def test_verdict_consigne_avec_son_code(self, settings, monkeypatch, tmp_path):
        self._preparer(settings, monkeypatch, tmp_path, code_dbt=1)
        assert pipeline.cmd_pipeline(argparse.Namespace(with_reference=False)) == 3
        (doc,) = passages.lire(settings)
        assert doc["issue"] == "verdict de qualité" and doc["dbt"]["tests_fautifs"] == ["t"]

    def test_exception_consignee_puis_relevee(self, settings, monkeypatch, tmp_path):
        self._preparer(settings, monkeypatch, tmp_path, exception=ConnectionError("r2"))
        with pytest.raises(ConnectionError):
            pipeline.cmd_pipeline(argparse.Namespace(with_reference=False))
        (doc,) = passages.lire(settings)
        assert doc["exception"] == "ConnectionError" and doc["releve"] == "absent"

    def test_journal_injoignable_ne_change_pas_le_code(self, settings, monkeypatch, tmp_path):
        self._preparer(settings, monkeypatch, tmp_path)

        def panne(*_a, **_k):
            raise OSError("lac injoignable")

        monkeypatch.setattr(passages, "consigner", panne)
        assert pipeline.cmd_pipeline(argparse.Namespace(with_reference=False)) == 0


def test_solde_opensky_lu_dans_l_en_tete(settings):
    def repondre(_requete):
        return httpx.Response(
            200,
            json={"time": 1_765_000_000, "states": []},
            headers={"X-Rate-Limit-Remaining": "3712"},
        )

    http = httpx.Client(base_url="https://opensky.example", transport=httpx.MockTransport(repondre))
    with OpenSkyClient(settings, http=http) as client:
        assert client.get_states().credits_remaining == 3712


def test_entrepot_de_service_met_les_passages_a_plat(tmp_path):
    from skytrace.warehouse import service

    source = tmp_path / "source.duckdb"
    with duckdb.connect(str(source)) as c:
        c.execute("create schema marts")
        c.execute("create table marts.fct_aircraft_positions as select now() as snapshot_at")
    doc = passages.document(passages.Passage(debut=DEBUT), 0, dbt={"tests_ok": 7}, env=GITHUB)
    resume = service.construire(source, tmp_path / "service.duckdb", passages=[doc, {"x": 1}])
    assert resume["passages"] == 1
    with duckdb.connect(str(tmp_path / "service.duckdb"), read_only=True) as c:
        assert c.execute("select issue, tests_ok from pipeline.passages").fetchall() == [
            ("réussi", 7)
        ]


def test_depense_du_jour_par_usage():
    jour = [date(2026, 12, 6)]
    depense = DailySpend(today=lambda: jour[0])
    depense.add("lectures", 0.001)
    depense.add("lectures", None)
    depense.add("questions", 0.05)
    assert depense.snapshot() == {
        "lectures": {"appels": 2, "cout_usd": 0.001},
        "questions": {"appels": 1, "cout_usd": 0.05},
    }
    jour[0] = date(2026, 12, 7)
    assert depense.snapshot() == {}
