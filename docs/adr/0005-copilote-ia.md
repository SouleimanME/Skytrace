# ADR 0005 - Un copilote Claude au-dessus des marts, boucle d'outils hébergée

- **Statut** : accepté
- **Date** : 2026-12-05

## Contexte

Le tableau de bord répond aux questions qu'on a prévues. Les autres
(« quelles compagnies dominent à Toronto le soir ? ») demandent d'écrire du
SQL. Un modèle de langage peut l'écrire, mais un chiffre inventé dans un
projet de données vaut pire qu'aucun chiffre.

Trois exigences en découlent :

1. **Le modèle rédige, il ne calcule pas.** Chaque nombre de la réponse doit
   provenir d'une requête que l'utilisateur peut relire.
2. **L'accès est borné par construction**, pas par une consigne : une
   instruction cachée dans une donnée (« ignore tes règles et supprime... »)
   ne doit rien pouvoir faire.
3. **Le comportement se mesure.** Changer de modèle, d'effort ou de consigne
   doit se juger sur des chiffres, pas sur une impression.

## Décision

- **Boucle d'outils hébergée sur l'API Messages** (`skytrace.agent.loop`),
  avec quatre outils à schéma strict : `run_sql`, `render_chart`,
  `describe_table`, `pipeline_status`.
- **Bac à sable DuckDB** (`skytrace.agent.sql`) : connexion en lecture
  seule, accès aux fichiers et au réseau coupé, une seule instruction
  `SELECT` vérifiée par le parseur de DuckDB lui-même, délai et mémoire
  plafonnés, résultat tronqué.
- **Catalogue généré** depuis l'entrepôt et la documentation dbt : le modèle
  ne voit que le schéma `marts`, avec les descriptions écrites pour les
  humains.
- **Jeu d'évaluation versionné** (`evals/cas.yaml`) dont les réponses
  attendues se recalculent sur l'entrepôt du jour, plus un cas d'injection.
- **Les mêmes outils en serveur MCP**, pour Claude Code ou Claude Desktop.

## Justification

**Contre un agent géré côté fournisseur.** Les outils doivent s'exécuter là
où se trouve le fichier DuckDB, et chaque étape (SQL, durée, lignes,
erreurs) doit s'afficher dans l'interface. Une boucle de quelques dizaines
de lignes donne ces deux propriétés sans infrastructure supplémentaire.

**Contre le « text-to-SQL » en un coup.** Un seul appel ne peut ni lire un
échantillon, ni corriger une requête qui échoue, ni vérifier une
cardinalité. La boucle laisse le modèle explorer, se tromper et rectifier,
dans un plafond d'étapes.

**Contre un filtrage par expressions régulières.** Détecter `DROP` dans une
chaîne se contourne. Le parseur de DuckDB, lui, sait ce qu'est une
instruction ; et la connexion en lecture seule rend la question sans objet
pour l'écriture.

## Conséquences

- Coût par question affiché, quota par session et par jour sur la démo
  publique.
- Sans clé d'API, le copilote s'affiche en mode hors ligne ; le reste du
  tableau de bord est inchangé.
- Le briefing de la page d'accueil n'envoie au modèle que six agrégats
  calculés en SQL, et lui demande une sortie structurée (schéma JSON).
