"""BilanForco : les deux modes d'import (HD + HV, puis HD + HV + HR)."""
from __future__ import annotations

import importlib.util
import io
from datetime import date
from pathlib import Path

import openpyxl
import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.modules.tableau import service as tableau_service
from app.modules.tableau.bilan_forco import lire_bilan
from app.modules.tableau.import_lignes import lignes_import
from app.modules.tableau.models import TableauImport, TableauReglagesConseil, TableauSourceRow
from app.modules.tableau.releves import criteres_releve, detail_formation
from app.modules.tableau.service import apercu_bilan_forco, export_import_annote, import_source_snapshot
from app.modules.tableau.verdict import TableauReglages

SITUATION = date(2026, 10, 31)

MODE_1 = ["N° ordre", "Membre", "Province", "Année 1", "Hd1", "Hv1", "Année 2", "Hd2", "Hv2", "Année 3", "Hd3", "Hv3", "Σ"]
MODE_2 = [
    "N° ordre", "Membre", "Province", "Année 1", "HD1", "HV1", "HR1", "Année 2", "HD2", "HV2", "HR2",
    "Année 3", "HD3", "HV3", "HR3", "Σ",
]
SANS_HD = ["N° ordre", "Membre", "Année 1", "HV1", "HR1", "Année 2", "HV2", "HR2", "Année 3", "HV3", "HR3", "Σ"]


def _xlsx(entetes, lignes) -> bytes:
    classeur = openpyxl.Workbook()
    classeur.active.append(entetes)
    for ligne in lignes:
        classeur.active.append(ligne)
    tampon = io.BytesIO()
    classeur.save(tampon)
    return tampon.getvalue()


def _ligne_2(numero, nom, hd, hv, hr, sigma, province="KINSHASA"):
    ligne = [numero, nom, province]
    for i, annee in enumerate(("2024", "2025", "2026")):
        ligne += [annee, hd[i], hv[i], hr[i]]
    return [*ligne, sigma]


def _sans_hd(numero, nom, hv, hr, sigma):
    ligne = [numero, nom]
    for i, annee in enumerate(("2024", "2025", "2026")):
        ligne += [annee, hv[i], hr[i]]
    return [*ligne, sigma]


def _ligne_1(numero, nom, hv, sigma):
    return [numero, nom, "KINSHASA", "2024", hv[0], hv[0], "2025", hv[1], hv[1], "2026", hv[2], hv[2], sigma]


async def _importer(db, user, nom, contenu, mode=None, situation=SITUATION):
    return await import_source_snapshot(
        db, user, user.organisation_id, nom, contenu, "bilan_forco", "2026", situation, bilan_mode=mode,
    )


async def _membres(db, user, lignes):
    await import_source_snapshot(
        db, user, user.organisation_id, "pp.xlsx", _xlsx(["N°Ordrre", "Nom", "Statut", "Province"], lignes),
        "personnes_physiques", "2026", SITUATION,
    )


async def _base(db, user):
    base = await tableau_service.get_base_tableau(db, [user.organisation_id], exercice="2026")
    return {m["nom"]: m for m in base["membres_a_completer"]}


async def _nb_bilans(db, user):
    return (await db.execute(select(func.count()).select_from(TableauImport).where(
        TableauImport.organisation_id == user.organisation_id, TableauImport.source_type == "bilan_forco",
    ))).scalar_one()


# --- Lecture ----------------------------------------------------------------

def test_mode_propose_d_apres_les_en_tetes():
    un = lire_bilan(_xlsx(MODE_1, [_ligne_1("EC/19.00001", "A", (40, 40, 40), 120)]), 2026)
    deux = lire_bilan(_xlsx(MODE_2, [_ligne_2("EC/19.00001", "A", (50, 50, 50), (40, 40, 40), (40, 40, 40), 120)]), 2026)
    assert (un.mode_propose, un.refus, un.annees) == (1, [], [2024, 2025, 2026])
    assert (deux.mode_propose, deux.refus, deux.annees) == (2, [], [2024, 2025, 2026])


