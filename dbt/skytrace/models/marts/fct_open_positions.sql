/*
    Positions ouvertes (adsb.lol, licence ODbL). Grain : un appareil, un
    releve horaire.

    CETTE TABLE PEUT ETRE TELECHARGEE ; `fct_aircraft_positions` NON. Les
    conditions d'OpenSky interdisent de redistribuer ses donnees. adsb.lol
    publie les siennes sous Open Database License : la page des donnees
    ouvertes ne sert que des tables comme celle-ci, avec l'attribution et
    la licence que l'ODbL exige.
*/

select
    p.heure,
    p.snapshot_at,
    p.zone,
    z.continent,
    p.hex,
    p.callsign,
    p.registration,
    p.type_code,
    p.latitude,
    p.longitude,
    p.altitude_ft,
    p.au_sol,
    p.vitesse_kt,
    p.cap_deg,
    p.source_position,
    p.distance_nm
from {{ ref('stg_adsblol__positions') }} as p
left join {{ ref('stg_adsblol__zones') }} as z using (zone)
