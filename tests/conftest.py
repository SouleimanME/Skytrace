"""Fixtures partagees.

Toutes les fixtures pointent vers des repertoires temporaires : la suite de
tests n'ecrit jamais dans le lac de donnees reel et ne consomme jamais de
credits OpenSky.
"""

from __future__ import annotations

import pytest

from skytrace.config import Settings, get_settings

# Des l'import, pas seulement pendant les tests : `socle.reglages` lit la
# configuration quand un test importe un module du tableau de bord, donc des
# la collecte. Le `.env` du developpeur n'y entre jamais.
Settings.model_config["env_file"] = None


@pytest.fixture(autouse=True)
def _isolate_from_dotenv(monkeypatch):
    """Empeche les tests de lire le `.env` du developpeur.

    pydantic-settings complete les champs non fournis depuis `.env`. Sans cette
    isolation, des identifiants R2 locaux feraient ecrire les tests sur le vrai
    bucket (et ecraseraient les donnees de production). On desactive donc le
    chargement du `.env` pour toute la suite (voir en tete de ce fichier).
    """
    # Le pipeline interroge adsb.lol : jamais depuis la suite de tests.
    monkeypatch.setenv("SKYTRACE_ADSBLOL", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def settings(tmp_path) -> Settings:
    """Configuration isolee, sans identifiants (mode anonyme)."""
    return Settings(
        OPENSKY_CLIENT_ID=None,
        OPENSKY_CLIENT_SECRET=None,
        SKYTRACE_REGION="france",
        SKYTRACE_DATA_DIR=tmp_path / "data",
        SKYTRACE_DUCKDB_PATH=tmp_path / "data" / "warehouse" / "test.duckdb",
        SKYTRACE_DAILY_CREDIT_BUDGET=400,
        SKYTRACE_MAX_RETRIES=3,
    )


@pytest.fixture
def authenticated_settings(tmp_path) -> Settings:
    """Configuration avec identifiants OAuth2 factices."""
    return Settings(
        OPENSKY_CLIENT_ID="client-de-test",
        OPENSKY_CLIENT_SECRET="secret-de-test",
        SKYTRACE_REGION="france",
        SKYTRACE_DATA_DIR=tmp_path / "data",
        SKYTRACE_DUCKDB_PATH=tmp_path / "data" / "warehouse" / "test.duckdb",
    )


@pytest.fixture
def mini_warehouse(tmp_path):
    """Entrepot DuckDB miniature au schema des marts, pour la couche agent.

    Rend (chemin de la base, repertoire dbt). Quelques lignes suffisent : on
    teste le bac a sable, les outils et la boucle, pas la volumetrie.
    """
    import duckdb

    base = tmp_path / "warehouse.duckdb"
    with duckdb.connect(str(base)) as c:
        c.execute("create schema marts")
        c.execute(
            """
            create table marts.fct_aircraft_positions as
            select * from (values
              ('aaa001', timestamptz '2026-09-14 10:00:00+00', 'AFR12', 'France',
               48.8, 2.3, 35000.0, 450.0, false, false, 'croisiere', null, 'world'),
              ('aaa002', timestamptz '2026-09-14 10:00:00+00', 'DLH4', 'Germany',
               50.1, 8.6, 12000.0, 300.0, false, false, 'montee', '7700 test', 'world'),
              ('aaa003', timestamptz '2026-09-14 10:00:00+00', 'AFR99', 'France',
               49.0, 2.5, 0.0, 0.0, true, false, 'sol', null, 'world'),
              ('aaa001', timestamptz '2026-09-14 09:00:00+00', 'AFR12', 'France',
               47.0, 1.0, 34000.0, 440.0, false, false, 'croisiere', null, 'world')
            ) t(aircraft_icao24, snapshot_at, callsign, origin_country, latitude, longitude,
                barometric_altitude_ft, ground_speed_kt, is_on_ground, is_position_stale,
                flight_phase, emergency_kind, ingestion_region)
            """
        )
        c.execute(
            """
            create table marts.dim_aircraft as
            select * from (values ('aaa001', 'Air France'), ('aaa002', 'Lufthansa'),
                                  ('aaa003', 'Air France'))
            t(aircraft_icao24, airline_name)
            """
        )
        c.execute(
            """
            create table marts.dim_airport as
            select * from (values (1, 'CDG', 'Paris CDG (CDG)', 'FR', true, 49.0, 2.55),
                                  (2, 'FRA', 'Frankfurt (FRA)', 'DE', true, 50.03, 8.57))
            t(airport_id, iata_code, airport_label, iso_country, has_scheduled_service,
              latitude, longitude)
            """
        )

    dbt = tmp_path / "dbt"
    (dbt / "models" / "marts").mkdir(parents=True)
    (dbt / "models" / "marts" / "_marts.yml").write_text(
        """
version: 2
models:
  - name: fct_aircraft_positions
    description: >
      Table de faits centrale. Grain : un aeronef observe a un instant donne.
      POURQUOI CE GRAIN. Un long recit de conception que l'agent n'a pas a lire.
    columns:
      - name: flight_phase
        description: Phase de vol deduite du taux de montee.
""",
        encoding="utf-8",
    )
    return base, dbt


@pytest.fixture
def state_vector() -> list:
    """Un vecteur d'etat OpenSky realiste (vol Air France au-dessus de Paris)."""
    return [
        "3944ef",  # icao24
        "AFR23   ",  # callsign, complete par des espaces cote source
        "France",  # origin_country
        1755441600,  # time_position
        1755441605,  # last_contact
        2.3522,  # longitude
        48.8566,  # latitude
        10668.0,  # baro_altitude
        False,  # on_ground
        231.5,  # velocity
        275.3,  # true_track
        0.0,  # vertical_rate
        None,  # sensors
        10700.0,  # geo_altitude
        "1000",  # squawk
        False,  # spi
        0,  # position_source
        3,  # category
    ]
