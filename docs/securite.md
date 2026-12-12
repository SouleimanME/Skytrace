# Surface publique et sécurité

La démo est ouverte à tous, sans compte.

## Ce qu'un visiteur peut toucher

Ce qu'un visiteur peut toucher, et ce qui l'en empêche :

| Surface | Protection |
|---|---|
| Filtres et sélecteurs du tableau de bord | Toutes les requêtes sont des chaînes constantes à paramètres liés : aucune valeur reçue n'est concaténée dans du SQL. |
| SQL écrit par le copilote | Un seul `SELECT`, vérifié par le parseur de DuckDB ; connexion en lecture seule, accès fichiers et réseau coupé, extensions non installables, configuration verrouillée, délai et mémoire plafonnés. Testé contre lecture de `.env`, `ATTACH`, `COPY`, `SET`, CTE d'écriture, secrets et produit cartésien. |
| Injection dans les invites | Les données lues ne donnent aucun droit : le bac à sable borne ce que le modèle peut faire, quelle que soit la consigne qu'il reçoit. Un cas d'évaluation le vérifie. |
| HTML injecté | Noms d'aéroports et de compagnies (sources éditables par le public) et textes du modèle sont échappés ; les réponses du copilote passent par le Markdown sans HTML brut. |
| Coût | Quotas par session et par jour, étapes et jetons plafonnés par question. |
| Fuite d'information | Une erreur affiche son type, jamais sa trace ; la trace va au journal du serveur. |
| Fichier téléchargé | Clé du manifeste validée, empreinte SHA-256 vérifiée avant mise en place. |

Deux réglages restent de votre ressort : un **plafond de dépense mensuel**
dans la console Anthropic, et des identifiants R2 **en lecture seule** pour
l'application (elle ne lit que `service/`).

[Retour au README](../README.md)
