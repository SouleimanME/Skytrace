-- Une zone, un jour de semaine, une heure : une seule normale.
select zone, airport_id, jour_semaine, heure_utc, count(*) as lignes
from {{ ref('fct_normale_horaire') }}
group by all
having count(*) > 1
