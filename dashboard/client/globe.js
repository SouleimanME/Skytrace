// Les teintes : quatre pour l'altitude (la derniere : inconnue), cinq pour
// l'indice carbone (du plus sobre au plus emetteur, puis non classe).
const TEINTES = ['#F08DBB', '#7DAAE3', '#DDAA4E', '#8C98A2',
  '#45C989', '#A9D36B', '#F2A65A', '#EA6A3A', '#56636D'];
const ORDRE_ALT = [3, 2, 1, 0], ORDRE_CO2 = [8, 4, 5, 6, 7];
const teinteCarbone = (v) => (!v ? 8 : v < 96 ? 4 : v < 100 ? 5 : v < 104 ? 6 : 7);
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
const RAYON_LOUPE = 80;   // pixels
const TOUR_LOUPE = 2.4;   // secondes par tour du balayage
// Le cockpit : champ de vision, et le temps y passe vingt fois plus vite que
// le vrai (le globe, lui, rejoue a 600 fois) ; sans quoi les avions voisins
// traverseraient la vue en une fraction de seconde.
const CHAMP = 80 * Math.PI / 180;
const COCKPIT_LENT = 30;
const EXAGERATION = 5;    // les angles verticaux du cockpit, exageres
const RT = 6371;          // rayon terrestre, km

// La lueur d'un aeroport la nuit : dessinee une fois, recopiee en mode additif.
let lueur = null;
function preparerLueur() {
  if (lueur) return lueur;
  const c = document.createElement('canvas');
  c.width = c.height = 64;
  const g = c.getContext('2d');
  const d = g.createRadialGradient(32, 32, 0, 32, 32, 32);
  d.addColorStop(0, 'rgba(255,232,180,1)');
  d.addColorStop(0.16, 'rgba(255,200,120,0.8)');
  d.addColorStop(0.45, 'rgba(240,150,70,0.2)');
  d.addColorStop(1, 'rgba(240,150,70,0)');
  g.fillStyle = d;
  g.fillRect(0, 0, 64, 64);
  lueur = c;
  return c;
}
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
  carbone: false, routes: false, loupe: false, cockpit: false, regard: 0, surligne: null,
  recherche: null, demande: null, lien: false,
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


