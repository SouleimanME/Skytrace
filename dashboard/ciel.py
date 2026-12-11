"""Le ciel au-dessus de vous : le premier ecran de la page Radar.

Un globe, et sur lui les avions du dernier releve. Chacun REPART de sa
position mesuree pour filer a son cap et a sa vitesse, en accelere : une
seconde a l'ecran, dix minutes de vol. C'est l'estime des navigateurs
(position connue, cap, vitesse, temps ecoule), pas une invention : le globe
ne montre que ce que le releve permet de prolonger, et la legende le dit.

Trois choses en font une scene plutot qu'une carte :

- le soleil est a sa vraie place a l'heure du releve, et la nuit avance
  avec l'heure rejouee : on voit les avions traverser le terminateur ;
- le globe s'ouvre au-dessus de la ville repere du fuseau horaire du
  visiteur, et compte les avions a moins de 500 km. Le fuseau est lu par le
  navigateur (`Intl`), compare a une table fixe, et n'est envoye nulle part ;
- le visiteur le fait tourner a la souris, au doigt ou au clavier.

Par-dessus, le nombre d'avions en volets de tableau Solari : ils claquent
jusqu'au bon chiffre au chargement, et de nouveau quand il change.

Securite : le composant ne recoit que des nombres et des indicatifs, qu'il
ecrit avec `textContent` ou sur le canevas, jamais avec `innerHTML`. Rien de
ce qui vient des donnees ne peut devenir du HTML.
"""

from __future__ import annotations

import math

import pandas as pd

#: Une seconde a l'ecran vaut ACCELERATION secondes de vol.
ACCELERATION = 600

#: Requete du composant : les appareils comptes dans le titre, et eux seuls
#: (en l'air, position fraiche, au dernier releve).
REQUETE = """
select longitude, latitude, heading_deg, ground_speed_kt,
       barometric_altitude_ft, callsign
from marts.fct_aircraft_positions
where snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
  and not is_on_ground
  and not is_position_stale
  and latitude is not null and longitude is not null
"""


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


def charge_utile(
    positions: pd.DataFrame,
    en_vol: int,
    releve: str,
    instant: float | None = None,
) -> dict:
    """Ce que le navigateur recoit : des colonnes de nombres, compactes.

    `instant` est l'heure du releve en secondes Unix (UTC) : elle place le
    soleil. Sans elle, le globe reste eclaire partout plutot que de montrer
    une nuit inventee.

    Cap et vitesse inconnus valent 0 : l'avion reste a sa position mesuree
    plutot que de partir dans une direction inventee. Altitude inconnue : -1.
    """
    return {
        "n": int(en_vol),
        "releve": releve,
        "t": _instant(instant),
        "acceleration": ACCELERATION,
        "lon": [round(float(v), 2) for v in positions["longitude"]],
        "lat": [round(float(v), 2) for v in positions["latitude"]],
        "cap": [_entier(v, 0) % 360 for v in positions["heading_deg"]],
        "vit": [max(_entier(v, 0), 0) for v in positions["ground_speed_kt"]],
        "alt": [_entier(v, -1) for v in positions["barometric_altitude_ft"]],
        "ind": [
            "" if c is None or (isinstance(c, float) and math.isnan(c)) else str(c).strip()[:8]
            for c in positions["callsign"]
        ],
    }


