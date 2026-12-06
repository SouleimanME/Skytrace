{{
    config(
        materialized = "table"
    )
}}

/*
    Ou un indicatif atterrit D'HABITUDE. Grain : un indicatif, un aeroport.

    POURQUOI. Le signal ADS-B ne dit pas ou va un avion. Mais un indicatif
    de ligne reguliere (AFR198) fait le meme trajet chaque jour, et
    l'entrepot l'a vu des dizaines de fois. Chaque fois qu'il etait releve en
    DESCENTE dans le rayon d'un aeroport, sous l'altitude d'approche, il
    atterrissait la. Compter ces jours donne la destination habituelle, sans
    aucune source exterieure.

    C'est ce qui permet au mode direct de reperer un DEROUTEMENT PROBABLE :
    un vol en approche finale d'un aeroport qui n'est pas sa destination
    habituelle, alors que celle-ci est loin.

    LIMITES. Un releve par heure ne surprend un avion en approche finale que
    de temps en temps : un vol quotidien est vu quelques jours par mois, pas
    tous les jours. Un indicatif qui enchaine plusieurs etapes (A vers B
    puis B vers C) a plusieurs destinations habituelles ; `part` le montre.
    Les indicatifs vus moins de `destinations_jours_min` jours en approche
    sont ecartes : pas d'habitude etablie.
*/

{% set jours_min = var('destinations_jours_min', 4) %}

with approches as (

    select
        trim(callsign)                                         as callsign,
        airport_id,
        count(distinct ingest_date)                            as jours,
        max(ingest_date)                                       as derniere_approche
    from {{ ref('int_positions_near_airports') }}
    where flight_phase = 'descente'
      and callsign is not null
      and trim(callsign) <> ''
    group by trim(callsign), airport_id

),

par_indicatif as (

    select
        *,
        sum(jours) over (partition by callsign)                as jours_indicatif
    from approches

)

select
    par_indicatif.callsign,
    par_indicatif.airport_id,
    aeroport.icao_code                                         as airport_icao_code,
    aeroport.iata_code                                         as airport_iata_code,
    aeroport.airport_label,
    aeroport.municipality                                      as airport_municipality,
    aeroport.latitude,
    aeroport.longitude,
    par_indicatif.jours,
    par_indicatif.jours_indicatif,
    round(par_indicatif.jours / par_indicatif.jours_indicatif, 3) as part,
    par_indicatif.derniere_approche
from par_indicatif
inner join {{ ref('dim_airport') }} as aeroport
    on aeroport.airport_id = par_indicatif.airport_id
where par_indicatif.jours_indicatif >= {{ jours_min }}
  and par_indicatif.jours >= 2
