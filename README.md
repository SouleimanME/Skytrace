# SkyTrace

**Pipeline de données end-to-end sur le trafic aérien mondial, et un
copilote IA qui l'interroge en français.**
Collecte les positions ADS-B de tous les avions en vol une fois par heure,
les transforme en modèle dimensionnel testé, et les expose dans un tableau
de bord. Au-dessus, un agent Claude écrit et exécute le SQL dans un bac à
sable en lecture seule : chaque chiffre de ses réponses provient d'une
requête qu'on peut relire.

**Analyse phare : l'[indice carbone des compagnies](#indice-carbone-des-compagnies--qui-fait-mieux-à-avion-et-distance-égaux-).**
Le CO₂ de chaque vol observé est estimé avec la méthode EMEP/EEA, d'après
son type d'avion et sa distance, puis comparé à la moyenne des avions de la
même catégorie sur des vols de même longueur. On sait ainsi quelle compagnie
fait mieux que les autres à trajet égal, sur plusieurs centaines de milliers
de vols réels, modèles dbt testés à l'appui.

> Ingestion Python -> lac Parquet partitionné -> DuckDB -> dbt (staging /
> intermediate / marts) -> Dagster -> Streamlit. Tourne en local sans compte
> cloud, **et se déploie gratuitement en ligne** (GitHub Actions + Streamlit
> Community Cloud) - voir [Déploiement](#déploiement-en-ligne-gratuit).

[![CI](https://github.com/SouleimanME/Skytrace/actions/workflows/ci.yml/badge.svg)](https://github.com/SouleimanME/Skytrace/actions/workflows/ci.yml)
[![Collecte](https://github.com/SouleimanME/Skytrace/actions/workflows/collect.yml/badge.svg)](https://github.com/SouleimanME/Skytrace/actions/workflows/collect.yml)

**Démo en ligne** : [skytrace-data.streamlit.app](https://skytrace-data.streamlit.app/~/+/)
(pages *Radar*, *Copilote IA*, *Architecture* ; l'indice carbone est résumé
en tête du radar et détaillé dans son onglet *Carbone* ; thème clair ou sombre
selon le système, ou via *Paramètres > Thème*)

## Pourquoi ce projet

La plupart des projets de portfolio « data » sont des notebooks sur un CSV
figé. Ils ne montrent aucune des compétences qu'on exerce réellement en
Data Engineering : **la donnée qui arrive en continu, qui est sale, qui
grossit, et qu'il faut fiabiliser**.

Les positions ADS-B ont exactement ces propriétés :

| Propriété | Conséquence technique démontrée |
|---|---|
| Flux éphémère (une position non collectée est perdue) | Ordonnancement, idempotence, rejeu |
| ~9 000 aéronefs × 24 relevés/jour | Partitionnement, format colonnaire, modèle incrémental |
| Champs nuls, indicatifs mal formés, positions aberrantes | Tests de qualité, couche de nettoyage isolée |
| API à quota strict | Gestion de budget, backoff exponentiel, tolérance aux pannes |
| Aucun référentiel intégré | Jointure spatiale avec une source externe |

## Architecture

```mermaid
flowchart LR
    subgraph sources["Sources"]
        A["OpenSky Network<br/>API REST / OAuth2"]
        B["OurAirports<br/>CSV"]
        B2["Open-Meteo<br/>qualité de l'air"]
        B3["OpenSky aircraft DB<br/>+ OpenFlights"]
        B4["EMEP/EEA<br/>carburant par type"]
    end

    subgraph bronze["Bronze - lac de données"]
        C["Parquet zstd<br/>ingest_date=/ingest_hour=<br/><i>brut, immuable</i>"]
    end

    subgraph silver["Silver - staging dbt"]
        D["stg_opensky__states<br/>stg_ourairports__airports<br/><i>typage, nettoyage</i>"]
        E["int_positions_deduplicated<br/>int_positions_near_airports<br/><i>dédoublonnage, jointure spatiale</i>"]
    end

    subgraph gold["Gold - marts dbt"]
        F["fct_aircraft_positions<br/><i>incrémental</i>"]
        V["fct_flights<br/><i>vols reconstitués</i>"]
        G["fct_traffic_hourly<br/>fct_airport_activity"]
        H["dim_aircraft<br/>dim_airport<br/>dim_airline"]
        K["fct_airport_hourly_air_quality<br/><i>trafic x pollution</i>"]
        L["fct_airline_airport_activity<br/><i>compagnies par aéroport</i>"]
        M["fct_efficacite_compagnies<br/><i>indice carbone</i>"]
    end

    I["Streamlit"]

    A --> C
    B --> C
    B2 --> C
    B3 --> C
    B4 --> C
    C --> D --> E --> F --> G
    D --> H
    F --> H
    E --> L
    G --> K
    G --> I
    H --> I
    K --> I
    L --> I
    F --> V --> I
    V --> M
    H --> M
    M --> I

    J["Dagster<br/>ordonnancement + lignée + contrôles"] -.pilote.-> C
    J -.pilote.-> D
```

**Séparation des responsabilités** - chaque couche a un contrat clair :

- **Bronze** : fidèle à la source, aucune interprétation. Permet de rejouer
  n'importe quelle transformation sans re-consommer de quota API.
- **Silver** : typage, nettoyage, dédoublonnage. Correspondance 1<->1 avec la
  source, donc toute anomalie est localisable.
- **Gold** : modèle en étoile, vocabulaire métier. C'est la seule couche que
  le tableau de bord a le droit de lire.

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
plutôt qu'un agent géré est justifié dans l'[ADR 0005](docs/adr/0005-copilote-ia.md).

## Démarrage rapide

> Guide complet (installer, lancer, voir les données sous toutes leurs
> formes) : [`docs/guide-lancement.md`](docs/guide-lancement.md).

### 1. Installation

```bash
python -m venv .venv
```

```bash
.venv\Scripts\activate
```

```bash
pip install -e ".[transform,orchestration,dashboard,dev]"
```

### 2. Configuration (optionnelle)

```bash
copy .env.example .env
```

**Le pipeline fonctionne sans aucune configuration**, en mode anonyme
(400 crédits/jour, zone France). Pour aller plus loin, créer un compte sur
[opensky-network.org](https://opensky-network.org), générer un client API
depuis la page *Account*, et renseigner `OPENSKY_CLIENT_ID` /
`OPENSKY_CLIENT_SECRET` dans `.env`.

> Depuis mars 2025, OpenSky n'accepte plus que le flow OAuth2
> `client_credentials` - l'authentification par login/mot de passe est
> supprimée. Le client gère le jeton et son renouvellement automatiquement.

### 3. Premier run complet

```bash
skytrace pipeline
```

Cette commande enchaîne : un snapshot de trafic -> le référentiel aéroports
(au premier lancement) -> `dbt build` (modèles + tests).

### 4. Voir le résultat

```bash
skytrace info
```

```bash
skytrace dashboard
```

Le tableau de bord se recharge toutes les minutes et affiche un **bandeau de
fraîcheur** : vert si le dernier relevé
date de moins d'un cycle, rouge s'il remonte à plusieurs heures - auquel cas
le planning Dagster est à l'arrêt et la série temporelle ne se remplit plus.

La carte a **deux sources** : *En direct* (le trafic mondial lu chez OpenSky au moment où
l'on regarde, une seule lecture partagée par tous les visiteurs toutes les 90 s, sur un
budget réservé à la moitié du quota du compte, `src/skytrace/live.py`) ou *Dernier relevé
stocké*. Si le direct est indisponible, elle retombe sur le relevé stocké et le dit. Les
graphiques du reste de la page lisent toujours l'historique de l'entrepôt.

Sous la carte, **Comparé à d'habitude** situe le relevé affiché par rapport à la même
heure du même jour de semaine (`fct_normale_horaire`, médiane sur huit semaines, plage du
10e au 90e centile) : nombre d'avions en vol dans le monde, et aéroports actifs nettement
hors de leur plage. Il signale aussi les **déroutements probables** : un vol en approche
finale d'un aéroport qui n'est pas sa destination habituelle (`fct_destinations_habituelles`,
tirée de l'historique), retenu seulement si l'itinéraire publié va bien vers cette
destination et si l'aéroport approché est sur le chemin. Essayée sur le trafic réel, la
règle sans recoupement prenait pour des déroutements les indicatifs régionaux réutilisés
sur plusieurs étapes ; le recoupement les écarte tous.

Le départ et la destination d'un vol ne sont pas dans le signal ADS-B : ils viennent de
l'itinéraire publié pour l'indicatif (adsbdb), affiché seulement s'il passe par la
position observée (`src/skytrace/routes.py`).

Sur la carte, chaque appareil est une silhouette orientée selon son cap réel.
Le **fond de carte** n'est pas une carte routière : terres, lacs, frontières et
canevas des méridiens, dessinés par deck.gl à partir de Natural Earth (domaine
public, `scripts/fond_de_carte.py`), aux couleurs du thème clair ou sombre, et
servis par l'application elle-même : aucun serveur de tuiles tiers, donc ni
quota ni panne extérieure. Les filtres (phase, constructeur, pays, compagnie)
sont posés au-dessus de la carte qu'ils restreignent.
**Un clic ouvre sa fiche** : photographie de l'appareil lui-même (Planespotters,
appelée par adresse OACI 24 bits, donc la vraie machine et non une image
générique du type), compagnie, immatriculation, modèle, année, altitude,
vitesse et cap. Les exploitants d'État ou militaires sont signalés - par
heuristique sur le nom de l'exploitant, donc faillible dans les deux sens.

### 5. Lancer l'orchestrateur

```bash
skytrace dagster
```

L'interface s'ouvre sur `http://localhost:3000` : graphe de lignée complet
(du fichier Parquet jusqu'aux marts), historique des exécutions, contrôles
qualité, et les deux plannings prêts à être activés.

> **Passer par `skytrace dagster` plutôt que `dagster dev` directement.**
> Sans `DAGSTER_HOME`, Dagster crée un répertoire temporaire qu'il supprime
> en sortant : l'historique des matérialisations, l'état actif/inactif des
> plannings et les journaux de run sont perdus à chaque redémarrage - tous
> les assets réaffichent alors *Never materialized*. La commande positionne
> la variable vers `.dagster_home/` (et `PYTHONLEGACYWINDOWSSTDIO`, sans
> laquelle Dagster n'archive pas la sortie des étapes sous Windows).

Au premier lancement, les deux plannings sont **inactifs** : les activer
dans l'onglet *Automation* pour que la collecte tourne toute seule.

## Modèle de données

Modèle en étoile classique, avec deux tables de faits à des grains
différents et deux dimensions conformes.

| Table | Grain | Type |
|---|---|---|
| `fct_aircraft_positions` | 1 aéronef × 1 instant | Fait - **incrémental** |
| `fct_traffic_hourly` | 1 heure × 1 pays | Fait agrégé |
| `fct_airport_activity` | 1 aéroport × 1 heure | Fait agrégé |
| `fct_airport_daily_deviation` | 1 aéroport × 1 jour | Écart à la normale |
| `fct_flights` | 1 vol d'un appareil | Fait reconstitué - **incrémental** |
| `fct_ecarts_meteo` | 1 aéroport × 1 jour inhabituel | Écart et météo sur place |
| `fct_efficacite_compagnies` | 1 compagnie × 1 catégorie d'avion | Indice carbone estimé |
| `dim_aircraft` | 1 appareil (adresse OACI 24 bits) | Dimension |
| `dim_airport` | 1 aérodrome | Dimension conforme |

**Points d'ingénierie notables :**

- `fct_aircraft_positions` est **incrémental** avec la stratégie
  `delete+insert` : chaque exécution ne traite que les snapshots nouveaux,
  et rejouer un snapshot remplace ses lignes au lieu de les dupliquer.
- La jointure avion <-> aéroport utilise un **blocking spatial** : une grille
  de 1° réduit le produit cartésien avant le calcul de haversine, qui ne
  s'applique qu'aux couples survivants et à leurs 8 cellules voisines.
- `distinct_aircraft` est documenté comme **mesure non additive** - sommer
  24 heures ne donne pas le total journalier.

## Question analytique : le trafic se lit-il dans le NO2 ?

Une deuxième source, **Open-Meteo Air Quality** (gratuite, sans clé), fournit
les concentrations horaires de polluants au sol aux coordonnées des grands
aéroports. Jointe au trafic dans le mart `fct_airport_hourly_air_quality`,
elle sert une vraie question chiffrée : *plus il y a d'avions autour d'un
aéroport à une heure donnée, plus le NO2 mesuré au sol est-il élevé ?*

Le lac garde un fichier par jour de mesure, et l'historique s'accumule.
Jusqu'au 9 décembre 2026, chaque rafraîchissement écrasait les dix jours
précédents : le panel plafonnait vers 3 300 heures-aéroport.

La réponse, en contrôlant progressivement les facteurs de confusion :

Panel du 4 au 14 septembre 2026 : 3 309 heures-aéroport, 14 aéroports.

| Niveau de contrôle | r avions ~ NO2 | IC 95 % | p |
|---|---|---|---|
| Brute (toutes observations) | **+0,20** | - | - |
| Intra-aéroport (retrait de l'effet aéroport) | **−0,06** | [−0,12 ; +0,01] | 0,12 |
| + retrait du cycle jour/nuit | **+0,15** | [+0,10 ; +0,19] | 0,002 |
| + retrait de l'effet du jour (semaine, météo) | **+0,05** | [+0,01 ; +0,09] | 0,03 |

Le chiffre bouge à chaque facteur retiré, et c'est l'enseignement principal :

- **Entre aéroports.** Les gros hubs sont dans des métropoles au NO2 de fond
  plus élevé : la corrélation brute en est gonflée. Une fois la moyenne de
  chaque aéroport retirée, il ne reste presque rien.
- **Cycle jour/nuit.** Le trafic aérien reste haut toute la journée ; le NO2
  culmine aux pointes du matin et du soir et tombe au plus bas l'après-midi,
  quand l'air se mélange. Ce décalage masque le lien : à heure égale, une
  heure plus chargée que d'habitude s'accompagne d'un peu plus de NO2.
- **Effet du jour.** L'essentiel de ce lien vient des jours entiers : un
  jour de semaine a plus d'avions et plus de circulation qu'un dimanche, une
  journée sans vent garde le NO2 au sol. Une fois ce facteur retiré, il
  reste r = +0,05.

**Conclusion : à l'échelle horaire, le trafic aérien n'explique qu'une part
négligeable du NO2 au sol**, environ 0,2 % de sa variance. Le NO2 est dominé
par le trafic routier, le chauffage et la météo. Le résultat est présenté
comme une corrélation descriptive, jamais comme une causalité.

### Ce que vaut ce chiffre

Un coefficient publié nu ne dit pas s'il est distinguable du hasard. Deux
précautions, imposées par la structure du panel (3 309 heures-aéroport, mais
seulement **14 aéroports**) :

- **L'intervalle de confiance est calculé par bootstrap sur les grappes** : on
  retire des aéroports avec remise, pas des heures. Deux heures consécutives
  au même aéroport partagent la météo, le trafic de fond et la circulation
  alentour ; les traiter comme des témoignages indépendants donnerait un
  intervalle faussement étroit.
- **Le test raisonne lui aussi par aéroport.** Chaque aéroport apporte sa
  part de la covariance intra ; sans lien réel, elle serait aussi souvent
  positive que négative. On inverse le signe de chaque part pour les
  2^14 = 16 384 combinaisons : la p-valeur est exacte, sans tirage.

Résultat pour la corrélation intra-aéroport : **r = −0,059, IC 95 %
[−0,119 ; +0,011], p = 0,12**. L'intervalle contient zéro et le test le confirme : à ce stade,
l'effet intra-aéroport n'est pas distinguable du hasard. Il varie d'ailleurs
beaucoup d'un aéroport à l'autre, de −0,26 à Nice à +0,19 à Roissy.

**Une erreur corrigée, gardée ici parce qu'elle est instructive.** Le test
publié d'abord permutait le NO2 heure par heure à l'intérieur de chaque
aéroport. Il affichait p = 0,002 à côté d'un intervalle qui contenait zéro.
Les deux ne pouvaient pas avoir raison ensemble. Le NO2 d'une heure ressemble
à celui de la suivante (autocorrélation de 0,89 à un pas) : en mélangeant
les heures, l'ancien test croyait disposer de 3 309 témoins indépendants.
Sur des séries simulées sans aucun lien mais aussi autocorrélées, il
concluait à tort dans 65 % des cas ; le test par aéroport, dans 8 %.
`tests/test_stats.py` rejoue cette simulation à chaque exécution.

**Limite assumée** : 14 grappes, c'est peu, et un intervalle calculé sur si
peu de groupes est lui-même incertain. C'est mieux qu'un chiffre nu, ce n'est
pas une étude épidémiologique.

Analyse reproductible (`python scripts/analyse_qualite_air.py`), rapport
détaillé et figure : [`docs/analyse_trafic_qualite_air.md`](docs/analyse_trafic_qualite_air.md).
Estimateurs et tests : [`src/skytrace/stats.py`](src/skytrace/stats.py).

## Enrichissement flotte : compagnies et constructeurs

Une troisième source croise deux référentiels gratuits pour donner du sens
aux appareils observés :

- **Base aéronefs OpenSky** (~500 000 appareils) : type réel, constructeur,
  modèle, opérateur et code d'exploitant par adresse OACI 24 bits.
- **OpenFlights** : le code OACI d'exploitant donne le nom de la compagnie.

### Rattacher un appareil à sa compagnie : deux clés valent mieux qu'une

La première version déduisait la compagnie du seul préfixe d'indicatif. C'est
la clé la plus couvrante et la plus bruyante : les codes se réutilisent, et
OpenFlights, figé depuis des années, contient des entrées périmées. Le
tableau de bord affichait ainsi **Tiphook PLC**, un loueur de conteneurs,
parmi les compagnies de Francfort.

Trois règles, vérifiées sur la donnée :

1. **Le code d'exploitant déclaré prime sur le préfixe d'indicatif.** Il
   couvre un tiers des appareils observés, mais il est déclaré et non deviné.
   Les appareils étiquetés « O Air » déclarent DLH : ce sont des Lufthansa.
2. **Un préfixe n'est retenu que s'il est attesté**, c'est-à-dire s'il sert de
   code d'exploitant à au moins un appareil de la base. Un code que personne
   ne déclare est une collision, pas une compagnie. Cette règle écarte un
   rattachement sur cinq : « 12 North », « Regional Air Iceland », « All
   Spain ».
3. **Une entrée OpenFlights périmée cède devant l'exploitant nommé** dans la
   base aéronefs. C'est ce qui transforme « Tiphook PLC » en AeroLogic.

La colonne `airline_source` dit laquelle des deux clés a tranché, pour qu'un
classement puisse distinguer un rattachement déclaré d'un rattachement déduit.
Le nom canonique reste celui d'OpenFlights partout ailleurs : les deux sources
concordent dans 90 % des cas, et les 10 % restants sont des variantes
d'écriture qui fragmenteraient les agrégats.

Cela débloque des analyses lisibles :

- **Part de marché des compagnies par aéroport** (`fct_airline_airport_activity`) :
  à Paris-CDG, Air France domine devant TNT, FedEx et Delta.
- **Airbus vs Boeing**, et une leçon de comptage. Rapportée aux *positions
  observées* des appareils rattachés à une compagnie, la part du duopole est
  de **80 %** (Boeing ~44 %, Airbus ~36 %). Comptée en *cellules*, toute
  aviation confondue, elle tombe à **30 %** - et même à 19 % si l'on garde au
  dénominateur les appareils dont la base ne connaît pas le constructeur.

  Les deux chiffres sont exacts et répondent à deux questions différentes.
  L'écart vient de l'aviation générale : 36 726 appareils sans compagnie sont
  vus 2,8 fois chacun, contre 27 195 avec compagnie vus 9,2 fois. Les Cessna
  et les Piper sont innombrables mais volent peu et court ; les avions de
  ligne sont moins nombreux et volent en permanence. Le tableau de bord
  affiche la première lecture, celle du trafic, et donne la seconde en
  légende.
- **Âge des flottes par compagnie** : sur les compagnies d'au moins 25
  appareils datés, l'écart va d'environ 7 ans à 33 ans, soit un facteur 4,5.
  Le fret et le régional exploitent des appareils convertis en fin de vie, le
  low-cost renouvelle pour la consommation de carburant. Biais assumé et
  affiché : l'année de construction n'est connue que pour la moitié de la base.

## Indice carbone des compagnies : qui fait mieux, à avion et distance égaux ?

L'onglet **Carbone** estime le CO₂ de chaque vol complet (départ et arrivée
observés) et classe les compagnies par sobriété. Sur l'historique de
production au 9 décembre 2026, 204 599 vols sont estimés, soit 71 % des vols
complets de compagnies de passagers ; le reste vole sur des types hors de la
table des sièges (jets d'affaires surtout).

**Le carburant** vient du guide européen des inventaires d'émissions
(EMEP/EEA 2023, chapitre 1.A.3.a, annexe 1 ; valeurs d'EUROCONTROL) : pour
283 types d'avions, un cycle atterrissage-décollage et une croisière tabulée
de 125 à 9 000 milles nautiques. Le carburant d'un vol est le cycle plus la
croisière interpolée à sa distance orthodromique ; 3,15 kg de CO₂ par kg de
kérosène. La table est téléchargée à la source par la collecte
([`ingestion/carburant.py`](src/skytrace/ingestion/carburant.py)) et n'est pas
republiée dans le dépôt.

Un premier prototype utilisait le modèle de performances OpenAP. Il s'écartait
de la table européenne de −36 % à +66 % selon les types, et donnait aux A320neo
40 % de carburant en moins que les A320, contre 14 % dans la table et 15 à 20 %
annoncés par Airbus. Un écart de modèle de cette taille aurait décidé seul du
classement : il a été abandonné.

**Comparer ce qui est comparable.** Les g de CO₂ par siège-km bruts
mesureraient surtout la longueur des vols (le décollage pèse lourd sur une
étape courte) et la taille des avions. L'indice rapporte donc chaque vol à la
moyenne des avions de sa catégorie (turbopropulseur, jet régional,
monocouloir, gros porteur) sur des vols de même longueur (tranches de 250 km).
À 100, la compagnie fait comme la moyenne ; à 90, 10 % de CO₂ en moins par
siège-km. Une compagnie est classée à partir de 300 vols dans la catégorie.

**Ce qui ressort.** À catégorie et distance égales, ce qui sépare les
compagnies est surtout l'âge de leurs avions : la part de sièges-km en avions
de nouvelle génération (neo, MAX, A220, A350, 787) est corrélée à l'indice à
−0,71 sur les monocouloirs et −0,87 sur les gros porteurs. En tête des
monocouloirs, Flair, Pegasus, Air India et IndiGo (86 à 87), toutes à plus de
90 % de neo ou de MAX ; en queue, Delta (107) et Germanwings (108). Sur les gros
porteurs, Scoot (88) et Virgin Atlantic (89), en 787 et A350, devant Emirates
(115) et Korean Air (116), en 777.

**Ce que l'indice ne voit pas**, et que l'onglet dit : le remplissage (on
compte des sièges, pas des passagers), la configuration propre à chaque
compagnie (les sièges sont ceux d'une configuration typique, la même pour
toutes ; une cabine dense de compagnie à bas coût est donc sous-estimée), le
fret en soute, les carburants durables et les traînées de condensation. C'est
une efficacité de flotte estimée, pas un bilan carbone.

**Les noms aussi devaient être justes.** OpenFlights n'est plus tenu à jour :
le code TGW y désigne encore Tiger Airways, fondue dans Scoot en 2017, et EAI
une Elite Air disparue au lieu d'Emerald Airlines. Le seed
[`noms_compagnies`](dbt/skytrace/seeds/noms_compagnies.csv) corrige six codes,
une ligne et un motif par correction ; la correction s'applique dès le
staging, donc à tout le projet.

## Le rythme du monde, en heure solaire

La tendance horaire du tableau de bord est en UTC, ce qui mélange tous les
fuseaux : le matin japonais y tombe au même endroit que la nuit américaine, et
le cycle s'annule. En ramenant chaque position à l'heure **solaire** de sa
longitude (quinze degrés par heure), le rythme réapparaît : le trafic culmine
vers 10 h locale et tombe au plus bas vers 1 h, dans un rapport de près de
**12 pour 1**.

L'heure solaire ignore les fuseaux administratifs et l'heure d'été. Pour lire
un cycle jour / nuit c'est précisément ce qu'il faut, puisque le soleil ne
connaît pas les décrets.

## Deux signaux que la donnée portait sans les montrer

- **Codes de détresse.** Le transpondeur transmet un code à quatre chiffres,
  et l'OACI en réserve trois : 7500 détournement, 7600 panne radio, 7700
  urgence générale. Ils sont désormais traduits dans `emergency_kind` et
  listés dans le tableau de bord. À lire comme un signal et non comme un
  fait : un 7500 résulte presque toujours d'une erreur de sélection.
- **Fraîcheur de la position.** `position_age_seconds` mesure l'écart entre
  l'instant du relevé et la dernière position émise. La médiane est d'une
  seconde, mais la queue de distribution monte à plusieurs heures : OpenSky
  conserve le dernier point connu d'un appareil sorti de couverture. Au-delà
  de 300 secondes, soit au-delà du 99e centile mesuré, la position est
  marquée `is_position_stale` et **écartée de la carte** plutôt que dessinée
  comme du trafic courant. Le nombre de positions écartées est affiché.

Le tableau de bord expose les deux (sélecteur d'aéroport + camembert
constructeurs).

## Des relevés aux vols

Le flux ADS-B ne contient pas de vols, seulement des photos d'appareils prises
toutes les demi-heures environ. `fct_flights` les recoud : 10,8 millions de vols
sur 110 jours d'historique, dont la série de chaque avion (« YVR → MTY → YYZ →
AUS ») s'affiche dans sa fiche, et les liaisons les plus fréquentées dans
l'onglet *Trafic*.

- **Découpage.** Un relevé en vol ouvre un nouveau vol s'il suit un relevé au
  sol, un changement d'indicatif, un trou de plus de 4 h, ou une approche
  finale d'un autre aéroport (escale tombée entre deux relevés : un
  aller-retour DFW, Monroe, DFW sous le même indicatif devenait un vol en
  boucle). Exception au trou : vu en croisière des deux côtés sous le même
  indicatif, c'est une traversée océanique hors couverture, pas deux vols.
- **Extrémités.** Un départ vu au sol est un fait ; un départ déduit d'une
  montée ou d'une escale est une inférence. La table garde la méthode, et la
  fiche les distingue à l'écran. Au sol, un aéroport à service régulier passe
  avant un aérodrome privé plus proche ; en vol bas, seuls ces aéroports
  comptent, dans un rayon de 25 km (à 1 200 m sur le plan de descente, un
  avion est encore à une vingtaine de kilomètres de la piste).
- **Durées en fourchettes.** Le décollage a eu lieu entre le dernier relevé
  au sol et le premier en vol : la durée estimée va du milieu d'une fourchette
  au milieu de l'autre. Sydney-Melbourne ressort à 1 h 13 - 1 h 22 selon le
  sens.
- **Incrémental, et vérifié.** Seuls les vols touchant le dernier jour sont
  recalculés (2 s contre 35 s pour tout reconstruire). Un test reconstruit
  deux jours par la voie incrémentale et les compare ligne à ligne à la
  reconstruction complète : identiques.

**Ce que ça vaut.** Confronté sur 185 vols récents aux itinéraires publiés
(adsbdb), le départ et l'arrivée concordent exactement pour 39 % d'entre eux.
Le reste se partage entre deux cas. 35 % n'ont aucune extrémité commune avec
l'itinéraire publié : l'indicatif sert à plusieurs étapes dans la journée
(pratique courante aux États-Unis), et la référence elle-même ne dit pas
laquelle était volée. Parmi les vols comparables, les deux extrémités
concordent dans 61 % des cas, et chacune prise seule environ trois fois sur
quatre. Seuls 7 % des vols ont un départ **et** une arrivée identifiés : un
relevé par demi-heure ne surprend pas chaque avion près d'un aéroport. Les
liaisons affichées comptent donc des vols *observés*, et favorisent les
régions bien couvertes.

## Journal du ciel

Chaque jour, la collecte referme la journée UTC de la veille et en tire une
page datée : le volume comparé aux quatre mêmes jours de semaine précédents,
les vols reconstitués et la plus longue liaison, les aéroports sortis de
leur normale, les codes d'urgence, les records. Les éditions sont archivées
sur R2 (`journal/AAAA-MM-JJ.json`) et copiées dans l'entrepôt de service :
le site garde une page par jour, même quand personne ne le visite.

- **Le modèle rédige, il ne calcule pas.** Dix requêtes SQL fixes
  ([`journal.py`](src/skytrace/agent/journal.py)) produisent les faits ;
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

## Ce qui sort de l'ordinaire

Un classement dit où il y a du trafic ; il ne dit pas où le trafic n'est pas
celui d'habitude. Atlanta reste premier même un jour de tempête.
`fct_airport_daily_deviation` compare chaque aéroport à **sa propre
normale** : la présence moyenne d'appareils dans son rayon, par relevé, face
à la médiane de ses 28 jours précédents.

- **Médiane et écart absolu médian, pas moyenne et écart-type.** Un jour
  exceptionnel dans la fenêtre déplacerait une moyenne et masquerait le
  suivant ; la médiane l'ignore. Le score est un z-score robuste.
- **Une moyenne par relevé, pas un compte d'appareils.** La cadence de
  collecte a varié (réessais, trous du planificateur) ; une moyenne par relevé
  n'en dépend pas.
- **Les jours vides comptent.** Une grille aéroports × jours conserve le jour
  où aucun appareil n'a été vu, au lieu de le perdre faute de ligne : c'est
  le cas le plus parlant.
- **Quatre seuils à la fois** pour qu'un écart soit retenu : normale établie
  (14 jours), aéroport actif, score au-delà de 3,5 **et** écart d'au moins
  30 %. Sans le dernier, un grand aéroport très régulier serait signalé pour
  5 % de variation.

La page *Radar* liste les écarts de la semaine et trace la série d'un
aéroport face à sa normale. Le copilote connaît la table, et un cas
d'évaluation la couvre. Limite affichée en clair : un écart peut venir du
trafic réel comme de la couverture des récepteurs, et une présence nulle
signale le plus souvent un récepteur en panne.

### Et la météo, ce jour-là ?

Dire « c'est inhabituel » ne suffit pas : on veut savoir pourquoi. Pour
chaque écart retenu, et seulement pour eux (trois ou quatre par jour dans le
monde), le pipeline demande à Open-Météo la météo horaire du jour aux
coordonnées de l'aéroport ([`weather.py`](src/skytrace/ingestion/weather.py)).
Une seule requête par journée couvre tous ses aéroports. `fct_ecarts_meteo`
en tire alors le phénomène le plus gênant pour l'exploitation et ses heures
UTC, dans cet ordre : orages, neige, pluie verglaçante, rafales d'au moins
70 km/h, brouillard, fortes pluies.

- **Une coïncidence, pas une cause.** Le modèle ne conclut à une
  « explication probable » que pour une **baisse** accompagnée d'un
  phénomène gênant sur place. Une hausse n'est jamais imputée au temps
  local, même si la neige ou le brouillard peuvent retenir des avions au
  sol et gonfler la présence comptée : la page le dit comme une
  possibilité. Une journée à zéro appareil n'est pas imputée non plus, car
  un récepteur hors service reste plus probable qu'une fermeture.
- **Deux API, selon l'âge de la journée.** La réanalyse ERA5 couvre tout
  l'historique, mais ne reconstitue ni les orages ni le brouillard : sur les
  317 premiers écarts, elle n'en donnait aucun, été américain compris. Les
  journées récentes passent donc par la prévision archivée. Son historique
  se révèle limité à 70 jours environ, et non aux 92 annoncés ; au-delà, la
  réanalyse prend le relais.
- **Ce que disent les 317 premiers écarts.** Une météo gênante accompagne
  15 % des baisses et 20 % des hausses. Elle n'explique donc qu'une minorité
  d'écarts, la plupart venant de la couverture du réseau. Les cas où elle
  compte sont nets : Taipei le 23 octobre, en plein typhon (orages, rafales
  à 107 km/h, 69 mm de pluie, −74 %), ou LaGuardia le 27 novembre (rafales
  à 94 km/h, −86 %).

La section *Ce qui sort de l'ordinaire* donne la phrase météo de chaque
écart, et le Journal du ciel la reçoit parmi ses faits.

## Les 24 prochaines heures

À chaque collecte, `skytrace prevoir` prévoit le nombre d'avions en vol dans
le monde, heure par heure, pour les 24 heures suivantes
([`prevision.py`](src/skytrace/prevision.py)). Trois modèles sont en
concurrence :

| Modèle | Ce qu'il fait |
|---|---|
| Même heure la veille | La référence naïve : un modèle qui ne la bat pas n'apporte rien. |
| Normale des 4 semaines | Médiane de la même heure sur les quatre semaines précédentes : elle porte le cycle du jour et celui de la semaine. |
| Gradient boosting | Prédit l'écart à cette normale, à partir du calendrier et des écarts récents (à l'instant de la prévision, la veille et la semaine précédente à l'heure visée). |

**Le modèle publié est celui qui gagne le backtest**, recalculé à chaque
prévision. Le backtest porte sur quatre semaines glissantes, chacune prédite
par un modèle qui n'a rien vu d'elle ni de la suite. Les trois scores sont
affichés, semaine par semaine, y compris quand le boosting perd. Erreur
relative moyenne mesurée en décembre 2026 sur 105 jours :

| Modèle | Erreur moyenne | Semaine de Thanksgiving |
|---|---|---|
| Gradient boosting | 6,3 % | 12,1 % |
| Même heure la veille | 7,6 % | 12,2 % |
| Normale des 4 semaines | 8,4 % | 12,5 % |

Le boosting gagne, mais d'un point et demi. Une semaine inhabituelle pèse
plus que le choix du modèle : aucun des trois n'anticipe un jour férié
qu'il n'a jamais vu.

Deux réglages viennent de ce que la donnée a montré :

- **Un relevé tronqué n'est pas une heure calme.** Une réponse partielle de
  la source a compté 521 avions au lieu de 9 000. Une heure sous la moitié de
  sa normale est traitée comme manquante, sinon elle fausserait la normale
  des quatre semaines suivantes.
- **Des arbres sobres.** Avec quinze semaines d'historique, chaque couple
  jour × heure n'est vu qu'une quinzaine de fois. Les premiers arbres
  apprenaient une semaine par cœur et faisaient sauter la prévision de dix
  points d'une heure à l'autre. Avec des feuilles de 300 exemples au moins
  et des écarts lissés sur trois heures, la courbe prévue est plus lisse que
  la série réelle, pour une erreur légèrement meilleure.

La plage affichée autour de la prévision reprend les 10e et 90e centiles
des erreurs du backtest à la même échéance. Chaque prévision est archivée
sur le lac (`previsions/AAAA-MM-JJ.json`) : une fois l'heure passée, la page
la compare au réalisé et dit si l'observé est bien tombé dans la plage
annoncée environ huit fois sur dix.

## Données ouvertes

La page [Données ouvertes](https://skytrace-data.streamlit.app/~/+/donnees) donne
à télécharger, en Parquet ou en CSV, les tables que le projet a le droit de
republier, avec leur dictionnaire de colonnes, et une console SQL pour les
interroger sans rien installer.

**Les positions OpenSky n'y sont pas.** Leurs conditions d'utilisation
interdisent de redistribuer les données : elles nourrissent les graphiques,
pas les téléchargements. Le relevé ouvert vient donc d'une seconde source,
[adsb.lol](https://adsb.lol), qui publie son API et ses données sous Open
Database License ([`adsblol.py`](src/skytrace/ingestion/adsblol.py)) :

- **Vingt zones**, un cercle de 250 milles nautiques autour d'un grand
  aéroport, interrogées chaque heure : 480 requêtes par jour, sous le plafond
  gratuit de 500. Sept sont africaines, pour mesurer le trou de couverture
  au lieu de le subir.
- **La vie privée avant l'écriture.** Les appareils inscrits aux programmes
  de confidentialité de la FAA (LADD, PIA) sont retirés avant que rien ne soit
  écrit : une donnée ouverte est publiée pour toujours.
- **Une zone vide n'est pas une zone muette.** Chaque zone qui répond est
  consignée, avec ou sans avion. Une zone refusée (quota, panne) n'a pas de
  ligne, au lieu d'un zéro qui mentirait.

Ce que le relevé a montré le 6 décembre 2026 vers 23 h UTC : 589 appareils
autour de New York, 96 autour de Francfort, 20 autour du Caire, 3 autour de
Nairobi, 2 autour de Dakar et de Johannesburg, aucun autour de Lagos ni
d'Addis-Abeba. Le trou n'est pas dans le ciel, il est dans le réseau de
récepteurs : le combler demande l'ADS-B par satellite, payant partout.

**La console SQL n'interroge pas l'entrepôt.** Elle lit une autre base,
construite en n'y copiant que les quatre tables ouvertes : une requête ne
peut pas atteindre ce qui n'existe pas dans le fichier qu'elle lit. S'y
ajoutent les verrous de l'agent (une seule instruction SELECT vérifiée par le
parseur de DuckDB, lecture seule sans accès aux fichiers ni au réseau, 5
secondes, 500 lignes), 40 requêtes par session et un débit partagé par tous
les visiteurs.

| Table | Source | Licence |
|---|---|---|
| `fct_open_zone_hourly` | adsb.lol | ODbL, © contributeurs adsb.lol |
| `fct_open_positions` (7 jours) | adsb.lol | ODbL, © contributeurs adsb.lol |
| `dim_airport` | OurAirports | Domaine public |
| `dim_airline` | OpenFlights | ODbL |

## Le tableau de bord mesure aussi le pipeline

Un onglet **Coulisses** rassemble ce qu'un tableau de bord montre rarement :
ce qu'il vaut lui-même.

- **Santé du pipeline, passage par passage.** Chaque exécution de
  `skytrace pipeline` consigne ce qu'elle a fait, qu'elle réussisse ou non,
  dans `pipeline/passages/AAAA-MM-JJ.json` sur le lac :
  - son issue (réussite, échec passager, quota épuisé, verdict de qualité) et sa durée ;
  - le relevé écrit et son nombre d'avions ;
  - le compte rendu de dbt (modèles construits, tests passés, en
    avertissement ou en échec, et leur nom) ;
  - le solde de crédits que renvoie OpenSky lui-même, et non un compteur local
    qui repart de zéro sur chaque runner.

  L'onglet en tire les passages réussis sur sept jours, l'issue des passages
  jour par jour, le solde de crédits et les derniers incidents, chacun avec
  un lien vers son exécution GitHub. S'y ajoute le coût du modèle : celui du
  Journal du ciel, archivé avec chaque édition, et celui de la démo du jour.
  Aucun message d'erreur n'est gardé, seulement le type d'exception, car un
  message peut contenir une adresse ou un secret. Un passage tué de
  l'extérieur ne consigne rien : il se voit comme un trou dans la
  ponctualité.
- **Ponctualité réelle de la collecte.** Le cron est déclaré une fois par
  heure. Il l'était toutes les 30 minutes, mais sur 48 exécutions quotidiennes
  demandées GitHub n'en honorait qu'une quinzaine, pour un écart médian de
  73 minutes : réclamer une cadence que l'ordonnanceur ne tient pas ne
  collecte rien de plus, cela rend seulement le décalage illisible. GitHub
  exécute les tâches planifiées « au mieux » et dépriorise les dépôts publics
  peu actifs. Les seuils du bandeau de fraîcheur sont calibrés sur cette
  distribution mesurée, pas sur la cadence théorique.
- **Couverture du réseau, chiffrée.** 85 % des positions viennent de deux
  régions, l'Europe et l'Amérique du Nord. La carte mesure autant la densité
  des récepteurs bénévoles que celle du trafic : comparer des volumes entre
  régions n'a pas de sens, et les analyses restent valables à l'intérieur
  d'une région, pas entre elles.
- **Comment c'est construit**, et ce que le tableau de bord ne prétend pas
  être : ni du temps réel, ni des trajectoires, ni un recensement. Chaque
  limite est mesurée dans l'onglet plutôt qu'affirmée.

## Savoir que ça tourne encore

Deux garde-fous, nés de deux incidents réels.

**Une veille de fraîcheur** (`skytrace watchdog`, workflow `veille.yml`).
GitHub prévient quand un workflow échoue, mais pas quand il réussit sans rien
produire, ni quand il désactive lui-même les tâches planifiées d'un dépôt
resté soixante jours sans commit. La seule question qui couvre ces cas est
« quand le lac a-t-il été écrit pour la dernière fois ? ». Seuil à six
heures : les écarts réels entre deux collectes dépassent régulièrement trois
heures, et un seuil serré alerterait en permanence.

**Un test de migration** dans la CI. Les étapes existantes rejouaient
`dbt build` deux fois avec le *même* code : c'est de l'idempotence. Ce qui
casse en production, c'est un entrepôt bâti avec les *anciens* modèles puis du
dbt *neuf* par-dessus - une colonne ajoutée à un modèle incrémental n'est pas
rétro-remplie, un test `not_null` échoue sur tout l'historique, et l'aval est
ignoré sans que rien ne devienne rouge. La CI rejoue désormais cette
séquence : elle construit avec les modèles du commit précédent, puis avec
ceux d'aujourd'hui, et refuse le moindre modèle ignoré. Rejoué sur le commit
fautif, le garde-fou détecte bien les 40 modèles ignorés.

**L'entrepôt conservé d'une heure à l'autre.** Jusqu'en décembre 2026,
chaque collecte reconstruisait toute la table de faits depuis le lac, sur un
runner neuf. À 109 jours et 1,6 Go de lac, la construction ne tenait plus en
mémoire : trois tentatives de 13 minutes à chaque heure, toutes en échec, et
chaque reprise collectait un relevé de plus pour la même heure. Désormais
l'entrepôt est mis en cache entre deux exécutions (la clé suit l'empreinte
des modèles dbt), un entrepôt neuf est construit par tranches à mémoire
bornée, et une reprise ne recollecte pas un relevé déjà écrit
(`skytrace pipeline --sauter-si-recent 15`).

## Qualité des données

Le pipeline embarque **54 tests de données** exécutés à chaque `dbt build`
(9 modèles + 54 tests = 63 nœuds), qui bloquent la construction des modèles
en aval dès qu'un contrôle échoue.

| Type | Exemples |
|---|---|
| Intégrité | unicité de `dim_aircraft`, clés étrangères vers les dimensions |
| Plausibilité physique | latitude ∈ [-90, 90], altitude ∈ [-500 m, 20 000 m], vitesse ≤ 780 kt |
| Domaine | `flight_phase` ∈ {sol, montée, descente, croisière, inconnu} |
| Grain | aucun doublon (appareil, instant) dans la table de faits |
| Cohérence | `distinct_aircraft` ≤ `position_count` dans les agrégats |
| Fraîcheur | `dbt source freshness` alerte si l'ingestion s'est arrêtée |
| Amont | contrôle Dagster : un snapshot vide fait échouer l'exécution |

Le test générique `accepted_range` est implémenté dans le projet plutôt
qu'importé de `dbt_utils` : une dépendance de moins, et le comportement
reste lisible dans le dépôt.

**Pourquoi un snapshot vide est traité comme une erreur** : l'API répond
`200 OK` avec une liste vide. Sans contrôle explicite, le pipeline
continuerait à tourner en produisant du vide, et le problème ne serait
détecté que par un humain regardant un tableau de bord plat.

## Orchestration

Deux cadences, parce que les deux sources n'ont pas la même nature :

| Planning | Fréquence | Contenu |
|---|---|---|
| `traffic_every_15_minutes` | `*/15 * * * *` | Snapshot de trafic + toute la chaîne dbt |
| `reference_daily` | `0 4 * * *` | Référentiel aéroports + reconstruction en aval |

**Le budget de crédits est calculé, pas espéré.** La zone `france` fait
160 deg², soit 3 crédits par appel selon le barème OpenSky. À 96 exécutions
par jour, cela fait 288 crédits sur les 400 alloués en anonyme - la marge
absorbe les relances manuelles. Ce calcul est **verrouillé par un test
unitaire** (`test_france_stays_within_the_anonymous_budget`) : élargir la
zone sans fournir d'identifiants fait échouer la CI.

Un compteur de crédits persisté sur disque refuse tout appel qui dépasserait
le quota, y compris après un redémarrage du worker.

## Décisions techniques

Les arbitrages sont documentés sous forme d'ADR (Architecture Decision
Records) dans [`docs/adr/`](docs/adr/) :

| ADR | Décision |
|---|---|
| [0001](docs/adr/0001-orchestrateur.md) | Dagster plutôt qu'Airflow |
| [0002](docs/adr/0002-entrepot.md) | DuckDB plutôt qu'un entrepôt cloud |
| [0003](docs/adr/0003-modele-dimensionnel.md) | Modèle en étoile, grain et additivité |
| [0004](docs/adr/0004-jointure-spatiale.md) | Blocking par grille plutôt qu'extension spatiale |
| [0005](docs/adr/0005-copilote-ia.md) | Copilote Claude : boucle d'outils hébergée, bac à sable SQL, évaluations |

Voir aussi [`docs/architecture.md`](docs/architecture.md) pour le détail des
flux, du partitionnement et de la stratégie incrémentale.

## Déploiement en ligne (gratuit)

Le projet tourne en local, mais un pipeline ne se juge qu'en fonctionnement.
Il se déploie donc gratuitement, **sans serveur à administrer** :

- **GitHub Actions** joue le rôle de l'ordonnanceur en production : le
  workflow [`collect.yml`](.github/workflows/collect.yml) collecte un
  relevé chaque heure vers le lac Parquet sur Cloudflare R2, construit
  l'entrepôt (gardé en cache d'une heure à l'autre), le teste, puis **publie
  un entrepôt de service** : toutes les tables agrégées, et les positions
  détaillées des 7 derniers jours (environ 350 Mo).
- **Streamlit Community Cloud** héberge le tableau de bord. Il ne construit
  rien : il **télécharge** l'entrepôt de service désigné par un manifeste,
  vérifie son empreinte SHA-256 et le met en place d'un renommage atomique.
  Un conteneur neuf est prêt en quelques secondes, et un visiteur ne lit
  jamais un fichier à moitié publié. Le copilote s'active en ajoutant
  `ANTHROPIC_API_KEY` dans les *Secrets* de l'application (quotas réglables
  par `SKYTRACE_AGENT_SESSION_LIMIT` et `SKYTRACE_AGENT_DAILY_LIMIT`). Le
  Journal du ciel, lui, est rédigé par la collecte : il lui faut le secret
  `ANTHROPIC_API_KEY` du dépôt GitHub. La démo ne fait aucun appel pour
  l'afficher.
- **Maintien en éveil** : Streamlit endort une application sans visite.
  Les crons de GitHub étant honorés « au mieux », la visite est déclenchée
  toutes les quatre heures par la collecte elle-même, relancée chaque heure
  par un déclencheur externe.

### Surface publique et sécurité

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

Dagster n'est pas déployé : il reste l'ordonnanceur de développement local.
GitHub Actions est son équivalent cloud gratuit. Distinguer l'outil de
développement du mécanisme de déploiement fait partie du métier.

**Marche à suivre complète : [`docs/deploiement.md`](docs/deploiement.md).**
**Surveillance qui survit à une panne de GitHub Actions :
[`docs/surveillance-externe.md`](docs/surveillance-externe.md).**
**Ce qui fait tourner le projet sans intervention :
[`docs/autonomie.md`](docs/autonomie.md).**
**Les trois reglages facultatifs qui ne peuvent venir que de vous :
[`docs/mise-en-service.md`](docs/mise-en-service.md).**

## Structure du dépôt

```
src/skytrace/         Bibliothèque : config, client API, ingestion, entrepôt
    config.py           Configuration 12-factor, barème de crédits
    opensky/            OAuth2, client résilient, schéma Arrow
    ingestion/          Écriture Parquet partitionné (couche bronze)
    warehouse/          Accès DuckDB
    agent/              Copilote Claude, bac à sable SQL, MCP, évaluations, journal
dbt/skytrace/         Transformations SQL, tests, macros
    models/staging/       Nettoyage et typage
    models/intermediate/  Dédoublonnage, jointure spatiale
    models/marts/         Modèle en étoile
    seeds/                Référentiels tenus à la main (types d'avions, noms corrigés)
    tests/                Tests singuliers + test générique maison
orchestration/        Assets, contrôles, jobs et plannings Dagster
dashboard/            Application Streamlit (auto-reconstruction cloud)
    copilote.py         Onglets Copilote IA et Architecture, briefing
evals/                Jeu d'évaluation du copilote et derniers résultats
scripts/              Génération de données synthétiques (démo, CI)
tests/                Tests unitaires Python (réseau simulé)
docs/                 Architecture, ADR et guide de déploiement
requirements.txt      Dépendances lues par Streamlit Community Cloud
.github/workflows/    ci.yml (tests) + collect.yml (collecte planifiée)
```

## Limites connues

Elles sont assumées et documentées plutôt que masquées :

- **La zone est un rectangle**, pas une frontière. La fenêtre « France »
  attrape Zurich, Barcelone et Gatwick. C'est le comportement de l'API
  OpenSky, qui ne prend qu'une boîte englobante.
- **Atterrissage / décollage sont inférés**, pas déclarés. ADS-B ne diffuse
  pas de plan de vol : les colonnes `climbing_aircraft` et
  `descending_aircraft` reposent sur le taux de montée observé à proximité
  d'un aéroport. Fiable en tendance, pas comme comptage officiel de
  mouvements.
- **La couverture ADS-B est très inégale, c'est la limite principale.** Le
  réseau OpenSky repose sur des récepteurs hébergés par des bénévoles : là où
  personne n'en installe, aucun avion n'est vu, même s'il en passe. Mesuré sur
  un relevé mondial de 8 194 aéronefs :

  | Europe | Amérique du Nord | Asie (S/E) | Afrique | Moyen-Orient | Russie |
  |---|---|---|---|---|---|
  | 57 % | 19 % | 13 % | 4 % | **0,6 %** | **0,2 %** |

  Le Moyen-Orient à 0,6 % alors que Dubaï et Doha comptent parmi les premiers
  hubs mondiaux montre bien qu'il s'agit d'un biais d'observation, pas d'une
  réalité du trafic. **Ces données mesurent le trafic observable par le
  réseau, pas le trafic réel** : toute comparaison entre régions est donc à
  proscrire, et les analyses de ce projet restent intra-région ou
  intra-aéroport.
- **En mode anonyme, pas d'historique.** Seul l'instant présent est
  accessible : la profondeur d'historique se construit en laissant tourner
  l'ordonnanceur.
- **L'entrepôt se reconstruit en entier à chaque déploiement du tableau de
  bord**, faute de stockage persistant sur l'hébergement gratuit. La table de
  faits est donc bâtie par tranches de volume borné
  ([`src/skytrace/warehouse/tranches.py`](src/skytrace/warehouse/tranches.py)),
  ce qui plafonne la mémoire : mesuré sur 11,7 millions de lignes, 2,1 Go de
  pic contre 6,7 Go d'un seul bloc, pour un résultat identique ligne à ligne.
  Le temps, lui, croît avec l'historique (environ 5 minutes à 31 jours de lac).
  Le workflow de collecte n'utilise pas ce découpage : son runner dispose de
  16 Go, ce que l'historique atteindrait vers 125 jours de collecte horaire.

## Sources et licences

- [OpenSky Network](https://opensky-network.org) - données ADS-B, usage
  non commercial et recherche
  ([conditions](https://opensky-network.org/about/terms-of-use)), non
  redistribuées. Référence demandée par OpenSky : Matthias Schäfer, Martin
  Strohmeier, Vincent Lenders, Ivan Martinovic et Matthias Wilhelm,
  « Bringing up OpenSky: A large-scale ADS-B sensor network for research »,
  *ACM/IEEE IPSN*, avril 2014.
- [adsb.lol](https://adsb.lol) - relevé ouvert, Open Database License,
  © contributeurs adsb.lol
- [OurAirports](https://ourairports.com/data/) - référentiel aéroports,
  domaine public
- [Open-Meteo](https://open-meteo.com/) - qualité de l'air, usage non
  commercial gratuit
- [OpenSky aircraft database](https://opensky-network.org/aircraft-database) -
  métadonnées aéronefs, usage non commercial et recherche
- [OpenFlights](https://openflights.org/data.html) - référentiel compagnies,
  Open Database License
- [Planespotters](https://www.planespotters.net/photos/api) - photographies
  d'aéronefs, usage non commercial ; chaque cliché est crédité à son auteur
  dans l'interface

Code sous licence MIT.