HTML = """
<div class="ciel">
  <canvas class="globe" tabindex="0" role="img"
    aria-label="Globe des avions en vol au dernier relevé. Les flèches du clavier le font tourner."></canvas>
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
  <div class="cles">
    <p class="horloge" hidden><span>Heure rejouée</span><b aria-hidden="true"></b></p>
    <ul class="teintes">
      <li><i class="c0"></i>au-dessus de 28 000 ft</li>
      <li><i class="c1"></i>de 10 000 à 28 000 ft</li>
      <li><i class="c2"></i>sous 10 000 ft</li>
      <li class="si-nuit" hidden><i class="cn"></i>côté nuit</li>
    </ul>
    <div class="actions">
      <button class="recentrer" type="button" hidden></button>
      <button class="pause" type="button" aria-pressed="false">Mettre en pause</button>
    </div>
    <p class="indice">Glissez pour faire tourner le globe</p>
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
.actions button{ font:inherit; font-weight:600; color:var(--encre); cursor:pointer;
  background:rgba(14,24,33,.7); border:1px solid rgba(242,244,241,.28);
  border-radius:5px; padding:6px 12px; text-shadow:none; }
.actions button[hidden]{ display:none; }
.actions button:hover{ background:rgba(242,244,241,.16); }
.actions button:focus-visible{ outline:2px solid #F08DBB; outline-offset:2px; }
.indice{ margin:0; font-size:.75rem; }
.bulle{ position:absolute; pointer-events:none; transform:translate(14px, -50%);
  background:#0B1218; border:1px solid #2E3D49; border-radius:4px; padding:6px 10px;
  font-size:.8125rem; line-height:1.4; color:var(--pale); white-space:nowrap; }
.bulle.gauche{ transform:translate(calc(-100% - 14px), -50%); }
.bulle b{ display:block; color:var(--encre); font-stretch:112%; font-size:.9375rem; }
@media (max-width: 760px){
  .ciel{ height:clamp(600px, 88svh, 760px); }
  .voile{ background:linear-gradient(180deg, rgba(8,14,20,.35) 0%, rgba(8,14,20,0) 18%,
    rgba(8,14,20,0) 46%, rgba(8,14,20,.9) 64%); }
  .haut{ top:18px; left:18px; max-width:none; }
  .desc, .legende, .teintes, .indice{ display:none; }
  .bas{ left:18px; right:18px; bottom:82px; max-width:none; }
  .cles{ left:18px; right:18px; bottom:18px; flex-direction:row; align-items:center;
    justify-content:space-between; }
  .horloge{ align-items:flex-start; }
  .horloge b{ font-size:1.25rem; }
}
"""

