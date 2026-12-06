-- Un aeroport, un jour inhabituel : une seule ligne, meteo ou pas. Une
-- meteo ecrite deux fois pour la meme heure doublerait la ligne et ferait
-- compter deux fois les heures d'orage.
select airport_id, jour, count(*) as lignes
from {{ ref('fct_ecarts_meteo') }}
group by airport_id, jour
having count(*) > 1
