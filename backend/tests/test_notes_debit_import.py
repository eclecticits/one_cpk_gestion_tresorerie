"""Import Excel des notes de débit des experts-comptables.

La feuille fait foi : une ligne par membre, une colonne par libellé, plus une
colonne « Arriérés ». Ces tests verrouillent ce qui en est lu, ce qui en est
refusé, et ce qui en est créé.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO

import pytest
from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import select

from app.models.budget import BudgetExercice, BudgetPoste, StatutBudget
from app.models.encaissement import Encaissement, EncaissementArticle
from app.models.encaissement_tarif import EncaissementTarif, normaliser_libelle
from app.models.expert_comptable import ExpertComptable
from app.models.note_debit_import import NoteDebitImport
from app.models.organisation import Organisation
from app.models.service import Service
from app.models.service_rubrique import ServiceRubrique
from app.models.user import User
from app.modules.tableau.models import TableauDossier, TableauImport  # la situation lit la base du Tableau
from app.services.notes_debit_import import (
    analyser,
    cle_numero_ordre,
    importer,
    lire_feuille,
    lire_montant,
)

# Les écritures comptables sont générées dans le flux : sans cet import, leurs
# tables manquent au schéma de test.
from app.modules.comptabilite import models as _compta_models  # noqa: F401


def _suffixe() -> str:
    return uuid.uuid4().hex[:6].upper()


def _classeur(lignes: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for ligne in lignes:
        ws.append(ligne)
    tampon = BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


def _classeur_structure(principales: list[list], details: list[list] | None = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Cotisations EC"
    for ligne in principales:
        ws.append(ligne)
    if details is not None:
        detail = wb.create_sheet("Détail créances")
        for ligne in details:
            detail.append(ligne)
    tampon = BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


ENTETE_STRUCTURE = [
    "N° note externe", "Date note", "N° d'ordre", "Nom / Raison sociale", "Type membre",
    "Exercice N", "Cotisation N", "Arriérés cotisations", "Pénalité APO N",
    "Arriérés pénalité APO", "Autre pénalité", "Arriérés autres pénalités",
    "Autres créances", "Total note", "Devise", "Date échéance", "Référence / décision",
    "Observation / Libellé autre créance",
]
ENTETE_DETAIL = [
    "N° note externe", "N° d'ordre", "Catégorie", "Exercice", "Montant", "Devise",
    "Motif / Libellé", "Référence / décision", "Observation",
]


AUJOURDHUI = datetime.now(timezone.utc).date()
ECHEANCE = AUJOURDHUI + timedelta(days=30)


def _ligne_structure(expert, **changements):
    valeurs = {
        "numero_externe": "ND/CPK/2026/00125",
        # Le jour même : antidater est réservé au super administrateur.
        "date_note": AUJOURDHUI.isoformat(),
        "numero_ordre": expert.numero_ordre,
        "nom": expert.nom_denomination,
        "type_membre": "SEC" if expert.type_ec == "SEC" else "EC",
        "exercice": 2026,
        "cotisation": 300,
        "arrieres_cotisation": 0,
        "penalite_apo": 0,
        "arrieres_apo": 0,
        "autre_penalite": 0,
        "arrieres_autres": 0,
        "autres_creances": 0,
        "total": 300,
        "devise": "USD",
        "date_echeance": ECHEANCE.isoformat(),
        "reference": "DEC-2026-01",
        "observation": "",
    }
    valeurs.update(changements)
    return [
        valeurs["numero_externe"], valeurs["date_note"], valeurs["numero_ordre"], valeurs["nom"],
        valeurs["type_membre"], valeurs["exercice"], valeurs["cotisation"],
        valeurs["arrieres_cotisation"], valeurs["penalite_apo"], valeurs["arrieres_apo"],
        valeurs["autre_penalite"], valeurs["arrieres_autres"], valeurs["autres_creances"],
        valeurs["total"], valeurs["devise"], valeurs["date_echeance"], valeurs["reference"],
        valeurs["observation"],
    ]


def _postes_structure(analyse, postes):
    correspondance = {
        "COTISATION_ANNUELLE": postes["cot"].id,
        "ARRIERE_COTISATION": postes["arr"].id,
        "PENALITE_APO": postes["pen"].id,
        "ARRIERE_PENALITE_APO": postes["pen"].id,
        "AUTRE_PENALITE": postes["pen"].id,
        "ARRIERE_AUTRE_PENALITE": postes["pen"].id,
        "AUTRE_CREANCE": postes["cot"].id,
    }
    return {colonne["cle"]: correspondance[colonne["categorie"]] for colonne in analyse.colonnes}


# ---------------------------------------------------------------------------
# Lecture, sans base
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "brut, attendu",
    [
        (600, Decimal("600.00")),
        (450.5, Decimal("450.50")),
        ("1 500", Decimal("1500.00")),
        ("1.500,00", Decimal("1500.00")),
        ("1,500.00", Decimal("1500.00")),
        ("$600", Decimal("600.00")),
        ("600 USD", Decimal("600.00")),
        ("12,5", Decimal("12.50")),
        (None, None),
        ("", None),
        ("-", None),
    ],
)
def test_un_montant_se_lit_sous_toutes_ses_formes(brut, attendu):
    assert lire_montant(brut) == attendu


def test_une_cellule_en_toutes_lettres_n_est_pas_un_zero():
    """« exonéré » importé comme 0 effacerait une dette sans que personne l'ait décidé."""
    with pytest.raises(ValueError):
        lire_montant("exonéré")


def test_le_numero_d_ordre_se_rapproche_malgre_la_ponctuation():
    assert cle_numero_ordre("EC-0412") == cle_numero_ordre("ec 412") == "EC412"
    assert cle_numero_ordre(412.0) == "412"


def test_les_colonnes_se_classent_et_le_titre_est_saute():
    contenu = _classeur(
        [
            ["Notes de débit 2026 — Conseil provincial"],
            [],
            ["N°", "N° d'ordre", "Nom", "Province", "Cotisation 2026", "Pénalité AG", "Arriérés", "Total"],
            [1, "EC-1", "KABONGO", "Kinshasa", 600, 100, 450, 1150],
            [2, "EC-2", "LUBAMBA", "Kinshasa", 450, None, None, 450],
        ]
    )
    feuille = lire_feuille(contenu)

    assert feuille.ligne_entete == 3
    assert [c.libelle for c in feuille.colonnes] == ["Cotisation 2026", "Pénalité AG", "Arriérés"]
    assert [c.arrieres for c in feuille.colonnes] == [False, False, True]
    ignorees = {i["libelle"] for i in feuille.ignorees}
    assert {"N°", "Province", "Total"} <= ignorees
    # Le n° de ligne est celui du fichier : c'est là que l'utilisateur ira corriger.
    assert [n for n, _ in feuille.lignes] == [4, 5]


def test_le_releve_comptable_ignore_compte_reglements_et_solde_final():
    contenu = _classeur(
        [
            [
                "N°Compte", "N° Ordre", "NOMS", "E-mail", "Statut/NIF", "Solde Initial",
                "Ariérés Pénalités", "Cotisation 2026", "Pénalités 2026",
                "Reglement du 01/01 au 03/11/2026", "Solde au 03/11/2026",
            ],
            [4111010001, "EC/18.00001", "KABONGO", "k@example.cd", "Indépendant", 300, 100, 600, 50, 400, 650],
        ]
    )

    feuille = lire_feuille(contenu)

    assert [c.libelle for c in feuille.colonnes] == [
        "Solde Initial", "Ariérés Pénalités", "Cotisation 2026", "Pénalités 2026",
    ]
    assert [c.arrieres for c in feuille.colonnes] == [True, True, False, False]
    ignorees = {i["libelle"]: i["raison"] for i in feuille.ignorees}
    assert "Référence comptable" in ignorees["N°Compte"]
    assert "jamais créé comme dette" in ignorees["Reglement du 01/01 au 03/11/2026"]
    assert "Solde de contrôle" in ignorees["Solde au 03/11/2026"]
    assert feuille.col_total is None


def test_une_feuille_sans_identite_est_refusee():
    with pytest.raises(HTTPException) as exc:
        lire_feuille(_classeur([["Cotisation", "Pénalité"], [600, 100]]))
    assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# Analyse et import, avec la base
# ---------------------------------------------------------------------------


async def _contexte(db):
    org = Organisation(nom="Notes ND", slug=f"nd-{uuid.uuid4().hex[:8]}", is_active=True)
    db.add(org)
    await db.flush()
    service = Service(organisation_id=org.id, code=f"S{_suffixe()}", libelle="Trésorerie", is_active=True)
    exercice = BudgetExercice(organisation_id=org.id, annee=2026, statut=StatutBudget.VOTE)
    db.add_all([service, exercice])
    await db.flush()
    user = User(
        id=uuid.uuid4(),
        email=f"{uuid.uuid4().hex[:8]}@ex.com",
        role="admin",
        organisation_id=org.id,
        service_id=service.id,
    )
    db.add(user)
    postes = {}
    for cle, libelle in (("cot", "Cotisations des membres"), ("pen", "Pénalités"), ("arr", "Arriérés de cotisations")):
        poste = BudgetPoste(
            organisation_id=org.id, exercice_id=exercice.id, code=f"R-{cle}-{_suffixe()}",
            libelle=libelle, type="RECETTE", active=True, montant_prevu=Decimal("100000"),
            montant_engage=0, montant_paye=0, is_deleted=False,
        )
        db.add(poste)
        postes[cle] = poste
    await db.flush()
    for poste in postes.values():
        db.add(ServiceRubrique(service_id=service.id, budget_poste_id=poste.id, active=True))
    sfx = _suffixe()
    experts = {
        "ec": ExpertComptable(numero_ordre=f"EC-{sfx}1", nom_denomination="KABONGO Jean", type_ec="EC", active=True),
        "sal": ExpertComptable(numero_ordre=f"EC-{sfx}2", nom_denomination="LUBAMBA Paul", type_ec="EC", active=True),
        "sec": ExpertComptable(numero_ordre=f"SEC-{sfx}3", nom_denomination="CABINET XYZ", type_ec="SEC", active=True),
    }
    db.add_all(experts.values())
    await db.commit()
    return org, user, service, postes, experts


