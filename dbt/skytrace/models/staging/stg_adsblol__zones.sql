{{
    config(
        materialized = "view"
    )
}}

/*
    Les vingt zones du releve ouvert : un cercle de 250 milles nautiques
    autour d'un grand aeroport. Le referentiel est ecrit par l'ingestion,
    qui seule sait ce qu'elle a interroge.
*/

{%- set artefact = env_var('SKYTRACE_LAKE_URI') ~ '/adsblol_zones/zones.parquet' -%}

with source as (

{% if artefact_present(artefact) %}
    select * from {{ source('raw', 'adsblol_zones') }}
{% else %}
    select
        cast(null as varchar) as zone,
        cast(null as varchar) as nom,
        cast(null as varchar) as continent,
        cast(null as double)  as latitude,
        cast(null as double)  as longitude,
        cast(null as bigint)  as rayon_nm
    where false
{% endif %}

)

select
    upper(zone)                 as zone,
    nom,
    continent,
    latitude,
    longitude,
    cast(rayon_nm as integer)   as rayon_nm
from source
where zone is not null
