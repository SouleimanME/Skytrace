-- Un aeroport, un jour : une seule ligne. Un doublon ferait compter deux
-- fois un ecart, et le tableau de bord afficherait deux fois l'aeroport.
select airport_id, jour, count(*) as lignes
from {{ ref('fct_airport_daily_deviation') }}
group by airport_id, jour
having count(*) > 1
