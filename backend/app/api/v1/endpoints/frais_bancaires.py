"""Frais bancaires : le constat d'un débit que la banque a déjà passé.

Personne ne décaisse : la banque s'est servie elle-même sur le compte. Il n'y a
donc ni bénéficiaire à prévenir, ni pièce à rapporter sous 48 heures, ni caisse
pour exécuter un ordre. L'enregistrement fait d'un geste ce que la sortie
directe fait en deux : l'ordre (type FRAIS_BANCAIRES) naît et il est aussitôt
réglé par une sortie de fonds sur le compte débité.

Ce qui ne s'applique pas, et pourquoi :

- le plafond de 100 USD et le cumul anti-fractionnement bornent une dépense
  qu'on CHOISIT de faire sans réquisition ; ici personne ne choisit ;
- la séparation programmeur / caissier protège une remise d'argent ; ici
  aucun argent ne passe de main en main.

Ce qui le remplace :

- l'avis de débit (ou le relevé) scanné, exigé à la saisie : c'est la seule
  pièce possible, et elle existe toujours ;
- le refus d'un doublon : la même ligne du relevé ne se constate qu'une fois ;
- un seuil d'alerte réglable, qui signale sans bloquer.

Tout le reste — solde du compte, imputation et dépassement budgétaires,
écriture comptable, annulation — passe par le circuit ordinaire de la sortie
de fonds : un second chemin finirait par diverger, et c'est le plus faible qui
ferait loi.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as app_settings
from app.api.deps import get_current_tenant_id, get_current_tenant_uuid, get_current_user
from app.api.v1.endpoints import sorties_fonds as sorties_fonds_endpoints
from app.api.v1.endpoints.ordres_decaissement import (
    _montant_direct_usd,
    _ordre_out,
    _user_has_permission,
    _utcnow,
)
from app.db.session import get_db
from app.models.banque import Banque
from app.models.budget import BudgetPoste
from app.models.compte_bancaire import CompteBancaire
from app.models.ordre_decaissement import (
    OrdreDecaissement,
    normaliser_cle_beneficiaire,
    normaliser_reference_frais,
)
from app.models.organisation_settings import OrganisationSettings
from app.models.sortie_fonds import SortieFonds
from app.models.user import User
from app.schemas.ordre_decaissement import OrdreDecaissementOut
from app.schemas.sortie_fonds import SortieFondsCreate
from app.services.audit_service import get_request_ip, log_action
from app.services.document_sequences import generate_document_number
from app.services.projets_activites import resoudre_projet_activite

router = APIRouter()

#: Type de la sortie de fonds qui règle un constat de frais bancaires.
TYPE_SORTIE_FRAIS = "frais_bancaires"
TYPE_ORDRE_FRAIS = "FRAIS_BANCAIRES"

#: Ce qu'une banque prélève, dans les mots du relevé.
NATURES_FRAIS: dict[str, str] = {
    "TENUE_COMPTE": "Frais de tenue de compte",
    "COMMISSION_VIREMENT": "Commission sur virement",
    "CARTE_SMS": "Frais de carte ou d'alertes SMS",
    "AGIOS": "Agios et intérêts débiteurs",
    "TAXES": "Taxes sur commissions",
    "AUTRE": "Autres frais bancaires",
}

DEFAUT_SEUIL_ALERTE_USD = Decimal("200")

PERMISSION_PROGRAMMER = "can_direct_disbursement"
PERMISSION_BANQUE = sorties_fonds_endpoints.PERMISSION_SORTIES_BANQUE


def _aujourdhui_local() -> date:
    """Le jour qu'il est chez celui qui saisit : un débit d'hier soir à
    Kinshasa n'est pas « dans le futur » parce que le serveur compte en UTC."""
    try:
        fuseau = ZoneInfo((app_settings.weekly_report_timezone or "UTC").strip() or "UTC")
    except Exception:
        fuseau = ZoneInfo("UTC")
    return datetime.now(fuseau).date()


async def _seuil_alerte(db: AsyncSession, tenant_id: int) -> Decimal:
    valeur = await db.scalar(
        select(OrganisationSettings.frais_bancaires_seuil_alerte_usd)
        .where(OrganisationSettings.organisation_id == tenant_id)
        .limit(1)
    )
    return Decimal(str(valeur)) if valeur is not None else DEFAUT_SEUIL_ALERTE_USD


