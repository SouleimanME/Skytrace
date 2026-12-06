-- Un indicatif, un aeroport : une seule ligne, sinon la part depasserait 1.
select callsign, airport_id, count(*) as lignes
from {{ ref('fct_destinations_habituelles') }}
group by all
having count(*) > 1