def _fichier(experts, *, inconnu: bool = False, total_faux: bool = False) -> bytes:
    lignes = [
        ["N° d'ordre", "Nom", "Cotisation 2026", "Pénalité AG", "Arriérés", "Total"],
        [experts["ec"].numero_ordre, "KABONGO", 600, 300, 450, 1350],
        [experts["sal"].numero_ordre, "LUBAMBA", 450, None, None, 999 if total_faux else 450],
        [experts["sec"].numero_ordre, "CABINET XYZ", 4200, None, 1500, 5700],
    ]
    if inconnu:
        lignes.append(["EC-INCONNU-999", "FANTOME", 600, None, None, 600])
    return _classeur(lignes)


def _postes_choisis(analyse_reponse_colonnes, postes) -> dict[str, int]:
    par_libelle = {"Cotisation 2026": postes["cot"].id, "Pénalité AG": postes["pen"].id, "Arriérés": postes["arr"].id}
    return {c["cle"]: par_libelle[c["libelle"]] for c in analyse_reponse_colonnes}


@pytest.mark.asyncio
async def test_l_analyse_signale_sans_rien_ecrire(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)

    analyse = await analyser(
        db, tenant_id=org.id, user=user, contenu=_fichier(experts, inconnu=True, total_faux=True), service_id=service.id
    )

    statuts = {l.numero_ordre: l for l in analyse.lignes}
    assert statuts["EC-INCONNU-999"].statut == "erreur"
    assert any("Total du fichier" in a for a in statuts[experts["sal"].numero_ordre].avertissements)
    assert statuts[experts["ec"].numero_ordre].total == Decimal("1350.00")
    # Le poste d'arriérés se devine au libellé, faute de lien d'exercice précédent.
    arrieres = next(c for c in analyse.colonnes if c["arrieres"])
    assert arrieres["poste_suggere_id"] == postes["arr"].id
    nb = (await db.execute(select(Encaissement).where(Encaissement.organisation_id == org.id))).scalars().all()
    assert nb == []


@pytest.mark.asyncio
async def test_l_import_cree_une_note_par_ligne_et_une_ligne_par_colonne(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _fichier(experts, inconnu=True)
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)

    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="nd_2026.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_choisis(analyse.colonnes, postes),
    )

    assert resultat["nb_notes"] == 3
    assert resultat["nb_lignes_ecartees"] == 1  # le n° inconnu
    assert Decimal(resultat["montant_total"]) == Decimal("7500.00")
    assert Decimal(resultat["montant_arrieres"]) == Decimal("1950.00")

    notes = (
        await db.execute(select(Encaissement).where(Encaissement.organisation_id == org.id))
    ).scalars().all()
    par_expert = {n.expert_comptable_id: n for n in notes}
    sec = par_expert[experts["sec"].id]
    assert sec.type_client == "sec"
    assert sec.statut_paiement == "non_paye"
    assert sec.montant_paye == Decimal("0.00")
    assert sec.numero_recu.startswith("ND-")
    assert sec.note_debit_import_id == uuid.UUID(resultat["import_id"])
    assert par_expert[experts["ec"].id].type_client == "expert_comptable"

    articles = (
        await db.execute(
            select(EncaissementArticle)
            .where(EncaissementArticle.encaissement_id == par_expert[experts["ec"].id].id)
            .order_by(EncaissementArticle.sort_order)
        )
    ).scalars().all()
    assert [(a.libelle, a.montant, a.budget_poste_id) for a in articles] == [
        ("Cotisation 2026", Decimal("600.00"), postes["cot"].id),
        ("Pénalité AG", Decimal("300.00"), postes["pen"].id),
        ("Arriérés", Decimal("450.00"), postes["arr"].id),
    ]
    enregistrement = await db.get(NoteDebitImport, uuid.UUID(resultat["import_id"]))
    assert enregistrement.organisation_id == org.id and enregistrement.nb_notes == 3


