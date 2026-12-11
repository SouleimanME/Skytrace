{#
    Borne de reprise de fct_flights : le debut du plus ancien vol qui touche le
    dernier jour. Partagee par le modele (pour choisir ce qu'il recalcule) et
    par son pre_hook (pour effacer exactement ce qui sera recalcule).

    Le pre_hook s'execute apres la compilation du modele : il lit la meme
    table, dans le meme etat, et obtient la meme borne.
#}
{% macro reprise_vols_sql(relation) %}
    select coalesce(min(first_seen), timestamptz '1970-01-01')
    from {{ relation }}
    where last_seen >= (select max(last_seen) from {{ relation }}) - interval 1 day
{% endmacro %}


{#
    Efface toute la fenetre recalculee avant de la reinserer.

    POURQUOI. La strategie delete+insert n'efface que les identifiants
    RECALCULES. Or l'identifiant d'un vol est md5(appareil | debut) : qu'un
    nouveau releve deplace le debut d'un vol, ou en fusionne deux, et
    l'ancienne ligne survit a cote de la nouvelle. Deux vols du meme appareil
    se chevauchent alors, et le test assert_flights_do_not_overlap bloque la
    collecte heure apres heure (11 decembre 2026, de 08:43 a 12:43 UTC).
#}
{% macro vider_reprise_vols() %}
    {% if is_incremental() %}
        delete from {{ this }}
        where first_seen >= ({{ reprise_vols_sql(this) }})
    {% endif %}
{% endmacro %}
