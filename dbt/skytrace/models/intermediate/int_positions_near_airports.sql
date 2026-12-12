{{
    config(
        materialized = "incremental",
        unique_key = ["aircraft_icao24", "snapshot_at"],
        incremental_strategy = "delete+insert",
        on_schema_change = "append_new_columns",
        post_hook = "{{ purger_retention('snapshot_at') }}"
    )
}}

/*
    POURQUOI INCREMENTAL. Ce rapprochement etait une vue : ses 4 tests et
    les 6 modeles qui la lisent refaisaient chacun la jointure spatiale sur
    tout l'historique, jusqu'a 4 a la fois. Depuis le 7 decembre 2026
    (38 millions de positions), ces copies debordaient ensemble sur le
    disque du runner jusqu'a le remplir : "Out of Memory Error: failed to
    offload data block (74.0 GiB/74.0 GiB used)".

    Le passage en table (8 decembre) ne suffisait pas : la jointure etait
    calculee une seule fois, mais sur tout l'historique a chaque passage,
    en parallele de dim_aircraft et fct_traffic_hourly. Le 9 decembre, deux
    passages de suite echouaient encore (76 GiB). Une position deja
    rattachee ne change plus : seules les nouvelles sont rapprochees, comme
    dans fct_aircraft_positions. Sur un entrepot neuf, la premiere
    construction se fait par tranches (skytrace.warehouse.tranches).

    Consequence assumee : un changement de `airport_activity_radius_km`,
    `approach_altitude_m` ou du referentiel aeroports ne s'applique qu'aux
    nouvelles positions. Pour tout recalculer :
    `dbt run --full-refresh --select int_positions_near_airports+`.
*/

/*
    Rapprochement geographique avion <-> aeroport.

    Le probleme : associer chaque position basse a l'aeroport qu'elle
    survole revient a un produit cartesien positions x aeroports, soit
    des milliards de calculs de distance des que le lac grossit.

    La parade classique est le "blocking" spatial : on decoupe le monde en
    cellules de 1 degre, et on ne compare une position qu'aux aeroports de
    sa cellule et des 8 cellules voisines. Le voisinage est indispensable,
    sinon un avion situe juste de l'autre cote d'une frontiere de cellule
    ne serait jamais rattache a l'aeroport tout proche. Le calcul exact de
    haversine ne s'applique ensuite qu'aux couples survivants.

    Filtre amont : seules les positions en phase basse sont candidates.
    Un long-courrier en croisiere a 11 000 m au-dessus d'Orly n'a rien a
    voir avec l'activite d'Orly.
*/

{% set radius_km = var('airport_activity_radius_km') %}
{% set approach_altitude_m = var('approach_altitude_m') %}

with low_positions as (

    select *
    from {{ ref('fct_aircraft_positions') }}
    where (is_on_ground
       or barometric_altitude_m <= {{ approach_altitude_m }})
    {% if is_incremental() and execute %}
    -- Borne en litteral, pas en sous-requete : voir fct_aircraft_positions,
    -- le filtre descend ainsi jusqu'a la lecture de la table.
    {% set dernier = run_query(
        "select coalesce(max(snapshot_at), timestamptz '1970-01-01') from " ~ this
    ).columns[0].values()[0] %}
    and snapshot_at > timestamptz '{{ dernier.isoformat() }}'
    {% endif %}

),

-- Les 9 cellules a explorer autour de chaque position.
neighbour_offsets as (

    select *
    from (
        values (-1, -1), (-1, 0), (-1, 1),
               ( 0, -1), ( 0, 0), ( 0, 1),
               ( 1, -1), ( 1, 0), ( 1, 1)
    ) as offsets(d_lat, d_lon)

),

candidates as (

    select
        low_positions.*,
        (
            (cast(floor(low_positions.latitude) as integer) + neighbour_offsets.d_lat)
            || '_'
            || (cast(floor(low_positions.longitude) as integer) + neighbour_offsets.d_lon)
        ) as probe_cell
    from low_positions
    cross join neighbour_offsets

),

airports as (

    select * from {{ ref('dim_airport') }} where est_en_service

),

matched as (

    select
        candidates.aircraft_icao24,
        candidates.snapshot_at,
        candidates.callsign,
        candidates.origin_country,
        candidates.latitude,
        candidates.longitude,
        candidates.barometric_altitude_m,
        candidates.ground_speed_kt,
        candidates.vertical_rate_ms,
        candidates.is_on_ground,
        candidates.flight_phase,
        candidates.ingest_date,
        candidates.ingest_hour,

        airports.airport_id,
        airports.icao_code       as airport_icao_code,
        airports.iata_code       as airport_iata_code,
        airports.airport_name,
        airports.airport_label,
        airports.iso_country     as airport_iso_country,
        airports.municipality    as airport_municipality,

        {{ haversine_km(
            'candidates.latitude', 'candidates.longitude',
            'airports.latitude', 'airports.longitude'
        ) }} as distance_km

    from candidates
    inner join airports
        on candidates.probe_cell = airports.grid_cell

),

nearest as (

    -- Un avion peut tomber dans le rayon de plusieurs aeroports (Orly et
    -- Villacoublay se chevauchent). On ne conserve que le plus proche pour
    -- ne pas compter deux fois le meme mouvement.
    select *
    from matched
    where distance_km <= {{ radius_km }}
    qualify row_number() over (
        partition by aircraft_icao24, snapshot_at
        -- A distance egale (deux aerodromes aux memes coordonnees, comme
        -- GB-1348 et GB-1349), l'identifiant tranche : sans lui, le choix
        -- changeait d'une execution a l'autre.
        order by distance_km, airport_id
    ) = 1

)

select * from nearest
