"""La memoire du site est surveillee avant que l'hebergeur ne la coupe."""

from __future__ import annotations

import re
import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "dashboard"))

import memoire  # noqa: E402


class Journal(list):
    def info(self, *ligne):
        self.append(ligne)

    warning = info


def _gardien(mesures: list):
    etat = {"t": 0.0, "vidages": 0, "rendus": 0}
    gardien = memoire.Gardien(
        lambda: etat.__setitem__("vidages", etat["vidages"] + 1),
        Journal(),
        mesurer=lambda: mesures.pop(0) if len(mesures) > 1 else mesures[0],
        liberer=lambda: etat.__setitem__("rendus", etat["rendus"] + 1),
        horloge=lambda: etat["t"],
    )
    return gardien, etat


def test_sous_le_seuil_les_caches_restent():
    gardien, etat = _gardien([300_000_000])
    for _ in range(100):
        gardien.passer()
    assert etat == {"t": 0.0, "vidages": 0, "rendus": 1}, "une mesure par minute, pas par rendu"


def test_au_dela_du_seuil_les_caches_sont_vides():
    gardien, etat = _gardien([1_500_000_000, 400_000_000])
    gardien.passer()
    assert etat["vidages"] == 1
    etat["t"] += memoire.INTERVALLE_S
    gardien.passer()
    assert etat["vidages"] == 1


def test_sans_mesure_possible_rien_ne_casse():
    gardien, etat = _gardien([None])
    gardien.passer()
    assert etat["vidages"] == 0


def test_la_memoire_se_lit_dans_le_format_de_linux(tmp_path):
    statut = tmp_path / "status"
    statut.write_text("Name:\tpython\nVmPeak:\t  999 kB\nVmRSS:\t  204800 kB\n")
    assert memoire.octets(statut) == 204800 * 1024
    assert memoire.octets(tmp_path / "absent") is None
    if sys.platform.startswith("linux"):
        assert memoire.octets() > 1_000_000


def test_l_allocateur_et_la_restitution_ne_levent_jamais():
    memoire.regler_allocateur()
    memoire.rendre()


def test_toute_base_ouverte_par_le_site_a_un_plafond():
    """Sans reglage, DuckDB prend 80 % de la memoire de la machine HOTE."""
    for fichier in (
        "dashboard/app.py",
        "src/skytrace/agent/sql.py",
        "src/skytrace/agent/isole.py",
        "src/skytrace/donnees_ouvertes.py",
    ):
        source = (RACINE / fichier).read_text(encoding="utf-8")
        for appel in re.finditer(r"duckdb\.connect\(", source):
            assert "config=" in source[appel.end() : appel.end() + 120], fichier