@pytest.mark.asyncio
async def test_reimporter_le_meme_fichier_ne_double_pas_les_dettes(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _fichier(experts)
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    choix = _postes_choisis(analyse.colonnes, postes)
    await importer(db, tenant_id=org.id, user=user, fichier="a.xlsx", contenu=contenu, service_id=service.id, postes=choix)

    seconde = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert all(l.doublon for l in seconde.lignes)

    with pytest.raises(HTTPException) as exc:
        await importer(db, tenant_id=org.id, user=user, fichier="a.xlsx", contenu=contenu, service_id=service.id, postes=choix)
    assert exc.value.status_code == 400
    nb = (await db.execute(select(Encaissement).where(Encaissement.organisation_id == org.id))).scalars().all()
    assert len(nb) == 3


@pytest.mark.asyncio
async def test_un_poste_manquant_n_importe_rien(db_session):
    """Tout ou rien : une colonne sans poste bloque l'import entier, pas seulement ses lignes."""
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _classeur(
        [
            ["N° d'ordre", "Nom", "Frais divers"],
            [experts["ec"].numero_ordre, "KABONGO", 50],
        ]
    )
    with pytest.raises(HTTPException) as exc:
        await importer(db, tenant_id=org.id, user=user, fichier="b.xlsx", contenu=contenu, service_id=service.id, postes={})
    assert "Frais divers" in exc.value.detail
    nb = (await db.execute(select(NoteDebitImport).where(NoteDebitImport.organisation_id == org.id))).scalars().all()
    assert nb == []


@pytest.mark.asyncio
async def test_le_tarif_regle_donne_le_poste_et_la_quantite(db_session):
    """Un libellé tarifé s'impute sur le poste du tarif ; 300 à 100 l'unité, c'est 3 × 100."""
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    db.add(
        EncaissementTarif(
            organisation_id=org.id, libelle="Pénalité AG", libelle_normalise=normaliser_libelle("Pénalité AG"),
            montant=Decimal("100"), devise="USD", budget_poste_code=postes["pen"].code, is_active=True,
        )
    )
    await db.commit()
    contenu = _classeur(
        [
            ["N° d'ordre", "Nom", "Pénalité AG"],
            [experts["ec"].numero_ordre, "KABONGO", 300],
            [experts["sal"].numero_ordre, "LUBAMBA", 150],
        ]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    (colonne,) = analyse.colonnes
    assert colonne["poste_impose"] and colonne["poste_suggere_id"] == postes["pen"].id
    lubamba = next(l for l in analyse.lignes if l.expert.id == experts["sal"].id)
    assert any("tarif" in a for a in lubamba.avertissements)

    await importer(db, tenant_id=org.id, user=user, fichier="c.xlsx", contenu=contenu, service_id=service.id, postes={})

    articles = {
        n.expert_comptable_id: a
        for n, a in (
            await db.execute(
                select(Encaissement, EncaissementArticle)
                .join(EncaissementArticle, EncaissementArticle.encaissement_id == Encaissement.id)
                .where(Encaissement.organisation_id == org.id)
            )
        ).all()
    }
    kabongo = articles[experts["ec"].id]
    assert (kabongo.quantite, kabongo.prix_unitaire, kabongo.tarif_force) == (Decimal("3.00"), Decimal("100.00"), False)
    # 150 ne tombe pas juste : le montant du fichier est retenu, et l'écart se sait.
    lub = articles[experts["sal"].id]
    assert (lub.montant, lub.tarif_force) == (Decimal("150.00"), True)


@pytest.mark.asyncio
async def test_la_liste_retrouve_les_notes_d_un_import_et_totalise_la_selection(db_session):
    from app.api.v1.endpoints.notes_debit import lister_notes

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _fichier(experts)
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="d.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_choisis(analyse.colonnes, postes),
    )

    async def lister(**params):
        defauts = dict(q=None, statut="impayees", type_client=None, import_id=None, limit=2, offset=0)
        return await lister_notes(**{**defauts, **params}, tenant_id=org.id, user=user, db=db)

    page = await lister(import_id=uuid.UUID(resultat["import_id"]))
    # Deux lignes sur la page, mais les totaux portent sur les trois notes.
    assert len(page["items"]) == 2 and page["total"] == 3
    assert Decimal(page["totaux"]["reste_du"]) == Decimal("7500.00")

    seules_sec = await lister(type_client="sec")
    assert [n["expert"]["id"] for n in seules_sec["items"]] == [str(experts["sec"].id)]

    par_nom = await lister(q="LUBAMBA")
    assert par_nom["total"] == 1 and par_nom["items"][0]["reste_du"] == "450.00"


# ---------------------------------------------------------------------------
# Lot 2 : fiche, impression, relevé, mise en demeure
# ---------------------------------------------------------------------------


async def _importer_fichier(db, org, user, service, postes, experts):
    contenu = _fichier(experts)
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    return await importer(
        db, tenant_id=org.id, user=user, fichier="lot2.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_choisis(analyse.colonnes, postes),
    )


@pytest.mark.asyncio
async def test_la_fiche_raconte_l_emission_et_les_versements(db_session):
    from app.api.v1.endpoints.notes_debit import fiche_note
    from app.models.caisse_centrale import CaisseCentrale
    from app.services.encaissement_payments import record_encaissement_payment

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    db.add(CaisseCentrale(organisation_id=org.id, solde_usd=Decimal("0"), solde_cdf=0, est_ouverte=True))
    await db.commit()
    resultat = await _importer_fichier(db, org, user, service, postes, experts)
    note_id = next(n["id"] for n in resultat["notes"] if n["nom"] == "KABONGO Jean")
    await record_encaissement_payment(
        db, organisation_id=org.id, encaissement_id=uuid.UUID(note_id), montant=Decimal("600"),
        mode_paiement="cash", reference=None, notes=None, user_id=user.id,
    )
    await db.commit()

    fiche = await fiche_note(note_id=uuid.UUID(note_id), tenant_id=org.id, user=user, db=db)

    assert [a["libelle"] for a in fiche["articles"]] == ["Cotisation 2026", "Pénalité AG", "Arriérés"]
    assert fiche["statut_paiement"] == "partiel" and fiche["reste_du"] == "750.00"
    assert fiche["nb_paiements"] == 1
    assert fiche["import"]["fichier"] == "lot2.xlsx"
    types = [e["type"] for e in fiche["historique"]]
    assert types[0] == "emission" and "paiement" in types
    assert "lot2.xlsx" in fiche["historique"][0]["libelle"]


@pytest.mark.asyncio
async def test_un_import_s_imprime_d_un_bloc(db_session):
    from app.api.v1.endpoints.notes_debit import documents_a_imprimer

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    resultat = await _importer_fichier(db, org, user, service, postes, experts)

    documents = await documents_a_imprimer(
        ids=None, import_id=uuid.UUID(resultat["import_id"]), tenant_id=org.id, user=user, db=db
    )

    assert len(documents["notes"]) == 3
    sec = next(n for n in documents["notes"] if n["type_client"] == "sec")
    assert [(a["libelle"], a["montant"]) for a in sec["articles"]] == [
        ("Cotisation 2026", "4200.00"), ("Arriérés", "1500.00"),
    ]
    assert "comptes" in documents


@pytest.mark.asyncio
async def test_la_mise_en_demeure_porte_sur_tout_ce_que_le_membre_doit(db_session):
    from app.api.v1.endpoints.notes_debit import MiseEnDemeurePayload, fiche_note, mettre_en_demeure

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _importer_fichier(db, org, user, service, postes, experts)

    releve = await mettre_en_demeure(
        expert_id=experts["sec"].id, payload=MiseEnDemeurePayload(delai_jours=15),
        tenant_id=org.id, user=user, db=db,
    )

    assert Decimal(releve["total_du"]) == Decimal("5700.00")
    assert releve["delai_jours"] == 15 and releve["echeance"]
    fiche = await fiche_note(note_id=uuid.UUID(releve["notes"][0]["id"]), tenant_id=org.id, user=user, db=db)
    assert fiche["nb_mises_en_demeure"] == 1
    assert any(e["type"] == "mise_en_demeure" for e in fiche["historique"])


@pytest.mark.asyncio
async def test_on_ne_met_pas_en_demeure_un_membre_qui_ne_doit_rien(db_session):
    from app.api.v1.endpoints.notes_debit import MiseEnDemeurePayload, mettre_en_demeure

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    with pytest.raises(HTTPException) as exc:
        await mettre_en_demeure(
            expert_id=experts["ec"].id, payload=MiseEnDemeurePayload(), tenant_id=org.id, user=user, db=db
        )
    assert exc.value.status_code == 400


# ---------------------------------------------------------------------------
# Lot 3 : tableau de bord, régularité pour le Tableau
# ---------------------------------------------------------------------------


async def _avec_caisse(db, org):
    from app.models.caisse_centrale import CaisseCentrale

    db.add(CaisseCentrale(organisation_id=org.id, solde_usd=Decimal("0"), solde_cdf=0, est_ouverte=True))
    await db.commit()


async def _payer(db, org, user, note_id, montant):
    from app.services.encaissement_payments import record_encaissement_payment

    await record_encaissement_payment(
        db, organisation_id=org.id, encaissement_id=uuid.UUID(note_id), montant=Decimal(str(montant)),
        mode_paiement="cash", reference=None, notes=None, user_id=user.id,
    )
    await db.commit()


@pytest.mark.asyncio
async def test_le_tableau_de_bord_totalise_l_exercice(db_session):
    from datetime import datetime, timezone

    from app.api.v1.endpoints.notes_debit import tableau_de_bord

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _avec_caisse(db, org)
    resultat = await _importer_fichier(db, org, user, service, postes, experts)
    lubamba = next(n["id"] for n in resultat["notes"] if n["nom"] == "LUBAMBA Paul")
    await _payer(db, org, user, lubamba, 450)

    bord = await tableau_de_bord(annee=datetime.now(timezone.utc).year, tenant_id=org.id, user=user, db=db)

    kpi = bord["kpi"]
    assert Decimal(kpi["emis"]) == Decimal("7500.00")
    assert Decimal(kpi["encaisse"]) == Decimal("450.00")
    assert Decimal(kpi["reste_total"]) == Decimal("7050.00")
    assert kpi["taux_recouvrement"] == 6.0
    assert kpi["membres_non_en_regle"] == 2  # LUBAMBA a soldé
    # 300 de pénalité sur la note de KABONGO, intacte : due en entier.
    assert Decimal(kpi["penalites_dues"]) == Decimal("300.00")
    assert {t["type_client"] for t in bord["par_type"]} == {"expert_comptable", "sec"}
    assert bord["par_libelle"][0]["libelle"] == "Cotisation 2026"
    assert bord["top_debiteurs"][0]["nom"] == "CABINET XYZ"
    assert sum(t["nb"] for t in bord["anciennete"]) == 2


@pytest.mark.asyncio
async def test_situation_membre_separe_cotisations_penalites_autres_et_reglements(db_session):
    from app.api.v1.endpoints.notes_debit import situation_membres

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _avec_caisse(db, org)
    numero = "ND/SITUATION/1"
    contenu = _classeur_structure(
        [
            ENTETE_STRUCTURE,
            _ligne_structure(
                experts["ec"], numero_externe=numero, cotisation=600,
                arrieres_cotisation=300, penalite_apo=100, arrieres_apo=50,
                autres_creances=250, total=1300, observation="Formation IFRS 2026",
            ),
        ],
        [
            ENTETE_DETAIL,
            [numero, experts["ec"].numero_ordre, "ARRIERE_COTISATION", 2025, 300, "USD", "Cotisation 2025", "", ""],
            [numero, experts["ec"].numero_ordre, "ARRIERE_PENALITE_APO", 2025, 50, "USD", "Pénalité 2025", "DEC-25", ""],
        ],
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert not analyse.lignes[0].erreurs
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="situation.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )
    await _payer(db, org, user, resultat["notes"][0]["id"], 500)

    reponse = await situation_membres(
        annee=2026, q=None, type_client=None, statut="toutes", limit=25, offset=0,
        tenant_id=org.id, user=user, db=db,
    )

    assert reponse["total"] == 1
    ligne = reponse["items"][0]
    assert Decimal(ligne["cotisations_anterieures"]) == Decimal("300.00")
    assert Decimal(ligne["penalites_anterieures"]) == Decimal("50.00")
    assert Decimal(ligne["cotisation_n"]) == Decimal("600.00")
    assert Decimal(ligne["penalites_n"]) == Decimal("100.00")
    assert Decimal(ligne["autres_creances"]) == Decimal("250.00")
    assert Decimal(ligne["reglements"]) == Decimal("500.00")
    assert Decimal(ligne["reste_du"]) == Decimal("800.00")
    assert ligne["statut"] == "partiel"
    assert ligne["autres_details"][0]["libelle"] == "Formation IFRS 2026"


@pytest.mark.asyncio
async def test_situation_impute_le_plus_ancien_avant_l_avance_et_cherche_comme_l_encaissement(db_session):
    from sqlalchemy import update

    from app.api.v1.endpoints.notes_debit import situation_membres
    from app.models.encaissement import EncaissementArticle

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _avec_caisse(db, org)
    numero = "ND/SITUATION/2"
    contenu = _classeur_structure(
        [
            ENTETE_STRUCTURE,
            _ligne_structure(
                experts["ec"], numero_externe=numero, cotisation=600, arrieres_cotisation=300, total=900,
            ),
        ],
        [
            ENTETE_DETAIL,
            [numero, experts["ec"].numero_ordre, "ARRIERE_COTISATION", 2025, 300, "USD", "Cotisation 2025", "", ""],
        ],
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert not analyse.lignes[0].erreurs
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="situation.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )
    note_id = uuid.UUID(resultat["notes"][0]["id"])
    # La cotisation de la note devient celle de 2027 : une cotisation anticipative.
    await db.execute(
        update(EncaissementArticle)
        .where(EncaissementArticle.encaissement_id == note_id, EncaissementArticle.exercice == 2026)
        .values(exercice=2027)
    )
    await db.commit()
    await _payer(db, org, user, str(note_id), 500)

    async def situation(q=None):
        return await situation_membres(
            annee=2026, q=q, type_client=None, statut="toutes", limit=25, offset=0,
            tenant_id=org.id, user=user, db=db,
        )

    ligne = (await situation())["items"][0]
    # 300 soldent d'abord 2025 ; les 200 restants sont une avance, pas un reste.
    assert Decimal(ligne["cotisations_anterieures"]) == Decimal("300.00")
    assert Decimal(ligne["reglements"]) == Decimal("300.00")
    assert Decimal(ligne["reste_du"]) == Decimal("0.00")
    assert Decimal(ligne["avance_n_plus_1"]) == Decimal("200.00")
    assert ligne["statut"] == "en_avance"

    # Mots dans n'importe quel ordre, sans accents ni casse.
    assert (await situation("jean kabongo"))["total"] == 1
    assert (await situation("dupont"))["total"] == 0


@pytest.mark.asyncio
async def test_la_regularite_distingue_en_regle_debiteur_et_sans_note(db_session):
    from datetime import datetime, timezone

    from app.api.v1.endpoints.notes_debit import regularite_membres

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _avec_caisse(db, org)
    contenu = _classeur(
        [
            ["N° d'ordre", "Nom", "Cotisation 2026"],
            [experts["ec"].numero_ordre, "KABONGO", 600],
            [experts["sal"].numero_ordre, "LUBAMBA", 450],
        ]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="r.xlsx", contenu=contenu, service_id=service.id,
        postes={analyse.colonnes[0]["cle"]: postes["cot"].id},
    )
    await _payer(db, org, user, next(n["id"] for n in resultat["notes"] if n["nom"] == "LUBAMBA Paul"), 450)

    annee = datetime.now(timezone.utc).year
    ids = ",".join(str(experts[k].id) for k in ("ec", "sal", "sec"))
    reponse = await regularite_membres(expert_ids=ids, annee=annee, tenant_id=org.id, user=user, db=db)

    membres = reponse["membres"]
    assert reponse["tableau"] == annee + 1
    assert membres[str(experts["ec"].id)]["statut"] == "non_en_regle"
    assert membres[str(experts["ec"].id)]["reste_du"] == "600.00"
    assert membres[str(experts["sal"].id)]["statut"] == "en_regle"
    assert membres[str(experts["sec"].id)]["statut"] == "sans_note"


@pytest.mark.asyncio
async def test_la_situation_reprend_les_membres_du_tableau_sans_note(db_session):
    from app.api.v1.endpoints.notes_debit import situation_membres

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _classeur([["N° d'ordre", "Nom", "Cotisation 2026"], [experts["ec"].numero_ordre, "KABONGO", 600]])
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    await importer(
        db, tenant_id=org.id, user=user, fichier="t.xlsx", contenu=contenu, service_id=service.id,
        postes={analyse.colonnes[0]["cle"]: postes["cot"].id},
    )

    async def situation(**filtres):
        return await situation_membres(
            **{"annee": 2026, "q": None, "type_client": None, "statut": "toutes", "attestation": None, **filtres},
            limit=25, offset=0, tenant_id=org.id, user=user, db=db,
        )

    # Sans base au Tableau, la situation reste celle des seules notes.
    assert (await situation())["total"] == 1

    imp = TableauImport(
        organisation_id=org.id, user_id=user.id, exercice="2026", date_situation=date(2026, 9, 1),
        source_type="tableau", file_name="base.xlsx", status="completed",
    )
    db.add(imp)
    await db.flush()
    db.add_all(
        TableauDossier(
            organisation_id=org.id, import_id=imp.id, exercice="2026", numero_ordre=numero, nom=nom, categorie=categorie
        )
        for numero, nom, categorie in (
            (experts["ec"].numero_ordre, "KABONGO", "EC Cabinet"),
            (experts["sec"].numero_ordre, "CABINET", "Société"),
            ("EC/99.09999", "INCONNU AU REFERENTIEL", "EC Salarié"),
        )
    )
    await db.flush()

    reponse = await situation()
    assert reponse["total"] == 3
    par_numero = {i["expert"]["numero_ordre"]: i for i in reponse["items"]}
    # Celui qui a une note garde sa situation de caisse, une seule fois.
    assert par_numero[experts["ec"].numero_ordre]["statut"] == "en_retard"
    sec = par_numero[experts["sec"].numero_ordre]
    assert sec["statut"] == "sans_note" and sec["expert"]["id"] == str(experts["sec"].id)
    assert sec["total_creances"] == "0.00" and sec["reste_du"] == "0.00" and sec["type_client"] == "sec"
    # Au Tableau mais sans fiche au référentiel : listé, sans identifiant.
    assert par_numero["EC/99.09999"]["expert"]["id"] is None
    # Aucun montant n'entre dans les totaux.
    assert reponse["totaux"]["reste_du"] == "600.00"

    assert (await situation(statut="sans_note"))["total"] == 2
    assert (await situation(statut="en_regle"))["total"] == 0
    assert (await situation(type_client="sec"))["total"] == 1
    assert (await situation(q="inconnu referentiel"))["total"] == 1
    assert (await situation(q="9999"))["items"][0]["expert"]["numero_ordre"] == "EC/99.09999"


@pytest.mark.asyncio
async def test_l_attestation_comptable_met_en_ordre_sans_toucher_aux_montants(db_session):
    from app.api.v1.endpoints.notes_debit import (
        AttestationsIn,
        attester_cotisations,
        regularite_membres,
        situation_membres,
    )
    from app.modules.tableau import verdict as V
    from app.services.notes_debit_situation import cotisations_par_numero

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _avec_caisse(db, org)
    contenu = _classeur(
        [
            ["N° d'ordre", "Nom", "Cotisation 2026", "Pénalité AG"],
            [experts["ec"].numero_ordre, "KABONGO", 600, None],
            [experts["sal"].numero_ordre, "LUBAMBA", 450, 100],
        ]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="a.xlsx", contenu=contenu, service_id=service.id,
        postes={analyse.colonnes[0]["cle"]: postes["cot"].id, analyse.colonnes[1]["cle"]: postes["pen"].id},
    )
    cle = cle_numero_ordre(experts["ec"].numero_ordre)
    cle_sec = cle_numero_ordre(experts["sec"].numero_ordre)

    async def situation(attestation=None):
        return await situation_membres(
            annee=2026, q=None, type_client=None, statut="toutes", attestation=attestation, limit=25, offset=0,
            tenant_id=org.id, user=user, db=db,
        )

    avant = await cotisations_par_numero(db, org.id, 2026)
    assert avant[cle]["etat"] == "non_payee"
    assert cle_sec not in avant

    # La comptabilité atteste : un membre avec une note impayée, un autre sans note.
    reponse = await attester_cotisations(
        AttestationsIn(expert_ids=[experts["ec"].id, experts["sec"].id], annee=2026),
        tenant_id=org.id, user=user, db=db,
    )
    assert reponse["modifies"] == 2

    cotisations = await cotisations_par_numero(db, org.id, 2026)
    assert cotisations[cle]["payee"] is True and cotisations[cle]["attestee"] is True
    # Les montants restent ceux des notes : rien n'est soldé artificiellement.
    assert cotisations[cle]["reste_n"] == "600.00"
    assert V.etat_cotisation("EC Cabinet", cotisations[cle], False) == "payee"
    assert cotisations[cle_sec]["payee"] is True and cotisations[cle_sec]["nb_notes"] == 0
    # L'attestation vaut pour son exercice seulement.
    assert not (await cotisations_par_numero(db, org.id, 2027)).get(cle, {}).get("attestee")

    ligne = (await situation())["items"][0]
    assert ligne["statut"] == "en_retard" and ligne["reste_du"] == "600.00"
    assert ligne["attestation"]["par"]
    # L'attestation n'ajoute rien à la situation de caisse : le membre attesté
    # sans note n'y entre pas.
    assert (await situation("attestes"))["total"] == 1
    assert (await situation("non_attestes"))["total"] == 1
    assert str(experts["sec"].id) not in [i["expert"]["id"] for i in (await situation())["items"]]

    ids = ",".join(str(experts[k].id) for k in ("ec", "sal"))
    membres = (await regularite_membres(expert_ids=ids, annee=2026, tenant_id=org.id, user=user, db=db))["membres"]
    assert membres[str(experts["ec"].id)]["statut"] == "en_regle"
    assert membres[str(experts["ec"].id)]["atteste"] is True
    assert membres[str(experts["sal"].id)]["atteste"] is False

    # Attester deux fois ne crée rien de plus.
    encore = await attester_cotisations(
        AttestationsIn(expert_ids=[experts["ec"].id], annee=2026), tenant_id=org.id, user=user, db=db
    )
    assert encore["modifies"] == 0

    # La caisse encaisse : l'attestation disparaît, la situation des notes fait foi.
    await _payer(db, org, user, resultat["notes"][0]["id"], 200)
    ligne = next(i for i in (await situation())["items"] if i["expert"]["id"] == str(experts["ec"].id))
    assert ligne["reglements"] == "200.00" and ligne["reste_du"] == "400.00"
    assert ligne["statut"] == "partiel" and ligne["attestation"] is None
    assert (await situation("attestes"))["total"] == 0
    apres = await cotisations_par_numero(db, org.id, 2026)
    assert "attestee" not in apres[cle] and apres[cle]["etat"] == "partielle"
    membres = (await regularite_membres(expert_ids=ids, annee=2026, tenant_id=org.id, user=user, db=db))["membres"]
    assert membres[str(experts["ec"].id)]["atteste"] is False
    assert membres[str(experts["ec"].id)]["statut"] == "non_en_regle"
    # Le membre sans note n'a rien encaissé : son attestation tient.
    assert apres[cle_sec]["attestee"] is True

    # Retirer l'attestation à la main rend aussi la main au calcul des notes.
    retrait = await attester_cotisations(
        AttestationsIn(expert_ids=[experts["ec"].id, experts["sec"].id], annee=2026, en_ordre=False),
        tenant_id=org.id, user=user, db=db,
    )
    assert retrait["modifies"] == 1
    assert cle_sec not in await cotisations_par_numero(db, org.id, 2026)

    # L'attestation couvre tout : une pénalité impayée n'empêche pas d'être en règle
    # pour le Tableau, et la caisse garde son reste dû tel quel.
    avant_sal = (await regularite_membres(expert_ids=str(experts["sal"].id), annee=2026, tenant_id=org.id, user=user, db=db))
    assert avant_sal["membres"][str(experts["sal"].id)]["reste_du"] == "550.00"
    await attester_cotisations(
        AttestationsIn(expert_ids=[experts["sal"].id], annee=2026), tenant_id=org.id, user=user, db=db
    )
    sal = (await regularite_membres(expert_ids=str(experts["sal"].id), annee=2026, tenant_id=org.id, user=user, db=db))[
        "membres"
    ][str(experts["sal"].id)]
    assert sal["atteste"] is True and sal["statut"] == "en_regle"
    assert sal["reste_du"] == "550.00" and sal["nb_notes_dues"] == 1
    ligne_sal = next(i for i in (await situation())["items"] if i["expert"]["id"] == str(experts["sal"].id))
    assert ligne_sal["statut"] == "en_retard" and ligne_sal["reste_du"] == "550.00"


# Catégories d'import (onglets, comme l'import national des experts)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_l_onglet_ec_refuse_une_sec_et_l_onglet_sec_un_expert(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _fichier(experts)

    onglet_ec = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id, categorie="ec")
    erreurs_ec = {l.expert.id: l.statut for l in onglet_ec.lignes}
    assert erreurs_ec[experts["sec"].id] == "erreur"
    assert erreurs_ec[experts["ec"].id] != "erreur"

    onglet_sec = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id, categorie="sec")
    statuts_sec = {l.expert.id: l.statut for l in onglet_sec.lignes}
    assert statuts_sec[experts["sec"].id] != "erreur"
    assert statuts_sec[experts["ec"].id] == "erreur"


@pytest.mark.asyncio
async def test_l_onglet_penalites_signale_une_colonne_qui_n_en_est_pas_une(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    analyse = await analyser(
        db, tenant_id=org.id, user=user, contenu=_fichier(experts), service_id=service.id, categorie="penalites"
    )
    avertis = {c["libelle"]: c["avertissement"] for c in analyse.colonnes}
    assert avertis["Pénalité AG"] is None and avertis["Arriérés"] is None
    assert avertis["Cotisation 2026"]


@pytest.mark.asyncio
async def test_les_notes_d_un_conseil_n_existent_pas_pour_un_autre(db_session):
    """Chaque tenant est indépendant : ni ses notes, ni ses doublons ne débordent."""
    from app.api.v1.endpoints.notes_debit import lister_notes

    db = db_session
    org_a, user_a, service_a, postes_a, experts = await _contexte(db)
    contenu = _fichier(experts)
    analyse = await analyser(db, tenant_id=org_a.id, user=user_a, contenu=contenu, service_id=service_a.id)
    await importer(
        db, tenant_id=org_a.id, user=user_a, fichier="a.xlsx", contenu=contenu,
        service_id=service_a.id, postes=_postes_choisis(analyse.colonnes, postes_a),
    )

    org_b, user_b, service_b, postes_b, _ = await _contexte(db)
    vue_b = await lister_notes(
        q=None, statut="toutes", type_client=None, import_id=None, limit=50, offset=0,
        tenant_id=org_b.id, user=user_b, db=db,
    )
    assert vue_b["total"] == 0
    # Les mêmes membres, dans l'autre conseil : rien n'y est encore émis.
    analyse_b = await analyser(db, tenant_id=org_b.id, user=user_b, contenu=contenu, service_id=service_b.id)
    assert not any(l.doublon for l in analyse_b.lignes)


# ---------------------------------------------------------------------------
# Modèle structuré : en-tête + détail des créances par exercice
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_import_structure_cotisation_arrieres_apo_et_numero_externe(db_session):
    """La ventilation détaillée devient bien une ligne métier par exercice."""
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    numero = "ND/CPK/2026/00125"
    contenu = _classeur_structure(
        [
            ENTETE_STRUCTURE,
            _ligne_structure(
                experts["ec"], numero_externe=numero, cotisation=300,
                arrieres_cotisation=900, penalite_apo=100, arrieres_apo=100, total=1400,
            ),
        ],
        [
            ENTETE_DETAIL,
            [numero, experts["ec"].numero_ordre, "ARRIERE_COTISATION", 2023, 300, "USD", "Cotisation 2023", "", ""],
            [numero, experts["ec"].numero_ordre, "ARRIERE_COTISATION", 2024, 300, "USD", "Cotisation 2024", "", ""],
            [numero, experts["ec"].numero_ordre, "ARRIERE_COTISATION", 2025, 300, "USD", "Cotisation 2025", "", ""],
            [numero, experts["ec"].numero_ordre, "ARRIERE_PENALITE_APO", 2025, 100, "USD", "Pénalité APO 2025", "DEC-2025", ""],
        ],
    )
    analyse = await analyser(
        db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id, categorie="toutes"
    )
    assert analyse.format_import == "structure"
    assert analyse.lignes[0].erreurs == []
    assert [(c.categorie, c.exercice, c.montant) for c in analyse.lignes[0].creances] == [
        ("ARRIERE_COTISATION", 2023, Decimal("300.00")),
        ("ARRIERE_COTISATION", 2024, Decimal("300.00")),
        ("ARRIERE_COTISATION", 2025, Decimal("300.00")),
        ("ARRIERE_PENALITE_APO", 2025, Decimal("100.00")),
        ("COTISATION_ANNUELLE", 2026, Decimal("300.00")),
        ("PENALITE_APO", 2026, Decimal("100.00")),
    ]

    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="structure.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes), categorie="toutes",
    )
    note = await db.get(Encaissement, uuid.UUID(resultat["notes"][0]["id"]))
    assert note.numero_note_externe == numero
    assert note.numero_recu.startswith("ND-") and note.numero_recu != numero
    assert note.exercice == 2026 and note.date_echeance == ECHEANCE
    lignes = (
        await db.execute(
            select(EncaissementArticle)
            .where(EncaissementArticle.encaissement_id == note.id)
            .order_by(EncaissementArticle.sort_order)
        )
    ).scalars().all()
    assert [(ligne.categorie, ligne.exercice) for ligne in lignes] == [
        ("ARRIERE_COTISATION", 2023),
        ("ARRIERE_COTISATION", 2024),
        ("ARRIERE_COTISATION", 2025),
        ("ARRIERE_PENALITE_APO", 2025),
        ("COTISATION_ANNUELLE", 2026),
        ("PENALITE_APO", 2026),
    ]
    assert Decimal(resultat["montant_arrieres"]) == Decimal("1000.00")


@pytest.mark.asyncio
async def test_import_structure_sans_numero_externe_et_autre_penalite_motivee(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    contenu = _classeur_structure(
        [
            ENTETE_STRUCTURE,
            _ligne_structure(
                experts["ec"], numero_externe="", cotisation=300, autre_penalite=75,
                total=375, observation="Absence non justifiée à la réunion",
            ),
        ]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert not analyse.lignes[0].erreurs
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="sans-numero.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )
    note = await db.get(Encaissement, uuid.UUID(resultat["notes"][0]["id"]))
    assert note.numero_note_externe is None and note.numero_recu.startswith("ND-")
    autre = (
        await db.execute(
            select(EncaissementArticle).where(
                EncaissementArticle.encaissement_id == note.id,
                EncaissementArticle.categorie == "AUTRE_PENALITE",
            )
        )
    ).scalar_one()
    assert autre.libelle == "Absence non justifiée à la réunion"


@pytest.mark.asyncio
async def test_structure_bloque_numero_externe_et_cotisation_deja_emis(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    premier = _classeur_structure([ENTETE_STRUCTURE, _ligne_structure(experts["ec"])])
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=premier, service_id=service.id)
    await importer(
        db, tenant_id=org.id, user=user, fichier="premier.xlsx", contenu=premier,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )

    meme_numero = await analyser(db, tenant_id=org.id, user=user, contenu=premier, service_id=service.id)
    codes = {p.code for p in meme_numero.lignes[0].problemes}
    assert {"NUMERO_EXTERNE_EXISTANT", "DOUBLON_COTISATION"} <= codes

    autre_numero = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(experts["ec"], numero_externe="ND/CPK/2026/99999")]
    )
    seconde = await analyser(db, tenant_id=org.id, user=user, contenu=autre_numero, service_id=service.id)
    assert any(p.code == "DOUBLON_COTISATION" for p in seconde.lignes[0].problemes)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("changements", "code"),
    [
        ({"numero_ordre": "EC/INCONNU"}, "MEMBRE_INTROUVABLE"),
        ({"exercice": 1899}, "EXERCICE_INVALIDE"),
        ({"cotisation": -1, "total": -1}, "MONTANT_INVALIDE"),
        ({"devise": "EUR"}, "DEVISE_INVALIDE"),
        # Les montants sont tenus en USD : une note en CDF serait relue en dollars.
        ({"devise": "CDF"}, "DEVISE_INVALIDE"),
        ({"date_note": (AUJOURDHUI - timedelta(days=40)).isoformat()}, "DATE_ANTERIEURE"),
        ({"total": 999}, "TOTAL_INCOHERENT"),
        ({"arrieres_cotisation": 300, "total": 600}, "ARRIERE_NON_VENTILE"),
    ],
)
async def test_structure_signale_precisement_les_valeurs_invalides(db_session, changements, code):
    db = db_session
    org, user, service, _postes, experts = await _contexte(db)
    contenu = _classeur_structure([ENTETE_STRUCTURE, _ligne_structure(experts["ec"], **changements)])
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    probleme = next(p for p in analyse.lignes[0].problemes if p.code == code)
    assert probleme.ligne == 2 and probleme.champ and probleme.message


