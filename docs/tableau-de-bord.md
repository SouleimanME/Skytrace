# Le tableau de bord

Ce que montre chaque vue, et d'où viennent ses chiffres.

## La carte et les fiches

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

## Liens partageables

L'adresse de la page suit ce qu'elle montre : elle se copie telle quelle, ou
avec le bouton « Copier le lien » du globe.

| Paramètre | Effet | Exemple |
|---|---|---|
| `cherche` | Met une compagnie, un constructeur ou un vol en avant sur le globe | `?cherche=Air France` |
| `avion` | Suit un appareil, par son adresse OACI 24 bits | `?avion=3944ed` |
| `onglet` | Ouvre une rubrique | `?onglet=carbone` |
| `compagnie`, `pays`, `constructeur`, `phase` | Posent les filtres de la carte | `?pays=France&phase=croisière` |

Un lien survit au vol qu'il montrait : si l'avion s'est posé depuis, la page
le dit et affiche sa dernière position connue. Une adresse étant écrite par
n'importe qui, chaque valeur est validée à l'arrivée, et un filtre n'est posé
que s'il figure parmi ceux que la page propose
([`liens.py`](../dashboard/liens.py)).

## Pendant un chargement

Un avion roule sur une piste et décolle quand c'est prêt. Sa position est l'avancement
réel quand il est connu : octets reçus de l'entrepôt au démarrage du serveur, puis
sections affichées à la première visite. Sinon (un filtre, une rédaction de Claude)
l'animation tourne en boucle sans annoncer de pourcentage. Elle ne s'affiche qu'après
six dixièmes de seconde, et reste immobile si le système demande moins de mouvement
([`chargement.py`](../dashboard/socle/chargement.py)).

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
- **La démo montre l'entrepôt, elle ne le construit pas.** L'hébergement
  gratuit n'en a pas la mémoire : c'est la collecte qui construit, et le site
  télécharge le résultat. Si le stockage ne répond pas, la page attend et
  réessaie. Un entrepôt neuf est bâti par tranches de volume borné
  ([`tranches.py`](../src/skytrace/warehouse/tranches.py)) : mesuré sur 11,7
  millions de lignes, 2,1 Go de pic contre 6,7 Go d'un seul bloc, pour un
  résultat identique ligne à ligne.

[Retour au README](../README.md)
