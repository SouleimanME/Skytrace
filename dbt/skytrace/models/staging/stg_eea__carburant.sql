{{
    config(
        materialized = "view"
    )
}}

/*
    Carburant par type d'avion et distance, guide EMEP/EEA 2023 (EUROCONTROL).

    Grain : un type, une phase, une distance. On garde le cycle LTO de
    reference (le guide en publie une variante, LTO-2, aux temps de roulage
    revus) et la phase CCD. Le carburant d'un vol de distance d est
    LTO + CCD(d), CCD interpolee lineairement entre deux distances tabulees :
    c'est la methode du guide.
*/

select
    upper(trim(type))           as aircraft_type,
    upper(trim(moteur))         as engine_kind,
    upper(trim(phase))          as phase,
    distance_nm,
    duree_h,
    carburant_kg                as fuel_kg,
    edition
from {{ source('raw', 'eea_carburant') }}
where phase in ('LTO', 'CCD')
  and carburant_kg > 0
