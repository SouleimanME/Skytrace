"""Le decoupage par tranches ne doit perdre ni doubler aucune ligne.

Un decoupage qui se trompe d'une borne ne leve aucune erreur : la table se
construit, les tests passent, et il manque simplement des releves ou il y en a
en double. C'est le pire mode de defaillance, donc c'est ce qu'on verrouille
d'abord, par une propriete plutot que par quelques exemples.

Ce fichier existe parce que la premiere construction de la table de faits lit
tout l'historique en une instruction (4,4 Go de pic mesures sur 11,8 millions
de lignes), ce qui a rendu le tableau de bord inaccessible une fois le lac
gonfle par la panne de collecte de septembre 2026.
"""

from __future__ import annotations

import random
from datetime import UTC, date, datetime, timedelta

import pytest

from skytrace.warehouse import tranches
from skytrace.warehouse.tranches import Tranche, planifier

MO = 1_000_000


def jours(debut: date, n: int, taille: int = 10 * MO) -> dict[date, int]:
    return {debut + timedelta(days=i): taille for i in range(n)}


class TestPlanification:
    def test_un_lac_vide_ne_donne_aucune_tranche(self):
        assert planifier({}) == []

    def test_un_lac_qui_tient_en_une_tranche_n_en_donne_aucune(self):
        """La derniere tranche revient au `dbt build` : il l'execute, avec les tests."""
        assert planifier(jours(date(2026, 9, 1), 5, 10 * MO), budget_octets=100 * MO) == []

    def test_les_jours_sont_regroupes_jusqu_au_budget(self):
        plan = planifier(jours(date(2026, 9, 1), 6, 30 * MO), budget_octets=100 * MO)

        # 3 jours par tranche (90 Mo), le second groupe est la derniere tranche.
        assert len(plan) == 1
        assert plan[0].lac_fin == date(2026, 9, 3)
        assert plan[0].snapshot_limite == datetime(2026, 9, 4, tzinfo=UTC)

    def test_un_jour_trop_lourd_forme_sa_propre_tranche(self):
        """On ne coupe pas une partition : c'est l'unite d'elagage du lac."""
        volumes = {
            date(2026, 9, 1): 10 * MO,
            date(2026, 9, 2): 500 * MO,
            date(2026, 9, 3): 10 * MO,
            date(2026, 9, 4): 10 * MO,
        }

        plan = planifier(volumes, budget_octets=100 * MO)

        assert [(t.lac_debut, t.lac_fin) for t in plan] == [
            (None, date(2026, 9, 1)),
            (date(2026, 9, 2), date(2026, 9, 2)),
        ]

    def test_les_jours_du_lac_ne_se_valent_pas(self):
        """Le cas reel : les reessais triplaient le volume quotidien.

        Decouper par nombre de jours donnait des tranches de 173 Mo sur cette
        periode, et l'une d'elles echouait en `Out of Memory` sous 1,5 Go.
        """
        volumes = {**jours(date(2026, 9, 1), 4, 12 * MO), **jours(date(2026, 9, 5), 5, 36 * MO)}

        plan = planifier(volumes, budget_octets=100 * MO)
        sizes = []
        for tranche in plan:
            debut = tranche.lac_debut or min(volumes)
            sizes.append(sum(v for d, v in volumes.items() if debut <= d <= tranche.lac_fin))

        assert all(taille <= 100 * MO for taille in sizes)

    def test_la_premiere_tranche_n_a_pas_de_borne_basse(self):
        plan = planifier(jours(date(2026, 9, 1), 9, 40 * MO), budget_octets=100 * MO)

        assert plan[0].lac_debut is None
        assert "lac_debut" not in plan[0].variables()
        assert all(t.lac_debut is not None for t in plan[1:])

    def test_les_variables_transmises_a_dbt_sont_des_dates_iso(self):
        tranche = Tranche(
            lac_debut=date(2026, 9, 3),
            lac_fin=date(2026, 9, 5),
            snapshot_limite=datetime(2026, 9, 6, tzinfo=UTC),
        )

        assert tranche.variables() == {
            "lac_debut": "2026-09-03",
            "lac_fin": "2026-09-05",
            "snapshot_limite": "2026-09-06T00:00:00+00:00",
        }

    def test_un_budget_nul_est_refuse(self):
        with pytest.raises(ValueError):
            planifier(jours(date(2026, 9, 1), 3), budget_octets=0)


