// Streamlit rappelle le composant quand ses donnees changent sans nettoyer
// l'appel precedent : on arrete soi-meme l'observateur et le minuteur.
let precedente = null;

export default function (component) {
  const { data, setStateValue } = component;
  if (precedente) { precedente(); precedente = null; }
  const app = document.querySelector('.stApp');
  if (!app) return;
  const lire = () => {
    const rgb = (getComputedStyle(app).backgroundColor.match(/[0-9]+/g) || [255, 255, 255])
      .slice(0, 3).map(Number);
    const luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
    return luminance < 128 ? 'dark' : 'light';
  };
  let dernier = null;
  const accorder = () => {
    const mode = lire();
    document.documentElement.dataset.skytrace = mode;
    if (mode !== data.serveur && mode !== dernier) {
      dernier = mode;
      setStateValue('theme', mode);
    }
  };
  accorder();
  // Le changement de theme remplace la classe d'Emotion sur .stApp ; le
  // minuteur rattrape un changement qui passerait par un autre chemin.
  const observateur = new MutationObserver(accorder);
  observateur.observe(app, { attributes: true, attributeFilter: ['class', 'style'] });
  const minuteur = setInterval(accorder, 1000);
  const nettoyer = () => { observateur.disconnect(); clearInterval(minuteur); };
  precedente = nettoyer;
  return () => { nettoyer(); if (precedente === nettoyer) precedente = null; };
}