@pytest.mark.asyncio
async def test_structure_refuse_categorie_inconnue_et_autre_penalite_sans_motif(db_session):
    db = db_session
    org, user, service, _postes, experts = await _contexte(db)
    numero = "ND/CPK/2026/00125"
    contenu = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(experts["ec"], cotisation=0, total=50)],
        [
            ENTETE_DETAIL,
            [numero, experts["ec"].numero_ordre, "PENALITE_INVENTEE", 2026, 25, "USD", "?", "", ""],
            [numero, experts["ec"].numero_ordre, "AUTRE_PENALITE", 2026, 25, "USD", "", "", ""],
        ],
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert {p.code for p in analyse.lignes[0].problemes} >= {"CATEGORIE_INCONNUE", "LIBELLE_REQUIS"}


@pytest.mark.asyncio
async def test_structure_refuse_un_exercice_posterieur_au_budget_en_cours(db_session):
    # Le budget du contexte est 2026 : une cotisation 2027 y serait imputée,
    # puis reportée en arriérés à la clôture.
    db = db_session
    org, user, service, _postes, experts = await _contexte(db)
    contenu = _classeur_structure([ENTETE_STRUCTURE, _ligne_structure(experts["ec"], exercice=2027)])

    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)

    probleme = next(p for p in analyse.lignes[0].problemes if p.code == "EXERCICE_HORS_BUDGET")
    assert probleme.champ == "Exercice N"
    assert "passez le budget sur 2027" in probleme.message
    assert analyse.lignes[0].statut == "erreur"