class TestAucuneLignePerdueNiDoublee:
    """La propriete qui compte, verifiee sur des lacs tires au hasard.

    Modele : une ligne est un instant `t` (en secondes) ; elle vit dans la
    partition du jour UTC de `t`, ce que garantit `partition_key`. Une tranche
    la garde si sa partition est lue ET si l'instant est sous la borne haute ET
    au-dessus de ce que les tranches precedentes ont deja charge.
    """

    @pytest.mark.parametrize("graine", range(40))
    def test_chaque_ligne_est_prise_par_exactement_une_tranche(self, graine):
        # Graine fixe : un tirage reproductible, sans rapport avec la securite.
        hasard = random.Random(graine)  # noqa: S311
        premier = date(2026, 8, 17)
        volumes = {}
        for i in range(hasard.randint(1, 45)):
            if hasard.random() < 0.85:  # des jours manquent, comme dans le lac reel
                volumes[premier + timedelta(days=i)] = hasard.choice([1, 12, 36, 250]) * MO
        if not volumes:
            return

        plan = planifier(volumes, budget_octets=hasard.choice([50, 100, 300]) * MO)
        limites = [t.snapshot_limite for t in plan]
        assert limites == sorted(limites), "les bornes hautes doivent croitre"

        derniere = limites[-1] if limites else None
        for jour in volumes:
            for seconde in (
                0,
                1,
                43_200,
                86_399,
            ):  # dont le tout premier et le tout dernier instant
                t = datetime(jour.year, jour.month, jour.day, tzinfo=UTC) + timedelta(
                    seconds=seconde
                )
                prises = []
                deja = None  # borne haute de la tranche precedente
                for rang, tranche in enumerate(plan):
                    lit = (tranche.lac_debut is None or tranche.lac_debut <= jour) and (
                        jour <= tranche.lac_fin
                    )
                    sous_la_borne = t < tranche.snapshot_limite
                    apres_les_precedentes = deja is None or t >= deja
                    if lit and sous_la_borne and apres_les_precedentes:
                        prises.append(rang)
                    deja = tranche.snapshot_limite

                # Une ligne apres la derniere borne appartient au `dbt build`
                # final, qui reprend a `max(snapshot_at)`.
                attendues = 0 if (derniere is None or t >= derniere) else 1
                assert len(prises) == attendues, (
                    f"{t} pris par {len(prises)} tranche(s), {attendues} attendue(s) "
                    f"(graine {graine}, plan {[(x.lac_debut, x.lac_fin) for x in plan]})"
                )


class TestVolumesDuLac:
    def test_les_volumes_sont_cumules_par_partition(self, tmp_path):
        from skytrace.config import Settings

        for jour, heure, octets in (
            ("2026-09-01", "03", 100),
            ("2026-09-01", "04", 50),
            ("2026-09-02", "00", 70),
        ):
            dossier = (
                tmp_path / "raw" / "opensky_states" / f"ingest_date={jour}" / f"ingest_hour={heure}"
            )
            dossier.mkdir(parents=True)
            (dossier / f"states_{heure}.parquet").write_bytes(b"x" * octets)

        reglages = Settings(data_dir=tmp_path)
        volumes = tranches.volumes_du_lac(reglages)

        assert volumes == {date(2026, 9, 1): 150, date(2026, 9, 2): 70}

    def test_un_lac_absent_est_vide_pas_une_erreur(self, tmp_path):
        from skytrace.config import Settings

        assert tranches.volumes_du_lac(Settings(data_dir=tmp_path)) == {}


