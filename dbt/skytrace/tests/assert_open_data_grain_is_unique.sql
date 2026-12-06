-- Donnees ouvertes adsb.lol : un appareil par heure dans les positions,
-- une ligne par zone et par heure dans le trafic. Un releve rejoue dans
-- l'heure ne doit rien dupliquer ; un appareil vu depuis deux cercles est
-- rattache a un seul.
select 'fct_open_positions' as modele, hex as cle, heure, count(*) as lignes
from {{ ref('fct_open_positions') }}
group by hex, heure
having count(*) > 1

union all

select 'fct_open_zone_hourly', zone, heure, count(*)
from {{ ref('fct_open_zone_hourly') }}
group by zone, heure
having count(*) > 1