@pytest.mark.asyncio
async def test_situation_et_tableau_de_bord_partent_de_l_exercice_budgetaire(db_session):
    from app.api.v1.endpoints.notes_debit import situation_membres, tableau_de_bord
    from app.models.print_settings import PrintSettings

    db = db_session
    org, user, _service, _postes, _experts = await _contexte(db)
    # Le budget 2027 ouvert et retenu dans les réglages : N bascule, quelle que
    # soit l'année civile.
    db.add(BudgetExercice(organisation_id=org.id, annee=2027, statut=StatutBudget.BROUILLON))
    db.add(PrintSettings(organisation_id=org.id, fiscal_year=2027))
    await db.commit()

    situation = await situation_membres(
        annee=None, q=None, type_client=None, statut="toutes", limit=25, offset=0,
        tenant_id=org.id, user=user, db=db,
    )
    bord = await tableau_de_bord(annee=None, tenant_id=org.id, user=user, db=db)

    assert (situation["annee"], situation["exercice_courant"]) == (2027, 2027)
    assert (bord["annee"], bord["exercice_courant"]) == (2027, 2027)


@pytest.mark.asyncio
async def test_structure_exige_un_libelle_pour_une_autre_creance(db_session):
    db = db_session
    org, user, service, _postes, experts = await _contexte(db)
    contenu = _classeur_structure(
        [
            ENTETE_STRUCTURE,
            _ligne_structure(experts["ec"], cotisation=0, autres_creances=250, total=250, observation=""),
        ]
    )

    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)

    probleme = next(p for p in analyse.lignes[0].problemes if p.code == "LIBELLE_REQUIS")
    assert probleme.champ == "Observation"
    assert "libellé" in probleme.message


