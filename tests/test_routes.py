"""Itineraires publies : lecture d'adsbdb, controle de coherence, geometrie."""

from __future__ import annotations

import httpx
import pytest

from skytrace import routes

CDG = {
    "icao_code": "LFPG",
    "iata_code": "CDG",
    "name": "Charles de Gaulle International Airport",
    "municipality": "Paris",
    "country_name": "France",
    "latitude": 49.0128,
    "longitude": 2.55,
}
MRU = {
    "icao_code": "FIMP",
    "iata_code": "MRU",
    "name": "Sir Seewoosagur Ramgoolam International Airport",
    "municipality": "Plaine Magnein",
    "country_name": "Mauritius",
    "latitude": -20.4302,
    "longitude": 57.6836,
}


def client(reponse: httpx.Response | Exception, vus: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if vus is not None:
            vus.append(request)
        if isinstance(reponse, Exception):
            raise reponse
        return reponse

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_itineraire_lu():
    corps = {"response": {"flightroute": {"origin": CDG, "destination": MRU}}}
    vus: list = []

    itineraire = routes.fetch_route(" afr470 ", http=client(httpx.Response(200, json=corps), vus))

    assert itineraire.depart.code == "CDG" and itineraire.arrivee.code == "MRU"
    assert vus[0].url.path.endswith("/AFR470")
    assert "skytrace" in vus[0].headers["User-Agent"]


@pytest.mark.parametrize(
    "reponse",
    [
        httpx.Response(200, json={"response": "unknown callsign"}),
        httpx.Response(404),
        httpx.Response(200, text="pas du json"),
        httpx.ConnectError("hors ligne"),
        httpx.Response(
            200, json={"response": {"flightroute": {"origin": CDG, "destination": CDG}}}
        ),
        httpx.Response(
            200, json={"response": {"flightroute": {"origin": CDG, "destination": {"x": 1}}}}
        ),
    ],
)
def test_absence_ou_panne_ne_leve_jamais(reponse):
    assert routes.fetch_route("AFR470", http=client(reponse)) is None


@pytest.mark.parametrize("indicatif", [None, "", "AF", "AFR/../x", "AFR 470", "A" * 9, "é12"])
def test_un_indicatif_mal_forme_n_est_pas_envoye(indicatif):
    vus: list = []
    assert routes.fetch_route(indicatif, http=client(httpx.Response(500), vus)) is None
    assert vus == []


def itineraire() -> routes.Itineraire:
    return routes.Itineraire("AFR470", routes._aeroport(CDG), routes._aeroport(MRU))


def test_coherence_avec_la_position_observee():
    # Au-dessus de l'Egypte, sur la route Paris-Maurice.
    assert routes.est_coherent(itineraire(), 28.0, 31.0)
    # Au-dessus de New York : ce n'est pas ce vol-la.
    assert not routes.est_coherent(itineraire(), 40.6, -73.8)


def test_avancement():
    it = itineraire()
    assert routes.avancement(it, CDG["latitude"], CDG["longitude"]) == pytest.approx(0, abs=1e-6)
    assert routes.avancement(it, MRU["latitude"], MRU["longitude"]) == pytest.approx(1, abs=1e-6)
    assert 0.2 < routes.avancement(it, 28.0, 31.0) < 0.5


def test_distance_paris_new_york():
    assert routes.distance_km(49.0128, 2.55, 40.6413, -73.7781) == pytest.approx(5835, rel=0.01)


def test_grand_cercle_relie_les_deux_bouts_et_franchit_l_antimeridien_d_un_tenant():
    # Tokyo vers Los Angeles : la route passe le 180e meridien.
    chemin = routes.grand_cercle(35.55, 139.78, 33.94, -118.41)
    assert chemin[0] == pytest.approx([139.78, 35.55])
    assert chemin[-1][1] == pytest.approx(33.94)
    assert chemin[-1][0] % 360 == pytest.approx(-118.41 % 360)
    sauts = [abs(b[0] - a[0]) for a, b in zip(chemin, chemin[1:], strict=False)]
    assert max(sauts) < 10, "aucun trait ne doit traverser toute la carte"
