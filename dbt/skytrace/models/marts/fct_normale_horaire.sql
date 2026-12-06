{{
    config(
        materialized = "table"
    )
}}

/*
    Ce qui est NORMAL a une heure donnee de la semaine. Grain : une zone
    (le monde, ou un aeroport actif), un jour de semaine, une heure UTC.

    LA QUESTION. Le mode direct dit combien d'avions volent maintenant. Seul,
    ce chiffre ne dit rien : 9 500 avions un samedi a 21 h UTC, est-ce
    beaucoup ? Le trafic a un cycle journalier (la nuit europeenne est le
    jour americain) et hebdomadaire (moins d'affaires le week-end). La
    reference honnete est donc le meme jour de semaine, a la meme heure.

    LA NORMALE : mediane sur les huit dernieres semaines de releves `world`,
    et non moyenne (un jour de greve ne la deplace pas). `bas` et `haut`
    sont les 10e et 90e centiles : la plage habituelle. Huit semaines au
    plus, donc huit valeurs par case, parfois davantage quand des reessais
    ont produit plusieurs releves dans la meme heure : `releves` le dit.

    LES MESURES, identiques a celles du mode direct :
      * monde : appareils en vol (hors sol), positions non perimees ;
      * aeroport : appareils dans le rayon de l'aeroport, au sol ou sous
        l'altitude d'approche (meme definition que
        `fct_airport_daily_deviation`). Un releve sans aucun appareil autour
        d'un aeroport compte pour zero, il n'est pas perdu.

    Seuls les aeroports ACTIFS sont gardes (3 appareils par releve en
    moyenne) : en dessous, une heure normale vaut 0 ou 1 et toute variation
    est du bruit.
*/

{% set semaines = var('normale_semaines', 8) %}

with releves as (

    select distinct snapshot_at
    from {{ ref('fct_aircraft_positions') }}
    where ingestion_region = 'world'
      and snapshot_at > (
          select max(snapshot_at) from {{ ref('fct_aircraft_positions') }}
      ) - interval {{ semaines * 7 }} days

),

monde as (

    select
        positions.snapshot_at,
        count(*) filter (
            where positions.flight_phase <> 'sol' and not positions.is_position_stale
        ) as mesure
    from {{ ref('fct_aircraft_positions') }} as positions
    semi join releves on positions.snapshot_at = releves.snapshot_at
    where positions.ingestion_region = 'world'
    group by positions.snapshot_at

),

presence as (

    select proximite.airport_id, proximite.snapshot_at, count(*) as mesure
    from {{ ref('int_positions_near_airports') }} as proximite
    semi join releves on proximite.snapshot_at = releves.snapshot_at
    group by proximite.airport_id, proximite.snapshot_at

),

actifs as (

    select airport_id
    from presence
    group by airport_id
    having sum(mesure) >= 3 * (select count(*) from releves)

),

grille as (

    select actifs.airport_id, releves.snapshot_at, coalesce(presence.mesure, 0) as mesure
    from actifs
    cross join releves
    left join presence
        on presence.airport_id = actifs.airport_id
       and presence.snapshot_at = releves.snapshot_at

),

mesures as (

    select 'monde' as zone, cast(null as integer) as airport_id, snapshot_at, mesure
    from monde
    union all
    select 'aeroport', airport_id, snapshot_at, mesure
    from grille

),

normales as (

    select
        zone,
        airport_id,
        isodow(timezone('UTC', snapshot_at))                   as jour_semaine,
        hour(timezone('UTC', snapshot_at))                     as heure_utc,
        median(mesure)                                         as normale,
        quantile_cont(mesure, 0.1)                             as bas,
        quantile_cont(mesure, 0.9)                             as haut,
        count(*)                                               as releves
    from mesures
    group by all

)

select
    normales.zone,
    normales.airport_id,
    aeroport.icao_code                                         as airport_icao_code,
    aeroport.iata_code                                         as airport_iata_code,
    aeroport.airport_label,
    aeroport.municipality                                      as airport_municipality,
    aeroport.latitude,
    aeroport.longitude,
    normales.jour_semaine,
    normales.heure_utc,
    round(normales.normale, 1)                                 as normale,
    round(normales.bas, 1)                                     as bas,
    round(normales.haut, 1)                                    as haut,
    normales.releves
from normales
left join {{ ref('dim_airport') }} as aeroport
    on aeroport.airport_id = normales.airport_id
