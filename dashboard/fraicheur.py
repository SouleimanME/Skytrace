"""Le paquet `skytrace` chargé en mémoire est-il celui du dépôt ?

POURQUOI. Sur Streamlit Community Cloud, une poussée sur `main` met à jour
les fichiers SANS redémarrer le processus. Streamlit recharge les modules
voisins du script (`dashboard/`), pas ceux de `src/`. Après la poussée du
7 décembre 2026, `copilote.py` (neuf) demandait `DailySpend` à un
`skytrace.agent.quota` resté en mémoire dans sa version d'avant : la page
Copilote tombait sur une ImportError jusqu'au redémarrage manuel de l'app.

COMMENT. Une empreinte du code (date de modification la plus récente des
fichiers .py du paquet) est posée sur le paquet à l'import. À chaque
exécution du script, si l'empreinte du disque diffère de celle du paquet
chargé, tous les modules `skytrace` sont retirés de `sys.modules` : le
prochain import relit le dépôt. Coût : une soixantaine de `stat` par passage.
"""

from __future__ import annotations

import sys
from pathlib import Path

PAQUET = "skytrace"
ATTRIBUT = "__empreinte_du_depot__"


def empreinte(racine: Path) -> float:
    """Date de modification la plus récente des sources du paquet."""
    return max((f.stat().st_mtime for f in racine.rglob("*.py")), default=0.0)


def rafraichir(racine: Path, voisins: tuple[str, ...] = ()) -> bool:
    """Décharge `skytrace` si le dépôt a changé depuis son import. Rend True si oui.

    `racine` : le dossier du paquet (`src/skytrace`). `voisins` : les modules
    du tableau de bord qui importent `skytrace` ; déchargés avec lui, ils ne
    gardent pas de références vers l'ancienne version.
    """
    actuelle = empreinte(racine)
    paquet = sys.modules.get(PAQUET)
    perime = paquet is not None and getattr(paquet, ATTRIBUT, None) != actuelle
    if perime:
        for nom in [n for n in sys.modules if n == PAQUET or n.startswith(PAQUET + ".")]:
            del sys.modules[nom]
        for nom in voisins:
            sys.modules.pop(nom, None)
    __import__(PAQUET)
    setattr(sys.modules[PAQUET], ATTRIBUT, actuelle)
    return perime