class TestFaitsAbsents:
    def test_un_entrepot_absent_doit_etre_construit(self, tmp_path):
        from skytrace.config import Settings

        assert tranches.faits_absents(
            Settings(data_dir=tmp_path, duckdb_path=tmp_path / "x.duckdb")
        )

    def test_un_entrepot_sans_la_table_de_faits_doit_etre_construit(self, tmp_path):
        import duckdb

        from skytrace.config import Settings

        chemin = tmp_path / "x.duckdb"
        with duckdb.connect(str(chemin)) as connexion:
            connexion.execute("create schema marts; create table marts.dim_airport (id int)")

        assert tranches.faits_absents(Settings(data_dir=tmp_path, duckdb_path=chemin))

    def test_un_entrepot_avec_la_table_de_faits_n_est_pas_reconstruit(self, tmp_path):
        import duckdb

        from skytrace.config import Settings

        chemin = tmp_path / "x.duckdb"
        with duckdb.connect(str(chemin)) as connexion:
            connexion.execute(
                "create schema marts; create table marts.fct_aircraft_positions (id int)"
            )

        assert not tranches.faits_absents(Settings(data_dir=tmp_path, duckdb_path=chemin))

    def test_une_base_verrouillee_n_est_pas_un_entrepot_vide(self, tmp_path):
        """Repondre vrai lancerait une seconde construction par-dessus la premiere."""
        import duckdb

        from skytrace.config import Settings

        chemin = tmp_path / "x.duckdb"
        ecrivain = duckdb.connect(str(chemin))  # verrou d'ecriture, garde ouvert
        ecrivain.execute("create schema marts; create table marts.fct_aircraft_positions (id int)")
        try:
            assert not tranches.faits_absents(Settings(data_dir=tmp_path, duckdb_path=chemin))
        finally:
            ecrivain.close()


class TestPreRemplissage:
    def _reglages(self, tmp_path):
        from skytrace.config import Settings

        for jour in ("2026-09-01", "2026-09-02", "2026-09-03", "2026-09-04"):
            dossier = tmp_path / "raw" / "opensky_states" / f"ingest_date={jour}" / "ingest_hour=00"
            dossier.mkdir(parents=True)
            (dossier / "states_0.parquet").write_bytes(b"x" * 60)
        return Settings(data_dir=tmp_path, duckdb_path=tmp_path / "w.duckdb")

    def _appels(self, tmp_path, **options):
        appels = []

        def faux(commande, **kwargs):
            appels.append((commande, kwargs))

        tranches.pre_remplir(self._reglages(tmp_path), executer=faux, budget_octets=100, **options)
        return appels

    def test_une_tranche_par_groupe_sauf_la_derniere(self, tmp_path):
        # 4 jours de 60 octets, budget 100 : un jour par groupe, donc 3 tranches
        # et le quatrieme jour revient au `dbt build`.
        assert len(self._appels(tmp_path)) == 3

    def test_chaque_tranche_construit_les_vues_amont_avec_ses_bornes(self, tmp_path):
        commande = self._appels(tmp_path)[1][0]

        assert commande[commande.index("--select") + 1] == (
            "+fct_aircraft_positions +int_positions_near_airports"
        )
        assert '"snapshot_limite"' in commande[commande.index("--vars") + 1]

    def test_le_plein_rafraichissement_ne_touche_que_la_premiere_tranche(self, tmp_path):
        """Le repeter reconstruirait tout a chaque tranche, donc tout d'un coup."""
        appels = self._appels(tmp_path, reconstruction_complete=True)

        assert "--full-refresh" in appels[0][0]
        assert all("--full-refresh" not in commande for commande, _ in appels[1:])

    def test_sans_demande_aucun_plein_rafraichissement(self, tmp_path):
        assert all("--full-refresh" not in c for c, _ in self._appels(tmp_path))

    def test_le_plafond_de_memoire_atteint_dbt(self, tmp_path):
        appels = self._appels(tmp_path, env={"SKYTRACE_DUCKDB_MEMORY_LIMIT": "1500MB"})

        assert all(kw["env"]["SKYTRACE_DUCKDB_MEMORY_LIMIT"] == "1500MB" for _, kw in appels)

    def test_un_echec_de_tranche_interrompt_tout(self, tmp_path):
        """Continuer construirait une table trouee, sans que rien ne le signale."""
        import subprocess

        def echoue(commande, **kwargs):
            raise subprocess.CalledProcessError(1, commande)

        with pytest.raises(subprocess.CalledProcessError):
            tranches.pre_remplir(self._reglages(tmp_path), executer=echoue, budget_octets=100)

    def test_un_lac_vide_ne_lance_rien(self, tmp_path):
        from skytrace.config import Settings

        appels = []
        n = tranches.pre_remplir(
            Settings(data_dir=tmp_path),
            executer=lambda *a, **k: appels.append(a),
            budget_octets=100,
        )

        assert n == 0 and appels == []