JS = r"""
const TEINTES = ['#F08DBB', '#7DAAE3', '#DDAA4E', '#8C98A2'];
const BOUCLE = 18;        // secondes a l'ecran avant de revenir au releve
const TRAINE = 1.4;       // longueur de la trainee, en secondes d'ecran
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

// Garde d'un rendu a l'autre : l'entree ne se joue qu'une fois par visite,
// et le globe reste la ou le visiteur l'a laisse.
const memoire = { intro: false, vue: null };
let terres = null;

function formater(n) {
  return String(Math.max(0, n)).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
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

export default function (component) {
  const { data, parentElement } = component;
  const racine = parentElement.querySelector('.ciel');
  if (!racine || !data || !data.lon) return;
  const calme = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const toile = racine.querySelector('canvas.globe');
  const ctx = toile.getContext('2d');
  const bulle = racine.querySelector('.bulle');
  const bouton = racine.querySelector('.pause');
  const recentrer = racine.querySelector('.recentrer');
  const proche = racine.querySelector('.proche');
  const horloge = racine.querySelector('.horloge');
  const aiguilles = horloge.querySelector('b');
  const acceleration = data.acceleration || 600;
  const ici = repere();
  let actif = true;

  // -- Titre en volets ------------------------------------------------------
  const texte = formater(data.n);
  racine.querySelector('.lu').textContent = texte + ' avions en vol au dernier relevé';
  const volets = racine.querySelector('.volets');
  const minuteurs = [];
  if (volets.dataset.n !== String(data.n)) {
    volets.dataset.n = String(data.n);
    volets.replaceChildren();
    let rang = 0;
    for (const c of texte) {
      if (c === ' ') {
        const sep = document.createElement('i');
        sep.className = 'sep';
        volets.appendChild(sep);
        continue;
      }
      const v = document.createElement('span');
      v.className = 'volet';
      v.textContent = calme ? c : String(Math.floor(Math.random() * 10));
      volets.appendChild(v);
      if (!calme) {
        const fin = performance.now() + 900 + rang * 130;
        const claquer = () => {
          const fini = performance.now() >= fin;
          v.textContent = fini ? c : String(Math.floor(Math.random() * 10));
          v.classList.remove('claque');
          void v.offsetWidth;
          v.classList.add('claque');
          if (!fini) minuteurs.push(setTimeout(claquer, 70));
        };
        minuteurs.push(setTimeout(claquer, 70));
      }
      rang += 1;
    }
  }

  let legende = 'Relevé du ' + data.releve + ', rejoué en accéléré : une seconde à l\'écran, ' +
    'dix minutes de vol. Chaque avion repart de sa position mesurée et suit son cap à sa vitesse';
  legende += data.t ? ', et la nuit avance avec l\'heure rejouée.' : '.';
  if (ici.nom) {
    legende += ' Le globe s\'ouvre au-dessus de ' + ici.nom + ', la ville repère de votre ' +
      'fuseau horaire : votre navigateur le connaît, rien n\'est envoyé.';
  }
  racine.querySelector('.legende').textContent = legende;
  horloge.hidden = !data.t;
  racine.querySelector('.si-nuit').hidden = !data.t;

  // -- Etat des avions ------------------------------------------------------
  const N = data.lon.length;
  const lon0 = Float32Array.from(data.lon);
  const lat0 = Float32Array.from(data.lat);
  const lon = Float32Array.from(lon0);
  const lat = Float32Array.from(lat0);
  const vLat = new Float32Array(N);
  const vLon = new Float32Array(N);
  const sx = new Float32Array(N), sy = new Float32Array(N);
  const tx = new Float32Array(N), ty = new Float32Array(N);
  const vu = new Uint8Array(N);
  const listes = [[], [], [], []];
  const parSeconde = acceleration / 3600;
  for (let i = 0; i < N; i++) {
    const cap = data.cap[i] * RAD;
    const deg = (data.vit[i] / 60) * parSeconde; // degres de grand cercle par seconde
    vLat[i] = deg * Math.cos(cap);
    vLon[i] = deg * Math.sin(cap);
    const a = data.alt[i];
    listes[a < 0 ? 3 : a < 10000 ? 2 : a < 28000 ? 1 : 0].push(i);
  }
  const groupes = listes.map((l) => Int32Array.from(l));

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
    proche.hidden = false;
  }

  // -- Cadrage --------------------------------------------------------------
  const vise = { lon: ici.lon, lat: borner(Math.max(-35, Math.min(42, ici.lat - 8))) };
  const vue = memoire.vue || { lon: vise.lon, lat: vise.lat };
  memoire.vue = vue;
  let W = 0, H = 0, dpr = 1, cx = 0, cy = 0, R = 1, zoom = 1;
  let sale = true;
  const cadrer = () => {
    const r = racine.getBoundingClientRect();
    W = r.width; H = r.height;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    toile.width = Math.round(W * dpr); toile.height = Math.round(H * dpr);
    if (W >= 760) { cx = W * 0.66; cy = H * 0.5; R = Math.min(H * 0.43, W * 0.3); }
    else { cx = W / 2; cy = H * 0.31; R = Math.min(W * 0.44, H * 0.26); }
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
  memoire.intro = true;

  let points = null, cotes = null;
  chargerTerres().then((p) => {
    if (actif && p) { points = p.points; cotes = p.cotes; sale = true; }
  });

  // -- Dessin ---------------------------------------------------------------
  // La nuit : la ou le soleil est sous l'horizon, assombrie en trois voiles
  // (soleil a 0, 6 et 12 degres sous l'horizon : crepuscules civil, nautique
  // puis nuit), pour un terminateur doux plutot qu'un trait. Chaque voile est
  // la partie visible de son cercle, refermee par le bord du globe.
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

  let t = 0;
  const rendre = () => {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const r = R * zoom;
    const b = base(vue.lon, vue.lat);
    const s = data.t ? soleil(data.t + t * acceleration) : null;

    // Atmosphere, puis l'ocean eclaire du cote du soleil.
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

    // Terres : jour, crepuscule, nuit.
    if (points) {
      const jour = new Path2D(), aube = new Path2D(), nuit = new Path2D();
      const d = Math.max(1.2, r / 250), h = d / 2;
      for (let i = 0; i < points.length; i += 3) {
        const X = points[i], Y = points[i + 1], Z = points[i + 2];
        if (X * b[6] + Y * b[7] + Z * b[8] <= 0.02) continue;
        const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
        const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
        const l = s ? X * s[0] + Y * s[1] + Z * s[2] : 1;
        (l > 0.03 ? jour : l > -0.06 ? aube : nuit).rect(x - h, y - h, d, d);
      }
      ctx.fillStyle = 'rgba(222,230,234,0.85)'; ctx.fill(jour);
      ctx.fillStyle = 'rgba(232,182,92,0.6)'; ctx.fill(aube);
      ctx.fillStyle = 'rgba(150,172,192,0.55)'; ctx.fill(nuit);
    }
    ctx.strokeStyle = 'rgba(242,244,241,0.12)';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, 2 * Math.PI); ctx.stroke();

    // Avions : position de tete, et bout de trainee recule le long du cap.
    const per = TRAINE * RAD;
    for (let i = 0; i < N; i++) {
      const p = lat[i] * RAD, l = lon[i] * RAD;
      const sp = Math.sin(p), cp = Math.cos(p), sl = Math.sin(l), cl = Math.cos(l);
      const X = cp * cl, Y = cp * sl, Z = sp;
      if (X * b[6] + Y * b[7] + Z * b[8] <= 0) { vu[i] = 0; continue; }
      vu[i] = 1;
      sx[i] = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
      sy[i] = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
      const dE = vLon[i] * per, dN = vLat[i] * per;
      const TX = X + sl * dE + sp * cl * dN;
      const TY = Y - cl * dE + sp * sl * dN;
      const TZ = Z - cp * dN;
      tx[i] = cx + (TX * b[0] + TY * b[1] + TZ * b[2]) * r;
      ty[i] = cy - (TX * b[3] + TY * b[4] + TZ * b[5]) * r;
    }
    ctx.lineCap = 'round';
    ctx.globalAlpha = 0.45;
    for (let g = 3; g >= 0; g--) {
      ctx.strokeStyle = TEINTES[g];
      ctx.beginPath();
      for (const i of groupes[g]) {
        if (vu[i]) { ctx.moveTo(tx[i], ty[i]); ctx.lineTo(sx[i], sy[i]); }
      }
      ctx.stroke();
    }
    ctx.globalAlpha = 0.95;
    const tete = Math.max(1.4, r / 260), mi = tete / 2;
    for (let g = 3; g >= 0; g--) {
      ctx.fillStyle = TEINTES[g];
      ctx.beginPath();
      for (const i of groupes[g]) if (vu[i]) ctx.rect(sx[i] - mi, sy[i] - mi, tete, tete);
      ctx.fill();
    }
    ctx.globalAlpha = 1;

    // Le cercle de 500 km autour de la ville repere, et son nom.
    if (anneau) {
      ctx.save();
      // Un liseré sombre sous le trait : le cercle reste lisible au milieu
      // des trainees, la ou le trafic est le plus dense.
      ctx.beginPath();
      let ouvert = false;
      for (let k = 0; k < anneau.length; k += 3) {
        const X = anneau[k], Y = anneau[k + 1], Z = anneau[k + 2];
        if (X * b[6] + Y * b[7] + Z * b[8] <= 0) { ouvert = false; continue; }
        const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
        const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
        if (ouvert) ctx.lineTo(x, y); else { ctx.moveTo(x, y); ouvert = true; }
      }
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
    }
  };

  // -- Horloge rejouee ------------------------------------------------------
  let minuteAffichee = null;
  const majHorloge = () => {
    if (!data.t) return;
    const d = new Date((data.t + t * acceleration) * 1000);
    const m = d.getUTCHours() * 60 + d.getUTCMinutes();
    if (m === minuteAffichee) return;
    minuteAffichee = m;
    aiguilles.textContent = String(d.getUTCHours()).padStart(2, '0') + ':' +
      String(d.getUTCMinutes()).padStart(2, '0') + ' UTC';
  };

  // -- Animation ------------------------------------------------------------
  let dernier = null, raf = 0, visible = true;
  let enPause = calme;
  let glisse = null;
  const elan = { lon: 0, lat: 0 };
  const majBouton = () => {
    bouton.textContent = enPause ? 'Reprendre' : 'Mettre en pause';
    bouton.setAttribute('aria-pressed', enPause ? 'true' : 'false');
  };
  majBouton();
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
  const etape = (ts) => {
    raf = requestAnimationFrame(etape);
    const dt = dernier === null ? 0 : Math.min((ts - dernier) / 1000, 0.1);
    dernier = ts;
    if (!visible) return;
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
      if (zoom < 1) { zoom = Math.min(1, zoom + dt * 0.9); sale = true; }
      if (!glisse && (Math.abs(elan.lon) > 0.003 || Math.abs(elan.lat) > 0.003)) {
        vue.lon = normer(vue.lon + elan.lon);
        vue.lat = borner(vue.lat + elan.lat);
        elan.lon *= 0.93; elan.lat *= 0.93;
        sale = true;
      }
    }
    if (!enPause) { avancer(dt); sale = true; }
    if (sale) { rendre(); majHorloge(); sale = false; }
  };

  const redimensionner = new ResizeObserver(() => { cadrer(); });
  redimensionner.observe(racine);
  const surveillance = new IntersectionObserver((e) => { visible = e[e.length - 1].isIntersecting; });
  surveillance.observe(racine);
  cadrer();
  raf = requestAnimationFrame(etape);

  // -- Commandes ------------------------------------------------------------
  const basculer = () => { enPause = !enPause; majBouton(); sale = true; };
  bouton.addEventListener('click', basculer);

  const interrompre = () => {
    if (trajet && trajet.entree) majProche(proches);
    trajet = null;
  };
  const deplace = () => {
    if (!ici.nom) return;
    recentrer.textContent = 'Revenir au-dessus de ' + ici.nom;
    recentrer.hidden = false;
  };
  const revenir = () => {
    elan.lon = elan.lat = 0;
    if (calme) { vue.lon = vise.lon; vue.lat = vise.lat; sale = true; }
    else {
      trajet = { de: { lon: vue.lon, lat: vue.lat, zoom }, vers: { lon: vise.lon, lat: vise.lat, zoom: 1 },
        debut: null, duree: 1100, entree: false };
    }
    recentrer.hidden = true;
    toile.focus({ preventScroll: true });
  };
  recentrer.addEventListener('click', revenir);

  const local = (e) => {
    const r = toile.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const surGlobe = (x, y) => (x - cx) ** 2 + (y - cy) ** 2 <= (R * zoom * 1.04) ** 2;

  // Survol : l'avion le plus proche, a dix pixels pres.
  const survol = (x, y) => {
    let meilleur = -1, d2 = 100;
    for (let i = 0; i < N; i++) {
      if (!vu[i]) continue;
      const dx = sx[i] - x, dy = sy[i] - y;
      const d = dx * dx + dy * dy;
      if (d < d2) { d2 = d; meilleur = i; }
    }
    if (meilleur < 0) { bulle.hidden = true; return; }
    const titre = document.createElement('b');
    titre.textContent = data.ind[meilleur] || 'Indicatif inconnu';
    const alt = data.alt[meilleur];
    const detail = document.createTextNode(
      (alt >= 0 ? formater(alt) + ' ft' : 'altitude inconnue') + ', ' + data.vit[meilleur] + ' kt');
    bulle.replaceChildren(titre, detail);
    bulle.classList.toggle('gauche', x > W - 200);
    bulle.style.left = x + 'px';
    bulle.style.top = y + 'px';
    bulle.hidden = false;
  };

  const appui = (e) => {
    const [x, y] = local(e);
    if (!surGlobe(x, y)) return;
    interrompre();
    glisse = { x: e.clientX, y: e.clientY };
    elan.lon = elan.lat = 0;
    toile.setPointerCapture(e.pointerId);
    racine.classList.add('tourne');
    bulle.hidden = true;
  };
  const bouge = (e) => {
    if (!glisse) {
      const [x, y] = local(e);
      toile.style.cursor = surGlobe(x, y) ? 'grab' : 'default';
      survol(x, y);
      return;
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
    // Lache apres un arret : pas d'elan, le globe reste ou on l'a pose.
    if (!glisse.quand || performance.now() - glisse.quand > 80) elan.lon = elan.lat = 0;
    glisse = null;
    racine.classList.remove('tourne');
    if (toile.hasPointerCapture(e.pointerId)) toile.releasePointerCapture(e.pointerId);
  };
  const quitter = () => { if (!glisse) bulle.hidden = true; };
  const clavier = (e) => {
    const pas = e.shiftKey ? 30 : 10;
    const sens = { ArrowLeft: [pas, 0], ArrowRight: [-pas, 0], ArrowUp: [0, pas], ArrowDown: [0, -pas] }[e.key];
    if (!sens) return;
    e.preventDefault();
    interrompre();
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

  return () => {
    actif = false;
    cancelAnimationFrame(raf);
    minuteurs.forEach(clearTimeout);
    // Un rendu qui interrompt le claquement laisse les bons chiffres.
    const chiffres = [...texte].filter((c) => c !== ' ');
    volets.querySelectorAll('.volet').forEach((v, j) => { v.textContent = chiffres[j] || ''; });
    if (trajet && trajet.entree) majProche(proches);
    redimensionner.disconnect();
    surveillance.disconnect();
    bouton.removeEventListener('click', basculer);
    recentrer.removeEventListener('click', revenir);
    toile.removeEventListener('pointerdown', appui);
    toile.removeEventListener('pointermove', bouge);
    toile.removeEventListener('pointerup', lache);
    toile.removeEventListener('pointercancel', lache);
    toile.removeEventListener('pointerleave', quitter);
    toile.removeEventListener('keydown', clavier);
  };
}
"""
