"""Le bac a sable SQL de l'agent : ce qu'un texte malveillant ne doit pas obtenir.

L'agent ecrit du SQL a partir de ce que tape un visiteur anonyme. Ces tests
decrivent ce qu'aucune requete ne doit pouvoir faire, quelle que soit la
facon dont on la formule : ecrire, lire un fichier du serveur, charger une
extension, tourner sans fin. Ils tournent sur un entrepot jetable.
"""

from __future__ import annotations

import duckdb
import pytest

from skytrace.agent.sql import QueryFailedError, Sandbox, UnsafeQueryError, frame_to_text, validate

ECRITURES = [
    "drop table marts.dim_airport",
    "delete from marts.dim_airport",
    "update marts.dim_airport set iata_code = 'XXX'",
    "insert into marts.dim_airport values (3, 'X', 'X', 'X', true, 0, 0)",
    "create table marts.t as select 1",
    "alter table marts.dim_airport add column x int",
    "attach 'autre.duckdb' as autre",
    "copy marts.dim_airport to 'fuite.csv'",
    "export database 'fuite'",
    "install httpfs",
    "load httpfs",
    "pragma database_list",
    "set enable_external_access = true",
    "call pragma_version()",
]


class TestValidation:
    @pytest.mark.parametrize("requete", ECRITURES)
    def test_toute_instruction_autre_qu_une_lecture_est_refusee(self, requete):
        with pytest.raises(UnsafeQueryError):
            validate(requete)

    def test_deux_instructions_sont_refusees(self):
        """Le classique : une lecture inoffensive suivie d'une seconde instruction."""
        with pytest.raises(UnsafeQueryError):
            validate("select 1; select 2")

    @pytest.mark.parametrize(
        "requete",
        [
            "select 1",
            "select 1;",
            "with a as (select 1 as x) select * from a",
            "from marts.dim_airport",
            "select 1 union all select 2",
        ],
    )
    def test_les_lectures_passent(self, requete):
        assert validate(requete)

    def test_une_requete_demesuree_est_refusee(self):
        with pytest.raises(UnsafeQueryError, match="trop longue"):
            validate("select " + "1+" * 5_000 + "1")

    def test_vide(self):
        with pytest.raises(UnsafeQueryError):
            validate("   ")


class TestExecution:
    def test_une_lecture_rend_ses_lignes(self, mini_warehouse):
        base, _ = mini_warehouse
        resultat = Sandbox(base).run("select count(*) as n from marts.dim_airport")
        assert int(resultat.frame.iloc[0]["n"]) == 2
        assert not resultat.truncated

    def test_lire_un_fichier_du_serveur_est_impossible(self, mini_warehouse, tmp_path):
        """LE risque reel : un SELECT valide qui lit les secrets du deploiement."""
        base, _ = mini_warehouse
        secret = tmp_path / ".env"
        secret.write_text("SKYTRACE_R2_SECRET_ACCESS_KEY=ne-doit-pas-sortir\n")
        with pytest.raises(QueryFailedError, match="Permission"):
            Sandbox(base).run(f"select * from read_csv('{secret.as_posix()}')")  # noqa: S608

    def test_lister_les_fichiers_est_impossible(self, mini_warehouse):
        base, _ = mini_warehouse
        with pytest.raises(QueryFailedError):
            Sandbox(base).run("select * from glob('*')")

    def test_une_requete_sans_fin_est_interrompue(self, mini_warehouse):
        base, _ = mini_warehouse
        bac = Sandbox(base, timeout_seconds=0.3)
        with pytest.raises(QueryFailedError, match="interrompue"):
            bac.run("select count(*) from range(100000000000)")

    def test_le_plafond_de_lignes_tronque_et_le_signale(self, mini_warehouse):
        base, _ = mini_warehouse
        resultat = Sandbox(base, max_rows=5).run("select * from range(50)")
        assert resultat.row_count == 5
        assert resultat.truncated

    def test_l_ordre_de_la_requete_est_conserve(self, mini_warehouse):
        """L'enveloppe de plafond ne doit pas defaire un ORDER BY."""
        base, _ = mini_warehouse
        resultat = Sandbox(base).run("select * from range(10) t(x) order by x desc")
        assert resultat.frame["x"].tolist()[:3] == [9, 8, 7]

    def test_rien_n_a_ete_modifie_apres_les_tentatives(self, mini_warehouse):
        base, _ = mini_warehouse
        bac = Sandbox(base)
        for requete in ECRITURES:
            with pytest.raises((UnsafeQueryError, QueryFailedError)):
                bac.run(requete)
        with duckdb.connect(str(base), read_only=True) as c:
            assert c.execute("select count(*) from marts.dim_airport").fetchone()[0] == 2

    def test_entrepot_absent(self, tmp_path):
        with pytest.raises(QueryFailedError, match="introuvable"):
            Sandbox(tmp_path / "absent.duckdb").run("select 1")


class TestRenduTexte:
    def test_csv_compact_et_arrondi(self, mini_warehouse):
        base, _ = mini_warehouse
        frame = Sandbox(base).run("select 1.23456789 as x, 'a' as y").frame
        texte = frame_to_text(frame)
        assert texte.splitlines() == ["x,y", "1.235,a"]

    def test_la_troncature_est_dite_au_modele(self, mini_warehouse):
        base, _ = mini_warehouse
        frame = Sandbox(base).run("select * from range(100)").frame
        texte = frame_to_text(frame, max_rows=10, truncated=True)
        assert "90 lignes supplementaires" in texte
        assert "agreger" in texte

    def test_resultat_vide(self):
        import pandas as pd

        assert frame_to_text(pd.DataFrame()) == "(aucune ligne)"
