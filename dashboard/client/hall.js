export default function () {
  // Installe UNE fois pour toute la page, et jamais desinstalle. Au
  // demarrage a froid, les rejeux successifs pouvaient demonter le
  // composant sans le remonter : le bandeau ne se montrait plus. Les
  // ecouteurs ne touchent que les elements `data-hall`, absents des autres
  // pages : les laisser en place ne coute rien.
  if (window.__skytraceHall) return;
  window.__skytraceHall = true;
  const doc = document;
  const calme = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const doux = () => (calme() ? 'auto' : 'smooth');
  const onglets = () => {
    const bloc = doc.querySelector('[data-testid="stTabs"]');
    return bloc ? [...bloc.querySelectorAll('[role="tab"]')] : [];
  };
  const navigation = (nom) =>
    [...doc.querySelectorAll('[data-testid="stTopNavLink"], [data-testid="stNavLink"]')]
      .find((l) => l.textContent.includes(nom));
  let annonce = null;
  const marquer = () => {
    const actif = onglets().find((t) => t.getAttribute('aria-selected') === 'true');
    const nom = actif ? actif.textContent.trim() : null;
    // L'adresse de la page dit l'onglet ouvert (voir liens.py).
    if (nom && nom !== annonce) {
      annonce = nom;
      window.skytraceLien = Object.assign(window.skytraceLien || {}, { onglet: nom });
      doc.dispatchEvent(new CustomEvent('skytrace:lien'));
    }
    doc.querySelectorAll('.dock a[data-hall="onglet"]').forEach((a) => {
      if (a.dataset.cible !== nom) { a.removeAttribute('aria-current'); return; }
      if (a.getAttribute('aria-current') === 'true') return;
      a.setAttribute('aria-current', 'true');
      // Bandeau trop etroit : la rubrique courante passe en tete, au lieu de
      // rester coupee au bord ou cachee sous le bouton de recherche.
      const dock = a.closest('.dock');
      if (dock.scrollWidth > dock.clientWidth) dock.scrollLeft = Math.max(0, a.offsetLeft - 12);
    });
  };

  // -- Aller a une rubrique : un onglet, une page, le haut, un lien -------
  const aller = (genre, cible, chemin, allure = doux()) => {
    if (genre === 'haut') {
      const haut = doc.querySelector('.st-key-ciel') || doc.querySelector('.block-container');
      if (haut) haut.scrollIntoView({ behavior: doux(), block: 'start' });
      return;
    }
    if (genre === 'avions') {
      // Le globe ecoute ; s'il n'est pas a l'ecran (autre page), il trouvera
      // la demande en arrivant. Le texte reste dans le navigateur.
      window.skytraceRecherche = String(chemin).slice(0, 60);
      doc.dispatchEvent(new CustomEvent('skytrace:recherche'));
      if (doc.querySelector('.st-key-ciel')) aller('haut');
      else { const radar = navigation('Radar'); if (radar) radar.click(); }
      return;
    }
    if (genre === 'lien') {
      window.open(chemin, '_blank', 'noopener,noreferrer');
      return;
    }
    if (genre === 'page') {
      const lien = navigation(cible);
      if (lien) lien.click();
      else window.location.assign(chemin);
      return;
    }
    const onglet = onglets().find((t) => t.textContent.trim() === cible);
    if (!onglet) {
      // Hors de la page Radar, les onglets n'existent pas : on y revient.
      const radar = navigation('Radar');
      if (radar) radar.click();
      return;
    }
    onglet.click();
    marquer();
    const bloc = onglet.closest('[data-testid="stTabs"]');
    requestAnimationFrame(() => bloc.scrollIntoView({ behavior: allure, block: 'start' }));
  };

  doc.addEventListener('skytrace:onglet', (e) => {
    // Arrivee par un lien : on y est tout de suite, sans faire defiler la page.
    aller('onglet', String(e.detail), '#', 'auto');
  });

  // -- Palette --------------------------------------------------------------
  const RUBRIQUES = __RUBRIQUES__;
  const MOTS = __MOTS__;
  const ACTIONS = [
    { nom: 'Revenir au globe', genre: 'haut', voir: 'Le premier écran : les avions du dernier relevé' },
    { nom: 'Copier le lien de cette vue', genre: 'copier',
      voir: 'L\'avion suivi, la recherche, l\'onglet et les filtres en cours' },
    { nom: 'Code source', genre: 'lien', chemin: 'https://github.com/SouleimanME/skytrace',
      voir: 'Le dépôt GitHub du projet, dans un nouvel onglet' },
  ];
  const GENRES = { onglet: 'Onglet', page: 'Page', haut: 'Action', copier: 'Action', lien: 'Lien externe', avions: 'Globe' };
  // NFKD : les accents tombent, et le 2 en indice de CO₂ redevient un 2.
  const plat = (s) => String(s || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const rang = (e, q) => {
    if (!q) return 0;
    const nom = plat(e.nom), voir = plat(e.voir + ' ' + (MOTS[e.nom] || ''));
    if (nom.startsWith(q)) return 1;
    if (nom.includes(q)) return 2;
    if (voir.includes(q)) return 3;
    let j = 0;
    for (const c of nom) if (c === q[j]) j += 1;
    return j === q.length ? 4 : -1;
  };
  const entrees = () => {
    const lues = [...doc.querySelectorAll('.departs a.depart')].map((a) => {
      const voir = a.querySelector('.voir');
      return { nom: a.dataset.cible, genre: a.dataset.hall, chemin: a.getAttribute('href'),
        voir: voir ? voir.textContent : '' };
    });
    return [...(lues.length ? lues : RUBRIQUES), ...ACTIONS];
  };

  let palette = null, champ = null, liste = null, avant = null;
  let toutes = [], visibles = [], choix = 0;
  const surligner = () => {
    choix = Math.max(0, Math.min(choix, visibles.length - 1));
    liste.querySelectorAll('li[role="option"]').forEach((li, i) => {
      li.setAttribute('aria-selected', i === choix ? 'true' : 'false');
    });
    const li = liste.querySelector('#palette-' + choix);
    if (li) {
      champ.setAttribute('aria-activedescendant', li.id);
      li.scrollIntoView({ block: 'nearest' });
    } else champ.removeAttribute('aria-activedescendant');
  };
  const filtrer = () => {
    const texte = champ.value.trim(), q = plat(texte);
    const classees = toutes.map((e, i) => [rang(e, q), i, e]).filter(([r]) => r >= 0);
    // « Dassault », « Air France », « AFR470 » : apres les rubriques dont le
    // nom ou le sujet repond, avant celles qui n'ont que les lettres.
    if (q.length >= 2) {
      classees.push([3.5, 0, { nom: 'Chercher «\u00a0' + texte + '\u00a0»', genre: 'avions', chemin: texte,
        voir: 'Compagnie, constructeur ou numéro de vol, parmi les avions du globe' }]);
    }
    visibles = classees.sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, , e]) => e);
    liste.replaceChildren();
    if (!visibles.length) {
      const li = doc.createElement('li');
      li.className = 'p-vide';
      li.textContent = 'Aucune rubrique ne correspond à « ' + champ.value.trim() + ' ».';
      liste.append(li);
      surligner();
      return;
    }
    visibles.forEach((e, i) => {
      const li = doc.createElement('li');
      li.id = 'palette-' + i;
      li.dataset.i = String(i);
      li.setAttribute('role', 'option');
      const morceaux = [['p-nom', e.nom], ['p-voir', e.voir || ''], ['p-genre', GENRES[e.genre] || '']];
      for (const [classe, texte] of morceaux) {
        const span = doc.createElement('span');
        span.className = classe;
        span.textContent = texte;
        li.append(span);
      }
      liste.append(li);
    });
    surligner();
  };
  const fermer = (rendreFocus = true) => {
    if (!palette || palette.hidden) return;
    palette.hidden = true;
    if (rendreFocus && avant && avant.isConnected && avant.focus) avant.focus({ preventScroll: true });
  };
  const activer = (i) => {
    const e = visibles[i];
    if (!e) return;
    if (e.genre === 'copier') {
      const dire = (texte) => {
        const voir = liste.querySelector('#palette-' + i + ' .p-voir');
        if (voir) voir.textContent = texte;
      };
      navigator.clipboard.writeText(window.location.href).then(
        () => { dire('Lien copié.'); setTimeout(fermer, 900); },
        () => dire('Copie refusée par le navigateur : l\'adresse est dans la barre d\'adresse.'));
      return;
    }
    fermer(false);
    aller(e.genre, e.nom, e.chemin);
  };
  const touches = (e) => {
    const n = Math.max(visibles.length, 1);
    if (e.key === 'ArrowDown') { e.preventDefault(); choix = (choix + 1) % n; surligner(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); choix = (choix - 1 + n) % n; surligner(); }
    else if (e.key === 'Enter') { e.preventDefault(); activer(choix); }
    else if (e.key === 'Escape') { e.preventDefault(); fermer(); }
    else if (e.key === 'Tab') { e.preventDefault(); }
  };
  const construire = () => {
    palette = doc.createElement('div');
    palette.className = 'palette';
    palette.hidden = true;
    palette.setAttribute('role', 'dialog');
    palette.setAttribute('aria-modal', 'true');
    palette.setAttribute('aria-label', 'Aller à une rubrique');
    const boite = doc.createElement('div');
    boite.className = 'palette-boite';
    champ = doc.createElement('input');
    champ.type = 'text';
    champ.autocomplete = 'off';
    champ.spellcheck = false;
    champ.maxLength = 60;
    champ.placeholder = 'Air France, Dassault, carbone, journal…';
    champ.setAttribute('role', 'combobox');
    champ.setAttribute('aria-expanded', 'true');
    champ.setAttribute('aria-controls', 'palette-liste');
    champ.setAttribute('aria-autocomplete', 'list');
    champ.setAttribute('aria-label', 'Rechercher une rubrique, une page ou une compagnie');
    liste = doc.createElement('ul');
    liste.id = 'palette-liste';
    liste.setAttribute('role', 'listbox');
    liste.setAttribute('aria-label', 'Rubriques');
    const pied = doc.createElement('p');
    pied.className = 'palette-pied';
    pied.textContent = 'Flèches pour choisir, Entrée pour ouvrir, Échap pour fermer.';
    boite.append(champ, liste, pied);
    palette.append(boite);
    doc.body.append(palette);
    champ.addEventListener('input', () => { choix = 0; filtrer(); });
    champ.addEventListener('keydown', touches);
    palette.addEventListener('mousedown', (e) => { if (e.target === palette) fermer(); });
    liste.addEventListener('click', (e) => {
      const li = e.target.closest('li[data-i]');
      if (li) activer(Number(li.dataset.i));
    });
    liste.addEventListener('mousemove', (e) => {
      const li = e.target.closest('li[data-i]');
      if (li && Number(li.dataset.i) !== choix) { choix = Number(li.dataset.i); surligner(); }
    });
  };
  const ouvrir = () => {
    if (!palette || !palette.isConnected) construire();
    if (!palette.hidden) return;
    avant = doc.activeElement;
    toutes = entrees();
    champ.value = '';
    choix = 0;
    filtrer();
    palette.hidden = false;
    champ.focus();
  };
  doc.addEventListener('keydown', (e) => {
    // Dans le globe (un Shadow DOM), `target` est le composant entier : la
    // vraie cible est en tete du chemin, sans quoi « / » tape dans son champ
    // ouvrait la palette.
    const vraie = e.composedPath ? e.composedPath()[0] : e.target;
    const cible = vraie && vraie.closest ? vraie : null;
    const ecrit = cible && cible.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && (e.key || '').toLowerCase() === 'k') {
      e.preventDefault();
      if (palette && !palette.hidden) fermer(); else ouvrir();
      return;
    }
    if (e.key === '/' && !ecrit && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      ouvrir();
    }
  }, true);

  const clic = (e) => {
    const a = e.target.closest && e.target.closest('a[data-hall]');
    if (!a) return;
    e.preventDefault();
    e.stopPropagation();
    if (a.dataset.hall === 'palette') { ouvrir(); return; }
    aller(a.dataset.hall, a.dataset.cible, a.getAttribute('href'));
  };
  doc.addEventListener('click', clic, true);

  // Les destinations claquent lettre a lettre la premiere fois que le
  // tableau entre a l'ecran, comme un tableau Solari qui se met a jour.
  const ALPHABET = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
  const claquer = (tableau) => {
    if (tableau.dataset.claque || calme()) return;
    tableau.dataset.claque = '1';
    tableau.querySelectorAll('.dest').forEach((dest, rangDest) => {
      const vrai = dest.textContent;
      const debut = performance.now() + rangDest * 60;
      const duree = 380 + vrai.length * 28;
      const tour = () => {
        const t = performance.now() - debut;
        if (t >= duree) { dest.textContent = vrai; return; }
        const poses = Math.max(0, Math.floor((t / duree) * vrai.length));
        dest.textContent = [...vrai].map((c, j) =>
          j < poses || c === ' ' ? c : ALPHABET[Math.floor(Math.random() * 26)]).join('');
        setTimeout(tour, 45);
      };
      setTimeout(tour, Math.max(0, debut - performance.now()));
    });
  };
  const aLEcran = new IntersectionObserver((entreesVues) => {
    entreesVues.forEach((e) => { if (e.isIntersecting) claquer(e.target); });
  }, { threshold: 0.25 });

  // Le bandeau apparait une fois le tableau passe, disparait au-dessus. La
  // position se lit a chaque defilement : un observateur d'intersection ne
  // voit rien quand une remontee rapide saute le tableau d'un coup.
  let suivi = null;
  const montrer = () => {
    const dock = doc.querySelector('.dock');
    if (!dock) return;
    const tableau = doc.querySelector('.departs');
    const passe = !!tableau && tableau.getBoundingClientRect().bottom < 0;
    dock.classList.toggle('visible', passe);
    dock.toggleAttribute('inert', !passe);
    dock.setAttribute('aria-hidden', passe ? 'false' : 'true');
  };
  let attente = false;
  doc.addEventListener('scroll', () => {
    if (attente) return;
    attente = true;
    requestAnimationFrame(() => { attente = false; montrer(); });
  }, { capture: true, passive: true });
  // Sur Mac, le raccourci affiche s'ecrit avec la touche Commande.
  const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  const accrocher = () => {
    const tableau = doc.querySelector('.departs');
    if (tableau !== suivi) {
      if (suivi) aLEcran.unobserve(suivi);
      suivi = tableau;
      if (tableau) aLEcran.observe(tableau);
    }
    if (mac) {
      doc.querySelectorAll('kbd[data-touche]').forEach((k) => {
        if (k.textContent !== '⌘ K') k.textContent = '⌘ K';
      });
    }
    montrer();
    marquer();
  };
  accrocher();
  setInterval(accrocher, 700);
}
