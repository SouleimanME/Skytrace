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
from gabarits import gabarit

#: Une seconde a l'ecran vaut ACCELERATION secondes de vol.
ACCELERATION = 600

#: Requete du composant : les appareils comptes dans le titre, et eux seuls
#: (en l'air, position fraiche, au dernier releve).
REQUETE = """
select p.aircraft_icao24, p.longitude, p.latitude, p.heading_deg, p.ground_speed_kt,
       p.barometric_altitude_ft, p.callsign, a.aircraft_type
from marts.fct_aircraft_positions p
left join marts.dim_aircraft a on a.aircraft_icao24 = p.aircraft_icao24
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
        "pays": champ("origin_country"),
        "piste": {
            "t": [_instant(pd.Timestamp(t).timestamp()) for t in vol.get("snapshot_at", [])],
            "lon": [round(float(v), 3) for v in vol.get("longitude", [])],
            "lat": [round(float(v), 3) for v in vol.get("latitude", [])],
            "alt": [_entier(v, -1) for v in vol.get("barometric_altitude_ft", [])],
        },
    }


HTML = """
<div class="ciel">
  <canvas class="globe" tabindex="0" role="img"
    aria-label="Globe des avions en vol au dernier relevé. Les flèches du clavier le font tourner, plus et moins le rapprochent et l'éloignent, Échap arrête le suivi d'un avion."></canvas>
  <div class="voile" aria-hidden="true"></div>
  <div class="haut">
    <span class="nom">SkyTrace</span>
    <p class="desc">Les positions ADS-B des avions du monde entier, relevées chaque heure
    par le réseau OpenSky, modélisées avec dbt dans DuckDB, et interrogeables en
    français avec Claude.</p>
  </div>
  <div class="bas">
    <div class="titre" role="heading" aria-level="1">
      <span class="volets" aria-hidden="true"></span>
      <span class="suite" aria-hidden="true">avions en vol au dernier relevé</span>
      <span class="lu"></span>
    </div>
    <p class="proche" hidden></p>
    <p class="legende"></p>
  </div>
  <aside class="fiche" hidden aria-label="Avion suivi">
    <div class="f-indic" aria-hidden="true"></div>
    <p class="lu f-lu"></p>
    <p class="f-cie"></p>
    <dl></dl>
    <p class="f-note"></p>
    <button class="f-fermer" type="button">Arrêter le suivi</button>
  </aside>
  <div class="cles">
    <p class="horloge" hidden><span>Heure rejouée</span><b aria-hidden="true"></b></p>
    <div class="frise" hidden>
      <input type="range" min="0" max="60" step="1" value="0" aria-label="Heure du relevé">
      <p class="frise-bornes"><span></span><span></span></p>
    </div>
    <ul class="teintes">
      <li><i class="c0"></i>au-dessus de 28 000 ft</li>
      <li><i class="c1"></i>de 10 000 à 28 000 ft</li>
      <li><i class="c2"></i>sous 10 000 ft</li>
      <li class="si-nuit" hidden><i class="cn"></i>côté nuit</li>
    </ul>
    <div class="actions">
      <button class="temps-bouton" type="button" hidden>Rejouer les dernières 24 h</button>
      <button class="recentrer" type="button" hidden></button>
      <button class="pause" type="button" aria-pressed="false">Mettre en pause</button>
    </div>
    <p class="indice">Glissez pour tourner le globe, cliquez un avion pour le suivre</p>
  </div>
  <div class="zoom" role="group" aria-label="Zoom du globe">
    <button class="rapprocher" type="button" aria-label="Rapprocher">+</button>
    <button class="eloigner" type="button" aria-label="Éloigner">−</button>
  </div>
  <div class="bulle" hidden></div>
