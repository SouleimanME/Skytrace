# Modifier SkyTrace

## Avant d'envoyer

```bash
pip install -e ".[transform,agent,dashboard,dev]"
ruff check . && ruff format --check .
pytest
```

Les tests n'ouvrent aucune connexion : ni OpenSky, ni Claude, ni R2. La CI y
ajoute un entrepôt construit sur un lac synthétique, une migration depuis les
modèles du commit précédent, et la fermeture d'un aéroport.

Un message de commit commence par `feat`, `fix`, `docs`, `test`, `refactor`,
`perf`, `chore`, `build`, `ci` ou `data`
([`verifier_commits.py`](scripts/verifier_commits.py)).

## Où placer un changement

| Pour… | Modifier |
|---|---|
| Ajouter une section au tableau de bord | un module de `dashboard/vues/`, puis `SECTIONS` dans [`accueil.py`](dashboard/vues/accueil.py) |
| Lire une table | `load()` de [`socle/entrepot.py`](dashboard/socle/entrepot.py), avec des paramètres `?` |
| Changer une couleur, une taille | les jetons en tête de [`theme.css`](dashboard/client/theme.css) |
| Montrer une attente | `attente()` de [`socle/chargement.py`](dashboard/socle/chargement.py) |
| Ajouter une commande `skytrace` | un module de `src/skytrace/commandes/` et sa fonction `declarer` |
| Ajouter une métrique | un modèle dbt, jamais un calcul dans une vue |

## Ce que la CI refuse

- Une fonction de plus de 50 instructions, ou de complexité supérieure à 12 (ruff).
- Un module de plus de 800 lignes, ou sans docstring.
- Le socle du tableau de bord qui dépend d'une vue, le paquet `skytrace` qui
  dépend du tableau de bord, un cycle d'imports.
- Une connexion DuckDB ouverte depuis une vue.
- Un script client mal formé, ou qui insère du HTML à partir d'une donnée.

Ces limites sont dans [`pyproject.toml`](pyproject.toml),
[`test_structure.py`](tests/test_structure.py) et
[`test_navigateur.py`](tests/test_navigateur.py).

## Trois pièges connus

- **Rien de propre à un visiteur dans une constante de module.** Streamlit garde
  les modules importés d'une session à l'autre : un thème lu au chargement
  serait celui du premier venu.
- **Un dérivé de la table de faits se construit par morceaux.** La reconstruction
  complète est bornée en mémoire (`tests/test_entrepot_borne.py`).
- **Un référentiel externe peut retirer une ligne.** Une dimension garde ses
  anciennes clés et marque celles qui ne servent plus (`est_en_service`).