def test_mode_1_garde_la_ligne_telle_quelle():
    lecture = lire_bilan(_xlsx(MODE_1, [_ligne_1("EC/19.00001", "A", ("60.00", "38.50", "40.00"), "120.00")]), 2026, 1)
    assert list(lecture.rows[0].raw_data) == MODE_1
    assert lecture.rows[0].raw_data["Hv2"] == "38.50"
    # Σ plafonné (120 pour 138,5) : le mode 1 ne le signalait pas à l'import, il ne le signale toujours pas.
    assert lecture.errors == [] and lecture.avertissements == []


def test_mode_2_range_les_colonnes_et_garde_sigma():
    lecture = lire_bilan(_xlsx(MODE_2, [
        _ligne_2("EC/19.00001", "A", ("111.00", "42.00", "72.00"), ("60.00", "38.50", "40.00"), ("60.00", "38.50", "21.50"), "120.00"),
    ]), 2026, 2)
    raw = lecture.rows[0].raw_data
    assert lecture.colonnes["Sheet"] == [
        "N° ordre", "Membre", "Province", "Année 1", "Hd1", "Hv1", "Hr1", "Année 2", "Hd2", "Hv2", "Hr2",
        "Année 3", "Hd3", "Hv3", "Hr3", "Σ",
    ]
    assert (raw["Hd3"], raw["Hv3"], raw["Hr3"], raw["Σ"]) == ("72.00", "40.00", "21.50", "120.00")
    assert lecture.errors == [] and lecture.ecarts_sigma == 0


def test_mode_2_sans_hd_reste_vide_jamais_zero():
    lecture = lire_bilan(_xlsx(SANS_HD, [_sans_hd("EC/19.00001", "A", (40, 0, "—"), (40, 0, None), 40)]), 2026, 2)
    raw = lecture.rows[0].raw_data
    assert [raw["Hd1"], raw["Hd2"], raw["Hd3"]] == [None] * 3
    assert (raw["Hv2"], raw["Hr2"]) == (0, 0)  # un 0 écrit reste 0
    assert raw["Hv3"] is None and raw["Hr3"] is None
    assert any("HD" in a for a in lecture.avertissements) and lecture.errors == []


@pytest.mark.parametrize("variante", [
    ["HV 1", "HR 1", "HV 2", "HR 2", "HV 3", "HR 3"],
    ["H.V.1", "H.R.1", "hv_2", "hr_2", "Hv3", "Hr3"],
    ["Validées 2024", "Retenues 2024", "Validées 2025", "Retenues 2025", "Heures validées 2026", "Heures retenues 2026"],
])
def test_mode_2_reconnait_les_variantes(variante):
    lecture = lire_bilan(_xlsx(["Σ", *reversed(variante), "Membre", "N° ordre"], [
        # L'ordre des colonnes est inversé : seul l'en-tête compte.
        [111, 31, 32, 21, 22, 11, 12, "A", "EC/19.00001"],
    ]), 2026, 2)
    assert lecture.refus == []
    raw = lecture.rows[0].raw_data
    assert [raw[c] for c in ("Hv1", "Hr1", "Hv2", "Hr2", "Hv3", "Hr3", "Σ")] == [12, 11, 22, 21, 32, 31, 111]


def _sauf(colonnes, *retirees):
    return [c for c in colonnes if c not in retirees]


