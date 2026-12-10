{{
    config(
        materialized = "table"
    )
}}

/*
    Indice carbone des compagnies : efficacite estimee, a type d'avion et
    distance comparables.

    Grain : une compagnie x une categorie d'avion (turbopropulseur, jet
    regional, monocouloir, gros porteur), sur tout l'historique retenu.

    L'INDICE. Pour chaque vol, la reference est l'intensite moyenne
    (g CO2 / siege-km) de TOUS les vols de la meme categorie dans la meme
    tranche de 250 km. Indice = CO2 estime / CO2 de reference x 100. A 100, la
    compagnie fait comme la moyenne de sa categorie a distance egale ; a 90,
    10 % de mieux. Sans cette neutralisation, le classement mesurerait la
    longueur des vols (le decollage pese lourd sur un vol court) et la taille
    des avions, pas la sobriete de la flotte.

    CE QUE L'INDICE NE VOIT PAS : le remplissage (on compte des sieges, pas
    des passagers), la configuration propre a chaque compagnie (les sieges
    sont ceux d'une configuration typique), le fret en soute, les carburants
    durables, les trainees de condensation. C'est une efficacite de FLOTTE
    estimee, pas un bilan carbone. `classable` exige 300 vols au moins.
*/

with vols as (

    select
        *,
        floor(distance_km / 250)        as tranche_distance
    from {{ ref('int_vols_co2') }}

),

reference as (

    select
        aircraft_category,
        tranche_distance,
        sum(co2_kg) / sum(seat_km)      as co2_kg_par_siege_km
    from vols
    group by 1, 2

),

-- Denominateur de la couverture : tous les vols complets de passagers de la
-- compagnie, que leur type d'avion soit estimable ou non.
vols_passagers as (

    select
        aircraft.airline_icao,
        count(*)                        as vols_complets
    from {{ ref('fct_flights') }} as flights
    inner join {{ ref('dim_aircraft') }} as aircraft
        on flights.aircraft_icao24 = aircraft.aircraft_icao24
    where flights.statut = 'complet'
      and not flights.en_cours
      and flights.distance_km >= 150
      and aircraft.airline_icao is not null
    group by 1

),

par_compagnie as (

    select
        vols.airline_icao,
        mode(vols.airline_name)                                     as airline_name,
        vols.aircraft_category,
        count(*)                                                    as vols,
        avg(vols.distance_km)                                       as distance_moyenne_km,
        sum(vols.co2_kg) / 1000                                     as co2_tonnes,
        1000 * sum(vols.co2_kg) / sum(vols.seat_km)                 as g_co2_siege_km,
        100 * sum(vols.co2_kg)
            / sum(reference.co2_kg_par_siege_km * vols.seat_km)     as indice_efficacite,
        sum(vols.seat_km * vols.is_new_generation::int)
            / sum(vols.seat_km)                                     as part_nouvelle_generation,
        mode(vols.aircraft_type)                                    as type_principal,
        min(vols.first_seen)                                        as debut,
        max(vols.last_seen)                                         as fin
    from vols
    inner join reference
        on vols.aircraft_category = reference.aircraft_category
       and vols.tranche_distance = reference.tranche_distance
    group by vols.airline_icao, vols.aircraft_category

),

estimes_par_compagnie as (

    select airline_icao, count(*) as vols_estimes
    from vols
    group by 1

)

select
    par_compagnie.*,
    estimes_par_compagnie.vols_estimes::double
        / vols_passagers.vols_complets                              as couverture,
    par_compagnie.vols >= 300                                       as classable
from par_compagnie
inner join estimes_par_compagnie
    on par_compagnie.airline_icao = estimes_par_compagnie.airline_icao
inner join vols_passagers
    on par_compagnie.airline_icao = vols_passagers.airline_icao
