{{
    config(
        materialized = "incremental",
        unique_key = "flight_id",
        incremental_strategy = "delete+insert",
        on_schema_change = "sync_all_columns",
        pre_hook = "{{ vider_reprise_vols() }}",
        post_hook = "{{ purger_retention('last_seen') }}"
    )
}}

/*
    Les VOLS, reconstitues a partir des releves. Grain : un vol d'un appareil.

    POURQUOI. Le flux ADS-B ne contient pas de vols : seulement des photos
    horaires d'appareils, chacune avec une position et un drapeau "au sol".
    Toutes les questions interessantes portent pourtant sur des vols : combien
    de rotations a fait cet avion, quelles liaisons sont les plus frequentees,
    combien de temps dure un Paris-Nice. Ce modele fait le pont.

    LA METHODE, sur la suite des releves de chaque appareil :

      1. Un releve EN VOL ouvre un nouveau vol si le precedent etait au sol,
         s'il n'y a pas de precedent, si l'indicatif a change, ou si plus de
         `vol_ecart_max_h` heures le separent du precedent (l'avion a pu se
         poser et repartir entre deux releves), ou si le precedent le
         montrait en approche finale d'un autre aeroport. Exception au trou :
         vu en croisiere des deux cotes sous le meme indicatif, c'est une
         traversee hors couverture, pas deux vols.
      2. Le DEPART est l'aeroport ou l'appareil etait vu au sol juste avant,
         a moins de `vol_fenetre_sol_h` heures ; ou celui ou le vol precedent
         s'est pose (escale non photographiee) ; a defaut, celui qu'il
         quittait en montee, bas, dans le rayon, a son premier releve en vol.
      3. L'ARRIVEE est symetrique : vu au sol juste apres, ou a defaut en
         descente basse dans le rayon d'un aeroport a son dernier releve.

    Le "comment" est garde dans `depart_methode` / `arrivee_methode` : un
    depart vu au sol est un fait, un depart deduit d'une montee est une
    inference.

    LIMITES. Un releve par demi-heure environ : la plupart des vols courts ne sont
    vus que deux ou trois fois, et beaucoup jamais pres d'un aeroport. Les
    heures de decollage et d'atterrissage sont donc des FOURCHETTES, pas des
    instants. Un appareil hors de la couverture des recepteurs disparait :
    deux vols peuvent alors etre fusionnes si l'indicatif ne change pas.

    INCREMENTAL. Seuls les vols touchant le dernier jour sont recalcules,
    avec quelques heures de releves en amont pour que le debut d'un vol soit
    juge sur son vrai predecesseur. Deux regles gardent les vols disjoints
    d'un passage a l'autre (voir assert_flights_do_not_overlap) :

      * toute la fenetre est effacee avant d'etre reinseree (pre_hook
        `vider_reprise_vols`), pas seulement les identifiants recalcules ;
      * un vol recalcule qui commence pendant un vol conserve (commence
        avant la fenetre) n'est pas insere : ses releves appartiennent deja
        a ce vol. C'est la fin relue d'un vol plus long que la fenetre.
*/

{% set ecart_max_h = var('vol_ecart_max_h', 4) %}
{% set fenetre_sol_h = var('vol_fenetre_sol_h', 3) %}
{% set escale_min_min = var('vol_escale_min_min', 20) %}
{% set rayon_approche_km = var('vol_rayon_approche_km', 25) %}
{% set traversee_max_h = var('vol_traversee_max_h', 16) %}
{% set croisiere_min_m = var('vol_croisiere_min_m', 6000) %}

