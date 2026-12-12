"""Chercher une compagnie, un exploitant ou un constructeur par son nom.

LA REGLE, la meme en Python (la carte) et en JavaScript (le globe, voir
`ciel.JS`) : on compare sans accents, sans majuscules, sans espaces ni
ponctuation, et la recherche doit commencer un mot du nom. « AirFrance » trouve
« Air France », « dassault » trouve « Dassault Aviation » et « Avions Marcel
Dassault » ; « ana » ne trouve pas « Canada ».

Deux raccourcis de connaisseur, sur l'indicatif du vol : les trois lettres
OACI d'une compagnie (AFR), et un numero de vol (AFR47).

Securite : le texte cherche ne quitte jamais la memoire. Il est compare a des
noms deja lus, jamais ecrit dans une requete SQL, une URL ou du HTML.
"""

from __future__ import annotations

import re
import unicodedata

import pandas as pd

#: Plus court, tout correspond ; plus long, ce n'est plus un nom.
LONGUEUR_MIN, LONGUEUR_MAX = 2, 60

#: Les colonnes ou l'on cherche, et ce que chacune dit du nom trouve. La
#: compagnie du VOL (lue dans l'indicatif) passe avant celle du registre.
ROLES = {
    "compagnie_du_vol": "compagnie",
    "airline_name": "compagnie",
    "operator": "exploitant",
    "manufacturer": "constructeur",
}

_SEPARATEURS = re.compile(r"[^a-z0-9]+")
_CODE_OACI = re.compile(r"[a-z]{3}")
_INDICATIF_DE_LIGNE = re.compile(r"([A-Z]{3})[0-9]")


def _mots(texte) -> list[str]:
    if not isinstance(texte, str):
        return []
    plat = unicodedata.normalize("NFKD", texte)
    plat = "".join(c for c in plat if not unicodedata.combining(c)).lower()
    return [mot for mot in _SEPARATEURS.split(plat) if mot]


def normaliser(texte) -> str:
    """« Air France » et « AIR-FRANCE » donnent tous deux « airfrance »."""
    return "".join(_mots(texte))


def _cle(cherche) -> str | None:
    cle = normaliser(cherche[:LONGUEUR_MAX]) if isinstance(cherche, str) else ""
    return cle if len(cle) >= LONGUEUR_MIN else None


def _nom_correspond(nom, cle: str) -> bool:
    mots = _mots(nom)
    return any("".join(mots[i:]).startswith(cle) for i in range(len(mots)))


def correspond(nom, cherche) -> bool:
    """Le nom contient-il, au debut d'un mot, ce qui est cherche ?"""
    cle = _cle(cherche)
    return cle is not None and _nom_correspond(nom, cle)


def _cherche_un_vol(cle: str) -> bool:
    return bool(_CODE_OACI.fullmatch(cle)) or (len(cle) >= 3 and any(c.isdigit() for c in cle))


def compagnies_du_vol(indicatifs: pd.Series, noms: dict[str, str]) -> pd.Series:
    """La compagnie de chaque vol, d'apres les trois lettres OACI de son indicatif."""

    def une(indicatif) -> str | None:
        if not isinstance(indicatif, str):
            return None
        trouve = _INDICATIF_DE_LIGNE.match(indicatif.strip())
        return noms.get(trouve.group(1)) if trouve else None

    return indicatifs.map(une).astype(object)


def masque(positions: pd.DataFrame, cherche) -> pd.Series:
    """Les lignes dont un nom, ou l'indicatif, correspond a la recherche."""
    retenues = pd.Series(False, index=positions.index)
    cle = _cle(cherche)
    if cle is None:
        return retenues
    for colonne in ROLES:
        if colonne in positions:
            # Par nom distinct : quelques centaines de noms pour dix mille avions.
            bons = {n for n in positions[colonne].dropna().unique() if _nom_correspond(n, cle)}
            retenues |= positions[colonne].isin(bons)
    if _cherche_un_vol(cle) and "callsign" in positions:
        indicatifs = positions["callsign"].fillna("").astype(str).str.strip().str.lower()
        retenues |= indicatifs.str.startswith(cle)
    return retenues


def noms_presents(positions: pd.DataFrame) -> dict[str, str]:
    """Nom -> role, du plus frequent au plus rare, sans doublon d'ecriture.

    « AIR FRANCE » et « Air France » sont le meme nom : on garde l'ecriture la
    plus courante, et le premier role dans l'ordre de ROLES.
    """
    total: dict[str, int] = {}
    ecriture: dict[str, tuple[int, str]] = {}
    role: dict[str, str] = {}
    for colonne, genre in ROLES.items():
        if colonne not in positions:
            continue
        for nom, n in positions[colonne].dropna().value_counts().items():
            cle = normaliser(nom)
            if len(cle) < LONGUEUR_MIN:
                continue
            total[cle] = total.get(cle, 0) + int(n)
            if n > ecriture.get(cle, (0, ""))[0]:
                ecriture[cle] = (int(n), str(nom))
            role.setdefault(cle, genre)
    ordre = sorted(total, key=lambda c: (-total[c], c))
    return {ecriture[c][1]: role[c] for c in ordre}


def index_des_noms(positions: pd.DataFrame) -> dict | None:
    """Les noms de chaque avion, pour que le globe cherche sans le serveur.

    `noms` : [nom, role] distincts. `lots` : les groupes de noms distincts
    (les memes reviennent pour des milliers d'avions). `qui[i]` : le lot de
    l'avion i. Dix mille avions tiennent ainsi en quelques dizaines de ko.
    """
    colonnes = [c for c in ROLES if c in positions]
    if not colonnes or positions.empty:
        return None
    noms: dict[str, int] = {}
    roles: list[str] = []
    lots: dict[tuple[int, ...], int] = {}
    qui: list[int] = []
    for ligne in positions[colonnes].itertuples(index=False, name=None):
        lot: list[int] = []
        for colonne, valeur in zip(colonnes, ligne, strict=True):
            nom = valeur.strip()[:64] if isinstance(valeur, str) else ""
            if not nom:
                continue
            if nom not in noms:
                noms[nom] = len(noms)
                roles.append(ROLES[colonne])
            if noms[nom] not in lot:
                lot.append(noms[nom])
        qui.append(lots.setdefault(tuple(lot), len(lots)))
    return {
        "noms": [[nom, roles[k]] for nom, k in noms.items()],
        "lots": [list(lot) for lot in lots],
        "qui": qui,
    }
