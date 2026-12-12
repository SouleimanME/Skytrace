# Les analyses, et ce qu'elles valent

Chaque résultat avec sa méthode, ses erreurs corrigées et ses limites.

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
([`ingestion/carburant.py`](../src/skytrace/ingestion/carburant.py)) et n'est pas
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
[`noms_compagnies`](../dbt/skytrace/seeds/noms_compagnies.csv) corrige six codes,
une ligne et un motif par correction ; la correction s'applique dès le
staging, donc à tout le projet.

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
détaillé et figure : [`docs/analyse_trafic_qualite_air.md`](analyse_trafic_qualite_air.md).
Estimateurs et tests : [`src/skytrace/stats.py`](../src/skytrace/stats.py).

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
coordonnées de l'aéroport ([`weather.py`](../src/skytrace/ingestion/weather.py)).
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
([`prevision.py`](../src/skytrace/prevision.py)). Trois modèles sont en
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

[Retour au README](../README.md)
