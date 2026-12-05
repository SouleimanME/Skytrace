{{
    config(
        materialized = "table"
    )
}}

/*
    Ecart de chaque aeroport a sa propre normale. Grain : un aeroport, un jour.

    LA QUESTION. Les autres tables disent ou il y a du trafic. Celle-ci dit ou
    le trafic n'est PAS celui d'habitude : un aeroport deux fois plus calme
    qu'a l'ordinaire (greve, meteo, fermeture de piste, espace aerien ferme)
    ou nettement plus charge (evenement, deroutements). C'est l'information
    qu'un analyste cherche, et aucun classement ne la donne : Atlanta reste
    premier meme un jour de tempete.

    LA MESURE : la presence moyenne, soit le nombre d'appareils releves dans
    le rayon de l'aeroport, divise par le nombre de releves du jour. Compter
    des appareils distincts dependrait de la cadence de collecte, qui a varie
    (reessais, trous du planificateur) ; une moyenne par releve n'en depend
    pas.

    LA NORMALE : mediane des 28 jours precedents, et non moyenne. Un seul jour
    exceptionnel dans la fenetre deplacerait une moyenne et masquerait le
    suivant ; la mediane l'ignore. La dispersion est l'ecart absolu median
    (MAD), pour la meme raison. Le score est donc un z-score robuste :
    (presence - mediane) / (1,4826 x MAD), le facteur rendant la MAD
    comparable a un ecart-type sous hypothese normale.

    CE QUI EST ECARTE, ET POURQUOI.
      * Les releves qui ne sont pas de zone `world` : un releve `france`
        ne voit pas Atlanta, et ferait passer l'aeroport pour vide.
      * Le dernier jour du lac, toujours incomplet : ses heures ne couvrent
        pas le cycle jour / nuit, et l'apres-midi seul paraitrait charge.
      * Les jours de moins de `ecart_releves_min` releves : trop peu
        d'instants pour une moyenne.
      * Les aeroports vus moins de sept jours : pas de normale possible.

    Un jour sans AUCUN appareil autour d'un aeroport habituellement actif
    est le cas le plus parlant (fermeture). La grille aeroports x jours le
    conserve avec une presence de zero, au lieu de le perdre faute de ligne.

    `est_inhabituel` combine quatre seuils, tous necessaires : une normale
    etablie (14 jours au moins), un aeroport actif (2 appareils par releve
    en moyenne), un score fort (3,5) ET un ecart relatif sensible (30 %).
    Sans ce dernier, un tres grand aeroport tres regulier serait signale
    pour 5 % de variation.
*/

with releves as (

    select distinct snapshot_at, ingest_date
    from {{ ref('fct_aircraft_positions') }}
    where ingestion_region = 'world'

),

jours as (

    select ingest_date as jour, count(*) as releves
    from releves
    group by ingest_date
    having count(*) >= {{ var('ecart_releves_min', 12) }}
       and ingest_date < (select max(ingest_date) from releves)

),

presence as (

    select
        proximite.airport_id,
        proximite.ingest_date                                  as jour,
        count(*)                                               as positions
    from {{ ref('int_positions_near_airports') }} as proximite
    semi join releves on proximite.snapshot_at = releves.snapshot_at
    group by proximite.airport_id, proximite.ingest_date

),

aeroports as (

    select airport_id
    from presence
    group by airport_id
    having count(*) >= 7

),

grille as (

    select
        aeroports.airport_id,
        jours.jour,
        jours.releves,
        coalesce(presence.positions, 0)                        as positions,
        coalesce(presence.positions, 0)::double / jours.releves
                                                               as presence
    from aeroports
    cross join jours
    left join presence
        on presence.airport_id = aeroports.airport_id
       and presence.jour = jours.jour

),

reference as (

    select
        *,
        median(presence) over fenetre                          as normale,
        mad(presence) over fenetre                             as dispersion,
        count(*) over fenetre                                  as jours_reference
    from grille
    window fenetre as (
        partition by airport_id
        order by jour
        range between interval 28 days preceding and interval 1 day preceding
    )

),

scores as (

    select
        *,
        presence / nullif(normale, 0) - 1                      as ecart,
        -- Plancher du denominateur : un aeroport tres regulier a une MAD
        -- proche de zero, et le moindre appareil en plus donnerait un score
        -- infini. Le plancher vaut 10 % de la normale, et au moins un
        -- demi-appareil.
        (presence - normale)
            / greatest(1.4826 * dispersion, 0.1 * normale, 0.5) as score
    from reference
    where jours_reference > 0

)

select
    scores.airport_id,
    aeroport.icao_code                                         as airport_icao_code,
    aeroport.iata_code                                         as airport_iata_code,
    aeroport.airport_label,
    aeroport.municipality                                      as airport_municipality,
    aeroport.iso_country                                       as airport_iso_country,
    aeroport.latitude,
    aeroport.longitude,

    scores.jour,
    scores.releves,
    scores.positions,
    round(scores.presence, 2)                                  as presence_moyenne,
    round(scores.normale, 2)                                   as presence_normale,
    scores.jours_reference,
    round(scores.ecart, 3)                                     as ecart_relatif,
    round(scores.score, 2)                                     as score_ecart,

    coalesce(
        scores.jours_reference >= 14
        and scores.normale >= 2
        and abs(scores.score) >= 3.5
        and abs(scores.ecart) >= 0.3,
        false
    )                                                          as est_inhabituel

from scores
inner join {{ ref('dim_airport') }} as aeroport
    on aeroport.airport_id = scores.airport_id
-- Les aeroports quasi deserts n'apportent que du bruit et du volume.
where scores.normale >= 0.5 or scores.presence >= 0.5
