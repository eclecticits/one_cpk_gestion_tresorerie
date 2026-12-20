from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_tenant_id,
    get_current_user,
)
from app.api.v1.endpoints.budget import list_budget_postes
from app.db.session import get_db
from app.models.ligne_requisition import LigneRequisition
from app.models.ordre_decaissement import (
    OrdreDecaissement,
    normaliser_cle_beneficiaire,
    normaliser_cle_reunion,
)
from app.models.organisation_settings import OrganisationSettings
from app.models.print_settings import PrintSettings
from app.models.rbac import Permission, role_permissions
from app.models.requisition import Requisition
from app.models.sortie_fonds import SortieFonds
from app.models.user import User
from app.schemas.budget import BudgetPostesResponse
from app.schemas.ordre_decaissement import (
    OrdreDecaissementCancel,
    OrdreDecaissementCreate,
    OrdreDecaissementListResponse,
    OrdreDecaissementOut,
)
from app.services import beneficiaires as beneficiaires_service
from app.services.audit_service import get_request_ip, log_action
from app.services.caisses import charger_caisse
from app.services.budget_execution import bornes_periode
from app.services.document_sequences import generate_document_number
from app.services.financement_reunions import liberer_imputation_de_l_ordre, montant_reserve
from app.services.projets_activites import resoudre_projet_activite
from app.services.reglement import (
    CANAL_BANQUE,
    MODE_PAIEMENT_MIXTE,
    calculer_volets,
    canal_pour_mode,
    normaliser_mode,
    resoudre_compte_bancaire,
)


async def _caisse_de_l_ordre(
    db: AsyncSession, tenant_id: int, canal: str | None, caisse_id: int | None
) -> int | None:
    """La caisse désignée par l'ordre, pour un volet en espèces seulement.

    Désignée, elle s'impose au paiement comme le compte bancaire d'un volet
    bancaire : la caisse exécute, elle ne choisit pas d'où l'argent sort.
    Elle doit exister et ne pas être retirée ; être ouverte n'est exigé qu'au
    paiement.
    """
    if (canal or "").upper() != "CAISSE" or not isinstance(caisse_id, int):
        return None
    return (await charger_caisse(db, tenant_id, caisse_id)).id

router = APIRouter()

# Statuts de réquisition permettant d'émettre / payer des ordres de décaissement
REQ_STATUTS_OD = {"APPROUVEE", "EN_DECAISSEMENT"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _is_admin(user: User) -> bool:
    return (user.role or "").lower() in {"admin", "super_admin"}


LIMITE_SORTIE_DIRECTE_USD = Decimal("100")

# Bornes d'une collation de réunion quand l'organisation n'en a réglé aucune.
# Le plafond de montant n'a pas de sens ici : quarante participants à cinq
# dollars font deux cents dollars et restent une collation. C'est le prix PAR
# TÊTE qui dit ce qu'est la dépense ; le total dit seulement jusqu'où elle peut
# aller sans passer par une réquisition.
DEFAUT_COLLATION_PAR_PERSONNE_USD = Decimal("5")
DEFAUT_COLLATION_TOTAL_USD = Decimal("100")
# Le plafond par réunion borne une dépense, pas une journée : sans cette borne,
# il suffirait d'aligner les réunions pour vider la caisse par petites salles
# successives, chacune dans les clous.
DEFAUT_COLLATION_24H_USD = Decimal("400")


def _beneficiaire_requisition(req: Requisition, fallback: str | None = None) -> str:
    # Le bénéficiaire de l'ordre descend de la réquisition, avec repli sur celui
    # que le programmeur a saisi — le schéma l'exige (min_length=2), donc la
    # chaîne aboutit toujours. Pas de libellé de remplissage : c'est cette
    # valeur qui identifie l'ordre au plafond anti-fractionnement, et un
    # « Bénéficiaire non renseigné » y agrégerait des ordres sans rapport.
    beneficiaire = (
        (getattr(req, "beneficiaire", None) or "").strip()
        or (getattr(req, "instance_beneficiaire", None) or "").strip()
        or (fallback or "").strip()
    )
    if not beneficiaire:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Bénéficiaire requis : ni la réquisition ni l'ordre n'en désignent un",
        )
    return beneficiaire


async def _montant_direct_usd(
    db: AsyncSession,
    *,
    tenant_id: int,
    montant: Decimal,
    devise: str,
) -> Decimal:
    montant = Decimal(str(montant or 0))
    if devise == "USD":
        return montant.quantize(Decimal("0.01"))
    ps_res = await db.execute(
        select(PrintSettings).where(PrintSettings.organisation_id == tenant_id).limit(1)
    )
    ps = ps_res.scalar_one_or_none()
    rate = None
    if ps is not None:
        try:
            rate = Decimal(str(ps.exchange_rate_cdf or ps.exchange_rate or 0))
        except (TypeError, ValueError, ArithmeticError):
            rate = None
    if not rate or rate <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Taux de change indisponible : sortie directe en CDF impossible (plafond 100 USD)",
        )
    return (montant / rate).quantize(Decimal("0.01"))