</div>
"""

CSS = """
.ciel{
  --encre:#F2F4F1; --pale:#A9B4BC;
  /* Les tailles du titre suivent la largeur du heros (cqi), pas celle de la
     fenetre : sur un grand ecran, le heros reste borne par la page et le
     chiffre doit tenir sur une ligne dans sa colonne. */
  container-type:inline-size;
  position:relative; overflow:hidden; border-radius:10px; isolation:isolate;
  height:clamp(560px, 86vh, 880px);
  background:
    radial-gradient(90% 80% at 66% 50%, #1A2B3B 0%, #101B26 52%, #090F16 100%);
  color:var(--encre);
  font-family:'Archivo', sans-serif;
}
canvas{ position:absolute; inset:0; width:100%; height:100%; display:block;
  touch-action:pan-y; outline:none; }
canvas:focus-visible{ box-shadow:inset 0 0 0 2px #F08DBB; border-radius:10px; }
.ciel.tourne canvas{ cursor:grabbing; }
.voile{ position:absolute; inset:0; pointer-events:none;
  background:
    linear-gradient(90deg, rgba(8,14,20,.78) 0%, rgba(8,14,20,.45) 30%, rgba(8,14,20,0) 50%),
    linear-gradient(180deg, rgba(8,14,20,0) 60%, rgba(8,14,20,.55) 100%); }
.haut{ position:absolute; top:28px; left:32px; max-width:min(40%, 30rem);
  display:flex; flex-direction:column; gap:10px; pointer-events:none; }
.haut, .bas{ transition:opacity .45s ease; }
/* Suivre un avion, c'est regarder lui seul : le titre s'efface. */
.ciel.suit .haut, .ciel.suit .bas{ opacity:0; }
.ciel.suit .teintes, .ciel.suit .indice{ display:none; }
.nom{ font-stretch:125%; font-weight:800; font-size:1.5rem; letter-spacing:-0.01em; }
.desc{ margin:0; color:var(--pale); font-size:.875rem; line-height:1.55; }
.bas{ position:absolute; left:32px; bottom:30px; max-width:min(46%, 36rem);
  pointer-events:none; }
.titre{ margin:0; }
.volets{ display:flex; flex-wrap:nowrap; gap:.1em; font-size:clamp(2.5rem, 6.8cqi, 5.75rem);
  line-height:1; perspective:600px; }
.volet{ position:relative; display:inline-block; min-width:.78em; padding:.08em .1em .06em;
  text-align:center; background:#0B1218; color:var(--encre); border-radius:.07em;
  font-stretch:112%; font-weight:700; font-variant-numeric:tabular-nums;
  box-shadow:0 .04em 0 rgba(0,0,0,.5), inset 0 0 0 1px rgba(242,244,241,.06); }
.volet::after{ content:""; position:absolute; left:0; right:0; top:50%; height:.02em;
  background:#000; opacity:.85; }
.volet.claque{ animation:claque 90ms linear; }
@keyframes claque{ from{ transform:rotateX(-70deg); filter:brightness(.6); } to{ transform:none; } }
.sep{ display:inline-block; width:.12em; }
.suite{ display:block; margin-top:.3em; font-stretch:125%; font-weight:650;
  font-size:clamp(1.25rem, 2.25cqi, 2rem); letter-spacing:-0.02em; line-height:1.1; }
.lu{ position:absolute; width:1px; height:1px; overflow:hidden; clip:rect(0 0 0 0);
  white-space:nowrap; }
.proche{ margin:.7em 0 0; font-size:clamp(1rem, 1.4cqi, 1.1875rem); line-height:1.4;
  font-variant-numeric:tabular-nums; }
.proche b{ font-weight:700; font-stretch:112%; }
.legende{ margin:12px 0 0; max-width:56ch; color:var(--pale); font-size:.8125rem; line-height:1.55; }
.cles{ position:absolute; right:28px; bottom:28px; display:flex; flex-direction:column;
  max-width:min(44%, 34rem);
  align-items:flex-end; gap:10px; font-size:.8125rem; color:var(--pale);
  text-shadow:0 1px 6px rgba(8,14,20,.9); }
.horloge{ margin:0; display:flex; flex-direction:column; align-items:flex-end; gap:2px; }
.horloge b{ color:var(--encre); font-size:1.75rem; font-weight:650; font-stretch:112%;
  font-variant-numeric:tabular-nums; letter-spacing:-0.01em; line-height:1; }
.teintes{ list-style:none; margin:0; padding:0; display:flex; flex-direction:column; gap:4px;
  align-items:flex-end; }
.teintes li{ display:flex; align-items:center; gap:8px; }
.teintes li[hidden]{ display:none; }
.teintes i{ width:10px; height:10px; border-radius:50%; }
.c0{ background:#F08DBB; } .c1{ background:#7DAAE3; } .c2{ background:#DDAA4E; }
.cn{ background:#33475A; box-shadow:inset 0 0 0 1px rgba(242,244,241,.25); }
.actions{ display:flex; gap:8px; flex-wrap:wrap; justify-content:flex-end; }
button{ font:inherit; font-weight:600; color:var(--encre); cursor:pointer;
  background:rgba(14,24,33,.7); border:1px solid rgba(242,244,241,.28);
  border-radius:5px; padding:6px 12px; text-shadow:none; }
button[hidden]{ display:none; }
button:hover{ background:rgba(242,244,241,.16); }
button:disabled{ cursor:progress; opacity:.7; }
button:focus-visible, input:focus-visible{ outline:2px solid #F08DBB; outline-offset:2px; }
.frise{ display:flex; flex-direction:column; gap:2px; width:min(300px, 34cqi); }
.frise[hidden]{ display:none; }
.frise input{ width:100%; margin:0; accent-color:#F08DBB; cursor:pointer; }
.frise-bornes{ display:flex; justify-content:space-between; margin:0; font-size:.75rem; }
.fiche{ position:absolute; top:24px; right:24px; width:min(290px, 36cqi);
  background:rgba(8,14,20,.86); border:1px solid #2E3D49; border-radius:8px;
  padding:14px 16px; backdrop-filter:blur(4px); }
.fiche[hidden]{ display:none; }
.zoom{ position:absolute; top:24px; right:24px; display:flex; flex-direction:column; gap:6px; }
.zoom button{ width:36px; height:36px; padding:0; font-size:1.25rem; line-height:1; }
.ciel.suit .fiche{ right:72px; }
.f-indic{ display:flex; flex-wrap:wrap; gap:3px; font-size:1.5rem; line-height:1; }
.f-indic .volet{ min-width:.72em; }
.f-cie{ margin:10px 0; font-weight:650; font-stretch:112%; font-size:1rem; }
.fiche dl{ display:grid; grid-template-columns:auto 1fr; gap:4px 14px; margin:0;
  font-size:.8125rem; line-height:1.35; }
.fiche dt{ color:var(--pale); }
.fiche dd{ margin:0; font-variant-numeric:tabular-nums; }
.f-note{ margin:10px 0 0; color:var(--pale); font-size:.75rem; line-height:1.45; }
.f-fermer{ margin-top:12px; }
.indice{ margin:0; font-size:.75rem; }
.bulle{ position:absolute; pointer-events:none; transform:translate(14px, -50%);
  background:#0B1218; border:1px solid #2E3D49; border-radius:4px; padding:6px 10px;
  font-size:.8125rem; line-height:1.4; color:var(--pale); white-space:nowrap; }
.bulle.gauche{ transform:translate(calc(-100% - 14px), -50%); }
.bulle b{ display:block; color:var(--encre); font-stretch:112%; font-size:.9375rem; }
.bulle small{ display:block; margin-top:2px; font-size:.75rem; color:#F08DBB; }
@media (max-width: 760px){
  .ciel{ height:clamp(600px, 88svh, 760px); }
  .voile{ background:linear-gradient(180deg, rgba(8,14,20,.35) 0%, rgba(8,14,20,0) 18%,
    rgba(8,14,20,0) 46%, rgba(8,14,20,.9) 64%); }
  .haut{ top:18px; left:18px; max-width:none; }
  .desc, .legende, .teintes, .indice{ display:none; }
  /* Au-dessus des commandes, quelle que soit leur hauteur (mesuree par le script). */
  .bas{ left:18px; right:18px; bottom:calc(var(--cles, 64px) + 30px); max-width:none; }
  .cles{ left:18px; right:18px; bottom:18px; max-width:none; flex-direction:row; align-items:center;
    justify-content:space-between; }
  .horloge{ align-items:flex-start; }
  .horloge b{ font-size:1.25rem; }
  .cles{ flex-wrap:wrap; row-gap:8px; }
  .frise{ order:-1; width:100%; }
  .fiche{ top:auto; right:12px; left:12px; bottom:calc(var(--cles, 64px) + 26px); width:auto;
    padding:12px 14px; }
  .fiche dl{ gap:2px 12px; font-size:.75rem; }
  .f-cie{ margin:6px 0; }
  button{ padding:6px 10px; }
  .f-note{ display:none; }
  .ciel.suit .bas{ visibility:hidden; }
  /* En suivant un avion, la fiche a besoin de la place : seules restent les
     commandes du suivi. */
  .ciel.suit .horloge, .ciel.suit .temps-bouton{ display:none; }
  .zoom{ top:16px; right:16px; }
  .ciel.suit .fiche{ right:12px; }
  .actions{ flex:1 1 auto; }
}
"""

JS = r"""
const TEINTES = ['#F08DBB', '#7DAAE3', '#DDAA4E', '#8C98A2'];
const BOUCLE = 18;        // secondes a l'ecran avant de revenir au releve
const TRAINE = 1.4;       // longueur de la trainee, en secondes d'ecran
const RELIEF = 0.06;      // 45 000 ft au-dessus du sol = 6 % du rayon (exagere ~30 fois)
const ZOOM_SUIVI = 1.7;   // grossissement quand le globe suit un avion
const ZOOM_MIN = 0.7, ZOOM_MAX = 8;
// Un avion de ECHELLE metres d'envergure fait un rayon de globe de large :
// au zoom 1, un A320 (36 m) fait 4 a 5 pixels, un A380 (80 m) le double.
const ECHELLE = 2400;
// Sous cette taille a l'ecran (pixels), un avion reste un point a sa taille :
// sa silhouette ne se lirait pas, et en dessiner des milliers coute cher.
const SILHOUETTE_MIN = 5;
// Au plus BUDGET silhouettes par image (6 microsecondes chacune) : au-dela,
// seuls les plus grands avions en ont une, les autres restent des points.
const BUDGET = 2000;
const histogramme = new Uint32Array(1024);
// La silhouette d'un avion vu de dessus, nez vers +u, envergure 1, longueur 1
// (un avion de ligne est a peu pres aussi long que large). Demi-contour du
// nez a la queue ; l'autre moitie est son miroir.
const DEMI = [
  [0.50, 0.00], [0.42, 0.045], [0.12, 0.05], [-0.10, 0.50], [-0.19, 0.50],
  [-0.06, 0.05], [-0.34, 0.04], [-0.44, 0.19], [-0.50, 0.19], [-0.47, 0.0],
];
const FORME = DEMI.concat(DEMI.slice(1, -1).reverse().map(([u, v]) => [u, -v]));

// Les vignettes : pour chaque teinte, la silhouette d'avion et le disque
// d'helicoptere a quatre tailles (8 a 64 pixels). On recopie la plus petite
// qui soit au moins aussi grande que l'avion a l'ecran : une image reduite
// de plus de moitie scintillerait.
const TAILLES = [8, 16, 32, 64];
// Toutes les vignettes dans une seule image (un atlas) : recopier depuis une
// seule source evite au navigateur de changer de texture d'un avion a l'autre.
let vignettes = null;
function preparerVignettes() {
  if (vignettes) return vignettes;
  const pas = TAILLES[TAILLES.length - 1] + 2;
  const atlas = document.createElement('canvas');
  atlas.width = pas * TAILLES.length * 2;
  atlas.height = pas * TEINTES.length;
  const c = atlas.getContext('2d');
  vignettes = TEINTES.map((teinte, ligne) => {
    const jeu = { avion: [], rotor: [] };
    [false, true].forEach((rotor, sorte) => TAILLES.forEach((taille, rang) => {
      const cote = taille + 2;
      const x0 = (sorte * TAILLES.length + rang) * pas, y0 = ligne * pas;
      c.save();
      c.translate(x0 + cote / 2, y0 + cote / 2);
      c.fillStyle = teinte;
      c.beginPath();
      if (rotor) {
        c.globalAlpha = 0.45;
        c.arc(0, 0, taille / 2, 0, 2 * Math.PI);
        c.fill();
        c.globalAlpha = 1;
        c.beginPath();
        c.arc(0, 0, taille / 7, 0, 2 * Math.PI);
      } else {
        FORME.forEach(([u, v], k) => (k ? c.lineTo(u * taille, v * taille) : c.moveTo(u * taille, v * taille)));
        c.closePath();
      }
      c.fill();
      c.restore();
      (rotor ? jeu.rotor : jeu.avion).push({ atlas, x0, y0, taille, cote });
    }));
    return jeu;
  });
  return vignettes;
}
function choisirVignette(jeu, rotor, taille) {
  const liste = rotor ? jeu.rotor : jeu.avion;
  for (const v of liste) if (v.taille >= taille * 0.9) return v;
  return liste[liste.length - 1];
}
const HEURES_PAR_S = 0.8; // vitesse du timelapse : 24 heures en 30 secondes
const RAD = Math.PI / 180;
const RAYON_KM = 500;
const RHO = RAYON_KM / 6371;

// Villes reperes, par fuseau horaire IANA : [nom, latitude, longitude].
// Le fuseau dit la region du visiteur sans lui demander sa position ; la
// table est fixe, rien ne part sur le reseau.
const VILLES = {
  'Europe/Paris': ['Paris', 48.86, 2.35], 'Europe/Brussels': ['Bruxelles', 50.85, 4.35],
  'Europe/Luxembourg': ['Luxembourg', 49.61, 6.13], 'Europe/Zurich': ['Zurich', 47.37, 8.54],
  'Europe/Monaco': ['Monaco', 43.74, 7.42], 'Europe/London': ['Londres', 51.51, -0.13],
  'Europe/Dublin': ['Dublin', 53.35, -6.26], 'Europe/Lisbon': ['Lisbonne', 38.72, -9.14],
  'Europe/Madrid': ['Madrid', 40.42, -3.7], 'Europe/Rome': ['Rome', 41.9, 12.5],
  'Europe/Berlin': ['Berlin', 52.52, 13.4], 'Europe/Amsterdam': ['Amsterdam', 52.37, 4.9],
  'Europe/Vienna': ['Vienne', 48.21, 16.37], 'Europe/Prague': ['Prague', 50.08, 14.44],
  'Europe/Warsaw': ['Varsovie', 52.23, 21.01], 'Europe/Budapest': ['Budapest', 47.5, 19.04],
  'Europe/Copenhagen': ['Copenhague', 55.68, 12.57], 'Europe/Stockholm': ['Stockholm', 59.33, 18.07],
  'Europe/Oslo': ['Oslo', 59.91, 10.75], 'Europe/Helsinki': ['Helsinki', 60.17, 24.94],
  'Europe/Athens': ['Athènes', 37.98, 23.73], 'Europe/Bucharest': ['Bucarest', 44.43, 26.1],
  'Europe/Istanbul': ['Istanbul', 41.01, 28.98], 'Europe/Kyiv': ['Kyiv', 50.45, 30.52],
  'Europe/Kiev': ['Kyiv', 50.45, 30.52], 'Europe/Moscow': ['Moscou', 55.76, 37.62],
  'Africa/Casablanca': ['Casablanca', 33.57, -7.59], 'Africa/Algiers': ['Alger', 36.75, 3.06],
  'Africa/Tunis': ['Tunis', 36.81, 10.18], 'Africa/Dakar': ['Dakar', 14.72, -17.47],
  'Africa/Abidjan': ['Abidjan', 5.36, -4.01], 'Africa/Lagos': ['Lagos', 6.52, 3.38],
  'Africa/Cairo': ['Le Caire', 30.04, 31.24], 'Africa/Nairobi': ['Nairobi', -1.29, 36.82],
  'Africa/Johannesburg': ['Johannesburg', -26.2, 28.05], 'Asia/Dubai': ['Dubaï', 25.2, 55.27],
  'Asia/Riyadh': ['Riyad', 24.71, 46.68], 'Asia/Kolkata': ['New Delhi', 28.61, 77.21],
  'Asia/Singapore': ['Singapour', 1.35, 103.82], 'Asia/Hong_Kong': ['Hong Kong', 22.32, 114.17],
  'Asia/Shanghai': ['Shanghai', 31.23, 121.47], 'Asia/Seoul': ['Séoul', 37.57, 126.98],
  'Asia/Tokyo': ['Tokyo', 35.68, 139.69], 'Australia/Sydney': ['Sydney', -33.87, 151.21],
  'Pacific/Auckland': ['Auckland', -36.85, 174.76], 'America/New_York': ['New York', 40.71, -74.01],
  'America/Toronto': ['Toronto', 43.65, -79.38], 'America/Montreal': ['Montréal', 45.5, -73.57],
  'America/Chicago': ['Chicago', 41.88, -87.63], 'America/Denver': ['Denver', 39.74, -104.99],
  'America/Los_Angeles': ['Los Angeles', 34.05, -118.24], 'America/Vancouver': ['Vancouver', 49.28, -123.12],
  'America/Mexico_City': ['Mexico', 19.43, -99.13], 'America/Sao_Paulo': ['São Paulo', -23.55, -46.63],
  'America/Argentina/Buenos_Aires': ['Buenos Aires', -34.6, -58.38],
  'America/Martinique': ['Fort-de-France', 14.62, -61.06], 'America/Guadeloupe': ['Pointe-à-Pitre', 16.24, -61.53],
  'America/Cayenne': ['Cayenne', 4.92, -52.31], 'Indian/Reunion': ['Saint-Denis', -20.88, 55.45],
  'Pacific/Tahiti': ['Papeete', -17.54, -149.57], 'Pacific/Noumea': ['Nouméa', -22.28, 166.46],
};

// Garde d'un rendu a l'autre. Streamlit rappelle le composant a chaque
// rejeu de la page (un clic sur un avion en provoque un) : l'entree ne se
// joue qu'une fois par visite, et le globe, l'heure rejouee, l'avion suivi
// et le mode restent ou le visiteur les a laisses.
const memoire = {
  intro: false, vue: null, t: 0, enPause: null, zoom: 1, zoomVoulu: 1,
  suivi: null, camera: false, mode: 'releve', pos: 0, lecture: true,
};
let terres = null, terresPretes = null;

function formater(n) {
  return String(Math.max(0, n)).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0');
}

function normer(lon) {
  return ((((lon + 180) % 360) + 360) % 360) - 180;
}

function borner(lat) {
  return Math.max(-70, Math.min(70, lat));
}

function ecart(de, vers) {
  return ((((vers - de + 180) % 360) + 360) % 360) - 180;
}

function vecteur(lat, lon) {
  const p = lat * RAD, l = lon * RAD;
  return [Math.cos(p) * Math.cos(l), Math.cos(p) * Math.sin(l), Math.sin(p)];
}

// Les terres en trame de points : dessinees une fois sur un canevas cache
// en projection equirectangulaire, puis relevees a pas regulier sur la
// sphere (plus espaces en longitude pres des poles, une rangee sur deux en
// quinconce). On garde un vecteur unitaire par point.
//
// Les cotes, en plus : chaque anneau du fichier en vecteurs unitaires, un
// triplet NaN entre deux anneaux. Une trame seule ne dessinait pas assez
// nettement le bord des continents.
function echantillonner(geo) {
  if (!geo) return null;
  const L = 1440, Hc = 720;
  const cache = document.createElement('canvas');
  cache.width = L; cache.height = Hc;
  const g = cache.getContext('2d', { willReadFrequently: true });
  g.fillStyle = '#fff';
  g.beginPath();
  for (const f of geo.features || []) {
    const forme = f.geometry;
    if (!forme) continue;
    const polys = forme.type === 'Polygon' ? [forme.coordinates]
      : forme.type === 'MultiPolygon' ? forme.coordinates : [];
    for (const p of polys) for (const anneau of p) {
      let avant = null;
      anneau.forEach(([lo, la], j) => {
        const x = ((lo + 180) / 360) * L, y = ((90 - la) / 180) * Hc;
        if (j === 0 || (avant !== null && Math.abs(x - avant) > L / 2)) g.moveTo(x, y);
        else g.lineTo(x, y);
        avant = x;
      });
      g.closePath();
    }
  }
  g.fill('evenodd');
  const cotes = [];
  for (const f of geo.features || []) {
    const forme = f.geometry;
    if (!forme) continue;
    const polys = forme.type === 'Polygon' ? [forme.coordinates]
      : forme.type === 'MultiPolygon' ? forme.coordinates : [];
    for (const p of polys) for (const anneau of p) {
      for (const [lo, la] of anneau) cotes.push(...vecteur(la, lo));
      cotes.push(NaN, NaN, NaN);
    }
  }
  const pix = g.getImageData(0, 0, L, Hc).data;
  const pts = [];
  const PAS = 0.8;
  let rang = 0;
  for (let la = -80; la <= 84; la += PAS, rang++) {
    const c = Math.cos(la * RAD);
    const pasLon = PAS / Math.max(c, 0.1);
    for (let lo = -180 + (rang % 2) * pasLon / 2; lo < 180; lo += pasLon) {
      const x = Math.min(L - 1, Math.floor(((lo + 180) / 360) * L));
      const y = Math.min(Hc - 1, Math.floor(((90 - la) / 180) * Hc));
      if (pix[(y * L + x) * 4 + 3] > 127) pts.push(...vecteur(la, lo));
    }
  }
  return { points: Float32Array.from(pts), cotes: Float32Array.from(cotes) };
}

function chargerTerres() {
  if (!terres) {
    terres = fetch('app/static/carte/terres.geojson')
      .then((r) => (r.ok ? r.json() : null))
      .then(echantillonner)
      .then((p) => { terresPretes = p; return p; })
      .catch(() => null);
  }
  return terres;
}

// Direction du soleil a l'instant t (secondes Unix), dans le repere de la
// Terre : formules de l'almanach astronomique, a un dixieme de degre pres.
function soleil(t) {
  const d = (t - 946728000) / 86400;
  const g = (357.529 + 0.98560028 * d) * RAD;
  const q = 280.459 + 0.98564736 * d;
  const L = (q + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * RAD;
  const e = (23.439 - 0.00000036 * d) * RAD;
  const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L));
  const dec = Math.asin(Math.sin(e) * Math.sin(L));
  const gmst = ((((18.697374558 + 24.06570982441908 * d) % 24) + 24) % 24) * 15 * RAD;
  const lon = ra - gmst;
  return [Math.cos(dec) * Math.cos(lon), Math.cos(dec) * Math.sin(lon), Math.sin(dec)];
}

function repere() {
  let zone = '';
  try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (e) { zone = ''; }
  const v = Object.prototype.hasOwnProperty.call(VILLES, zone) ? VILLES[zone] : null;
  if (v) return { nom: v[0], lat: v[1], lon: v[2] };
  // Fuseau absent de la table : sa longitude d'apres le decalage horaire.
  return { nom: null, lat: 30, lon: normer(-new Date().getTimezoneOffset() / 4) };
}

// Repere de la vue : est, nord et axe de visee, pour un centre (lon, lat).
function base(lon, lat) {
  const l = lon * RAD, p = lat * RAD;
  const sl = Math.sin(l), cl = Math.cos(l), sp = Math.sin(p), cp = Math.cos(p);
  return [-sl, cl, 0, -sp * cl, -sp * sl, cp, cp * cl, cp * sl, sp];
}


function heure(t) {
  const d = new Date(t * 1000);
  return String(d.getUTCHours()).padStart(2, '0') + ':' + String(d.getUTCMinutes()).padStart(2, '0');
}

const MOIS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.'];
function jour(t) {
  const d = new Date(t * 1000);
  return d.getUTCDate() + ' ' + MOIS[d.getUTCMonth()];
}

// Les colonnes du timelapse arrivent en base64 : des entiers de 16 bits,
// petit-boutistes, quatre fois plus legers que du JSON.
function decoder(b64, Type) {
  const brut = atob(b64 || '');
  const octets = new Uint8Array(brut.length);
  for (let i = 0; i < brut.length; i++) octets[i] = brut.charCodeAt(i);
  return new Type(octets.buffer, 0, Math.floor(octets.length / Type.BYTES_PER_ELEMENT));
}

function hauteur(altFt) {
  return altFt > 0 ? 1 + RELIEF * Math.min(altFt, 45000) / 45000 : 1;
}

// Streamlit rappelle le composant a chaque nouvelle donnee SANS appeler le
// nettoyage de l'appel precedent (il ne nettoie qu'au demontage) : chaque
// rejeu laissait tourner une boucle de dessin de plus sur le meme canevas.
// On arrete donc soi-meme l'instance precedente du meme emplacement.
const instances = new WeakMap();

export default function (component) {
  const { data, parentElement, setStateValue } = component;
  const precedente = instances.get(parentElement);
  if (precedente) precedente();
  const racine = parentElement.querySelector('.ciel');
  if (!racine || !data || !data.lon) return;
  const calme = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const $ = (s) => racine.querySelector(s);
  const toile = $('canvas.globe');
  const ctx = toile.getContext('2d');
  const bulle = $('.bulle');
  const bouton = $('.pause');
  const recentrer = $('.recentrer');
  const boutonTemps = $('.temps-bouton');
  const proche = $('.proche');
  const horloge = $('.horloge');
  const aiguilles = horloge.querySelector('b');
  const frise = $('.frise');
  const curseur = frise.querySelector('input');
  const [borneDebut, borneFin] = frise.querySelectorAll('.frise-bornes span');
  const suite = $('.suite');
  const fiche = $('.fiche');
  const acceleration = data.acceleration || 600;
  const ici = repere();
  let actif = true;
  let sale = true;
  const minuteurs = [];
  const ids = data.id || [];

  // -- Les volets du titre ---------------------------------------------------
  // Ils claquent jusqu'au bon chiffre ; dans le timelapse, a chaque heure.
  // Un jeton par volet : un claquement plus recent fait taire l'ancien.
  const volets = $('.volets');
  const poserVolets = (n, entree) => {
    const texte = formater(n);
    if (volets.dataset.n === texte) return;
    volets.dataset.n = texte;
    const signes = [...texte];
    const presents = [...volets.children];
    const memeForme = presents.length === signes.length &&
      presents.every((el, j) => el.classList.contains('sep') === (signes[j] === ' '));
    if (!memeForme) {
      volets.replaceChildren();
      for (const c of signes) {
        const el = document.createElement(c === ' ' ? 'i' : 'span');
        el.className = c === ' ' ? 'sep' : 'volet';
        volets.appendChild(el);
      }
    }
    let rang = 0;
    [...volets.children].forEach((v, j) => {
      if (v.classList.contains('sep')) return;
      const c = signes[j];
      if (v.dataset.c === c) return;
      v.dataset.c = c;
      const jeton = {};
      v.jeton = jeton;
      // entree : true pour l'arrivee (lente), false pour un changement (vif),
      // absent pour poser sans claquer.
      if (calme || entree === undefined) { v.textContent = c; return; }
      const fin = performance.now() + (entree === true ? 900 + rang * 130 : 140 + rang * 50);
      rang += 1;
      const claquer = () => {
        if (v.jeton !== jeton) return;
        const fini = performance.now() >= fin;
        v.textContent = fini ? c : String(Math.floor(Math.random() * 10));
        v.classList.remove('claque');
        void v.offsetWidth;
        v.classList.add('claque');
        if (!fini) minuteurs.push(setTimeout(claquer, 60));
      };
      minuteurs.push(setTimeout(claquer, 40));
    });
  };
  racine.querySelector('.lu').textContent = formater(data.n) + ' avions en vol au dernier relevé';

  // -- Les avions du releve -------------------------------------------------
  const N = data.lon.length;
  const lon0 = Float32Array.from(data.lon);
  const lat0 = Float32Array.from(data.lat);
  const lon = Float32Array.from(lon0);
  const lat = Float32Array.from(lat0);
  const vLat = new Float32Array(N);
  const vLon = new Float32Array(N);
  const capN = new Float32Array(N), capE = new Float32Array(N);
  const env = Int16Array.from(data.env || []);
  const haut = new Float32Array(N);
  const sx = new Float32Array(N), sy = new Float32Array(N);
  const tx = new Float32Array(N), ty = new Float32Array(N);
  const vu = new Uint8Array(N);
  const listes = [[], [], [], []];
  const parSeconde = acceleration / 3600;
  for (let i = 0; i < N; i++) {
    const cap = data.cap[i] * RAD;
    const deg = (data.vit[i] / 60) * parSeconde; // degres de grand cercle par seconde
    vLat[i] = deg * Math.cos(cap);
    capN[i] = Math.cos(cap); capE[i] = Math.sin(cap);
    vLon[i] = deg * Math.sin(cap);
    const a = data.alt[i];
    haut[i] = hauteur(a);
    listes[a < 0 ? 3 : a < 10000 ? 2 : a < 28000 ? 1 : 0].push(i);
  }
  const groupes = listes.map((l) => Int32Array.from(l));
  preparerVignettes();
  const classeDe = new Uint8Array(N);
  listes.forEach((l, g) => { for (const i of l) classeDe[i] = g; });
  const classe = (altFt) => (altFt < 0 ? 3 : altFt < 10000 ? 2 : altFt < 28000 ? 1 : 0);

  // -- La ville repere : son cercle de 500 km et les avions dedans ---------
  let anneau = null, centre = null, proches = 0;
  if (ici.nom) {
    centre = vecteur(ici.lat, ici.lon);
    const l = ici.lon * RAD, p = ici.lat * RAD;
    const est = [-Math.sin(l), Math.cos(l), 0];
    const nord = [-Math.sin(p) * Math.cos(l), -Math.sin(p) * Math.sin(l), Math.cos(p)];
    const K = 72;
    anneau = new Float32Array((K + 1) * 3);
    for (let k = 0; k <= K; k++) {
      const a = (k / K) * 2 * Math.PI;
      for (let j = 0; j < 3; j++) {
        anneau[k * 3 + j] = centre[j] * Math.cos(RHO) +
          (est[j] * Math.cos(a) + nord[j] * Math.sin(a)) * Math.sin(RHO);
      }
    }
    const seuil = Math.cos(RHO);
    for (let i = 0; i < N; i++) {
      const v = vecteur(lat0[i], lon0[i]);
      if (v[0] * centre[0] + v[1] * centre[1] + v[2] * centre[2] > seuil) proches += 1;
    }
  }
  const nombreProche = document.createElement('b');
  const majProche = (n) => { nombreProche.textContent = formater(n); };
  if (ici.nom) {
    majProche(proches);
    proche.replaceChildren(
      document.createTextNode('Dont '), nombreProche,
      document.createTextNode(' à moins de ' + RAYON_KM + ' km de ' + ici.nom + '.'));
  }

  // -- Le timelapse : les releves horaires des dernieres 24 heures ---------
  // Un avion sur six, le meme d'une heure a l'autre (tire au sort sur son
  // identifiant). Pour chaque heure, on relie chaque avion a sa position de
  // l'heure suivante ; ceux qui atterrissent s'effacent, ceux qui decollent
  // apparaissent.
  let temps = null;
  if (data.temps && data.temps.heures && data.temps.heures.length > 1) {
    const d = data.temps;
    const K = d.heures.length;
    temps = {
      heures: d.heures, n: d.n, debuts: d.debuts, K,
      id: decoder(d.id, Uint16Array), lon: decoder(d.lon, Int16Array),
      lat: decoder(d.lat, Int16Array), alt: decoder(d.alt, Uint16Array),
      suivant: [], nouveau: [],
    };
    for (let k = 0; k < K - 1; k++) {
      const a0 = d.debuts[k], a1 = d.debuts[k + 1], a2 = d.debuts[k + 2];
      const carte = new Map();
      for (let b = a1; b < a2; b++) carte.set(temps.id[b], b);
      const suivant = new Int32Array(a1 - a0).fill(-1);
      const repris = new Uint8Array(a2 - a1);
      for (let a = a0; a < a1; a++) {
        const b = carte.get(temps.id[a]);
        if (b !== undefined) { suivant[a - a0] = b; repris[b - a1] = 1; }
      }
      temps.suivant.push(suivant);
      temps.nouveau.push(repris);
    }
  }

  // -- Etat restaure --------------------------------------------------------
  let mode = memoire.mode;
  if (mode === 'attente' && temps) { mode = 'temps'; memoire.pos = 0; memoire.lecture = !calme; }
  if (mode === 'temps' && !temps) mode = 'releve';
  // Moins de deux releves horaires : le timelapse n'a rien a montrer.
  if (mode === 'attente' && data.temps && !temps) mode = 'releve';
  let pos = Math.min(memoire.pos || 0, temps ? temps.K - 1 : 0);
  let lecture = memoire.lecture && !calme;
  let enPause = memoire.enPause === null ? calme : memoire.enPause;
  let choisi = memoire.suivi ? ids.indexOf(memoire.suivi) : -1;
  if (choisi < 0) { memoire.suivi = null; memoire.camera = false; }

  // -- Cadrage --------------------------------------------------------------
  const vise = { lon: ici.lon, lat: borner(Math.max(-35, Math.min(42, ici.lat - 8))) };
  const vue = memoire.vue || { lon: vise.lon, lat: vise.lat };
  memoire.vue = vue;
  let W = 0, H = 0, dpr = 1, cx = 0, cy = 0, R = 1, zoom = memoire.zoom || 1;
  // En suivant un avion, le globe glisse a gauche pour laisser la fiche a
  // droite : `glissement` va de 0 (repos) a 1 (suivi).
  let cxRepos = 0, cxSuivi = 0, glissement = memoire.glissement || 0;
  const cadrer = () => {
    const r = racine.getBoundingClientRect();
    W = r.width; H = r.height;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    toile.width = Math.round(W * dpr); toile.height = Math.round(H * dpr);
    if (W >= 760) {
      cxRepos = W * 0.66; cxSuivi = W * 0.36; cy = H * 0.5; R = Math.min(H * 0.43, W * 0.3);
    } else { cxRepos = cxSuivi = W / 2; cy = H * 0.31; R = Math.min(W * 0.44, H * 0.26); }
    cx = cxRepos + (cxSuivi - cxRepos) * glissement;
    sale = true;
  };

  // L'entree, une fois par visite : le globe arrive du cote nuit, grossit,
  // et se pose au-dessus de la ville du visiteur pendant que les volets
  // claquent et que le compte des avions proches monte.
  let trajet = null;
  if (!memoire.intro && !calme) {
    trajet = { de: { lon: normer(vise.lon + 150), lat: 14, zoom: 0.55 },
      vers: { lon: vise.lon, lat: vise.lat, zoom: 1 }, debut: null, duree: 2800, entree: true };
    vue.lon = trajet.de.lon; vue.lat = trajet.de.lat; zoom = trajet.de.zoom;
    majProche(0);
  }
  const premiere = !memoire.intro;
  memoire.intro = true;
  if (!volets.dataset.n) poserVolets(data.n, premiere);

  let points = terresPretes ? terresPretes.points : null;
  let cotes = terresPretes ? terresPretes.cotes : null;
  chargerTerres().then((p) => {
    if (actif && p) { points = p.points; cotes = p.cotes; sale = true; }
  });

  // -- Projection -----------------------------------------------------------
  // Un point a l'altitude rho (1 = le sol) est cache s'il est derriere le
  // globe ET dans son disque : au-dessus du bord, il se voit encore. C'est
  // ce qui fait deborder les avions hauts autour du globe.
  const ecran = [0, 0];
  const projeter = (la, lo, rho, b, r) => {
    const p = la * RAD, l = lo * RAD, cp = Math.cos(p);
    const X = cp * Math.cos(l), Y = cp * Math.sin(l), Z = Math.sin(p);
    const x = (X * b[0] + Y * b[1] + Z * b[2]) * rho;
    const y = (X * b[3] + Y * b[4] + Z * b[5]) * rho;
    if (X * b[6] + Y * b[7] + Z * b[8] < 0 && x * x + y * y < 1) return false;
    ecran[0] = cx + x * r; ecran[1] = cy - y * r;
    return true;
  };

  // -- La nuit --------------------------------------------------------------
  // La ou le soleil est sous l'horizon, assombrie en trois voiles (soleil a
  // 0, 6 et 12 degres sous l'horizon), pour un terminateur doux plutot
  // qu'un trait. Chaque voile est la partie visible de son cercle, refermee
  // par le bord du globe.
  const K_OMBRE = 160;
  const ox = new Float32Array(K_OMBRE), oy = new Float32Array(K_OMBRE), oz = new Float32Array(K_OMBRE);
  const ombrer = (b, s, r) => {
    let u = Math.abs(s[2]) < 0.9 ? [-s[1], s[0], 0] : [0, -s[2], s[1]];
    const nu = Math.hypot(u[0], u[1], u[2]);
    u = [u[0] / nu, u[1] / nu, u[2] / nu];
    const w = [s[1] * u[2] - s[2] * u[1], s[2] * u[0] - s[0] * u[2], s[0] * u[1] - s[1] * u[0]];
    const lx = s[0] * b[0] + s[1] * b[1] + s[2] * b[2];
    const ly = s[0] * b[3] + s[1] * b[4] + s[2] * b[5];
    const sz = s[0] * b[6] + s[1] * b[7] + s[2] * b[8];
    const versNuit = Math.atan2(ly, -lx);
    for (const [h, alpha, trait] of [[0, 0.26, true], [6, 0.22, false], [12, 0.24, false]]) {
      const sh = Math.sin(h * RAD), ch = Math.cos(h * RAD);
      for (let k = 0; k < K_OMBRE; k++) {
        const a = (k / K_OMBRE) * 2 * Math.PI, ca = Math.cos(a), sa = Math.sin(a);
        const P0 = -s[0] * sh + (u[0] * ca + w[0] * sa) * ch;
        const P1 = -s[1] * sh + (u[1] * ca + w[1] * sa) * ch;
        const P2 = -s[2] * sh + (u[2] * ca + w[2] * sa) * ch;
        ox[k] = cx + (P0 * b[0] + P1 * b[1] + P2 * b[2]) * r;
        oy[k] = cy - (P0 * b[3] + P1 * b[4] + P2 * b[5]) * r;
        oz[k] = P0 * b[6] + P1 * b[7] + P2 * b[8];
      }
      ctx.fillStyle = 'rgba(3,8,13,' + alpha + ')';
      let debut = -1;
      for (let k = 0; k < K_OMBRE; k++) {
        if (oz[k] > 0 && oz[(k + K_OMBRE - 1) % K_OMBRE] <= 0) { debut = k; break; }
      }
      if (debut < 0) {
        // Aucun bord visible : le disque est tout entier dedans, ou dehors.
        if (sz < -sh) { ctx.beginPath(); ctx.arc(cx, cy, r, 0, 2 * Math.PI); ctx.fill(); }
        continue;
      }
      let k = debut, fin = debut, n = 0;
      const course = new Path2D();
      course.moveTo(ox[k], oy[k]);
      while (oz[k] > 0 && n < K_OMBRE) { course.lineTo(ox[k], oy[k]); fin = k; k = (k + 1) % K_OMBRE; n++; }
      const t1 = Math.atan2(oy[debut] - cy, ox[debut] - cx);
      const t2 = Math.atan2(oy[fin] - cy, ox[fin] - cx);
      const tour = 2 * Math.PI;
      const milieuHoraire = t2 + ((((t1 - t2) % tour) + tour) % tour) / 2;
      const milieuInverse = t2 - ((((t2 - t1) % tour) + tour) % tour) / 2;
      const horaire = Math.cos(milieuHoraire - versNuit) >= Math.cos(milieuInverse - versNuit);
      const voile = new Path2D(course);
      voile.arc(cx, cy, r, t2, t1, !horaire);
      voile.closePath();
      ctx.fill(voile);
      if (trait) {
        ctx.strokeStyle = 'rgba(221,170,78,0.35)';
        ctx.lineWidth = 1.2;
        ctx.stroke(course);
      }
    }
  };

  // -- Le fond : atmosphere, ocean, cotes, nuit, terres ---------------------
  const fond = (b, s, r) => {
    const halo = ctx.createRadialGradient(cx, cy, r * 0.96, cx, cy, r * 1.32);
    halo.addColorStop(0, 'rgba(125,170,227,0.20)');
    halo.addColorStop(1, 'rgba(125,170,227,0)');
    ctx.fillStyle = halo;
    ctx.beginPath(); ctx.arc(cx, cy, r * 1.32, 0, 2 * Math.PI); ctx.fill();
    let lx = 0, ly = 0;
    if (s) {
      lx = s[0] * b[0] + s[1] * b[1] + s[2] * b[2];
      ly = s[0] * b[3] + s[1] * b[4] + s[2] * b[5];
    }
    const mer = ctx.createRadialGradient(cx + lx * r * 0.6, cy - ly * r * 0.6, r * 0.05, cx, cy, r);
    mer.addColorStop(0, '#2A4A62');
    mer.addColorStop(1, '#0A141C');
    ctx.fillStyle = mer;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, 2 * Math.PI); ctx.fill();
    // Les cotes passent SOUS le voile de nuit : elles s'y estompent.
    if (cotes) {
      ctx.beginPath();
      let ouvert = false;
      for (let i = 0; i < cotes.length; i += 3) {
        const X = cotes[i], Y = cotes[i + 1], Z = cotes[i + 2];
        if (X !== X || X * b[6] + Y * b[7] + Z * b[8] <= 0) { ouvert = false; continue; }
        const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
        const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
        if (ouvert) ctx.lineTo(x, y); else { ctx.moveTo(x, y); ouvert = true; }
      }
      ctx.strokeStyle = 'rgba(226,233,237,0.55)';
      ctx.lineWidth = 1;
      ctx.stroke();
    }
    if (s) ombrer(b, s, r);
    if (points) {
      const jourP = new Path2D(), aube = new Path2D(), nuit = new Path2D();
      const d = Math.max(1.2, r / 250), h = d / 2;
      for (let i = 0; i < points.length; i += 3) {
        const X = points[i], Y = points[i + 1], Z = points[i + 2];
        if (X * b[6] + Y * b[7] + Z * b[8] <= 0.02) continue;
        const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
        const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
        const l = s ? X * s[0] + Y * s[1] + Z * s[2] : 1;
        (l > 0.03 ? jourP : l > -0.06 ? aube : nuit).rect(x - h, y - h, d, d);
      }
      ctx.fillStyle = 'rgba(222,230,234,0.85)'; ctx.fill(jourP);
      ctx.fillStyle = 'rgba(232,182,92,0.6)'; ctx.fill(aube);
      ctx.fillStyle = 'rgba(150,172,192,0.55)'; ctx.fill(nuit);
    }
    ctx.strokeStyle = 'rgba(242,244,241,0.12)';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, 2 * Math.PI); ctx.stroke();
  };

  // -- Les avions du releve, a leur altitude --------------------------------
  const rendreReleve = (b, r) => {
    const per = TRAINE * RAD;
    for (let i = 0; i < N; i++) {
      const p = lat[i] * RAD, l = lon[i] * RAD;
      const sp = Math.sin(p), cp = Math.cos(p), sl = Math.sin(l), cl = Math.cos(l);
      const X = cp * cl, Y = cp * sl, Z = sp;
      const rho = haut[i];
      const ux = (X * b[0] + Y * b[1] + Z * b[2]) * rho;
      const uy = (X * b[3] + Y * b[4] + Z * b[5]) * rho;
      if (X * b[6] + Y * b[7] + Z * b[8] < 0 && ux * ux + uy * uy < 1) { vu[i] = 0; continue; }
      vu[i] = 1;
      sx[i] = cx + ux * r;
      sy[i] = cy - uy * r;
      const dE = vLon[i] * per, dN = vLat[i] * per;
      const TX = X + sl * dE + sp * cl * dN;
      const TY = Y - cl * dE + sp * sl * dN;
      const TZ = Z - cp * dN;
      tx[i] = cx + (TX * b[0] + TY * b[1] + TZ * b[2]) * rho * r;
      ty[i] = cy - (TX * b[3] + TY * b[4] + TZ * b[5]) * rho * r;
    }
    ctx.lineCap = 'round';
    ctx.lineWidth = 1;
    ctx.globalAlpha = 0.45;
    for (let g = 3; g >= 0; g--) {
      ctx.strokeStyle = TEINTES[g];
      ctx.beginPath();
      for (const i of groupes[g]) {
        if (vu[i]) { ctx.moveTo(tx[i], ty[i]); ctx.lineTo(sx[i], sy[i]); }
      }
      ctx.stroke();
    }
    // Chaque avion a sa taille reelle (exageree), oriente selon son cap :
    // une silhouette pour un avion, un disque pour le rotor d'un helicoptere,
    // le point neutre pour un type inconnu ou trop petit pour se lire.
    //
    // Les silhouettes sont des VIGNETTES dessinees une fois (voir vignettes),
    // recopiees tournees : remplir des milliers de petits polygones lisses
    // coutait 100 ms par image au navigateur, recopier une image presque rien.
    ctx.globalAlpha = 0.95;
    const tete = Math.max(1.4, r / 260);
    const parDm = r / ECHELLE / 10;
    const M = 40;
    // Premier passage : qui merite une silhouette ? Au-dela d'un budget, ce
    // sont les plus grands avions a l'ecran ; les autres restent des points.
    const candidats = [], petits = [];
    histogramme.fill(0);
    for (let i = 0; i < N; i++) {
      if (!vu[i]) continue;
      const x = sx[i], y = sy[i];
      if (x < -M || x > W + M || y < -M || y > H + M) continue;
      const e = env[i];
      const ae = e < 0 ? -e : e;
      if (e === 0 || ae * parDm < SILHOUETTE_MIN) { petits.push(i); continue; }
      candidats.push(i);
      histogramme[Math.min(ae, 1023)] += 1;
    }
    // Seuil strict : les ex aequo (tous les A320 et 737 ont presque la meme
    // envergure) passent ensemble, ou restent ensemble des points.
    let seuil = 0;
    if (candidats.length > BUDGET) {
      let cumul = 0;
      for (seuil = 1023; seuil > 0; seuil--) {
        if (cumul + histogramme[seuil] > BUDGET) break;
        cumul += histogramme[seuil];
      }
    }
    const grands = [];
    for (const i of candidats) {
      const e = env[i];
      if ((e < 0 ? -e : e) <= seuil) petits.push(i); else grands.push(i);
    }
    // Les points d'abord, les silhouettes par-dessus.
    for (let g = 3; g >= 0; g--) {
      ctx.fillStyle = TEINTES[g];
      ctx.beginPath();
      for (const i of petits) {
        if (classeDe[i] !== g) continue;
        const e = env[i];
        const c = e === 0 ? tete : Math.max(1.4, Math.abs(e) * parDm * 0.6), m = c / 2;
        ctx.rect(sx[i] - m, sy[i] - m, c, c);
      }
      ctx.fill();
    }
    for (const i of grands) {
      const e = env[i];
      const ae = e < 0 ? -e : e;
      const taille = ae * parDm;
      const x = sx[i], y = sy[i];
      const v = choisirVignette(vignettes[classeDe[i]], e < 0, taille);
      const k = taille / v.taille * dpr;
      if (e < 0) {
        ctx.setTransform(k, 0, 0, k, dpr * x, dpr * y);
      } else {
        // Le cap a l'ecran : de la traine vers l'avion, deja projetee.
        let dx = x - tx[i], dy = y - ty[i];
        let n = Math.sqrt(dx * dx + dy * dy);
        if (n < 1e-3) {
          // Avion immobile (vitesse inconnue) : le cap, projete ici.
          const p = lat[i] * RAD, l = lon[i] * RAD;
          const sp = Math.sin(p), cp = Math.cos(p), sl = Math.sin(l), cl = Math.cos(l);
          const TX = -sl * capE[i] - sp * cl * capN[i];
          const TY = cl * capE[i] - sp * sl * capN[i];
          const TZ = cp * capN[i];
          dx = TX * b[0] + TY * b[1] + TZ * b[2];
          dy = -(TX * b[3] + TY * b[4] + TZ * b[5]);
          n = Math.sqrt(dx * dx + dy * dy) || 1;
        }
        const c = dx / n * k, s2 = dy / n * k;
        ctx.setTransform(c, s2, -s2, c, dpr * x, dpr * y);
      }
      ctx.drawImage(v.atlas, v.x0, v.y0, v.cote, v.cote, -v.cote / 2, -v.cote / 2, v.cote, v.cote);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 1;
  };

  // -- Les avions du timelapse, entre deux relevés horaires -----------------
  const lots = [0, 1, 2].map(() => [[], [], [], []]);
  const rendreTemps = (b, r) => {
    const K = temps.K;
    const p = Math.min(pos, K - 1);
    const k = Math.min(Math.floor(p), K - 2), f = p - k;
    const a0 = temps.debuts[k], a1 = temps.debuts[k + 1], a2 = temps.debuts[k + 2];
    const suivant = temps.suivant[k], repris = temps.nouveau[k];
    const T = temps;
    for (const lot of lots) for (const l of lot) l.length = 0;
    const altDe = (j) => (T.alt[j] === 65535 ? -1 : T.alt[j] * 100);
    for (let a = a0; a < a1; a++) {
      const bb = suivant[a - a0];
      if (bb >= 0) {
        const lo0 = T.lon[a] / 100, la0 = T.lat[a] / 100;
        const dLo = ecart(lo0, T.lon[bb] / 100), dLa = T.lat[bb] / 100 - la0;
        const al0 = altDe(a), al1 = altDe(bb);
        const al = al0 < 0 || al1 < 0 ? Math.max(al0, al1) : al0 + (al1 - al0) * f;
        const rho = hauteur(al);
        if (!projeter(la0 + dLa * f, normer(lo0 + dLo * f), rho, b, r)) continue;
        const x = ecran[0], y = ecran[1];
        const g = classe(al);
        if (projeter(la0 + dLa * (f - 0.1), normer(lo0 + dLo * (f - 0.1)), rho, b, r)) {
          lots[0][g].push(ecran[0], ecran[1], x, y);
        } else lots[0][g].push(x, y, x, y);
      } else {
        const al = altDe(a);
        if (projeter(T.lat[a] / 100, T.lon[a] / 100, hauteur(al), b, r)) lots[1][classe(al)].push(ecran[0], ecran[1]);
      }
    }
    for (let bb = a1; bb < a2; bb++) {
      if (repris[bb - a1]) continue;
      const al = altDe(bb);
      if (projeter(T.lat[bb] / 100, T.lon[bb] / 100, hauteur(al), b, r)) lots[2][classe(al)].push(ecran[0], ecran[1]);
    }
    // Un avion sur six : des points un peu plus gros pour garder la densite.
    const tete = Math.max(2, r / 190), mi = tete / 2;
    ctx.lineCap = 'round';
    ctx.lineWidth = 1.1;
    ctx.globalAlpha = 0.5;
    for (let g = 3; g >= 0; g--) {
      const l = lots[0][g];
      ctx.strokeStyle = TEINTES[g];
      ctx.beginPath();
      for (let j = 0; j < l.length; j += 4) { ctx.moveTo(l[j], l[j + 1]); ctx.lineTo(l[j + 2], l[j + 3]); }
      ctx.stroke();
    }
    [0.95, 0.95 * (1 - f), 0.95 * f].forEach((alpha, lot) => {
      ctx.globalAlpha = alpha;
      const pas = lot === 0 ? 4 : 2, dx = lot === 0 ? 2 : 0;
      for (let g = 3; g >= 0; g--) {
        const l = lots[lot][g];
        ctx.fillStyle = TEINTES[g];
        ctx.beginPath();
        for (let j = 0; j < l.length; j += pas) ctx.rect(l[j + dx] - mi, l[j + dx + 1] - mi, tete, tete);
        ctx.fill();
      }
    });
    ctx.globalAlpha = 1;
  };

  // -- Le cercle de 500 km autour de la ville repere ------------------------
  const rendreAnneau = (b, r) => {
    if (!anneau) return;
    ctx.save();
    ctx.beginPath();
    let ouvert = false;
    for (let k = 0; k < anneau.length; k += 3) {
      const X = anneau[k], Y = anneau[k + 1], Z = anneau[k + 2];
      if (X * b[6] + Y * b[7] + Z * b[8] <= 0) { ouvert = false; continue; }
      const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
      const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
      if (ouvert) ctx.lineTo(x, y); else { ctx.moveTo(x, y); ouvert = true; }
    }
    // Un liseré sombre sous le trait : le cercle reste lisible au milieu des
    // trainees, la ou le trafic est le plus dense.
    ctx.strokeStyle = 'rgba(6,11,16,0.85)';
    ctx.lineWidth = 4;
    ctx.stroke();
    ctx.strokeStyle = '#F2F4F1';
    ctx.lineWidth = 1.5;
    ctx.setLineDash([4, 3]);
    ctx.stroke();
    ctx.setLineDash([]);
    const [X, Y, Z] = centre;
    if (X * b[6] + Y * b[7] + Z * b[8] > 0) {
      const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
      const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
      ctx.fillStyle = '#F2F4F1';
      ctx.beginPath(); ctx.arc(x, y, 3, 0, 2 * Math.PI); ctx.fill();
      ctx.font = '600 13px Archivo, sans-serif';
      ctx.shadowColor = 'rgba(8,14,20,0.95)';
      ctx.shadowBlur = 6;
      ctx.fillText(ici.nom, x + 8, y - 8);
    }
    ctx.restore();
  };

  // -- L'avion suivi : son fil d'altitude, son vol, un anneau ---------------
  const ficheDe = (i) => (i >= 0 && data.fiche && data.fiche.icao === ids[i] ? data.fiche : null);
  const rendreSuivi = (b, r) => {
    const i = choisi;
    const infos = ficheDe(i);
    const piste = infos && infos.piste;
    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    let dernier = null;
    if (piste && piste.lon.length > 1) {
      // Le vol releve, a son altitude : il monte de l'aeroport de depart.
      ctx.strokeStyle = 'rgba(6,11,16,0.8)';
      ctx.lineWidth = 4.5;
      const trace = new Path2D();
      let ouvert = false;
      for (let j = 0; j < piste.lon.length; j++) {
        if (!projeter(piste.lat[j], piste.lon[j], hauteur(piste.alt[j]), b, r)) { ouvert = false; continue; }
        if (ouvert) trace.lineTo(ecran[0], ecran[1]); else { trace.moveTo(ecran[0], ecran[1]); ouvert = true; }
        dernier = [ecran[0], ecran[1]];
      }
      ctx.stroke(trace);
      ctx.strokeStyle = '#F08DBB';
      ctx.lineWidth = 2;
      ctx.stroke(trace);
    }
    if (vu[i]) {
      if (dernier) {
        // Du dernier releve a la position estimee : en pointille.
        ctx.setLineDash([3, 4]);
        ctx.strokeStyle = 'rgba(240,141,187,0.9)';
        ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.moveTo(dernier[0], dernier[1]); ctx.lineTo(sx[i], sy[i]); ctx.stroke();
        ctx.setLineDash([]);
      }
      // Le fil d'altitude : du sol a l'avion.
      if (projeter(lat[i], lon[i], 1, b, r)) {
        ctx.strokeStyle = 'rgba(242,244,241,0.75)';
        ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(ecran[0], ecran[1]); ctx.lineTo(sx[i], sy[i]); ctx.stroke();
        ctx.fillStyle = 'rgba(242,244,241,0.75)';
        ctx.beginPath(); ctx.arc(ecran[0], ecran[1], 2, 0, 2 * Math.PI); ctx.fill();
      }
      ctx.strokeStyle = 'rgba(6,11,16,0.85)';
      ctx.lineWidth = 4;
      const anneauR = Math.max(8, Math.abs(env[i]) * r / ECHELLE / 10 * 0.7);
      ctx.beginPath(); ctx.arc(sx[i], sy[i], anneauR, 0, 2 * Math.PI); ctx.stroke();
      ctx.strokeStyle = '#F2F4F1';
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
    ctx.restore();
  };

  // -- Dessin d'une image ---------------------------------------------------
  let t = 0;
  const instant = () => {
    if (mode === 'temps') {
      const p = Math.min(pos, temps.K - 1);
      const k = Math.min(Math.floor(p), temps.K - 2), f = p - k;
      return temps.heures[k] + (temps.heures[k + 1] - temps.heures[k]) * f;
    }
    return data.t ? data.t + t * acceleration : null;
  };
  const rendre = () => {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const r = R * zoom;
    const b = base(vue.lon, vue.lat);
    const quand = instant();
    const s = quand ? soleil(quand) : null;
    fond(b, s, r);
    if (mode === 'temps') rendreTemps(b, r);
    else rendreReleve(b, r);
    rendreAnneau(b, r);
    if (mode !== 'temps' && choisi >= 0) rendreSuivi(b, r);
  };

  // -- Horloge, frise et titre du timelapse ---------------------------------
  let minuteAffichee = null, heureAffichee = null;
  const majHorloge = () => {
    const quand = instant();
    if (!quand) return;
    const m = Math.floor(quand / 60);
    if (m !== minuteAffichee) {
      minuteAffichee = m;
      aiguilles.textContent = heure(quand) + ' UTC';
    }
    if (mode !== 'temps') return;
    const k = Math.round(Math.min(pos, temps.K - 1));
    if (k !== heureAffichee) {
      heureAffichee = k;
      poserVolets(temps.n[k], false);
      suite.textContent = 'avions en vol le ' + jour(temps.heures[k]) + ' à ' + heure(temps.heures[k]) + ' UTC';
      curseur.setAttribute('aria-valuetext',
        jour(temps.heures[k]) + ', ' + heure(temps.heures[k]) + ' UTC : ' + formater(temps.n[k]) + ' avions en vol');
    }
    const v = String(Math.round(pos * 60));
    if (curseur.value !== v && !curseur.matches(':active')) curseur.value = v;
  };

  const LEGENDE_RELEVE = () => {
    let texte = 'Relevé du ' + data.releve + ', rejoué en accéléré : une seconde à l\'écran, ' +
      'dix minutes de vol. Chaque avion repart de sa position mesurée et suit son cap à sa vitesse, ' +
      'à une hauteur qui dit son altitude. Sa taille est celle de son envergure, exagérée, ' +
      'la même échelle pour tous';
    texte += data.t ? ', et la nuit avance avec l\'heure rejouée.' : '.';
    if (ici.nom) {
      texte += ' Le globe s\'ouvre au-dessus de ' + ici.nom + ', la ville repère de votre ' +
        'fuseau horaire : votre navigateur le connaît, rien n\'est envoyé.';
    }
    return texte;
  };
  const LEGENDE_TEMPS = 'Les dernières 24 heures, un relevé par heure. Un avion sur six, le même ' +
    'd\'une heure à l\'autre ; entre deux relevés, sa position est interpolée en ligne droite. ' +
    'Faites glisser la frise pour remonter le temps.';

  const majBouton = () => {
    const arrete = mode === 'temps' ? !lecture : enPause;
    bouton.textContent = arrete ? 'Reprendre' : 'Mettre en pause';
    bouton.setAttribute('aria-pressed', arrete ? 'true' : 'false');
  };
  const majMode = () => {
    memoire.mode = mode;
    racine.classList.toggle('en-temps', mode === 'temps');
    frise.hidden = mode !== 'temps';
    boutonTemps.hidden = mode === 'releve' && (!data.temps_dispo || (data.temps && !temps));
    boutonTemps.disabled = mode === 'attente';
    boutonTemps.textContent = mode === 'temps' ? 'Revenir au dernier relevé'
      : mode === 'attente' ? 'Chargement des 24 heures…' : 'Rejouer les dernières 24 h';
    horloge.hidden = mode === 'temps' ? false : !data.t;
    $('.si-nuit').hidden = !data.t && mode !== 'temps';
    proche.hidden = mode === 'temps' || !ici.nom;
    $('.legende').textContent = mode === 'temps' ? LEGENDE_TEMPS : LEGENDE_RELEVE();
    if (mode === 'temps') {
      curseur.max = String((temps.K - 1) * 60);
      borneDebut.textContent = jour(temps.heures[0]) + ', ' + heure(temps.heures[0]);
      borneFin.textContent = jour(temps.heures[temps.K - 1]) + ', ' + heure(temps.heures[temps.K - 1]);
      heureAffichee = null;
    } else {
      suite.textContent = 'avions en vol au dernier relevé';
      poserVolets(data.n, false);
    }
    minuteAffichee = null;
    majBouton();
    sale = true;
  };

  // -- La fiche de l'avion suivi --------------------------------------------
  const ficheIndic = fiche.querySelector('.f-indic');
  const ficheLu = fiche.querySelector('.f-lu');
  const ficheCie = fiche.querySelector('.f-cie');
  const ficheListe = fiche.querySelector('dl');
  const ficheNote = fiche.querySelector('.f-note');
  const ligne = (terme, valeur) => {
    const dt = document.createElement('dt');
    dt.textContent = terme;
    const dd = document.createElement('dd');
    dd.textContent = valeur;
    return [dt, dd];
  };
  let ficheAffichee = null;
  const remplirFiche = () => {
    const visible = choisi >= 0 && mode !== 'temps';
    fiche.hidden = !visible;
    racine.classList.toggle('suit', visible);
    if (!visible) { ficheAffichee = null; return; }
    const infos = ficheDe(choisi);
    const cle = ids[choisi] + (infos ? '+' : '');
    if (ficheAffichee === cle) return;
    const nouvelAvion = !ficheAffichee || !ficheAffichee.startsWith(ids[choisi]);
    ficheAffichee = cle;
    const indicatif = data.ind[choisi] || ids[choisi].toUpperCase();
    ficheLu.textContent = 'Avion suivi : ' + indicatif;
    if (nouvelAvion) {
      ficheIndic.replaceChildren(...[...indicatif].map((c) => {
        const v = document.createElement('span');
        v.className = 'volet';
        v.textContent = c;
        if (!calme) {
          const fin = performance.now() + 250 + Math.random() * 350;
          const jeton = {};
          v.jeton = jeton;
          const claquer = () => {
            if (v.jeton !== jeton) return;
            const fini = performance.now() >= fin;
            v.textContent = fini ? c : 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'[Math.floor(Math.random() * 36)];
            if (!fini) minuteurs.push(setTimeout(claquer, 50));
          };
          claquer();
        }
        return v;
      }));
    }
    ficheCie.textContent = infos ? (infos.compagnie || 'Compagnie inconnue') : 'Recherche de la fiche…';
    const lignes = [];
    if (infos && infos.modele) lignes.push(ligne('Appareil', infos.modele));
    if (infos && infos.immat) lignes.push(ligne('Immatriculation', infos.immat));
    if (infos && infos.annee) lignes.push(ligne('Construit en', String(infos.annee)));
    const alt = data.alt[choisi];
    const e = env[choisi];
    if (e) lignes.push(ligne(e > 0 ? 'Envergure' : 'Rotor', String(Math.abs(e) / 10).replace('.', ',') + ' m'));
    lignes.push(ligne('Altitude', alt >= 0 ? formater(alt) + ' ft' : 'inconnue'));
    lignes.push(ligne('Vitesse', data.vit[choisi] + ' kt'));
    lignes.push(ligne('Cap', data.cap[choisi] + '°'));
    if (infos && infos.pays) lignes.push(ligne('Immatriculé en', infos.pays));
    ficheListe.replaceChildren(...lignes.flat());
    let note = 'Altitude, vitesse et cap au dernier relevé.';
    if (infos) {
      note += infos.piste && infos.piste.lon.length > 1
        ? ' En rose, ce vol depuis le relevé de ' + heure(infos.piste.t[0]) +
          ' UTC, à son altitude ; en pointillé, la suite estimée.'
        : ' Pas d\'autre relevé de ce vol dans les dernières 24 heures.';
    }
    ficheNote.textContent = note;
  };

  const choisir = (i) => {
    choisi = i;
    memoire.suivi = i >= 0 ? ids[i] : null;
    memoire.camera = i >= 0;
    ficheAffichee = null;
    remplirFiche();
    // Python cherche la fiche et le vol : un rejeu de la page, ou le
    // composant revient avec les memes avions et cet etat restaure.
    if (i >= 0 && !ficheDe(i) && setStateValue) setStateValue('suivi', ids[i]);
    if (i >= 0) deplace();
    sale = true;
  };

  // -- Animation ------------------------------------------------------------
  let dernier = null, raf = 0, visible = true;
  let glisse = null;
  const elan = { lon: 0, lat: 0 };
  const avancer = (dt) => {
    t += dt;
    if (t > BOUCLE) { t = 0; lon.set(lon0); lat.set(lat0); }
    for (let i = 0; i < N; i++) {
      lat[i] += vLat[i] * dt;
      const c = Math.max(Math.cos(lat[i] * RAD), 0.2);
      lon[i] += (vLon[i] * dt) / c;
      if (lon[i] > 180) lon[i] -= 360; else if (lon[i] < -180) lon[i] += 360;
    }
  };
  if (memoire.t > 0) avancer(memoire.t);
  const cibleZoom = () => (mode !== 'temps' && choisi >= 0 && memoire.camera
    ? Math.max(ZOOM_SUIVI, memoire.zoomVoulu) : memoire.zoomVoulu);
  const etape = (ts) => {
    if (!actif) return;
    raf = requestAnimationFrame(etape);
    const dt = dernier === null ? 0 : Math.min((ts - dernier) / 1000, 0.1);
    dernier = ts;
    if (!visible) return;
    const lisse = calme ? 1 : 1 - Math.exp(-dt * 3);
    if (trajet) {
      if (trajet.debut === null) trajet.debut = ts;
      const x = Math.min(1, (ts - trajet.debut) / trajet.duree);
      const e = x < 0.5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2;
      vue.lon = normer(trajet.de.lon + ecart(trajet.de.lon, trajet.vers.lon) * e);
      vue.lat = trajet.de.lat + (trajet.vers.lat - trajet.de.lat) * e;
      zoom = trajet.de.zoom + (trajet.vers.zoom - trajet.de.zoom) * e;
      if (trajet.entree) majProche(Math.round(proches * e));
      if (x >= 1) trajet = null;
      sale = true;
    } else {
      const zc = cibleZoom();
      if (Math.abs(zoom - zc) > 0.002) { zoom += (zc - zoom) * lisse; sale = true; }
      const gc = choisi >= 0 && mode !== 'temps' ? 1 : 0;
      if (Math.abs(glissement - gc) > 0.002) {
        glissement += (gc - glissement) * lisse;
        cx = cxRepos + (cxSuivi - cxRepos) * glissement;
        sale = true;
      }
      if (choisi >= 0 && memoire.camera && mode !== 'temps' && !glisse) {
        // La camera suit l'avion : le globe tourne sous lui.
        vue.lon = normer(vue.lon + ecart(vue.lon, lon[choisi]) * lisse);
        vue.lat = borner(vue.lat + (borner(lat[choisi]) - vue.lat) * lisse);
        sale = true;
      } else if (!glisse && (Math.abs(elan.lon) > 0.003 || Math.abs(elan.lat) > 0.003)) {
        vue.lon = normer(vue.lon + elan.lon);
        vue.lat = borner(vue.lat + elan.lat);
        elan.lon *= 0.93; elan.lat *= 0.93;
        sale = true;
      }
    }
    if (mode === 'temps') {
      if (lecture) {
        pos += dt * HEURES_PAR_S;
        if (pos > temps.K - 1) pos = 0;
        sale = true;
      }
    } else if (!enPause) { avancer(dt); sale = true; }
    if (sale) { rendre(); majHorloge(); sale = false; }
  };

  const cles = $('.cles');
  const redimensionner = new ResizeObserver(() => {
    racine.style.setProperty('--cles', cles.offsetHeight + 'px');
    cadrer();
  });
  redimensionner.observe(racine);
  redimensionner.observe(cles);
  const surveillance = new IntersectionObserver((e) => { visible = e[e.length - 1].isIntersecting; });
  surveillance.observe(racine);
  cadrer();
  majMode();
  remplirFiche();
  raf = requestAnimationFrame(etape);

  // -- Commandes ------------------------------------------------------------
  const basculer = () => {
    if (mode === 'temps') lecture = !lecture;
    else enPause = !enPause;
    majBouton();
    sale = true;
  };
  bouton.addEventListener('click', basculer);

  const basculerTemps = () => {
    if (mode === 'temps') { mode = 'releve'; majMode(); remplirFiche(); return; }
    if (temps) {
      mode = 'temps';
      pos = 0;
      lecture = !calme;
    } else {
      // Les 24 heures ne partent qu'a la demande : un rejeu les apporte.
      mode = 'attente';
      if (setStateValue) setStateValue('temps', true);
    }
    majMode();
    remplirFiche();
  };
  boutonTemps.addEventListener('click', basculerTemps);
  const glisserFrise = () => {
    pos = Number(curseur.value) / 60;
    lecture = false;
    majBouton();
    sale = true;
  };
  curseur.addEventListener('input', glisserFrise);

  const interrompre = () => {
    if (trajet && trajet.entree) majProche(proches);
    trajet = null;
  };
  function deplace() {
    if (!ici.nom) return;
    recentrer.textContent = 'Revenir au-dessus de ' + ici.nom;
    recentrer.hidden = false;
  }
  const revenir = () => {
    elan.lon = elan.lat = 0;
    memoire.camera = false;
    memoire.zoomVoulu = 1;
    if (calme) { vue.lon = vise.lon; vue.lat = vise.lat; sale = true; }
    else {
      trajet = { de: { lon: vue.lon, lat: vue.lat, zoom }, vers: { lon: vise.lon, lat: vise.lat, zoom: 1 },
        debut: null, duree: 1100, entree: false };
    }
    recentrer.hidden = true;
    toile.focus({ preventScroll: true });
  };
  recentrer.addEventListener('click', revenir);
  const zoomer = (facteur) => {
    interrompre();
    // Depuis le zoom du suivi, le premier clic part de ce qu'on voit.
    const depart = Math.max(memoire.zoomVoulu, cibleZoom());
    memoire.zoomVoulu = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, depart * facteur));
    deplace();
    sale = true;
  };
  const rapprocher = () => zoomer(1.6);
  const eloigner = () => zoomer(1 / 1.6);
  $('.rapprocher').addEventListener('click', rapprocher);
  $('.eloigner').addEventListener('click', eloigner);
  const fermer = () => { choisir(-1); toile.focus({ preventScroll: true }); };
  fiche.querySelector('.f-fermer').addEventListener('click', fermer);

  const local = (e) => {
    const r = toile.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const surGlobe = (x, y) => (x - cx) ** 2 + (y - cy) ** 2 <= (R * zoom * (1 + RELIEF + 0.04)) ** 2;
  const plusProche = (x, y, rayon) => {
    let meilleur = -1, d2 = rayon * rayon;
    for (let i = 0; i < N; i++) {
      if (!vu[i]) continue;
      const dx = sx[i] - x, dy = sy[i] - y;
      const d = dx * dx + dy * dy;
      if (d < d2) { d2 = d; meilleur = i; }
    }
    return meilleur;
  };

  // Survol : l'avion le plus proche, a dix pixels pres.
  const survol = (x, y) => {
    const i = mode === 'temps' ? -1 : plusProche(x, y, 10);
    if (i < 0) { bulle.hidden = true; return; }
    const titre = document.createElement('b');
    titre.textContent = data.ind[i] || 'Indicatif inconnu';
    const alt = data.alt[i];
    const typ = data.typ ? data.typ[i] : '';
    const detail = document.createTextNode((typ ? typ + ', ' : '') +
      (alt >= 0 ? formater(alt) + ' ft' : 'altitude inconnue') + ', ' + data.vit[i] + ' kt');
    const aide = document.createElement('small');
    aide.textContent = i === choisi ? 'Avion suivi' : 'Cliquez pour le suivre';
    bulle.replaceChildren(titre, detail, aide);
    bulle.classList.toggle('gauche', x > W - 200);
    bulle.style.left = x + 'px';
    bulle.style.top = y + 'px';
    bulle.hidden = false;
  };

  const appui = (e) => {
    const [x, y] = local(e);
    if (!surGlobe(x, y)) return;
    interrompre();
    glisse = { x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, tire: false };
    elan.lon = elan.lat = 0;
    toile.setPointerCapture(e.pointerId);
    bulle.hidden = true;
  };
  const bouge = (e) => {
    if (!glisse) {
      const [x, y] = local(e);
      toile.style.cursor = surGlobe(x, y) ? 'grab' : 'default';
      survol(x, y);
      return;
    }
    if (!glisse.tire && Math.hypot(e.clientX - glisse.x0, e.clientY - glisse.y0) < 5) return;
    if (!glisse.tire) {
      glisse.tire = true;
      racine.classList.add('tourne');
      memoire.camera = false; // le visiteur reprend la main
    }
    const f = 180 / (Math.PI * R * zoom);
    const dx = e.clientX - glisse.x, dy = e.clientY - glisse.y;
    glisse.x = e.clientX; glisse.y = e.clientY;
    vue.lon = normer(vue.lon - dx * f);
    vue.lat = borner(vue.lat + dy * f);
    if (!calme) {
      elan.lon = Math.max(-4, Math.min(4, -dx * f));
      elan.lat = Math.max(-4, Math.min(4, dy * f));
    }
    glisse.quand = performance.now();
    if (dx || dy) deplace();
    sale = true;
  };
  const lache = (e) => {
    if (!glisse) return;
    const clic = !glisse.tire;
    // Lache apres un arret : pas d'elan, le globe reste ou on l'a pose.
    if (!glisse.quand || performance.now() - glisse.quand > 80) elan.lon = elan.lat = 0;
    glisse = null;
    racine.classList.remove('tourne');
    if (toile.hasPointerCapture(e.pointerId)) toile.releasePointerCapture(e.pointerId);
    if (clic && e.type === 'pointerup' && mode !== 'temps') {
      const [x, y] = local(e);
      // Un doigt est moins precis qu'une souris : la tolerance s'elargit.
      const i = plusProche(x, y, e.pointerType === 'touch' ? 24 : 14);
      if (i >= 0 && i !== choisi) choisir(i);
      else if (i >= 0) { memoire.camera = true; sale = true; }
    }
  };
  const quitter = () => { if (!glisse) bulle.hidden = true; };
  const clavier = (e) => {
    if (e.key === 'Escape' && choisi >= 0) { e.preventDefault(); choisir(-1); return; }
    if (e.key === '+' || e.key === '=') { e.preventDefault(); rapprocher(); return; }
    if (e.key === '-') { e.preventDefault(); eloigner(); return; }
    const pas = e.shiftKey ? 30 : 10;
    const sens = { ArrowLeft: [pas, 0], ArrowRight: [-pas, 0], ArrowUp: [0, pas], ArrowDown: [0, -pas] }[e.key];
    if (!sens) return;
    e.preventDefault();
    interrompre();
    memoire.camera = false;
    vue.lon = normer(vue.lon + sens[0]);
    vue.lat = borner(vue.lat + sens[1]);
    deplace();
    sale = true;
  };
  toile.addEventListener('pointerdown', appui);
  toile.addEventListener('pointermove', bouge);
  toile.addEventListener('pointerup', lache);
  toile.addEventListener('pointercancel', lache);
  toile.addEventListener('pointerleave', quitter);
  toile.addEventListener('keydown', clavier);

  const nettoyer = () => {
    if (!actif) return;
    if (instances.get(parentElement) === nettoyer) instances.delete(parentElement);
    actif = false;
    cancelAnimationFrame(raf);
    minuteurs.forEach(clearTimeout);
    // Un rendu qui interrompt un claquement laisse les bons signes.
    racine.querySelectorAll('.volet').forEach((v) => {
      v.jeton = null;
      v.classList.remove('claque');
      if (v.dataset.c) v.textContent = v.dataset.c;
    });
    if (trajet && trajet.entree) majProche(proches);
    if (trajet) { vue.lon = trajet.vers.lon; vue.lat = trajet.vers.lat; zoom = trajet.vers.zoom; }
    memoire.t = t;
    memoire.pos = pos;
    memoire.lecture = lecture;
    memoire.enPause = enPause;
    memoire.zoom = zoom;
    memoire.glissement = glissement;
    redimensionner.disconnect();
    surveillance.disconnect();
    bouton.removeEventListener('click', basculer);
    boutonTemps.removeEventListener('click', basculerTemps);
    curseur.removeEventListener('input', glisserFrise);
    recentrer.removeEventListener('click', revenir);
    $('.rapprocher').removeEventListener('click', rapprocher);
    $('.eloigner').removeEventListener('click', eloigner);
    fiche.querySelector('.f-fermer').removeEventListener('click', fermer);
    toile.removeEventListener('pointerdown', appui);
    toile.removeEventListener('pointermove', bouge);
    toile.removeEventListener('pointerup', lache);
    toile.removeEventListener('pointercancel', lache);
    toile.removeEventListener('pointerleave', quitter);
    toile.removeEventListener('keydown', clavier);
  };
  instances.set(parentElement, nettoyer);
  return nettoyer;
}
"""
