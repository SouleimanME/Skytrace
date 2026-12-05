{#
    Plafonne la memoire de DuckDB quand SKYTRACE_DUCKDB_MEMORY_LIMIT est definie.

    Par defaut DuckDB prend 80 % de la RAM qu'il voit. Dans un conteneur, ce
    chiffre n'a aucun rapport avec le plafond reel : le processus est tue avant
    que DuckDB ne cherche a deborder sur disque, et rien n'est journalise. Un
    plafond explicite le force a deborder, donc a survivre.

    Un hook plutot qu'un reglage du profil : ce DuckDB refuse la valeur `80%`,
    donc le profil ne pourrait pas garder le comportement par defaut quand la
    variable est absente. Ici, sans variable, on ne fait rien.
#}
{% macro plafond_memoire() %}
    {% set limite = env_var('SKYTRACE_DUCKDB_MEMORY_LIMIT', '') %}
    {% if limite %}
        set memory_limit = '{{ limite }}'
    {% else %}
        select 1
    {% endif %}
{% endmacro %}
