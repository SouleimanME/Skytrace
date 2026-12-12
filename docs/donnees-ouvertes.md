# Données ouvertes

Les tables que le projet a le droit de republier, et comment la console SQL
est isolée.

## Ce qui est publié

La page [Données ouvertes](https://skytrace-data.streamlit.app/~/+/donnees) donne
à télécharger, en Parquet ou en CSV, les tables que le projet a le droit de
republier, avec leur dictionnaire de colonnes, et une console SQL pour les
interroger sans rien installer.

**Les positions OpenSky n'y sont pas.** Leurs conditions d'utilisation
interdisent de redistribuer les données : elles nourrissent les graphiques,
pas les téléchargements. Le relevé ouvert vient donc d'une seconde source,
[adsb.lol](https://adsb.lol), qui publie son API et ses données sous Open
Database License ([`adsblol.py`](../src/skytrace/ingestion/adsblol.py)) :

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

[Retour au README](../README.md)
