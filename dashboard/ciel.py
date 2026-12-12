"""Le ciel au-dessus de vous : le premier ecran de la page Radar.

Un globe, et sur lui les avions du dernier releve. Chacun REPART de sa
position mesuree pour filer a son cap et a sa vitesse, en accelere : une
seconde a l'ecran, dix minutes de vol. C'est l'estime des navigateurs
(position connue, cap, vitesse, temps ecoule), pas une invention : le globe
ne montre que ce que le releve permet de prolonger, et la legende le dit.

Ce qui en fait une scene plutot qu'une carte :

- chaque avion vole a une hauteur qui dit son altitude (exageree trente
  fois) : en tournant le globe, les long-courriers debordent de son bord ;
- le soleil est a sa vraie place a l'heure du releve, et la nuit avance
  avec l'heure rejouee : on voit les avions traverser le terminateur ;
- le globe s'ouvre au-dessus de la ville repere du fuseau horaire du
  visiteur, et compte les avions a moins de 500 km. Le fuseau est lu par le
  navigateur (`Intl`), compare a une table fixe, et n'est envoye nulle part ;
- un clic sur un avion le fait suivre : le globe tourne sous lui, une fiche
  dit ce qu'il est (registre des appareils) et son vol s'affiche, releve
  par releve, a son altitude ;
- un TIMELAPSE rejoue les 24 dernieres heures, un releve reel par heure,
  sans rien estimer : on voit le trafic suivre le jour autour du globe.

Par-dessus, le nombre d'avions en volets de tableau Solari.

Echanges avec Python : le composant ne demande que deux choses, par l'etat
du widget : le timelapse (un booleen) et la fiche d'un avion (son
identifiant OACI de 24 bits). L'identifiant est valide par `icao_valide`
puis passe en parametre lie, jamais colle dans une requete.

Securite : le composant ne recoit que des nombres et des textes courts,
qu'il ecrit avec `textContent` ou sur le canevas, jamais avec `innerHTML`.
Rien de ce qui vient des donnees ne peut devenir du HTML.
"""

from __future__ import annotations

import base64
import math
import re

import numpy as np
import pandas as pd

import client
from gabarits import gabarit
from pays import en_francais
from recherche import index_des_noms

#: Une seconde a l'ecran vaut ACCELERATION secondes de vol.
ACCELERATION = 600

#: Requete du composant : les appareils comptes dans le titre, et eux seuls
#: (en l'air, position fraiche, au dernier releve).
REQUETE = """
select p.aircraft_icao24, p.longitude, p.latitude, p.heading_deg, p.ground_speed_kt,
       p.barometric_altitude_ft, p.callsign, a.aircraft_type, a.airline_icao,
       a.airline_name, a.operator, a.manufacturer, vol.airline_name as compagnie_du_vol
from marts.fct_aircraft_positions p
left join marts.dim_aircraft a on a.aircraft_icao24 = p.aircraft_icao24
left join marts.dim_airline vol
    on regexp_matches(trim(p.callsign), '^[A-Z][A-Z][A-Z][0-9]')
   and vol.airline_icao = left(trim(p.callsign), 3)
where p.snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
  and not p.is_on_ground
  and not p.is_position_stale
  and p.latitude is not null and p.longitude is not null
"""

#: Un avion sur ECHANTILLON dans le timelapse : le tirage porte sur
#: l'identifiant, donc c'est le MEME avion d'une heure a l'autre. Ecrit en
#: dur dans REQUETE_TEMPS (aucune valeur n'est composee dans le SQL) ; un
#: test verifie que les deux concordent.
ECHANTILLON = 6

#: Combien d'heures de releves le timelapse pourrait montrer.
REQUETE_TEMPS_DISPO = """
select count(distinct date_trunc('hour', snapshot_at)) as heures
from marts.fct_aircraft_positions
where snapshot_at > (select max(snapshot_at) from marts.fct_aircraft_positions) - interval 24 hour
"""

#: Le timelapse : pour chaque heure des dernieres 24, le releve le plus
#: complet de l'heure (les collectes partielles sont ecartees), et
#: l'echantillon de ses avions en vol.
REQUETE_TEMPS = """
with releves as (
    select snapshot_at, count(*) as n
    from marts.fct_aircraft_positions
    where snapshot_at > (select max(snapshot_at) from marts.fct_aircraft_positions)
                        - interval 24 hour
      and not is_on_ground and not is_position_stale
      and latitude is not null and longitude is not null
    group by snapshot_at
),
horaires as (
    select snapshot_at, n
    from releves
    qualify row_number() over (
        partition by date_trunc('hour', snapshot_at) order by n desc, snapshot_at desc
    ) = 1
)
select h.snapshot_at, h.n, p.aircraft_icao24, p.longitude, p.latitude,
       p.barometric_altitude_ft
from horaires h
join marts.fct_aircraft_positions p using (snapshot_at)
where not p.is_on_ground and not p.is_position_stale
  and p.latitude is not null and p.longitude is not null
  and hash(p.aircraft_icao24) % 6 = 0
order by h.snapshot_at
"""

