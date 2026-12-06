/*
    Deux vols d'un meme appareil ne se chevauchent jamais : le second commence
    apres la fin du premier. Un chevauchement signalerait une regression du
    decoupage ou de la reprise incrementale (un vol recalcule sous un nouvel
    identifiant sans que l'ancien soit efface).
*/

select aircraft_icao24, flight_id, first_seen, fin_precedent
from (
    select
        aircraft_icao24,
        flight_id,
        first_seen,
        lag(last_seen) over (partition by aircraft_icao24 order by first_seen) as fin_precedent
    from {{ ref('fct_flights') }}
)
where first_seen <= fin_precedent
