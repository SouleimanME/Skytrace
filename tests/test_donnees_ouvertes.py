"""Données ouvertes : seules les tables de la liste sortent, et la console ne voit qu'elles."""

from __future__ import annotations

import io
from pathlib import Path

import duckdb
import pyarrow.parquet as pq
import pytest

from skytrace import donnees_ouvertes as ouvert
from skytrace.agent.sql import QueryFailedError, Sandbox, UnsafeQueryError

DBT = Path(__file__).resolve().parents[1] / "dbt" / "skytrace"


@pytest.fixture
def entrepot(tmp_path):
    chemin = tmp_path / "service.duckdb"
    with duckdb.connect(str(chemin)) as c:
        c.execute("create schema marts")
        c.execute(
            "create table marts.fct_aircraft_positions as "
            "select 'abc123' as aircraft_icao24, 'secret' as callsign"
        )
        c.execute(
            "create table marts.fct_open_zone_hourly as select * from (values "
            "('LOS', 'Afrique', 0), ('JFK', 'Amérique du Nord', 589)) t(zone, continent, appareils)"
        )
        c.execute(
            "create table marts.dim_airline as select 'AFR' as airline_icao, 'Air France' as n"
        )
    return chemin


@pytest.fixture
def base(entrepot, tmp_path):
    cible = tmp_path / "ouvert" / "ouvert.duckdb"
    comptes = ouvert.construire_base(entrepot, cible)
    assert comptes == {"fct_open_zone_hourly": 2, "dim_airline": 1}
    return cible


def test_la_base_ne_contient_que_les_tables_ouvertes(base):
    with duckdb.connect(str(base), read_only=True) as c:
        tables = {r[0] for r in c.execute("select table_name from duckdb_tables()").fetchall()}
    assert tables == {"fct_open_zone_hourly", "dim_airline"}
    assert not list(base.parent.glob("*.tmp")), "aucun fichier provisoire ne reste"


def test_reconstruire_remplace_sans_casser(base, entrepot):
    assert ouvert.construire_base(entrepot, base) == {"fct_open_zone_hourly": 2, "dim_airline": 1}


@pytest.mark.parametrize(
    "requete",
    [
        "select * from fct_aircraft_positions",
        "select * from marts.fct_aircraft_positions",
        "select * from read_parquet('C:/Windows/win.ini')",
        "select * from read_text('README.md')",
        "select * from glob('*')",
    ],
)
def test_la_console_n_atteint_rien_d_autre(base, requete):
    with pytest.raises(QueryFailedError):
        Sandbox(base, timeout_seconds=5).run(requete)


def test_aucun_secret_visible(base):
    assert Sandbox(base).run("select * from duckdb_secrets()").row_count == 0


@pytest.mark.parametrize(
    "requete",
    [
        "attach 'service.duckdb' as s",
        "drop table dim_airline",
        "select 1; drop table dim_airline",
        "copy dim_airline to 'sortie.csv'",
        "install httpfs",
        "set enable_external_access = true",
    ],
)
def test_la_console_refuse_tout_sauf_select(base, requete):
    with pytest.raises((UnsafeQueryError, QueryFailedError)):
        Sandbox(base).run(requete)
    with duckdb.connect(str(base), read_only=True) as c:
        assert c.execute("select count(*) from dim_airline").fetchone() == (1,)


def test_la_console_repond_sur_les_tables_ouvertes(base):
    resultat = Sandbox(base).run(
        "select continent, sum(appareils) as n from fct_open_zone_hourly group by 1 order by 2"
    )
    assert resultat.frame.to_dict("list") == {
        "continent": ["Afrique", "Amérique du Nord"],
        "n": [0, 589],
    }


def test_export_parquet_csv_et_liste_fermee(base):
    table = pq.read_table(io.BytesIO(ouvert.exporter(base, "fct_open_zone_hourly", "parquet")))
    assert table.num_rows == 2
    csv = ouvert.exporter(base, "dim_airline", "csv").decode("utf-8")
    assert csv.splitlines()[0] == "airline_icao,n"
    with pytest.raises(KeyError):
        ouvert.exporter(base, "fct_aircraft_positions", "parquet")
    with pytest.raises(KeyError):
        ouvert.exporter(base, 'dim_airline" ; drop table x; --', "csv")
    with pytest.raises(ValueError):
        ouvert.exporter(base, "fct_open_positions", "csv")
    with pytest.raises(ValueError):
        ouvert.exporter(base, "dim_airline", "json")


def test_colonnes_dans_l_ordre(base):
    assert ouvert.colonnes(base, "fct_open_zone_hourly") == [
        ("zone", "VARCHAR"),
        ("continent", "VARCHAR"),
        ("appareils", "INTEGER"),
    ]


def test_chaque_table_ouverte_est_documentee():
    docs = ouvert.dictionnaire(DBT)
    assert set(docs) == set(ouvert.PAR_NOM)
    for nom in ("fct_open_positions", "fct_open_zone_hourly"):
        assert "ODbL" in docs[nom]["description"]
        assert all(docs[nom]["colonnes"].values()), f"colonne sans description dans {nom}"


def test_limiteur_partage():
    temps = [0.0]
    limiteur = ouvert.Limiteur(capacite=2, par_minute=60, horloge=lambda: temps[0])
    assert limiteur.prendre() and limiteur.prendre()
    assert not limiteur.prendre()
    temps[0] = 1.0
    assert limiteur.prendre(), "un jeton par seconde à 60 par minute"
    assert not limiteur.prendre()


def test_la_page_et_un_telechargement_lisent_la_base_ensemble(base):
    """DuckDB refuse deux configurations sur un fichier ouvert : toute la page
    passe donc par `lecture`, et la console par son propre processus."""
    with ouvert.lecture(base) as page:
        assert page.execute("select count(*) from dim_airline").fetchone() == (1,)
        assert ouvert.exporter(base, "dim_airline", "csv")
        assert Sandbox(base).run("select * from dim_airline").row_count == 1
    source = (Path(__file__).resolve().parents[1] / "dashboard" / "donnees.py").read_text(
        encoding="utf-8"
    )
    assert "duckdb.connect" not in source
