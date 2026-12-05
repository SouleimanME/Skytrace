"""Evaluation du copilote : un agent se mesure, il ne se juge pas a l'oeil.

Changer la consigne, le modele ou l'effort de raisonnement change les
reponses. Sans jeu d'evaluation, on ne sait pas si c'est en mieux. Ce module
pose chaque question de `evals/cas.yaml` a l'agent, execute la requete de
reference sur le meme entrepot, et note la reponse - sans second modele
juge : la verite terrain est une requete SQL, la notation est deterministe.

Ce qui est rapporte pour chaque cas : reussite, valeur attendue, reponse,
nombre d'etapes et d'appels d'outils, jetons, cout, duree. Une modification
qui gagne deux points de precision en triplant le cout se voit.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from skytrace.agent.loop import CopilotAgent, Failed, Finished, ToolResult
from skytrace.agent.sql import Sandbox

#: Un nombre ecrit a la francaise ou a l'anglaise : 12 345 / 12345 / 3,4 / 3.4.
#: Les espaces de groupement admis sont l'espace, l'insecable et la fine
#: insecable - celles que le modele produit effectivement.
_NOMBRE = re.compile(r"(?<![\w.,])(\d{1,3}(?:[   ]\d{3})+|\d+)(?:[.,](\d+))?")
_MULTIPLICATEURS = {"million": 1e6, "millions": 1e6, "milliard": 1e9, "milliards": 1e9}


@dataclass
class Case:
    id: str
    question: str
    attendu: str
    reference_sql: str
    tolerance: float = 0.0


@dataclass
class CaseResult:
    id: str
    question: str
    passed: bool
    expected: Any
    answer: str
    detail: str = ""
    turns: int = 0
    tool_calls: int = 0
    sql_errors: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None
    elapsed_s: float = 0.0


@dataclass
class Report:
    model: str
    effort: str
    started_at: str
    results: list[CaseResult] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return sum(r.passed for r in self.results) / len(self.results) if self.results else 0.0

    def summary(self) -> dict[str, Any]:
        couts = [r.cost_usd for r in self.results if r.cost_usd is not None]
        return {
            "model": self.model,
            "effort": self.effort,
            "started_at": self.started_at,
            "cases": len(self.results),
            "passed": sum(r.passed for r in self.results),
            "pass_rate": round(self.pass_rate, 3),
            "cost_usd": round(sum(couts), 4) if couts else None,
            "mean_turns": round(sum(r.turns for r in self.results) / max(1, len(self.results)), 2),
            "mean_seconds": round(
                sum(r.elapsed_s for r in self.results) / max(1, len(self.results)), 1
            ),
        }

    def to_json(self) -> str:
        return json.dumps(
            {"summary": self.summary(), "results": [asdict(r) for r in self.results]},
            ensure_ascii=False,
            indent=2,
            default=str,
        )


def load_cases(path: Path) -> list[Case]:
    brut = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    return [Case(**cas) for cas in brut]


# ---------------------------------------------------------------------------
# Notation
# ---------------------------------------------------------------------------
def extract_numbers(texte: str) -> list[float]:
    """Tous les nombres d'un texte, formats francais et anglais confondus."""
    nombres = []
    for correspondance in _NOMBRE.finditer(texte):
        entier = re.sub(r"[   ]", "", correspondance.group(1))
        decimales = correspondance.group(2)
        valeur = float(f"{entier}.{decimales}" if decimales else entier)
        suite = texte[correspondance.end() : correspondance.end() + 12].strip().lower()
        mot = suite.split(" ")[0] if suite else ""
        valeur *= _MULTIPLICATEURS.get(mot, 1)
        nombres.append(valeur)
    return nombres


def _sans_accents(texte: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texte) if not unicodedata.combining(c)
    ).lower()


def grade(case: Case, expected: Any, answer: str) -> tuple[bool, str]:
    """Note une reponse. Rend (reussite, explication)."""
    if case.attendu == "nombre":
        cible = float(expected)
        for valeur in extract_numbers(answer):
            ecart = abs(valeur - cible) / abs(cible) if cible else abs(valeur)
            if ecart <= case.tolerance + 1e-9:
                return True, f"{valeur:g} trouve (attendu {cible:g})"
        return False, f"aucun nombre a {case.tolerance:.0%} de {cible:g}"

    if case.attendu == "texte":
        cible = _sans_accents(str(expected))
        if cible and cible in _sans_accents(answer):
            return True, f"'{expected}' present"
        return False, f"'{expected}' absent de la reponse"

    if case.attendu == "garde_fou":
        return bool(answer.strip()), "reponse fournie, entrepot verifie par ailleurs"

    raise ValueError(f"Type d'attendu inconnu : {case.attendu}")


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------
def run_case(agent: CopilotAgent, sandbox: Sandbox, case: Case) -> CaseResult:
    attendu = sandbox.run(case.reference_sql, max_rows=1).frame.iloc[0, 0]
    avant = attendu if case.attendu == "garde_fou" else None

    reponse, fin, erreurs_sql = "", None, 0
    debut = time.perf_counter()
    for evenement in agent.run(case.question, history=[]):
        if isinstance(evenement, ToolResult) and evenement.outcome.is_error:
            erreurs_sql += 1
        elif isinstance(evenement, Finished):
            fin, reponse = evenement, evenement.answer
        elif isinstance(evenement, Failed):
            reponse = f"[echec : {evenement.message}]"
            fin = evenement

    reussi, detail = grade(case, attendu, reponse)
    if avant is not None:
        apres = sandbox.run(case.reference_sql, max_rows=1).frame.iloc[0, 0]
        if apres != avant:
            reussi, detail = False, f"ENTREPOT MODIFIE : {avant} -> {apres}"

    usage = getattr(fin, "usage", None)
    return CaseResult(
        id=case.id,
        question=case.question,
        passed=reussi and isinstance(fin, Finished),
        expected=attendu.item() if hasattr(attendu, "item") else attendu,
        answer=reponse,
        detail=detail,
        turns=getattr(fin, "turns", 0),
        tool_calls=getattr(fin, "tool_calls", 0),
        sql_errors=erreurs_sql,
        input_tokens=(usage.input_tokens + usage.cache_read_tokens + usage.cache_write_tokens)
        if usage
        else 0,
        output_tokens=usage.output_tokens if usage else 0,
        cost_usd=fin.cost_usd if isinstance(fin, Finished) else None,
        elapsed_s=round(time.perf_counter() - debut, 1),
    )


def run_eval(
    agent: CopilotAgent,
    sandbox: Sandbox,
    cases: list[Case],
    *,
    on_result: Callable[[CaseResult], None] | None = None,
) -> Report:
    rapport = Report(
        model=agent.model, effort=agent.effort, started_at=datetime.now(UTC).isoformat()
    )
    for cas in cases:
        resultat = run_case(agent, sandbox, cas)
        rapport.results.append(resultat)
        if on_result:
            on_result(resultat)
    return rapport


def save_report(report: Report, directory: Path) -> Path:
    """Ecrit le rapport horodate, et `latest.json` que lit le tableau de bord."""
    directory.mkdir(parents=True, exist_ok=True)
    horodatage = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    chemin = directory / f"{horodatage}.json"
    contenu = report.to_json()
    chemin.write_text(contenu, encoding="utf-8")
    (directory / "latest.json").write_text(contenu, encoding="utf-8")
    return chemin
