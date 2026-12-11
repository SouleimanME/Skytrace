"""La taille reelle des appareils, pour les dessiner a l'echelle sur le globe.

Une table de l'envergure (avions) et du diametre du rotor (helicopteres),
en metres, par code de type OACI (Doc 8643). Ce sont les cotes constructeur
de la version la plus courante, arrondies au dixieme : un 737-800 avec ou
sans ailettes, un 777-300ER, un A350-900. Assez juste pour qu'un A380 se
dessine deux fois plus grand qu'un A320 et sept fois plus grand qu'un
Cessna 172 ; pas une fiche technique.

Elle couvre les types les plus vus dans les releves : environ 97 % des
avions en vol dont le type est connu. Un type absent garde le point neutre
d'avant, plutot qu'une taille devinee.
"""

from __future__ import annotations

#: Envergure en metres, par type OACI.
ENVERGURES: dict[str, float] = {
    # Airbus
    "A318": 34.1, "A319": 35.8, "A320": 35.8, "A321": 35.8,
    "A19N": 35.8, "A20N": 35.8, "A21N": 35.8,
    "A306": 44.8, "A310": 43.9,
    "A332": 60.3, "A333": 60.3, "A338": 64.0, "A339": 64.0,
    "A342": 60.3, "A343": 60.3, "A345": 63.5, "A346": 63.5,
    "A359": 64.8, "A35K": 64.8, "A388": 79.8,
    "BCS1": 35.1, "BCS3": 35.1, "A400": 42.4,
    # Boeing
    "B712": 28.4, "B733": 28.9, "B734": 28.9, "B735": 28.9,
    "B736": 34.3, "B737": 35.8, "B738": 35.8, "B739": 35.8,
    "B37M": 35.9, "B38M": 35.9, "B39M": 35.9, "B3XM": 35.9,
    "B744": 64.4, "B748": 68.4, "B752": 38.1, "B753": 38.1,
    "B762": 47.6, "B763": 47.6, "B764": 51.9,
    "B772": 60.9, "B773": 60.9, "B77L": 64.8, "B77W": 64.8,
    "B778": 71.8, "B779": 71.8,
    "B788": 60.1, "B789": 60.1, "B78X": 60.1,
    "B703": 44.4, "B721": 32.9, "B722": 32.9,
    "MD11": 51.7, "MD82": 32.9, "MD83": 32.9, "MD88": 32.9, "MD90": 32.9,
    "DC10": 50.4,
    # Gros porteurs militaires et cargos
    "C17": 51.7, "C130": 40.4, "C30J": 40.4, "K35R": 39.9, "A124": 73.3,
    "IL76": 50.5, "CN35": 25.8,
    # Regionaux
    "E170": 26.0, "E75L": 26.0, "E75S": 26.0, "E190": 28.7, "E195": 28.7,
    "E290": 33.7, "E295": 35.1, "E135": 20.0, "E145": 20.0, "E45X": 20.0,
    "CRJ1": 21.2, "CRJ2": 21.2, "CRJ7": 23.2, "CRJ9": 24.9, "CRJX": 26.2,
    "AT43": 24.6, "AT45": 24.6, "AT46": 24.6,
    "AT72": 27.1, "AT75": 27.1, "AT76": 27.1,
    "DH8A": 25.9, "DH8B": 25.9, "DH8C": 27.4, "DH8D": 28.4,
    "SF34": 21.4, "SB20": 24.8, "D328": 21.0, "J328": 21.0,
    "B190": 17.7, "SW4": 17.4, "DHC6": 19.8, "L410": 19.5,
    "F70": 28.1, "F100": 28.1, "RJ85": 26.3, "RJ1H": 26.3, "B462": 26.3,
    "SU95": 27.8, "A148": 28.9, "JS41": 18.3, "JS32": 15.9,
    # Turbopropulseurs legers
    "C208": 15.9, "PC12": 16.3, "BE20": 16.6, "BE9L": 15.3, "B350": 17.7,
    "BE30": 16.6, "BE99": 14.0, "C441": 15.0, "TBM7": 12.8, "TBM8": 12.8,
    "TBM9": 12.8, "P180": 14.0, "PC21": 9.1, "TEX2": 10.2,
    "DHC2": 14.6, "DHC3": 17.7,
    # Avions d'affaires
    "PC24": 17.0, "E55P": 16.2, "E50P": 12.3, "E545": 20.0, "E550": 20.0,
    "CL30": 19.5, "CL35": 21.0, "CL60": 19.6, "CL64": 19.6, "CL65": 19.6,
    "GLF4": 23.7, "GLF5": 28.5, "GLF6": 30.4, "GL5T": 28.7, "GLEX": 28.7,
    "GL7T": 31.7, "G280": 19.2, "G150": 16.9, "G200": 17.7, "GALX": 17.7,
    "ASTR": 16.1, "C56X": 17.2, "C68A": 22.0, "C680": 19.4, "C700": 22.0,
    "C750": 19.4, "C25A": 14.3, "C25B": 15.5, "C25C": 15.9, "C25M": 14.3,
    "C525": 14.3, "C510": 13.1, "C501": 14.3, "C550": 15.9, "C560": 16.5,
    "C650": 16.3, "H25B": 15.7, "LJ35": 12.0, "LJ40": 14.6, "LJ45": 14.6,
    "LJ60": 13.4, "F900": 19.3, "F2TH": 19.3, "FA50": 18.9, "FA7X": 26.2,
    "FA8X": 26.3, "FA20": 16.3, "PRM1": 13.6, "BE40": 13.3, "SF50": 11.8,
    "EA50": 11.6, "HDJT": 12.1,
    # Aviation legere
    "C150": 10.2, "C152": 10.2, "C172": 11.0, "C72R": 11.0, "C177": 10.8,
    "C180": 10.9, "C182": 11.0, "C185": 10.9, "C206": 11.0, "T206": 11.0,
    "C207": 11.0, "C210": 11.2, "T210": 11.2, "P210": 11.2,
    "C310": 11.3, "C340": 11.6, "C402": 13.5, "C414": 13.5, "C421": 12.5,
    "P28A": 10.7, "P28B": 10.7, "P28R": 10.8, "PA32": 10.9, "P32R": 10.9,
    "PA34": 11.9, "PA44": 11.8, "PA46": 13.1, "PA31": 12.4, "PA30": 10.9,
    "PA23": 11.3, "PA24": 11.0, "PA22": 9.1, "PA18": 10.7, "PA38": 10.4,
    "SR20": 11.7, "SR22": 11.7, "S22T": 11.7, "DA40": 11.9, "DA42": 13.4,
    "DV20": 10.9, "M20P": 11.0, "BE33": 10.2, "BE35": 10.2, "BE36": 10.2,
    "BE58": 11.5, "BE76": 11.6, "BE23": 10.0, "BE95": 11.5, "BE18": 15.1,
    "AA5": 9.4, "RV6": 7.0, "RV7": 7.6, "RV8": 7.3, "RV9": 8.5,
    "RV12": 8.1, "RV14": 8.3, "COL3": 11.0, "COL4": 11.0, "DC3": 29.0,
    "F5": 8.1, "T38": 7.7, "C82R": 11.0, "C82S": 11.0, "C82T": 11.0,
    "C77R": 10.8, "P46T": 13.1, "E35L": 21.2, "P208": 9.0, "DR40": 8.7,
    "AT8T": 18.0, "P06T": 11.4, "G120": 10.2, "SIRA": 8.6, "TB20": 9.8,
    "C425": 13.5, "RV10": 9.6, "BL8": 9.8, "P212": 14.0, "G115": 10.0,
}  # fmt: skip

