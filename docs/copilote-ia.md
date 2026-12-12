# Le copilote et la rédaction par Claude

Ce que fait le modèle, ce qu'il n'a pas le droit de faire, et comment ses
chiffres sont vérifiés.

## Couche IA : un copilote qui interroge l'entrepôt

Les marts dbt sont une couche sémantique : nommés, documentés, testés. C'est
exactement ce qu'il faut à un agent pour répondre juste. La couche IA
(`src/skytrace/agent/`) s'appuie dessus sans rien en retirer.

| Brique | Rôle |
|---|---|
| **Copilote** (`loop.py`, onglet *Copilote IA*) | Boucle d'outils sur l'API Messages de Claude : le modèle lit le catalogue, écrit le SQL, l'exécute, corrige ses erreurs et trace les graphes. Réflexion et étapes visibles en direct. |
| **Bac à sable SQL** (`sql.py`) | Connexion DuckDB en lecture seule, fichiers et réseau coupés, une seule instruction `SELECT` validée par le parseur de DuckDB, délai, mémoire et lignes plafonnés. |
| **Outils** (`tools.py`) | `run_sql`, `render_chart`, `describe_table`, `pipeline_status`, à schémas stricts. |
| **Catalogue** (`catalog.py`) | Généré depuis l'entrepôt et `_marts.yml` : le modèle voit les descriptions écrites pour les humains. |
| **Briefing** (`briefing.py`) | Six agrégats calculés en SQL, rédigés en sortie structurée (schéma JSON) pour la carte d'accueil du radar. |
| **Lecture de graphique** (`lecture.py`) | Sous chaque graphique, « Expliquer ce graphique » : Claude Haiku reçoit les séries lues dans la figure Plotly elle-même (résumées au-delà de 40 points) et rend trois phrases, dont chaque chiffre est vérifié contre ces données. Une lecture par graphique et par mise à jour, partagée entre visiteurs. |
| **Journal du ciel** (`journal.py`, onglet *Journal*) | Une édition par journée UTC, rédigée par la collecte à partir de dix requêtes fixes ; chaque chiffre est vérifié contre les faits cités avant parution. Voir plus bas. |
| **Évaluations** (`evals.py`, `evals/cas.yaml`) | Questions dont la réponse attendue se recalcule sur l'entrepôt du jour, plus un cas d'injection destructrice. |
| **Serveur MCP** (`mcp_server.py`) | Les mêmes outils, dans le même bac à sable, pour Claude Code ou Claude Desktop. |

```bash
pip install -e ".[transform,dashboard,agent]"
ant auth login                      # ou : export ANTHROPIC_API_KEY=...

skytrace ask "Quelles compagnies ont le plus d'avions en vol ?" -v
skytrace agent-eval                 # taux de réussite, coût, durée par cas
skytrace agent-eval --dry-run       # affiche les réponses attendues, sans appel
claude mcp add skytrace -- skytrace mcp
```

Garde-fous de la démo publique : quota par session et par jour, coût affiché
pour chaque question, contenu des tables traité comme donnée et jamais comme
instruction. Sans clé d'API, l'onglet passe en mode hors ligne et le reste
du tableau de bord fonctionne à l'identique. Le choix d'une boucle hébergée
plutôt qu'un agent géré est justifié dans l'[ADR 0005](adr/0005-copilote-ia.md).

## Journal du ciel

Chaque jour, la collecte referme la journée UTC de la veille et en tire une
page datée : le volume comparé aux quatre mêmes jours de semaine précédents,
les vols reconstitués et la plus longue liaison, les aéroports sortis de
leur normale, les codes d'urgence, les records. Les éditions sont archivées
sur R2 (`journal/AAAA-MM-JJ.json`) et copiées dans l'entrepôt de service :
le site garde une page par jour, même quand personne ne le visite.

- **Le modèle rédige, il ne calcule pas.** Dix requêtes SQL fixes
  ([`journal.py`](../src/skytrace/agent/journal.py)) produisent les faits ;
  Claude les reçoit en JSON et rend une édition en sortie structurée, où
  chaque paragraphe désigne les faits dont il tire ses chiffres.
- **Chaque chiffre est vérifié avant parution.** Tout nombre écrit doit se
  retrouver, à l'arrondi près, dans les faits que son paragraphe cite. La
  règle est déterministe : il n'y a pas de second modèle pour juger. Un
  chiffre inventé, ou pris dans un fait que le paragraphe ne cite pas, est
  donc toujours détecté. Le modèle reçoit ses erreurs et corrige une fois ;
  un paragraphe encore faux est retiré, et la page le signale.
- **Chaque paragraphe montre ses requêtes.** Sous le texte, on peut déplier
  le SQL exécuté et son résultat, tels qu'ils étaient le jour de la
  rédaction.
- **Ce que les requêtes écartent.** Les codes d'urgence vus sur un seul
  relevé sont surtout des erreurs de décodage : seuls comptent ceux tenus
  sur deux relevés. Un record de vitesse ou d'altitude doit être tenu sur
  deux relevés consécutifs et rester dans les limites de l'aviation
  civile. Un vol complet dont la vitesse moyenne tombe sous 500 km/h cache
  une escale non vue : il ne compte pas pour le plus long vol.
- **Coût borné.** La rédaction est confiée à Claude Haiku 5.5 : les faits
  sont déjà calculés et la vérification garantit les chiffres, donc un
  modèle plus fort écrirait mieux sans être plus juste. Une édition coûte
  environ 0,2 centime, contre 5 avec Opus. Une journée déjà publiée n'est
  jamais réécrite : deux appels par jour au plus, soit moins de 50 centimes
  par an. Sans la clé, l'étape ne fait rien.

La vérification couvre les chiffres, pas les mots : un nom mal placé ou
une tournure trop appuyée passeraient. C'est dit sous chaque édition, avec
le nombre de chiffres vérifiés.

```bash
skytrace journal                    # la dernière journée refermée, si elle manque
skytrace journal --rattraper 7      # complète la semaine passée
skytrace journal --jour 2026-12-04 --forcer
```

[Retour au README](../README.md)