def _montant(brut: str) -> Decimal:
    try:
        montant = Decimal(str(brut).replace(",", ".").strip()).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Montant invalide")
    if montant <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Le montant doit être strictement positif")
    return montant


@router.post("", response_model=OrdreDecaissementOut, status_code=status.HTTP_201_CREATED)
async def constater_frais_bancaires(
    request: Request,
    background_tasks: BackgroundTasks,
    compte_bancaire_id: int = Form(...),
    nature: str = Form(...),
    date_valeur: date = Form(...),
    reference: str = Form(..., max_length=100),
    montant: str = Form(...),
    budget_poste_id: int = Form(...),
    service_id: int = Form(...),
    motif: str | None = Form(default=None),
    project_activity_id: int | None = Form(default=None),
    fichiers: list[UploadFile] = File(default=[]),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    tenant_uuid: str = Depends(get_current_tenant_uuid),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Constate un débit de frais sur un compte bancaire et le règle aussitôt."""
    # --- Qui : celui qui programme les sorties directes ET voit la banque. Le
    # caissier ne voit pas ce qui sort d'un compte bancaire : ce constat n'est
    # pas pour lui, quel que soit le reste de ses droits.
    if not await _user_has_permission(db, user, PERMISSION_PROGRAMMER):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Privilèges insuffisants : constater des frais bancaires requiert {PERMISSION_PROGRAMMER}",
        )
    if not await _user_has_permission(db, user, PERMISSION_BANQUE):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Privilèges insuffisants ({PERMISSION_BANQUE}) : les frais bancaires se constatent côté banque.",
        )

    # --- Quoi : un débit identifiable sur le relevé.
    nature = (nature or "").strip().upper()
    if nature not in NATURES_FRAIS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Nature de frais inconnue")
    reference_normalisee = normaliser_reference_frais(reference)
    if not reference_normalisee:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Référence de l'avis de débit ou du relevé requise",
        )
    if date_valeur > _aujourdhui_local():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Date de valeur dans le futur : on ne constate qu'un débit déjà passé",
        )
    montant_frais = _montant(montant)
    pieces = [f for f in (fichiers or []) if f is not None and (f.filename or "").strip()]
    if not pieces:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Joignez le scan de l'avis de débit ou du relevé : c'est la pièce de ce constat",
        )

    # --- Où : un compte bancaire actif de l'organisation. Sa devise s'impose,
    # on ne la choisit pas : c'est celle dans laquelle la banque a débité.
    compte = await db.scalar(
        select(CompteBancaire).where(
            CompteBancaire.id == compte_bancaire_id,
            CompteBancaire.organisation_id == tenant_id,
        )
    )
    if compte is None or compte.is_active is False:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Compte bancaire invalide")
    if (compte.account_type or "BANK").upper() != "BANK":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Les frais bancaires se constatent sur un compte bancaire, pas sur une caisse",
        )
    devise = (compte.devise or "USD").upper()
    banque_nom = (
        await db.scalar(select(Banque.nom).where(Banque.id == compte.banque_id)) if compte.banque_id else None
    )
    beneficiaire = (banque_nom or compte.intitule or "Banque").strip()

    poste = await db.scalar(
        select(BudgetPoste).where(BudgetPoste.id == budget_poste_id, BudgetPoste.is_deleted.is_(False))
    )
    if poste is None or (poste.type or "").upper() != "DEPENSE":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Poste budgétaire invalide (type DEPENSE requis)")

    # --- Doublon : contrôle lisible ici, index d'unicité en base pour la course.
    doublon = await db.scalar(
        select(OrdreDecaissement.numero_ordre).where(
            OrdreDecaissement.organisation_id == tenant_id,
            OrdreDecaissement.type_sortie == TYPE_ORDRE_FRAIS,
            OrdreDecaissement.statut != "ANNULE",
            OrdreDecaissement.compte_bancaire_id == compte.id,
            OrdreDecaissement.frais_nature == nature,
            OrdreDecaissement.frais_reference == reference_normalisee,
            OrdreDecaissement.frais_date_valeur == date_valeur,
            OrdreDecaissement.montant == montant_frais,
        )
    )
    if doublon is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Ce débit est déjà constaté ({doublon}) : même compte, même référence, "
                "même nature, même date de valeur et même montant."
            ),
        )

    montant_usd = await _montant_direct_usd(db, tenant_id=tenant_id, montant=montant_frais, devise=devise)
    seuil = await _seuil_alerte(db, tenant_id)
    au_dela_du_seuil = montant_usd > seuil

    libelle_nature = NATURES_FRAIS[nature]
    complement = (motif or "").strip()
    motif_ordre = f"{libelle_nature} — réf. {reference_normalisee}" + (f" — {complement}" if complement else "")

    # La pièce d'abord : un fichier refusé (format, taille) arrête tout avant
    # la moindre écriture.
    chemins = await sorties_fonds_endpoints._save_sortie_annexes(
        pieces,
        sorties_fonds_endpoints._safe_ref(f"frais-bancaires-{reference_normalisee}"),
        tenant_uuid=tenant_uuid,
    )

    maintenant = _utcnow()
    numero_ordre = await generate_document_number(db, "OD", tenant_id, service_id=None)
    ordre = OrdreDecaissement(
        organisation_id=tenant_id,
        requisition_id=None,
        numero_ordre=numero_ordre,
        type_sortie=TYPE_ORDRE_FRAIS,
        beneficiaire=beneficiaire,
        beneficiaire_normalise=normaliser_cle_beneficiaire(beneficiaire),
        montant=montant_frais,
        montant_usd_snapshot=montant_usd,
        devise=devise,
        motif=motif_ordre,
        frais_nature=nature,
        frais_reference=reference_normalisee,
        frais_date_valeur=date_valeur,
        service_id=service_id,
        lignes=[
            {
                "budget_poste_id": poste.id,
                "rubrique": poste.code,
                "description": libelle_nature,
                "montant_total": float(montant_frais),
                "devise": devise,
            }
        ],
        project_activity_id=await resoudre_projet_activite(db, project_activity_id, tenant_id),
        mode_paiement="virement",
        canal="BANQUE",
        compte_bancaire_id=compte.id,
        statut="AUTORISE",
        autorise_par=user.id,
        autorise_le=maintenant,
        created_at=maintenant,
        updated_at=maintenant,
    )
    db.add(ordre)
    await db.flush()

    await log_action(
        db,
        user_id=user.id,
        action="FRAIS_BANCAIRES_CONSTATES",
        target_table="ordres_decaissement",
        target_id=str(ordre.id),
        new_value={
            "numero_ordre": numero_ordre,
            "compte_bancaire_id": compte.id,
            "nature": nature,
            "reference": reference_normalisee,
            "date_valeur": date_valeur.isoformat(),
            "montant": float(montant_frais),
            "devise": devise,
            "montant_usd": float(montant_usd),
            # Ce qu'un contrôleur cherchera d'abord : les débits inhabituels.
            "au_dela_du_seuil": au_dela_du_seuil,
            "seuil_alerte_usd": float(seuil),
        },
        ip_address=get_request_ip(request),
    )

    # --- Règlement immédiat par le circuit ordinaire : solde du compte,
    # budget (dépassement compris), écriture comptable, puis commit. Une
    # erreur à ce stade annule l'ordre avec le reste de la transaction.
    sortie_out = await sorties_fonds_endpoints.create_sortie_fonds(
        payload=SortieFondsCreate(
            type_sortie=TYPE_SORTIE_FRAIS,
            ordre_decaissement_id=ordre.id,
            budget_poste_id=poste.id,
            service_id=service_id,
            montant_paye=montant_frais,
            mode_paiement="virement",
            devise=devise,
            canal="BANQUE",
            compte_bancaire_id=compte.id,
            reference=reference_normalisee,
            motif=motif_ordre,
            beneficiaire=beneficiaire,
            justificatif_requis=False,
        ),
        request=request,
        background_tasks=background_tasks,
        idempotency_key=None,
        user=user,
        tenant_id=tenant_id,
        db=db,
    )

    sortie = await db.scalar(
        select(SortieFonds).where(SortieFonds.id == sortie_out.id, SortieFonds.organisation_id == tenant_id)
    )
    if sortie is not None:
        sortie.annexes = list(sortie.annexes or []) + chemins
        # La ligne du relevé qui porte ce débit : c'est elle qu'un
        # rapprochement cherchera.
        sortie.bank_statement_ref = reference_normalisee
        await db.commit()

    await db.refresh(ordre)
    sortie_ref = getattr(sortie_out, "reference_numero", None)
    out = _ordre_out(ordre, users_map={user.id: user}, sortie_ref=sortie_ref)
    out["au_dela_du_seuil"] = au_dela_du_seuil
    out["seuil_alerte_usd"] = seuil
    return out
