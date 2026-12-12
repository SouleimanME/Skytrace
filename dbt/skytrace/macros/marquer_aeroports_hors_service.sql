{#
    Marque hors service les aeroports que le referentiel du jour ne donne plus.

    Ils restent dans la dimension, avec leurs derniers attributs connus : des
    positions et des vols passes les designent encore (voir dim_airport). Un
    aeroport qui rouvre redevient en service de lui-meme, sa ligne etant
    remplacee par celle du referentiel.
#}
{% macro marquer_aeroports_hors_service() %}
    update {{ this }}
    set est_en_service = false,
        has_scheduled_service = false
    where est_en_service is distinct from false
      and airport_id not in (select airport_id from {{ ref('stg_ourairports__airports') }})
{% endmacro %}
