"""Payé par ligne : une note de deux lignes, deux postes, un paiement partiel.

Le cas qui a motivé le suivi : une ligne de 100 (poste X), une de 400 (poste
Y) ; la personne paie 50 sur la première et 260 sur la seconde. Le budget, la
note et la Situation doivent dire 50 / 260 — ni le prorata (62 / 248), ni la
cascade (100 / 210).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.models.budget import BudgetExercice, BudgetPoste, StatutBudget
from app.models.caisse_centrale import CaisseCentrale
from app.models.organisation import Organisation
from app.models.service import Service
from app.models.service_rubrique import ServiceRubrique
from app.models.user import User
from app.schemas.payment import EncaissementArticleCreate, EncaissementCreate
from app.services.encaissement_ventilation import (
    Ligne,
    paye_par_ligne,
    payes_par_article,
    postes_des_parts,
    ventiler,
)

# Les écritures comptables sont générées dans le flux : sans cet import, les
# tables `compta_*` manquent aux métadonnées quand ce fichier tourne seul.
from app.modules.comptabilite import models as _compta_models  # noqa: F401

A = uuid.uuid4()
B = uuid.uuid4()
LIGNES = [
    Ligne(id=A, montant=Decimal("100.00"), budget_poste_id=1, exercice=2026, sort_order=0),
    Ligne(id=B, montant=Decimal("400.00"), budget_poste_id=2, exercice=2026, sort_order=1),
]


# ---------------------------------------------------------------------------
# La règle, isolée
# ---------------------------------------------------------------------------


def test_sans_saisie_la_ligne_la_plus_ancienne_se_paie_d_abord():
    assert ventiler(LIGNES, {}, Decimal("310")) == {A: Decimal("100.00"), B: Decimal("210.00")}


def test_la_saisie_fait_foi():
    parts = ventiler(LIGNES, {}, Decimal("310"), {A: Decimal("50"), B: Decimal("260")})
    assert parts == {A: Decimal("50.00"), B: Decimal("260.00")}
    # Chaque part va entière au poste de sa ligne : aucun prorata, aucun arrondi.
    assert postes_des_parts(LIGNES, parts, Decimal("310"), 1) == [(1, Decimal("50.00")), (2, Decimal("260.00"))]


def test_une_part_ne_depasse_pas_le_reste_de_sa_ligne():
    with pytest.raises(HTTPException) as exc:
        ventiler(LIGNES, {A: Decimal("50")}, Decimal("60"), {A: Decimal("60")})
    assert "dépasse le reste" in exc.value.detail


def test_les_parts_totalisent_le_versement():
    with pytest.raises(HTTPException) as exc:
        ventiler(LIGNES, {}, Decimal("310"), {A: Decimal("50"), B: Decimal("200")})
    assert "totalisent" in exc.value.detail


def test_une_part_hors_de_la_note_est_refusee():
    with pytest.raises(HTTPException):
        ventiler(LIGNES, {}, Decimal("10"), {uuid.uuid4(): Decimal("10")})


def test_paye_par_ligne_parts_connues_puis_regle_par_defaut():
    # Un versement saisi 50 / 260, puis 100 que rien ne ventile (avance
    # reportée) : il complète la ligne A, puis B.
    paye = paye_par_ligne(LIGNES, Decimal("410"), [{A: Decimal("50"), B: Decimal("260")}])
    assert paye == {A: Decimal("100.00"), B: Decimal("310.00")}


def test_paye_par_ligne_ne_depasse_jamais_le_paye_de_la_note():
    # Parts plus grosses que le payé (versement réduit depuis) : plafonnées.
    paye = paye_par_ligne(LIGNES, Decimal("100"), [{A: Decimal("50"), B: Decimal("260")}])
    assert sum(paye.values()) == Decimal("100")


# ---------------------------------------------------------------------------
# Le flux réel
# ---------------------------------------------------------------------------


async def _contexte(db):
    org = Organisation(nom="Ventilation", slug=f"vt-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    user = User(id=uuid.uuid4(), email=f"{uuid.uuid4().hex[:8]}@ex.com", role="admin", organisation_id=org.id)
    service = Service(organisation_id=org.id, code=f"S{uuid.uuid4().hex[:4]}", libelle="Service", is_active=True)
    exercice = BudgetExercice(organisation_id=org.id, annee=2026, statut=StatutBudget.VOTE)
    db.add_all([user, service, exercice])
    db.add(CaisseCentrale(organisation_id=org.id, solde_usd=Decimal("0"), solde_cdf=0, est_ouverte=True))
    await db.flush()
    postes = []
    for suffixe, libelle in (("X", "Cotisations"), ("Y", "Formation")):
        poste = BudgetPoste(
            organisation_id=org.id, exercice_id=exercice.id, code=f"REC-{suffixe}-{uuid.uuid4().hex[:4]}",
            libelle=libelle, type="RECETTE", active=True, montant_prevu=Decimal("100000"),
            montant_engage=0, montant_paye=0, is_deleted=False,
        )
        db.add(poste)
        postes.append(poste)
    await db.flush()
    for poste in postes:
        db.add(ServiceRubrique(service_id=service.id, budget_poste_id=poste.id, active=True))
    await db.commit()
    return org, user, service, postes


async def _note(db, monkeypatch, org, user, service, x, y, *, paye: str, payes_lignes: tuple[str, str] | None):
    from app.api.v1.endpoints.encaissements import create_encaissement

    async def faux_recu(**_kwargs):
        return f"REC-{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr("app.api.v1.endpoints.encaissements._generate_numero_recu", faux_recu)
    return await create_encaissement(
        payload=EncaissementCreate(
            type_client="personne_physique", client_sexe="M",
            client_nom="Cabinet ABC",
            libelle="Cotisation et formation",
            montant=Decimal("500"),
            montant_total=Decimal("500"),
            montant_paye=Decimal(paye),
            mode_paiement="cash",
            canal="CAISSE",
            service_id=service.id,
            budget_poste_id=x.id,
            articles=[
                EncaissementArticleCreate(
                    libelle="Cotisation", quantite=1, prix_unitaire=Decimal("100"), montant=Decimal("100"),
                    budget_poste_id=x.id,
                    montant_paye=Decimal(payes_lignes[0]) if payes_lignes else None,
                ),
                EncaissementArticleCreate(
                    libelle="Formation", quantite=1, prix_unitaire=Decimal("400"), montant=Decimal("400"),
                    budget_poste_id=y.id,
                    montant_paye=Decimal(payes_lignes[1]) if payes_lignes else None,
                ),
            ],
        ),
        background_tasks=BackgroundTasks(),
        user=user,
        tenant_id=org.id,
        db=db,
    )


@pytest.mark.asyncio
async def test_cinquante_et_deux_cent_soixante(db_session, monkeypatch):
    from app.services.encaissement_payments import record_encaissement_payment
    from app.services.notes_debit_situation import articles_par_note

    db = db_session
    org, user, service, (x, y) = await _contexte(db)
    note = await _note(db, monkeypatch, org, user, service, x, y, paye="310", payes_lignes=("50", "260"))
    await db.commit()
    note_id = uuid.UUID(str(note["id"]))

    # La réponse de la note dit le payé de chaque ligne.
    assert [Decimal(str(a["montant_paye"])) for a in note["articles"]] == [Decimal("50.00"), Decimal("260.00")]

    await db.refresh(x)
    await db.refresh(y)
    assert Decimal(x.montant_paye) == Decimal("50")
    assert Decimal(y.montant_paye) == Decimal("260")

    # La Situation des membres lit le même payé, pas sa cascade.
    articles = (await articles_par_note(db, [note_id]))[note_id]
    assert [Decimal(a["paye"]) for a in articles] == [Decimal("50.00"), Decimal("260.00")]

    # Le solde, réparti à la main : chaque ligne atteint son montant.
    lignes = {a["libelle"]: uuid.UUID(str(a["id"])) for a in note["articles"]}
    await record_encaissement_payment(
        db, organisation_id=org.id, encaissement_id=note_id, montant=Decimal("190"),
        mode_paiement="cash", reference="Solde", notes=None, user_id=user.id,
        ventilation={lignes["Cotisation"]: Decimal("50"), lignes["Formation"]: Decimal("140")},
    )
    await db.commit()
    await db.refresh(x)
    await db.refresh(y)
    assert Decimal(x.montant_paye) == Decimal("100")
    assert Decimal(y.montant_paye) == Decimal("400")
    payes = await payes_par_article(db, [note_id])
    assert payes == {lignes["Cotisation"]: Decimal("100.00"), lignes["Formation"]: Decimal("400.00")}


@pytest.mark.asyncio
async def test_sans_repartition_saisie_la_plus_ancienne_d_abord(db_session, monkeypatch):
    db = db_session
    org, user, service, (x, y) = await _contexte(db)
    note = await _note(db, monkeypatch, org, user, service, x, y, paye="310", payes_lignes=None)
    await db.commit()
    assert [Decimal(str(a["montant_paye"])) for a in note["articles"]] == [Decimal("100.00"), Decimal("210.00")]
    await db.refresh(x)
    await db.refresh(y)
    assert Decimal(x.montant_paye) == Decimal("100")
    assert Decimal(y.montant_paye) == Decimal("210")


@pytest.mark.asyncio
async def test_repartition_saisie_incoherente_refusee(db_session, monkeypatch):
    db = db_session
    org, user, service, (x, y) = await _contexte(db)
    with pytest.raises(HTTPException) as exc:
        await _note(db, monkeypatch, org, user, service, x, y, paye="310", payes_lignes=("50", "200"))
    assert exc.value.status_code == 400
    await db.rollback()


def test_export_lit_le_paye_reel_de_chaque_ligne():
    from app.api.v1.endpoints.exports import _parts_par_article

    parts = _parts_par_article(
        [
            {"id": A, "paye": Decimal("50"), "libelle": "Cotisation", "montant": Decimal("100"),
             "poste_id": 1, "poste_label": "X"},
            {"id": B, "paye": Decimal("260"), "libelle": "Formation", "montant": Decimal("400"),
             "poste_id": 2, "poste_label": "Y"},
        ],
        poste_entete_id=1,
        poste_entete_label="X",
        libelle_note="Cotisation et formation",
        montant_total=Decimal("500"),
        montant_paye=Decimal("310"),
        montant_percu=Decimal("310"),
    )
    assert [(p["montant_total"], p["montant_paye"]) for p in parts] == [
        (Decimal("100.00"), Decimal("50.00")),
        (Decimal("400.00"), Decimal("260.00")),
    ]


def test_plusieurs_lignes_sur_un_meme_poste():
    """Un poste peut porter plusieurs lignes : chacune garde son payé, le poste
    reçoit leur somme."""
    c = uuid.uuid4()
    lignes = [
        Ligne(id=A, montant=Decimal("100.00"), budget_poste_id=1, exercice=2026, sort_order=0),
        Ligne(id=B, montant=Decimal("400.00"), budget_poste_id=2, exercice=2026, sort_order=1),
        Ligne(id=c, montant=Decimal("50.00"), budget_poste_id=1, exercice=2026, sort_order=2),
    ]
    parts = ventiler(lignes, {}, Decimal("340"), {A: Decimal("50"), B: Decimal("260"), c: Decimal("30")})
    assert parts == {A: Decimal("50.00"), B: Decimal("260.00"), c: Decimal("30.00")}
    assert postes_des_parts(lignes, parts, Decimal("340"), 1) == [(1, Decimal("80.00")), (2, Decimal("260.00"))]
    # Le reste se lit ligne par ligne, même sur un poste partagé.
    paye = paye_par_ligne(lignes, Decimal("340"), [parts])
    assert paye == {A: Decimal("50.00"), B: Decimal("260.00"), c: Decimal("30.00")}
