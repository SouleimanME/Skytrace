"""Le bac a sable SQL de l'agent : ce qu'un texte malveillant ne doit pas obtenir.

L'agent ecrit du SQL a partir de ce que tape un visiteur anonyme. Ces tests
decrivent ce qu'aucune requete ne doit pouvoir faire, quelle que soit la
facon dont on la formule : ecrire, lire un fichier du serveur, charger une
extension, tourner sans fin. Ils tournent sur un entrepot jetable.
"""

from __future__ import annotations

import subprocess
import sys

import duckdb
import pandas as pd
import pytest

from skytrace.agent import sql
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


def test_le_bac_cohabite_avec_le_radar(mini_warehouse):
    """Le radar tient l'entrepot ouvert sous d'autres reglages : DuckDB refuse
    deux configurations pour un meme fichier dans une meme instance. Le
    copilote echouait alors (et le radar avec lui)."""
    import duckdb

    base, _ = mini_warehouse
    with duckdb.connect(
        str(base), read_only=True, config={"memory_limit": "1GB", "threads": 2}
    ) as radar:
        requete = "select count(*) from marts.dim_airport"
        attendu = radar.execute(requete).fetchone()[0]
        assert Sandbox(base).run(requete).frame.iloc[0, 0] == attendu
    with (
        Sandbox(base).connect(),
        duckdb.connect(
            str(base), read_only=True, config={"memory_limit": "1GB", "threads": 2}
        ) as radar,
    ):
        assert radar.execute(requete).fetchone()[0] == attendu


def test_le_bac_reste_ferme_meme_sans_validation(mini_warehouse, tmp_path):
    """Le parseur n'est que la premiere barriere : la session tient seule."""
    import duckdb

    base, _ = mini_warehouse
    interdits = [
        "create table marts.intrus (a int)",
        "drop table marts.dim_airport",
        f"attach '{(tmp_path / 'x.duckdb').as_posix()}' as x",
        f"copy (select 1) to '{(tmp_path / 'x.csv').as_posix()}'",
        "set enable_external_access = true",
        "set memory_limit = '64GB'",
        "install httpfs",
    ]
    with Sandbox(base).connect() as connexion:
        for ordre in interdits:
            with pytest.raises(duckdb.Error):
                connexion.execute(ordre)
    assert not list(tmp_path.glob("x.*"))


@pytest.mark.parametrize(
    "requete",
    [
        "select repeat('a', 2000000000)",
        "select printf('%2000000000d', 1)",
        "select range(2000000000)",
    ],
)
def test_une_fonction_gourmande_n_emporte_pas_le_site(mini_warehouse, requete):
    """DuckDB ne compte pas cette memoire : seul le processus a part la borne."""
    base, _ = mini_warehouse
    with pytest.raises(QueryFailedError):
        Sandbox(base, timeout_seconds=10).run(requete)
    # Le bac repond encore juste apres.
    assert Sandbox(base).run("select 1").row_count == 1


def test_un_resultat_enorme_est_refuse(mini_warehouse):
    base, _ = mini_warehouse
    with pytest.raises(QueryFailedError, match="volumineux"):
        Sandbox(base).run("select repeat('a', 200000) from range(150)")


def test_la_memoire_du_processus_se_lit():
    """Sans cette lecture, la surveillance ne surveillerait rien."""
    processus = subprocess.Popen(
        [sys.executable, "-c", "input()"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL
    )
    try:
        occupe = sql.memoire_residente(processus)
        if sys.platform in ("linux", "win32"):
            assert occupe and 100_000 < occupe < 500_000_000
    finally:
        processus.communicate(b"\n", timeout=20)


def test_les_clefs_du_site_ne_suivent_pas_la_requete(monkeypatch):
    for nom in ("ANTHROPIC_API_KEY", "SKYTRACE_R2_SECRET_ACCESS_KEY", "OPENSKY_CLIENT_SECRET"):
        monkeypatch.setenv(nom, "ne-doit-pas-sortir")
    assert "ne-doit-pas-sortir" not in sql._environnement().values()


def test_les_types_sont_ceux_de_duckdb(mini_warehouse):
    """Le resultat passe par un autre processus : il doit en revenir intact."""
    base, _ = mini_warehouse
    bac = Sandbox(base)
    requete = (
        "select 1 as entier, 1.5::decimal(9, 2) as decimal, 'é' as texte, true as vrai, "
        "null as rien, date '2026-12-12' as jour, timestamptz '2026-12-12 01:44:00+00' as instant, "
        "sum(x) as somme, [1, 2] as liste from range(3) t(x)"
    )
    with bac.connect() as connexion:
        attendu = connexion.execute(requete).df()
    pd.testing.assert_frame_equal(bac.run(requete).frame, attendu)
