"""Prévision du trafic à 24 h : pas de fuite du futur, un backtest honnête, une archive lisible."""

from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from skytrace import prevision


def releves(semaines: int = 9, *, bruit: float = 0.02, graine: int = 0) -> pd.DataFrame:
    """Un trafic synthétique : cycle journalier, creux le week-end, un peu de bruit."""
    rng = np.random.default_rng(graine)
    heures = pd.date_range("2026-09-01", periods=semaines * 168, freq="h", tz="UTC")
    jour = 8000 + 3000 * np.sin(2 * np.pi * (heures.hour - 9) / 24)
    semaine = np.where(heures.dayofweek >= 5, 0.9, 1.0)
    en_vol = jour * semaine * (1 + bruit * rng.standard_normal(len(heures)))
    return pd.DataFrame({"snapshot_at": heures + pd.Timedelta(minutes=12), "en_vol": en_vol})


class TestSerie:
    def test_mediane_par_heure_et_trous(self):
        frame = pd.DataFrame(
            {
                "snapshot_at": pd.to_datetime(
                    [
                        "2026-12-01 10:05",
                        "2026-12-01 10:40",
                        "2026-12-01 10:50",
                        "2026-12-01 12:10",
                    ],
                    utc=True,
                ),  # fmt: skip
                "en_vol": [100, 300, 200, 50],
            }
        )
        serie = prevision.serie_horaire(frame)
        assert serie.tolist()[0] == 200 and np.isnan(serie.iloc[1]) and serie.iloc[2] == 50

    def test_releve_tronque_retire(self):
        serie = prevision.serie_horaire(releves(6, bruit=0))
        instant = serie.index[-30]
        serie[instant] = 0.1 * serie[instant]
        assert np.isnan(prevision.nettoyer(serie)[instant])

    def test_la_normale_ne_regarde_que_le_passe(self):
        serie = prevision.serie_horaire(releves(6, bruit=0))
        avant = prevision.normale(serie)
        serie.iloc[-1] = 1e9  # le dernier point ne change aucune normale passée
        assert prevision.normale(serie).iloc[:-1].equals(avant.iloc[:-1])


class TestJeu:
    def test_aucune_variable_ne_voit_la_cible_ni_apres_l_origine(self):
        """Modifier tout ce qui suit l'origine ne doit changer aucune variable de la prévision."""
        serie = prevision.serie_horaire(releves(6))
        origine = serie.index[-30]
        avant = prevision.jeu(serie[:origine], origines=pd.DatetimeIndex([origine]))
        trafiquee = serie.copy()
        trafiquee[trafiquee.index > origine] *= 3
        apres = prevision.jeu(trafiquee, origines=pd.DatetimeIndex([origine]))
        colonnes = [*prevision.VARIABLES, "normale", "veille"]
        pd.testing.assert_frame_equal(avant[colonnes], apres[colonnes])
        assert len(avant) == prevision.HORIZON and avant["y"].isna().all()

    def test_apprentissage_sans_cible_manquante(self):
        serie = prevision.serie_horaire(releves(6))
        serie.iloc[-10:-5] = np.nan
        lignes = prevision.jeu(serie)
        assert lignes["y"].notna().all()
        assert lignes["horizon"].between(1, prevision.HORIZON).all()


class TestPrevoir:
    @pytest.fixture(scope="class")
    def doc(self):
        return prevision.prevoir(releves(), maintenant=datetime(2026, 11, 3, 0, 20, tzinfo=UTC))

    def test_backtest_et_modele_retenu(self, doc):
        modeles = doc["evaluation"]["modeles"]
        assert set(modeles) == set(prevision.MODELES)
        assert len(doc["evaluation"]["plis"]) == prevision.PLIS
        meilleur = min(modeles, key=lambda n: modeles[n]["erreur_moyenne"])
        assert doc["modele"] == meilleur, "le modèle publié est celui qui gagne le backtest"
        for m in modeles.values():
            assert len(m["erreur_par_horizon"]) == prevision.HORIZON

    def test_vingt_quatre_points_dans_leur_plage(self, doc):
        points = pd.DataFrame(doc["points"])
        assert points["horizon"].tolist() == list(range(1, 25))
        assert (points["bas"] <= points["prevision"]).all()
        assert (points["prevision"] <= points["haut"]).all()
        assert pd.Timestamp(points["heure"].iloc[0]) == pd.Timestamp(doc["origine"]) + pd.Timedelta(
            hours=1
        )

    def test_trafic_regulier_bien_prevu(self, doc):
        """Sur un trafic sans surprise, les modèles saisonniers font moins de 5 % d'erreur."""
        assert doc["evaluation"]["modeles"]["saisonniere"]["erreur_moyenne"] < 0.05
        assert doc["evaluation"]["modeles"][doc["modele"]]["erreur_moyenne"] < 0.05

    def test_historique_trop_court(self):
        assert prevision.prevoir(releves(3)) is None


class TestArchive:
    def test_archiver_relire_et_mettre_a_plat(self, settings):
        assert not settings.uses_r2
        doc = prevision.prevoir(releves(), maintenant=datetime(2026, 11, 3, 0, 20, tzinfo=UTC))
        prevision.archiver(settings, doc)
        abime = {"emise_le": "2026-11-03T01:00:00+00:00", "points": "pas une liste"}
        prevision.archiver(settings, abime)

        docs = prevision.lire(settings, jours=400)
        assert len(docs) == 2
        lignes = prevision.lignes_points(docs)
        assert len(lignes) == prevision.HORIZON, "le document abîmé est ignoré"
        assert {ligne[-1] for ligne in lignes} == {doc["modele"]}


def test_commande_prevoir_lit_l_entrepot_et_archive(settings, monkeypatch, tmp_path):
    """La vraie requête sur un entrepôt miniature, jusqu'à l'archive locale."""
    import argparse

    import duckdb

    from skytrace.commandes import exploitation

    frame = releves()
    lignes = frame.loc[frame.index.repeat(2)].reset_index(drop=True)
    lignes["flight_phase"] = ["croisiere", "sol"] * len(frame)
    lignes["is_position_stale"] = False
    lignes["ingestion_region"] = "world"
    chemin = settings.resolved_duckdb_path
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(chemin)) as c:
        c.execute("create schema marts")
        # Une position par avion en vol : on les multiplie selon `en_vol`.
        c.execute(
            "create table marts.fct_aircraft_positions as "
            "select snapshot_at, flight_phase, is_position_stale, ingestion_region "
            "from lignes, range(cast(case when flight_phase = 'sol' then 3 "
            "else round(en_vol / 100) end as bigint))"
        )
    monkeypatch.setattr(exploitation, "get_settings", lambda: settings)

    assert exploitation.cmd_prevoir(argparse.Namespace()) == 0
    (doc,) = prevision.lire(settings, jours=400)
    # 100 fois moins d'avions qu'en vrai, et les avions au sol ne comptent pas.
    assert 50 < doc["derniere_valeur"] < 120
    assert len(doc["points"]) == prevision.HORIZON
