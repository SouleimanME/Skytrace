-- Une heure de meteo par aeroport : la deduplication du staging garde la
-- lecture la plus recente quand un passage a ete rejoue.
select airport_id, heure, count(*) as lignes
from {{ ref('stg_open_meteo__weather') }}
group by airport_id, heure
having count(*) > 1
