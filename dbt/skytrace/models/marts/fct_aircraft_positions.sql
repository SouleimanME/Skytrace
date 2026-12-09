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
    Table de faits centrale. Grain : un aeronef, un instant.

    Materialisation incrementale : le lac accumule des millions de lignes
    au fil des semaines, mais chaque execution ne traite que les snapshots
    posterieurs au dernier deja charge. Reconstruire integralement a chaque
    run couterait de plus en plus cher pour un resultat identique.

    Strategie `delete+insert` plutot que `append` : si un snapshot est
    rejoue (incident, backfill), ses lignes sont remplacees et non
    dupliquees. L'execution reste donc idempotente.

    Pour tout reconstruire de zero : `dbt run --full-refresh`.

    LA PREMIERE CONSTRUCTION LIT TOUT L'HISTORIQUE EN UNE INSTRUCTION. Mesure
    en septembre 2026 sur 11,8 millions de lignes : 4,4 Go de pic pour ce
    seul modele, et un echec `Out of Memory` des que DuckDB est plafonne a
    3 Go, meme avec le debordement sur disque. Le besoin croit avec la
    retention (180 jours), donc sans limite. Sur un conteneur neuf, c'est ce
    qui se produit a chaque deploiement.

    D'ou la variable `snapshot_limite` : `skytrace.warehouse.tranches`
    construit la table par tranches de quelques jours, et la memoire ne
    depend plus que de la tranche. Sans variable, rien ne change.

    AJOUTER UNE COLONNE ICI DEMANDE UNE RECONSTRUCTION COMPLETE. La lecon a
    ete apprise en production. `on_schema_change = 'append_new_columns'`
    ajoute bien la colonne a la table existante, mais laisse a NULL toutes
    les lignes deja chargees : dbt ne retro-remplit pas un incremental.

    Consequence en chaine, si l'on oublie : un test `not_null` sur la nouvelle
    colonne echoue sur l'historique entier, `dbt build` s'arrete, et TOUT
    l'aval est ignore - y compris les dimensions, qui restent a l'ancien
    schema. Le tableau de bord se retrouve alors devant un entrepot a moitie
    a jour et plante sur une colonne manquante.

    Le tableau de bord detecte desormais cet ecart et force lui-meme un
    `--full-refresh` (voir `schema_drift` dans dashboard/app.py), mais mieux
    vaut le savoir en ecrivant le modele qu'en lisant une trace d'exception.
*/

with positions as (

    select * from {{ ref('int_positions_deduplicated') }}

    where true
    {% if is_incremental() and execute %}
    -- Ne relire que ce qui est arrive depuis le dernier chargement.
    --
    -- LA BORNE EST UN LITTERAL, calcule ici, et non une sous-requete. Avec
    -- `snapshot_at > (select max(snapshot_at) from {{ this }})`, DuckDB ne
    -- peut pas descendre le filtre sous la fenetre de deduplication : la
    -- comparaison porte sur une valeur inconnue a l'optimisation. Chaque
    -- execution incrementale faisait alors passer l'historique ENTIER dans
    -- `row_number()`, ce qui est exactement ce que le mode incremental devait
    -- eviter. Avec un litteral, le filtre est applique a la lecture.
    {% set dernier = run_query(
        "select coalesce(max(snapshot_at), timestamptz '1970-01-01') from " ~ this
    ).columns[0].values()[0] %}
    and snapshot_at > timestamptz '{{ dernier.isoformat() }}'
    {% endif %}
    {% if var('snapshot_limite', none) %}
    -- Borne haute EXCLUE, facultative : sert a construire la table par
    -- tranches quand l'historique entier ne tient pas en memoire (voir la
    -- note ci-dessous).
    and snapshot_at < timestamptz '{{ var("snapshot_limite") }}'
    {% endif %}

),

enriched as (

    select
        -- cles
        aircraft_icao24,
        snapshot_at,
        callsign,
        origin_country,

        -- position
        latitude,
        longitude,
        -- Les deux systemes d'unites sont exposes cote a cote. Le tableau de
        -- bord affiche les unites AERONAUTIQUES (pieds, noeuds) : ce sont les
        -- unites de reference de l'OACI, utilisees en vol partout dans le
        -- monde, France comprise. Les colonnes SI (metres, m/s, km/h) restent
        -- disponibles pour toute analyse hors contexte aeronautique.
        barometric_altitude_m,
        geometric_altitude_m,
        barometric_altitude_m * 3.28084             as barometric_altitude_ft,

        -- dynamique
        ground_speed_ms,
        ground_speed_ms * 3.6                       as ground_speed_kmh,
        ground_speed_ms * 1.94384                   as ground_speed_kt,
        heading_deg,
        vertical_rate_ms,

        -- etat
        is_on_ground,
        squawk,
        has_special_purpose_indicator,

        -- Codes de detresse normalises par l'OACI. Ils sont composes pour
        -- etre reconnus sans ambiguite par un controleur, et la donnee ADS-B
        -- les transporte tels quels.
        --
        -- A LIRE AVEC PRUDENCE : un 7500 resulte presque toujours d'une
        -- erreur de selection sur le transpondeur, pas d'un detournement. Un
        -- code de detresse est un signal a verifier, pas un fait etabli.
        case
            when squawk = '7500' then 'detournement'
            when squawk = '7600' then 'panne radio'
            when squawk = '7700' then 'urgence generale'
        end                                         as emergency_kind,

        -- Phase de vol deduite du taux de montee. Le seuil de 1,5 m/s
        -- (~300 ft/min) filtre le bruit de mesure du transpondeur : en
        -- croisiere stabilisee le taux oscille en permanence autour de 0.
        case
            when is_on_ground                       then 'sol'
            when vertical_rate_ms is null           then 'inconnu'
            when vertical_rate_ms >  1.5            then 'montee'
            when vertical_rate_ms < -1.5            then 'descente'
            else 'croisiere'
        end                                         as flight_phase,

        -- Ecart entre l'instant du snapshot et la derniere position connue :
        -- au-dela de quelques dizaines de secondes, la position est extrapolee.
        case
            when position_at is null then null
            else epoch(snapshot_at - position_at)
        end                                         as position_age_seconds,

        -- Une position peut etre tres ancienne : OpenSky conserve le dernier
        -- point connu d'un appareil sorti de couverture. La mediane observee
        -- est d'une seconde, mais la queue de distribution monte a plusieurs
        -- heures - et une position vieille de la veille dessinee sur une
        -- carte du trafic courant est simplement fausse.
        --
        -- Le seuil de 300 s n'a rien d'arbitraire : c'est au-dela du
        -- 99e centile mesure, donc il n'ecarte que la queue.
        case
            when position_at is null then false
            else epoch(snapshot_at - position_at) > 300
        end                                         as is_position_stale,

        -- audit
        ingestion_region,
        ingested_at,
        ingest_date,
        ingest_hour

    from positions

)

select * from enriched
