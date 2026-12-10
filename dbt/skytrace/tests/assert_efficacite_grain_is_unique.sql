-- Une ligne par compagnie et categorie d'avion.
select airline_icao, aircraft_category, count(*) as n
from {{ ref('fct_efficacite_compagnies') }}
group by 1, 2
having count(*) > 1
