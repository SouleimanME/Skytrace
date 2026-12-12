"""Tests de l'ingestion de la table carburant EMEP/EEA.

Le classeur de test est fabrique ici, au format .xlsx minimal (une archive zip
de fichiers XML) : la vraie table, propriete d'EUROCONTROL, n'est pas dans le
depot, et la suite de tests ne touche pas au reseau.
"""

from __future__ import annotations

import io
import zipfile

import httpx
import pyarrow.parquet as pq
import pytest
import respx

from skytrace.ingestion import carburant
from skytrace.ingestion.carburant import EEA_URL, ingest_carburant, lire_classeur

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"

EN_TETES = [
    "AIRCRAFT ID",
    "IMPACT ACFT ID",
    "Engine Type",
    "LTO or CCD",
    "ADES",
    "FORECAST DURATION",
    "FORECAST FUEL BURNT KG",
]


def _colonne(index: int) -> str:
    lettres = ""
    index += 1
    while index:
        index, reste = divmod(index - 1, 26)
        lettres = chr(65 + reste) + lettres
    return lettres


def classeur(lignes: list[list], *, feuille: str = "database", decalage: int = 1) -> bytes:
    """Un .xlsx d'une feuille : textes en chaines partagees, nombres en ligne.

    `decalage` laisse des colonnes vides a gauche, comme dans le vrai classeur :
    les colonnes sont reperees par leur en-tete, pas par leur lettre.
    """
    partagees: list[str] = []
    xml_lignes = []
    for r, ligne in enumerate(lignes, start=1):
        cellules = []
        for c, valeur in enumerate(ligne):
            ref = f"{_colonne(c + decalage)}{r}"
            if valeur is None:
                continue
            if isinstance(valeur, str):
                partagees.append(valeur)
                cellules.append(f'<c r="{ref}" t="s"><v>{len(partagees) - 1}</v></c>')
            else:
                cellules.append(f'<c r="{ref}"><v>{valeur}</v></c>')
        xml_lignes.append(f'<row r="{r}">{"".join(cellules)}</row>')

    tampon = io.BytesIO()
    with zipfile.ZipFile(tampon, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>'
            f'<sheet name="Introduction" sheetId="1" r:id="rId1"/>'
            f'<sheet name="{feuille}" sheetId="2" r:id="rId2"/>'
            "</sheets></workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "xl/sharedStrings.xml",
            f'<sst xmlns="{NS}">' + "".join(f"<si><t>{t}</t></si>" for t in partagees) + "</sst>",
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml", f'<worksheet xmlns="{NS}"><sheetData/></worksheet>'
        )
        archive.writestr(
            "xl/worksheets/sheet2.xml",
            f'<worksheet xmlns="{NS}"><sheetData>{"".join(xml_lignes)}</sheetData></worksheet>',
        )
    return tampon.getvalue()


def table_type(type_: str, moteur: str = "JET") -> list[list]:
    """Les lignes d'un type : LTO, LTO-2 et deux distances CCD."""
    return [
        [f"{type_}-1", type_, moteur, "LTO", None, None, 800.5],
        [f"{type_}-1", type_, moteur, "LTO-2", None, None, 790.0],
        [f"{type_}-1", type_, moteur, "CCD", 125, 0.25, 900.0],
        [f"{type_}-1", type_, moteur, "CCD", 250, 0.5, 1600.0],
    ]


def classeur_complet(types: int = 120) -> bytes:
    lignes = [["Base de donnees carburant"], EN_TETES]
    for i in range(types):
        lignes += table_type(f"T{i:03d}")
    return classeur(lignes)


