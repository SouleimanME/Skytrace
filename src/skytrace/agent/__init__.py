"""Couche agent de SkyTrace : interroger l'entrepot en langage naturel.

Le pipeline produit un entrepot propre, teste et documente. Cette couche le
rend interrogeable par un agent Claude, sans rien lui ceder de ses garanties :

    sql.py         bac a sable SQL (lecture seule, sans acces fichier, borne)
    isole.py       la requete, dans un processus a part, borne et sans les cles
    catalog.py     description des marts, tiree de DuckDB et de la doc dbt
    tools.py       les outils exposes a l'agent, et leurs artefacts
    prompts.py     la consigne systeme, et ce qu'elle interdit
    loop.py        la boucle agent (Messages API + outils), en evenements
    briefing.py    le briefing horaire : faits calcules, redaction par Claude
    journal.py     le Journal du ciel : une edition par jour, chiffres verifies
    lecture.py     « Expliquer ce graphique » : trois lignes sur les donnees de la figure
    quota.py       garde-fous de cout pour un deploiement public
    evals.py       jeu d'evaluation : l'agent est note contre le SQL de reference
    mcp_server.py  les memes outils, exposes en serveur MCP

Le principe qui traverse le tout : le modele REDIGE, il ne CALCULE pas.
Chaque chiffre d'une reponse sort d'une requete executee, visible et
rejouable.
"""
