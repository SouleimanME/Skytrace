const CLES = __CLES__;

export default function (component) {
  const data = component.data || {};
  const vue = (window.skytraceLien = window.skytraceLien || {});

  // Ce que le lien montrait est amene a l'ecran, et y reste pendant que le
  // haut de la page finit de se remplir, sauf si le visiteur prend la main.
  let minuteur = 0;
  const amener = (selecteur) => {
    const fin = performance.now() + 5000;
    const gestes = ['wheel', 'touchstart', 'pointerdown', 'keydown'];
    let libre = false;
    const lacher = () => { libre = true; };
    gestes.forEach((g) => window.addEventListener(g, lacher, { capture: true, passive: true, once: true }));
    const caler = () => {
      const bloc = document.querySelector(selecteur);
      if (bloc && !libre) bloc.scrollIntoView({ behavior: 'auto', block: 'start' });
      if (!libre && performance.now() < fin) { setTimeout(caler, 300); return; }
      gestes.forEach((g) => window.removeEventListener(g, lacher, { capture: true }));
    };
    caler();
  };

  // L'onglet du lien, une seule fois. Il attend que les onglets soient la.
  if (data.onglet && !vue.ouvert) {
    vue.onglet = data.onglet;
    const fin = performance.now() + 20000;
    const ouvrir = () => {
      const prets = [...document.querySelectorAll('[data-testid="stTabs"] [role="tab"]')]
        .some((t) => t.textContent.trim() === data.onglet);
      if (prets) {
        vue.ouvert = true;
        document.dispatchEvent(new CustomEvent('skytrace:onglet', { detail: data.onglet }));
        amener('[data-testid="stTabs"]');
      } else if (performance.now() < fin) minuteur = setTimeout(ouvrir, 250);
    };
    ouvrir();
  } else {
    // Un avion pose depuis n'est pas sur le globe : sa fiche est dessous.
    if (data.pose && !vue.ouvert) amener('.st-key-fiche_globe');
    vue.ouvert = true;
  }

  const ecrire = () => {
    // Les autres pages ont leur propre adresse.
    if (!document.querySelector('.st-key-ciel')) return;
    const voulu = {
      ...(data.filtres || {}), avion: vue.avion || data.avion, cherche: vue.cherche,
      onglet: vue.onglet === data.premier ? '' : vue.onglet,
    };
    const p = new URLSearchParams(window.location.search);
    for (const cle of CLES) {
      p.delete(cle);
      if (voulu[cle]) p.set(cle, voulu[cle]);
    }
    const suite = p.toString();
    const adresse = window.location.pathname + (suite ? '?' + suite : '') + window.location.hash;
    if (adresse !== window.location.pathname + window.location.search + window.location.hash) {
      window.history.replaceState(window.history.state, '', adresse);
    }
  };
  document.addEventListener('skytrace:lien', ecrire);
  ecrire();
  return () => {
    clearTimeout(minuteur);
    document.removeEventListener('skytrace:lien', ecrire);
  };
}
