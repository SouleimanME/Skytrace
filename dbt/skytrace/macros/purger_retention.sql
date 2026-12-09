{#
    Retire d'une table incrementale ce qui depasse la retention du lac.

    Le lac garde SKYTRACE_RETENTION_DAYS jours (180 par defaut) : les releves
    plus anciens sont supprimes a chaque passage. Les tables incrementales de
    l'entrepot, elles, gardaient tout : l'entrepot est restaure d'un passage
    a l'autre, et chaque ligne ajoutee y restait. Le 9 decembre 2026 la table
    de faits comptait 38,5 millions de positions sur 113 jours, et chaque
    modele qui la relit en entier coutait un peu plus a chaque heure, sans
    plafond. Avec cette purge, l'entrepot suit le lac : sa taille plafonne.

    La borne part du dernier instant de la table, pas de l'horloge : le
    resultat ne depend que des donnees, et un entrepot reconstruit a partir
    du lac donne le meme.
#}
{% macro purger_retention(colonne) %}
    {% set jours = env_var('SKYTRACE_RETENTION_DAYS', '180') | int %}
    delete from {{ this }}
    where {{ colonne }} < (select max({{ colonne }}) from {{ this }}) - interval {{ jours }} day
{% endmacro %}
