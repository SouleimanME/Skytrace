{{
    config(
        materialized = "table"
    )
}}

/*
    Les ecarts a la normale, et la meteo du jour sur place.
    Grain : un aeroport, un jour inhabituel (`est_inhabituel` de
    fct_airport_daily_deviation).

    LA QUESTION. Un aeroport tombe a -40 % un mardi : est-ce le temps ? Le
    modele retient le phenomene le plus genant pour l'exploitation, s'il y en
    a un, et ses heures (UTC). L'ordre de priorite suit ce qui ferme ou
    ralentit une piste : orage, neige, pluie verglacante, vent, brouillard,
    fortes pluies.

    CE QUE LE MODELE N'AFFIRME PAS. Une co-occurrence n'est pas une cause.
    `meteo_explique_probablement` dit seulement : l'activite a baisse (sans
    tomber a zero) ET un phenomene genant a eu lieu ce jour-la, sur place. Une hausse n'est
    jamais imputee a la meteo locale (elle peut venir d'avions deroutes ou
    retenus au sol, ce que cette table ne sait pas voir).

    CE QUE DONNENT LES 317 PREMIERS ECARTS (aout - decembre 2026). Une
    meteo genante accompagne 15 % des baisses et 20 % des hausses : la
    meteo n'explique qu'une minorite des ecarts. La plupart viennent de la
    couverture du reseau de recepteurs. Les cas ou elle compte sont nets :
    Taipei le 23 octobre (typhon, rafales a 107 km/h, -74 %), LaGuardia le
    27 novembre (rafales a 94 km/h, -86 %). Une baisse sans
    phenomene oriente vers une autre cause, la plus frequente etant un
    recepteur OpenSky hors service.

    SEUILS (codes OMM du "temps present" fournis par Open-Meteo) :
      orage            : codes 95, 96, 99, au moins une heure
      neige            : codes 71-77, 85, 86 ; au moins 1 cm ou 3 heures
      pluie verglacante: codes 56, 57, 66, 67, au moins une heure
      vent             : rafales d'au moins 70 km/h (environ 38 kt, au-dela
                         des limites de vent de travers usuelles)
      brouillard       : codes 45, 48, au moins 3 heures
      fortes pluies    : codes 65, 82 ou 4 mm/h, au moins 2 heures ; ou
                         30 mm sur le jour
*/

with ecarts as (

    select
        airport_id, airport_icao_code, airport_iata_code, airport_label,
        airport_municipality, airport_iso_country, jour,
        presence_moyenne, presence_normale, ecart_relatif, score_ecart
    from {{ ref('fct_airport_daily_deviation') }}
    where est_inhabituel

),

heures as (

    select
        airport_id,
        jour,
        hour(heure)                                         as h,
        precipitation_mm,
        snowfall_cm,
        wind_gusts_kmh,
        weather_code in (95, 96, 99)                        as orage,
        weather_code in (71, 73, 75, 77, 85, 86)
            or coalesce(snowfall_cm, 0) > 0                 as neige,
        weather_code in (56, 57, 66, 67)                    as verglas,
        weather_code in (45, 48)                            as brouillard,
        -- Code de forte pluie, ou 4 mm dans l'heure (seuil OMM de la pluie forte).
        weather_code in (65, 82) or coalesce(precipitation_mm, 0) >= 4
                                                            as forte_pluie,
        coalesce(precipitation_mm, 0) >= 1                  as pluie
    from {{ ref('stg_open_meteo__weather') }}

),

journees as (

    select
        airport_id,
        jour,
        count(*)                                            as heures_observees,
        count(*) filter (where orage)                       as heures_orage,
        min(h) filter (where orage)                         as orage_debut_h,
        max(h) filter (where orage)                         as orage_fin_h,
        count(*) filter (where neige)                       as heures_neige,
        round(sum(snowfall_cm), 1)                          as neige_cm,
        min(h) filter (where neige)                         as neige_debut_h,
        max(h) filter (where neige)                         as neige_fin_h,
        count(*) filter (where verglas)                     as heures_verglas,
        min(h) filter (where verglas)                       as verglas_debut_h,
        max(h) filter (where verglas)                       as verglas_fin_h,
        count(*) filter (where brouillard)                  as heures_brouillard,
        min(h) filter (where brouillard)                    as brouillard_debut_h,
        max(h) filter (where brouillard)                    as brouillard_fin_h,
        count(*) filter (where forte_pluie)                 as heures_forte_pluie,
        -- Les heures de pluie (1 mm et plus) bornent l'episode : un cumul de
        -- 30 mm tombe parfois sans une seule heure "forte".
        min(h) filter (where pluie)                         as pluie_debut_h,
        max(h) filter (where pluie)                         as pluie_fin_h,
        count(*) filter (where pluie)                       as heures_pluie,
        round(sum(precipitation_mm), 1)                     as precipitation_mm,
        round(max(wind_gusts_kmh))                          as rafale_max_kmh,
        arg_max(h, wind_gusts_kmh)                          as rafale_max_h
    from heures
    group by airport_id, jour

),

qualifiees as (

    select
        *,
        case
            when heures_orage >= 1 then 'orages'
            when neige_cm >= 1 or heures_neige >= 3 then 'neige'
            when heures_verglas >= 1 then 'pluie verglacante'
            when rafale_max_kmh >= 70 then 'vent'
            when heures_brouillard >= 3 then 'brouillard'
            when heures_forte_pluie >= 2 or precipitation_mm >= 30 then 'fortes pluies'
        end                                                 as phenomene
    from journees

)

select
    e.*,
    q.airport_id is not null                                as meteo_connue,
    q.phenomene,
    case q.phenomene
        when 'orages' then q.orage_debut_h
        when 'neige' then q.neige_debut_h
        when 'pluie verglacante' then q.verglas_debut_h
        when 'vent' then q.rafale_max_h
        when 'brouillard' then q.brouillard_debut_h
        when 'fortes pluies' then q.pluie_debut_h
    end                                                     as phenomene_debut_h,
    case q.phenomene
        when 'orages' then q.orage_fin_h
        when 'neige' then q.neige_fin_h
        when 'pluie verglacante' then q.verglas_fin_h
        when 'vent' then q.rafale_max_h
        when 'brouillard' then q.brouillard_fin_h
        when 'fortes pluies' then q.pluie_fin_h
    end                                                     as phenomene_fin_h,
    case q.phenomene
        when 'orages' then q.heures_orage
        when 'neige' then q.heures_neige
        when 'pluie verglacante' then q.heures_verglas
        when 'vent' then 1
        when 'brouillard' then q.heures_brouillard
        when 'fortes pluies' then q.heures_pluie
    end                                                     as phenomene_heures,
    q.neige_cm,
    q.rafale_max_kmh,
    q.precipitation_mm,
    -- Zero appareil de la journee : un recepteur hors service est bien plus
    -- probable qu'une fermeture, meme par gros temps. Pas d'imputation.
    coalesce(e.ecart_relatif < 0 and e.presence_moyenne > 0 and q.phenomene is not null, false)
                                                            as meteo_explique_probablement
from ecarts as e
left join qualifiees as q
    on q.airport_id = e.airport_id and q.jour = e.jour
