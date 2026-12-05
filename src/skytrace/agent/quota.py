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