@pytest.mark.asyncio
async def test_recherche_numero_externe_et_document_pdf_detaille(db_session):
    from app.api.v1.endpoints.notes_debit import documents_a_imprimer, lister_notes

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    numero = "ND/CPK/2026/00888"
    contenu = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(experts["ec"], numero_externe=numero, cotisation=300, penalite_apo=100, total=400)]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="pdf.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )
    liste = await lister_notes(
        q="00888", statut="toutes", type_client=None, import_id=None, exercice=2026,
        limit=50, offset=0, tenant_id=org.id, user=user, db=db,
    )
    assert liste["total"] == 1 and liste["items"][0]["numero_note_externe"] == numero
    documents = await documents_a_imprimer(
        ids=resultat["notes"][0]["id"], import_id=None, tenant_id=org.id, user=user, db=db
    )
    document = documents["notes"][0]
    assert document["numero_note_externe"] == numero
    assert document["numero_recu"].startswith("ND-")
    assert [(a["categorie"], a["exercice"]) for a in document["articles"]] == [
        ("COTISATION_ANNUELLE", 2026), ("PENALITE_APO", 2026),
    ]


@pytest.mark.asyncio
async def test_ancienne_note_sans_metadonnees_reste_consultable(db_session):
    from app.api.v1.endpoints.notes_debit import fiche_note

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    note = Encaissement(
        organisation_id=org.id, numero_recu="ND-LEGACY-1", type_client="expert_comptable",
        expert_comptable_id=experts["ec"].id, libelle="Ancienne cotisation", montant=Decimal("250"),
        montant_total=Decimal("250"), montant_paye=0, montant_percu=0, devise_perception="USD",
        taux_change_applique=1, budget_poste_id=postes["cot"].id, service_id=service.id,
        statut_paiement="non_paye", mode_paiement="cash", canal="CAISSE", created_by=user.id,
    )
    db.add(note)
    await db.flush()
    db.add(EncaissementArticle(
        organisation_id=org.id, encaissement_id=note.id, libelle="Ancienne cotisation",
        quantite=1, prix_unitaire=250, montant=250, budget_poste_id=postes["cot"].id,
    ))
    await db.commit()

    fiche = await fiche_note(note_id=note.id, tenant_id=org.id, user=user, db=db)
    assert Decimal(fiche["montant_total"]) == Decimal("250.00")
    assert fiche["articles"][0]["categorie"] == "LEGACY"


@pytest.mark.asyncio
async def test_structure_super_admin_reprend_une_note_a_sa_date(db_session):
    """Reprise d'une note historique : la date du fichier est retenue pour le seul super administrateur."""
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    user.role = "super_admin"
    await db.commit()
    jour = AUJOURDHUI - timedelta(days=40)
    contenu = _classeur_structure([ENTETE_STRUCTURE, _ligne_structure(experts["ec"], date_note=jour.isoformat())])
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert not analyse.lignes[0].erreurs
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="reprise.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )
    note = await db.get(Encaissement, uuid.UUID(resultat["notes"][0]["id"]))
    assert note.date_encaissement.date() == jour


@pytest.mark.asyncio
async def test_tableau_de_bord_compte_une_note_reprise_dans_son_exercice(db_session):
    """Une note de l'exercice passé saisie aujourd'hui compte pour cet exercice-là."""
    from app.api.v1.endpoints.notes_debit import tableau_de_bord

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    passe = AUJOURDHUI.year - 1
    contenu = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(experts["ec"], exercice=passe, numero_externe="ND/OLD/1")]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id)
    assert not analyse.lignes[0].erreurs
    await importer(
        db, tenant_id=org.id, user=user, fichier="passe.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes),
    )
    bord = await tableau_de_bord(annee=passe, tenant_id=org.id, user=user, db=db)
    assert Decimal(bord["kpi"]["emis"]) == Decimal("300.00")


def _classeur_onglet(entete: list[str], ligne: list, titre: str) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = titre
    ws.append(entete)
    ws.append(ligne)
    tampon = BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


@pytest.mark.asyncio
async def test_modele_penalites_sans_colonne_cotisation_est_reconnu(db_session):
    """Le modèle « Pénalités » n'a pas de colonne « Cotisation N » : il reste le format structuré."""
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    expert = experts["ec"]
    contenu = _classeur_onglet(
        ["N° note externe", "Date note", "N° d'ordre", "Nom", "Exercice N", "Pénalité APO N",
         "Autre pénalité", "Total note", "Référence / décision", "Observation"],
        ["ND/PEN/1", AUJOURDHUI.isoformat(), expert.numero_ordre, expert.nom_denomination,
         AUJOURDHUI.year, 100, 50, 150, "DEC-1", "Absence au Conseil"],
        "Pénalités",
    )
    analyse = await analyser(
        db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id, categorie="penalites"
    )
    assert analyse.format_import == "structure"
    assert not analyse.lignes[0].erreurs
    assert {c.categorie for c in analyse.lignes[0].creances} == {"PENALITE_APO", "AUTRE_PENALITE"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("onglet", "changements"),
    [
        ("ec", {"penalite_apo": 100, "total": 400}),
        ("penalites", {}),
    ],
)
async def test_chaque_onglet_refuse_les_creances_d_un_autre(db_session, onglet, changements):
    db = db_session
    org, user, service, _postes, experts = await _contexte(db)
    contenu = _classeur_structure([ENTETE_STRUCTURE, _ligne_structure(experts["ec"], **changements)])
    analyse = await analyser(
        db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id, categorie=onglet
    )
    assert any(p.code == "CATEGORIE_HORS_ONGLET" for p in analyse.lignes[0].problemes)


# ---------------------------------------------------------------------------
# Réimport : actualiser une famille de créances, reporter le surplus
# ---------------------------------------------------------------------------


async def _importer_structure(db, org, user, service, postes, lignes, actualiser=None):
    contenu = _classeur_structure([ENTETE_STRUCTURE, *lignes])
    analyse = await analyser(
        db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id, actualiser=actualiser,
    )
    resultat = await importer(
        db, tenant_id=org.id, user=user, fichier="reimport.xlsx", contenu=contenu,
        service_id=service.id, postes=_postes_structure(analyse, postes), actualiser=actualiser,
    )
    return analyse, resultat


async def _articles(db, note_id):
    return {
        a.categorie: a.montant
        for a in (
            await db.execute(select(EncaissementArticle).where(EncaissementArticle.encaissement_id == uuid.UUID(note_id)))
        ).scalars().all()
    }


@pytest.mark.asyncio
async def test_reimport_actualise_les_seules_penalites(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    ec = experts["ec"]
    _a, premier = await _importer_structure(
        db, org, user, service, postes,
        [_ligne_structure(ec, numero_externe="ND/R/1", cotisation=600, penalite_apo=100, total=700)],
    )
    note_id = premier["notes"][0]["id"]

    # La cotisation du fichier (999) est ignorée : seules les pénalités changent.
    analyse, resultat = await _importer_structure(
        db, org, user, service, postes,
        [_ligne_structure(ec, numero_externe="ND/R/1", cotisation=999, penalite_apo=150, total=1149)],
        actualiser=["penalites"],
    )

    assert analyse.lignes[0].actualisation["action"] == "actualiser"
    assert resultat["nb_notes"] == 0 and resultat["nb_notes_actualisees"] == 1
    note = await db.get(Encaissement, uuid.UUID(note_id))
    await db.refresh(note)
    assert note.montant_total == Decimal("750.00")
    assert await _articles(db, note_id) == {"COTISATION_ANNUELLE": Decimal("600.00"), "PENALITE_APO": Decimal("150.00")}

    # Le même fichier une seconde fois : rien ne change, rien n'est créé.
    contenu = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(ec, numero_externe="ND/R/1", cotisation=999, penalite_apo=150, total=1149)]
    )
    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id,
                             actualiser=["penalites"])
    assert analyse.lignes[0].actualisation["action"] == "inchangee"
    with pytest.raises(HTTPException) as exc:
        await importer(db, tenant_id=org.id, user=user, fichier="x.xlsx", contenu=contenu, service_id=service.id,
                       postes=_postes_structure(analyse, postes), actualiser=["penalites"])
    assert "déjà à jour" in exc.value.detail


