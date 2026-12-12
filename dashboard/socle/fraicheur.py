"""Le code chargé en mémoire est-il celui du dépôt ?

POURQUOI. Sur Streamlit Community Cloud, une poussée sur `main` met à jour
les fichiers SANS redémarrer le processus. Streamlit recharge les modules
voisins du script (`dashboard/`), pas ceux de `src/`. Après la poussée du
7 décembre 2026, `copilote.py` (neuf) demandait `DailySpend` à un
`skytrace.agent.quota` resté en mémoire dans sa version d'avant : la page
Copilote tombait sur une ImportError jusqu'au redémarrage manuel de l'app.

COMMENT. Une empreinte du code (date de modification la plus récente des
sources) est posée sur le paquet à l'import. À chaque exécution du script, si
l'empreinte du disque diffère, `skytrace` et tous les modules du tableau de
bord sont retirés de `sys.modules` : le prochain import relit le dépôt. Les
deux ensemble, parce qu'un module du tableau de bord resté en place garderait
des références vers l'ancien `skytrace`. Coût : une centaine de `stat`.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path

PAQUET = "skytrace"
ATTRIBUT = "__empreinte_du_depot__"
#: Le Python, et ce que `dashboard/client` sert au navigateur.
SOURCES = {".py", ".js", ".css", ".html", ".svg"}

#: Deux visiteurs arrivés juste après une poussée ne déchargent qu'une fois.
_VERROU = threading.Lock()


def empreinte(*dossiers: Path) -> float:
    """Date de modification la plus récente des sources de ces dossiers."""
    return max(
        (
            fichier.stat().st_mtime
            for dossier in dossiers
            for fichier in dossier.rglob("*")
            if fichier.suffix in SOURCES
        ),
        default=0.0,
    )


def _du_dossier(module, dossier: Path) -> bool:
    fichier = getattr(module, "__file__", None)
    return bool(fichier) and Path(fichier).resolve().is_relative_to(dossier)


def rafraichir(paquet: Path, tableau: Path) -> bool:
    """Décharge le code si le dépôt a changé depuis son import. Rend True si oui.

    `paquet` : le dossier de `skytrace`. `tableau` : celui du tableau de bord.
    """
    actuelle = empreinte(paquet, tableau)
    with _VERROU:
        charge = sys.modules.get(PAQUET)
        perime = charge is not None and getattr(charge, ATTRIBUT, None) != actuelle
        if perime:
            # `socle` lui-même part aussi : gardé, il rendrait ses anciens
            # sous-modules à `from socle import ...`.
            gardes = {__name__, "__main__"}
            for nom, module in list(sys.modules.items()):
                if (
                    nom == PAQUET
                    or nom.startswith(PAQUET + ".")
                    or nom not in gardes
                    and _du_dossier(module, tableau.resolve())
                ):
                    del sys.modules[nom]
        __import__(PAQUET)
        setattr(sys.modules[PAQUET], ATTRIBUT, actuelle)
    return perime