#: La fiche d'un appareil (deux parametres : l'icao24, deux fois). Le
#: registre dit ce qu'est l'avion ; la compagnie du VOL vient de l'indicatif
#: du dernier releve (ses trois lettres OACI), car l'exploitant inscrit au
#: registre est souvent perime (avion loue, revendu, affrete).
REQUETE_FICHE = """
with dernier as (
    select callsign
    from marts.fct_aircraft_positions
    where aircraft_icao24 = ?
      and snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
    limit 1
)
select a.registration, a.manufacturer, a.model, a.aircraft_type, a.operator,
       a.airline_name, a.built_year, a.origin_country,
       vol.airline_name as compagnie_du_vol
from (select 1) as un
left join marts.dim_aircraft a on a.aircraft_icao24 = ?
left join dernier on true
left join marts.dim_airline vol
    on regexp_matches(trim(dernier.callsign), '^[A-Z]{3}[0-9]')
   and vol.airline_icao = left(trim(dernier.callsign), 3)
"""

#: Les positions de l'appareil sur 24 heures (un parametre : l'icao24).
REQUETE_PISTE = """
select snapshot_at, longitude, latitude, barometric_altitude_ft, is_on_ground
from marts.fct_aircraft_positions
where aircraft_icao24 = ?
  and snapshot_at > (select max(snapshot_at) from marts.fct_aircraft_positions)
                    - interval 24 hour
  and latitude is not null and longitude is not null
order by snapshot_at
"""

#: Au-dela de ce trou entre deux releves, ce n'est plus le meme vol.
TROU_MAX = pd.Timedelta(minutes=90)

_ICAO24 = re.compile(r"[0-9a-f]{6}")


def icao_valide(valeur) -> str | None:
    """L'identifiant OACI 24 bits envoye par le navigateur, ou None.

    Six chiffres hexadecimaux, rien d'autre : c'est la seule valeur venue
    du visiteur qui atteint une requete, et elle y entre en parametre lie.
    """
    if not isinstance(valeur, str):
        return None
    candidat = valeur.strip().lower()
    return candidat if _ICAO24.fullmatch(candidat) else None


def _entier(valeur, defaut: int) -> int:
    try:
        nombre = float(valeur)
    except (TypeError, ValueError):
        return defaut
    return defaut if math.isnan(nombre) else round(nombre)


def _instant(valeur) -> float | None:
    try:
        nombre = float(valeur)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(nombre) or math.isinf(nombre) else round(nombre)


def _texte(valeur) -> str | None:
    if valeur is None or (isinstance(valeur, float) and math.isnan(valeur)):
        return None
    texte = str(valeur).strip()
    return texte or None


def charge_utile(
    positions: pd.DataFrame,
    en_vol: int,
    releve: str,
    instant: float | None = None,
    *,
    temps_dispo: bool = False,
    temps: dict | None = None,
    fiche: dict | None = None,
    co2: list[int] | None = None,
    aeroports: dict | None = None,
    routes: list[dict] | None = None,
    surligne: dict | None = None,
    lien: dict | None = None,
) -> dict:
    """Ce que le navigateur recoit : des colonnes de nombres, compactes.

    `instant` est l'heure du releve en secondes Unix (UTC) : elle place le
    soleil. Sans elle, le globe reste eclaire partout plutot que de montrer
    une nuit inventee.

    Cap et vitesse inconnus valent 0 : l'avion reste a sa position mesuree
    plutot que de partir dans une direction inventee. Altitude inconnue : -1.
    """
    types = positions["aircraft_type"] if "aircraft_type" in positions else [None] * len(positions)
    return {
        "n": int(en_vol),
        "releve": releve,
        "t": _instant(instant),
        "acceleration": ACCELERATION,
        "id": [str(v) for v in positions["aircraft_icao24"]],
        "lon": [round(float(v), 2) for v in positions["longitude"]],
        "lat": [round(float(v), 2) for v in positions["latitude"]],
        "cap": [_entier(v, 0) % 360 for v in positions["heading_deg"]],
        "vit": [max(_entier(v, 0), 0) for v in positions["ground_speed_kt"]],
        "alt": [_entier(v, -1) for v in positions["barometric_altitude_ft"]],
        "ind": [(_texte(c) or "")[:8] for c in positions["callsign"]],
        # Le type OACI et la taille qui va avec (voir gabarits.py).
        "typ": [(_texte(t) or "")[:4] for t in types],
        "env": [gabarit(t) for t in types],
        "temps_dispo": bool(temps_dispo),
        "temps": temps,
        "fiche": fiche,
        # Les couches (voir couches.py) : None quand l'entrepot ne les porte pas.
        "co2": co2,
        "aeroports": aeroports,
        "routes": routes,
        "surligne": surligne,
        # Ce que l'adresse demandait a l'arrivee (voir liens.py).
        "lien": lien,
        # Les noms de chaque avion : le globe cherche sans le serveur.
        "societes": index_des_noms(positions),
    }


def _base64(valeurs: np.ndarray, type_: str) -> str:
    return base64.b64encode(np.ascontiguousarray(valeurs, dtype=type_).tobytes()).decode("ascii")


