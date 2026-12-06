/*
    Trafic visible par zone et par heure (adsb.lol, licence ODbL).

    Grain : une zone, une heure. La grille vient des interrogations : une
    zone qui a repondu sans aucun appareil figure ici avec zero, et c'est
    precisement ce que la table doit montrer. Le reseau benevole ne voit
    presque rien au-dessus de Lagos ou d'Addis-Abeba. Une zone refusee
    (quota, panne) n'a pas de ligne : on ne sait pas, on n'invente pas zero.
*/

with comptes as (

    select
        heure,
        zone,
        count(*)                                             as appareils,
        count(*) filter (where not au_sol)                   as en_vol,
        count(*) filter (where au_sol)                       as au_sol,
        count(*) filter (where source_position like 'mlat%') as par_multilateration,
        median(altitude_ft) filter (where not au_sol)        as altitude_mediane_ft
    from {{ ref('stg_adsblol__positions') }}
    group by all

)

select
    i.heure,
    i.zone,
    z.nom,
    z.continent,
    i.appareils_recus,
    coalesce(c.appareils, 0)            as appareils,
    coalesce(c.en_vol, 0)               as en_vol,
    coalesce(c.au_sol, 0)               as au_sol,
    coalesce(c.par_multilateration, 0)  as par_multilateration,
    c.altitude_mediane_ft
from {{ ref('stg_adsblol__interrogations') }} as i
left join {{ ref('stg_adsblol__zones') }} as z using (zone)
left join comptes as c using (heure, zone)
