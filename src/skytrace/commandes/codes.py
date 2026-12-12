"""Les codes de sortie du pipeline, lus par le workflow de collecte."""

# Le workflow de collecte reessaie trois fois, et un reessai n'a de sens que si
# la cause peut disparaitre d'elle-meme. Sans ces codes, il ne voit qu'un
# "non nul" et rejoue tout, y compris ce qui rendra le meme resultat.
#
# Ce que cela a coute quand la distinction manquait : tests/test_codes_de_sortie.py.
CODE_OK = 0
#: Cause susceptible de disparaitre : reseau, 502, delai depasse. Rejouer a un sens.
CODE_ECHEC_PASSAGER = 1
#: Budget OpenSky du jour epuise. Rejouer dans la minute ne le reconstitue pas.
CODE_QUOTA_EPUISE = 2
#: Verdict de qualite rendu sur des donnees deja ecrites. Rejouer rend le meme.
CODE_VERDICT_QUALITE = 3
