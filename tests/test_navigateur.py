"""Les fichiers servis au navigateur : syntaxe, dangers connus, usage."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest

import client

FICHIERS = sorted(
    f for f in client.DOSSIER.iterdir() if f.suffix in {".js", ".css", ".html", ".svg"}
)
SCRIPTS = [f for f in FICHIERS if f.suffix == ".js"]


def test_le_dossier_n_est_pas_vide():
    assert {"globe.js", "theme.css", "chargement.css"} <= {f.name for f in FICHIERS}


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda f: f.name)
def test_la_syntaxe_javascript_est_valide(script, tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node absent de cette machine")
    copie = tmp_path / "script.mjs"  # `export default` n'existe que dans un module
    copie.write_text(script.read_text(encoding="utf-8"), encoding="utf-8")
    resultat = subprocess.run(
        [node, "--check", str(copie)], capture_output=True, text=True, check=False
    )
    assert resultat.returncode == 0, resultat.stderr


@pytest.mark.parametrize("fichier", FICHIERS, ids=lambda f: f.name)
def test_rien_n_est_execute_a_partir_d_une_donnee(fichier):
    """Des noms venus de l'exterieur (indicatif, compagnie) passent par ces
    scripts : ils ne doivent jamais devenir du HTML ni du code."""
    interdits = (
        r"\binnerHTML\b|\bouterHTML\b|insertAdjacentHTML|document\.write|\beval\(|new Function"
    )
    texte = fichier.read_text(encoding="utf-8")
    assert not re.findall(interdits, texte)


@pytest.mark.parametrize(
    "feuille", [f for f in FICHIERS if f.suffix == ".css"], ids=lambda f: f.name
)
def test_une_feuille_de_style_est_complete(feuille):
    sans_commentaires = re.sub(r"/\*.*?\*/", "", feuille.read_text(encoding="utf-8"), flags=re.S)
    assert "/*" not in sans_commentaires, "commentaire jamais referme"
    assert sans_commentaires.count("{") == sans_commentaires.count("}")


def test_le_schema_d_architecture_est_un_svg_valide():
    ElementTree.fromstring(client.lire("architecture.svg"))  # noqa: S314 - notre fichier


@pytest.mark.parametrize("fichier", FICHIERS, ids=lambda f: f.name)
def test_chaque_fichier_sert(fichier):
    tableau = Path(client.DOSSIER).parent
    usages = [p for p in tableau.rglob("*.py") if f'"{fichier.name}"' in p.read_text("utf-8")]
    assert usages, f"{fichier.name} n'est lu nulle part"