// La meme regle que recherche.py : sans accents, majuscules, espaces ni
// ponctuation, au debut d'un mot. « AirFrance » trouve « Air France ».
function motsDe(texte) {
  return String(texte || '').normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase()
    .split(/[^a-z0-9]+/).filter(Boolean);
}
function nomCorrespond(mots, cle) {
  for (let i = 0; i < mots.length; i++) if (mots.slice(i).join('').startsWith(cle)) return true;
  return false;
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
  preparerVignettes();
  const classeDe = new Uint8Array(N);
  listes.forEach((l, g) => { for (const i of l) classeDe[i] = g; });
  const classe = (altFt) => (altFt < 0 ? 3 : altFt < 10000 ? 2 : altFt < 28000 ? 1 : 0);
  const grouper = (teintes) => TEINTES.map((_, g) => {
    const l = [];
    for (let i = 0; i < N; i++) if (teintes[i] === g) l.push(i);
    return Int32Array.from(l);
  });

  // -- L'indice carbone : la teinte de chaque avion selon sa compagnie -------
  // Celui de sa compagnie POUR sa categorie d'avion ; 0 = non classe.
  const co2 = data.co2 && data.co2.length === N ? Uint16Array.from(data.co2) : null;
  const aCarbone = !!co2 && co2.some((v) => v > 0);
  const classeCo2 = new Uint8Array(N);
  if (co2) for (let i = 0; i < N; i++) classeCo2[i] = teinteCarbone(co2[i]);
  const groupesAlt = grouper(classeDe);
  const groupesCo2 = aCarbone ? grouper(classeCo2) : groupesAlt;
  let carbone = aCarbone && memoire.carbone;
  // La teinte en cours de chaque avion, ses groupes, et l'ordre de dessin.
  let teinte = carbone ? classeCo2 : classeDe;
  let groupes = carbone ? groupesCo2 : groupesAlt;
  let ordre = carbone ? ORDRE_CO2 : ORDRE_ALT;

  // -- Les aeroports actifs, en vecteurs unitaires ---------------------------
  const aero = data.aeroports && data.aeroports.lat ? data.aeroports : null;
  const nAero = aero ? Math.min(aero.lat.length, aero.lon.length, aero.n.length) : 0;
  const vAero = new Float32Array(nAero * 3), forceAero = new Float32Array(nAero);
  if (nAero) {
    const plus = Math.max(...aero.n.slice(0, nAero));
    for (let k = 0; k < nAero; k++) {
      vAero.set(vecteur(aero.lat[k], aero.lon[k]), k * 3);
      forceAero[k] = Math.sqrt(aero.n[k] / plus);
    }
  }

  // -- Les liaisons les plus frequentees : des arcs leves au-dessus du sol ---
  // Chaque arc suit le grand cercle et monte d'autant plus que la liaison
  // est longue ; une comete le parcourt, d'autant plus vite qu'il est court.
  const routes = (Array.isArray(data.routes) ? data.routes : []).map((ro, k) => {
    const A = vecteur(ro.a[0], ro.a[1]), B = vecteur(ro.b[0], ro.b[1]);
    const om = Math.acos(Math.max(-1, Math.min(1, A[0] * B[0] + A[1] * B[1] + A[2] * B[2])));
    return { ...ro, A, B, om, haut: Math.max(0.04, Math.min(0.28, om * 0.32)),
      phase: (k * 0.618) % 1, duree: 2.5 + 5 * om / Math.PI, x: new Float32Array(41), y: new Float32Array(41),
      ok: new Uint8Array(41) };
  }).filter((ro) => ro.om > 1e-4);
  const plusVols = routes.reduce((m, ro) => Math.max(m, ro.vols), 1);
  let routesVues = routes.length > 0 && memoire.routes;
  const pointRoute = (ro, u, sortie) => {
    const so = Math.sin(ro.om) || 1;
    const fa = Math.sin((1 - u) * ro.om) / so, fb = Math.sin(u * ro.om) / so;
    sortie[0] = ro.A[0] * fa + ro.B[0] * fb;
    sortie[1] = ro.A[1] * fa + ro.B[1] * fb;
    sortie[2] = ro.A[2] * fa + ro.B[2] * fb;
    return 1 + ro.haut * Math.sin(Math.PI * u);
  };

  // -- La loupe radar ---------------------------------------------------------
  const finePointe = window.matchMedia('(hover: hover) and (pointer: fine)').matches;
  let loupe = finePointe && memoire.loupe;
  let souris = null;

  // -- Une reponse du copilote : ses avions et ses lieux --------------------
  const surligne = data.surligne && Array.isArray(data.surligne.avions) ? data.surligne : null;
  let marques = [], lieux = [];
  if (surligne) {
    const rang = new Map(ids.map((id, i) => [id, i]));
    marques = surligne.avions.map((a) => rang.get(a)).filter((i) => i !== undefined);
    lieux = (Array.isArray(surligne.points) ? surligne.points : [])
      .filter((p) => Array.isArray(p) && p.length === 2 && Number.isFinite(p[0]) && Number.isFinite(p[1]))
      .map(([la, lo]) => vecteur(la, lo));
  }
  let surligneVu = !!surligne;
  const marquesCopilote = marques;
  const estMarque = new Uint8Array(N);

  // -- La recherche par nom : compagnie, exploitant, constructeur, vol -------
  const societes = data.societes && Array.isArray(data.societes.noms) &&
    data.societes.qui && data.societes.qui.length === N ? data.societes : null;
  const motsNoms = societes ? societes.noms.map(([nom]) => motsDe(nom)) : [];
  // Combien d'avions portent chaque nom.
  const parNom = new Uint32Array(motsNoms.length);
  if (societes) for (const q of societes.qui) for (const k of societes.lots[q]) parNom[k] += 1;
  const cleDe = (texte) => {
    const cle = motsDe(String(texte).slice(0, 60)).join('');
    return cle.length >= 2 ? cle : '';
  };
  const trouver = (texte) => {
    const cle = cleDe(texte);
    if (!cle || !societes) return [];
    const bons = motsNoms.map((mots) => nomCorrespond(mots, cle));
    const lots = societes.lots.map((lot) => lot.some((k) => bons[k]));
    const unVol = /^[a-z]{3}$/.test(cle) || (cle.length >= 3 && /[0-9]/.test(cle));
    const trouves = [];
    for (let i = 0; i < N; i++) {
      if (lots[societes.qui[i]] || (unVol && data.ind[i].toLowerCase().startsWith(cle))) trouves.push(i);
    }
    return trouves;
  };
  // Les avions en avant : ceux de la recherche, sinon ceux du copilote.
  let enAvant = false;
  const majMarques = () => {
    marques = memoire.recherche ? trouver(memoire.recherche) : surligneVu ? marquesCopilote : [];
    enAvant = marques.length > 0;
    estMarque.fill(0);
    for (const i of marques) estMarque[i] = 1;
    sale = true;
  };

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

  // -- Les prochains a entrer dans le cercle ---------------------------------
  // Chaque avion dehors suit son grand cercle (cap et vitesse du releve) :
  // p(th) = v cos th + e sin th, ou e est la direction du cap. Il entre dans
  // le cercle quand p.c = cos(RHO), c le centre ; avec A = v.c et B = e.c,
  // A cos th + B sin th = M cos(th - phi), d'ou l'angle d'entree.
  const passages = [];
  if (centre) {
    const seuil = Math.cos(RHO);
    for (let i = 0; i < N; i++) {
      if (data.vit[i] <= 0) continue;
      const p = lat0[i] * RAD, l = lon0[i] * RAD;
      const sp = Math.sin(p), cp = Math.cos(p), sl = Math.sin(l), cl = Math.cos(l);
      const A = cp * cl * centre[0] + cp * sl * centre[1] + sp * centre[2];
      if (A > seuil) continue; // deja dedans
      const e0 = -sp * cl * capN[i] - sl * capE[i];
      const e1 = -sp * sl * capN[i] + cl * capE[i];
      const e2 = cp * capN[i];
      const B = e0 * centre[0] + e1 * centre[1] + e2 * centre[2];
      const M = Math.hypot(A, B);
      if (M <= seuil) continue; // passe a cote
      const tour = 2 * Math.PI;
      const th = (((Math.atan2(B, A) - Math.acos(seuil / M)) % tour) + tour) % tour;
      const minutes = (th * RT) / (data.vit[i] * 1.852) * 60;
      // Jusqu'au bout de la boucle du rejeu, et une heure de plus.
      if (minutes <= (BOUCLE * acceleration) / 60 + 60) passages.push([minutes, i]);
    }
    passages.sort((a, b) => a[0] - b[0]);
    // Pres d'une grande ville, un avion entre dans le cercle presque chaque
    // minute : le tableau suivrait mal le rejeu accelere. Il ne garde que
    // les gros porteurs (45 m d'envergure et plus) quand il y en a assez.
    const gros = passages.filter(([, i]) => env[i] >= 450);
    if (gros.length >= 4) { passages.length = 0; passages.push(...gros); passages.gros = true; }
  }
  const blocPassages = $('.passages');
  const listePassages = blocPassages.querySelector('ol');
  if (passages.length) {
    blocPassages.querySelector('.p-titre').textContent = passages.gros
      ? 'Les prochains gros porteurs à entrer dans le cercle, d\'après leur cap :'
      : 'Les prochains à entrer dans le cercle, d\'après leur cap :';
  }
  let passagesAffiches = '';
  const majPassages = () => {
    if (!passages.length || mode === 'temps') return;
    const ecoule = (t * acceleration) / 60;
    const lignes = [];
    for (const [minutes, i] of passages) {
      if (minutes <= ecoule) continue;
      lignes.push([data.ind[i] || ids[i].toUpperCase(),
        (data.typ && data.typ[i] ? data.typ[i] + ', ' : '') +
          (data.alt[i] >= 0 ? formater(data.alt[i]) + ' ft' : 'altitude inconnue'),
        'dans ' + Math.ceil(minutes - ecoule) + ' min']);
      if (lignes.length === 4) break;
    }
    const cle = lignes.map((l) => l.join('|')).join('/');
    if (cle === passagesAffiches) return;
    passagesAffiches = cle;
    blocPassages.hidden = !lignes.length;
    const avant = [...listePassages.children].map((li) => li.firstChild && li.firstChild.textContent);
    listePassages.replaceChildren(...lignes.map(([indic, alt, dans], k) => {
      const li = document.createElement('li');
      const a = document.createElement('span');
      a.className = 'p-indic';
      a.textContent = indic;
      // Un nouvel avion dans la ligne : le volet claque.
      if (!calme && avant[k] !== undefined && avant[k] !== indic) a.classList.add('claque');
      const b = document.createElement('span');
      b.textContent = alt;
      const c = document.createElement('span');
      c.className = 'p-dans';
      c.textContent = dans;
      li.append(a, b, c);
      return li;
    }));
  };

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

  // -- L'avion dont Python cherche la fiche ----------------------------------
  // Une demande ne part que si elle change quelque chose : `memoire.demande`
  // garde la derniere. Sans elle, choisir A, puis B, puis A de nouveau avant
  // la reponse laissait Python sur B, et la fiche de A vide pour de bon.
  const ficheDe = (i) => (i >= 0 && data.fiche && data.fiche.icao === ids[i] ? data.fiche : null);
  const demander = (icao) => {
    if (!setStateValue || memoire.demande === icao) return;
    memoire.demande = icao;
    setStateValue('suivi', icao);
  };

  // -- Etat restaure --------------------------------------------------------
  let mode = memoire.mode;
  if (mode === 'attente' && temps) { mode = 'temps'; memoire.pos = 0; memoire.lecture = !calme; }
  if (mode === 'temps' && !temps) mode = 'releve';
  // Moins de deux releves horaires : le timelapse n'a rien a montrer.
  if (mode === 'attente' && data.temps && !temps) mode = 'releve';
  let pos = Math.min(memoire.pos || 0, temps ? temps.K - 1 : 0);
  let lecture = memoire.lecture && !calme;
  let enPause = memoire.enPause === null ? calme : memoire.enPause;
  // L'adresse d'arrivee : l'avion a suivre, la recherche a refaire (plus bas).
  const lien = !memoire.lien && data.lien ? data.lien : null;
  memoire.lien = true;
  if (lien && ids.includes(lien.avion)) {
    memoire.suivi = memoire.demande = lien.avion; // Python a deja sa fiche
    memoire.camera = true;
  }
  let choisi = memoire.suivi ? ids.indexOf(memoire.suivi) : -1;
  if (choisi < 0) {
    memoire.suivi = null;
    memoire.camera = false;
    // L'avion suivi a quitte le ciel (nouveau releve) : sa fiche complete
    // resterait sous le globe si Python ne l'apprenait pas.
    if (data.fiche) demander('');
  } else if (!ficheDe(choisi)) {
    // Fiche absente : soit elle arrive, soit la session du serveur a ete
    // renouvelee et a tout oublie. Passe ce delai, on redemande.
    minuteurs.push(setTimeout(() => { memoire.demande = null; demander(ids[choisi]); }, 4000));
  }
  if (mode === 'attente' && !data.temps && setStateValue) {
    minuteurs.push(setTimeout(() => setStateValue('temps', true), 6000));
  }

  // -- Cadrage --------------------------------------------------------------
  const vise = { lon: ici.lon, lat: borner(Math.max(-35, Math.min(42, ici.lat - 8))) };
  const vue = memoire.vue || { lon: vise.lon, lat: vise.lat };
  memoire.vue = vue;
  let W = 0, H = 0, dpr = 1, cx = 0, cy = 0, R = 1, zoom = memoire.zoom || 1;
  // En suivant un avion, le globe glisse a gauche pour laisser la fiche a
  // droite : `glissement` va de 0 (repos) a 1 (suivi).
  let cxRepos = 0, cxSuivi = 0, cyRepos = 0, cySuivi = 0, glissement = memoire.glissement || 0;
  const placer = () => {
    cx = cxRepos + (cxSuivi - cxRepos) * glissement;
    cy = cyRepos + (cySuivi - cyRepos) * glissement;
  };
  const cadrer = () => {
    const r = racine.getBoundingClientRect();
    W = r.width; H = r.height;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    toile.width = Math.round(W * dpr); toile.height = Math.round(H * dpr);
    if (W >= 760) {
      cxRepos = W * 0.66; cxSuivi = W * 0.36; cyRepos = cySuivi = H * 0.5; R = Math.min(H * 0.43, W * 0.3);
    } else {
      // Sous la recherche et les couches ; plus haut quand la fiche, en bas,
      // prend la place du titre.
      cxRepos = cxSuivi = W / 2; R = Math.min(W * 0.44, H * 0.235);
      cyRepos = H * 0.4; cySuivi = H * 0.33;
    }
    placer();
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

  // Une nouvelle reponse du copilote : le globe tourne vers elle, et
  // s'approche d'autant plus qu'elle est ramassee (le centre de ses avions
  // et de ses lieux, l'ecart le plus grand a ce centre).
  const cadrerSur = (reperes) => {
    if (!reperes.length) return;
    const m = [0, 0, 0];
    for (const v of reperes) { m[0] += v[0]; m[1] += v[1]; m[2] += v[2]; }
    const nm = Math.hypot(m[0], m[1], m[2]);
    if (nm <= 1e-6) return;
    const c = [m[0] / nm, m[1] / nm, m[2] / nm];
    let ouvert = 0;
    for (const v of reperes) {
      const cos = v[0] * c[0] + v[1] * c[1] + v[2] * c[2];
      ouvert = Math.max(ouvert, Math.acos(Math.max(-1, Math.min(1, cos))));
    }
    const z = ouvert > 1.1 ? 1 : Math.max(1, Math.min(5, 0.75 / Math.sin(Math.max(ouvert, 0.03))));
    const versLat = Math.asin(Math.max(-1, Math.min(1, c[2]))) / RAD, versLon = Math.atan2(c[1], c[0]) / RAD;
    if (trajet && trajet.entree) majProche(proches);
    trajet = { de: { lon: vue.lon, lat: vue.lat, zoom }, vers: { lon: versLon, lat: borner(versLat), zoom: z },
      debut: null, duree: calme ? 1 : 2200, entree: false };
    memoire.zoomVoulu = z;
    memoire.camera = false;
    deplace();
  };
  const bandeau = $('.copilote');
  if (!surligne) memoire.surligne = null;
  else {
    const cle = String(surligne.titre) + '|' + surligne.avions.length + '|' + lieux.length;
    if (memoire.surligne !== cle) {
      memoire.surligne = cle;
      // Elle remplace la recherche, le suivi et le timelapse en cours : le
      // bandeau parlerait sinon d'avions qu'on ne voit pas.
      memoire.recherche = null;
      if (mode === 'temps') mode = 'releve';
      if (choisi >= 0) { choisi = -1; memoire.suivi = null; demander(''); }
      cadrerSur([...marquesCopilote.map((i) => vecteur(lat0[i], lon0[i])), ...lieux]);
    }
    const n = marquesCopilote.length;
    bandeau.querySelector('.c-titre').textContent = 'Copilote : « ' + surligne.titre + ' »';
    const parties = [];
    if (surligne.avions.length) {
      parties.push(n ? formater(n) + (n > 1 ? ' avions surlignés, en vol au dernier relevé' : ' avion surligné, en vol au dernier relevé')
        : 'aucun de ses avions n\'est en vol au dernier relevé');
    }
    if (lieux.length) parties.push(formater(lieux.length) + (lieux.length > 1 ? ' lieux marqués' : ' lieu marqué'));
    bandeau.querySelector('.c-detail').textContent = parties.join(', ') + '.';
  }

  majMarques();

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
    // Les aeroports actifs s'allument cote nuit, comme des villes : plus
    // vifs quand le trafic est dense, et seulement une fois le soleil couche.
    if (s && nAero) {
      const img = preparerLueur();
      ctx.globalCompositeOperation = 'lighter';
      for (let k = 0; k < nAero; k++) {
        const X = vAero[k * 3], Y = vAero[k * 3 + 1], Z = vAero[k * 3 + 2];
        if (X * b[6] + Y * b[7] + Z * b[8] <= 0.03) continue;
        const nuit = Math.min(1, (-(X * s[0] + Y * s[1] + Z * s[2]) - 0.02) / 0.12);
        if (nuit <= 0) continue;
        const f = forceAero[k];
        const taille = r * (0.008 + 0.028 * f);
        ctx.globalAlpha = nuit * (0.3 + 0.7 * f);
        const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
        const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
        ctx.drawImage(img, x - taille, y - taille, taille * 2, taille * 2);
      }
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = 'source-over';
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
    // Une recherche ou une reponse du copilote a l'ecran : les autres avions
    // s'effacent, les siens passent par-dessus, a pleine teinte.
    if (enAvant) {
      dessinerAvions(b, r, 0, memoire.recherche ? 0.16 : 0.3);
      dessinerAvions(b, r, 1, 1);
      // Au-dela, les anneaux se chevauchent et cachent les avions.
      if (marques.length <= (memoire.recherche ? 80 : 300)) rendreMarques();
    } else dessinerAvions(b, r, -1, 1);
  };
  // `groupe` : 1 les avions en avant, 0 les autres, -1 tous.
  const dessinerAvions = (b, r, groupe, attenue) => {
    ctx.globalAlpha = 0.45 * attenue;
    for (const g of ordre) {
      ctx.strokeStyle = TEINTES[g];
      ctx.beginPath();
      for (const i of groupes[g]) {
        if (vu[i] && (groupe < 0 || estMarque[i] === groupe)) { ctx.moveTo(tx[i], ty[i]); ctx.lineTo(sx[i], sy[i]); }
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
    ctx.globalAlpha = 0.95 * attenue;
    const tete = Math.max(groupe === 1 ? 3 : 1.4, r / 260);
    const parDm = r / ECHELLE / 10;
    const M = 40;
    // Premier passage : qui merite une silhouette ? Au-dela d'un budget, ce
    // sont les plus grands avions a l'ecran ; les autres restent des points.
    const candidats = [], petits = [];
    histogramme.fill(0);
    for (let i = 0; i < N; i++) {
      if (!vu[i] || (groupe >= 0 && estMarque[i] !== groupe)) continue;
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
    for (const g of ordre) {
      ctx.fillStyle = TEINTES[g];
      ctx.beginPath();
      for (const i of petits) {
        if (teinte[i] !== g) continue;
        const e = env[i];
        const c = e === 0 ? tete : Math.max(groupe === 1 ? 3 : 1.4, Math.abs(e) * parDm * 0.6), m = c / 2;
        ctx.rect(sx[i] - m, sy[i] - m, c, c);
      }
      ctx.fill();
    }
    for (const i of grands) {
      const e = env[i];
      const ae = e < 0 ? -e : e;
      const taille = ae * parDm;
      const x = sx[i], y = sy[i];
      const v = choisirVignette(vignettes[teinte[i]], e < 0, taille);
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

  // -- Les avions et les lieux d'une reponse du copilote ---------------------
  const rendreMarques = () => {
    ctx.save();
    for (const i of marques) {
      if (!vu[i]) continue;
      ctx.fillStyle = TEINTES[teinte[i]];
      ctx.beginPath(); ctx.arc(sx[i], sy[i], 2.6, 0, 2 * Math.PI); ctx.fill();
      ctx.strokeStyle = 'rgba(6,11,16,0.85)';
      ctx.lineWidth = 3.5;
      ctx.beginPath(); ctx.arc(sx[i], sy[i], 7, 0, 2 * Math.PI); ctx.stroke();
      ctx.strokeStyle = '#F2F4F1';
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }
    ctx.restore();
  };
  const rendreLieux = (b, r) => {
    if (!surligneVu || memoire.recherche || !lieux.length) return;
    ctx.save();
    for (const [X, Y, Z] of lieux) {
      if (X * b[6] + Y * b[7] + Z * b[8] <= 0) continue;
      const x = cx + (X * b[0] + Y * b[1] + Z * b[2]) * r;
      const y = cy - (X * b[3] + Y * b[4] + Z * b[5]) * r;
      ctx.fillStyle = '#F08DBB';
      ctx.strokeStyle = 'rgba(6,11,16,0.9)';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x, y - 6); ctx.lineTo(x + 5, y); ctx.lineTo(x, y + 6); ctx.lineTo(x - 5, y);
      ctx.closePath(); ctx.stroke(); ctx.fill();
    }
    ctx.restore();
  };

  // -- Les liaisons les plus frequentees --------------------------------------
  let tc = 0; // l'horloge des cometes et du balayage de la loupe
  const q = [0, 0, 0];
  const rendreRoutes = (b, r) => {
    ctx.save();
    ctx.lineCap = 'round';
    for (const ro of routes) {
      // L'arc, en 40 segments, a son altitude ; cache derriere le globe.
      const trace = new Path2D();
      let ouvert = false;
      for (let k = 0; k <= 40; k++) {
        const rho = pointRoute(ro, k / 40, q);
        const x = (q[0] * b[0] + q[1] * b[1] + q[2] * b[2]) * rho;
        const y = (q[0] * b[3] + q[1] * b[4] + q[2] * b[5]) * rho;
        const ok = !(q[0] * b[6] + q[1] * b[7] + q[2] * b[8] < 0 && x * x + y * y < 1);
        ro.ok[k] = ok ? 1 : 0;
        ro.x[k] = cx + x * r; ro.y[k] = cy - y * r;
        if (!ok) { ouvert = false; continue; }
        if (ouvert) trace.lineTo(ro.x[k], ro.y[k]); else { trace.moveTo(ro.x[k], ro.y[k]); ouvert = true; }
      }
      const f = ro.vols / plusVols;
      ctx.strokeStyle = 'rgba(6,11,16,0.6)';
      ctx.lineWidth = 2.5 + 2.5 * f;
      ctx.stroke(trace);
      ctx.strokeStyle = 'rgba(255,217,160,' + (0.45 + 0.4 * f) + ')';
      ctx.lineWidth = 0.8 + 2 * f;
      ctx.stroke(trace);
      // La comete : une tete claire et une queue qui s'efface.
      const u = (tc / ro.duree + ro.phase) % 1;
      for (let j = 8; j >= 0; j--) {
        const v = u - j * 0.012;
        if (v < 0) continue;
        const rho = pointRoute(ro, v, q);
        if (q[0] * b[6] + q[1] * b[7] + q[2] * b[8] < 0) {
          const x = (q[0] * b[0] + q[1] * b[1] + q[2] * b[2]) * rho, y = (q[0] * b[3] + q[1] * b[4] + q[2] * b[5]) * rho;
          if (x * x + y * y < 1) continue;
        }
        const x = cx + (q[0] * b[0] + q[1] * b[1] + q[2] * b[2]) * rho * r;
        const y = cy - (q[0] * b[3] + q[1] * b[4] + q[2] * b[5]) * rho * r;
        ctx.globalAlpha = j ? 0.5 * (1 - j / 9) : 1;
        ctx.fillStyle = j ? '#FFD9A0' : '#FFFFFF';
        ctx.beginPath(); ctx.arc(x, y, j ? 1.8 * (1 - j / 12) : 2.4, 0, 2 * Math.PI); ctx.fill();
      }
      ctx.globalAlpha = 1;
    }
    ctx.restore();
  };
  const routeProche = (x, y, rayon) => {
    let meilleur = null, d2 = rayon * rayon;
    for (const ro of routes) {
      for (let k = 0; k <= 40; k++) {
        if (!ro.ok[k]) continue;
        const dx = ro.x[k] - x, dy = ro.y[k] - y;
        const d = dx * dx + dy * dy;
        if (d < d2) { d2 = d; meilleur = ro; }
      }
    }
    return meilleur;
  };

  // -- La loupe radar : les indicatifs sous le curseur ----------------------
  const rendreLoupe = () => {
    if (!loupe || !souris || mode === 'temps') return;
    const { x, y } = souris;
    const RL = RAYON_LOUPE;
    ctx.save();
    ctx.beginPath(); ctx.arc(x, y, RL, 0, 2 * Math.PI);
    ctx.fillStyle = 'rgba(4,14,12,0.42)';
    ctx.fill();
    ctx.save();
    ctx.clip();
    // Le balayage : un secteur qui tourne et laisse une trace.
    const angle = ((tc / TOUR_LOUPE) % 1) * 2 * Math.PI;
    for (let k = 0; k < 14; k++) {
      ctx.fillStyle = 'rgba(110,230,160,' + (0.22 * (1 - k / 14)) + ')';
      ctx.beginPath(); ctx.moveTo(x, y);
      ctx.arc(x, y, RL, angle - (k + 1) * 0.06, angle - k * 0.06);
      ctx.closePath(); ctx.fill();
    }
    ctx.strokeStyle = 'rgba(110,230,160,0.2)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.arc(x, y, RL / 3, 0, 2 * Math.PI); ctx.moveTo(x + RL * 2 / 3, y); ctx.arc(x, y, RL * 2 / 3, 0, 2 * Math.PI);
    ctx.moveTo(x - RL, y); ctx.lineTo(x + RL, y); ctx.moveTo(x, y - RL); ctx.lineTo(x, y + RL);
    ctx.stroke();
    ctx.restore();
    ctx.strokeStyle = 'rgba(110,230,160,0.75)';
    ctx.lineWidth = 1.4;
    ctx.beginPath(); ctx.arc(x, y, RL, 0, 2 * Math.PI); ctx.stroke();
    // Les avions dedans, du plus proche au plus loin du centre ; chacun
    // s'allume quand le balayage passe sur lui.
    const dedans = [];
    for (let i = 0; i < N; i++) {
      if (!vu[i]) continue;
      const dx = sx[i] - x, dy = sy[i] - y;
      const d = dx * dx + dy * dy;
      if (d < RL * RL) dedans.push([d, i]);
    }
    dedans.sort((a, b2) => a[0] - b2[0]);
    ctx.font = '600 11px Archivo, sans-serif';
    ctx.textBaseline = 'middle';
    // Les etiquettes ne se chevauchent pas : du centre vers le bord, chacune
    // prend sa place si elle est libre, jusqu'a dix.
    const places = [];
    const libre = (x0, y0, w0) => places.every(([a, b2, w]) => x0 + w0 < a || a + w < x0 || Math.abs(y0 - b2) >= 15);
    dedans.forEach(([, i]) => {
      const a = Math.atan2(sy[i] - y, sx[i] - x);
      const depuis = ((((angle - a) % (2 * Math.PI)) + 2 * Math.PI) % (2 * Math.PI)) / (2 * Math.PI);
      const eclat = 0.35 + 0.65 * Math.pow(1 - depuis, 3);
      ctx.globalAlpha = eclat;
      ctx.fillStyle = '#7EE6A8';
      ctx.fillRect(sx[i] - 1.5, sy[i] - 1.5, 3, 3);
      if (places.length < 10) {
        const texte = (data.ind[i] || ids[i].toUpperCase()) +
          (data.alt[i] >= 0 ? '  FL' + String(Math.round(data.alt[i] / 100)).padStart(3, '0') : '');
        const w = ctx.measureText(texte).width;
        if (!libre(sx[i] + 6, sy[i], w + 6)) return;
        places.push([sx[i] + 6, sy[i], w + 6]);
        ctx.globalAlpha = Math.max(0.6, eclat);
        ctx.strokeStyle = '#7EE6A8';
        ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.arc(sx[i], sy[i], 4, 0, 2 * Math.PI); ctx.stroke();
        ctx.fillStyle = 'rgba(6,11,16,0.75)';
        ctx.fillRect(sx[i] + 6, sy[i] - 7, w + 6, 14);
        ctx.fillStyle = '#CFF5DD';
        ctx.fillText(texte, sx[i] + 9, sy[i]);
      }
    });
    ctx.globalAlpha = 1;
    const compte = dedans.length ? formater(dedans.length) + (dedans.length > 1 ? ' avions' : ' avion') : 'aucun avion';
    ctx.font = '600 12px Archivo, sans-serif';
    ctx.textAlign = 'center';
    ctx.fillStyle = '#CFF5DD';
    ctx.shadowColor = 'rgba(6,11,16,0.95)';
    ctx.shadowBlur = 4;
    ctx.fillText(compte, x, y + RL + 12);
    ctx.restore();
  };

  // -- La vue du cockpit -----------------------------------------------------
  // Depuis l'avion suivi, a son altitude, face a son cap : les autres avions
  // la ou on les verrait, au-dessus ou au-dessous de l'horizon. Geometrie
  // exacte (courbure comprise) ; seuls les angles verticaux sont exageres,
  // sans quoi tout le trafic tiendrait dans une bande de quelques pixels.
  let regard = memoire.regard || 0; // degres, a droite du cap
  const rendreCockpit = () => {
    const i = choisi;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const h1 = Math.max(data.alt[i], 0) * 0.0003048;
    const p = lat[i] * RAD, l = lon[i] * RAD;
    const sp = Math.sin(p), cp = Math.cos(p), sl = Math.sin(l), cl = Math.cos(l);
    const V = [cp * cl, cp * sl, sp];
    const No = [-sp * cl, -sp * sl, cp], Es = [-sl, cl, 0];
    const cap = Math.atan2(capE[i], capN[i]) + regard * RAD;
    const parRad = W / CHAMP;
    const creux = Math.acos(RT / (RT + h1));
    const yH = H * 0.6;
    const hauteurEcran = (eps) => yH - (eps + creux) * parRad * EXAGERATION;
    // Le ciel et le sol, selon la hauteur du soleil au-dessus de l'avion.
    const quand = instant();
    const s = quand ? soleil(quand) : null;
    const jourF = s ? Math.max(0, Math.min(1, ((V[0] * s[0] + V[1] * s[1] + V[2] * s[2]) + 0.08) / 0.2)) : 1;
    const mel = (a, b2) => a.map((v, k) => Math.round(v + (b2[k] - v) * jourF)).join(',');
    const ciel = ctx.createLinearGradient(0, 0, 0, yH);
    ciel.addColorStop(0, 'rgb(' + mel([5, 9, 15], [24, 62, 104]) + ')');
    ciel.addColorStop(1, 'rgb(' + mel([22, 38, 54], [150, 186, 212]) + ')');
    ctx.fillStyle = ciel;
    ctx.fillRect(0, 0, W, yH);
    const sol = ctx.createLinearGradient(0, yH, 0, H);
    sol.addColorStop(0, 'rgb(' + mel([16, 26, 34], [70, 88, 96]) + ')');
    sol.addColorStop(1, 'rgb(' + mel([4, 8, 12], [26, 38, 46]) + ')');
    ctx.fillStyle = sol;
    ctx.fillRect(0, yH, W, H - yH);
    ctx.strokeStyle = 'rgba(242,244,241,0.35)';
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(0, yH); ctx.lineTo(W, yH); ctx.stroke();
    // Le bandeau des caps, en haut.
    ctx.font = '600 12px Archivo, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const capDeg = cap / RAD;
    for (let d = Math.ceil((capDeg - 50) / 10) * 10; d <= capDeg + 50; d += 10) {
      const x = W / 2 + ecart(capDeg, d) * RAD * parRad;
      const n = ((d % 360) + 360) % 360;
      ctx.strokeStyle = 'rgba(242,244,241,0.5)';
      ctx.beginPath(); ctx.moveTo(x, 18); ctx.lineTo(x, n % 30 ? 24 : 30); ctx.stroke();
      if (n % 30 === 0) {
        ctx.fillStyle = '#F2F4F1';
        ctx.fillText({ 0: 'N', 90: 'E', 180: 'S', 270: 'O' }[n] || String(n).padStart(3, '0'), x, 34);
      }
    }
    ctx.fillStyle = '#F08DBB';
    ctx.beginPath(); ctx.moveTo(W / 2, 14); ctx.lineTo(W / 2 - 5, 6); ctx.lineTo(W / 2 + 5, 6); ctx.fill();
    // Les autres avions, du plus loin au plus proche.
    const vus = [];
    const portee = creux + Math.acos(RT / (RT + 14));
    const cosPortee = Math.cos(portee);
    for (let j = 0; j < N; j++) {
      if (j === i) continue;
      const pj = lat[j] * RAD, lj = lon[j] * RAD, cpj = Math.cos(pj);
      const T0 = cpj * Math.cos(lj), T1 = cpj * Math.sin(lj), T2 = Math.sin(pj);
      const d = T0 * V[0] + T1 * V[1] + T2 * V[2];
      if (d < cosPortee) continue;
      const th = Math.acos(Math.min(1, d));
      const h2 = Math.max(data.alt[j], 0) * 0.0003048;
      if (th > creux + Math.acos(RT / (RT + h2))) continue; // sous l'horizon
      const az = Math.atan2(T0 * Es[0] + T1 * Es[1] + T2 * Es[2], T0 * No[0] + T1 * No[1] + T2 * No[2]);
      const al = ecart(cap / RAD, az / RAD) * RAD;
      if (Math.abs(al) > CHAMP / 2 + 0.05) continue;
      const hor = (RT + h2) * Math.sin(th), ver = (RT + h2) * Math.cos(th) - (RT + h1);
      const dist = Math.hypot(hor, ver);
      vus.push([dist, W / 2 + al * parRad, hauteurEcran(Math.atan2(ver, hor)), j, h2 - h1]);
    }
    vus.sort((a, b2) => b2[0] - a[0]);
    const pres = vus.slice(-8);
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    for (const [dist, x, y, j] of vus) {
      const envM = Math.abs(env[j]) / 10 || 30;
      const taille = Math.max(1.6, Math.min(18, envM / 1000 / Math.max(dist, 1) * parRad * 30));
      ctx.globalAlpha = Math.max(0.35, 1 - dist / 900);
      ctx.strokeStyle = ctx.fillStyle = TEINTES[teinte[j]];
      ctx.lineWidth = Math.max(1, taille / 6);
      ctx.beginPath(); ctx.moveTo(x - taille, y); ctx.lineTo(x + taille, y); ctx.stroke();
      ctx.beginPath(); ctx.arc(x, y, Math.max(1.2, taille / 4), 0, 2 * Math.PI); ctx.fill();
    }
    ctx.globalAlpha = 1;
    ctx.font = '600 11px Archivo, sans-serif';
    for (const [dist, x, y, j, dh] of pres) {
      const pieds = Math.round(dh / 0.0003048 / 100) * 100;
      const texte = (data.ind[j] || ids[j].toUpperCase()) + '  ' + formater(Math.round(dist)) + ' km, ' +
        (pieds >= 0 ? '+' : '−') + formater(Math.abs(pieds)) + ' ft';
      ctx.fillStyle = 'rgba(6,11,16,0.7)';
      const w = ctx.measureText(texte).width;
      // Au bord droit, l'etiquette passe a gauche de l'avion.
      const gx = x + w + 24 > W ? x - w - 16 : x + 8;
      ctx.fillRect(gx, y - 15, w + 8, 15);
      ctx.fillStyle = '#F2F4F1';
      ctx.fillText(texte, gx + 4, y - 7.5);
    }
    // La legende, en bas a gauche.
    ctx.font = '600 15px Archivo, sans-serif';
    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = '#F2F4F1';
    ctx.shadowColor = 'rgba(6,11,16,0.9)';
    ctx.shadowBlur = 6;
    const bas = W < 760 ? H * 0.6 + 34 : H - 88;
    ctx.fillText('Depuis ' + (data.ind[i] || ids[i].toUpperCase()) + ', à ' + formater(data.alt[i]) + ' ft, cap ' +
      String(Math.round(((capDeg % 360) + 360) % 360)).padStart(3, '0') + '°', 24, bas);
    ctx.font = '13px Archivo, sans-serif';
    ctx.fillStyle = '#A9B4BC';
    ctx.fillText(formater(vus.length) + (vus.length > 1 ? ' avions' : ' avion') +
      ' au-dessus de l\'horizon dans ce champ de ' + Math.round(CHAMP / RAD) + '°.', 24, bas + 20);
    ctx.fillText('Hauteurs exagérées cinq fois, temps accéléré vingt fois.', 24, bas + 38);
    ctx.fillText('Glissez ou utilisez les flèches pour regarder ailleurs.', 24, bas + 56);
    ctx.shadowBlur = 0;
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
  let cockpit = !!memoire.cockpit && choisi >= 0;
  const rendre = () => {
    if (cockpit) { rendreCockpit(); return; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const r = R * zoom;
    const b = base(vue.lon, vue.lat);
    const quand = instant();
    const s = quand ? soleil(quand) : null;
    fond(b, s, r);
    if (routesVues) rendreRoutes(b, r);
    if (mode === 'temps') rendreTemps(b, r);
    else rendreReleve(b, r);
    rendreLieux(b, r);
    rendreAnneau(b, r);
    if (mode !== 'temps' && choisi >= 0) rendreSuivi(b, r);
    rendreLoupe();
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
    if (carbone) {
      texte += ' Couleur : l\'indice carbone de la compagnie pour ce type d\'avion. 100 est la ' +
        'moyenne de sa catégorie à distance égale ; 90, 10 % de CO₂ en moins par siège-kilomètre.';
    }
    if (routesVues) {
      texte += ' Les arcs relient les ' + routes.length + ' liaisons les plus fréquentées des 7 ' +
        'derniers jours, les deux sens confondus ; leur épaisseur suit le nombre de vols.';
    }
    // Une couche explique ses couleurs ; la ville repere cede la place.
    if (ici.nom && !carbone && !routesVues) {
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
    $('.si-aero').hidden = !nAero || (!data.t && mode !== 'temps');
    proche.hidden = mode === 'temps' || !ici.nom;
    blocPassages.hidden = mode === 'temps' || !passages.length;
    passagesAffiches = null;
    if (mode === 'temps' && cockpit) basculerCockpit(false);
    majCouches();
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
  const boutonComplete = fiche.querySelector('.f-complete');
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
    majCockpit();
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
    if (co2 && co2[choisi] > 0) lignes.push(ligne('Indice carbone', co2[choisi] + ' (100 : moyenne)'));
    lignes.push(ligne('Altitude', alt >= 0 ? formater(alt) + ' ft' : 'inconnue'));
    lignes.push(ligne('Vitesse', data.vit[choisi] + ' kt'));
    lignes.push(ligne('Cap', data.cap[choisi] + '°'));
    if (infos && infos.pays) lignes.push(ligne('Immatriculé en', infos.pays));
    // Decollage et arrivee estimee : en tete, c'est ce qu'on cherche d'abord.
    if (infos && Array.isArray(infos.horaires)) {
      lignes.unshift(...infos.horaires.filter((h) => Array.isArray(h) && h.length === 2)
        .map(([k, v]) => ligne(String(k), String(v))));
    }
    ficheListe.replaceChildren(...lignes.flat());
    boutonComplete.hidden = !(infos && infos.complete);
    let note = 'Altitude, vitesse et cap au dernier relevé.';
    if (infos) {
      note += infos.piste && infos.piste.lon.length > 1
        ? ' En rose, ce vol depuis le relevé de ' + heure(infos.piste.t[0]) +
          ' UTC, à son altitude ; en pointillé, la suite estimée.'
        : ' Pas d\'autre relevé de ce vol dans les dernières 24 heures.';
    }
    ficheNote.textContent = note;
  };

  // L'adresse de la page dit ce que le globe montre (voir liens.py).
  const annoncer = () => {
    window.skytraceLien = Object.assign(window.skytraceLien || {},
      { avion: memoire.suivi || '', cherche: memoire.recherche || '' });
    document.dispatchEvent(new CustomEvent('skytrace:lien'));
  };
  const copierLien = async (e) => {
    const b = e.currentTarget;
    let copie = false;
    try {
      await navigator.clipboard.writeText(window.location.href);
      copie = true;
    } catch (_) { /* refuse par le navigateur : l'adresse reste a copier */ }
    b.textContent = copie ? 'Lien copié' : 'À copier dans la barre d\'adresse';
    setTimeout(() => { b.textContent = 'Copier le lien'; }, 2500);
  };

  const choisir = (i) => {
    choisi = i;
    memoire.suivi = i >= 0 ? ids[i] : null;
    annoncer();
    memoire.camera = i >= 0;
    ficheAffichee = null;
    remplirFiche();
    // Python cherche la fiche et le vol : un rejeu de la page, ou le
    // composant revient avec les memes avions et cet etat restaure.
    // Sans avion, il l'oublie : la fiche complete sous le globe disparait.
    demander(i >= 0 ? ids[i] : '');
    if (i >= 0) deplace();
    sale = true;
  };

  // -- Les couches et le cockpit ---------------------------------------------
  const boutonCarbone = $('.b-carbone'), boutonRoutes = $('.b-routes'), boutonLoupe = $('.b-loupe');
  const boutonCockpit = fiche.querySelector('.f-cockpit');
  const majCouches = () => {
    const co2Vu = carbone && mode !== 'temps';
    teinte = co2Vu ? classeCo2 : classeDe;
    groupes = co2Vu ? groupesCo2 : groupesAlt;
    ordre = co2Vu ? ORDRE_CO2 : ORDRE_ALT;
    $('.t-alt').hidden = co2Vu;
    $('.t-co2').hidden = !co2Vu;
    boutonCarbone.hidden = !aCarbone || mode === 'temps';
    boutonCarbone.setAttribute('aria-pressed', String(carbone));
    boutonRoutes.hidden = !routes.length;
    boutonRoutes.setAttribute('aria-pressed', String(routesVues));
    boutonLoupe.hidden = !finePointe || mode === 'temps';
    boutonLoupe.setAttribute('aria-pressed', String(loupe));
    bandeau.hidden = !surligneVu || !!memoire.recherche;
    majRecherche();
    $('.legende').textContent = mode === 'temps' ? LEGENDE_TEMPS : LEGENDE_RELEVE();
    memoire.carbone = carbone;
    memoire.routes = routesVues;
    memoire.loupe = loupe;
    sale = true;
  };
  // -- Le champ de recherche --------------------------------------------------
  const blocChercher = $('.chercher'), champ = $('.ch-champ'), propositions = $('.ch-liste');
  const blocTrouve = $('.trouve');
  let choixListe = -1, proposes = [];
  const avions = (n) => formater(n) + (n > 1 ? ' avions' : ' avion');
  function majRecherche() {
    const possible = !!societes && mode !== 'temps';
    blocChercher.hidden = !possible;
    const active = possible && !!memoire.recherche;
    blocTrouve.hidden = !active;
    if (!active) return;
    const n = marques.length;
    blocTrouve.querySelector('.t-titre').textContent = memoire.recherche;
    blocTrouve.querySelector('.t-detail').textContent = n
      ? avions(n) + ' en vol au dernier relevé.'
      : 'Aucun avion en vol au dernier relevé ne porte ce nom.';
  }
  const fermerListe = () => {
    propositions.hidden = true;
    champ.setAttribute('aria-expanded', 'false');
    champ.removeAttribute('aria-activedescendant');
    choixListe = -1;
  };
  const marquerChoix = () => {
    [...propositions.children].forEach((li, k) => {
      if (li.getAttribute('role') !== 'option') return;
      li.setAttribute('aria-selected', String(k === choixListe));
      if (k === choixListe) {
        champ.setAttribute('aria-activedescendant', li.id);
        li.scrollIntoView({ block: 'nearest' });
      }
    });
  };
  // Les six noms les plus portes pour cette recherche. Un nom, deux ecritures
  // (« AIR FRANCE », « Air France ») : une seule ligne.
  const nomsDe = (cle) => {
    const vus = new Map();
    motsNoms.forEach((mots, k) => {
      if (!nomCorrespond(mots, cle)) return;
      const plat = mots.join('');
      if (!vus.has(plat) || parNom[k] > parNom[vus.get(plat)]) vus.set(plat, k);
    });
    return [...vus.values()].sort((a, b2) => parNom[b2] - parNom[a]).slice(0, 6);
  };
  const proposer = () => {
    const texte = champ.value.trim(), cle = cleDe(texte);
    proposes = [];
    choixListe = -1;
    champ.removeAttribute('aria-activedescendant');
    if (!cle) { fermerListe(); return; }
    proposes = nomsDe(cle).map((k) => [societes.noms[k][0], societes.noms[k][1], trouver(societes.noms[k][0]).length])
      .sort((a, b2) => b2[2] - a[2]);
    const total = trouver(texte).length;
    if (total && !proposes.some(([, , n]) => n === total)) proposes.unshift([texte, 'tous les noms', total]);
    propositions.replaceChildren(...proposes.map(([nom, genre, n], k) => {
      const li = document.createElement('li');
      li.id = 'ch-' + k;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', 'false');
      const a = document.createElement('span');
      a.className = 'ch-nom';
      a.textContent = nom;
      const b2 = document.createElement('span');
      b2.className = 'ch-info';
      b2.textContent = genre + ', ' + avions(n);
      li.append(a, b2);
      return li;
    }));
    if (!proposes.length) {
      const li = document.createElement('li');
      li.className = 'ch-vide';
      li.textContent = 'Aucun avion en vol ne porte ce nom.';
      propositions.append(li);
    }
    propositions.hidden = false;
    champ.setAttribute('aria-expanded', 'true');
  };
  const rechercher = (texte) => {
    let propre = String(texte || '').trim().slice(0, 60);
    // Un nom couvre a lui seul ce qui est cherche : on l'ecrit comme il se
    // doit, « Air France » et non « airfrance ».
    const cle = cleDe(propre);
    if (cle) {
      const total = trouver(propre).length;
      const k = nomsDe(cle).find((j) => trouver(societes.noms[j][0]).length === total);
      if (k !== undefined) propre = societes.noms[k][0];
    }
    memoire.recherche = cleDe(propre) ? propre : null;
    champ.value = memoire.recherche || '';
    annoncer();
    fermerListe();
    majMarques();
    majCouches();
    if (!enAvant || !memoire.recherche) return;
    // Un seul avion : autant ouvrir sa fiche.
    if (marques.length === 1) { interrompre(); choisir(marques[0]); toile.focus({ preventScroll: true }); return; }
    if (choisi >= 0) choisir(-1);
    cadrerSur(marques.map((i) => vecteur(lat0[i], lon0[i])));
  };
  const toucheRecherche = (e) => {
    // Le champ vit dans un Shadow DOM : la page croit la frappe adressee au
    // composant, et les raccourcis d'une lettre de Streamlit partiraient.
    if (!(e.ctrlKey || e.metaKey)) e.stopPropagation();
    if (e.isComposing) return;
    const n = proposes.length;
    if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && n) {
      e.preventDefault();
      if (propositions.hidden) proposer();
      choixListe = e.key === 'ArrowDown' ? (choixListe + 1) % n : (choixListe <= 0 ? n : choixListe) - 1;
      marquerChoix();
    } else if (e.key === 'Enter') {
      e.preventDefault();
      rechercher(choixListe >= 0 && proposes[choixListe] ? proposes[choixListe][0] : champ.value);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      if (!propositions.hidden) fermerListe(); else rechercher('');
    }
  };
  // L'appui est neutralise (plus bas) : le champ garderait sinon le focus,
  // et sa perte fermerait la liste avant le clic.
  const toucheListe = (e) => {
    const li = e.target.closest('li[role="option"]');
    e.preventDefault();
    const choix = li && proposes[[...propositions.children].indexOf(li)];
    if (choix) rechercher(choix[0]);
  };
  const effacerRecherche = () => { rechercher(''); champ.focus({ preventScroll: true }); };
  // La page s'est rejouee pendant la frappe : le texte reste, et la liste
  // affichee par l'instance precedente est refaite par celle-ci.
  if (champ.getRootNode().activeElement === champ) {
    if (!propositions.hidden) proposer();
  } else {
    champ.value = memoire.recherche || '';
    fermerListe();
  }
  const ecouteursRecherche = [
    [champ, 'input', proposer], [champ, 'focus', proposer], [champ, 'blur', fermerListe],
    [champ, 'keydown', toucheRecherche], [propositions, 'click', toucheListe],
    [propositions, 'pointerdown', (e) => e.preventDefault()],
    [blocTrouve.querySelector('.t-effacer'), 'click', effacerRecherche],
    [blocTrouve.querySelector('.t-lien'), 'click', copierLien],
    [fiche.querySelector('.f-lien'), 'click', copierLien],
  ];
  ecouteursRecherche.forEach(([el, type, f]) => el.addEventListener(type, f));
  // Une recherche lancee depuis la palette (Ctrl K) : voir hall.py.
  const rechercheDemandee = () => {
    const texte = window.skytraceRecherche;
    if (typeof texte !== 'string') return;
    window.skytraceRecherche = null;
    if (mode === 'temps') basculerTemps();
    interrompre();
    rechercher(texte);
  };
  document.addEventListener('skytrace:recherche', rechercheDemandee);

  const majCockpit = () => {
    const possible = choisi >= 0 && mode !== 'temps' && data.alt[choisi] >= 0;
    if (!possible) cockpit = false;
    boutonCockpit.hidden = !possible;
    boutonCockpit.setAttribute('aria-pressed', String(cockpit));
    boutonCockpit.textContent = cockpit ? 'Revenir au globe' : 'Vue du cockpit';
    racine.classList.toggle('cockpit', cockpit);
    memoire.cockpit = cockpit;
    sale = true;
  };
  const basculerCockpit = (etat) => {
    cockpit = typeof etat === 'boolean' ? etat : !cockpit;
    regard = 0;
    bulle.hidden = true;
    majCockpit();
  };
  const clicCockpit = () => basculerCockpit();
  const basculerCarbone = () => { carbone = !carbone; majCouches(); };
  const basculerRoutes = () => { routesVues = !routesVues; majCouches(); };
  const basculerLoupe = () => { loupe = !loupe; if (!loupe) souris = null; majCouches(); };
  const effacerSurligne = () => {
    surligneVu = false;
    memoire.surligne = null; // la meme reponse, redemandee, recadrera le globe
    majMarques();
    majCouches();
    // Python oublie la reponse : le prochain rendu n'en a plus.
    if (setStateValue) setStateValue('surligne_efface', Date.now());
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
        placer();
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
    } else if (!enPause) { avancer(cockpit ? dt / COCKPIT_LENT : dt); sale = true; }
    if (!calme) {
      tc += dt;
      // Les cometes des routes et le balayage de la loupe tournent toujours.
      if ((routesVues && !cockpit) || (loupe && souris)) sale = true;
    }
    if (sale) { rendre(); majHorloge(); majPassages(); sale = false; }
  };

  const cles = $('.cles');
  const coin = $('.coin');
  const redimensionner = new ResizeObserver(() => {
    racine.style.setProperty('--cles', cles.offsetHeight + 'px');
    racine.style.setProperty('--coin', coin.offsetHeight ? coin.offsetHeight + 10 + 'px' : '0px');
    cadrer();
  });
  redimensionner.observe(racine);
  redimensionner.observe(cles);
  redimensionner.observe(coin);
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

  // `surPlace` : le visiteur tire le globe, il le prend ou il en est. Sinon,
  // couper l'arrivee la termine : le globe restait fige cote Pacifique.
  const interrompre = (surPlace) => {
    if (trajet && trajet.entree) {
      majProche(proches);
      if (surPlace !== true) { vue.lon = trajet.vers.lon; vue.lat = trajet.vers.lat; zoom = trajet.vers.zoom; }
    }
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
  // La fiche complete est sous le globe, dans la page : on y descend.
  const voirComplete = () => {
    const cible = document.querySelector('.st-key-fiche_globe');
    if (cible) cible.scrollIntoView({ behavior: calme ? 'auto' : 'smooth', block: 'start' });
  };
  boutonComplete.addEventListener('click', voirComplete);

  const local = (e) => {
    const r = toile.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const surGlobe = (x, y) => (x - cx) ** 2 + (y - cy) ** 2 <= (R * zoom * (1 + RELIEF + 0.04)) ** 2;
  const plusProche = (x, y, rayon) => {
    // Les avions en avant d'abord : les autres, estompes, ne genent pas.
    const devant = enAvant ? plusProcheDe(x, y, rayon, true) : -1;
    return devant >= 0 ? devant : plusProcheDe(x, y, rayon, false);
  };
  const plusProcheDe = (x, y, rayon, enAvantSeuls) => {
    let meilleur = -1, d2 = rayon * rayon;
    for (let i = 0; i < N; i++) {
      if (!vu[i] || (enAvantSeuls && !estMarque[i])) continue;
      const dx = sx[i] - x, dy = sy[i] - y;
      const d = dx * dx + dy * dy;
      if (d < d2) { d2 = d; meilleur = i; }
    }
    return meilleur;
  };

  // Survol : l'avion le plus proche, a dix pixels pres.
  const poserBulle = (x, y, ...enfants) => {
    bulle.replaceChildren(...enfants);
    bulle.classList.toggle('gauche', x > W - 200);
    bulle.style.left = x + 'px';
    bulle.style.top = y + 'px';
    bulle.hidden = false;
  };
  const survol = (x, y) => {
    // La loupe dit deja tout ; le cockpit n'a pas de survol.
    if (cockpit || (loupe && souris)) { bulle.hidden = true; return; }
    // Tout pres d'un arc, l'arc l'emporte sur les avions qui le longent.
    const surArc = routesVues ? routeProche(x, y, 4) : null;
    const i = mode === 'temps' || surArc ? -1 : plusProche(x, y, 10);
    if (i < 0) {
      const ro = surArc || (routesVues ? routeProche(x, y, 7) : null);
      if (!ro) { bulle.hidden = true; return; }
      const titre = document.createElement('b');
      titre.textContent = ro.de + ' – ' + ro.vers;
      poserBulle(x, y, titre, document.createTextNode(formater(ro.vols) + ' vols en 7 jours, dans les deux sens'));
      return;
    }
    const titre = document.createElement('b');
    titre.textContent = data.ind[i] || 'Indicatif inconnu';
    const alt = data.alt[i];
    const typ = data.typ ? data.typ[i] : '';
    let texte = (typ ? typ + ', ' : '') +
      (alt >= 0 ? formater(alt) + ' ft' : 'altitude inconnue') + ', ' + data.vit[i] + ' kt';
    if (carbone) texte += co2[i] ? ', indice carbone ' + co2[i] : ', compagnie non classée';
    const aide = document.createElement('small');
    aide.textContent = i === choisi ? 'Avion suivi' : 'Cliquez pour le suivre';
    poserBulle(x, y, titre, document.createTextNode(texte), aide);
  };

  const appui = (e) => {
    // Ni le clic droit, ni le second doigt d'un pincement ne tirent le globe.
    if (!e.isPrimary || (e.pointerType === 'mouse' && e.button !== 0)) return;
    const [x, y] = local(e);
    if (!cockpit && !surGlobe(x, y)) return;
    // Un simple appui n'arrete pas l'arrivee du globe ; le tirer, si.
    if (trajet && !trajet.entree) interrompre();
    glisse = { x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY, tire: false };
    elan.lon = elan.lat = 0;
    toile.setPointerCapture(e.pointerId);
    bulle.hidden = true;
  };
  const bouge = (e) => {
    if (!glisse) {
      const [x, y] = local(e);
      const dessus = cockpit || surGlobe(x, y);
      toile.style.cursor = dessus ? 'grab' : 'default';
      if (loupe && !cockpit) {
        souris = dessus && e.pointerType === 'mouse' ? { x, y } : null;
        sale = true;
      }
      survol(x, y);
      return;
    }
    if (cockpit) {
      // Dans le cockpit, glisser tourne la tete.
      const dx = e.clientX - glisse.x;
      glisse.x = e.clientX; glisse.y = e.clientY;
      if (!glisse.tire && Math.abs(e.clientX - glisse.x0) < 5) return;
      glisse.tire = true;
      regard = ecart(0, regard - (dx * CHAMP) / W / RAD);
      sale = true;
      return;
    }
    if (!glisse.tire && Math.hypot(e.clientX - glisse.x0, e.clientY - glisse.y0) < 5) return;
    if (!glisse.tire) {
      glisse.tire = true;
      interrompre(true);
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
    if (!glisse || !e.isPrimary) return;
    const clic = !glisse.tire;
    // Lache apres un arret : pas d'elan, le globe reste ou on l'a pose.
    if (!glisse.quand || performance.now() - glisse.quand > 80) elan.lon = elan.lat = 0;
    glisse = null;
    racine.classList.remove('tourne');
    if (toile.hasPointerCapture(e.pointerId)) toile.releasePointerCapture(e.pointerId);
    if (clic && e.type === 'pointerup' && mode !== 'temps' && !cockpit) {
      const [x, y] = local(e);
      // Un doigt est moins precis qu'une souris : la tolerance s'elargit.
      const i = plusProche(x, y, e.pointerType === 'touch' ? 24 : 14);
      if (i >= 0 && i !== choisi) choisir(i);
      else if (i >= 0) { memoire.camera = true; sale = true; }
    }
  };
  const quitter = () => {
    if (!glisse) bulle.hidden = true;
    if (souris) { souris = null; sale = true; }
  };
  const clavier = (e) => {
    if (e.key === 'Escape' && cockpit) { e.preventDefault(); basculerCockpit(false); return; }
    if (e.key === 'Escape' && choisi >= 0) { e.preventDefault(); choisir(-1); return; }
    if (cockpit && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault();
      regard = ecart(0, regard + (e.key === 'ArrowLeft' ? -10 : 10));
      sale = true;
      return;
    }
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
  boutonCarbone.addEventListener('click', basculerCarbone);
  boutonRoutes.addEventListener('click', basculerRoutes);
  boutonLoupe.addEventListener('click', basculerLoupe);
  boutonCockpit.addEventListener('click', clicCockpit);
  bandeau.querySelector('.c-effacer').addEventListener('click', effacerSurligne);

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
    boutonComplete.removeEventListener('click', voirComplete);
    toile.removeEventListener('pointerdown', appui);
    toile.removeEventListener('pointermove', bouge);
    toile.removeEventListener('pointerup', lache);
    toile.removeEventListener('pointercancel', lache);
    toile.removeEventListener('pointerleave', quitter);
    toile.removeEventListener('keydown', clavier);
    boutonCarbone.removeEventListener('click', basculerCarbone);
    boutonRoutes.removeEventListener('click', basculerRoutes);
    boutonLoupe.removeEventListener('click', basculerLoupe);
    boutonCockpit.removeEventListener('click', clicCockpit);
    bandeau.querySelector('.c-effacer').removeEventListener('click', effacerSurligne);
    ecouteursRecherche.forEach(([el, type, f]) => el.removeEventListener(type, f));
    document.removeEventListener('skytrace:recherche', rechercheDemandee);
    memoire.regard = regard;
  };
  instances.set(parentElement, nettoyer);
  if (lien && lien.cherche && choisi < 0) { interrompre(); rechercher(lien.cherche); }
  rechercheDemandee();
  annoncer();
  return nettoyer;
}
