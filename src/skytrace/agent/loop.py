"""Boucle agent : une question, des appels d'outils, une reponse sourcee.

POURQUOI UNE BOUCLE ECRITE ICI. Le SDK propose un executeur d'outils qui
ferait la boucle tout seul. On l'ecrit a la main parce que chaque etape doit
etre OBSERVABLE : l'interface montre en direct le raisonnement, chaque
requete, chaque resultat, chaque graphe, et compte ce que la question a
coute. La boucle est donc un generateur d'evenements - l'appelant (page
Streamlit, terminal, jeu d'evaluation) decide quoi en afficher.

CE QUI EST BORNE, et pourquoi :
- le nombre d'etapes (`max_turns`) : un agent qui boucle coute a chaque tour ;
- les jetons de sortie par etape (`max_tokens`) ;
- l'effort de raisonnement : `medium` suffit a ecrire du SQL sur un modele
  en etoile documente, et repond deux fois plus vite que `high`.

CE QUI EST GARANTI, et comment :
- les entrees d'outils sont conformes a leur schema (`strict` cote API) ;
- un refus du modele principal est rejoue par l'API sur un modele de repli
  (`fallbacks="default"`), sans que la boucle ait a le gerer ;
- l'historique est rejoue TEL QUEL (blocs de raisonnement compris) : c'est
  ce que l'API exige pour que le raisonnement reste valide d'un tour a
  l'autre, et ce qui permet au cache de prompt de servir.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from skytrace.agent.prompts import build_system_prompt
from skytrace.agent.tools import Toolbox, ToolOutcome

#: Modele par defaut. Surchargeable sans toucher au code.
DEFAULT_MODEL = "claude-opus-5-5"
DEFAULT_EFFORT = "medium"
DEFAULT_MAX_TURNS = 10
DEFAULT_MAX_TOKENS = 16_000

#: En-tete beta du repli cote serveur en cas de refus.
FALLBACK_BETA = "server-side-fallback-2026-07-01"

#: Tarifs publics en dollars par million de jetons : entree, sortie,
#: ecriture en cache, lecture en cache. Sert a afficher le cout de chaque
#: question - un agent dont on ne voit pas le cout finit toujours par
#: surprendre.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}


# ---------------------------------------------------------------------------
# Evenements
# ---------------------------------------------------------------------------
@dataclass
class TextDelta:
    text: str


@dataclass
class ThinkingDelta:
    text: str


@dataclass
class ToolCall:
    tool_id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolResult:
    tool_id: str
    name: str
    outcome: ToolOutcome


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0

    def add(self, usage: Any) -> None:
        self.input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "output_tokens", 0) or 0)
        self.cache_write_tokens += int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
        self.cache_read_tokens += int(getattr(usage, "cache_read_input_tokens", 0) or 0)

    def cost_usd(self, model: str) -> float | None:
        prix = PRICES.get(model)
        if prix is None:
            return None
        entree, sortie, ecriture, lecture = prix
        return (
            self.input_tokens * entree
            + self.output_tokens * sortie
            + self.cache_write_tokens * ecriture
            + self.cache_read_tokens * lecture
        ) / 1_000_000


@dataclass
class Finished:
    answer: str
    turns: int
    usage: Usage
    elapsed_s: float
    model: str
    tool_calls: int = 0

    @property
    def cost_usd(self) -> float | None:
        return self.usage.cost_usd(self.model)


@dataclass
class Failed:
    message: str
    kind: str = "erreur"
    usage: Usage = field(default_factory=Usage)


Event = TextDelta | ThinkingDelta | ToolCall | ToolResult | Finished | Failed


# ---------------------------------------------------------------------------
# Agent
# ---------------------------------------------------------------------------
def _expliquer(exc: Exception) -> tuple[str, str]:
    """Le message et le code d'une erreur de l'API, pour qui pose la question."""
    import anthropic

    if isinstance(exc, anthropic.AuthenticationError):
        return "Clé API refusée par Anthropic.", "authentification"
    if isinstance(exc, anthropic.RateLimitError):
        return "Limite de débit de l'API atteinte, réessayer dans une minute.", "debit"
    if isinstance(exc, anthropic.APIStatusError):
        return f"Erreur de l'API ({exc.status_code}).", "api"
    return "Connexion à l'API impossible.", "reseau"


class CopilotAgent:
    """Agent d'analyse sur l'entrepot SkyTrace.

    `client` est injectable : les tests passent un faux client qui rejoue des
    reponses ecrites a l'avance, sans reseau ni cle.
    """

    def __init__(
        self,
        toolbox: Toolbox,
        *,
        client: Any = None,
        model: str | None = None,
        effort: str | None = None,
        max_turns: int = DEFAULT_MAX_TURNS,
        max_tokens: int = DEFAULT_MAX_TOKENS,
    ) -> None:
        self.toolbox = toolbox
        self._client = client
        self.model = model or os.environ.get("SKYTRACE_AGENT_MODEL", DEFAULT_MODEL)
        self.effort = effort or os.environ.get("SKYTRACE_AGENT_EFFORT", DEFAULT_EFFORT)
        self.max_turns = max_turns
        self.max_tokens = max_tokens
        self.system = build_system_prompt(toolbox.catalog_text())
        self.tools = toolbox.definitions()

    @property
    def client(self) -> Any:
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def _params(self, messages: list[dict]) -> dict[str, Any]:
        return {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": self.system,
            "tools": self.tools,
            "messages": messages,
            # Raisonnement adaptatif, resume rendu visible : l'interface le
            # montre replie, pour qui veut voir comment la requete a ete pensee.
            "thinking": {"type": "adaptive", "display": "summarized"},
            "output_config": {"effort": self.effort},
            # Cache automatique du dernier bloc stable : consigne + catalogue +
            # historique deja vu ne sont factures plein tarif qu'une fois.
            "cache_control": {"type": "ephemeral"},
            "betas": [FALLBACK_BETA],
            "fallbacks": "default",
        }

    def run(self, question: str, history: list[dict] | None = None) -> Iterator[Event]:
        """Repond a `question`, en evenements.

        `history` est la conversation en cours ; elle est COMPLETEE en place
        (question, tours de l'assistant, resultats d'outils), ce qui permet
        une question de suivi ("et en Allemagne ?") au tour suivant.
        """
        import anthropic

        messages = history if history is not None else []
        messages.append({"role": "user", "content": question})
        usage = Usage()
        debut = time.perf_counter()
        appels = 0

        for tour in range(1, self.max_turns + 1):
            try:
                with self.client.beta.messages.stream(**self._params(messages)) as stream:
                    for event in stream:
                        if event.type == "text":
                            yield TextDelta(event.text)
                        elif event.type == "thinking":
                            yield ThinkingDelta(event.thinking)
                    response = stream.get_final_message()
            except (anthropic.APIStatusError, anthropic.APIConnectionError) as exc:
                yield Failed(*_expliquer(exc), usage)
                return

            usage.add(response.usage)
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "refusal":
                yield Failed("Le modèle a décliné cette demande.", "refus", usage)
                return

            appels_du_tour = [b for b in response.content if b.type == "tool_use"]
            if not appels_du_tour:
                texte = "".join(b.text for b in response.content if b.type == "text").strip()
                yield Finished(
                    answer=texte,
                    turns=tour,
                    usage=usage,
                    elapsed_s=time.perf_counter() - debut,
                    model=self.model,
                    tool_calls=appels,
                )
                return

            if response.stop_reason == "max_tokens":
                # Une entree d'outil coupee se lit comme un objet valide mais
                # incomplet : l'executer serait executer autre chose.
                yield Failed("Réponse tronquée au plafond de jetons.", "tronque", usage)
                return

            resultats = []
            for bloc in appels_du_tour:
                appels += 1
                arguments = bloc.input if isinstance(bloc.input, dict) else {}
                yield ToolCall(bloc.id, bloc.name, arguments)
                outcome = self.toolbox.execute(bloc.name, arguments)
                yield ToolResult(bloc.id, bloc.name, outcome)
                resultats.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": bloc.id,
                        "content": outcome.content,
                        "is_error": outcome.is_error,
                    }
                )
            # Tous les resultats d'un tour dans UN message : les repartir sur
            # plusieurs apprend au modele a ne plus paralleliser ses appels.
            messages.append({"role": "user", "content": resultats})

        yield Failed(
            f"Pas de réponse après {self.max_turns} étapes : question à reformuler ou à découper.",
            "etapes",
            usage,
        )