@pytest.mark.parametrize("mode, entetes, attendu", [
    (2, MODE_1, "choisissez le mode 1"),
    (1, MODE_2, "choisissez le mode 2"),
    (1, _sauf(MODE_1, "Hv2"), "« Hv2 »"),
    (1, ["HV1" if c == "Hv1" else c for c in MODE_1], "doit s'intituler « Hv1 »"),
    (2, _sauf(MODE_2, "HV2"), "« HV2 »"),
    (2, _sauf(MODE_2, "HR3"), "« HR3 »"),
    (2, _sauf(MODE_2, "Σ"), "« Σ »"),
    (2, _sauf(MODE_2, "N° ordre"), "« N° ordre »"),
    (2, [*MODE_2, "HV4", "HR4"], "plus de 3 années"),
    (2, [*MODE_2, "HR1"], "figure 2 fois"),
    (2, ["N° ordre", "Membre", "HV", "HR", "HV", "HR", "HV", "HR", "Σ"], "ne disent pas leur année"),
])
def test_refus(mode, entetes, attendu):
    lecture = lire_bilan(_xlsx(entetes, [["EC/19.00001", "A"] + [1] * (len(entetes) - 2)]), 2026, mode)
    assert attendu in " ".join(lecture.refus)
    assert lecture.rows == []


def test_annees_a_l_envers_refusees_et_exercice_different_signale():
    def fichier(annees):
        return _xlsx(MODE_2, [["EC/19.00001", "A", "K", *[v for a in annees for v in (a, 1, 1, 1)], 3]])
    assert "plus ancienne" in " ".join(lire_bilan(fichier((2026, 2025, 2024)), 2026, 2).refus)
    decale = lire_bilan(fichier((2023, 2024, 2025)), 2026, 2)
    assert decale.refus == [] and "2025" in decale.avertissements[0]


def test_sigma_incoherent_signale_avec_tolerance():
    lecture = lire_bilan(_xlsx(MODE_2, [
        _ligne_2("EC/19.00001", "JUSTE", (0, 0, 0), (40, 40, 40), (40, 40, 40), 120),
        _ligne_2("EC/19.00002", "ARRONDI", (0, 0, 0), (40, 40, 40), (40, 40, 39.99), 120),
        _ligne_2("EC/19.00003", "FAUX", (0, 0, 0), (40, 40, 40), (40, 40, 30), 120),
        _ligne_2("EC/19.00004", "SANS SIGMA", (0, 0, 0), (40, 0, 0), (40, 0, 0), None),
        _ligne_2("EC/19.00005", "VIDE", (None,) * 3, (None,) * 3, (None,) * 3, None),
        _ligne_2("EC/19.00006", "TEXTE", (0, 0, 0), (40, 0, 0), ("abc", 0, 0), 40),
    ]), 2026, 2)
    signales = {r.normalized_data["membre"]: [e["message"] for e in r.errors] for r in lecture.rows if r.errors}
    assert set(signales) == {"FAUX", "SANS SIGMA", "TEXTE"}
    assert signales["FAUX"] == ["Σ (120) diffère de HR1 + HR2 + HR3 (110)"]
    assert lecture.ecarts_sigma == 2 and lecture.refus == []
    assert lecture.rows[2].raw_data["Σ"] == 120  # jamais recalculé


# --- Import, Base et verdicts ------------------------------------------------

@pytest.mark.asyncio
async def test_un_refus_n_enregistre_rien(db_session, admin_isole):
    for mode, entetes in ((2, MODE_1), (1, MODE_2), (None, MODE_2), (2, _sauf(MODE_2, "HR2"))):
        with pytest.raises(HTTPException) as refus:
            await _importer(db_session, admin_isole, "x.xlsx", _xlsx(entetes, [["EC/19.00001", "A"]]), mode)
        assert refus.value.status_code == 422
    with pytest.raises(HTTPException):
        await _importer(db_session, admin_isole, "x.xls", b"ancien format", 1)
    assert await _nb_bilans(db_session, admin_isole) == 0


