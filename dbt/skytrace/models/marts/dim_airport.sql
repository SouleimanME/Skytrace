{{
    config(
        materialized = "incremental",
        unique_key = "airport_id",
        incremental_strategy = "delete+insert",
        on_schema_change = "sync_all_columns",
        post_hook = "{{ marquer_aeroports_hors_service() }}"
    )
}}

/*
    Dimension aeroport. Grain : un aerodrome.

    Dimension conforme, partagee par tous les faits geographiques du
    projet. La cle technique est l'identifiant OurAirports ; les codes
    OACI et IATA restent exposes car ce sont eux que lisent les humains.

    UN AEROPORT NE DISPARAIT JAMAIS D'ICI. Le referentiel est relu chaque
    jour, et il arrive qu'un terrain y passe a `closed` ou en soit retire. La
    dimension etait reconstruite en entier : le terrain en sortait, alors que
    des positions et des vols passes y restaient rattaches. Le 12 decembre
    2026, la fermeture d'un seul aerodrome argentin (17 positions) a fait
    echouer le test de cle etrangere et arrete la publication pendant des
    heures. Incrementale, la dimension garde l'aeroport avec ses derniers
    attributs connus et `est_en_service = false` ; les rapprochements ne
    retiennent que les aeroports en service, donc rien de neuf ne s'y rattache.
*/

with airports as (

    select * from {{ ref('stg_ourairports__airports') }}

),

final as (

    select
        airport_id,
        airport_ident,
        coalesce(icao_code, gps_code, airport_ident)  as icao_code,
        iata_code,
        airport_name,
        airport_type,

        latitude,
        longitude,
        elevation_ft,

        continent,
        iso_country,
        iso_region,
        municipality,
        has_scheduled_service,
        true                                          as est_en_service,

        -- Etiquette prete a l'affichage : "Paris Charles de Gaulle (CDG)".
        case
            when iata_code is not null
                then airport_name || ' (' || iata_code || ')'
            else airport_name
        end                                           as airport_label,

        -- Cellule de grille de 1 degre : sert de cle de pre-filtrage au
        -- rapprochement geographique (voir fct_airport_activity).
        {{ grid_cell('latitude', 'longitude') }}      as grid_cell

    from airports

)

select * from final
