"""Une section qui echoue ne doit pas emporter la page.

CE QUE CES TESTS PROTEGENT. Streamlit execute le script de haut en bas :
une exception non rattrapee remplace toute la page par un ecran d'erreur.
Une borne de tranche mal calculee dans un panneau accessoire faisait donc
disparaitre la carte, les indicateurs et l'analyse. Le rapport entre la
cause et les degats etait absurde.

Ces tests verifient la propriete inverse : la panne d'une section reste
dans cette section.
"""

from __future__ import annotations

import ast
import sys
import types
from pathlib import Path

import duckdb
import pytest

from socle import cadre
from vues import accueil


@pytest.fixture
def barriere(monkeypatch):
    """`section()` avec un faux `st` et un faux journal, qui notent les appels."""
    appels = []

    class FauxStreamlit:
        @staticmethod
        def info(msg):
            appels.append(("info", msg))

        @staticmethod
        def warning(msg):
            appels.append(("warning", msg))

        @staticmethod
        def exception(exc):
            appels.append(("exception", repr(exc)))

    faux_journal = types.SimpleNamespace(
        exception=lambda msg, *args: appels.append(("journal", msg % args))
    )
    monkeypatch.setattr(cadre, "st", FauxStreamlit)
    monkeypatch.setattr(cadre, "logger", faux_journal)
    return cadre.section, appels


class TestIsolation:
    def test_une_section_saine_rend_vrai(self, barriere):
        section, appels = barriere
        temoin = []
        assert section("Radar", temoin.append, "ok") is True
        assert temoin == ["ok"]
        assert appels == []

    @pytest.mark.parametrize(
        "panne",
        [
            ValueError("bins must increase monotonically"),
            KeyError("colonne_absente"),
            IndexError("single positional indexer is out-of-bounds"),
            ZeroDivisionError("division by zero"),
            TypeError("unsupported operand"),
            AttributeError("'NoneType' object has no attribute 'x'"),
        ],
    )
    def test_toute_exception_reste_contenue(self, barriere, panne):
        """Y compris celles qu'on n'a pas prevues : c'est tout l'interet."""
        section, appels = barriere

        def casse():
            raise panne

        assert section("Ponctualité", casse) is False
        assert any(genre == "warning" for genre, _ in appels)
        assert any("Ponctualité" in msg for genre, msg in appels if genre == "warning")

    def test_la_trace_va_au_journal_jamais_a_l_ecran(self, barriere):
        """Une trace publique donnerait chemins, versions et requetes a qui sonde la demo."""
        section, appels = barriere

        def casse():
            raise KeyError("colonne_absente")

        section("Ponctualité", casse)

        genres = [genre for genre, _ in appels]
        assert "exception" not in genres, "st.exception afficherait la trace au visiteur"
        assert "journal" in genres, "la trace doit rester consultable cote serveur"

    def test_une_panne_n_empeche_pas_la_suivante(self, barriere):
        """LE test qui compte : la contagion est le vrai danger."""
        section, _ = barriere
        rendus = []

        def casse():
            raise ValueError("panne")

        section("Fautive", casse)
        section("Suivante", rendus.append, "rendue")

        assert rendus == ["rendue"], "une section saine doit rendre apres une section en panne"

    def test_l_entrepot_verrouille_est_une_attente_pas_une_panne(self, barriere):
        """Une reecriture concurrente ne merite pas un message d'erreur."""
        section, appels = barriere

        def verrouille():
            raise duckdb.IOException("lock")

        assert section("Radar", verrouille) is False
        assert appels[0][0] == "info", "un verrou doit informer, pas alarmer"


def test_toutes_les_sections_du_corps_passent_par_la_barriere():
    """Aucune section ne doit etre appelee en direct : une seule suffit a tout casser."""
    arbre = ast.parse(Path(accueil.__file__).read_text(encoding="utf-8"))
    corps = next(
        n for n in arbre.body if isinstance(n, ast.FunctionDef) and n.name == "_render_body"
    )

    directs = [
        n.func.id
        for n in ast.walk(corps)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id.startswith("render_")
    ]
    assert directs == [], f"sections appelees hors barriere : {directs}"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
