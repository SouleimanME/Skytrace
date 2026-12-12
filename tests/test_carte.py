"""Cadrage de la carte du radar et rythme de l'onglet Trafic."""

from __future__ import annotations

import ast
import inspect

import pytest

from vues import fond, prevision, trafic
from vues.fond import longitude_cadree


def _bords(centre: float, zoom: float, largeur: float) -> tuple[float, float]:
    demi = (largeur / 2) / (512 * 2**zoom) * 360
    return centre - demi, centre + demi


@pytest.mark.parametrize("mediane", [-100.0, -60.0, -28.0, 0.0, 40.0, 120.0, 179.0])
def test_le_planisphere_couvre_toute_la_largeur(mediane):
    """Aucun bord de la carte ne dépasse l'antiméridien : pas de pan vide."""
    largeur = fond.CARTE_LARGEUR_MAX_PX
    centre = longitude_cadree(mediane, 1.0)
    ouest, est = _bords(centre, 1.0, largeur)
    assert ouest >= -180 - 1e-9
    assert est <= 180 + 1e-9


def test_un_centre_deja_valable_est_garde():
    assert longitude_cadree(-10.0, 1.0) == -10.0
    assert longitude_cadree(2.35, 5.0) == 2.35


def test_monde_plus_etroit_que_la_carte():
    """Au zoom du téléphone, le globe entier tient : centré sur 0."""
    assert longitude_cadree(-90.0, -0.6, largeur_px=343) == 0.0


def test_la_molette_fait_defiler_sans_zoomer():
    """Le script arrête l'évènement avant deck.gl, sans bloquer le défilement."""
    js = fond.MOLETTE_JS
    assert "stopPropagation" in js
    assert "preventDefault" not in js
    assert "ctrlKey" in js
    assert "capture: true" in js


def test_les_sections_du_trafic_ne_posent_pas_leur_propre_separateur():
    """La boucle de l'onglet place un séparateur après chaque section.

    Une section qui en ajoutait un second laissait une bande vide entre deux
    traits, entre « Trafic relevé par relevé » et « Tendance horaire ».
    """
    for nom in (
        "render_prevision",
        "render_snapshot_series",
        "render_hourly_trend",
        "render_diurnal_cycle",
        "render_rankings",
        "render_liaisons",
    ):
        module = prevision if nom == "render_prevision" else trafic
        derniere = ast.parse(inspect.getsource(getattr(module, nom))).body[0].body[-1]
        assert "st.divider()" not in ast.unparse(derniere), nom