def _cle_advisory_fractionnement(tenant_id: int, service_id: int, cle_beneficiaire: str) -> int:
    digest = hashlib.sha256(
        f"od-direct:{tenant_id}:{service_id}:{cle_beneficiaire}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _assert_pas_fractionnement_direct(
    db: AsyncSession,
    *,
    tenant_id: int,
    beneficiaire: str,
    service_id: int,
    montant_usd: Decimal,
    exclure_ordre_id: uuid.UUID | None = None,
) -> None:
    """Le cumul 24 h par (organisation, service, bénéficiaire) tient-il sous le plafond ?

    `exclure_ordre_id` sert la correction d'un ordre existant : son montant
    actuel est déjà dans le cumul, et l'y laisser le ferait se heurter à
    lui-même — un ordre de 90 USD corrigé en 80 serait refusé pour un cumul
    de 170.
    """
    depuis = _utcnow() - timedelta(hours=24)
    cle_beneficiaire = normaliser_cle_beneficiaire(beneficiaire)
    # Le contrôle doit être atomique, sinon il ne contrôle rien : deux ordres
    # concurrents de 60 USD pour le même bénéficiaire liraient tous les deux un
    # cumul de 0 et passeraient. Le verrou est transactionnel et porte sur la
    # même clé que le regroupement (tenant, service, bénéficiaire normalisé) :
    # il sérialise les seules requêtes qui peuvent se fractionner entre elles.
    await db.execute(select(func.pg_advisory_xact_lock(
        _cle_advisory_fractionnement(tenant_id, service_id, cle_beneficiaire)
    )))
    # `montant_usd_snapshot` n'existe que depuis la bascule : pour un ordre en
    # USD antérieur, le montant EST le montant en USD. Sans ce repli, tout
    # l'historique compterait pour zéro et le plafond serait contournable en
    # s'appuyant sur des ordres déjà passés.
    montant_usd_existant = func.coalesce(
        OrdreDecaissement.montant_usd_snapshot,
        case(
            (func.upper(OrdreDecaissement.devise) == "USD", OrdreDecaissement.montant),
            else_=None,
        ),
        0,
    )
    cumul_anterieur = await db.scalar(
        select(func.coalesce(func.sum(montant_usd_existant), 0))
        .where(
            OrdreDecaissement.organisation_id == tenant_id,
            OrdreDecaissement.requisition_id.is_(None),
            OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
            OrdreDecaissement.created_at >= depuis,
            OrdreDecaissement.service_id == service_id,
            # Une collation n'entre pas dans ce cumul : elle a son propre
            # plafond et sa propre clé. L'y laisser ferait qu'une collation de
            # 300 USD bloquerait pour 24 h toute sortie directe du même
            # responsable, au nom d'un fractionnement qui n'existe pas.
            OrdreDecaissement.type_sortie != "COLLATION",
            # Colonne nue : la clé a été normalisée à l'écriture, une seule
            # fois et par le même code que celui qui la cherche ici. C'est ce
            # qui rend le filtre indexable (ix_ordres_direct_fractionnement) et
            # ce qui rend l'écart de normalisation impossible par construction.
            OrdreDecaissement.beneficiaire_normalise == cle_beneficiaire,
            *(
                (OrdreDecaissement.id != exclure_ordre_id,)
                if exclure_ordre_id is not None
                else ()
            ),
        )
    )
    cumul = Decimal(montant_usd or 0) + Decimal(str(cumul_anterieur or 0))
    if cumul > LIMITE_SORTIE_DIRECTE_USD:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Fractionnement détecté : le cumul des ordres directs similaires "
                "sur 24h dépasse 100 USD. Créez une réquisition."
            ),
        )


async def _plafonds_collation(db: AsyncSession, tenant_id: int) -> tuple[Decimal, Decimal, Decimal]:
    """Les trois bornes d'une collation : par tête, par réunion, par journée.

    Le prix par tête dit que c'en est bien une — deux cents dollars pour deux
    personnes n'est pas une collation, quel que soit le nom qu'on lui donne. Le
    total par réunion dit ce qu'une salle peut coûter. Le cumul sur vingt-quatre
    heures dit ce qu'une journée peut coûter : sans lui, il suffirait d'aligner
    les réunions — une le matin, une l'après-midi — pour vider la caisse par
    petites salles successives, chacune dans les clous.
    """
    res = await db.execute(
        select(OrganisationSettings).where(OrganisationSettings.organisation_id == tenant_id).limit(1)
    )
    settings = res.scalar_one_or_none()
    par_personne = getattr(settings, "collation_plafond_par_personne_usd", None)
    total = getattr(settings, "collation_plafond_total_usd", None)
    jour = getattr(settings, "collation_plafond_24h_usd", None)
    return (
        Decimal(str(par_personne)) if par_personne is not None else DEFAUT_COLLATION_PAR_PERSONNE_USD,
        Decimal(str(total)) if total is not None else DEFAUT_COLLATION_TOTAL_USD,
        Decimal(str(jour)) if jour is not None else DEFAUT_COLLATION_24H_USD,
    )


def _cle_advisory_collation_jour(tenant_id: int) -> int:
    digest = hashlib.sha256(f"od-collation-24h:{tenant_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _assert_collations_du_jour(
    db: AsyncSession,
    *,
    tenant_id: int,
    montant_usd: Decimal,
    plafond_24h: Decimal,
    exclure_ordre_id: uuid.UUID | None = None,
) -> None:
    """Les collations des vingt-quatre dernières heures tiennent-elles sous le
    plafond de la journée ?

    Cette borne-ci ne regarde ni la réunion ni le bénéficiaire : elle compte
    tout ce que l'organisation a servi. C'est la seule façon d'empêcher que
    trois réunions distinctes, chacune sous son propre plafond, ne fassent
    ensemble une dépense que personne n'a approuvée.
    """
    await db.execute(select(func.pg_advisory_xact_lock(_cle_advisory_collation_jour(tenant_id))))
    depuis = _utcnow() - timedelta(hours=24)
    montant_usd_existant = func.coalesce(
        OrdreDecaissement.montant_usd_snapshot,
        case(
            (func.upper(OrdreDecaissement.devise) == "USD", OrdreDecaissement.montant),
            else_=None,
        ),
        0,
    )
    cumul_anterieur = await db.scalar(
        select(func.coalesce(func.sum(montant_usd_existant), 0)).where(
            OrdreDecaissement.organisation_id == tenant_id,
            OrdreDecaissement.requisition_id.is_(None),
            OrdreDecaissement.type_sortie == "COLLATION",
            OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
            OrdreDecaissement.created_at >= depuis,
            *(
                (OrdreDecaissement.id != exclure_ordre_id,)
                if exclure_ordre_id is not None
                else ()
            ),
        )
    )
    cumul = Decimal(montant_usd or 0) + Decimal(str(cumul_anterieur or 0))
    if cumul > plafond_24h:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Collations limitées à {plafond_24h} USD sur 24 h : celles déjà "
                f"programmées et celle-ci cumulent {cumul} USD. Créez une réquisition."
            ),
        )


def _cle_advisory_collation(tenant_id: int, cle_reunion: str, jour: date) -> int:
    digest = hashlib.sha256(
        f"od-collation:{tenant_id}:{cle_reunion}:{jour.isoformat()}".encode("utf-8")
    ).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _assert_pas_fractionnement_collation(
    db: AsyncSession,
    *,
    tenant_id: int,
    cle_reunion: str,
    jour: date,
    montant_usd: Decimal,
    plafond_total: Decimal,
    exclure_ordre_id: uuid.UUID | None = None,
) -> None:
    """Le cumul des collations d'UNE MÊME RÉUNION tient-il sous le plafond ?

    La clé est la réunion et sa date, non le bénéficiaire : deux réunions du
    même jour pour un même responsable sont deux dépenses, et une assemblée de
    quarante-cinq personnes découpée en trois ordres de quinze n'en est qu'une.
    Sans ce regroupement, le plafond total ne protégerait rien — il suffirait de
    servir la même salle en plusieurs fois.

    Pas de fenêtre de 24 h ici : la réunion EST la borne. Une collation saisie
    le lendemain pour la réunion de la veille appartient encore à cette réunion.
    """
    await db.execute(select(func.pg_advisory_xact_lock(
        _cle_advisory_collation(tenant_id, cle_reunion, jour)
    )))
    montant_usd_existant = func.coalesce(
        OrdreDecaissement.montant_usd_snapshot,
        case(
            (func.upper(OrdreDecaissement.devise) == "USD", OrdreDecaissement.montant),
            else_=None,
        ),
        0,
    )
    cumul_anterieur = await db.scalar(
        select(func.coalesce(func.sum(montant_usd_existant), 0)).where(
            OrdreDecaissement.organisation_id == tenant_id,
            OrdreDecaissement.requisition_id.is_(None),
            OrdreDecaissement.type_sortie == "COLLATION",
            OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
            OrdreDecaissement.reunion_normalisee == cle_reunion,
            OrdreDecaissement.reunion_date == jour,
            *(
                (OrdreDecaissement.id != exclure_ordre_id,)
                if exclure_ordre_id is not None
                else ()
            ),
        )
    )
    cumul = Decimal(montant_usd or 0) + Decimal(str(cumul_anterieur or 0))
    if cumul > plafond_total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Fractionnement détecté : les collations de cette réunion cumulent "
                f"{cumul} USD, au-delà du plafond de {plafond_total} USD. "
                f"Créez une réquisition."
            ),
        )