class TestLireClasseur:
    def test_lit_les_phases_et_convertit_les_durees(self):
        table = lire_classeur(classeur_complet()).to_pandas()

        assert table["type"].nunique() == 120
        assert set(table["phase"]) == {"LTO", "LTO-2", "CCD"}
        ccd = table[(table["type"] == "T000") & (table["phase"] == "CCD")]
        assert ccd["distance_nm"].tolist() == [125.0, 250.0]
        # Le classeur donne des jours, le lac des heures.
        assert ccd["duree_h"].tolist() == [6.0, 12.0]
        assert table.loc[table["phase"] == "LTO", "carburant_kg"].iloc[0] == 800.5
        assert set(table["edition"]) == {carburant.EDITION}

    def test_ecarte_les_lignes_sans_carburant_ou_de_phase_inconnue(self):
        lignes = [EN_TETES]
        for i in range(110):
            lignes += table_type(f"T{i:03d}")
        lignes.append(["X", "T000", "JET", "CCD", 500, 1.0, "n/a"])
        lignes.append(["X", "T000", "JET", "TAXI", None, None, 50.0])
        lignes.append(["X", "", "JET", "LTO", None, None, 50.0])

        table = lire_classeur(classeur(lignes))

        assert table.num_rows == 110 * 4

    def test_refuse_une_table_trop_courte(self):
        lignes = [EN_TETES] + table_type("A320")
        with pytest.raises(ValueError, match="types seulement"):
            lire_classeur(classeur(lignes))

    def test_refuse_une_colonne_manquante(self):
        sans_carburant = EN_TETES[:-1]
        with pytest.raises(ValueError, match="colonnes absentes"):
            lire_classeur(classeur([sans_carburant, ["X", "A320", "JET", "LTO", None, None]]))

    def test_refuse_un_classeur_sans_la_feuille(self):
        with pytest.raises(ValueError, match="introuvable"):
            lire_classeur(classeur([EN_TETES], feuille="autre"))

    def test_refuse_une_archive_qui_gonfle_trop(self, monkeypatch):
        monkeypatch.setattr(carburant, "DECOMPRESSE_MAX", 1_000)
        with pytest.raises(ValueError, match="trop volumineuse"):
            lire_classeur(classeur_complet())


class TestIngestCarburant:
    @respx.mock
    def test_ecrit_la_table_dans_le_lac(self, settings):
        respx.get(EEA_URL).mock(return_value=httpx.Response(200, content=classeur_complet()))

        resultat = ingest_carburant(settings)

        assert resultat.rows == 120 * 4
        assert resultat.path == settings.raw_dir / carburant.CLE
        table = pq.read_table(resultat.path)
        assert table.schema.equals(carburant.SCHEMA, check_metadata=False)

    @respx.mock
    def test_coupe_un_telechargement_trop_gros(self, settings, monkeypatch):
        monkeypatch.setattr(carburant, "TAILLE_MAX", 1_000)
        respx.get(EEA_URL).mock(return_value=httpx.Response(200, content=classeur_complet()))

        with pytest.raises(ValueError, match="trop volumineux"):
            ingest_carburant(settings)
        assert not (settings.raw_dir / carburant.CLE).exists()

    @respx.mock
    def test_une_erreur_http_remonte(self, settings):
        respx.get(EEA_URL).mock(return_value=httpx.Response(503))

        with pytest.raises(httpx.HTTPStatusError):
            ingest_carburant(settings)


class TestRafraichissement:
    """La collecte ne retelecharge la table que tous les trois mois."""

    def test_table_recente_non_retelechargee(self, settings, monkeypatch):
        from skytrace.commandes import pipeline

        appels = []
        monkeypatch.setattr("skytrace.storage.object_age_seconds", lambda *a: 86400.0)
        monkeypatch.setattr("skytrace.ingestion.ingest_carburant", lambda s: appels.append(s))

        pipeline._maybe_refresh_carburant(settings)

        assert appels == []

    @pytest.mark.parametrize("age", [None, 91 * 86400.0])
    def test_table_absente_ou_vieille_retelechargee(self, settings, monkeypatch, age):
        from skytrace.commandes import pipeline
        from skytrace.ingestion.fleet import IngestedReference

        appels = []
        monkeypatch.setattr("skytrace.storage.object_age_seconds", lambda *a: age)
        monkeypatch.setattr(
            "skytrace.ingestion.ingest_carburant",
            lambda s: appels.append(s) or IngestedReference(uri="x", rows=1),
        )

        pipeline._maybe_refresh_carburant(settings)

        assert appels == [settings]

    def test_un_echec_n_interrompt_pas_la_collecte(self, settings, monkeypatch):
        from skytrace.commandes import pipeline

        def panne(_):
            raise httpx.ConnectError("EEA injoignable")

        monkeypatch.setattr("skytrace.storage.object_age_seconds", lambda *a: None)
        monkeypatch.setattr("skytrace.ingestion.ingest_carburant", panne)

        pipeline._maybe_refresh_carburant(settings)
