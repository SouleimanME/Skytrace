"""Les pays d'immatriculation en francais.

OpenSky deduit le pays de l'adresse OACI 24 bits et le nomme en anglais, avec
les intitules de l'OACI (« Republic of Korea »). Un pays absent de la table
garde son nom d'origine : mieux vaut un nom anglais qu'un trou.
"""

from __future__ import annotations

import unicodedata

_NOMS = """
Afghanistan=Afghanistan|Albania=Albanie|Algeria=Algérie|Andorra=Andorre|Angola=Angola
Antigua and Barbuda=Antigua-et-Barbuda|Argentina=Argentine|Armenia=Arménie|Aruba=Aruba
Australia=Australie|Austria=Autriche|Azerbaijan=Azerbaïdjan|Bahamas=Bahamas|Bahrain=Bahreïn
Bangladesh=Bangladesh|Barbados=Barbade|Belarus=Biélorussie|Belgium=Belgique|Belize=Belize
Benin=Bénin|Bermuda=Bermudes|Bhutan=Bhoutan|Bolivia=Bolivie
Bosnia and Herzegovina=Bosnie-Herzégovine|Botswana=Botswana|Brazil=Brésil
Brunei Darussalam=Brunei|Brunei=Brunei|Bulgaria=Bulgarie|Burkina Faso=Burkina Faso
Burundi=Burundi|Cambodia=Cambodge|Cameroon=Cameroun|Canada=Canada|Cape Verde=Cap-Vert
Cayman Islands=Îles Caïmans|Central African Republic=République centrafricaine|Chad=Tchad
Chile=Chili|China=Chine|Colombia=Colombie|Comoros=Comores|Congo=Congo
Cook Islands=Îles Cook|Costa Rica=Costa Rica|Croatia=Croatie|Cuba=Cuba|Cyprus=Chypre
Czech Republic=Tchéquie|Czechia=Tchéquie|Côte d'Ivoire=Côte d'Ivoire|Cote d'Ivoire=Côte d'Ivoire
Democratic People's Republic of Korea=Corée du Nord
Democratic Republic of the Congo=République démocratique du Congo|Denmark=Danemark
Djibouti=Djibouti|Dominica=Dominique|Dominican Republic=République dominicaine
Ecuador=Équateur|Egypt=Égypte|El Salvador=Salvador|Equatorial Guinea=Guinée équatoriale
Eritrea=Érythrée|Estonia=Estonie|Eswatini=Eswatini|Swaziland=Eswatini|Ethiopia=Éthiopie
Fiji=Fidji|Finland=Finlande|France=France|Gabon=Gabon|Gambia=Gambie|Georgia=Géorgie
Germany=Allemagne|Ghana=Ghana|Greece=Grèce|Grenada=Grenade|Guatemala=Guatemala
Guinea=Guinée|Guinea-Bissau=Guinée-Bissau|Guyana=Guyana|Haiti=Haïti|Honduras=Honduras
Hong Kong=Hong Kong|Hungary=Hongrie|Iceland=Islande|India=Inde|Indonesia=Indonésie
Iraq=Irak|Ireland=Irlande|Islamic Republic of Iran=Iran|Iran=Iran
Iran, Islamic Republic of=Iran|Israel=Israël|Italy=Italie|Jamaica=Jamaïque|Japan=Japon
Jordan=Jordanie|Kazakhstan=Kazakhstan|Kenya=Kenya|Kingdom of the Netherlands=Pays-Bas
Netherlands=Pays-Bas|Kiribati=Kiribati|Kuwait=Koweït|Kyrgyzstan=Kirghizistan
Lao People's Democratic Republic=Laos|Latvia=Lettonie|Lebanon=Liban|Lesotho=Lesotho
Liberia=Liberia|Libyan Arab Jamahiriya=Libye|Libya=Libye|Lithuania=Lituanie
Luxembourg=Luxembourg|Madagascar=Madagascar|Malawi=Malawi|Malaysia=Malaisie
Maldives=Maldives|Mali=Mali|Malta=Malte|Marshall Islands=Îles Marshall
Mauritania=Mauritanie|Mauritius=Maurice|Mexico=Mexique|Monaco=Monaco|Mongolia=Mongolie
Micronesia, Federated States of=Micronésie|Federated States of Micronesia=Micronésie
Montenegro=Monténégro|Morocco=Maroc|Mozambique=Mozambique|Myanmar=Birmanie
Namibia=Namibie|Nauru=Nauru|Nepal=Népal|New Zealand=Nouvelle-Zélande|Nicaragua=Nicaragua
Niger=Niger|Nigeria=Nigeria|Norway=Norvège|Oman=Oman|Pakistan=Pakistan|Palau=Palaos
Panama=Panama|Papua New Guinea=Papouasie-Nouvelle-Guinée|Paraguay=Paraguay|Peru=Pérou
Philippines=Philippines|Poland=Pologne|Portugal=Portugal|Qatar=Qatar
Republic of Korea=Corée du Sud|South Korea=Corée du Sud|Republic of Moldova=Moldavie
Moldova=Moldavie|Romania=Roumanie|Russian Federation=Russie|Russia=Russie|Rwanda=Rwanda
Saint Lucia=Sainte-Lucie|Saint Kitts and Nevis=Saint-Christophe-et-Niévès
Saint Vincent and the Grenadines=Saint-Vincent-et-les-Grenadines|Samoa=Samoa
San Marino=Saint-Marin|Sao Tome and Principe=Sao Tomé-et-Principe|Saudi Arabia=Arabie saoudite
Senegal=Sénégal|Serbia=Serbie|Seychelles=Seychelles|Sierra Leone=Sierra Leone
Singapore=Singapour|Slovakia=Slovaquie|Slovenia=Slovénie|Solomon Islands=Îles Salomon
Somalia=Somalie|South Africa=Afrique du Sud|South Sudan=Soudan du Sud|Spain=Espagne
Sri Lanka=Sri Lanka|Sudan=Soudan|Suriname=Suriname|Sweden=Suède|Switzerland=Suisse
Syrian Arab Republic=Syrie|Syria=Syrie|Taiwan=Taïwan|Tajikistan=Tadjikistan
Thailand=Thaïlande|The former Yugoslav Republic of Macedonia=Macédoine du Nord
North Macedonia=Macédoine du Nord|Togo=Togo|Tonga=Tonga
Trinidad and Tobago=Trinité-et-Tobago|Tunisia=Tunisie|Turkey=Turquie
Turkmenistan=Turkménistan|Uganda=Ouganda|Ukraine=Ukraine
United Arab Emirates=Émirats arabes unis|United Kingdom=Royaume-Uni
United Republic of Tanzania=Tanzanie|Tanzania=Tanzanie|United States=États-Unis
Uruguay=Uruguay|Uzbekistan=Ouzbékistan|Vanuatu=Vanuatu|Venezuela=Venezuela
Viet Nam=Viêt Nam|Vietnam=Viêt Nam|Yemen=Yémen|Zambia=Zambie|Zimbabwe=Zimbabwe
ICAO1=Adresse provisoire de l'OACI|ICAO2=Adresse provisoire de l'OACI
"""

FRANCAIS: dict[str, str] = dict(
    paire.split("=", 1) for ligne in _NOMS.strip().splitlines() for paire in ligne.split("|")
)


def en_francais(nom) -> str | None:
    """« Germany » -> « Allemagne » ; un nom inconnu reste tel quel, un vide vaut None."""
    if not isinstance(nom, str) or not nom.strip():
        return None
    return FRANCAIS.get(nom.strip(), nom.strip())


def cle_de_tri(nom) -> str:
    """L'ordre alphabetique francais : « États-Unis » se range a E, pas apres Z."""
    plat = unicodedata.normalize("NFKD", en_francais(nom) or "")
    return "".join(c for c in plat if not unicodedata.combining(c)).lower()
