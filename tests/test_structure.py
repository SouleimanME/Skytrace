"""La structure du code, tenue par des tests plutot que par la memoire.

Le tableau de bord tenait dans un fichier de 6 300 lignes ; il a ete decoupe
en modules qui se lisent d'une traite. Ces tests empechent le retour en
arriere : taille des fichiers, sens des dependances, pas de cycle.
La taille des FONCTIONS est verifiee par ruff (voir `pyproject.toml`).
"""

from __future__ import annotations

import ast
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

import pytest

DEPOT = Path(__file__).resolve().parents[1]
TABLEAU = DEPOT / "dashboard"
PAQUET = DEPOT / "src" / "skytrace"
SOURCES = sorted([*TABLEAU.rglob("*.py"), *PAQUET.rglob("*.py")])

#: Au-dela, un module melange des sujets : le decouper plutot que relever le plafond.
LIGNES_MAX = 800


def _module(fichier: Path) -> str:
    racine = TABLEAU if fichier.is_relative_to(TABLEAU) else PAQUET.parent
    parties = fichier.relative_to(racine).with_suffix("").parts
    return ".".join(parties[:-1] if parties[-1] == "__init__" else parties)


MODULES = {_module(f): f for f in SOURCES}


def _importe(arbre: ast.AST, *, au_chargement: bool = False) -> set[str]:
    """Les modules du depot importes ; `au_chargement` ignore ceux d'une fonction."""
    trouves: set[str] = set()
    pile = [arbre]
    while pile:
        noeud = pile.pop()
        if au_chargement and isinstance(noeud, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if isinstance(noeud, ast.Import):
            trouves |= {alias.name for alias in noeud.names}
        elif isinstance(noeud, ast.ImportFrom) and noeud.module:
            # `from socle import theme` importe `socle.theme`.
            sous_modules = {f"{noeud.module}.{alias.name}" for alias in noeud.names}
            trouves |= (sous_modules & MODULES.keys()) or {noeud.module}
        pile.extend(ast.iter_child_nodes(noeud))
    return trouves & MODULES.keys()


ARBRES = {nom: ast.parse(f.read_text(encoding="utf-8")) for nom, f in MODULES.items()}


@pytest.mark.parametrize("nom", sorted(MODULES))
def test_un_module_se_lit_d_une_traite(nom):
    lignes = MODULES[nom].read_text(encoding="utf-8").count("\n")
    assert lignes <= LIGNES_MAX, f"{nom} : {lignes} lignes, a decouper"


@pytest.mark.parametrize("nom", sorted(n for n in MODULES if n))
def test_un_module_dit_a_quoi_il_sert(nom):
    assert ast.get_docstring(ARBRES[nom]), f"{nom} n'a pas de docstring"


def test_le_point_d_entree_ne_fait_qu_assembler():
    """`app.py` pose la page et passe la main : ni requete, ni mise en forme."""
    definitions = [n for n in ARBRES["app"].body if isinstance(n, ast.FunctionDef | ast.ClassDef)]
    assert not definitions


def test_le_socle_ne_depend_pas_des_vues():
    fautifs = {
        nom: {m for m in _importe(arbre) if m.startswith("vues") or m == "app"}
        for nom, arbre in ARBRES.items()
        if nom.startswith("socle")
    }
    assert not {nom: m for nom, m in fautifs.items() if m}


def test_le_paquet_ignore_le_tableau_de_bord():
    """`skytrace` se teste et se deploie sans interface."""
    for nom, arbre in ARBRES.items():
        if nom.startswith("skytrace"):
            etrangers = {m for m in _importe(arbre) if not m.startswith("skytrace")}
            assert not etrangers, f"{nom} importe {etrangers}"


def test_aucun_cycle_au_chargement():
    graphe = {nom: _importe(arbre, au_chargement=True) - {nom} for nom, arbre in ARBRES.items()}
    try:
        TopologicalSorter(graphe).prepare()
    except CycleError as exc:
        pytest.fail("cycle d'imports : " + " -> ".join(exc.args[1]))


def test_le_sql_des_vues_passe_par_l_entrepot():
    """Une seule porte vers DuckDB : lecture seule, fuseau et cache y sont regles."""
    for nom, arbre in ARBRES.items():
        if not nom.startswith("vues"):
            continue
        connexions = [
            n
            for n in ast.walk(arbre)
            if isinstance(n, ast.Attribute)
            and n.attr == "connect"
            and isinstance(n.value, ast.Name)
            and n.value.id == "duckdb"
        ]
        assert not connexions, f"{nom} ouvre sa propre connexion : utiliser `entrepot.load`"