@pytest.mark.asyncio
async def test_reimport_sans_numero_retrouve_la_note_du_membre_et_refuse_de_la_vider(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    ec = experts["ec"]
    await _importer_structure(
        db, org, user, service, postes,
        [_ligne_structure(ec, numero_externe="", penalite_apo=100, cotisation=0, total=100)],
    )
    contenu = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(ec, numero_externe="", cotisation=0, penalite_apo=0, total=0)]
    )

    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id,
                             actualiser=["penalites"])

    codes = {p.code for p in analyse.lignes[0].problemes}
    assert "NOTE_VIDEE" in codes and "MONTANT_INVALIDE" not in codes


@pytest.mark.asyncio
async def test_surplus_d_une_note_actualisee_regle_la_note_suivante_et_revient_si_on_annule(db_session):
    from app.models.caisse_centrale import CaisseCentrale
    from app.models.payment_history import PaymentHistory
    from app.services.encaissement_payments import cancel_encaissement_payment

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    await _avec_caisse(db, org)
    ec = experts["ec"]
    _a, premier = await _importer_structure(
        db, org, user, service, postes,
        [
            _ligne_structure(ec, numero_externe="ND/S/1", cotisation=600, penalite_apo=100, total=700),
            _ligne_structure(ec, numero_externe="ND/S/2", cotisation=0, autres_creances=250, total=250,
                             observation="Formation IFRS"),
        ],
    )
    n1, n2 = (n["id"] for n in premier["notes"])
    await _payer(db, org, user, n1, 700)

    async def etat():
        caisse = (await db.execute(select(CaisseCentrale).where(CaisseCentrale.organisation_id == org.id))).scalar_one()
        await db.refresh(caisse)
        realise = Decimal("0")
        for poste in postes.values():
            await db.refresh(poste)
            realise += poste.montant_paye
        notes = [await db.get(Encaissement, uuid.UUID(i)) for i in (n1, n2)]
        for n in notes:
            await db.refresh(n)
        return caisse.solde_usd, realise, [(n.montant_total, n.montant_paye) for n in notes]

    avant = await etat()

    # La pénalité de ND/S/1 est levée : 100 payés de trop règlent ND/S/2.
    _a, resultat = await _importer_structure(
        db, org, user, service, postes,
        [_ligne_structure(ec, numero_externe="ND/S/1", cotisation=600, penalite_apo=0, total=600)],
        actualiser=["penalites"],
    )

    assert [r["montant"] for r in resultat["avances_reportees"]] == ["100.00"]
    caisse, realise, notes = await etat()
    assert (caisse, realise) == (avant[0], avant[1])  # ni argent créé, ni budget en double
    assert notes == [(Decimal("600.00"), Decimal("600.00")), (Decimal("250.00"), Decimal("100.00"))]
    reporte = (
        await db.execute(select(PaymentHistory).where(PaymentHistory.encaissement_id == uuid.UUID(n2)))
    ).scalar_one()
    assert reporte.avance_source_id is not None and reporte.montant == Decimal("100.00")

    # Annuler le versement reporté rend l'argent à ND/S/1, pas à la caisse.
    await cancel_encaissement_payment(
        db, organisation_id=org.id, payment_id=reporte.id, motif_annulation="test", user_id=user.id,
    )
    await db.commit()
    caisse, realise, notes = await etat()
    assert (caisse, realise) == (avant[0], avant[1])
    assert notes == [(Decimal("600.00"), Decimal("700.00")), (Decimal("250.00"), Decimal("0.00"))]


@pytest.mark.asyncio
async def test_reimport_ne_cree_pas_une_seconde_cotisation_sous_un_autre_numero(db_session):
    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    ec = experts["ec"]
    await _importer_structure(
        db, org, user, service, postes, [_ligne_structure(ec, numero_externe="ND/C/1", cotisation=600, total=600)]
    )
    contenu = _classeur_structure(
        [ENTETE_STRUCTURE, _ligne_structure(ec, numero_externe="ND/C/2", cotisation=600, total=600)]
    )

    analyse = await analyser(db, tenant_id=org.id, user=user, contenu=contenu, service_id=service.id,
                             actualiser=["cotisation"])

    probleme = next(p for p in analyse.lignes[0].problemes if p.code == "DOUBLON_COTISATION")
    assert "ND/C/1" in probleme.message


# ---------------------------------------------------------------------------
# Paramètres : rattachement des colonnes de la situation au budget
# ---------------------------------------------------------------------------


async def test_les_rattachements_se_proposent_puis_s_enregistrent_par_code(db_session):
    from app.services.notes_debit_rattachements import categorie_membre, enregistrer, parametres

    org, user, _service, postes, _experts = await _contexte(db_session)

    initial = await parametres(db_session, org.id)
    assert initial["rattachements"] == []
    # « Arriérés de cotisations » est le seul poste qui le dise : il est proposé,
    # sans être enregistré.
    assert {"colonne": "cotisations_anterieures", "categorie_membre": "*",
            "budget_poste_code": postes["arr"].code} in initial["suggestions"]

    await enregistrer(db_session, org.id, user.id, [
        {"colonne": "cotisation_n", "categorie_membre": "EC Cabinet", "budget_poste_code": postes["cot"].code},
        {"colonne": "penalites_n", "categorie_membre": "*", "budget_poste_code": postes["pen"].code},
        {"colonne": "autres_creances", "categorie_membre": "*", "budget_poste_code": ""},
    ])
    await db_session.commit()
    apres = await parametres(db_session, org.id)
    assert {(r["colonne"], r["categorie_membre"], r["budget_poste_code"]) for r in apres["rattachements"]} == {
        ("cotisation_n", "EC Cabinet", postes["cot"].code),
        ("penalites_n", "*", postes["pen"].code),
    }
    assert apres["suggestions"] == []

    with pytest.raises(HTTPException) as erreur:
        await enregistrer(db_session, org.id, user.id, [
            {"colonne": "cotisation_n", "categorie_membre": "*", "budget_poste_code": "INCONNU-999"},
        ])
    assert erreur.value.status_code == 422

    assert categorie_membre("SEC", "Cabinet") == "Société"
    assert categorie_membre("EC", "En Cabinet") == "EC Cabinet"
    assert categorie_membre("EC", "Indépendant") == "EC Indépendant"
    assert categorie_membre("EC", "Salarié") == "EC Salarié"


@pytest.mark.asyncio
async def test_situation_range_les_notes_sans_nature_par_le_poste_des_parametres(db_session):
    """Une note ancienne n'a qu'un poste : le réglage dit sa colonne, pas « Autres créances »."""
    from app.api.v1.endpoints.notes_debit import situation_membres
    from app.services.notes_debit_rattachements import enregistrer

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    experts["ec"].statut_professionnel = "En Cabinet"
    await enregistrer(db, org.id, user.id, [
        {"colonne": "cotisation_n", "categorie_membre": "EC Cabinet", "budget_poste_code": postes["cot"].code},
        # Un même poste pour les deux familles antérieures : le libellé départage.
        {"colonne": "cotisations_anterieures", "categorie_membre": "*", "budget_poste_code": postes["arr"].code},
        {"colonne": "penalites_anterieures", "categorie_membre": "*", "budget_poste_code": postes["arr"].code},
        {"colonne": "penalites_n", "categorie_membre": "*", "budget_poste_code": postes["pen"].code},
    ])

    def note(numero: str, libelle: str, poste, montant: int, *, article: bool) -> Encaissement:
        n = Encaissement(
            organisation_id=org.id, numero_recu=numero, type_client="expert_comptable",
            expert_comptable_id=experts["ec"].id, libelle=libelle, montant=Decimal(montant),
            montant_total=Decimal(montant), montant_paye=0, montant_percu=0, devise_perception="USD",
            taux_change_applique=1, budget_poste_id=poste.id, budget_poste_code=poste.code,
            service_id=service.id, statut_paiement="non_paye", mode_paiement="cash", canal="CAISSE",
            created_by=user.id, date_encaissement=datetime(2026, 3, 1, tzinfo=timezone.utc),
        )
        n._avec_article = article  # type: ignore[attr-defined]
        return n

    notes = [
        note("ND-P-1", "Relevé", postes["cot"], 600, article=False),
        note("ND-P-2", "Pénalité pour absence AG", postes["pen"], 100, article=False),
        note("ND-P-3", "Arriérés de cotisation", postes["arr"], 300, article=True),
        note("ND-P-4", "Arriérés de pénalités", postes["arr"], 40, article=True),
    ]
    db.add_all(notes)
    await db.flush()
    for n in notes:
        if n._avec_article:  # type: ignore[attr-defined]
            db.add(EncaissementArticle(
                organisation_id=org.id, encaissement_id=n.id, libelle=n.libelle, exercice=2026,
                quantite=1, prix_unitaire=n.montant_total, montant=n.montant_total,
                budget_poste_id=n.budget_poste_id,
            ))
    await db.commit()

    reponse = await situation_membres(
        annee=2026, q=None, type_client=None, statut="toutes", limit=25, offset=0,
        tenant_id=org.id, user=user, db=db,
    )
    ligne = reponse["items"][0]
    assert Decimal(ligne["cotisation_n"]) == Decimal("600.00")
    assert Decimal(ligne["penalites_n"]) == Decimal("100.00")
    assert Decimal(ligne["cotisations_anterieures"]) == Decimal("300.00")
    assert Decimal(ligne["penalites_anterieures"]) == Decimal("40.00")
    assert Decimal(ligne["autres_creances"]) == Decimal("0.00")


