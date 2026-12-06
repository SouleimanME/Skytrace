"""Garde-fous de cout pour un agent expose publiquement.

La demo est publique et la cle API est celle du proprietaire du depot.
Sans plafond, un visiteur obstine - ou un robot - pourrait consommer le
budget d'un mois en une nuit. Deux plafonds, qui ne protegent pas de la
meme chose :

- par SESSION : un visiteur pose quelques questions, pas cinquante. Le
  plafond est genereux pour un humain et bloquant pour une boucle.
- par JOUR, tous visiteurs confondus : c'est lui qui borne la facture, quel
  que soit le nombre de sessions ouvertes.

Le compteur journalier vit en memoire du processus. Un redemarrage le remet
a zero : c'est accepte, Streamlit Cloud ne redemarre pas assez souvent pour
que cela change l'ordre de grandeur de la facture.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import UTC, date, datetime

#: Questions par session et par jour, valeurs par defaut de la demo.
DEFAULT_SESSION_LIMIT = 8
DEFAULT_DAILY_LIMIT = 150


def _aujourdhui() -> date:
    return datetime.now(UTC).date()


class DailyQuota:
    """Compteur journalier partage entre toutes les sessions, sur de fils."""

    def __init__(self, limit: int, today: Callable[[], date] = _aujourdhui) -> None:
        self.limit = limit
        self._today = today
        self._lock = threading.Lock()
        self._day = today()
        self._used = 0

    def _roll(self) -> None:
        jour = self._today()
        if jour != self._day:
            self._day, self._used = jour, 0

    def try_consume(self) -> bool:
        """Reserve une question. Faux si le plafond du jour est atteint."""
        with self._lock:
            self._roll()
            if self._used >= self.limit:
                return False
            self._used += 1
            return True

    def remaining(self) -> int:
        with self._lock:
            self._roll()
            return max(0, self.limit - self._used)


class DailySpend:
    """Ce que la demo a depense aujourd'hui en appels au modele, par usage.

    Meme portee que `DailyQuota` : la memoire du processus, remise a zero
    chaque jour et a chaque redemarrage. C'est dit tel quel sur la page de
    sante, qui l'affiche comme « depuis le dernier redemarrage » : un
    compteur plus durable demanderait a la demo publique d'ecrire sur le
    lac, et elle n'en a pas besoin pour autre chose.
    """

    def __init__(self, today: Callable[[], date] = _aujourdhui) -> None:
        self._today = today
        self._lock = threading.Lock()
        self._day = today()
        self._usages: dict[str, dict[str, float]] = {}

    def add(self, usage: str, cost_usd: float | None) -> None:
        with self._lock:
            if (jour := self._today()) != self._day:
                self._day, self._usages = jour, {}
            ligne = self._usages.setdefault(usage, {"appels": 0, "cout_usd": 0.0})
            ligne["appels"] += 1
            ligne["cout_usd"] += cost_usd or 0.0

    def snapshot(self) -> dict[str, dict[str, float]]:
        with self._lock:
            if self._today() != self._day:
                return {}
            return {usage: dict(ligne) for usage, ligne in self._usages.items()}
