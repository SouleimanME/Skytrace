"""Comment le projet est construit, ce qu'il vérifie et ce qu'il ne prétend pas."""

from __future__ import annotations

import streamlit as st

ARCHITECTURE = """
Le tableau de bord ne lit que la couche **marts** d'un entrepôt DuckDB. Il
n'ouvre jamais un fichier brut et ne recalcule jamais une agrégation : si une
définition métier change, elle est corrigée dans un modèle dbt, testée et
versionnée, pas dans une page.

```
OpenSky      ---.                bronze         silver             gold
OurAirports  ---|  ingestion --> Parquet --> staging --> intermediate --> marts --> ici
Open-Météo   ---|  (Python)      sur R2      (vues)        (vues)       (tables)
OpenFlights  ---'
```

- **Ingestion** en Python, un instantané par exécution, écrit en Parquet sur
  un stockage objet compatible S3. Le lac est immuable : on peut rejouer
  n'importe quelle transformation sans rappeler les sources.
- **Transformation** avec dbt. Les couches intermédiaires sont des vues, qui
  ne coûtent rien en stockage ; seules les tables de faits et de dimensions
  sont matérialisées, car le tableau de bord les lit en boucle.
- **La table de faits est incrémentale**, en `delete+insert` sur la clé
  (appareil, instant) : rejouer un relevé remplace ses lignes au lieu de les
  dupliquer, donc chaque exécution est idempotente.
- **Orchestration** par Dagster en local, par GitHub Actions en production.
  Le graphe de lignée va du fichier Parquet jusqu'aux marts.
"""

CONTROLES = """
- unicité et non-nullité des clés à chaque couche ;
- plages de plausibilité physique (altitude, vitesse, coordonnées), en
  avertissement et non en erreur : une valeur aberrante de capteur est un
  fait, pas un bogue du pipeline ;
- intégrité référentielle entre les faits et les dimensions ;
- fraîcheur des sources, qui alerte si l'ingestion s'est arrêtée.

Un test dur en échec fait passer le workflow au rouge et interrompt la
publication : la donnée fausse ne remplace pas la donnée juste.
"""

LIMITES = """
- **Ce n'est pas du temps réel.** Le pipeline est en lots : la série ne se
  rafraîchit pas, elle s'accumule. Chaque point est une exécution.
- **Ce ne sont pas des trajectoires.** Entre deux relevés, un appareil
  parcourt des centaines de kilomètres dont rien n'est observé.
- **Ce n'est pas un recensement.** La couverture ADS-B est très inégale, et
  les volumes ne se comparent pas d'une région à l'autre.

Chacune de ces limites est mesurée ailleurs dans cet onglet plutôt
qu'affirmée.
"""


def render_method() -> None:
    """Ce qu'il y a sous le tableau de bord.

    Un tableau de bord montre des resultats ; il ne montre pas comment ils
    sont produits. Pour un projet dont l'objet EST la chaîne de données,
    c'est l'essentiel qui manque.
    """
    st.subheader("Comment c'est construit")
    st.markdown(ARCHITECTURE)

    gauche, droite = st.columns(2)
    with gauche:
        st.markdown("**Ce qui est vérifié à chaque exécution**")
        st.markdown(CONTROLES)
    with droite:
        st.markdown("**Ce que ce tableau de bord ne prétend pas être**")
        st.markdown(LIMITES)