@pytest.mark.asyncio
async def test_le_tableau_lit_la_cotisation_dans_la_situation_des_notes(db_session):
    """Cotisation réglée = cotisation N et arriérés de cotisation soldés ; sans note, l'import fait foi."""
    from app.modules.tableau.service import _cotisation_effective
    from app.services.notes_debit_rattachements import enregistrer
    from app.services.notes_debit_situation import cotisations_par_numero

    db = db_session
    org, user, service, postes, experts = await _contexte(db)
    experts["ec"].statut_professionnel = "En Cabinet"
    experts["sal"].statut_professionnel = "Salarié"
    await enregistrer(db, org.id, user.id, [
        {"colonne": "cotisation_n", "categorie_membre": "*", "budget_poste_code": postes["cot"].code},
        {"colonne": "cotisations_anterieures", "categorie_membre": "*", "budget_poste_code": postes["arr"].code},
    ])

    def note(numero: str, expert, poste, montant: int, paye: int) -> Encaissement:
        return Encaissement(
            organisation_id=org.id, numero_recu=numero, type_client="expert_comptable",
            expert_comptable_id=expert.id, libelle="Cotisation", montant=Decimal(montant),
            montant_total=Decimal(montant), montant_paye=Decimal(paye), montant_percu=Decimal(paye),
            devise_perception="USD", taux_change_applique=1, budget_poste_id=poste.id,
            budget_poste_code=poste.code, service_id=service.id,
            statut_paiement="complet" if paye >= montant else ("partiel" if paye else "non_paye"),
            mode_paiement="cash", canal="CAISSE", created_by=user.id,
            date_encaissement=datetime(2026, 2, 1, tzinfo=timezone.utc),
        )

    db.add_all([
        note("ND-T-1", experts["ec"], postes["cot"], 600, 600),
        # Cotisation 2026 soldée, mais 300 d'arriérés de cotisation encore
        # dus : le membre n'est pas « cotisation réglée ».
        note("ND-T-2", experts["sal"], postes["arr"], 300, 0),
        note("ND-T-3", experts["sal"], postes["cot"], 450, 450),
    ])
    await db.commit()

    cotisations = await cotisations_par_numero(db, org.id, 2026)
    ec = cotisations[cle_numero_ordre(experts["ec"].numero_ordre)]
    assert ec["etat"] == "payee" and ec["payee"] is True
    sal = cotisations[cle_numero_ordre(experts["sal"].numero_ordre)]
    assert sal["payee"] is False and sal["etat"] == "partielle"
    assert cle_numero_ordre(experts["sec"].numero_ordre) not in cotisations

    # Les notes priment sur l'import ; sans note, l'import reste.
    assert _cotisation_effective(experts["ec"].numero_ordre, False, cotisations) is True
    assert _cotisation_effective(experts["sal"].numero_ordre, True, cotisations) is False
    assert _cotisation_effective(experts["sec"].numero_ordre, True, cotisations) is True


@pytest.mark.asyncio
async def test_les_postes_de_cotisation_du_tableau_reconnaissent_une_ligne_sans_nature(db_session):
    """« Relevé » sur un poste de cotisation est une cotisation, pour l'exercice réglé seulement."""
    from fastapi import HTTPException

    from app.modules.tableau.models import TableauImport
    from app.modules.tableau.service import get_reglages, set_reglages
    from app.services.notes_debit_situation import cotisations_par_numero

    db = db_session
    org, user, service, postes, experts = await _contexte(db)

    def note(numero: str, expert, poste, libelle: str, paye: int) -> Encaissement:
        return Encaissement(
            organisation_id=org.id, numero_recu=numero, type_client="expert_comptable",
            expert_comptable_id=expert.id, libelle=libelle, montant=Decimal(500),
            montant_total=Decimal(500), montant_paye=Decimal(paye), montant_percu=Decimal(paye),
            devise_perception="USD", taux_change_applique=1, budget_poste_id=poste.id,
            budget_poste_code=poste.code, budget_poste_libelle=poste.libelle, service_id=service.id,
            statut_paiement="complet" if paye >= 500 else "non_paye",
            mode_paiement="cash", canal="CAISSE", created_by=user.id,
            date_encaissement=datetime(2026, 2, 1, tzinfo=timezone.utc),
        )

    notes = [
        note("ND-P-1", experts["ec"], postes["cot"], "Relevé", 500),
        note("ND-P-2", experts["sal"], postes["cot"], "Pénalité pour absence", 0),
        note("ND-P-3", experts["sec"], postes["arr"], "Relevé", 0),
    ]
    db.add_all(notes)
    imp = TableauImport(
        organisation_id=org.id, user_id=user.id, date_situation=datetime(2026, 12, 1).date(),
        file_name="t.xlsx", exercice="2026", status="completed",
    )
    db.add(imp)
    await db.flush()
    # La première note a une ligne : l'année vient alors du budget de son poste.
    db.add(EncaissementArticle(
        organisation_id=org.id, encaissement_id=notes[0].id, libelle="Relevé", quantite=1,
        prix_unitaire=Decimal(500), montant=Decimal(500), sort_order=0, budget_poste_id=postes["cot"].id,
    ))
    await db.commit()
    ec, sal, sec = (cle_numero_ordre(experts[k].numero_ordre) for k in ("ec", "sal", "sec"))

    assert await cotisations_par_numero(db, org.id, 2026) == {}

    # Un autre exercice ne dit rien des postes de 2026 ; un code hors budget est refusé.
    with pytest.raises(HTTPException) as refus:
        await set_reglages(db, org.id, imp.id, {"postes_cotisation": {"2025": [postes["cot"].code]}})
    assert refus.value.status_code == 422

    codes = [postes["cot"].code, postes["arr"].code]
    await set_reglages(db, org.id, imp.id, {"postes_cotisation": {"2026": codes}})
    lus = await get_reglages(db, org.id, imp.id)
    assert lus["postes_cotisation"] == {"2026": sorted(c.upper() for c in codes)}
    assert {p["code"] for p in lus["postes_cotisation_options"]["2026"]} >= {c.upper() for c in codes}

    cotisations = await cotisations_par_numero(db, org.id, 2026)
    assert cotisations[ec]["etat"] == "payee" and cotisations[ec]["du_n"] == "500.00"
    assert sal not in cotisations  # la pénalité reste une pénalité
    assert cotisations[sec]["du_anterieur"] == "500.00" and cotisations[sec]["etat"] == "non_payee"

    # Enregistrer un autre réglage garde les postes.
    await set_reglages(db, org.id, imp.id, {"age_seuil": 61})
    assert (await get_reglages(db, org.id, imp.id))["postes_cotisation"]["2026"]


@pytest.mark.asyncio
async def test_creer_la_fiche_d_un_membre_du_tableau_en_evitant_le_doublon(db_session):
    from fastapi import HTTPException

    from app.api.v1.endpoints.experts import create_expert
    from app.api.v1.endpoints.notes_debit import fiche_proposee_membre, situation_membres
    from app.schemas.expert import ExpertComptableCreate

    db = db_session
    org, user, _, _, _ = await _contexte(db)
    imp = TableauImport(
        organisation_id=org.id, user_id=user.id, exercice="2026", date_situation=date(2026, 9, 1),
        source_type="tableau", file_name="base.xlsx", status="completed",
    )
    ancienne = ExpertComptable(
        numero_ordre="EC/98.00357", nom_denomination="MUSULUBYLA KIONI Christian", type_ec="EC", active=False,
    )
    # La société du membre, même téléphone : ce n'est pas un doublon.
    societe = ExpertComptable(
        numero_ordre="SEC/98.00001", nom_denomination="KIONI SARL", type_ec="SEC", telephone="+243970796421", active=True,
    )
    db.add_all([imp, ancienne, societe])
    await db.flush()
    db.add_all(
        TableauDossier(
            organisation_id=org.id, import_id=imp.id, exercice="2026", numero_ordre=numero, nom=nom,
            categorie="EC Cabinet", cabinet="CABINET XYZ", sexe="Masculin", email=email, telephone="0970796421",
        )
        for numero, nom, email in (
            ("EC/97.00367", "Christian MUSULUBILA KIONI", "c@ex.com"), ("EC/97.00466", "PAYPAY MULINDU Pascal", None),
        )
    )
    await db.flush()

    async def proposer(numero):
        return await fiche_proposee_membre(numero_ordre=numero, annee=2026, tenant_id=org.id, user=user, db=db)

    async def situation():
        return await situation_membres(
            annee=2026, q="EC/97", type_client=None, statut="toutes", attestation=None,
            limit=25, offset=0, tenant_id=org.id, user=user, db=db,
        )

    # Le référentiel est national : un conseil provincial voit le message, pas le bouton.
    assert (await situation())["peut_creer_fiche"] is False
    with pytest.raises(HTTPException) as refus:
        await proposer("EC/97.00367")
    assert refus.value.status_code == 403

    user.role = "super_admin"
    vue = await situation()
    assert vue["peut_creer_fiche"] is True and all("source" not in i for i in vue["items"])
    proposition = await proposer("EC/97.00367")
    fiche = proposition["fiche"]
    assert (fiche["categorie"], fiche["cabinet_attache"], fiche["sexe"]) == ("En Cabinet", "CABINET XYZ", "M")
    # L'ordre des mots et une faute de frappe ne cachent pas la fiche existante, même inactive.
    assert [(r["numero_ordre"], r["active"]) for r in proposition["ressemblances"]] == [("EC/98.00357", False)]
    assert (await proposer("EC/97.00466"))["ressemblances"] == []

    saisie = ExpertComptableCreate(numero_ordre="EC/97.00466", nom_denomination="PAYPAY MULINDU Pascal")
    creee = await create_expert(saisie, user=user, db=db)
    assert next(i for i in (await situation())["items"] if "PAYPAY" in i["expert"]["nom"])["expert"]["id"] == creee["id"]
    # Le même numéro écrit autrement ne crée pas une seconde fiche.
    with pytest.raises(HTTPException) as doublon:
        await create_expert(saisie.model_copy(update={"numero_ordre": "ec 97-00466"}), user=user, db=db)
    assert doublon.value.status_code == 409
    with pytest.raises(HTTPException) as absent:
        await proposer("EC/97.00466")
    assert absent.value.status_code == 404
