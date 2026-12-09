# Le trafic aerien se lit-il dans le NO2 au sol ?

Analyse construite sur le mart `fct_airport_hourly_air_quality`, qui joint l'activite aeroportuaire horaire (positions ADS-B OpenSky) aux concentrations de polluants mesurees au sol a proximite (Open-Meteo).

## Donnees

- Panel : **3309 observations** (aeroport x heure).
- Aeroports : **14**.
- Periode : 2026-09-04 00:00:00+00:00 -> 2026-09-14 23:00:00+00:00 (UTC).

> Echantillon encore modeste : il s'etoffe a chaque execution du pipeline. Les ordres de grandeur ci-dessous sont deja stables, la precision augmentera avec le temps.

## Resultat

Hypothese testee : *plus il y a d'avions autour d'un aeroport a une heure donnee, plus le NO2 mesure au sol est eleve.*

| Niveau de controle | r avions ~ NO2 | IC 95 % | p |
|---|---|---|---|
| 1. Brute (pooled) | **+0.196** | - | - |
| 2. Intra-aeroport (retrait de l'effet aeroport) | **-0.059** | [-0.119 ; +0.011] | 0.117 |
| 3. + retrait du cycle jour/nuit | **+0.151** | [+0.097 ; +0.194] | 0.002 |
| 4. + retrait de l'effet du jour (semaine, meteo) | **+0.047** | [+0.008 ; +0.085] | 0.034 |

> Le chiffre est un **coefficient de correlation de Pearson (r)** : sans unite, de -1 (tendances opposees) a +1 (tendances identiques), 0 signifiant aucun lien. Le NO2 sous-jacent est mesure en microgrammes par metre cube (ug/m3).

Vu aeroport par aeroport, la correlation est negative pour **10 des 14** aeroports ayant assez d'heures :

| Aeroport | Heures | r (avions ~ NO2) |
|---|---|---|
| NCE | 217 | -0.255 |
| TLS | 222 | -0.215 |
| LYS | 215 | -0.198 |
| BCN | 260 | -0.161 |
| ZRH | 262 | -0.144 |
| LGW | 264 | -0.128 |
| BSL | 252 | -0.094 |
| FRA | 255 | -0.060 |
| MXP | 259 | -0.028 |
| BOD | 204 | -0.008 |
| ORY | 261 | +0.052 |
| MRS | 219 | +0.056 |
| NTE | 162 | +0.108 |
| CDG | 257 | +0.189 |

![Trafic vs NO2](img/analyse_trafic_qualite_air.png)

## Interpretation

Chaque niveau retire un facteur de confusion, et le chiffre bouge a chaque fois : c'est l'enseignement principal.

- **Effet 'entre aeroports'.** Les grands hubs sont dans des metropoles au NO2 de fond plus eleve. Ils cumulent beaucoup de trafic ET beaucoup de NO2, ce qui gonfle la correlation brute. Une fois la moyenne de chaque aeroport retiree, il ne reste presque rien (-0.059, p = 0.117).
- **Cycle jour/nuit.** Le trafic aerien reste haut toute la journee ; le NO2 culmine aux pointes du matin et du soir et tombe au plus bas l'apres-midi, quand l'air se melange. Ce decalage masque le lien : une fois la moyenne par heure de la journee retiree, une heure plus chargee que d'habitude A CETTE HEURE-LA s'accompagne d'un peu plus de NO2 (+0.151).
- **Effet du jour.** L'essentiel de ce lien vient pourtant des jours entiers : un jour de semaine a plus d'avions et plus de circulation qu'un dimanche, une journee sans vent garde le NO2 au sol. Une fois l'effet du jour retire, il reste +0.047.

**Conclusion.** A l'echelle horaire, le trafic aerien n'explique qu'une part negligeable du NO2 au sol : r = +0.047, soit environ 0.2 % de sa variance. Le NO2 mesure pres d'un aeroport est domine par le trafic routier, le chauffage et la meteo. Le resultat est une correlation descriptive, jamais une causalite.

## Limites

- Open-Meteo fournit un NO2 **modelise** (reanalyse), pas une station de mesure physique au bout de piste.
- Le point de reference est le centre de l'aeroport ; le panache reel depend du vent, non pris en compte ici.
- L'activite est inferee de la couverture ADS-B, inegale selon les zones.
