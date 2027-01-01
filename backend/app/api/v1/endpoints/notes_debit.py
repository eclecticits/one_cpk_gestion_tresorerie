"""Notes de débit des experts-comptables et des SEC : liste et import Excel.

Une note de débit est un encaissement non payé rattaché à un expert. Cet écran
ne crée pas une seconde comptabilité des créances : il lit les encaissements
sous la même portée que la liste des encaissements (`_portee_encaissements`),
et l'import crée des notes que le règlement, les relances et la liste des
débiteurs prennent en charge tels quels.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import extract, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.api.v1.endpoints.encaissements import _portee_encaissements
from app.db.session import get_db
from app.domain.notes_debit import (
    ARRIERE_COTISATION,
    CATEGORIES_ARRIERE,
    COTISATION_ANNUELLE,
    LEGACY,
    PENALITE_APO,
    ARRIERE_PENALITE_APO,
    AUTRE_PENALITE,
    ARRIERE_AUTRE_PENALITE,
    libelle_categorie,
)
from app.models.encaissement import Encaissement
from app.models.expert_comptable import ExpertComptable
from app.models.note_debit_import import NoteDebitImport
from app.models.user import User
from app.services.audit_service import log_action
from app.services.creances import est_exigible, montant_du
from app.services.notes_debit_import import analyse_en_reponse, analyser, importer
from app.services.report_cache import invalidate_report_summary_cache
from app.utils.upload_validation import read_upload_limited

router = APIRouter()

PERMISSION_IMPORT = "treso.experts_comptables.import_notes_debit"
PERMISSION_ATTESTER = "treso.experts_comptables.attester_cotisation"
TAILLE_MAX = 5 * 1024 * 1024
EXTENSIONS = (".xlsx", ".xlsm")


async def _lire_fichier(fichier: UploadFile) -> bytes:
    nom = (fichier.filename or "").lower()
    if not nom.endswith(EXTENSIONS):
        raise HTTPException(status_code=400, detail="Déposez un classeur Excel (.xlsx).")
    return await read_upload_limited(
        fichier, TAILLE_MAX, error_detail="Fichier trop volumineux (5 Mo au plus)."
    )


@router.post("/import/analyse", dependencies=[Depends(has_permission(PERMISSION_IMPORT))])
async def analyser_import(
    fichier: UploadFile = File(...),
    service_id: int | None = Form(default=None),
    categorie: str = Form(default="toutes"),
    actualiser: str = Form(default="", description="Familles à actualiser : cotisation, penalites, autres"),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Ce que l'import ferait du fichier, sans rien écrire."""
    contenu = await _lire_fichier(fichier)
    analyse = await analyser(
        db,
        tenant_id=tenant_id,
        user=user,
        contenu=contenu,
        service_id=service_id,
        categorie=categorie,
        actualiser=[f.strip() for f in actualiser.split(",") if f.strip()],
    )
    return {"fichier": fichier.filename, **analyse_en_reponse(analyse)}