#: Diametre du rotor en metres, par type OACI d'helicoptere.
ROTORS: dict[str, float] = {
    "R22": 7.7, "R44": 10.1, "R66": 10.1, "AS50": 10.7, "AS55": 10.7,
    "AS65": 11.9, "EC20": 10.2, "EC30": 10.7, "EC35": 10.2, "EC45": 11.0,
    "H60": 16.4, "B06": 10.2, "B407": 10.7, "B429": 11.0, "B412": 14.0,
    "B212": 14.6, "UH1": 14.6, "H47": 18.3, "S76": 13.4, "A139": 13.8,
    "A169": 12.1, "A109": 11.0, "BK17": 11.0, "H500": 8.0, "MD52": 8.4,
    "H900": 10.3, "S64": 22.0, "KMAX": 14.7, "EN28": 9.8, "B47G": 11.3,
    "S92": 17.2, "G2CA": 7.2,
}  # fmt: skip


def gabarit(type_oaci) -> int:
    """La taille d'un type, en decimetres, codee pour le navigateur.

    Positive : envergure d'un avion. Negative : diametre du rotor d'un
    helicoptere (dessine en disque). Zero : type inconnu, point neutre.
    """
    if not isinstance(type_oaci, str):
        return 0
    cle = type_oaci.strip().upper()
    if cle in ENVERGURES:
        return round(ENVERGURES[cle] * 10)
    if cle in ROTORS:
        return -round(ROTORS[cle] * 10)
    return 0
