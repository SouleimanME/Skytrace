"""Fabrique le fond de carte du radar a partir de Natural Earth (domaine public).

POURQUOI UN FOND A NOUS. Le radar s'affichait sur les tuiles de CARTO,
c'est-a-dire OpenStreetMap : routes, noms de quartiers, parcs, tout ce qui
sert a un automobiliste et rien a qui regarde des avions. Le fond est
desormais dessine par deck.gl lui-meme, comme une carte aeronautique : terres,
lacs, frontieres et canevas des meridiens et paralleles. Deux benefices :
le fond prend les couleurs du theme (jour ou nuit), et la demo ne depend plus
d'aucun serveur de tuiles tiers, ni de ses quotas ni de ses pannes.

Les fichiers produits sont servis tels quels par Streamlit (`/app/static`) :
le navigateur les telecharge une fois et les garde en cache, au lieu de les
recevoir a chaque rafraichissement de la page.

Usage, depuis les GeoJSON au 1:50 000 000 de Natural Earth
(github.com/nvkelso/natural-earth-vector, dossier geojson/) :

    python scripts/fond_de_carte.py ne_50m_land.geojson \
        ne_50m_lakes.geojson ne_50m_admin_0_boundary_lines_land.geojson
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

CIBLE = Path(__file__).resolve().parents[1] / "dashboard" / "static" / "carte"

#: Deux decimales, soit environ un kilometre : invisible aux zooms que permet
#: une source au 1:50 000 000, et le fichier en est divise par trois.
DECIMALES = 2


def _arrondir(anneau: list) -> list:
    """Arrondit un anneau et retire les points devenus identiques."""
    points: list = []
    for lon, lat, *_ in anneau:
        point = [round(lon, DECIMALES), round(lat, DECIMALES)]
        if not points or point != points[-1]:
            points.append(point)
    return points


def _geometrie(geo: dict) -> dict | None:
    kind, coords = geo["type"], geo["coordinates"]
    if kind == "Polygon":
        coords = [_arrondir(a) for a in coords]
        coords = [a for a in coords if len(a) >= 4]
        return {"type": kind, "coordinates": coords} if coords else None
    if kind == "MultiPolygon":
        polys = [[_arrondir(a) for a in poly] for poly in coords]
        polys = [[a for a in poly if len(a) >= 4] for poly in polys]
        polys = [poly for poly in polys if poly]
        return {"type": kind, "coordinates": polys} if polys else None
    if kind == "LineString":
        ligne = _arrondir(coords)
        return {"type": kind, "coordinates": ligne} if len(ligne) >= 2 else None
    if kind == "MultiLineString":
        lignes = [ligne for ligne in (_arrondir(c) for c in coords) if len(ligne) >= 2]
        return {"type": kind, "coordinates": lignes} if lignes else None
    raise ValueError(f"geometrie non prise en charge : {kind}")


def alleger(source: Path, cible: Path) -> int:
    """Ecrit `cible` sans proprietes ni precision superflue. Rend le nombre d'objets."""
    entree = json.loads(source.read_text(encoding="utf-8"))
    objets = []
    for feature in entree["features"]:
        geometrie = _geometrie(feature["geometry"])
        if geometrie is not None:
            objets.append({"type": "Feature", "properties": {}, "geometry": geometrie})
    sortie = {"type": "FeatureCollection", "features": objets}
    cible.write_text(json.dumps(sortie, separators=(",", ":")), encoding="utf-8")
    return len(objets)


def main(chemins: list[str]) -> None:
    # Le plus long d'abord : "boundary_lines_land" finit aussi par "land".
    noms = {"boundary_lines_land": "frontieres", "land": "terres", "lakes": "lacs"}
    CIBLE.mkdir(parents=True, exist_ok=True)
    for chemin in map(Path, chemins):
        nom = next(v for k, v in noms.items() if chemin.stem.endswith(k))
        cible = CIBLE / f"{nom}.geojson"
        n = alleger(chemin, cible)
        print(f"{cible.name}: {n} objets, {cible.stat().st_size / 1e3:.0f} Ko")


if __name__ == "__main__":
    main(sys.argv[1:])