async def _controler_sortie_directe(
    db: AsyncSession,
    *,
    tenant_id: int,
    payload: Any,
    exclure_ordre_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Les contrôles d'une sortie directe, et les champs qu'ils arrêtent.

    Création et correction passent par ici : deux copies de ces règles
    finiraient par diverger, et c'est le chemin le plus faible qui ferait loi.

    Le nom du bénéficiaire — et, pour une collation, celui de la réunion — est
    arrêté AVANT le contrôle : c'est de lui que la clé de regroupement est
    tirée, et chercher sur une valeur pour en enregistrer une autre rouvrirait
    l'écart que la clé stockée est censée fermer.
    """
    beneficiaire = payload.beneficiaire.strip()
    est_collation = str(getattr(payload, "type_sortie", "SIMPLE") or "SIMPLE").upper() == "COLLATION"

    if not est_collation:
        montant = Decimal(payload.montant or 0)
        montant_usd = await _montant_direct_usd(
            db, tenant_id=tenant_id, montant=montant, devise=payload.devise
        )
        if montant_usd > LIMITE_SORTIE_DIRECTE_USD:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Sortie directe limitée à 100 USD : au-delà, créez une réquisition",
            )
        await _assert_pas_fractionnement_direct(
            db,
            tenant_id=tenant_id,
            beneficiaire=beneficiaire,
            service_id=payload.service_id,
            montant_usd=montant_usd,
            exclure_ordre_id=exclure_ordre_id,
        )
        return {
            "type_sortie": "SIMPLE",
            "beneficiaire": beneficiaire,
            "beneficiaire_normalise": normaliser_cle_beneficiaire(beneficiaire),
            "montant": montant,
            "montant_usd_snapshot": montant_usd,
            "reunion_intitule": None,
            "reunion_date": None,
            "reunion_normalisee": None,
            "participants": None,
            "montant_par_personne": None,
            "motif": payload.motif,
        }

    intitule = (getattr(payload, "reunion_intitule", None) or "").strip()
    jour = getattr(payload, "reunion_date", None)
    participants = int(getattr(payload, "participants", None) or 0)
    par_personne = Decimal(getattr(payload, "montant_par_personne", None) or 0)
    if not intitule:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Intitulé de la réunion requis pour une collation",
        )
    if jour is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Date de la réunion requise pour une collation",
        )
    if participants < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Nombre de participants requis pour une collation",
        )
    if par_personne <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Montant par personne requis pour une collation",
        )

    # Le total est DÉRIVÉ, jamais déclaré : entre ce que le serveur contrôle et
    # ce que la caisse paiera, un écart n'aurait aucune raison d'exister.
    montant = (Decimal(participants) * par_personne).quantize(Decimal("0.01"))
    montant_usd = await _montant_direct_usd(
        db, tenant_id=tenant_id, montant=montant, devise=payload.devise
    )
    par_personne_usd = await _montant_direct_usd(
        db, tenant_id=tenant_id, montant=par_personne, devise=payload.devise
    )
    plafond_tete, plafond_total, plafond_24h = await _plafonds_collation(db, tenant_id)
    if par_personne_usd > plafond_tete:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Collation limitée à {plafond_tete} USD par personne : "
                f"{par_personne_usd} USD par tête refusé. Au-delà, créez une réquisition."
            ),
        )
    if montant_usd > plafond_total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Collation limitée à {plafond_total} USD au total : "
                f"{participants} × {par_personne_usd} font {montant_usd} USD. "
                f"Au-delà, créez une réquisition."
            ),
        )

    cle_reunion = normaliser_cle_reunion(intitule)
    await _assert_pas_fractionnement_collation(
        db,
        tenant_id=tenant_id,
        cle_reunion=cle_reunion,
        jour=jour,
        montant_usd=montant_usd,
        plafond_total=plafond_total,
        exclure_ordre_id=exclure_ordre_id,
    )
    await _assert_collations_du_jour(
        db,
        tenant_id=tenant_id,
        montant_usd=montant_usd,
        plafond_24h=plafond_24h,
        exclure_ordre_id=exclure_ordre_id,
    )

    return {
        "type_sortie": "COLLATION",
        "beneficiaire": beneficiaire,
        "beneficiaire_normalise": normaliser_cle_beneficiaire(beneficiaire),
        "montant": montant,
        "montant_usd_snapshot": montant_usd,
        "reunion_intitule": intitule,
        "reunion_date": jour,
        "reunion_normalisee": cle_reunion,
        "participants": participants,
        "montant_par_personne": par_personne,
        # Le motif reste exigé, mais la réunion le dit déjà : le réclamer deux
        # fois ne ferait que recopier la même phrase.
        "motif": (payload.motif or "").strip() or f"Collation — {intitule} du {jour.isoformat()}",
    }


async def _user_has_permission(db: AsyncSession, user: User, permission_code: str) -> bool:
    if _is_admin(user):
        return True
    if not user.role_id:
        return False
    res = await db.execute(
        select(Permission.id)
        .join(role_permissions, role_permissions.c.permission_id == Permission.id)
        .where(role_permissions.c.role_id == user.role_id)
        .where(Permission.code == permission_code)
        .limit(1)
    )
    return res.scalar_one_or_none() is not None


def _user_info(user: User | None) -> dict[str, Any] | None:
    if user is None:
        return None
    return {"id": str(user.id), "prenom": user.prenom, "nom": user.nom, "email": user.email}


def _ordre_out(
    ordre: OrdreDecaissement,
    *,
    requisition: Requisition | None = None,
    users_map: dict[uuid.UUID, User] | None = None,
    sortie_ref: str | None = None,
) -> dict[str, Any]:
    users_map = users_map or {}
    return {
        "id": str(ordre.id),
        "organisation_id": ordre.organisation_id,
        "requisition_id": str(ordre.requisition_id) if ordre.requisition_id else None,
        "numero_ordre": ordre.numero_ordre,
        "beneficiaire": ordre.beneficiaire,
        **beneficiaires_service.champs_publics(ordre),
        "montant": ordre.montant or 0,
        "devise": ordre.devise,
        "motif": ordre.motif,
        "type_sortie": getattr(ordre, "type_sortie", None) or "SIMPLE",
        # Ce qui rend le total d'une collation vérifiable : d'où il sort.
        "reunion_intitule": getattr(ordre, "reunion_intitule", None),
        "reunion_date": getattr(ordre, "reunion_date", None),
        "participants": getattr(ordre, "participants", None),
        "montant_par_personne": getattr(ordre, "montant_par_personne", None),
        "frais_nature": getattr(ordre, "frais_nature", None),
        "frais_reference": getattr(ordre, "frais_reference", None),
        "frais_date_valeur": getattr(ordre, "frais_date_valeur", None),
        "service_id": ordre.service_id,
        "lignes": ordre.lignes,
        "project_activity_id": getattr(ordre, "project_activity_id", None),
        "a_valoir": bool(getattr(ordre, "a_valoir", False)),
        "instance_beneficiaire": getattr(ordre, "instance_beneficiaire", None),
        "notes_a_valoir": getattr(ordre, "notes_a_valoir", None),
        "montant_usd_snapshot": getattr(ordre, "montant_usd_snapshot", None),
        "mode_paiement": ordre.mode_paiement,
        "canal": ordre.canal,
        "compte_bancaire_id": ordre.compte_bancaire_id,
        "caisse_id": getattr(ordre, "caisse_id", None),
        "statut": ordre.statut,
        "autorise_par": str(ordre.autorise_par) if ordre.autorise_par else None,
        "autorise_le": ordre.autorise_le,
        "autorise_par_user": _user_info(users_map.get(ordre.autorise_par)),
        "paye_par": str(ordre.paye_par) if ordre.paye_par else None,
        "paye_le": ordre.paye_le,
        "paye_par_user": _user_info(users_map.get(ordre.paye_par)),
        "sortie_fonds_id": str(ordre.sortie_fonds_id) if ordre.sortie_fonds_id else None,
        "sortie_reference_numero": sortie_ref,
        "annule_par": str(ordre.annule_par) if ordre.annule_par else None,
        "annule_le": ordre.annule_le,
        "motif_annulation": ordre.motif_annulation,
        "created_at": ordre.created_at,
        "requisition_numero": requisition.numero_requisition if requisition else None,
        "requisition_objet": requisition.objet if requisition else None,
        "requisition_montant_total": (requisition.montant_total or 0) if requisition else None,
        "requisition_status": requisition.status if requisition else None,
    }


def _appliquer_a_valoir(ordre: OrdreDecaissement, payload: OrdreDecaissementCreate) -> None:
    """Pose le volet « à valoir » d'une sortie directe, vidé quand la case est décochée."""
    a_valoir = bool(payload.a_valoir)
    ordre.a_valoir = a_valoir
    ordre.instance_beneficiaire = ((payload.instance_beneficiaire or "").strip() or None) if a_valoir else None
    ordre.notes_a_valoir = ((payload.notes_a_valoir or "").strip() or None) if a_valoir else None


async def _montants_engages(db: AsyncSession, requisition_id: uuid.UUID) -> tuple[Decimal, Decimal]:
    """Retourne (total payé, total autorisé non payé) pour une réquisition."""
    res = await db.execute(
        select(OrdreDecaissement.statut, func.coalesce(func.sum(OrdreDecaissement.montant), 0))
        .where(
            OrdreDecaissement.requisition_id == requisition_id,
            OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
        )
        .group_by(OrdreDecaissement.statut)
    )
    total_paye = Decimal("0")
    total_autorise = Decimal("0")
    for statut, montant in res.all():
        if statut == "PAYE":
            total_paye = Decimal(montant or 0)
        elif statut == "AUTORISE":
            total_autorise = Decimal(montant or 0)
    return total_paye, total_autorise


async def _volets_requisition(db: AsyncSession, req: Requisition) -> list:
    """Volets de règlement de la réquisition, dérivés de ses lignes."""
    res = await db.execute(
        select(LigneRequisition)
        .where(LigneRequisition.requisition_id == req.id)
        .order_by(LigneRequisition.id.asc())
    )
    return calculer_volets(res.scalars().all(), mode_defaut=req.mode_paiement or "cash")


async def _montants_engages_par_volet(
    db: AsyncSession, requisition_id: uuid.UUID
) -> dict[tuple[str, int | None], Decimal]:
    """Cumul (autorisé + payé) par volet, lu sur les ordres déjà émis.

    Un ordre annulé libère son enveloppe : seuls AUTORISE et PAYE comptent, comme
    pour le plafond global.
    """
    res = await db.execute(
        select(
            OrdreDecaissement.mode_paiement,
            OrdreDecaissement.compte_bancaire_id,
            func.coalesce(func.sum(OrdreDecaissement.montant), 0),
        )
        .where(
            OrdreDecaissement.requisition_id == requisition_id,
            OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
        )
        .group_by(OrdreDecaissement.mode_paiement, OrdreDecaissement.compte_bancaire_id)
    )
    cumuls: dict[tuple[str, int | None], Decimal] = {}
    for mode, compte, montant in res.all():
        cumuls[(normaliser_mode(mode), compte)] = Decimal(str(montant or 0))
    return cumuls


async def _montants_engages_par_poste(
    db: AsyncSession, requisition_id: uuid.UUID
) -> dict[int, Decimal]:
    """Cumul (autorisé + payé) par poste budgétaire, lu dans les lignes des ordres."""
    res = await db.execute(
        select(OrdreDecaissement.lignes).where(
            OrdreDecaissement.requisition_id == requisition_id,
            OrdreDecaissement.statut.in_(("AUTORISE", "PAYE")),
        )
    )
    acc: dict[int, Decimal] = {}
    for (lignes,) in res.all():
        for ligne in lignes or []:
            try:
                pid = int(ligne["budget_poste_id"])
                montant = Decimal(str(ligne.get("montant") or 0))
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
            acc[pid] = acc.get(pid, Decimal("0")) + montant
    return acc


async def _enveloppe_par_poste(
    db: AsyncSession, requisition_id: uuid.UUID
) -> dict[int, Decimal]:
    """Enveloppe autorisable par poste = somme des lignes de la réquisition."""
    res = await db.execute(
        select(
            LigneRequisition.budget_poste_id,
            func.coalesce(func.sum(LigneRequisition.montant_total), 0),
        )
        .where(
            LigneRequisition.requisition_id == requisition_id,
            LigneRequisition.budget_poste_id.isnot(None),
        )
        .group_by(LigneRequisition.budget_poste_id)
    )
    return {int(pid): Decimal(total or 0) for pid, total in res.all()}


async def creer_tranche_progressive(
    db: AsyncSession,
    *,
    payload: OrdreDecaissementCreate,
    user: User,
    tenant_id: int,
    ip_address: str | None = None,
    beneficiaire_impose: str | None = None,
    imputation_exclue_id: uuid.UUID | None = None,
    dotation_exclue_id: uuid.UUID | None = None,
    autorisateur: User | None = None,
) -> tuple[OrdreDecaissement, Requisition]:
    """Autorise une tranche sur une réquisition à décaissement progressif.

    Contrôles (permission, demandeur, plafonds global, par poste et par volet),
    création de l'ordre et journal d'audit — sans valider la transaction :
    l'appelant committe, ce qui permet de lier l'ordre à autre chose (une
    réunion imputée, par exemple) dans la même transaction.

    `autorisateur` : celui au nom de qui la tranche est autorisée, quand ce
    n'est pas l'utilisateur qui agit — le demandeur qui a fixé la dotation
    d'une unité, pour une réunion autorisée d'office. Ses droits sont vérifiés
    à cet instant ; l'utilisateur reste l'auteur dans le journal.
    """
    autorisant = autorisateur or user
    if not await _user_has_permission(db, autorisant, "can_authorize_disbursement"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Privilèges insuffisants (can_authorize_disbursement)",
        )
    # Verrou sur la réquisition : garantit l'invariant de plafond en cas de
    # créations concurrentes.
    res = await db.execute(
        select(Requisition)
        .where(
            Requisition.id == payload.requisition_id,
            Requisition.organisation_id == tenant_id,
            Requisition.is_deleted.is_(False),
        )
        .with_for_update()
    )
    req = res.scalar_one_or_none()
    if req is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Réquisition introuvable")

    if not bool(req.decaissement_progressif):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cette réquisition n'est pas en mode décaissement progressif",
        )
    if (req.status or "").upper() not in REQ_STATUTS_OD:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La réquisition doit être approuvée avant d'autoriser un décaissement",
        )
    # Séparation des pouvoirs : seul le demandeur (ou un admin) autorise les tranches
    if not _is_admin(autorisant) and (req.created_by is None or req.created_by != autorisant.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul le demandeur de la réquisition peut autoriser un décaissement",
        )

    if req.reliquat_cloture_le is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Le reliquat de cette réquisition a été clôturé : aucune nouvelle tranche.",
        )
    total_paye, total_autorise = await _montants_engages(db, req.id)
    # Réunions proposées en attente de décision et restant des dotations des
    # unités : réservés, une tranche saisie à la main ne peut pas les consommer.
    total_reserve = await montant_reserve(
        db, req.id, exclure_imputation_id=imputation_exclue_id, exclure_dotation_id=dotation_exclue_id
    )
    plafond = Decimal(req.montant_total or 0)
    engage = total_paye + total_autorise + total_reserve
    if engage + Decimal(payload.montant) > plafond:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Plafond de la réquisition dépassé : montant total {plafond}, "
                f"déjà payé {total_paye}, autorisé en attente {total_autorise}, "
                + (f"réservé pour des réunions et des dotations {total_reserve}, " if total_reserve else "")
                + f"reliquat disponible {plafond - engage}"
            ),
        )

    # Répartition de la tranche par poste budgétaire (imputation multi-postes).
    enveloppes = await _enveloppe_par_poste(db, req.id)
    if payload.lignes:
        repartition = [
            (
                int(ligne["budget_poste_id"]),
                Decimal(str(ligne.get("montant", ligne.get("montant_total")) or 0)),
                ligne.get("libelle"),
            )
            for ligne in payload.lignes
        ]
    elif len(enveloppes) == 1:
        (seul_poste,) = tuple(enveloppes)
        repartition = [(seul_poste, Decimal(payload.montant), None)]
    elif len(enveloppes) == 0:
        repartition = []  # réquisition sans poste : pas d'imputation budgétaire
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Cette réquisition a plusieurs postes budgétaires : précisez le "
                "montant par poste (champ 'lignes')."
            ),
        )

    lignes_json: list[dict[str, Any]] | None = None
    if repartition:
        somme = sum((m for _, m, _ in repartition), Decimal("0"))
        if abs(somme - Decimal(payload.montant)) > Decimal("0.01"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"La somme des montants par poste ({somme}) doit égaler le "
                    f"montant de la tranche ({Decimal(payload.montant)})."
                ),
            )
        engage_poste = await _montants_engages_par_poste(db, req.id)
        for pid, montant_ligne, _lib in repartition:
            if pid not in enveloppes:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Le poste budgétaire {pid} n'appartient pas à cette réquisition.",
                )
            deja = engage_poste.get(pid, Decimal("0")) + await montant_reserve(
                db,
                req.id,
                budget_poste_id=pid,
                exclure_imputation_id=imputation_exclue_id,
                exclure_dotation_id=dotation_exclue_id,
            )
            if deja + montant_ligne > enveloppes[pid] and not _is_admin(autorisant):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=(
                        f"Enveloppe du poste dépassée (poste {pid}) : enveloppe "
                        f"{enveloppes[pid]}, déjà engagé {deja}, demandé {montant_ligne}."
                    ),
                )
        lignes_json = [
            {"budget_poste_id": pid, "montant": float(montant_ligne), "libelle": lib}
            for pid, montant_ligne, lib in repartition
        ]

    # --- Volet de règlement de la tranche.
    # L'autorisateur peut redéfinir le mode saisi par le demandeur ; à défaut,
    # la tranche hérite du règlement de la réquisition. Une réquisition mixte
    # n'a rien d'héritable : le volet doit être désigné explicitement.
    volets = await _volets_requisition(db, req)
    mode_ordre = normaliser_mode(payload.mode_paiement)
    if not mode_ordre:
        if normaliser_mode(req.mode_paiement) == MODE_PAIEMENT_MIXTE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "Réquisition à règlement mixte : précisez le mode de paiement "
                    "du volet que cette tranche règle."
                ),
            )
        mode_ordre = normaliser_mode(req.mode_paiement) or "cash"
    compte_ordre = payload.compte_bancaire_id
    if compte_ordre is None and len(volets) == 1:
        compte_ordre = volets[0].compte_bancaire_id
    compte_ordre = await resoudre_compte_bancaire(
        compte_ordre,
        mode_paiement=mode_ordre,
        tenant_id=tenant_id,
        db=db,
    )
    canal_ordre = canal_pour_mode(mode_ordre)
    if canal_ordre == CANAL_BANQUE and compte_ordre is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="compte_bancaire_id requis pour un volet bancaire",
        )

    # Plafond par volet : chaque volet est une enveloppe autonome. Le plafond
    # global vérifié plus haut ne suffit pas — sans ce contrôle, une tranche
    # caisse pourrait consommer l'enveloppe destinée à la banque.
    if volets:
        volet_cible = next(
            (
                v
                for v in volets
                if v.mode_paiement == mode_ordre and v.compte_bancaire_id == compte_ordre
            ),
            None,
        )
        if volet_cible is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Ce mode de paiement ne correspond à aucun volet de la réquisition.",
            )
        engages = await _montants_engages_par_volet(db, req.id)
        engage_volet = engages.get((mode_ordre, compte_ordre), Decimal("0"))
        # Tranches réglées par un canal que la réquisition a quitté depuis
        # (changement de canal en cours de décaissement) : elles ont consommé
        # l'enveloppe des lignes passées sur le volet actuel, pas une autre.
        cles_volets = {(v.mode_paiement, v.compte_bancaire_id) for v in volets}
        engage_ancien_canal = sum(
            (montant for cle, montant in engages.items() if cle not in cles_volets),
            Decimal("0"),
        )
        if engage_volet + engage_ancien_canal + Decimal(payload.montant) > volet_cible.montant_total:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Plafond du volet dépassé : enveloppe {volet_cible.montant_total}, "
                    f"déjà engagé {engage_volet + engage_ancien_canal}, demandé {Decimal(payload.montant)}."
                ),
            )

    # Numéro d'OD dérivé de la réquisition : chaque réquisition a sa propre suite
    # d'ordres (REQ…-OD-00001, -OD-00002, …). Le verrou with_for_update sur la
    # réquisition (plus haut) sérialise les créations concurrentes → pas de doublon.
    count_res = await db.execute(
        select(func.count())
        .select_from(OrdreDecaissement)
        .where(
            OrdreDecaissement.requisition_id == req.id,
            OrdreDecaissement.organisation_id == tenant_id,
        )
    )
    seq_od = (count_res.scalar_one() or 0) + 1
    base_num = (req.numero_requisition or f"REQ-{req.id}").strip()
    numero_ordre = f"{base_num}-OD-{seq_od:05d}"
    # Une réunion imputée paie ses participants, pas le bénéficiaire de la
    # réquisition qui la finance.
    beneficiaire_ordre = (beneficiaire_impose or "").strip() or _beneficiaire_requisition(req, payload.beneficiaire)
    ordre = OrdreDecaissement(
        organisation_id=tenant_id,
        requisition_id=req.id,
        numero_ordre=numero_ordre,
        beneficiaire=beneficiaire_ordre,
        # Renseignée même hors plafond (celui-ci ne regarde que les ordres
        # directs) : la colonne est NOT NULL, et une clé absente ici serait un
        # trou dès qu'une règle voudra regrouper les ordres liés.
        beneficiaire_normalise=normaliser_cle_beneficiaire(beneficiaire_ordre),
        montant=payload.montant,
        devise=(req.devise or payload.devise or "USD").upper(),
        motif=payload.motif,
        service_id=req.service_id,
        lignes=lignes_json,
        mode_paiement=mode_ordre,
        canal=canal_ordre,
        compte_bancaire_id=compte_ordre,
        caisse_id=await _caisse_de_l_ordre(db, tenant_id, canal_ordre, payload.caisse_id),
        statut="AUTORISE",
        autorise_par=autorisant.id,
        autorise_le=_utcnow(),
        created_at=_utcnow(),
        updated_at=_utcnow(),
    )
    # Le bénéficiaire désigné à la réquisition vaut pour ses ordres ; un ordre
    # qui en nomme un autre l'identifie lui-même.
    if beneficiaires_service.saisie_presente(payload) and (payload.beneficiaire_type or payload.beneficiaire_email or payload.beneficiaire_telephone):
        beneficiaires_service.appliquer(
            ordre,
            await beneficiaires_service.identifier_payload(
                db, tenant_id, payload, nom=ordre.beneficiaire, created_by=user.id
            ),
        )
    elif beneficiaires_service.a_identification(req) and (ordre.beneficiaire or "").strip() == (req.beneficiaire or "").strip():
        beneficiaires_service.copier(req, ordre)
    db.add(ordre)
    await db.flush()  # garantit ordre.id pour le journal d'audit

    await log_action(
        db,
        user_id=user.id,
        action="ORDRE_DECAISSEMENT_AUTORISE",
        target_table="ordres_decaissement",
        target_id=str(ordre.id),
        new_value={
            "numero_ordre": numero_ordre,
            "requisition_id": str(req.id),
            "numero_requisition": req.numero_requisition,
            "beneficiaire": ordre.beneficiaire,
            "montant": float(ordre.montant or 0),
            "devise": ordre.devise,
        },
        ip_address=ip_address,
    )
    return ordre, req


