{{
    config(
        materialized = "view"
    )
}}

/*
    Les zones qui ont repondu, heure par heure. Grain : une zone, une heure.

    Sans ce fichier, une zone refusee (quota, panne) et une zone ou aucun
    avion ne vole laisseraient la meme trace : aucune position. Ici, la
    premiere n'a pas de ligne, la seconde en a une avec zero appareil.
*/

{%- set artefact = env_var('SKYTRACE_LAKE_URI') ~ '/adsblol_interrogations/**/*.parquet' -%}

with source as (

{% if artefact_present(artefact) %}
    select * from {{ source('raw', 'adsblol_interrogations') }}
    where cast(ingest_date as date) >= current_date - interval 30 day
{% else %}
    select
        cast(null as timestamptz)   as heure,
        cast(null as varchar)       as zone,
        cast(null as timestamptz)   as repondu_at,
        cast(null as integer)       as appareils_recus,
        cast(null as integer)       as appareils_retenus
    where false
{% endif %}

)

select
    date_trunc('hour', heure)   as heure,
    upper(zone)                 as zone,
    repondu_at,
    appareils_recus,
    appareils_retenus
from source
where heure is not null and zone is not null
qualify row_number() over (
    partition by date_trunc('hour', heure), upper(zone) order by repondu_at desc
) = 1
