"""Entrepot de service : ce que la demo publique telecharge.

Ce qui compte ici, ce sont les garanties faites au visiteur : il ne lit
jamais un fichier tronque ou a moitie publie, et la table detaillee est bien
reduite sans que les tables agregees perdent leur historique.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import duckdb
import pytest

from skytrace.warehouse import service


@pytest.fixture
def entrepot(settings):
    """Un entrepot minimal : 30 jours de positions et une table agregee."""
    chemin = settings.resolved_duckdb_path
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(chemin)) as connexion:
        connexion.execute("create schema marts")
        connexion.execute("create schema staging")
        connexion.execute(
            "create table marts.fct_aircraft_positions as "
            "select timestamptz '2026-12-01 12:00:00+00' - to_days(i) as snapshot_at, "
            "'abc' || i as aircraft_icao24 from range(30) t(i)"
        )
        connexion.execute(
            "create table marts.fct_flights as "
            "select timestamptz '2026-11-30 08:00:00+00' - to_days(i) as last_seen, "
            "'v' || i as flight_id from range(20) t(i)"
        )
        connexion.execute(
            "create table marts.fct_traffic_hourly as select range as n from range(1000)"
        )
        connexion.execute("create table staging.interne as select 1 as x")
    return chemin


def test_la_table_detaillee_est_reduite_et_les_agregats_gardent_tout(entrepot, tmp_path):
    cible = tmp_path / "service.duckdb"

    resume = service.construire(entrepot, cible, jours=7)

    with duckdb.connect(str(cible), read_only=True) as connexion:
        positions = connexion.execute(
            "select count(*) from marts.fct_aircraft_positions"
        ).fetchone()
        agregats = connexion.execute("select count(*) from marts.fct_traffic_hourly").fetchone()
        vols = connexion.execute("select count(*) from marts.fct_flights").fetchone()
        schemas = {
            ligne[0]
            for ligne in connexion.execute(
                "select distinct schema_name from duckdb_tables()"
            ).fetchall()
        }
    assert positions[0] == 7 == resume["positions_detaillees"]
    assert agregats[0] == 1000
    assert vols[0] == 7, "les vols sont reduits a leurs 7 derniers jours, eux aussi"
    assert schemas == {"marts", "journal", "pipeline", "prevision"}, (
        "les schemas internes de dbt n'ont rien a faire en ligne"
    )


def test_publier_puis_telecharger(settings, entrepot, tmp_path):
    manifeste = service.publier(settings, jours=7)
    destination = tmp_path / "demo" / "skytrace.duckdb"

    assert service.telecharger(settings, destination) == "telecharge"
    assert service.empreinte(destination) == manifeste["sha256"]
    assert service.telecharger(settings, destination) == "a_jour"


def test_l_avancement_va_jusqu_au_dernier_octet(settings, entrepot, tmp_path, monkeypatch):
    manifeste = service.publier(settings, jours=7)
    monkeypatch.setattr(service, "_BLOC", 4096)
    vus = []
    service.telecharger(
        settings, tmp_path / "x.duckdb", avancement=lambda recu, total: vus.append((recu, total))
    )
    recus = [recu for recu, _ in vus]
    assert len(vus) > 1
    assert recus == sorted(recus)
    assert vus[-1] == (manifeste["octets"], manifeste["octets"])


def test_aucun_manifeste_nest_pas_une_erreur(settings, tmp_path):
    assert service.telecharger(settings, tmp_path / "x.duckdb") == "absent"


def test_un_fichier_altere_est_rejete_et_lancien_reste_en_place(settings, entrepot, tmp_path):
    service.publier(settings, jours=7)
    destination = tmp_path / "demo" / "skytrace.duckdb"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"ancien entrepot")

    manifeste_chemin = settings.resolved_data_dir / service.MANIFESTE
    manifeste = json.loads(manifeste_chemin.read_text())
    (settings.resolved_data_dir / manifeste["cle"]).write_bytes(b"fichier tronque")

    with pytest.raises(ValueError, match="empreinte"):
        service.telecharger(settings, destination)
    assert destination.read_bytes() == b"ancien entrepot"
    assert not destination.with_name(destination.name + ".telechargement").exists()


@pytest.mark.parametrize(
    "cle",
    ["../../etc/passwd", "raw/opensky_states/x.parquet", "service/skytrace-x.duckdb"],
)
def test_un_manifeste_mal_forme_est_refuse(settings, tmp_path, cle):
    """Le manifeste est lu sur le reseau : sa cle ne peut designer que nos fichiers."""
    manifeste = settings.resolved_data_dir / service.MANIFESTE
    manifeste.parent.mkdir(parents=True)
    manifeste.write_text(json.dumps({"cle": cle, "sha256": "0" * 64}))

    with pytest.raises(ValueError, match="mal forme"):
        service.telecharger(settings, tmp_path / "x.duckdb")


def test_seules_les_deux_dernieres_versions_restent(settings, entrepot):
    for heure in range(4):
        service.publier(settings, maintenant=datetime(2026, 12, 5, heure, tzinfo=UTC))

    versions = sorted(p.name for p in (settings.resolved_data_dir / "service").glob("*.duckdb"))
    assert versions == ["skytrace-20261205T020000Z.duckdb", "skytrace-20261205T030000Z.duckdb"]


def test_un_nom_de_table_inattendu_bloque_la_publication(settings, tmp_path):
    chemin = settings.resolved_duckdb_path
    chemin.parent.mkdir(parents=True, exist_ok=True)
    with duckdb.connect(str(chemin)) as connexion:
        connexion.execute("create schema marts")
        connexion.execute('create table marts."x; drop table y" as select 1 as a')

    with pytest.raises(ValueError, match="inattendu"):
        service.construire(chemin, tmp_path / "s.duckdb")


def test_les_editions_du_journal_sont_copiees(entrepot, tmp_path):
    cible = tmp_path / "service.duckdb"
    editions = [{"jour": "2026-12-04", "titre": "Un titre avec ' apostrophe"}]

    resume = service.construire(entrepot, cible, jours=7, editions=editions)

    with duckdb.connect(str(cible), read_only=True) as connexion:
        jour, contenu = connexion.execute("select jour, edition from journal.editions").fetchone()
    assert str(jour) == "2026-12-04"
    assert json.loads(contenu)["titre"] == "Un titre avec ' apostrophe"
    assert resume["editions_journal"] == 1


def test_une_archive_illisible_ne_bloque_pas_la_publication(settings, entrepot, monkeypatch):
    from skytrace.agent import journal

    def panne(_):
        raise OSError("bucket injoignable")

    monkeypatch.setattr(journal, "lire_editions", panne)
    manifeste = service.publier(settings, jours=7)
    assert manifeste["editions_journal"] == 0


# ---------------------------------------------------------------------------
# Telechargement en tache de fond (tableau de bord)
# ---------------------------------------------------------------------------
class HorlogeReglable:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def test_un_telechargement_lent_ne_bloque_pas_la_page():
    import threading
    import time

    libere = threading.Event()

    def telecharger():
        libere.wait(5)
        return "telecharge"

    fond = service.TelechargementDeFond(telecharger, intervalle_s=120)
    debut = time.perf_counter()
    assert fond.demander() is True
    assert time.perf_counter() - debut < 0.5, "demander() a attendu le telechargement"
    assert fond.etat is None
    libere.set()
    fond.attendre(5)
    assert fond.etat == "telecharge"


def test_un_seul_telechargement_a_la_fois():
    import threading

    libere = threading.Event()
    appels = []

    def telecharger():
        appels.append(1)
        libere.wait(5)
        return "a_jour"

    horloge = HorlogeReglable()
    fond = service.TelechargementDeFond(telecharger, intervalle_s=120, horloge=horloge)
    assert fond.demander() is True
    horloge.t += 1000  # meme l'intervalle ecoule, le fil en cours suffit
    assert fond.demander() is False
    libere.set()
    fond.attendre(5)
    assert appels == [1]


def test_une_verification_par_intervalle():
    appels = []
    horloge = HorlogeReglable()
    fond = service.TelechargementDeFond(
        lambda: appels.append(1) or "a_jour", intervalle_s=120, horloge=horloge
    )
    assert fond.demander() is True
    fond.attendre(5)
    horloge.t += 60
    assert fond.demander() is False
    horloge.t += 61
    assert fond.demander() is True
    fond.attendre(5)
    assert appels == [1, 1]


def test_un_echec_est_garde_et_le_suivant_l_efface():
    reponses = [OSError("R2 injoignable"), "telecharge"]

    def telecharger():
        reponse = reponses.pop(0)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    horloge = HorlogeReglable()
    fond = service.TelechargementDeFond(telecharger, intervalle_s=120, horloge=horloge)
    fond.demander()
    fond.attendre(5)
    assert fond.erreur == "OSError: R2 injoignable"
    assert fond.etat is None
    horloge.t += 121
    fond.demander()
    fond.attendre(5)
    assert (fond.etat, fond.erreur) == ("telecharge", None)


def test_attendre_sans_telechargement_rend_la_main():
    service.TelechargementDeFond(lambda: "a_jour", intervalle_s=120).attendre(0.1)


def test_une_panne_de_r2_n_est_pas_une_absence(settings, tmp_path, monkeypatch):
    """Prise pour « rien de publie », elle lancait une reconstruction complete."""

    class Panne:
        def open_input_stream(self, _chemin):
            raise OSError("R2 injoignable")

    monkeypatch.setattr(service, "_stockage", lambda _settings: (Panne(), "racine"))
    with pytest.raises(OSError, match="injoignable"):
        service.telecharger(settings, tmp_path / "x.duckdb")


def test_apres_un_echec_on_reessaie_vite():
    horloge = HorlogeReglable()

    def telecharger():
        raise OSError("R2 injoignable")

    fond = service.TelechargementDeFond(telecharger, intervalle_s=120, horloge=horloge)
    assert fond.demander()
    fond.attendre(5)
    horloge.t += 5
    assert not fond.demander(), "pas de martelage"
    horloge.t += 6
    assert fond.demander()
    fond.attendre(5)
