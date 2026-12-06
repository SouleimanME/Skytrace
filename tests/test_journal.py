"""Journal du ciel : faits, vérification des chiffres, rédaction, archive, page.

La garantie centrale se teste sans modèle : un nombre écrit qui ne figure
pas dans les faits cités par son paragraphe ne paraît pas.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from types import SimpleNamespace

import duckdb
import pytest

from skytrace import edition as page
from skytrace.agent import journal
from skytrace.agent.sql import Sandbox, validate

JOUR = date(2026, 12, 4)

FAITS = {
    "trafic": {
        "titre": "Avions en vol",
        "sql": "select 1",
        "lignes": [{"moyenne": 7524, "pic": 10322, "heure_pic_utc": "18:43"}],
    },
    "normale": {
        "titre": "Normale",
        "sql": "select 2",
        "lignes": [{"moyenne_reference": 7796, "ecart_pct": -3.5}],
    },
    "vols": {"titre": "Vols", "sql": "select 3", "lignes": [{"vols": 111409}]},
}


def redaction(*paragraphes, titre="Un vendredi calme", chapeau="7 524 avions en moyenne."):
    return {"titre": titre, "chapeau": chapeau, "paragraphes": list(paragraphes)}


def par(texte, *sources, intertitre="Volume"):
    return {"intertitre": intertitre, "texte": texte, "sources": list(sources)}


# ---------------------------------------------------------------------------
# Vérification
# ---------------------------------------------------------------------------
class TestVerification:
    def test_chiffres_exacts_arrondis_et_heures(self):
        texte = (
            "En moyenne 7 524 avions, un pic à 10 322 à 18 h 43 UTC, "
            "soit environ 10 300 ; 3,5 % sous les 7 796 habituels."
        )
        controle = journal.verifier(redaction(par(texte, "trafic", "normale")), FAITS, JOUR)
        assert controle.conforme, controle.erreurs
        assert controle.chiffres_verifies == 1 + 7  # chapeau + paragraphe (18 et 43 comptent)

    def test_un_chiffre_invente_est_detecte(self):
        controle = journal.verifier(
            redaction(par("Un pic à 11 500 avions.", "trafic")), FAITS, JOUR
        )
        assert controle.erreurs == {"paragraphe 1": [11500.0]}

    def test_un_ecart_de_cinq_pour_cent_ne_passe_pas_pour_un_arrondi(self):
        controle = journal.verifier(redaction(par("7 900 avions.", "trafic")), FAITS, JOUR)
        assert not controle.conforme

    def test_un_paragraphe_ne_puise_que_dans_ses_sources(self):
        # 111 409 existe, mais dans `vols`, que ce paragraphe ne cite pas.
        controle = journal.verifier(redaction(par("111 409 vols.", "trafic")), FAITS, JOUR)
        assert "paragraphe 1" in controle.erreurs

    def test_le_titre_et_la_date_du_jour(self):
        controle = journal.verifier(
            redaction(titre="Le 4 décembre 2026, 111 409 vols", chapeau=""), FAITS, JOUR
        )
        assert controle.conforme, "titre vérifié contre tous les faits, date admise"

    def test_titre_invente(self):
        controle = journal.verifier(redaction(titre="Record : 99 999 avions"), FAITS, JOUR)
        assert controle.erreurs == {"titre": [99999.0]}

    def test_les_indicatifs_ne_sont_pas_des_chiffres(self):
        controle = journal.verifier(
            redaction(par("QFA10 et AFR1234 ont volé.", "vols")), FAITS, JOUR
        )
        assert controle.conforme


# ---------------------------------------------------------------------------
# Rédaction (client factice)
# ---------------------------------------------------------------------------
class FauxClient:
    """Rend les rédactions fournies, une par appel, et garde les requêtes."""

    def __init__(self, *reponses, stop="end_turn"):
        self.reponses = list(reponses)
        self.requetes: list[dict] = []
        self.stop = stop
        self.beta = SimpleNamespace(messages=self)

    def create(self, **parametres):
        self.requetes.append(parametres)
        contenu = self.reponses[min(len(self.requetes), len(self.reponses)) - 1]
        return SimpleNamespace(
            stop_reason=self.stop,
            content=[SimpleNamespace(type="text", text=json.dumps(contenu))],
            usage=SimpleNamespace(
                input_tokens=5000,
                output_tokens=900,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
            ),
        )


class TestRedaction:
    def test_conforme_du_premier_coup(self):
        client = FauxClient(redaction(par("7 524 avions en moyenne.", "trafic")))
        ed = journal.rediger(FAITS, JOUR, client=client, model="claude-opus-5-5")

        assert len(client.requetes) == 1
        assert client.requetes[0]["output_config"]["format"]["type"] == "json_schema"
        assert ed["jour"] == "2026-12-04" and ed["version"] == journal.VERSION
        assert ed["verification"]["tentatives"] == 1
        assert ed["faits"] is FAITS, "les requêtes et leurs résultats paraissent avec le texte"
        assert ed["cout_usd"] and ed["cout_usd"] > 0

    def test_haiku_par_defaut_sans_repli_serveur(self):
        client = FauxClient(redaction(par("7 524 avions en moyenne.", "trafic")))
        ed = journal.rediger(FAITS, JOUR, client=client)

        assert ed["modele"] == "claude-haiku-5-5"
        assert "fallbacks" not in client.requetes[0], "Haiku 5.5 refuse le repli serveur (400)"
        assert ed["cout_usd"] < 0.01

    def test_un_modele_avec_repli_le_demande(self):
        client = FauxClient(redaction(par("7 524 avions en moyenne.", "trafic")))
        journal.rediger(FAITS, JOUR, client=client, model="claude-opus-5-5")
        assert client.requetes[0]["fallbacks"] == "default"

    def test_correction_demandee_puis_acceptee(self):
        faux = redaction(par("Un pic à 11 500 avions.", "trafic"))
        juste = redaction(par("Un pic à 10 322 avions.", "trafic"))
        client = FauxClient(faux, juste)

        ed = journal.rediger(FAITS, JOUR, client=client, model="claude-opus-5-5")

        assert len(client.requetes) == 2
        correction = client.requetes[1]["messages"][-1]["content"]
        assert "11500" in correction and "paragraphe 1" in correction
        assert ed["paragraphes"][0]["texte"] == "Un pic à 10 322 avions."
        assert ed["verification"]["paragraphes_retires"] == []

    def test_ce_qui_reste_faux_ne_parait_pas(self):
        faux = redaction(
            par("7 524 avions.", "trafic"),
            par("Record de 999 kt.", "trafic", intertitre="Records"),
            titre="Record absolu : 12 000 avions",
        )
        client = FauxClient(faux)  # le modèle rend deux fois la même chose

        ed = journal.rediger(FAITS, JOUR, client=client, model="claude-opus-5-5")

        assert len(client.requetes) == 2, "deux appels au plus"
        assert [p["intertitre"] for p in ed["paragraphes"]] == ["Volume"]
        assert ed["verification"]["paragraphes_retires"] == ["Records"]
        assert ed["verification"]["titre_remplace"]
        assert "12 000" not in ed["titre"]
        # Ne compte que ce qui paraît : le chapeau (1) et le paragraphe gardé (1).
        assert ed["verification"]["chiffres_verifies"] == 2

    def test_refus_du_modele(self):
        with pytest.raises(RuntimeError):
            journal.rediger(FAITS, JOUR, client=FauxClient({}, stop="refusal"))


# ---------------------------------------------------------------------------
# Requêtes et journées
# ---------------------------------------------------------------------------
class TestRequetes:
    def test_chaque_fait_est_une_lecture_seule(self):
        for fait in journal.FAITS:
            sql = journal.requete(fait, JOUR)
            assert "{" not in sql, fait.id
            assert "2026-12-04 00:00:00+00" in sql, fait.id
            validate(sql)  # une seule instruction SELECT, sinon UnsafeQueryError

    def test_les_bornes_n_acceptent_qu_une_date(self):
        with pytest.raises(TypeError):
            journal.bornes("2026-12-04'; drop table x; --")  # type: ignore[arg-type]
        with pytest.raises(TypeError):
            journal.bornes(datetime(2026, 12, 4))

    def test_journees_a_rediger(self):
        deja = {date(2026, 12, 3)}
        assert journal.jours_a_rediger(JOUR, deja, 3) == [date(2026, 12, 2), JOUR]
        assert len(journal.jours_a_rediger(JOUR, set(), 100)) == journal.RATTRAPAGE_MAX
        assert journal.jours_a_rediger(JOUR, {JOUR}, 1) == []


@pytest.fixture
def entrepot_du_jour(tmp_path):
    """Dix relevés le 4 décembre, un le 5 : le 4 est refermé."""
    base = tmp_path / "jour.duckdb"
    with duckdb.connect(str(base)) as c:
        c.execute("create schema marts")
        c.execute(
            """
            create table marts.fct_aircraft_positions as
            select 'a' || (i % 3) as aircraft_icao24,
                   timestamptz '2026-12-04 00:30:00+00' + to_hours(i) as snapshot_at,
                   'AFR' || (i % 3) as callsign, false as is_on_ground,
                   false as is_position_stale, 'world' as ingestion_region,
                   null::varchar as emergency_kind, null::varchar as squawk,
                   450.0 as ground_speed_kt, 36000.0 as barometric_altitude_ft
            from range(10) t(i)
            union all
            select 'a0', timestamptz '2026-12-05 01:00:00+00', 'AFR0', false, false, 'world',
                   null, null, 450.0, 36000.0
            """
        )
    return base


class TestPublication:
    def test_faits_sur_un_entrepot_reel(self, entrepot_du_jour):
        faits = journal.collecter_faits(Sandbox(entrepot_du_jour), JOUR)
        assert journal.releves_du_jour(faits) == 10
        assert faits["trafic"]["lignes"][0]["moyenne"] == 1
        # Tables absentes de cet entrepôt : faits indisponibles, pas d'erreur.
        assert faits["vols"]["indisponible"]

    def test_une_edition_par_jour_et_pas_deux(self, settings, entrepot_du_jour):
        sandbox = Sandbox(entrepot_du_jour)
        client = FauxClient(redaction(par("Une journée de 10 relevés.", "couverture"), chapeau=""))

        ecrites = journal.publier_editions(settings, sandbox, rattraper=2, client=client)

        # Le 3 décembre n'a aucun relevé : sauté sans appel au modèle.
        assert [e["jour"] for e in ecrites] == ["2026-12-04"]
        assert len(client.requetes) == 1
        assert journal.jours_publies(settings) == {JOUR}

        assert journal.publier_editions(settings, sandbox, rattraper=2, client=client) == []
        assert len(client.requetes) == 1, "une journée publiée ne coûte plus rien"

    def test_archive_illisible_ignoree(self, settings):
        journal.ecrire(settings, {"jour": "2026-12-04", "titre": "bon"})
        dossier = settings.resolved_data_dir / journal.PREFIXE
        (dossier / "2026-12-05.json").write_text("{pas du json", encoding="utf-8")
        (dossier / "2026-12-06.json").write_text('{"jour": "2026-01-01"}', encoding="utf-8")
        (dossier / "notes.txt").write_text("ignoré", encoding="utf-8")

        assert [e["titre"] for e in journal.lire_editions(settings)] == ["bon"]


# ---------------------------------------------------------------------------
# Page
# ---------------------------------------------------------------------------
class TestPage:
    def test_tout_est_echappe(self):
        ed = {
            "jour": "2026-12-04",
            "titre": "<script>alert(1)</script>",
            "chapeau": "Coût : $5 et $6",
            "paragraphes": [par("<img src=x onerror=alert(1)>", "trafic")],
            "faits": {
                "trafic": {
                    "titre": "T",
                    "sql": "select '<b>'",
                    "lignes": [{"indicatif": "<i>X</i>"}],
                }
            },
            "verification": {"chiffres_verifies": 3, "paragraphes_retires": ["x"]},
            "modele": "claude-opus-5-5",
        }
        rendu = page.edition_html(ed)
        assert "<script>" not in rendu and "<img" not in rendu and "<i>X" not in rendu
        assert "$" not in rendu, "Streamlit lirait $...$ comme du LaTeX"
        assert "\n\n" not in rendu, "une ligne vide couperait le bloc HTML en Markdown"
        assert "La requête de ce paragraphe" in rendu
        assert "1 paragraphe retiré" in rendu

    def test_date_lisible(self):
        assert page.jour_lisible("2026-12-04") == "vendredi 4 décembre 2026"
        assert page.jour_lisible(date(2026, 12, 1)) == "mardi 1er décembre 2026"