def charge_temps(lignes: pd.DataFrame) -> dict:
    """Le timelapse, encode pour voyager leger.

    Une ligne par avion et par releve horaire. Quatre colonnes d'entiers de
    16 bits petit-boutistes, en base64 : un numero d'avion (le meme d'une
    heure a l'autre), la longitude et la latitude au centieme de degre,
    l'altitude en centaines de pieds (65535 : inconnue). `debuts[k]` est la
    premiere ligne du releve k ; `n[k]` le nombre total d'avions en vol a
    cette heure, echantillon ou pas.
    """
    vide = {"heures": [], "n": [], "debuts": [0], "id": "", "lon": "", "lat": "", "alt": ""}
    if lignes.empty:
        return vide
    lignes = lignes.sort_values("snapshot_at", kind="stable").reset_index(drop=True)
    numeros, _ = pd.factorize(lignes["aircraft_icao24"])
    garder = numeros < 65535
    lignes, numeros = lignes[garder].reset_index(drop=True), numeros[garder]
    releves = lignes.groupby("snapshot_at", sort=True).agg(n=("n", "first"), lignes=("n", "size"))
    if len(releves) < 2:
        return vide
    altitude = lignes["barometric_altitude_ft"].to_numpy(dtype=float)
    centaines = np.where(
        np.isnan(altitude) | (altitude < 0),
        65535,
        np.clip(np.round(np.nan_to_num(altitude) / 100), 0, 65534),
    )
    lon = np.clip(np.round(lignes["longitude"].to_numpy(dtype=float) * 100), -18000, 18000)
    lat = np.clip(np.round(lignes["latitude"].to_numpy(dtype=float) * 100), -9000, 9000)
    debuts = np.concatenate([[0], np.cumsum(releves["lignes"].to_numpy())])
    return {
        "heures": [_instant(pd.Timestamp(t).timestamp()) for t in releves.index],
        "n": [int(v) for v in releves["n"]],
        "debuts": [int(v) for v in debuts],
        "id": _base64(numeros, "<u2"),
        "lon": _base64(lon, "<i2"),
        "lat": _base64(lat, "<i2"),
        "alt": _base64(centaines, "<u2"),
    }


def vol_en_cours(piste: pd.DataFrame) -> pd.DataFrame:
    """Le dernier troncon en vol : apres le dernier passage au sol, ou apres
    un trou de plus de TROU_MAX entre deux releves (un autre vol)."""
    if piste.empty:
        return piste
    piste = piste.sort_values("snapshot_at").reset_index(drop=True)
    debut = len(piste)
    for j in range(len(piste) - 1, -1, -1):
        if bool(piste.loc[j, "is_on_ground"]):
            break
        if (
            debut < len(piste)
            and piste.loc[debut, "snapshot_at"] - piste.loc[j, "snapshot_at"] > TROU_MAX
        ):
            break
        debut = j
    return piste.iloc[debut:].reset_index(drop=True)


def fiche(icao: str, details: pd.DataFrame, piste: pd.DataFrame) -> dict:
    """La fiche d'un appareil : ce qu'en dit le registre, et son vol."""
    ligne = details.iloc[0] if len(details) else None

    def champ(nom: str) -> str | None:
        return None if ligne is None else _texte(ligne.get(nom))

    constructeur, modele = champ("manufacturer"), champ("model")
    # Le registre repete souvent le constructeur dans le modele (« The Boeing
    # Company » + « BOEING 737-800 ») : on ne le dit qu'une fois.
    if modele and constructeur:
        premier = modele.split()[0].lower()
        if premier in constructeur.lower().replace(",", " ").split():
            constructeur = None
    appareil = " ".join(x for x in (constructeur, modele) if x) or champ("aircraft_type")
    annee = _entier(ligne.get("built_year"), 0) if ligne is not None else 0
    vol = vol_en_cours(piste)
    return {
        "icao": icao,
        "compagnie": champ("compagnie_du_vol") or champ("airline_name") or champ("operator"),
        "modele": appareil,
        "immat": champ("registration"),
        "annee": annee if 1900 < annee < 2100 else None,
        "pays": en_francais(champ("origin_country")),
        "piste": {
            "t": [_instant(pd.Timestamp(t).timestamp()) for t in vol.get("snapshot_at", [])],
            "lon": [round(float(v), 3) for v in vol.get("longitude", [])],
            "lat": [round(float(v), 3) for v in vol.get("latitude", [])],
            "alt": [_entier(v, -1) for v in vol.get("barometric_altitude_ft", [])],
        },
    }


def horaires(lignes: dict[str, str]) -> dict:
    """Le decollage et l'arrivee estimee, pour la fiche du globe.

    Au plus trois lignes courtes, ecrites par `textContent` : rien de ce qui
    vient d'une source exterieure ne devient du HTML. `complete` dit au
    globe que la fiche complete est affichee sous lui.
    """
    return {
        "complete": True,
        "horaires": [[str(k)[:24], str(v)[:64]] for k, v in list(lignes.items())[:3]],
    }


HTML = client.lire("globe.html")

CSS = client.lire("globe.css")

JS = client.lire("globe.js")
