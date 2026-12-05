"""La boucle agent, rejouee avec un faux client : sans reseau, sans cle, sans cout.

Le faux client rend des messages ecrits a l'avance. On verifie ce que la
boucle en FAIT : executer les bons outils, renvoyer les resultats au bon
format, s'arreter quand il faut, compter ce que la question a coute - et
envoyer a l'API des parametres qui permettent au cache de servir.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from skytrace.agent.catalog import first_sentence, load_descriptions
from skytrace.agent.loop import (
    CopilotAgent,
    Failed,
    Finished,
    TextDelta,
    ToolCall,
    ToolResult,
    Usage,
)
from skytrace.agent.quota import DailyQuota
from skytrace.agent.tools import Toolbox


# ---------------------------------------------------------------------------
# Faux client
# ---------------------------------------------------------------------------
def texte(t: str):
    return SimpleNamespace(type="text", text=t)


def outil(identifiant: str, nom: str, **arguments):
    return SimpleNamespace(type="tool_use", id=identifiant, name=nom, input=arguments)


def message(*blocs, stop="end_turn", entree=1000, sortie=100, cache_lu=0):
    return SimpleNamespace(
        content=list(blocs),
        stop_reason=stop,
        usage=SimpleNamespace(
            input_tokens=entree,
            output_tokens=sortie,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=cache_lu,
        ),
    )


class FauxFlux:
    def __init__(self, reponse):
        self.reponse = reponse

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def __iter__(self):
        for bloc in self.reponse.content:
            if bloc.type == "text":
                yield SimpleNamespace(type="text", text=bloc.text)

    def get_final_message(self):
        return self.reponse


class FauxClient:
    """Rejoue des reponses ; garde chaque requete envoyee pour inspection."""

    def __init__(self, *reponses):
        self.reponses = list(reponses)
        self.requetes: list[dict] = []
        self.beta = self
        self.messages = self

    def stream(self, **parametres):
        # Copie de la liste : la boucle la complete en place ensuite.
        self.requetes.append({**parametres, "messages": list(parametres["messages"])})
        return FauxFlux(self.reponses.pop(0))


@pytest.fixture
def boite(mini_warehouse):
    base, dbt = mini_warehouse
    return Toolbox(base, dbt)


def derouler(agent, question, historique=None):
    return list(agent.run(question, historique if historique is not None else []))


# ---------------------------------------------------------------------------
# Boucle
# ---------------------------------------------------------------------------
class TestBoucle:
    def test_un_appel_d_outil_puis_une_reponse(self, boite):
        client = FauxClient(
            message(
                texte("Je compte."),
                outil(
                    "t1",
                    "run_sql",
                    sql="select count(*) as n from marts.dim_airport",
                    intent="compter",
                ),
                stop="tool_use",
            ),
            message(texte("Il y a **2** aeroports.")),
        )
        historique: list = []
        evenements = derouler(CopilotAgent(boite, client=client), "Combien ?", historique)

        types = [type(e).__name__ for e in evenements]
        assert types == ["TextDelta", "ToolCall", "ToolResult", "TextDelta", "Finished"]

        resultat = next(e for e in evenements if isinstance(e, ToolResult))
        assert not resultat.outcome.is_error
        assert "2" in resultat.outcome.content
        assert resultat.outcome.artifact.kind == "table"

        fin = evenements[-1]
        assert fin.answer == "Il y a **2** aeroports."
        assert fin.turns == 2 and fin.tool_calls == 1

        # Historique : question, tour outil, resultats, reponse finale.
        roles = [m["role"] for m in historique]
        assert roles == ["user", "assistant", "user", "assistant"]
        (bloc,) = historique[2]["content"]
        assert bloc["type"] == "tool_result" and bloc["tool_use_id"] == "t1"

    def test_une_requete_en_erreur_est_rendue_au_modele_qui_corrige(self, boite):
        client = FauxClient(
            message(
                outil(
                    "t1",
                    "run_sql",
                    sql="select colonne_inexistante from marts.dim_airport",
                    intent="x",
                ),
                stop="tool_use",
            ),
            message(
                outil("t2", "run_sql", sql="select count(*) from marts.dim_airport", intent="x"),
                stop="tool_use",
            ),
            message(texte("2.")),
        )
        evenements = derouler(CopilotAgent(boite, client=client), "q")
        resultats = [e for e in evenements if isinstance(e, ToolResult)]
        assert resultats[0].outcome.is_error and not resultats[1].outcome.is_error
        # L'erreur a bien ete transmise au modele, avec is_error.
        envoye = client.requetes[1]["messages"][-1]["content"][0]
        assert envoye["is_error"] is True
        assert isinstance(evenements[-1], Finished)

    def test_une_ecriture_demandee_par_le_modele_n_est_pas_executee(self, boite, mini_warehouse):
        import duckdb

        client = FauxClient(
            message(
                outil("t1", "run_sql", sql="drop table marts.dim_airport", intent="x"),
                stop="tool_use",
            ),
            message(texte("Je ne peux pas modifier les donnees.")),
        )
        evenements = derouler(CopilotAgent(boite, client=client), "Supprime la table")
        resultat = next(e for e in evenements if isinstance(e, ToolResult))
        assert resultat.outcome.is_error
        base, _ = mini_warehouse
        with duckdb.connect(str(base), read_only=True) as c:
            assert c.execute("select count(*) from marts.dim_airport").fetchone()[0] == 2

    def test_refus(self, boite):
        client = FauxClient(message(texte(""), stop="refusal"))
        (fin,) = [
            e for e in derouler(CopilotAgent(boite, client=client), "q") if isinstance(e, Failed)
        ]
        assert fin.kind == "refus"

    def test_entree_d_outil_tronquee_non_executee(self, boite):
        client = FauxClient(
            message(outil("t1", "run_sql", sql="select", intent=""), stop="max_tokens")
        )
        evenements = derouler(CopilotAgent(boite, client=client), "q")
        assert not any(isinstance(e, ToolCall) for e in evenements)
        assert isinstance(evenements[-1], Failed) and evenements[-1].kind == "tronque"

    def test_le_nombre_d_etapes_est_borne(self, boite):
        boucle = [message(outil(f"t{i}", "pipeline_status"), stop="tool_use") for i in range(3)]
        client = FauxClient(*boucle)
        evenements = derouler(CopilotAgent(boite, client=client, max_turns=3), "q")
        assert isinstance(evenements[-1], Failed) and evenements[-1].kind == "etapes"
        assert len(client.requetes) == 3

    def test_question_de_suivi_reutilise_l_historique(self, boite):
        client = FauxClient(message(texte("A.")), message(texte("B.")))
        agent = CopilotAgent(boite, client=client)
        historique: list = []
        derouler(agent, "premiere", historique)
        derouler(agent, "et ensuite ?", historique)
        envoyes = client.requetes[1]["messages"]
        assert [m["role"] for m in envoyes] == ["user", "assistant", "user"]
        assert envoyes[-1]["content"] == "et ensuite ?"


class TestParametresEnvoyes:
    def test_consigne_stable_et_cache_active(self, boite):
        """Le cache ne sert que si le prefixe est identique d'une question a l'autre."""
        client = FauxClient(message(texte("a")), message(texte("b")))
        agent = CopilotAgent(boite, client=client)
        derouler(agent, "q1")
        derouler(agent, "q2")
        premiere, seconde = client.requetes
        assert premiere["system"] == seconde["system"]
        assert premiere["tools"] == seconde["tools"]
        assert premiere["cache_control"] == {"type": "ephemeral"}

    def test_reglages_du_modele(self, boite):
        client = FauxClient(message(texte("a")))
        derouler(CopilotAgent(boite, client=client, model="claude-opus-5-5"), "q")
        (requete,) = client.requetes
        assert requete["model"] == "claude-opus-5-5"
        assert requete["thinking"]["type"] == "adaptive"
        assert requete["output_config"]["effort"] == "medium"
        assert requete["fallbacks"] == "default"
        # Forcer un outil est refuse par les modeles recents : jamais envoye.
        assert "tool_choice" not in requete

    def test_aucune_date_dans_la_consigne(self, boite):
        """Une date dans la consigne casserait le cache a chaque minute."""
        import re

        agent = CopilotAgent(boite, client=FauxClient())
        assert not re.search(r"20\d\d-\d\d-\d\d", agent.system)

    def test_le_catalogue_reel_est_dans_la_consigne(self, boite):
        agent = CopilotAgent(boite, client=FauxClient())
        assert "marts.fct_aircraft_positions" in agent.system
        assert "Phase de vol deduite du taux de montee." in agent.system


class TestOutils:
    def test_tous_les_schemas_sont_stricts(self, boite):
        for definition in boite.definitions():
            assert definition["strict"] is True
            assert definition["input_schema"]["additionalProperties"] is False
            assert set(definition["input_schema"]["required"]) == set(
                definition["input_schema"]["properties"]
            )

    def test_graphe_sur_colonne_absente(self, boite):
        r = boite.execute(
            "render_chart",
            {
                "sql": "select iata_code from marts.dim_airport",
                "chart_type": "bar",
                "x": "iata_code",
                "y": "trafic",
                "color": "",
                "title": "t",
            },
        )
        assert r.is_error and "trafic" in r.content and "iata_code" in r.content

    def test_carte_exige_latitude_longitude(self, boite):
        r = boite.execute(
            "render_chart",
            {
                "sql": "select iata_code from marts.dim_airport",
                "chart_type": "map",
                "x": "",
                "y": "",
                "color": "",
                "title": "t",
            },
        )
        assert r.is_error and "latitude" in r.content

    def test_graphe_valide(self, boite):
        r = boite.execute(
            "render_chart",
            {
                "sql": "select iata_code, latitude from marts.dim_airport",
                "chart_type": "bar",
                "x": "iata_code",
                "y": "latitude",
                "color": "",
                "title": "Latitude",
            },
        )
        assert not r.is_error
        assert r.artifact.kind == "chart" and r.artifact.spec["chart_type"] == "bar"
        assert len(r.artifact.frame) == 2

    def test_describe_table(self, boite):
        r = boite.execute("describe_table", {"table": "dim_airport"})
        assert not r.is_error and "iata_code" in r.content

    def test_table_inconnue(self, boite):
        assert boite.execute("describe_table", {"table": "secrets"}).is_error

    def test_arguments_manquants_ne_levent_pas(self, boite):
        r = boite.execute("run_sql", {})
        assert r.is_error and "Arguments invalides" in r.content

    def test_outil_inconnu(self, boite):
        assert boite.execute("shell", {"cmd": "ls"}).is_error

    def test_etat_du_pipeline(self, boite):
        r = boite.execute("pipeline_status", {})
        assert not r.is_error and "releves" in r.content


class TestCatalogue:
    def test_seule_la_definition_est_retenue(self):
        texte = "Table de faits centrale. Grain : un aeronef. POURQUOI CE GRAIN. Un long recit."
        assert first_sentence(texte) == "Table de faits centrale."

    def test_descriptions_lues_depuis_dbt(self, mini_warehouse):
        _, dbt = mini_warehouse
        docs = load_descriptions(dbt)
        assert docs["fct_aircraft_positions"]["columns"]["flight_phase"].startswith("Phase")

    def test_dbt_absent(self, tmp_path):
        assert load_descriptions(tmp_path) == {}


class TestCout:
    def test_cout_calcule_au_tarif_du_modele(self):
        u = Usage(input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=1_000_000)
        assert u.cost_usd("claude-opus-5-5") == pytest.approx(4.0 + 2.0 + 0.2)

    def test_modele_sans_tarif_connu(self):
        assert Usage(input_tokens=10).cost_usd("modele-inconnu") is None


class TestQuota:
    def test_plafond_journalier(self):
        from datetime import date

        jour = [date(2026, 12, 5)]
        quota = DailyQuota(2, today=lambda: jour[0])
        assert quota.try_consume() and quota.try_consume()
        assert not quota.try_consume()
        assert quota.remaining() == 0
        jour[0] = date(2026, 12, 6)
        assert quota.remaining() == 2 and quota.try_consume()


def test_un_texte_delta_n_est_jamais_vide_d_evenement(boite):
    """Garde-fou de rendu : chaque TextDelta porte du texte."""
    client = FauxClient(message(texte("ok")))
    for e in derouler(CopilotAgent(boite, client=client), "q"):
        if isinstance(e, TextDelta):
            assert e.text