@pytest.mark.asyncio
async def test_mode_2_juge_hv_par_an_et_sigma_au_total(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _membres(db_session, admin_isole, [
        [f"EC/19.9977{i}", nom, "en cabinet", "KINSHASA"]
        for i, nom in enumerate(("PLAFONNE", "RETENU COURT", "ANNEE FAIBLE"))
    ])
    contenu = _xlsx(MODE_2, [
        # HR3 est sous 20 h par le seul plafonnement : HV3 (30 h) fait foi pour le minimum annuel.
        _ligne_2("EC/19.99770", "PLAFONNE", (70, 70, 30), (60, 60, 30), (60, 60, 0), 120),
        # 130 h validées mais 110 retenues : le total jugé est Σ.
        _ligne_2("EC/19.99771", "RETENU COURT", (50, 50, 50), (45, 45, 40), (40, 40, 30), 110),
        _ligne_2("EC/19.99772", "ANNEE FAIBLE", (60, 60, 10), (60, 60, 10), (60, 60, 0), 120),
    ])
    outcome = await _importer(db_session, admin_isole, "m2.xlsx", contenu, 2)
    assert outcome.imp.bilan_mode == 2 and outcome.imp.metadata_json["bilan_mode"] == 2
    assert outcome.imp.status == "completed" and outcome.errors == []

    base = await _base(db_session, admin_isole)
    assert {n: m["formation_etat"] for n, m in base.items()} == {
        "PLAFONNE": "atteint", "RETENU COURT": "insuffisant", "ANNEE FAIBLE": "insuffisant",
    }
    assert base["RETENU COURT"]["nhv"] == 110
    detail = base["PLAFONNE"]["formation_detail"]
    assert detail["mode"] == 2 and detail["somme_colonnes"] == 120 and detail["ecart"] is False

    # Le même fichier, au même mode, reste un doublon.
    assert (await _importer(db_session, admin_isole, "m2.xlsx", contenu, 2)).duplicate_detected
    lus = await lignes_import(db_session, org, outcome.imp.id, recherche="RETENU")
    assert lus["bilan_mode"] == 2 and lus["annees"] == [2024, 2025, 2026] and lus["total"] == 1


@pytest.mark.asyncio
async def test_mode_1_verdicts_inchanges(db_session, admin_isole):
    await _membres(db_session, admin_isole, [
        ["EC/19.99780", "SUFFISANT", "en cabinet", "KINSHASA"], ["EC/19.99781", "COURT", "en cabinet", "KINSHASA"],
    ])
    outcome = await _importer(db_session, admin_isole, "m1.xlsx", _xlsx(MODE_1, [
        _ligne_1("EC/19.99780", "SUFFISANT", (60, 38.5, 40), 120), _ligne_1("EC/19.99781", "COURT", (40, 40, 30), 110),
    ]))
    assert outcome.imp.bilan_mode == 1 and outcome.imp.status == "completed"
    base = await _base(db_session, admin_isole)
    assert {n: m["formation_etat"] for n, m in base.items()} == {"SUFFISANT": "atteint", "COURT": "insuffisant"}
    detail = base["SUFFISANT"]["formation_detail"]
    assert detail["mode"] == 1 and detail["somme_colonnes"] == 138.5 and detail["ecart"] is True


def test_le_releve_dit_retenues_en_mode_2_seulement():
    heures = {"Hv1": 60, "Hv2": 60, "Hv3": 30, "Hr1": 60, "Hr2": 60, "Hr3": 0}
    membre = {"numero_ordre": "EC/19.00001", "categorie": "EC Cabinet", "nhv": 120.0, "formation_etat": "atteint"}

    def formation(bilan):
        lignes = criteres_releve({**membre, "heures_bilan": bilan}, TableauReglages(), 2026)
        return next(texte for libelle, texte, _ in lignes if libelle.startswith("Formation"))

    assert "120 h retenues" in formation({**heures, "__mode": 2})
    assert "120 h validées" in formation({**heures, "__mode": 1})
    assert "120 h validées" in formation({k: v for k, v in heures.items() if k.startswith("Hv")})
    assert detail_formation({**membre, "heures_bilan": {**heures, "__mode": 2}}, TableauReglages(), 2026)["ecart"] is False


# --- Province, recherche et fichier annoté ------------------------------------

@pytest.mark.asyncio
async def test_province_reprise_de_la_base_et_fichier_annote(db_session, admin_isole):
    org = admin_isole.organisation_id
    await _membres(db_session, admin_isole, [["EC/19.99790", "CONNU", "en cabinet", "Haut-Katanga"]])
    outcome = await _importer(db_session, admin_isole, "sans.xlsx", _xlsx(SANS_HD, [
        _sans_hd("EC/19.99790", "CONNU", (40, "38.50", 40), (40, 38.5, 40), 118.5),
        _sans_hd("EC/19.99791", "INCONNU", (1, 1, 1), (1, 1, 1), 9),
    ]), 2)
    lus = await lignes_import(db_session, org, outcome.imp.id)
    assert lus["colonnes"][:3] == ["N° ordre", "Membre", "Province"]
    connu, inconnu = ({c: v for c, v in zip(lus["colonnes"], ligne["valeurs"])} for ligne in lus["lignes"])
    assert connu["Province"] == "HAUT-KATANGA" and lus["lignes"][0]["province_reprise"] is True
    assert connu["Hd1"] is None and inconnu["Province"] is None
    assert lus["lignes"][1]["signalements"] == ["Σ (9) diffère de HR1 + HR2 + HR3 (3)"]
    assert outcome.imp.error_message == "1 ligne(s) signalée(s)"
    assert any("introuvable dans la Base pour 1 ligne" in a for a in outcome.avertissements)
    for recherche, total in (("katanga", 1), ("38,5 connu", 1), ("118,5", 1), ("katanga inconnu", 0)):
        assert (await lignes_import(db_session, org, outcome.imp.id, recherche=recherche))["total"] == total, recherche
    # La ligne importée, elle, n'a pas été touchée.
    raw = (await db_session.execute(select(TableauSourceRow.raw_data).where(TableauSourceRow.import_id == outcome.imp.id))).scalars().all()
    assert all("Province" not in r for r in raw)

    contenu, _ = await export_import_annote(db_session, org, outcome.imp.id)
    ws = openpyxl.load_workbook(io.BytesIO(contenu))["Sheet"]
    entetes = [c.value for c in ws[1]]
    assert [c for c in entetes if c[:2] in ("Hd", "Hv", "Hr")] == [f"H{l}{n}" for n in "123" for l in "dvr"]
    assert ws.cell(2, entetes.index("Hd1") + 1).value == "—"
    province = ws.cell(2, entetes.index("Province") + 1)
    assert province.value == "HAUT-KATANGA" and "Base" in province.comment.text
    assert ws.cell(3, entetes.index("Σ") + 1).fill.fgColor.rgb.endswith("FF7C80")
    # Le fichier annoté se réimporte tel quel en mode 2.
    retour = lire_bilan(contenu, 2026, 2)
    assert retour.refus == [] and retour.rows[0].raw_data["Hd1"] is None and len(retour.rows) == 2


# --- Aperçu --------------------------------------------------------------------

@pytest.mark.asyncio
async def test_apercu_annonce_les_verdicts_sans_rien_enregistrer(db_session, admin_isole):
    org = admin_isole.organisation_id
    # La formation seule fait le verdict dans ce conseil d'essai.
    db_session.add(TableauReglagesConseil(organisation_id=org, reglages={"criteres_par_categorie": {
        "EC Cabinet": {"cotisation": "ignore", "formation": "bloquant", "assurance": "ignore", "chiffre_affaires": "ignore"},
    }}))
    await db_session.commit()
    await _membres(db_session, admin_isole, [
        [f"EC/19.9976{i}", nom, "en cabinet", "KINSHASA"] for i, nom in enumerate(("PERD", "GAGNE", "ABSENT"))
    ])
    await _importer(db_session, admin_isole, "m1.xlsx", _xlsx(MODE_1, [
        _ligne_1("EC/19.99760", "PERD", (40, 40, 40), 120), _ligne_1("EC/19.99761", "GAGNE", (40, 40, 30), 110),
        _ligne_1("EC/19.99762", "ABSENT", (40, 40, 40), 120),
    ]), 1)
    avant = {n: m["conclusion"] for n, m in (await _base(db_session, admin_isole)).items()}
    contenu = _xlsx(MODE_2, [
        _ligne_2("EC/19.99760", "PERD", (40, 40, 40), (40, 40, 40), (40, 40, 20), 100),
        _ligne_2("EC/19.99761", "GAGNE", (40, 40, 40), (40, 40, 40), (40, 40, 40), 120),
    ])
    apercu = await apercu_bilan_forco(db_session, admin_isole, org, "m2.xlsx", contenu, "2026", date(2026, 11, 30))
    assert (apercu["mode_propose"], apercu["mode"], apercu["refus"], apercu["lignes"]) == (2, 2, [], 2)
    assert apercu["membres_autre_mode"] == 1  # ABSENT garde son bilan du mode 1
    assert await _nb_bilans(db_session, admin_isole) == 1
    assert {n: m["conclusion"] for n, m in (await _base(db_session, admin_isole)).items()} == avant

    # Ce que l'aperçu annonce est ce que l'import produit.
    await _importer(db_session, admin_isole, "m2.xlsx", contenu, 2, date(2026, 11, 30))
    apres = {n: m["conclusion"] for n, m in (await _base(db_session, admin_isole)).items()}
    assert avant == {"PERD": "INSCRIT", "GAGNE": "NON INSCRIT", "ABSENT": "INSCRIT"}
    assert apres == {"PERD": "NON INSCRIT", "GAGNE": "INSCRIT", "ABSENT": "INSCRIT"}
    assert [m["nom"] for m in apercu["deviennent_en_regle"]] == ["GAGNE"]
    assert [m["nom"] for m in apercu["ne_sont_plus_en_regle"]] == ["PERD"]

    refuse = await apercu_bilan_forco(db_session, admin_isole, org, "m2.xlsx", contenu, "2026", SITUATION, 1)
    assert refuse["mode_propose"] == 2 and refuse["refus"]


# --- Migration -------------------------------------------------------------------

@pytest.mark.asyncio
async def test_migration_aller_retour_sans_perte(async_engine):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    chemin = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "20261223_bilan_forco_mode.py"
    spec = importlib.util.spec_from_file_location("migration_bilan_mode", chemin)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    lire = "SELECT id, bilan_mode FROM secretariat_tableau_imports ORDER BY id"

    def jouer(connexion):
        # Une table temporaire du même nom masque la vraie : rien d'autre n'est touché.
        connexion.execute(text(
            "CREATE TEMP TABLE secretariat_tableau_imports (id int, source_type varchar(30), metadata_json jsonb) ON COMMIT DROP"))
        connexion.execute(text(
            "INSERT INTO secretariat_tableau_imports VALUES (1, 'bilan_forco', NULL), (2, 'bilan_forco', '{\"a\": 1}'), (3, 'assurances', NULL)"))
        with Operations.context(MigrationContext.configure(connexion)):
            migration.upgrade()
            assert connexion.execute(text(lire)).all() == [(1, 1), (2, 1), (3, None)]
            connexion.execute(text("UPDATE secretariat_tableau_imports SET bilan_mode = 2 WHERE id = 2"))
            migration.downgrade()
            migration.upgrade()
        assert connexion.execute(text(lire)).all() == [(1, 1), (2, 2), (3, None)]
        assert connexion.execute(text("SELECT metadata_json ->> 'a' FROM secretariat_tableau_imports WHERE id = 2")).scalar() == "1"

    async with async_engine.connect() as connexion:
        transaction = await connexion.begin()
        await connexion.run_sync(jouer)
        await transaction.rollback()