@router.post("/import", dependencies=[Depends(has_permission(PERMISSION_IMPORT))])
async def importer_notes(
    fichier: UploadFile = File(...),
    options: str = Form(default="{}"),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Crée les notes du fichier — toutes ou aucune.

    `options` (JSON) : `service_id`, `postes` (clé de colonne → id de poste),
    `importer_doublons` (créer aussi les lignes déjà émises cette année),
    `categorie` (onglet d'import : toutes, ec, sec, penalites),
    `actualiser` (familles à remplacer sur les notes déjà émises de l'exercice :
    cotisation, penalites, autres).
    """
    try:
        reglages = json.loads(options or "{}")
        postes = {str(k): int(v) for k, v in (reglages.get("postes") or {}).items() if v not in (None, "")}
        actualiser = [str(f) for f in (reglages.get("actualiser") or [])]
        service_id = reglages.get("service_id")
        service_id = int(service_id) if service_id not in (None, "") else None
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail="options invalides")
    contenu = await _lire_fichier(fichier)
    resultat = await importer(
        db,
        tenant_id=tenant_id,
        user=user,
        fichier=fichier.filename or "",
        contenu=contenu,
        service_id=service_id,
        postes=postes,
        importer_doublons=bool(reglages.get("importer_doublons")),
        categorie=str(reglages.get("categorie") or "toutes"),
        actualiser=actualiser,
    )
    await invalidate_report_summary_cache(tenant_id)
    return resultat


@router.get("/imports")
async def lister_imports(
    limit: int = Query(default=50, ge=1, le=200),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    imports = (
        await db.execute(
            select(NoteDebitImport, User)
            .outerjoin(User, User.id == NoteDebitImport.created_by)
            .where(NoteDebitImport.organisation_id == tenant_id)
            .order_by(NoteDebitImport.created_at.desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "id": str(imp.id),
            "fichier": imp.fichier,
            "nb_notes": imp.nb_notes,
            "nb_notes_actualisees": imp.nb_notes_actualisees,
            "nb_lignes_ecartees": imp.nb_lignes_ecartees,
            "montant_total": str(imp.montant_total),
            "montant_arrieres": str(imp.montant_arrieres),
            "colonnes": imp.colonnes or [],
            "created_at": imp.created_at.isoformat() if imp.created_at else None,
            "auteur": (
                " ".join(p for p in (getattr(auteur, "prenom", None), getattr(auteur, "nom", None)) if p)
                or getattr(auteur, "email", None)
            )
            if auteur is not None
            else None,
        }
        for imp, auteur in imports
    ]


@router.get("")
async def lister_notes(
    q: str | None = Query(default=None, description="N° d'ordre, nom ou n° de note"),
    statut: str = Query(default="impayees", pattern="^(impayees|soldees|toutes)$"),
    type_client: str | None = Query(default=None, pattern="^(expert_comptable|sec)$"),
    import_id: uuid.UUID | None = Query(default=None),
    exercice: int | None = Query(default=None, ge=1900, le=2100),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Les notes de débit des experts et des SEC, avec les totaux de la sélection.

    Les totaux portent sur toute la sélection filtrée, jamais sur la seule page.
    """
    portee = await _portee_encaissements(db, user, tenant_id)
    # Les tests de service appellent parfois la fonction directement : dans ce
    # cas FastAPI n'a pas remplacé l'objet `Query` par sa valeur par défaut.
    exercice = exercice if isinstance(exercice, int) else None
    vide = {"items": [], "total": 0, "totaux": {"montant_total": "0", "montant_paye": "0", "reste_du": "0"}}
    if portee is None:
        return vide
    conditions = [
        *portee,
        Encaissement.est_proforma.is_(False),
        Encaissement.expert_comptable_id.is_not(None),
        Encaissement.type_client.in_(("expert_comptable", "sec")),
    ]
    if statut == "impayees":
        conditions.append(est_exigible())
        conditions.append(montant_du() > 0)
    elif statut == "soldees":
        conditions.append(Encaissement.statut_paiement.in_(("complet", "avance")))
    if type_client:
        conditions.append(Encaissement.type_client == type_client)
    if import_id:
        conditions.append(Encaissement.note_debit_import_id == import_id)
    if exercice is not None:
        conditions.append(
            func.coalesce(Encaissement.exercice, extract("year", Encaissement.date_encaissement)) == exercice
        )
    if q and q.strip():
        motif = f"%{q.strip()}%"
        conditions.append(
            or_(
                ExpertComptable.numero_ordre.ilike(motif),
                ExpertComptable.nom_denomination.ilike(motif),
                Encaissement.numero_recu.ilike(motif),
                Encaissement.numero_note_externe.ilike(motif),
                Encaissement.libelle.ilike(motif),
            )
        )

    base = select(Encaissement, ExpertComptable).join(
        ExpertComptable, ExpertComptable.id == Encaissement.expert_comptable_id
    ).where(*conditions)
    agregat = (
        await db.execute(
            select(
                func.count(Encaissement.id),
                func.coalesce(func.sum(Encaissement.montant_total), 0),
                func.coalesce(func.sum(Encaissement.montant_paye), 0),
            )
            .select_from(Encaissement)
            .join(ExpertComptable, ExpertComptable.id == Encaissement.expert_comptable_id)
            .where(*conditions)
        )
    ).one()
    lignes = (
        await db.execute(
            base.order_by(Encaissement.date_encaissement.desc(), Encaissement.numero_recu.desc())
            .offset(offset)
            .limit(limit)
        )
    ).all()

    maintenant = datetime.now(timezone.utc)
    items = []
    for note, expert in lignes:
        reste = (note.montant_total or 0) - (note.montant_paye or 0)
        items.append(
            {
                "id": str(note.id),
                "numero_recu": note.numero_recu,
                "numero_note_externe": note.numero_note_externe,
                "exercice": note.exercice,
                "date_encaissement": note.date_encaissement.isoformat() if note.date_encaissement else None,
                "jours": (maintenant - note.date_encaissement).days if note.date_encaissement else 0,
                "libelle": note.libelle,
                "type_client": note.type_client,
                "expert": {
                    "id": str(expert.id),
                    "numero_ordre": expert.numero_ordre,
                    "nom": expert.nom_denomination,
                    "type_ec": expert.type_ec,
                    "statut_professionnel": expert.statut_professionnel,
                },
                "montant_total": str(note.montant_total),
                "montant_paye": str(note.montant_paye),
                "reste_du": str(max(reste, 0)),
                "statut_paiement": note.statut_paiement,
                "statut_operation": note.statut_operation,
                "relance_count": note.relance_count or 0,
                "importee": note.note_debit_import_id is not None,
            }
        )
    nb, total, paye = agregat
    return {
        "items": items,
        "total": int(nb or 0),
        "totaux": {
            "montant_total": str(total),
            "montant_paye": str(paye),
            "reste_du": str(max(total - paye, 0)),
        },
    }


# ---------------------------------------------------------------------------
# Fiche, documents imprimables, mise en demeure
# ---------------------------------------------------------------------------

#: Délai laissé par une mise en demeure, sauf choix contraire à l'émission.
DELAI_MISE_EN_DEMEURE_JOURS = 15
ACTION_MISE_EN_DEMEURE = "NOTE_DEBIT_MISE_EN_DEMEURE"

#: Ce que l'historique d'une note sait raconter, dans les mots de l'écran.
LIBELLES_HISTORIQUE = {
    ACTION_MISE_EN_DEMEURE: "Mise en demeure émise",
    "ENCAISSEMENT_RELANCE_SOLDE": "Relance envoyée par e-mail",
    "ENCAISSEMENT_TARIF_FORCE": "Montant différent du tarif réglé (retenu tel que saisi)",
    "ENCAISSEMENT_REIMPUTE": "Poste budgétaire corrigé",
    "ENCAISSEMENT_HORS_BUDGET_AFFECTE": "Affectée au budget",
    "ENCAISSEMENT_PIECE_JOINTE_AJOUTEE": "Pièce justificative ajoutée",
    "ENCAISSEMENT_CANCELLED": "Note annulée",
    "ENCAISSEMENT_SOFT_DELETED": "Note supprimée",
    "ENCAISSEMENT_RESTORED": "Note restaurée",
}
#: Types d'entrée du journal, pour que l'écran les distingue sans lire les libellés.
TYPES_HISTORIQUE = {
    ACTION_MISE_EN_DEMEURE: "mise_en_demeure",
    "ENCAISSEMENT_RELANCE_SOLDE": "relance",
    "ENCAISSEMENT_CANCELLED": "annulation",
}


def _nom_utilisateur(utilisateur: User | None) -> str | None:
    if utilisateur is None:
        return None
    nom = " ".join(p for p in (getattr(utilisateur, "prenom", None), getattr(utilisateur, "nom", None)) if p)
    return nom or getattr(utilisateur, "email", None)


async def _comptes_de_paiement(db: AsyncSession, tenant_id: int) -> list[dict[str, Any]]:
    """Les comptes bancaires où le membre peut verser : ceux qu'imprime la note."""
    from app.models.banque import Banque
    from app.models.compte_bancaire import CompteBancaire

    lignes = (
        await db.execute(
            select(CompteBancaire, Banque.nom)
            .outerjoin(Banque, Banque.id == CompteBancaire.banque_id)
            .where(
                CompteBancaire.organisation_id == tenant_id,
                CompteBancaire.is_active.is_(True),
                CompteBancaire.account_type == "BANK",
            )
            .order_by(CompteBancaire.is_principal.desc(), CompteBancaire.id)
        )
    ).all()
    return [
        {
            "banque": banque,
            "intitule": compte.intitule,
            "numero_compte": compte.numero_compte,
            "devise": compte.devise,
            "code_swift_bic": compte.code_swift_bic,
        }
        for compte, banque in lignes
    ]


async def _articles_par_note(db: AsyncSession, note_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    from app.services.notes_debit_situation import articles_par_note

    return await articles_par_note(db, note_ids)


def _document_note(note: Encaissement, expert: ExpertComptable, articles: list[dict[str, Any]]) -> dict[str, Any]:
    """Ce qu'une note imprime : une ligne par article, faute d'article l'en-tête."""
    reste = (note.montant_total or 0) - (note.montant_paye or 0)
    articles_document = [
        {
            **article,
            "exercice": article.get("exercice")
            or note.exercice
            or (note.date_encaissement.year if note.date_encaissement else None),
        }
        for article in articles
    ]
    return {
        "id": str(note.id),
        "numero_recu": note.numero_recu,
        "numero_note_externe": note.numero_note_externe,
        "exercice": note.exercice or (note.date_encaissement.year if note.date_encaissement else None),
        "date_echeance": note.date_echeance.isoformat() if note.date_echeance else None,
        "reference_decision": note.reference_decision,
        "observation": note.description,
        "date_encaissement": note.date_encaissement.isoformat() if note.date_encaissement else None,
        "libelle": note.libelle,
        "type_client": note.type_client,
        "statut_paiement": note.statut_paiement,
        "statut_operation": note.statut_operation,
        "montant_total": str(note.montant_total),
        "montant_paye": str(note.montant_paye),
        "reste_du": str(max(reste, 0)),
        "articles": articles_document
        or [
            {
                "libelle": note.libelle,
                "categorie": LEGACY,
                "categorie_libelle": libelle_categorie(LEGACY),
                "exercice": note.exercice or (note.date_encaissement.year if note.date_encaissement else None),
                "reference_decision": note.reference_decision,
                "observation": note.description,
                "quantite": "1.00",
                "prix_unitaire": str(note.montant_total),
                "montant": str(note.montant_total),
                "poste_code": note.budget_poste_code,
            }
        ],
        "expert": _expert_document(expert),
    }


def _expert_document(expert: ExpertComptable) -> dict[str, Any]:
    return {
        "id": str(expert.id),
        "numero_ordre": expert.numero_ordre,
        "nom": expert.nom_denomination,
        "type_ec": expert.type_ec,
        "statut_professionnel": expert.statut_professionnel,
        "email": expert.email,
        "telephone": expert.telephone,
        "province": expert.province_attache,
    }


async def _notes_visibles(db: AsyncSession, user: User, tenant_id: int, *conditions: Any) -> list[tuple[Encaissement, ExpertComptable]]:
    portee = await _portee_encaissements(db, user, tenant_id)
    if portee is None:
        return []
    return list(
        (
            await db.execute(
                select(Encaissement, ExpertComptable)
                .join(ExpertComptable, ExpertComptable.id == Encaissement.expert_comptable_id)
                .where(
                    *portee,
                    Encaissement.est_proforma.is_(False),
                    Encaissement.type_client.in_(("expert_comptable", "sec")),
                    *conditions,
                )
                .order_by(Encaissement.date_encaissement, Encaissement.numero_recu)
            )
        ).all()
    )


@router.get("/documents")
async def documents_a_imprimer(
    ids: str | None = Query(default=None, description="Identifiants séparés par des virgules"),
    import_id: uuid.UUID | None = Query(default=None),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Les notes à imprimer en lot — une sélection, ou toutes celles d'un import."""
    conditions: list[Any] = []
    if ids:
        try:
            choisis = [uuid.UUID(v) for v in ids.split(",") if v.strip()]
        except ValueError:
            raise HTTPException(status_code=400, detail="ids invalides")
        if len(choisis) > 500:
            raise HTTPException(status_code=400, detail="500 notes au plus par impression")
        conditions.append(Encaissement.id.in_(choisis))
    elif import_id:
        conditions.append(Encaissement.note_debit_import_id == import_id)
    else:
        raise HTTPException(status_code=400, detail="Précisez les notes à imprimer")
    lignes = (await _notes_visibles(db, user, tenant_id, *conditions))[:500]
    articles = await _articles_par_note(db, [note.id for note, _ in lignes])
    return {
        "notes": [_document_note(note, expert, articles.get(note.id, [])) for note, expert in lignes],
        "comptes": await _comptes_de_paiement(db, tenant_id),
    }


async def _releve_membre(db: AsyncSession, user: User, tenant_id: int, expert_id: uuid.UUID) -> dict[str, Any]:
    expert = await db.get(ExpertComptable, expert_id)
    if expert is None:
        raise HTTPException(status_code=404, detail="Expert-comptable introuvable")
    lignes = await _notes_visibles(
        db, user, tenant_id, Encaissement.expert_comptable_id == expert_id, est_exigible(), montant_du() > 0
    )
    articles = await _articles_par_note(db, [note.id for note, _ in lignes])
    notes = [_document_note(note, exp, articles.get(note.id, [])) for note, exp in lignes]
    return {
        "expert": _expert_document(expert),
        "notes": notes,
        "total_du": str(sum((Decimal(n["reste_du"]) for n in notes), Decimal("0.00"))),
        "comptes": await _comptes_de_paiement(db, tenant_id),
    }


@router.get("/membres/{expert_id}/releve")
async def releve_membre(
    expert_id: uuid.UUID,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Ce que ce membre doit encore, note par note."""
    return await _releve_membre(db, user, tenant_id, expert_id)


class MiseEnDemeurePayload(BaseModel):
    delai_jours: int = Field(default=DELAI_MISE_EN_DEMEURE_JOURS, ge=1, le=90)


@router.post("/membres/{expert_id}/mise-en-demeure", dependencies=[Depends(has_permission("encaissements"))])
async def mettre_en_demeure(
    expert_id: uuid.UUID,
    payload: MiseEnDemeurePayload,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Émet la mise en demeure d'un membre : la trace sur chaque note, rend le relevé à imprimer.

    Le document part du relevé du jour — toutes les notes non soldées —, pas
    d'une note isolée : on met en demeure un débiteur, pas un reçu.
    """
    releve = await _releve_membre(db, user, tenant_id, expert_id)
    if not releve["notes"]:
        raise HTTPException(status_code=400, detail="Ce membre ne doit rien : aucune mise en demeure à émettre.")
    emise_le = datetime.now(timezone.utc)
    echeance = emise_le + timedelta(days=payload.delai_jours)
    for note in releve["notes"]:
        await log_action(
            db,
            user_id=getattr(user, "id", None),
            action=ACTION_MISE_EN_DEMEURE,
            target_table="encaissements",
            target_id=note["id"],
            new_value={
                "reste_du": note["reste_du"],
                "total_du": releve["total_du"],
                "delai_jours": payload.delai_jours,
                "echeance": echeance.date().isoformat(),
            },
        )
    await db.commit()
    return {**releve, "emise_le": emise_le.isoformat(), "echeance": echeance.date().isoformat(), "delai_jours": payload.delai_jours}


# ---------------------------------------------------------------------------
# Lot 3 : tableau de bord du recouvrement, régularité pour le Tableau
# ---------------------------------------------------------------------------


def _tranche(jours: int) -> str:
    # Mêmes bornes que la liste des débiteurs (`encaissements._tranche_anciennete`).
    if jours < 30:
        return "moins_30"
    if jours < 60:
        return "30_60"
    if jours < 90:
        return "60_90"
    return "plus_90"


def _sans_accents_minuscules(texte: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFKD", texte or "") if not unicodedata.combining(c)).lower()


async def _notes_jusqu_a(db: AsyncSession, user: User, tenant_id: int, annee: int, *conditions: Any):
    """Les notes non annulées émises jusqu'à la fin de `annee`, sous la portée de l'utilisateur.

    Une note annulée ne réclame plus rien et n'a rien émis : le tableau de bord
    l'écarte quel que soit le droit de la voir. Une note d'un exercice passé
    saisie après coup (reprise d'une note historique) compte pour son exercice.
    """
    fin = datetime(annee + 1, 1, 1, tzinfo=timezone.utc)
    return await _notes_visibles(
        db,
        user,
        tenant_id,
        Encaissement.statut_operation != "ANNULEE",
        or_(Encaissement.date_encaissement < fin, Encaissement.exercice <= annee),
        *conditions,
    )


async def _exercice_de_travail(db: AsyncSession, tenant_id: int) -> int:
    """L'année N par défaut : celle de l'exercice budgétaire en cours.

    L'import émet les notes sur cet exercice (`postes_disponibles`) ; la
    situation et le tableau de bord doivent parler du même N. L'année civile ne
    vaut qu'à défaut de budget : entre l'ouverture du budget N+1 et le
    1er janvier, ou entre le 1er janvier et la bascule, elle divergerait.
    """
    from app.services.encaissement_tarifs import exercice_courant

    exercice = await exercice_courant(db, tenant_id)
    return exercice.annee if exercice is not None else datetime.now(timezone.utc).year


def _reste(note: Encaissement) -> Decimal:
    return max(Decimal(note.montant_total or 0) - Decimal(note.montant_paye or 0), Decimal("0"))


def _argent(valeur: Decimal) -> str:
    return str(valeur.quantize(Decimal("0.01")))


_CHAMPS_SITUATION = (
    "cotisations_anterieures",
    "penalites_anterieures",
    "cotisation_n",
    "penalites_n",
    "autres_creances",
    "total_creances",
    "reglements",
    "reste_du",
    "avance_n_plus_1",
)


@router.get("/situation")
async def situation_membres(
    annee: int | None = Query(default=None, ge=2000, le=2100),
    q: str | None = Query(default=None, description="N° d'ordre ou nom du membre"),
    type_client: str | None = Query(default=None, pattern="^(expert_comptable|sec)$"),
    statut: str = Query(default="toutes", pattern="^(toutes|en_retard|partiel|en_regle|en_avance|sans_note)$"),
    attestation: str | None = Query(
        default=None,
        pattern="^(attestes|non_attestes)$",
        description="Les seuls membres attestés en ordre par la comptabilité, ou les seuls qui ne le sont pas",
    ),
    limit: int = Query(default=25, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Situation consolidée par membre pour N-1, N et les avances N+1.

    Les articles portent la nature et l'exercice réels. Un versement partiel
    d'une note s'impute d'abord sur la dette la plus ancienne : il ne peut
    devenir une avance N+1 tant que N et les arriérés ne sont pas soldés. Le
    surplus n'apparaît jamais comme un reste négatif : il devient une avance.
    La recherche est celle de l'encaissement : mots dans n'importe quel ordre,
    sans accents ni séparateurs, le plus proche d'abord.

    Les membres en exercice au Tableau qui n'ont aucune note y figurent aussi,
    sans montant et sous le statut « sans_note » : la situation ne se limite
    pas à ceux qui sont passés par la caisse ou la banque.
    """
    from app.api.v1.endpoints.experts import _identite_conditions, _mots_recherches

    if not isinstance(attestation, str):
        # Appel direct (tests, autres services) sans ce filtre.
        attestation = None
    courant = await _exercice_de_travail(db, tenant_id)
    annee = annee or courant
    conditions: list[Any] = [*_identite_conditions(q)]
    if type_client:
        conditions.append(Encaissement.type_client == type_client)
    lignes = await _notes_jusqu_a(db, user, tenant_id, annee, *conditions)
    articles = await _articles_par_note(db, [note.id for note, _ in lignes])
    from app.services.notes_debit_rattachements import classeur
    from app.services.notes_debit_situation import calculer_situation, postes_cotisation_tableau

    # Les réglages « Paramètres notes de débit » rangent par leur poste les
    # créances qui n'ont pas de nature : une note ancienne n'a qu'un poste et
    # un libellé, et « Autres créances » n'est pas le défaut d'un poste connu.
    rattachements = await classeur(db, tenant_id)
    # Les postes de cotisation réglés au Tableau valent ici aussi : les deux pages
    # doivent dire la même chose de la cotisation d'un membre.
    groupes = calculer_situation(
        lignes, articles, rattachements, annee, await postes_cotisation_tableau(db, tenant_id)
    )
    zero = Decimal("0.00")

    # Attestations comptables de l'exercice : elles s'affichent à côté de la
    # situation de caisse, sans en changer un seul montant.
    from app.services.cotisations_attestations import attestations_de

    attestations = await attestations_de(db, tenant_id, annee)
    auteurs: dict[uuid.UUID, str | None] = {}
    ids_auteurs = {a.created_by for a in attestations.values() if a.created_by}
    if ids_auteurs:
        auteurs = {
            u.id: _nom_utilisateur(u)
            for u in (await db.execute(select(User).where(User.id.in_(ids_auteurs)))).scalars().all()
        }

    from app.services.notes_debit_situation import membres_tableau_sans_note

    mots = _mots_recherches(q)
    recherche_vide = bool(q and q.strip()) and not mots
    sans_note: list[tuple[uuid.UUID | None, dict[str, Any]]] = []
    for membre in await membres_tableau_sans_note(db, tenant_id, annee):
        if type_client and membre["type_client"] != type_client:
            continue
        identite = membre["expert"]
        cherchable = [
            re.sub(r"[^a-z0-9]", "", _sans_accents_minuscules(identite[champ] or ""))
            for champ in ("numero_ordre", "nom")
        ]
        if recherche_vide or not all(any(mot in texte for texte in cherchable) for mot in mots):
            continue
        sans_note.append((uuid.UUID(identite["id"]) if identite["id"] else None, membre))

    resultat: list[dict[str, Any]] = []
    for expert_id, groupe in [*groupes.items(), *sans_note]:
        attestee = attestations.get(expert_id) if expert_id else None
        if attestation and (attestee is None) == (attestation == "attestes"):
            continue
        if groupe["nb_notes"] == 0:
            # Rien d'émis : ni « en règle » ni « en retard », la caisse n'en sait rien.
            etat = "sans_note"
        elif groupe["reste_du"] > 0:
            etat = "partiel" if groupe["reglements"] > 0 else "en_retard"
        elif groupe["avance_n_plus_1"] > 0:
            etat = "en_avance"
        else:
            etat = "en_regle"
        if statut != "toutes" and etat != statut:
            continue
        resultat.append(
            {
                **{k: v for k, v in groupe.items() if k not in ("restes", "source")},
                "statut": etat,
                "attestation": (
                    {
                        "le": attestee.created_at.isoformat(),
                        "par": auteurs.get(attestee.created_by) if attestee.created_by else None,
                    }
                    if attestee
                    else None
                ),
                **{
                    cle: _argent(groupe[cle])
                    for cle in _CHAMPS_SITUATION
                },
            }
        )

    def proximite(item: dict[str, Any]) -> int:
        # Même rang que `experts._identite_ordre` : numéro exact, numéro qui
        # commence par le mot, nom qui commence par le mot, mot du nom.
        if not mots:
            return 0
        numero = re.sub(r"[^a-z0-9]", "", _sans_accents_minuscules(item["expert"]["numero_ordre"] or ""))
        nom = _sans_accents_minuscules(item["expert"]["nom"] or "")
        if numero == "".join(mots):
            return 0
        if numero.startswith(mots[0]):
            return 1
        if nom.startswith(mots[0]):
            return 2
        if f" {mots[0]}" in nom:
            return 3
        return 4

    resultat.sort(
        key=lambda item: (proximite(item), -Decimal(item["reste_du"]), (item["expert"]["nom"] or "").casefold())
    )
    totaux = {
        cle: _argent(sum((Decimal(item[cle]) for item in resultat), zero))
        for cle in _CHAMPS_SITUATION
    }
    from app.services.notes_debit_rattachements import poste_par_colonne

    return {
        "annee": annee,
        "exercice_courant": courant,
        "items": resultat[offset : offset + limit],
        "total": len(resultat),
        "totaux": totaux,
        "rattachements": await poste_par_colonne(db, tenant_id),
        "peut_creer_fiche": await _peut_creer_fiche(user, db),
    }


async def _peut_creer_fiche(user: User, db: AsyncSession) -> bool:
    """Le référentiel est national : même droit que l'ajout depuis la page des experts."""
    from app.api.v1.endpoints.experts import require_expert_admin

    try:
        await require_expert_admin(user=user, db=db)
    except HTTPException:
        return False
    return True


@router.get("/fiche-proposee")
async def fiche_proposee_membre(
    numero_ordre: str = Query(min_length=1, max_length=50),
    annee: int | None = Query(default=None, ge=2000, le=2100),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Membre du Tableau sans fiche au référentiel : la fiche à créer, et celles qui lui ressemblent."""
    from app.services.fiches_referentiel import fiche_proposee

    if not await _peut_creer_fiche(user, db):
        raise HTTPException(status_code=403, detail="Action réservée au Conseil National (CN).")
    proposition = await fiche_proposee(db, tenant_id, annee or await _exercice_de_travail(db, tenant_id), numero_ordre)
    if proposition is None:
        raise HTTPException(status_code=404, detail="Ce membre a déjà une fiche, ou n'est plus au Tableau.")
    return proposition


class AttestationsIn(BaseModel):
    expert_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    annee: int | None = Field(default=None, ge=2000, le=2100)
    #: True : attester « en ordre » ; False : retirer l'attestation.
    en_ordre: bool = True


@router.post("/attestations", dependencies=[Depends(has_permission(PERMISSION_ATTESTER))])
async def attester_cotisations(
    payload: AttestationsIn,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """La comptabilité déclare des membres en ordre de cotisation pour l'exercice — ou le retire.

    Aucun montant, aucun encaissement : le Tableau lit la cotisation comme
    réglée, et la caisse solde les notes à son rythme, une seule fois.
    """
    from app.services.cotisations_attestations import attester, retirer

    annee = payload.annee or await _exercice_de_travail(db, tenant_id)
    ids = list(dict.fromkeys(payload.expert_ids))
    connus = set(
        (await db.execute(select(ExpertComptable.id).where(ExpertComptable.id.in_(ids)))).scalars().all()
    )
    if len(connus) != len(ids):
        raise HTTPException(status_code=404, detail="Membre introuvable")
    user_id = getattr(user, "id", None)
    if payload.en_ordre:
        touches = await attester(db, tenant_id, annee, ids, user_id)
    else:
        touches = await retirer(db, tenant_id, annee, ids)
    for expert_id in touches:
        await log_action(
            db,
            user_id=user_id,
            action="COTISATION_ATTESTEE" if payload.en_ordre else "COTISATION_ATTESTATION_RETIREE",
            target_table="experts_comptables",
            target_id=str(expert_id),
            new_value={"exercice": annee, "en_ordre": payload.en_ordre},
        )
    await db.commit()
    return {"annee": annee, "en_ordre": payload.en_ordre, "modifies": len(touches)}


class RattachementIn(BaseModel):
    colonne: str = Field(max_length=40)
    categorie_membre: str = Field(default="*", max_length=40)
    budget_poste_code: str = Field(default="", max_length=50)


class RattachementsIn(BaseModel):
    rattachements: list[RattachementIn] = Field(default_factory=list, max_length=200)


@router.get("/parametres/rattachements")
async def lire_parametres_rattachements(
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Le poste de recette de chaque colonne de la situation, par catégorie de membre."""
    from app.services.notes_debit_rattachements import parametres

    return await parametres(db, tenant_id)


@router.put("/parametres/rattachements", dependencies=[Depends(has_permission(PERMISSION_IMPORT))])
async def enregistrer_parametres_rattachements(
    payload: RattachementsIn,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    from app.services.notes_debit_rattachements import enregistrer, parametres

    retenus = await enregistrer(
        db, tenant_id, getattr(user, "id", None), [item.model_dump() for item in payload.rattachements]
    )
    await log_action(
        db,
        user_id=getattr(user, "id", None),
        action="NOTES_DEBIT_RATTACHEMENTS",
        target_table="notes_debit_rattachements",
        target_id=str(tenant_id),
        new_value={"rattachements": retenus},
    )
    await db.commit()
    return await parametres(db, tenant_id)


@router.get("/tableau-de-bord")
async def tableau_de_bord(
    annee: int | None = Query(default=None, ge=2000, le=2100),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Où en est le recouvrement des notes de débit d'un exercice.

    « Émis » et « encaissé » portent sur les notes de l'exercice ; « reste à
    recouvrer », l'ancienneté et les débiteurs portent sur tout ce qui est dû à
    la fin de l'exercice, arriérés compris : c'est cette dette qui ferme la porte
    du Tableau suivant (art. 12 du RI), pas celle de la seule année.
    """
    maintenant = datetime.now(timezone.utc)
    courant = await _exercice_de_travail(db, tenant_id)
    annee = annee or courant
    lignes = await _notes_jusqu_a(db, user, tenant_id, annee)
    de_l_annee = [
        (n, e)
        for n, e in lignes
        if (n.exercice or (n.date_encaissement.year if n.date_encaissement else None)) == annee
    ]
    dues = [(n, e) for n, e in lignes if _reste(n) > 0]

    zero = Decimal("0.00")
    emis = sum((Decimal(n.montant_total or 0) for n, _ in de_l_annee), zero)
    encaisse = sum((Decimal(n.montant_paye or 0) for n, _ in de_l_annee), zero)
    reste_annee = sum((_reste(n) for n, _ in de_l_annee), zero)
    reste_total = sum((_reste(n) for n, _ in dues), zero)

    articles = await _articles_par_note(db, [n.id for n, _ in lignes])

    # Les pénalités dues : la part « pénalité » de chaque note impayée, au prorata
    # de ce qui en reste — un versement partiel solde chaque ligne à proportion.
    # Une note sans nature de créance se range par son poste, selon les
    # « Paramètres notes de débit » — comme dans la situation des membres.
    from app.services.notes_debit_rattachements import categorie_membre, classeur

    rattachements = await classeur(db, tenant_id)
    penalites = zero
    for note, expert in dues:
        total = Decimal(note.montant_total or 0)
        if total <= 0:
            continue
        lignes_note = articles.get(note.id) or [
            {"categorie": LEGACY, "libelle": note.libelle or "", "montant": str(total), "poste_code": None}
        ]
        categorie_expert = categorie_membre(expert.type_ec, expert.statut_professionnel)

        def est_penalite(a: dict[str, Any]) -> bool:
            if a.get("categorie") in {PENALITE_APO, ARRIERE_PENALITE_APO, AUTRE_PENALITE, ARRIERE_AUTRE_PENALITE}:
                return True
            if a.get("categorie") != LEGACY:
                return False
            colonne = rattachements.colonne(
                a.get("poste_code") or note.budget_poste_code, categorie_expert, a.get("libelle")
            )
            if colonne is not None:
                return colonne.startswith("penalites")
            return "penalit" in _sans_accents_minuscules(a.get("libelle") or "")

        part = sum((Decimal(a["montant"]) for a in lignes_note if est_penalite(a)), zero)
        penalites += (part * _reste(note) / total).quantize(Decimal("0.01"))

    def regroupe(cle, sources):
        groupes: dict[Any, dict[str, Any]] = {}
        for note, expert in sources:
            k = cle(note, expert)
            g = groupes.setdefault(k, {"emis": zero, "encaisse": zero, "reste": zero, "nb": 0})
            g["emis"] += Decimal(note.montant_total or 0)
            g["encaisse"] += Decimal(note.montant_paye or 0)
            g["reste"] += _reste(note)
            g["nb"] += 1
        return groupes

    def taux(g):
        return float(g["encaisse"] / g["emis"] * 100) if g["emis"] > 0 else 0.0

    par_type = regroupe(lambda n, e: n.type_client, de_l_annee)
    par_province = regroupe(lambda n, e: e.province_attache or "Non renseignée", de_l_annee)

    libelles: dict[str, dict[str, Any]] = {}
    for note, _ in de_l_annee:
        for a in articles.get(note.id, []):
            g = libelles.setdefault(" ".join(a["libelle"].split()), {"emis": zero, "nb": 0})
            g["emis"] += Decimal(a["montant"])
            g["nb"] += 1

    anciennete = {t: {"reste": zero, "nb": 0} for t in ("moins_30", "30_60", "60_90", "plus_90")}
    debiteurs: dict[uuid.UUID, dict[str, Any]] = {}
    for note, expert in dues:
        jours = (maintenant - note.date_encaissement).days if note.date_encaissement else 0
        t = anciennete[_tranche(jours)]
        t["reste"] += _reste(note)
        t["nb"] += 1
        d = debiteurs.setdefault(
            expert.id,
            {
                "expert_id": str(expert.id),
                "numero_ordre": expert.numero_ordre,
                "nom": expert.nom_denomination,
                "type_ec": expert.type_ec,
                "reste": zero,
                "nb_notes": 0,
            },
        )
        d["reste"] += _reste(note)
        d["nb_notes"] += 1

    def txt(v: Decimal) -> str:
        return str(v.quantize(Decimal("0.01")))

    return {
        "annee": annee,
        "exercice_courant": courant,
        "kpi": {
            "emis": txt(emis),
            "encaisse": txt(encaisse),
            "reste_annee": txt(reste_annee),
            "reste_total": txt(reste_total),
            "arrieres_anterieurs": txt(reste_total - reste_annee),
            "taux_recouvrement": round(float(encaisse / emis * 100), 1) if emis > 0 else 0.0,
            "nb_notes": len(de_l_annee),
            "penalites_dues": txt(penalites),
            "membres_non_en_regle": len(debiteurs),
        },
        "par_type": [
            {"type_client": k, "emis": txt(g["emis"]), "encaisse": txt(g["encaisse"]), "reste": txt(g["reste"]), "nb": g["nb"], "taux": round(taux(g), 1)}
            for k, g in sorted(par_type.items(), key=lambda kv: kv[1]["emis"], reverse=True)
        ],
        "par_libelle": [
            {"libelle": k, "emis": txt(g["emis"]), "nb": g["nb"]}
            for k, g in sorted(libelles.items(), key=lambda kv: kv[1]["emis"], reverse=True)[:8]
        ],
        "anciennete": [{"tranche": k, "reste": txt(g["reste"]), "nb": g["nb"]} for k, g in anciennete.items()],
        "par_province": [
            {"province": k, "emis": txt(g["emis"]), "encaisse": txt(g["encaisse"]), "reste": txt(g["reste"]), "nb": g["nb"], "taux": round(taux(g), 1)}
            for k, g in sorted(par_province.items(), key=lambda kv: kv[1]["reste"], reverse=True)
        ],
        "top_debiteurs": [
            {**d, "reste": txt(d["reste"])}
            for d in sorted(debiteurs.values(), key=lambda d: d["reste"], reverse=True)[:10]
        ],
    }


@router.get("/regularite")
async def regularite_membres(
    expert_ids: str = Query(..., description="Identifiants séparés par des virgules"),
    annee: int | None = Query(default=None, ge=2000, le=2100),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Chaque membre est-il en règle pour le Tableau de l'année suivante ?

    Art. 12 du RI : cotisation et pénalités soldées avant la fin de l'année pour
    être inscrit au prochain Tableau. Trois réponses, qui ne se confondent pas :
      - `non_en_regle` : il reste dû sur une note émise jusqu'à fin `annee` ;
      - `en_regle` : au moins une note de `annee`, et plus rien de dû ;
      - `sans_note` : rien d'émis pour `annee` — « en règle » serait trompeur,
        la cotisation n'a simplement pas été appelée.
    """
    try:
        ids = [uuid.UUID(v) for v in expert_ids.split(",") if v.strip()]
    except ValueError:
        raise HTTPException(status_code=400, detail="expert_ids invalides")
    if not ids or len(ids) > 500:
        raise HTTPException(status_code=400, detail="De 1 à 500 membres par demande")
    # L'exercice de travail, pas l'année civile : en janvier, tant que le budget est
    # sur N, un membre à jour pour N apparaîtrait sinon « sans note » pour N+1.
    annee = annee or await _exercice_de_travail(db, tenant_id)
    lignes = await _notes_jusqu_a(db, user, tenant_id, annee, Encaissement.expert_comptable_id.in_(ids))
    membres: dict[str, dict[str, Any]] = {
        str(i): {"statut": "sans_note", "reste_du": "0.00", "nb_notes_dues": 0, "nb_notes_annee": 0} for i in ids
    }
    for note, expert in lignes:
        m = membres[str(expert.id)]
        if (note.exercice or (note.date_encaissement.year if note.date_encaissement else None)) == annee:
            m["nb_notes_annee"] += 1
        reste = _reste(note)
        if reste > 0:
            m["reste_du"] = str((Decimal(m["reste_du"]) + reste).quantize(Decimal("0.01")))
            m["nb_notes_dues"] += 1
    from app.services.cotisations_attestations import attestations_de

    attestes = await attestations_de(db, tenant_id, annee, ids)
    for cle, m in membres.items():
        # `atteste` : raccourci pour la commission du Tableau. La comptabilité
        # déclare le membre en règle, pénalités et autres créances comprises ;
        # le reste dû et le nombre de notes dues restent ceux de la caisse.
        m["atteste"] = uuid.UUID(cle) in attestes
        if m["atteste"]:
            m["statut"] = "en_regle"
        elif m["nb_notes_dues"]:
            m["statut"] = "non_en_regle"
        elif m["nb_notes_annee"]:
            m["statut"] = "en_regle"
    return {"annee": annee, "tableau": annee + 1, "membres": membres}


@router.get("/{note_id}")
async def fiche_note(
    note_id: uuid.UUID,
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Une note de débit et tout ce qui lui est arrivé : versements, relances, mises en demeure."""
    from app.models.audit_log import AuditLog
    from app.models.payment_history import PaymentHistory

    lignes = await _notes_visibles(db, user, tenant_id, Encaissement.id == note_id)
    if not lignes:
        raise HTTPException(status_code=404, detail="Note de débit introuvable")
    note, expert = lignes[0]
    articles = (await _articles_par_note(db, [note.id])).get(note.id, [])

    paiements = (
        await db.execute(
            select(PaymentHistory, User)
            .outerjoin(User, User.id == PaymentHistory.created_by)
            .where(PaymentHistory.encaissement_id == note.id, PaymentHistory.organisation_id == tenant_id)
            .order_by(PaymentHistory.date_paiement)
        )
    ).all()
    journal = (
        await db.execute(
            select(AuditLog, User)
            .outerjoin(User, User.id == AuditLog.user_id)
            .where(AuditLog.entity_type == "encaissements", AuditLog.entity_id == str(note.id))
            .order_by(AuditLog.created_at)
        )
    ).all()
    createur = await db.get(User, note.created_by) if note.created_by else None
    enregistrement = await db.get(NoteDebitImport, note.note_debit_import_id) if note.note_debit_import_id else None

    historique: list[dict[str, Any]] = [
        {
            "date": note.created_at.isoformat() if note.created_at else None,
            "type": "emission",
            "libelle": f"Note émise (import « {enregistrement.fichier} »)" if enregistrement else "Note émise",
            "auteur": _nom_utilisateur(createur),
        }
    ]
    for paiement, auteur in paiements:
        annule = (paiement.statut or "").upper() != "ACTIF"
        historique.append(
            {
                "date": paiement.date_paiement.isoformat() if paiement.date_paiement else None,
                "type": "paiement_annule" if annule else "paiement",
                "libelle": f"{'Versement annulé' if annule else 'Versement'} de {paiement.montant} {paiement.devise}",
                "auteur": _nom_utilisateur(auteur),
            }
        )
    for entree, auteur in journal:
        historique.append(
            {
                "date": entree.created_at.isoformat() if entree.created_at else None,
                "type": TYPES_HISTORIQUE.get(entree.action, "journal"),
                "libelle": LIBELLES_HISTORIQUE.get(entree.action, entree.action.replace("_", " ").capitalize()),
                "auteur": _nom_utilisateur(auteur),
            }
        )
    historique.sort(key=lambda e: e["date"] or "")

    return {
        **_document_note(note, expert, articles),
        "description": note.description,
        "relance_count": note.relance_count or 0,
        "derniere_relance_le": note.derniere_relance_le.isoformat() if note.derniere_relance_le else None,
        "nb_paiements": sum(1 for p, _ in paiements if (p.statut or "").upper() == "ACTIF"),
        "nb_mises_en_demeure": sum(1 for e, _ in journal if e.action == ACTION_MISE_EN_DEMEURE),
        "import": (
            {"id": str(enregistrement.id), "fichier": enregistrement.fichier}
            if enregistrement is not None
            else None
        ),
        "historique": historique,
        "comptes": await _comptes_de_paiement(db, tenant_id),
    }