@router.post("", response_model=OrdreDecaissementOut, status_code=status.HTTP_201_CREATED)
async def create_ordre_decaissement(
    payload: OrdreDecaissementCreate,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> Any:
    # --- Ordre de sortie directe (sans réquisition) : programmé par un
    # utilisateur habilité (can_direct_disbursement), payé par la caisse.
    if payload.requisition_id is None:
        if not await _user_has_permission(db, user, "can_direct_disbursement"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "Privilèges insuffisants : programmer une sortie directe requiert "
                    "can_direct_disbursement (administrateur ou utilisateur habilité)"
                ),
            )
        if payload.service_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="service_id requis pour un ordre direct d'urgence",
            )
        if not (payload.motif or "").strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="motif requis pour un ordre direct d'urgence",
            )
        arrete = await _controler_sortie_directe(db, tenant_id=tenant_id, payload=payload)

        numero_ordre = await generate_document_number(db, "OD", tenant_id, service_id=None)
        # Sortie directe : réglée par la caisse sauf mention contraire.
        mode_direct = normaliser_mode(payload.mode_paiement) or "cash"
        compte_direct = await resoudre_compte_bancaire(
            payload.compte_bancaire_id,
            mode_paiement=mode_direct,
            tenant_id=tenant_id,
            db=db,
        )
        canal_direct = canal_pour_mode(mode_direct)
        if canal_direct == CANAL_BANQUE and compte_direct is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="compte_bancaire_id requis pour un volet bancaire",
            )
        ordre = OrdreDecaissement(
            organisation_id=tenant_id,
            requisition_id=None,
            numero_ordre=numero_ordre,
            devise=payload.devise,
            service_id=payload.service_id,
            **arrete,
            lignes=payload.lignes,
            project_activity_id=await resoudre_projet_activite(db, payload.project_activity_id, tenant_id),
            mode_paiement=mode_direct,
            canal=canal_direct,
            compte_bancaire_id=compte_direct,
            caisse_id=await _caisse_de_l_ordre(db, tenant_id, canal_direct, payload.caisse_id),
            statut="AUTORISE",
            autorise_par=user.id,
            autorise_le=_utcnow(),
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        _appliquer_a_valoir(ordre, payload)
        # Sortie directe : c'est ici que le bénéficiaire est désigné.
        beneficiaires_service.appliquer(
            ordre,
            await beneficiaires_service.identifier_payload(
                db, tenant_id, payload, nom=ordre.beneficiaire, created_by=user.id
            ),
        )
        db.add(ordre)
        await db.flush()

        await log_action(
            db,
            user_id=user.id,
            action="ORDRE_SORTIE_DIRECTE_AUTORISE",
            target_table="ordres_decaissement",
            target_id=str(ordre.id),
            new_value={
                "numero_ordre": numero_ordre,
                "beneficiaire": ordre.beneficiaire,
                "montant": float(ordre.montant or 0),
                "devise": ordre.devise,
                "motif": ordre.motif,
                "type_sortie": ordre.type_sortie,
                # Ce qu'un contrôleur cherchera : d'où sort le total.
                "reunion": ordre.reunion_intitule,
                "reunion_date": ordre.reunion_date.isoformat() if ordre.reunion_date else None,
                "participants": ordre.participants,
                "montant_par_personne": float(ordre.montant_par_personne or 0) or None,
                "a_valoir": ordre.a_valoir,
                "instance_beneficiaire": ordre.instance_beneficiaire,
            },
            ip_address=get_request_ip(request),
        )
        await db.commit()
        await db.refresh(ordre)
        return _ordre_out(ordre, users_map={user.id: user})

    # --- Ordre lié à une réquisition à décaissement progressif.
    ordre, req = await creer_tranche_progressive(
        db,
        payload=payload,
        user=user,
        tenant_id=tenant_id,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(ordre)
    return _ordre_out(ordre, requisition=req, users_map={user.id: user})


@router.get("/postes-depense", response_model=BudgetPostesResponse)
async def list_postes_depense(
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPostesResponse:
    """Postes de dépense actifs, pour imputer une sortie directe.

    `/budget/postes` exige le module Budget : sans lui, un rôle habilité à
    programmer une sortie directe ne pouvait choisir aucun poste. Lecture
    seule, sous la garde du routeur des ordres.
    """
    return await list_budget_postes(
        annee=None, type="DEPENSE", active=True, service_id=None,
        date_debut=None, date_fin=None, user=user, tenant_id=tenant_id, db=db,
    )


@router.get("", response_model=OrdreDecaissementListResponse)
async def list_ordres_decaissement(
    requisition_id: str | None = Query(default=None),
    sans_requisition: bool | None = Query(default=None),
    statut: str | None = Query(default=None),
    date_debut: date | None = Query(default=None),
    date_fin: date | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> Any:
    query = select(OrdreDecaissement).where(OrdreDecaissement.organisation_id == tenant_id)
    req: Requisition | None = None
    if requisition_id:
        try:
            req_uid = uuid.UUID(requisition_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid requisition_id UUID")
        query = query.where(OrdreDecaissement.requisition_id == req_uid)
        req_res = await db.execute(
            select(Requisition).where(Requisition.id == req_uid, Requisition.organisation_id == tenant_id)
        )
        req = req_res.scalar_one_or_none()
    if sans_requisition:
        query = query.where(OrdreDecaissement.requisition_id.is_(None))
    # Un constat de frais bancaires débite un compte : qui ne voit que la caisse
    # ne le voit pas, ni dans la liste ni dans le compte qu'elle annonce.
    if not await _user_has_permission(db, user, "sorties_fonds_banque"):
        query = query.where(OrdreDecaissement.type_sortie != "FRAIS_BANCAIRES")
    if statut:
        query = query.where(OrdreDecaissement.statut == statut.upper())
    # Période sur la date de création (« Programmé le »), bornes incluses.
    debut, fin = bornes_periode(date_debut, date_fin)
    if debut:
        query = query.where(OrdreDecaissement.created_at >= debut)
    if fin:
        query = query.where(OrdreDecaissement.created_at <= fin)

    total = (
        await db.execute(select(func.count()).select_from(query.subquery()))
    ).scalar_one()
    res = await db.execute(query.order_by(OrdreDecaissement.created_at.desc()).limit(limit).offset(offset))
    ordres = list(res.scalars().all())

    # Enrichissements : utilisateurs, réquisitions, références de sortie
    user_ids = {u for o in ordres for u in (o.autorise_par, o.paye_par) if u}
    users_map: dict[uuid.UUID, User] = {}
    if user_ids:
        u_res = await db.execute(select(User).where(User.id.in_(user_ids)))
        users_map = {u.id: u for u in u_res.scalars().all()}

    req_map: dict[uuid.UUID, Requisition] = {req.id: req} if req else {}
    missing_req_ids = {o.requisition_id for o in ordres if o.requisition_id} - set(req_map)
    if missing_req_ids:
        r_res = await db.execute(select(Requisition).where(Requisition.id.in_(missing_req_ids)))
        req_map.update({r.id: r for r in r_res.scalars().all()})

    sortie_ids = {o.sortie_fonds_id for o in ordres if o.sortie_fonds_id}
    sortie_ref_map: dict[uuid.UUID, str | None] = {}
    if sortie_ids:
        s_res = await db.execute(
            select(SortieFonds.id, SortieFonds.reference_numero).where(SortieFonds.id.in_(sortie_ids))
        )
        sortie_ref_map = {row[0]: row[1] for row in s_res.all()}

    items = [
        _ordre_out(
            o,
            requisition=req_map.get(o.requisition_id) if o.requisition_id else None,
            users_map=users_map,
            sortie_ref=sortie_ref_map.get(o.sortie_fonds_id) if o.sortie_fonds_id else None,
        )
        for o in ordres
    ]

    montant_total_requisition = None
    total_paye = Decimal("0")
    total_autorise = Decimal("0")
    reliquat = None
    if req is not None:
        montant_total_requisition = Decimal(req.montant_total or 0)
        total_paye, total_autorise = await _montants_engages(db, req.id)
        reliquat = montant_total_requisition - total_paye - total_autorise

    return {
        "items": items,
        "total": total,
        "montant_total_requisition": montant_total_requisition,
        "total_paye": total_paye,
        "total_autorise_non_paye": total_autorise,
        "reliquat": reliquat,
    }


@router.put("/{ordre_id}", response_model=OrdreDecaissementOut)
async def update_ordre_decaissement(
    ordre_id: str,
    payload: OrdreDecaissementCreate,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """Corrige un ordre de sortie directe tant que la caisse ne l'a pas payé.

    Un bon en attente de caisse n'a encore rien déplacé : ni trésorerie, ni
    budget. Le corriger vaut mieux que l'annuler et le ressaisir, qui laissait
    deux pièces au journal pour une seule dépense.

    Ce que la correction ne relâche pas : elle rejoue TOUS les contrôles de la
    création — habilitation, service et motif exigés, plafond des 100 USD,
    cumul anti-fractionnement sur 24 h avec le nom retenu. Un ordre de 90 USD
    ne devient donc pas 500 par ce chemin, et le renommer ne fait pas échapper
    au cumul : le contrôle est simplement rejoué sur les nouvelles valeurs, en
    excluant l'ordre lui-même du cumul antérieur.

    Hors de portée : un ordre déjà payé ou annulé (la pièce a produit ses
    effets), et une tranche de réquisition à décaissement progressif, dont le
    plafond et la séparation des pouvoirs relèvent de la réquisition.
    """
    try:
        oid = uuid.UUID(ordre_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid ordre_id UUID")

    res = await db.execute(
        select(OrdreDecaissement)
        .where(OrdreDecaissement.id == oid, OrdreDecaissement.organisation_id == tenant_id)
        .with_for_update()
    )
    ordre = res.scalar_one_or_none()
    if ordre is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ordre de décaissement introuvable")

    statut = (ordre.statut or "").upper()
    if statut != "AUTORISE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cet ordre a déjà été payé par la caisse."
                if statut == "PAYE"
                else "Cet ordre est annulé : il ne se corrige plus."
            ),
        )
    if ordre.requisition_id is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Cet ordre est une tranche de réquisition : son montant tient au plafond "
                "de la réquisition. Annulez la tranche et autorisez-en une autre."
            ),
        )
    if not await _user_has_permission(db, user, "can_direct_disbursement"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                "Privilèges insuffisants : corriger une sortie directe requiert "
                "can_direct_disbursement (administrateur ou utilisateur habilité)"
            ),
        )
    if payload.requisition_id is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Un ordre direct ne se rattache pas à une réquisition par correction",
        )
    if payload.service_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="service_id requis pour un ordre direct d'urgence",
        )
    if not (payload.motif or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="motif requis pour un ordre direct d'urgence",
        )

    # Mêmes contrôles qu'à la création, par le même code : deux copies de ces
    # règles finiraient par diverger, et c'est le chemin le plus faible qui
    # ferait loi.
    arrete = await _controler_sortie_directe(
        db, tenant_id=tenant_id, payload=payload, exclure_ordre_id=ordre.id
    )

    mode_direct = normaliser_mode(payload.mode_paiement) or "cash"
    compte_direct = await resoudre_compte_bancaire(
        payload.compte_bancaire_id,
        mode_paiement=mode_direct,
        tenant_id=tenant_id,
        db=db,
    )
    canal_direct = canal_pour_mode(mode_direct)
    if canal_direct == CANAL_BANQUE and compte_direct is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="compte_bancaire_id requis pour un volet bancaire",
        )

    avant = {
        "beneficiaire": ordre.beneficiaire,
        "montant": float(ordre.montant or 0),
        "devise": ordre.devise,
        "motif": ordre.motif,
        "service_id": ordre.service_id,
        "lignes": ordre.lignes,
        "project_activity_id": ordre.project_activity_id,
        "type_sortie": ordre.type_sortie,
        "participants": ordre.participants,
        "a_valoir": ordre.a_valoir,
        "instance_beneficiaire": ordre.instance_beneficiaire,
    }

    for champ, valeur in arrete.items():
        setattr(ordre, champ, valeur)
    ordre.devise = payload.devise
    ordre.service_id = payload.service_id
    ordre.lignes = payload.lignes
    # Un projet désactivé depuis la programmation reste accepté tel quel : la
    # correction ne doit pas forcer à le retirer.
    if payload.project_activity_id != ordre.project_activity_id:
        ordre.project_activity_id = await resoudre_projet_activite(db, payload.project_activity_id, tenant_id)
    ordre.mode_paiement = mode_direct
    ordre.canal = canal_direct
    ordre.compte_bancaire_id = compte_direct
    ordre.caisse_id = await _caisse_de_l_ordre(db, tenant_id, canal_direct, payload.caisse_id)
    _appliquer_a_valoir(ordre, payload)
    beneficiaires_service.appliquer(
        ordre,
        await beneficiaires_service.identifier_payload(
            db, tenant_id, payload, nom=ordre.beneficiaire, created_by=user.id
        ),
    )
    ordre.updated_at = _utcnow()
    # `autorise_par` ne bouge pas : l'autorisation reste celle qui a été donnée.
    # Qui a corrigé, et quoi, se lit au journal.

    await log_action(
        db,
        user_id=user.id,
        action="ORDRE_SORTIE_DIRECTE_CORRIGE",
        target_table="ordres_decaissement",
        target_id=str(ordre.id),
        old_value=avant,
        new_value={
            "numero_ordre": ordre.numero_ordre,
            "beneficiaire": ordre.beneficiaire,
            "montant": float(ordre.montant or 0),
            "devise": ordre.devise,
            "motif": ordre.motif,
            "service_id": ordre.service_id,
            "lignes": ordre.lignes,
            "project_activity_id": ordre.project_activity_id,
            "a_valoir": ordre.a_valoir,
            "instance_beneficiaire": ordre.instance_beneficiaire,
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(ordre)
    return _ordre_out(ordre, users_map={user.id: user})


@router.post("/{ordre_id}/annuler", response_model=OrdreDecaissementOut)
async def annuler_ordre_decaissement(
    ordre_id: str,
    payload: OrdreDecaissementCancel,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> Any:
    try:
        oid = uuid.UUID(ordre_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid ordre_id UUID")

    res = await db.execute(
        select(OrdreDecaissement)
        .where(OrdreDecaissement.id == oid, OrdreDecaissement.organisation_id == tenant_id)
        .with_for_update()
    )
    ordre = res.scalar_one_or_none()
    if ordre is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ordre de décaissement introuvable")
    if ordre.statut != "AUTORISE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seul un ordre au statut AUTORISE peut être annulé",
        )
    if not _is_admin(user) and ordre.autorise_par != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Seul l'auteur de l'autorisation (ou un admin) peut annuler cet ordre",
        )

    ordre.statut = "ANNULE"
    ordre.annule_par = user.id
    ordre.annule_le = _utcnow()
    ordre.motif_annulation = payload.motif_annulation
    ordre.updated_at = _utcnow()
    # Une réunion imputée par cette tranche redevient imputable.
    await liberer_imputation_de_l_ordre(db, ordre, payload.motif_annulation)

    await log_action(
        db,
        user_id=user.id,
        action="ORDRE_DECAISSEMENT_ANNULE",
        target_table="ordres_decaissement",
        target_id=str(ordre.id),
        new_value={
            "numero_ordre": ordre.numero_ordre,
            "motif_annulation": payload.motif_annulation,
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(ordre)

    req = None
    if ordre.requisition_id:
        req_res = await db.execute(select(Requisition).where(Requisition.id == ordre.requisition_id))
        req = req_res.scalar_one_or_none()
    return _ordre_out(ordre, requisition=req, users_map={user.id: user})
