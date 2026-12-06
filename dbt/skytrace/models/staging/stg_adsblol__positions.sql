{{
    config(
        materialized = "view"
    )
}}

/*
    Releve ouvert adsb.lol, nettoye et type. Grain : un appareil, un releve.

    Les appareils confidentiels (FAA LADD et PIA) et les positions perimees
    sont retires des l'ingestion (src/skytrace/ingestion/adsblol.py) : ce
    qui n'a jamais ete ecrit ne peut pas fuir par une table ouverte.

    Seuls les 30 derniers jours sont lus. Le filtre porte sur `ingest_date`,
    colonne de PARTITION Hive : DuckDB n'ouvre que les fichiers concernes,
    et la lecture ne grossit pas avec l'anciennete du lac.

    Avant le premier releve, la vue est vide mais typee : un fichier absent
    est un etat normal, pas une erreur qui arreterait tout l'aval.
*/

{%- set artefact = env_var('SKYTRACE_LAKE_URI') ~ '/adsblol/**/*.parquet' -%}

with source as (

{% if artefact_present(artefact) %}
    select * from {{ source('raw', 'adsblol_positions') }}
    where cast(ingest_date as date) >= current_date - interval 30 day
{% else %}
    select
        cast(null as timestamptz)   as snapshot_at,
        cast(null as varchar)       as zone,
        cast(null as varchar)       as hex,
        cast(null as varchar)       as callsign,
        cast(null as varchar)       as registration,
        cast(null as varchar)       as type_code,
        cast(null as double)        as latitude,
        cast(null as double)        as longitude,
        cast(null as integer)       as altitude_ft,
        cast(null as boolean)       as au_sol,
        cast(null as double)        as vitesse_kt,
        cast(null as double)        as cap_deg,
        cast(null as varchar)       as source_position,
        cast(null as double)        as distance_nm,
        cast(null as timestamptz)   as ingested_at
    where false
{% endif %}

)

-- Un releve rejoue (meme heure ecrite deux fois) n'en fait qu'un : on garde
-- la lecture la plus recente de chaque appareil.
select
    date_trunc('hour', ingested_at)     as heure,
    snapshot_at,
    upper(zone)                         as zone,
    lower(hex)                          as hex,
    nullif(trim(callsign), '')          as callsign,
    nullif(trim(registration), '')      as registration,
    nullif(trim(type_code), '')         as type_code,
    latitude,
    longitude,
    altitude_ft,
    coalesce(au_sol, false)             as au_sol,
    vitesse_kt,
    cap_deg,
    source_position,
    distance_nm,
    ingested_at
from source
where hex is not null
  and ingested_at is not null
  and latitude between -90 and 90
  and longitude between -180 and 180
qualify row_number() over (
    partition by lower(hex), date_trunc('hour', ingested_at) order by ingested_at desc
) = 1
