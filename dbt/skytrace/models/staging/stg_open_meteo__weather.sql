{{
    config(
        materialized = "view"
    )
}}

/*
    Meteo horaire des journees inhabituelles, nettoyee et typee.
    Grain : un aeroport, une heure.

    Le fichier n'existe qu'apres le premier ecart documente. Avant, la vue
    est vide mais typee, comme `fct_aircraft_predictions` : un fichier
    absent est un etat normal, pas une erreur qui arreterait tout l'aval.
*/

{%- set artefact = env_var('SKYTRACE_LAKE_URI') ~ '/open_meteo_weather/weather.parquet' -%}

with source as (

{% if artefact_present(artefact) %}
    select * from {{ source('raw', 'open_meteo_weather') }}
{% else %}
    select
        cast(null as bigint)        as airport_id,
        cast(null as varchar)       as airport_icao,
        cast(null as date)          as jour,
        cast(null as timestamptz)   as heure,
        cast(null as integer)       as weather_code,
        cast(null as double)        as precipitation_mm,
        cast(null as double)        as snowfall_cm,
        cast(null as double)        as wind_gusts_kmh,
        cast(null as timestamptz)   as ingested_at
    where false
{% endif %}

)

-- Un couple (aeroport, heure) ecrit deux fois (passage rejoue) n'en fait
-- qu'un : on garde la lecture la plus recente.
select
    cast(airport_id as integer)          as airport_id,
    upper(trim(airport_icao))            as airport_icao,
    jour,
    date_trunc('hour', heure)            as heure,
    weather_code,
    precipitation_mm,
    snowfall_cm,
    wind_gusts_kmh,
    ingested_at
from source
where airport_id is not null and heure is not null
qualify row_number() over (
    partition by airport_id, date_trunc('hour', heure) order by ingested_at desc
) = 1
