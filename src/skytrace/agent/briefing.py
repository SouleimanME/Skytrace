"""Briefing horaire : les faits sont calcules, seule la redaction est confiee au modele.

POURQUOI CE N'EST PAS UN AGENT. Le briefing pose toujours les memes
questions (qui vole, ou, quelles alertes). Laisser un agent les redecouvrir
a chaque heure couterait dix fois plus, pour un resultat moins stable. Les
faits sont donc extraits par six requetes fixes, testees comme le reste ;
Claude ne recoit que ces faits, et rend un texte au format impose (sortie
structuree). Il ne peut pas inventer un chiffre qu'on ne lui a pas donne -
et la consigne le lui interdit de toute facon.

C'est le bon niveau d'IA pour ce besoin : un appel, pas une boucle.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from skytrace.agent.loop import DEFAULT_MODEL, FALLBACK_BETA
from skytrace.agent.sql import Sandbox

#: Requetes des faits. Fenetre : les 24 h qui precedent le DERNIER releve,
#: et non l'heure courante - si la collecte a pris du retard, le briefing
#: decrit la derniere journee observee au lieu d'une journee vide.
FACT_QUERIES: dict[str, str] = {
    "fraicheur": """
        select max(snapshot_at) as dernier_releve,
               count(distinct snapshot_at) filter (
                   where snapshot_at >= (select max(snapshot_at) from marts.fct_aircraft_positions)
                                        - interval 24 hour) as releves_24h
        from marts.fct_aircraft_positions
    """,
    "en_vol": """
        with par_releve as (
            select snapshot_at, count(*) filter (where not is_on_ground and not is_position_stale) as en_vol
            from marts.fct_aircraft_positions
            where ingestion_region = 'world'
              and snapshot_at >= (select max(snapshot_at) from marts.fct_aircraft_positions)
                                 - interval 24 hour
            group by 1
        )
        select arg_max(en_vol, snapshot_at) as dernier, round(avg(en_vol)) as moyenne_24h,
               max(en_vol) as pic_24h, arg_max(snapshot_at, en_vol) as heure_du_pic
        from par_releve
    """,
    "aeroports": """
        select airport_label as aeroport, airport_iso_country as pays,
               sum(distinct_aircraft) as passages
        from marts.fct_airport_activity
        where activity_hour >= (select max(activity_hour) from marts.fct_airport_activity)
                               - interval 24 hour
        group by 1, 2 order by passages desc limit 5
    """,
    "compagnies": """
        select a.airline_name as compagnie, count(*) as appareils_en_vol
        from marts.fct_aircraft_positions p
        join marts.dim_aircraft a using (aircraft_icao24)
        where p.snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
          and not p.is_on_ground and a.airline_name is not null
        group by 1 order by 2 desc limit 5
    """,
    "alertes": """
        select emergency_kind as code, count(distinct aircraft_icao24) as appareils,
               string_agg(distinct trim(callsign), ', ') as indicatifs
        from marts.fct_aircraft_positions
        where emergency_kind is not null
          and snapshot_at >= (select max(snapshot_at) from marts.fct_aircraft_positions)
                             - interval 24 hour
        group by 1 order by 2 desc
    """,
    "record": """
        select trim(callsign) as indicatif, origin_country as pays,
               round(ground_speed_kt) as vitesse_kt, round(barometric_altitude_ft) as altitude_ft
        from marts.fct_aircraft_positions
        where snapshot_at = (select max(snapshot_at) from marts.fct_aircraft_positions)
          and not is_on_ground and not is_position_stale and ground_speed_kt < 780
        order by ground_speed_kt desc limit 1
    """,
}

BRIEFING_SCHEMA = {
    "type": "object",
    "properties": {
        "titre": {"type": "string", "description": "Titre factuel, 8 mots au plus."},
        "resume": {"type": "string", "description": "Une phrase de synthese."},
        "points": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "etiquette": {"type": "string", "description": "2 a 4 mots."},
                    "chiffre": {"type": "string", "description": "Le chiffre cle, formate."},
                    "texte": {"type": "string", "description": "Une phrase."},
                },
                "required": ["etiquette", "chiffre", "texte"],
                "additionalProperties": False,
            },
        },
        "vigilance": {
            "type": "string",
            "description": "Une limite de lecture a garder en tete, ou ''.",
        },
    },
    "required": ["titre", "resume", "points", "vigilance"],
    "additionalProperties": False,
}

BRIEFING_SYSTEM = """\
Tu rediges le briefing horaire de SkyTrace, un radar de donnees ADS-B. Tu \
recois des faits deja calcules en JSON. Tu n'utilises QUE ces faits : aucun \
chiffre ni nom qui n'y figure pas. Quatre points exactement, du plus \
important au plus anecdotique. Nombres a la francaise (12 345). Ton sobre de \
salle de controle, pas de superlatifs. Un code 7500 (detournement) est \
presque toujours une erreur de saisie : dis-le s'il apparait. Les volumes \
mesurent le trafic observe par un reseau de recepteurs benevoles, tres dense \
en Europe et clairseme ailleurs."""


@dataclass
class Briefing:
    titre: str
    resume: str
    points: list[dict[str, str]]
    vigilance: str
    faits: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    cost_usd: float | None = None


def _to_jsonable(frame: pd.DataFrame) -> list[dict[str, Any]]:
    propre = frame.copy()
    for colonne in propre.columns:
        if pd.api.types.is_datetime64_any_dtype(propre[colonne]):
            propre[colonne] = propre[colonne].dt.strftime("%Y-%m-%d %H:%M UTC")
    return json.loads(propre.to_json(orient="records", force_ascii=False))


def collect_facts(sandbox: Sandbox) -> dict[str, Any]:
    """Execute les requetes de faits. Une requete en echec n'empeche pas les autres."""
    faits: dict[str, Any] = {}
    for nom, requete in FACT_QUERIES.items():
        try:
            faits[nom] = _to_jsonable(sandbox.run(requete, max_rows=10).frame)
        except Exception as exc:  # noqa: BLE001 - un fait manquant est dit, pas fatal
            faits[nom] = {"indisponible": type(exc).__name__}
    return faits


def write_briefing(
    faits: dict[str, Any], *, client: Any = None, model: str | None = None
) -> Briefing:
    """Fait rediger le briefing a partir des faits. Un seul appel, sortie structuree."""
    from skytrace.agent.loop import Usage

    if client is None:
        import anthropic

        client = anthropic.Anthropic()
    modele = model or os.environ.get("SKYTRACE_BRIEFING_MODEL", DEFAULT_MODEL)

    response = client.beta.messages.create(
        model=modele,
        max_tokens=4_000,
        system=BRIEFING_SYSTEM,
        messages=[
            {
                "role": "user",
                "content": "Faits des dernieres 24 h :\n"
                + json.dumps(faits, ensure_ascii=False, indent=1),
            }
        ],
        # Tache de redaction sur des faits fournis : peu de raisonnement utile.
        output_config={
            "effort": "low",
            "format": {"type": "json_schema", "schema": BRIEFING_SCHEMA},
        },
        betas=[FALLBACK_BETA],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("Redaction du briefing declinee par le modele.")

    texte = next(b.text for b in response.content if b.type == "text")
    contenu = json.loads(texte)
    usage = Usage()
    usage.add(response.usage)
    return Briefing(
        titre=contenu["titre"],
        resume=contenu["resume"],
        points=contenu["points"][:4],
        vigilance=contenu.get("vigilance", ""),
        faits=faits,
        model=modele,
        cost_usd=usage.cost_usd(modele),
    )
