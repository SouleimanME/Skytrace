"""La memoire du site : bornee, rendue au systeme, et dite dans le journal.

La demo publique tourne dans un conteneur d'environ 2,7 Go, partage par tous
les visiteurs. Au-dela, l'hebergeur coupe l'application et affiche « This app
has gone over its resource limits » : arrive en production le 12 decembre 2026.

Sous Linux, l'allocateur garde par defaut une reserve par fil d'execution et ne
rend presque rien : un pic passager reste compte jusqu'au redemarrage. D'ou les
trois gestes d'ici : peu de reserves, une restitution reguliere, et un seuil
au-dela duquel les caches sont vides AVANT que l'hebergeur ne coupe.
"""

from __future__ import annotations

import ctypes
import gc
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

#: Le site au repos tient sous 400 Mo, un visiteur en ajoute une centaine le
#: temps d'un rendu. Au-dela de ce seuil, les caches sont vides.
SEUIL_OCTETS = 1_200_000_000

#: Une mesure par minute au plus, quel que soit le nombre de visiteurs.
INTERVALLE_S = 60.0

#: Une ligne au journal toutes les dix minutes, pour lire la tendance.
JOURNAL_S = 600.0

_M_ARENA_MAX = -8  # <malloc.h>


def _libc():
    """La bibliotheque C, sous Linux seulement ; None ailleurs."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        return ctypes.CDLL("libc.so.6")
    except OSError:
        return None


def regler_allocateur() -> None:
    """Deux reserves memoire, et non huit par coeur de la machine hote."""
    libc = _libc()
    if libc is not None and hasattr(libc, "mallopt"):
        libc.mallopt(_M_ARENA_MAX, 2)


def octets(statut: Path = Path("/proc/self/status")) -> int | None:
    """Memoire occupee par le site, ou None la ou elle ne se lit pas."""
    try:
        for ligne in statut.read_text(encoding="ascii", errors="replace").splitlines():
            if ligne.startswith("VmRSS:"):
                return int(ligne.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def rendre() -> None:
    """Rend au systeme ce qui n'est plus utilise."""
    gc.collect()
    try:
        import pyarrow as pa

        pa.default_memory_pool().release_unused()
    except (ImportError, AttributeError):
        pass
    libc = _libc()
    if libc is not None and hasattr(libc, "malloc_trim"):
        libc.malloc_trim(0)


class Gardien:
    """Mesure, rend, et vide les caches au-dela du seuil."""

    def __init__(
        self,
        vider: Callable[[], None],
        journal,
        *,
        mesurer: Callable[[], int | None] = octets,
        liberer: Callable[[], None] = rendre,
        horloge: Callable[[], float] = time.monotonic,
    ) -> None:
        self._vider, self._journal = vider, journal
        self._mesurer, self._liberer, self._horloge = mesurer, liberer, horloge
        self._verrou = threading.Lock()
        self._passage: float | None = None
        self._ligne: float | None = None

    def passer(self) -> None:
        """A appeler a chaque rendu : ne fait rien plus d'une fois par minute."""
        with self._verrou:
            maintenant = self._horloge()
            if self._passage is not None and maintenant - self._passage < INTERVALLE_S:
                return
            self._passage = maintenant
        self._liberer()
        occupe = self._mesurer()
        if occupe is None:
            return
        if occupe > SEUIL_OCTETS:
            self._vider()
            self._liberer()
            self._journal.warning(
                "Memoire : %d Mo, caches vides, reste %d Mo",
                occupe // 1_000_000,
                (self._mesurer() or 0) // 1_000_000,
            )
        elif self._ligne is None or maintenant - self._ligne >= JOURNAL_S:
            self._ligne = maintenant
            self._journal.info("Memoire : %d Mo", occupe // 1_000_000)
