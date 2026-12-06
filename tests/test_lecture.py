"""« Expliquer ce graphique » : données lues dans la figure, chiffres vérifiés."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import pytest

from skytrace.agent import lecture


def courbe(n: int = 60) -> go.Figure:
    heures = pd.date_range("2026-12-01", periods=n, freq="h", tz="UTC")
    fig = go.Figure()
    fig.add_scatter(x=heures, y=[100 + i for i in range(n)], name="en vol")
    fig.update_layout(xaxis_title="heure", yaxis_title="avions")
    return fig


class TestDonnees:
    def test_serie_longue_resumee(self):
        donnees = lecture.donnees_de_la_figure(courbe(), "Trafic")
        serie = donnees["series"][0]
        assert "points" not in serie, "au-delà de 40 points, la série est résumée"
        resume = serie["resume"]
        assert resume["points"] == 60
        assert resume["maximum"] == {"x": "2026-12-03 11:00", "y": 159}
        assert resume["minimum"]["y"] == 100
        assert resume["moyenne"] == 130 and len(resume["echantillon_regulier"]) <= 30
        assert donnees["axe_x"] == "heure" and donnees["titre"] == "Trafic"

    def test_serie_courte_en_entier_et_etiquettes(self):
        frame = pd.DataFrame({"pays": ["FR", "US"], "n": [3.456, 1200.7]})
        fig = px.bar(frame, x="n", y="pays", orientation="h", text=["3 (1 %)", "1 201 (99 %)"])
        fig.update_layout(xaxis_title="avions", yaxis_title="pays")
        donnees = lecture.donnees_de_la_figure(fig, "Pays")
        # Barres horizontales : catégorie en x, valeur en y, axes échangés.
        assert donnees["series"][0]["points"] == [
            {"x": "FR", "y": 3.46, "etiquette": "3 (1 %)"},
            {"x": "US", "y": 1201, "etiquette": "1 201 (99 %)"},
        ]
        assert (donnees["axe_x"], donnees["axe_y"]) == ("pays", "avions")

    def test_nuage_avec_correlation(self):
        frame = pd.DataFrame({"trafic": range(50), "no2": [2 * i + 1 for i in range(50)]})
        donnees = lecture.donnees_de_la_figure(px.scatter(frame, x="trafic", y="no2"), "NO2")
        assert donnees["series"][0]["correlation_x_y"] == 1.0

    def test_valeurs_absentes_et_empreinte_stable(self):
        fig = go.Figure(go.Bar(x=["a", "b"], y=[1.0, float("nan")]))
        donnees = lecture.donnees_de_la_figure(fig, "T")
        assert donnees["series"][0]["points"][1]["y"] is None
        assert lecture.empreinte(donnees) == lecture.empreinte(
            lecture.donnees_de_la_figure(fig, "T")
        )
        assert lecture.empreinte(donnees) != lecture.empreinte(
            lecture.donnees_de_la_figure(fig, "Autre titre")
        )


class FauxClient:
    def __init__(self, *reponses):
        self.reponses = list(reponses)
        self.requetes: list[dict] = []
        self.beta = SimpleNamespace(messages=self)

    def create(self, **parametres):
        self.requetes.append(parametres)
        lignes = self.reponses[min(len(self.requetes), len(self.reponses)) - 1]
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps({"lignes": lignes}))],
            usage=SimpleNamespace(
                input_tokens=1500,
                output_tokens=150,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=0,
            ),
        )


class TestRedaction:
    @pytest.fixture
    def donnees(self):
        return lecture.donnees_de_la_figure(courbe(), "Trafic")

    def test_lecture_juste_du_premier_coup(self, donnees):
        lignes = [
            "Le trafic monte régulièrement de 100 à 159 avions.",
            "Le maximum tombe le 3 décembre à 11 h.",
            "La moyenne, 130, masque cette pente.",
        ]
        client = FauxClient(lignes)
        resultat = lecture.expliquer(donnees, client=client)

        assert resultat["lignes"] == lignes and resultat["tentatives"] == 1
        assert resultat["points"] == 60 and resultat["modele"] == "claude-haiku-5-5"
        assert "fallbacks" not in client.requetes[0], "Haiku 5.5 refuse le repli serveur"
        envoye = json.loads(client.requetes[0]["messages"][0]["content"])
        assert envoye == json.loads(json.dumps(donnees, default=str))
        assert resultat["cout_usd"] < 0.01

    def test_chiffre_invente_corrige_puis_retire(self, donnees):
        faux = ["Un pic à 512 avions.", "La moyenne est de 130.", "La pente est régulière."]
        client = FauxClient(faux)  # rend deux fois la même chose

        resultat = lecture.expliquer(donnees, client=client)

        assert len(client.requetes) == 2
        assert "512" in client.requetes[1]["messages"][-1]["content"]
        assert resultat["lignes"] == ["La moyenne est de 130.", "La pente est régulière."]
        assert resultat["retirees"] == 1

    def test_les_nombres_derives_ne_passent_pas(self, donnees):
        """Un écart ou un pourcentage calculé par le modèle est rejeté : il n'est pas tracé."""
        assert lecture.lignes_fausses(["Le maximum atteint 159."], donnees) == {}
        assert lecture.lignes_fausses(["Soit 59 avions de plus."], donnees) == {0: [59.0]}
        assert lecture.lignes_fausses(["En hausse de 37,4 %."], donnees) == {0: [37.4]}
