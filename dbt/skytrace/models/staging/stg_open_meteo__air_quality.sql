{{
    config(
        materialized = "view"
    )
}}

/*
    Qualite de l'air horaire, nettoyee et typee.

    Une ligne par (aeroport, heure). On tronque l'horodatage a l'heure
    (par securite : la source est deja horaire) pour garantir la cle de
    jointure avec l'activite aeroportuaire, elle aussi horaire.
*/

with source as (

    select * from {{ source('raw', 'open_meteo_air_quality') }}

),

cleaned as (

    select
        upper(trim(airport_icao))            as airport_icao,
        nullif(trim(airport_iata), '')       as airport_iata,
        latitude,
        longitude,
        date_trunc('hour', measured_at)      as measured_hour,
        nitrogen_dioxide                     as no2_ugm3,
        pm2_5                                as pm25_ugm3,
        pm10                                 as pm10_ugm3,
        ozone                                as ozone_ugm3,
        ingested_at

    from source

)

select *
from cleaned
where airport_icao is not null
  and measured_hour is not null
-- Un fichier par jour, donc pas de doublon attendu. Par precaution, si deux
-- fichiers portaient la meme heure (reprise de l'ancien fichier unique), la
-- mesure la plus recemment ingeree l'emporte.
qualify row_number() over (
    partition by airport_icao, measured_hour
    order by ingested_at desc
) = 1
