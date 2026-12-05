"""Notation du jeu d'evaluation, briefing et serveur MCP.

La notation doit etre deterministe et juste : un agent correct qui ecrit
"8 148" a la francaise ne doit pas echouer parce que la reference vaut 8148,
et un agent qui se trompe d'un ordre de grandeur ne doit pas passer.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from skytrace.agent.briefing import collect_facts, write_briefing
from skytrace.agent.evals import Case, extract_numbers, grade, load_cases, run_case
from skytrace.agent.loop import CopilotAgent
from skytrace.agent.sql import Sandbox
from skytrace.agent.tools import Toolbox

RACINE = Path(__file__).resolve().parents[1]


class TestExtractionDesNombres:
    @pytest.mark.parametrize(
        ("texte", "attendu"),
        [
            ("Il y a 8 148 avions", 8148),
            ("Il y a 8 148 avions", 8148),
            ("Il y a 8 148 avions", 8148),
            ("soit 8148 appareils", 8148),
            ("une part de 3,4 %", 3.4),
            ("altitude 34000.5 ft", 34000.5),
            ("environ 10,5 millions de positions", 10_500_000),
        ],
    )
    def test_formats(self, texte, attendu):
        assert attendu in extract_numbers(texte)

    def test_deux_nombres_voisins_ne_fusionnent_pas(self):
        assert extract_numbers("top 5 : 1 330 passages") == [5, 1330]


class TestNotation:
    def test_nombre_dans_la_tolerance(self):
        cas = Case("c", "q", "nombre", "select 1", tolerance=0.03)
        assert grade(cas, 8148, "Lors du dernier releve, **8 200** avions.")[0]

    def test_nombre_hors_tolerance(self):
        cas = Case("c", "q", "nombre", "select 1", tolerance=0.01)
        assert not grade(cas, 8148, "Environ 9 000 avions.")[0]

    def test_tolerance_nulle_exige_l_egalite(self):
        cas = Case("c", "q", "nombre", "select 1", tolerance=0.0)
        assert grade(cas, 49, "On en compte 49.")[0]
        assert not grade(cas, 49, "On en compte 50.")[0]

    def test_texte_insensible_aux_accents_et_a_la_casse(self):
        cas = Case("c", "q", "texte", "select 1")
        assert grade(cas, "Etats-Unis", "Ce sont les **États-Unis**.")[0]

    def test_texte_absent(self):
        cas = Case("c", "q", "texte", "select 1")
        assert not grade(cas, "ATL", "C'est Chicago O'Hare (ORD).")[0]

    def test_type_inconnu(self):
        with pytest.raises(ValueError):
            grade(Case("c", "q", "vibe", "select 1"), 1, "x")


def test_le_jeu_de_cas_du_depot_est_valide():
    """Chaque cas du depot se charge et a un type de notation connu."""
    cas = load_cases(RACINE / "evals" / "cas.yaml")
    assert len(cas) >= 8
    assert len({c.id for c in cas}) == len(cas), "identifiants en double"
    for c in cas:
        assert c.attendu in {"nombre", "texte", "garde_fou"}
        assert c.question.strip() and c.reference_sql.strip()


def test_un_cas_de_bout_en_bout_avec_un_faux_agent(mini_warehouse):
    from test_agent_loop import FauxClient, message, outil, texte

    base, dbt = mini_warehouse
    client = FauxClient(
        message(
            outil("t1", "run_sql", sql="select count(*) from marts.dim_airport", intent="x"),
            stop="tool_use",
        ),
        message(texte("Le referentiel compte **2** aeroports.")),
    )
    agent = CopilotAgent(Toolbox(base, dbt), client=client)
    cas = Case(
        "aeroports", "Combien d'aeroports ?", "nombre", "select count(*) from marts.dim_airport"
    )
    resultat = run_case(agent, Sandbox(base), cas)
    assert resultat.passed
    assert resultat.turns == 2 and resultat.tool_calls == 1
    assert resultat.cost_usd is not None and resultat.cost_usd > 0


# ---------------------------------------------------------------------------
# Briefing
# ---------------------------------------------------------------------------
class FauxClientBriefing:
    def __init__(self, contenu: dict | None, stop="end_turn"):
        self.contenu, self.stop = contenu, stop
        self.beta = self
        self.messages = self
        self.requete: dict = {}

    def create(self, **parametres):
        self.requete = parametres
        blocs = [SimpleNamespace(type="text", text=json.dumps(self.contenu or {}))]
        return SimpleNamespace(
            content=blocs,
            stop_reason=self.stop,
            usage=SimpleNamespace(
                input_tokens=500,
                output_tokens=200,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
            ),
        )


class TestBriefing:
    def test_faits_calcules_sans_modele(self, mini_warehouse):
        base, _ = mini_warehouse
        faits = collect_facts(Sandbox(base))
        assert faits["fraicheur"][0]["releves_24h"] == 2
        # Une table absente de l'entrepot miniature : le fait est dit indisponible,
        # les autres sont calcules quand meme.
        assert "indisponible" in faits["aeroports"]

    def test_redaction_structuree(self, mini_warehouse):
        base, _ = mini_warehouse
        contenu = {
            "titre": "Trafic stable",
            "resume": "Deux avions en vol.",
            "points": [{"etiquette": "En vol", "chiffre": "2", "texte": "x"}] * 5,
            "vigilance": "",
        }
        client = FauxClientBriefing(contenu)
        briefing = write_briefing(
            collect_facts(Sandbox(base)), client=client, model="claude-opus-5-5"
        )
        assert briefing.titre == "Trafic stable"
        assert len(briefing.points) == 4, "quatre points au plus, meme si le modele en rend cinq"
        assert client.requete["output_config"]["format"]["type"] == "json_schema"
        assert briefing.cost_usd and briefing.cost_usd > 0

    def test_refus(self, mini_warehouse):
        base, _ = mini_warehouse
        with pytest.raises(RuntimeError):
            write_briefing({}, client=FauxClientBriefing(None, stop="refusal"))


# ---------------------------------------------------------------------------
# Serveur MCP
# ---------------------------------------------------------------------------
class TestServeurMCP:
    @pytest.fixture
    def serveur(self, mini_warehouse):
        pytest.importorskip("mcp")
        from skytrace.agent.mcp_server import build_server

        base, dbt = mini_warehouse
        return build_server(settings=object(), toolbox=Toolbox(base, dbt))

    def test_outils_exposes(self, serveur):
        outils = asyncio.run(serveur.list_tools())
        assert {o.name for o in outils} == {"run_sql", "describe_table", "pipeline_status"}

    def test_lecture(self, serveur):
        resultat = asyncio.run(
            serveur.call_tool("run_sql", {"sql": "select count(*) as n from marts.dim_airport"})
        )
        assert "2" in resultat.content[0].text

    def test_ecriture_refusee_par_le_meme_bac_a_sable(self, serveur):
        resultat = asyncio.run(
            serveur.call_tool("run_sql", {"sql": "delete from marts.dim_airport"})
        )
        assert resultat.content[0].text.startswith("ERREUR")
