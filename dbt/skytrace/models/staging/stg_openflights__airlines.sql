{{
    config(
        materialized = "view"
    )
}}

/*
    Referentiel compagnies OpenFlights, typé et restreint.

    Grain : un code OACI de compagnie (3 lettres) - c'est le prefixe des
    indicatifs de vol. On ecarte les lignes sans code OACI valide et on
    deduplique en privilegiant les compagnies actives.

    OpenFlights n'est plus tenu a jour : quelques codes portent un nom
    perime ou celui d'une autre compagnie (TGW s'appelle encore Tiger
    Airways, Scoot depuis 2017). Le seed `noms_compagnies` les corrige, une
    ligne et un motif par correction, et ajoute les codes qu'OpenFlights
    ignore.
*/

with source as (

    select * from {{ source('raw', 'openflights_airlines') }}

),

typed as (

    select
        nullif(upper(trim(icao)), '')       as airline_icao,
        nullif(trim(name), '')              as airline_name,
        nullif(upper(trim(iata)), '')       as airline_iata,
        nullif(trim(country), '')           as country,
        coalesce(trim(active), '') = 'Y'    as is_active

    from source

),

corrections as (

    select * from {{ ref('noms_compagnies') }}

),

openflights as (

    select
        typed.airline_icao,
        coalesce(corrections.airline_name, typed.airline_name)  as airline_name,
        typed.airline_iata,
        typed.country,
        -- Un nom corrige est celui d'une compagnie en activite.
        typed.is_active or corrections.airline_icao is not null  as is_active
    from typed
    left join corrections
        on typed.airline_icao = corrections.airline_icao
    where typed.airline_icao is not null
      and length(typed.airline_icao) = 3
      and typed.airline_name is not null
    qualify row_number() over (
        partition by typed.airline_icao
        order by (case when typed.is_active then 0 else 1 end), typed.airline_name
    ) = 1

)

select * from openflights

union all

-- Codes qu'OpenFlights ignore (EJU, easyJet Europe) : la correction les
-- ajoute, sans quoi le nom viendrait de la seule base aeronefs.
select
    corrections.airline_icao,
    corrections.airline_name,
    null                            as airline_iata,
    null                            as country,
    true                            as is_active
from corrections
where corrections.airline_icao not in (select airline_icao from openflights)
