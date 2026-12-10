{{
    config(
        materialized = "view"
    )
}}

/*
    CO2 estime de chaque vol de ligne complet, methode EMEP/EEA.

    Grain : un vol. Retenus : les vols COMPLETS (depart et arrivee connus,
    donc la distance), d'une compagnie de passagers, sur un type d'avion de
    `types_avions`, de 150 km au moins.

    Carburant = cycle LTO du type + phase CCD interpolee lineairement a la
    distance orthodromique, entre les deux distances tabulees qui l'encadrent.
    Un vol plus long que la derniere distance tabulee pour son type n'a pas
    de segment : il est ecarte plutot qu'extrapole (c'est en general un vol
    mal reconstitue). CO2 = 3,15 kg par kg de kerosene, valeur du guide.
*/

with vols as (

    select
        flights.flight_id,
        flights.first_seen,
        flights.last_seen,
        flights.distance_km,
        flights.distance_km / 1.852     as distance_nm,
        aircraft.aircraft_type,
        aircraft.airline_icao,
        aircraft.airline_name
    from {{ ref('fct_flights') }} as flights
    inner join {{ ref('dim_aircraft') }} as aircraft
        on flights.aircraft_icao24 = aircraft.aircraft_icao24
    where flights.statut = 'complet'
      and not flights.en_cours
      and flights.distance_km >= 150
      and aircraft.airline_icao is not null
      and aircraft.airline_icao not in (select airline_icao from {{ ref('compagnies_fret') }})

),

carburant as (

    select * from {{ ref('stg_eea__carburant') }}

),

lto as (

    select aircraft_type, fuel_kg as lto_kg
    from carburant
    where phase = 'LTO'
    qualify row_number() over (partition by aircraft_type order by fuel_kg) = 1

),

-- Segments [distance precedente, distance] de la phase CCD, en partant de 0.
segments as (

    select
        aircraft_type,
        coalesce(lag(distance_nm) over par_type, 0)    as nm_debut,
        coalesce(lag(fuel_kg) over par_type, 0)        as kg_debut,
        distance_nm                                    as nm_fin,
        fuel_kg                                        as kg_fin
    from carburant
    where phase = 'CCD'
    window par_type as (partition by aircraft_type order by distance_nm)

),

estimes as (

    select
        vols.*,
        types.sieges                                    as seats,
        types.categorie                                 as aircraft_category,
        types.nouvelle_generation                       as is_new_generation,
        lto.lto_kg
            + segments.kg_debut
            + (vols.distance_nm - segments.nm_debut)
              * (segments.kg_fin - segments.kg_debut)
              / (segments.nm_fin - segments.nm_debut)  as fuel_kg
    from vols
    inner join {{ ref('types_avions') }} as types
        on vols.aircraft_type = types.type
    inner join lto
        on vols.aircraft_type = lto.aircraft_type
    inner join segments
        on vols.aircraft_type = segments.aircraft_type
       and vols.distance_nm > segments.nm_debut
       and vols.distance_nm <= segments.nm_fin

)

select
    *,
    3.15 * fuel_kg              as co2_kg,
    seats * distance_km         as seat_km
from estimes