{% if is_incremental() and execute %}
    {#- Litteral, pas sous-requete : voir fct_aircraft_positions. -#}
    {% set reprise = run_query(reprise_vols_sql(this)).columns[0].values()[0] %}
{% endif %}

with positions as (

    select
        aircraft_icao24,
        snapshot_at,
        nullif(trim(callsign), '')                                as callsign,
        is_on_ground                                              as au_sol,
        flight_phase,
        barometric_altitude_m,
        ground_speed_kt,
        latitude,
        longitude
    from {{ ref('fct_aircraft_positions') }}
    -- La serie mondiale seule : les releves france et europe, rares et
    -- decales, couperaient les vols en morceaux.
    where ingestion_region = 'world'
      and not is_position_stale
    {% if is_incremental() and execute %}
      and snapshot_at >= timestamptz '{{ reprise.isoformat() }}'
                         - interval {{ traversee_max_h + 2 }} hour
    {% endif %}

),

-- Rattachement d'un releve bas a un aeroport, propre aux vols. Celui de
-- `int_positions_near_airports` (le plus proche, tout type, 8 km) compte
-- bien l'activite autour d'un terrain, mais nomme mal une extremite de vol :
-- confronte aux itineraires publies, un depart ou une arrivee sur trois
-- tombait sur un aerodrome prive voisin de la piste. D'ou deux regles :
--
--   * AU SOL, dans le rayon de 8 km, un aeroport a service regulier passe
--     avant un terrain plus proche (le parking d'un grand aeroport est
--     souvent plus pres d'un heliport que de son propre point de reference) ;
--   * EN VOL BAS, seuls comptent les aeroports a service regulier, dans un
--     rayon de {{ rayon_approche_km }} km : a {{ var('approach_altitude_m') }} m sur le plan de descente, un
--     avion est encore a une vingtaine de kilometres de la piste.
bas as (

    select
        aircraft_icao24,
        snapshot_at,
        au_sol,
        latitude,
        longitude
    from positions
    where au_sol or barometric_altitude_m <= {{ var('approach_altitude_m') }}

),

voisinage as (

    select *
    from (
        values (-1, -1), (-1, 0), (-1, 1),
               ( 0, -1), ( 0, 0), ( 0, 1),
               ( 1, -1), ( 1, 0), ( 1, 1)
    ) as decalages(d_lat, d_lon)

),

sondes as (

    -- La cellule a explorer est calculee ICI, avant la jointure : calculee
    -- dans la condition de jointure, elle empechait DuckDB d'en faire une
    -- jointure par hachage (plus de dix minutes au lieu d'une).
    select
        bas.*,
        (cast(floor(bas.latitude) as integer) + voisinage.d_lat)
            || '_'
            || (cast(floor(bas.longitude) as integer) + voisinage.d_lon) as cellule_sondee
    from bas
    cross join voisinage

),

candidats as (

    select
        sondes.aircraft_icao24,
        sondes.snapshot_at,
        sondes.au_sol,
        aeroport.airport_id,
        aeroport.has_scheduled_service                             as regulier,
        {{ haversine_km('sondes.latitude', 'sondes.longitude',
                        'aeroport.latitude', 'aeroport.longitude') }} as distance_km
    from sondes
    inner join {{ ref('dim_airport') }} as aeroport
        on aeroport.grid_cell = sondes.cellule_sondee
       and aeroport.est_en_service

),

proches as (

    select aircraft_icao24, snapshot_at, airport_id
    from candidats
    where (au_sol and distance_km <= {{ var('airport_activity_radius_km') }})
       or (not au_sol and regulier and distance_km <= {{ rayon_approche_km }})
    qualify row_number() over (
        partition by aircraft_icao24, snapshot_at
        order by regulier desc, distance_km
    ) = 1

),

releves as (

    select positions.* exclude (latitude, longitude), proches.airport_id
    from positions
    left join proches
        using (aircraft_icao24, snapshot_at)

),

voisins as (

    select
        *,
        lag(snapshot_at)  over suite as avant_at,
        lag(au_sol)       over suite as avant_sol,
        lag(airport_id)   over suite as avant_aeroport,
        lag(callsign)     over suite as avant_indicatif,
        lag(flight_phase) over suite as avant_phase,
        lag(barometric_altitude_m) over suite as avant_altitude_m,
        lead(snapshot_at) over suite as apres_at,
        lead(au_sol)      over suite as apres_sol,
        lead(airport_id)  over suite as apres_aeroport
    from releves
    window suite as (partition by aircraft_icao24 order by snapshot_at)

),

escales as (

    -- Vu en descente basse pres d'un aeroport, puis ailleurs bien plus tard :
    -- il s'y est pose et en est reparti entre deux releves. Sans cette regle,
    -- un aller-retour sous le meme indicatif (DFW, Monroe, DFW en deux heures)
    -- devenait un vol en boucle. L'aeroport quitte est alors le depart.
    select
        *,
        coalesce(
            not au_sol
            and not avant_sol
            and avant_aeroport is not null
            and avant_phase = 'descente'
            and airport_id is distinct from avant_aeroport
            and snapshot_at - avant_at >= interval {{ escale_min_min }} minute
            and snapshot_at - avant_at <= interval {{ fenetre_sol_h }} hour,
            false
        ) as escale,
        -- Un long-courrier sort de la couverture au-dessus des oceans pendant
        -- des heures. Vu en croisiere avant et apres le trou, sous le meme
        -- indicatif, c'est le meme vol : sans cette exception, chaque
        -- traversee etait coupee en deux.
        coalesce(
            callsign = avant_indicatif
            and barometric_altitude_m >= {{ croisiere_min_m }}
            and avant_altitude_m >= {{ croisiere_min_m }}
            and snapshot_at - avant_at <= interval {{ traversee_max_h }} hour,
            false
        ) as traversee
    from voisins

),

en_vol as (

    select
        *,
        case
            when avant_at is null then 1
            when avant_sol then 1
            when snapshot_at - avant_at > interval {{ ecart_max_h }} hour
                 and not traversee then 1
            when callsign <> avant_indicatif then 1
            when escale then 1
            else 0
        end as ouvre
    from escales
    where not au_sol

),

numerotes as (

    select
        *,
        sum(ouvre) over (
            partition by aircraft_icao24 order by snapshot_at
            rows between unbounded preceding and current row
        ) as rang_vol
    from en_vol

),

vols as (

    select
        aircraft_icao24,
        rang_vol,
        min(snapshot_at)                                           as first_seen,
        max(snapshot_at)                                           as last_seen,
        count(*)                                                   as observations,
        arg_min(callsign, snapshot_at)                             as callsign,
        max(barometric_altitude_m)                                 as altitude_max_m,
        round(avg(ground_speed_kt), 0)                             as vitesse_moyenne_kt,

        -- Premier et dernier releve en vol, et leurs voisins au sol.
        -- `_null` : `arg_min` ignore les valeurs NULL et irait chercher
        -- l'aeroport d'un releve suivant quand le premier n'en a pas.
        arg_min_null(avant_at, snapshot_at)                        as avant_at,
        arg_min_null(avant_sol, snapshot_at)                       as avant_sol,
        arg_min_null(avant_aeroport, snapshot_at)                  as avant_aeroport,
        arg_min_null(airport_id, snapshot_at)                      as premier_aeroport,
        arg_min_null(escale, snapshot_at)                          as depart_escale,
        arg_min_null(flight_phase, snapshot_at)                    as premiere_phase,
        arg_max_null(apres_at, snapshot_at)                        as apres_at,
        arg_max_null(apres_sol, snapshot_at)                       as apres_sol,
        arg_max_null(apres_aeroport, snapshot_at)                  as apres_aeroport,
        arg_max_null(airport_id, snapshot_at)                      as dernier_aeroport,
        arg_max_null(flight_phase, snapshot_at)                    as derniere_phase
    from numerotes
    group by aircraft_icao24, rang_vol

),

extremites as (

    select
        *,
        coalesce(avant_sol, false)
            and avant_aeroport is not null
            and first_seen - avant_at <= interval {{ fenetre_sol_h }} hour    as depart_vu_au_sol,
        coalesce(apres_sol, false)
            and apres_aeroport is not null
            and apres_at - last_seen <= interval {{ fenetre_sol_h }} hour     as arrivee_vue_au_sol
    from vols

),

dernier_releve as (

    select max(snapshot_at) as instant from positions

),

reconstitues as (

    select
        extremites.*,
        case
            when depart_vu_au_sol then avant_aeroport
            when depart_escale then avant_aeroport
            when premier_aeroport is not null and premiere_phase = 'montee' then premier_aeroport
        end                                                        as departure_airport_id,
        case
            when depart_vu_au_sol then 'sol'
            when depart_escale then 'escale'
            when premier_aeroport is not null and premiere_phase = 'montee' then 'montee'
        end                                                        as depart_methode,
        case
            when arrivee_vue_au_sol then apres_aeroport
            when dernier_aeroport is not null and derniere_phase = 'descente' then dernier_aeroport
        end                                                        as arrival_airport_id,
        case
            when arrivee_vue_au_sol then 'sol'
            when dernier_aeroport is not null and derniere_phase = 'descente' then 'descente'
        end                                                        as arrivee_methode,
        apres_at is null
            and last_seen = (select instant from dernier_releve)   as en_cours
    from extremites

)

select
    md5(aircraft_icao24 || '|' || epoch(first_seen)::bigint)       as flight_id,
    vol.aircraft_icao24,
    vol.callsign,
    vol.first_seen,
    vol.last_seen,
    vol.observations,

    vol.departure_airport_id,
    depart.icao_code                                               as departure_icao,
    depart.iata_code                                               as departure_iata,
    vol.depart_methode,
    vol.arrival_airport_id,
    arrivee.icao_code                                              as arrival_icao,
    arrivee.iata_code                                              as arrival_iata,
    vol.arrivee_methode,

    case
        when depart.airport_id is not null and arrivee.airport_id is not null then round(
            {{ haversine_km('depart.latitude', 'depart.longitude',
                            'arrivee.latitude', 'arrivee.longitude') }}, 0)
    end                                                            as distance_km,

    -- Fourchettes : le decollage a eu lieu entre ces deux instants, de meme
    -- pour l'atterrissage. Une borne inconnue est NULL.
    case when vol.depart_vu_au_sol then vol.avant_at end           as decollage_apres,
    vol.first_seen                                                 as decollage_avant,
    vol.last_seen                                                  as atterrissage_apres,
    case when vol.arrivee_vue_au_sol then vol.apres_at end         as atterrissage_avant,

    round(epoch(vol.last_seen - vol.first_seen) / 60)::integer     as duree_observee_min,
    -- Milieu des deux fourchettes, quand elles sont fermees des deux cotes.
    case
        when vol.depart_vu_au_sol and vol.arrivee_vue_au_sol then round((
            epoch(vol.last_seen) + epoch(vol.apres_at)
            - epoch(vol.avant_at) - epoch(vol.first_seen)
        ) / 120)::integer
    end                                                            as duree_estimee_min,

    vol.altitude_max_m,
    vol.vitesse_moyenne_kt,

    case
        -- Parti et revenu au meme terrain : tour de piste, ecole, helicoptere.
        when vol.departure_airport_id = vol.arrival_airport_id then 'local'
        when vol.departure_airport_id is not null and vol.arrival_airport_id is not null
            then 'complet'
        when vol.departure_airport_id is not null then 'depart seul'
        when vol.arrival_airport_id is not null then 'arrivee seule'
        else 'extremites inconnues'
    end                                                            as statut,
    vol.en_cours

from reconstitues as vol
left join {{ ref('dim_airport') }} as depart
    on depart.airport_id = vol.departure_airport_id
left join {{ ref('dim_airport') }} as arrivee
    on arrivee.airport_id = vol.arrival_airport_id
{% if is_incremental() and execute %}
where vol.first_seen >= timestamptz '{{ reprise.isoformat() }}'
  and not exists (
      select 1
      from {{ this }} as conserve
      where conserve.aircraft_icao24 = vol.aircraft_icao24
        and conserve.first_seen < timestamptz '{{ reprise.isoformat() }}'
        and conserve.last_seen >= vol.first_seen
  )
{% endif %}
