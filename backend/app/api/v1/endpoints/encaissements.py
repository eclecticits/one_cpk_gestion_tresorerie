from __future__ import annotations

import uuid
import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import logging
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, status, Request, UploadFile
from sqlalchemy import String, and_, case, cast, func, literal, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from pydantic import BaseModel, Field

from app.api.deps import get_current_user, get_current_tenant_id, has_permission
from app.services.espace_tresorerie import exiger_meme_espace
from app.services.creances import agregats_creance, est_exigible, montant_du
from app.core.auth_user import AuthUser, cached_permission_codes
from app.core.config import settings as app_settings
from app.core.horodatage import resoudre_date_operation
from app.db.session import get_db
from app.domain.notes_debit import CATEGORIES, normaliser_categorie
from app.models.budget import BudgetPoste
from app.models.client import Client
from app.models.cloture_caisse import ClotureCaisse
from app.models.encaissement import Encaissement, EncaissementArticle
from app.models.encaissement_piece_jointe import EncaissementPieceJointe
from app.models.fonds_tiers_operation import FondsTiersOperation
from app.models.organisation import Organisation
from app.models.print_settings import PrintSettings
from app.models.expert_comptable import ExpertComptable
from app.models.compte_bancaire import CompteBancaire
from app.models.caisse_centrale import CaisseCentrale
from app.models.banque import Banque
from app.models.payment_history import PaymentHistory
from app.models.user import User
from app.models.service import Service
from app.models.service_rubrique import ServiceRubrique
from app.models.projet_activite import ProjetActivite
from app.services.projets_activites import resoudre_projet_activite
from app.models.rbac import Permission, role_permissions
from app.modules.comptabilite.models import ComptaEcriture
from app.modules.comptabilite.services.creances_service import synchroniser_creance_note
from app.modules.comptabilite.services.generation_service import annuler_ecriture_operation
from app.modules.comptabilite.services.integration_mode import is_accounting_automatic  # compatibility for existing tests
from app.schemas.client import TYPES_CLIENT, TYPES_CLIENT_AVEC_SEXE, TYPES_CLIENT_EXPERT
from app.schemas.payment import AffecterBudgetPayload, EncaissementCancelPayload, EncaissementCreate, EncaissementResponse, EncaissementsListResponse, ProformaConversion
from app.services.document_sequences import generate_document_number
from app.services.caisses import charger_caisse, mouvementer, solde as solde_caisse
from app.services.entrees_caisse import list_entrees_internes_banque, list_entrees_internes_caisse
from app.services.encaissement_flux import (
    condition_caisse_note,
    condition_canal_note,
    condition_compte_note,
    condition_versement_ici,
    normaliser_canal,
)
from app.services.report_cache import invalidate_report_summary_cache
from app.services.recherche_documents import condition_numero
from app.services.recherche_nom import compact_sql, mots_recherches
from app.services.service_access import get_user_service_ids, has_module_menu_access
from app.utils.upload_validation import (
    content_length_exceeds,
    matches_declared_type,
    read_upload_limited,
)
from app.services.client_receipt_email import (
    MODE_PAIEMENT_LABELS,
    salutation_lignes,
    schedule_client_payment_email,
)
from app.services.encaissement_payments import (
    cancel_encaissement_payment,
    facteur_devise,
    record_encaissement_payment,
)
from app.services.encaissement_ventilation import payes_par_article
from app.services.report_creances import (
    annuler_reports_encaissement,
    arrieres_des_notes,
    reports_actifs,
    verifier_postes_ouverts,
)
from app.services.encaissement_tarifs import appliquer_tarifs
from app.services.fonds_tiers import (
    assert_fonds_tiers_origin_can_be_cancelled,
    create_fonds_tiers_operation,
    resolve_fonds_tiers_display_name,
    resolve_fonds_tiers_display_names,
)
from app.services.mouvements_budgetaires import (
    cancel_budget_imputations,
    hors_budget_initial_status,
    impact_for_nature,
    normalize_nature,
    sum_active_by_encaissement,
)
from app.services.recettes_a_identifier import (
    condition_hors_recettes_soldees,
    destinations_identification,
    engagements_recettes,
    est_recette_a_identifier,
)
from app.services.regularisations_budgetaires import affecter_encaissement_hors_budget
from app.services.reimputation_encaissement import (
    apercu_reimputation_encaissement,
    reimputer_encaissement,
)

# Encadrement des relances de solde : au-delà du plafond, le recouvrement
# doit passer par un autre canal (appel, courrier) plutôt que des emails sans fin.
MAX_RELANCES_PAR_RECU = 3
RELANCE_DELAI_MIN_JOURS = 7
from app.services.notifications import (
    PAYMENT_PROFORMA_CONVERTED,
    PAYMENT_RECEIVED,
    PAYMENT_REMINDER,
    build_settings as build_whatsapp_settings,
    notify_whatsapp,
    resolve_client_recipient,
)
from app.services.system_settings_service import get_system_settings
from app.services.audit_service import get_request_ip, log_action

router = APIRouter(dependencies=[Depends(has_permission("menu_encaissements"))])
logger = logging.getLogger("onec_cpk_api.encaissements")


def _tranche_anciennete(jours: int) -> str:
    """La tranche d'âge d'une créance, telle qu'on la relance.

    Des bornes plutôt qu'un nombre de jours brut : c'est par tranche qu'on
    décide quoi faire — relancer, appeler, engager un recouvrement —, et une
    créance de 61 jours n'appelle pas un autre geste qu'une de 67.
    """
    if jours < 30:
        return "moins_30"
    if jours < 60:
        return "30_60"
    if jours < 90:
        return "60_90"
    return "plus_90"


async def _services_de_l_utilisateur(db: AsyncSession, user: User) -> list[int] | None:
    """Les services auxquels cet utilisateur est borné pour lire les encaissements.

    Trois issues, et elles ne se confondent pas :

      - `None` : rien à borner, il a l'accès au module et voit l'organisation ;
      - une liste d'identifiants : il ne voit que ces services ;
      - une liste vide : il n'est rattaché à aucun service et ne doit rien voir.
        L'appelant s'arrête là — ne poser aucun filtre lui montrerait tout.

    Cette part est la seule que tous les écrans partagent. Le reste diffère à
    dessein : la liste expose les opérations annulées et supprimées par
    paramètres, sous contrôle de droit, là où une suggestion ne les montre
    jamais.
    """
    if await has_module_menu_access(db, user, "menu_encaissements"):
        return None
    return await get_user_service_ids(db, user)


async def _portee_encaissements(
    db: AsyncSession, user: User, tenant_id: int
) -> list | None:
    """Les encaissements que cet utilisateur a le droit de voir.

    Trois règles qui doivent rester solidaires : l'organisation, les services
    auxquels il est rattaché s'il n'a pas l'accès au module, et les opérations
    annulées s'il a le droit de les lire. Les recopier écran par écran, c'est
    accepter qu'un jour l'un d'eux en oublie une — et une créance vue depuis un
    autre service, c'est une fuite, pas un détail d'affichage.

    Renvoie `None` quand l'utilisateur n'a accès à aucun service : il n'y a
    alors rien à montrer, et ce n'est pas la même chose qu'une liste vide de
    conditions, qui montrerait tout.
    """
    portee = [Encaissement.organisation_id == tenant_id, Encaissement.is_deleted.is_(False)]
    service_ids = await _services_de_l_utilisateur(db, user)
    if service_ids is not None:
        if not service_ids:
            return None
        portee.append(Encaissement.service_id.in_(service_ids))
    if not await _user_has_permission(db, user, "view_cancelled_financial_operations"):
        portee.append(Encaissement.statut_operation != "ANNULEE")
    return portee


TYPE_CLIENTS = set(TYPES_CLIENT)
STATUT_PAIEMENT = {"non_paye", "partiel", "complet", "avance"}
MODE_PAIEMENT = {"cash", "mobile_money", "virement", "card", "cheque"}
CANAL_PAIEMENT = {"CAISSE", "BANQUE"}
OPERATION_STATUS = {"ACTIVE", "ANNULEE"}
PIECE_MAX_SIZE = 3 * 1024 * 1024
# Marge pour l'enveloppe multipart (frontières, en-têtes de parties) lors du
# refus anticipé basé sur Content-Length.
PIECE_MAX_SIZE_WITH_OVERHEAD = PIECE_MAX_SIZE + 64 * 1024
PIECE_ALLOWED_TYPES = {"application/pdf", "image/jpeg", "image/png", "image/jpg"}
PIECE_ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
PIECE_FORMAT_DETAIL = "Format non autorisé. Formats acceptés : PDF, JPG, JPEG, PNG."

#: `entity_type` porté par les lignes de `notification_logs` de ce module.
NOTIF_ENTITY_ENCAISSEMENT = "encaissement"

#: Libellés lisibles des modes de paiement, pour les gabarits WhatsApp.


def _fmt_montant(value: Any) -> str:
    """Montant lisible dans un message : « 1 234.50 ». Sans devise (variable à part)."""
    try:
        return f"{float(value or 0):,.2f}".replace(",", " ")
    except (TypeError, ValueError):
        return "0.00"


def _mode_paiement_label(mode: str | None) -> str:
    key = (mode or "").strip().lower()
    return MODE_PAIEMENT_LABELS.get(key, key.replace("_", " ").capitalize() if key else "")


async def _notify_paiement_whatsapp(
    db: AsyncSession,
    background_tasks: BackgroundTasks | None,
    *,
    encaissement: Encaissement,
    tenant_id: int,
    event_type: str,
    expert: ExpertComptable | None = None,
    montant_recu: Any = None,
    #: Moyen et destination du versement notifié. Vides = ceux de la note : un
    #: complément réglé autrement porte les siens, sinon l'accusé annoncerait au
    #: client un mode de paiement qu'il n'a pas utilisé.
    mode_paiement_recu: str | None = None,
    canal_recu: str | None = None,
    entity_type: str = NOTIF_ENTITY_ENCAISSEMENT,
    entity_id: str | None = None,
    nonce: str = "",
) -> None:
    """Notifie le client par WhatsApp, en écho de `schedule_client_payment_email`.

    À appeler **après** le `commit()` de l'opération de caisse. Ne lève jamais :
    tout est enfermé dans un `try`, et `notify_whatsapp` lui-même ne remonte
    aucune exception. Un canal fermé, un numéro absent ou une panne du
    fournisseur laissent une ligne dans `notification_logs` — jamais une erreur
    HTTP sur une opération d'argent déjà validée.

    `entity_id`/`nonce` : la dé-duplication porte sur (organisation, événement,
    entité, canal, destinataire). Un événement qui peut légitimement se répéter
    pour un même encaissement (complément, relance) doit donc apporter lui-même
    de quoi se distinguer, sinon le second envoi serait avalé en silence.
    """
    try:
        ns = await get_system_settings(db, tenant_id)
        if ns is None:
            return
        # Canal fermé pour ce tenant : on sort avant toute autre requête. C'est
        # le chemin le plus fréquent tant que WhatsApp n'est pas activé, et une
        # opération de caisse n'a pas à payer trois SELECT pour rien.
        if not build_whatsapp_settings(ns, "").accepts(event_type):
            return

        org_name = (
            await db.execute(select(Organisation.nom).where(Organisation.id == tenant_id).limit(1))
        ).scalar_one_or_none() or ""
        settings_obj = build_whatsapp_settings(ns, org_name)

        if expert is None and encaissement.expert_comptable_id:
            expert = (
                await db.execute(
                    select(ExpertComptable).where(
                        ExpertComptable.id == encaissement.expert_comptable_id
                    )
                )
            ).scalar_one_or_none()

        client = None
        if getattr(encaissement, "client_id", None):
            client = (
                await db.execute(select(Client).where(Client.id == encaissement.client_id))
            ).scalar_one_or_none()

        # L'expert-comptable prime, sinon le client : même règle que l'email.
        # Le client non-expert n'est plus ignoré, contrairement à l'ancien bloc.
        recipient = resolve_client_recipient(expert=expert, client=client)
        if recipient is None:
            logger.info(
                "WhatsApp : aucun numéro exploitable pour l'encaissement %s", encaissement.id
            )
            return

        total = _clean_money(encaissement.montant_total or 0)
        paye = _clean_money(encaissement.montant_paye or 0)
        reste = total - paye
        if reste < 0:
            reste = Decimal("0")

        date_operation = encaissement.date_paiement or encaissement.date_encaissement

        # `nom` est un repli : `queue_whatsapp` préfère le nom porté par le
        # destinataire, mais `resolve_client_recipient` ne sait pas lire
        # `nom_denomination` (propre à ExpertComptable) ni `client_nom`.
        nom_affiche = (
            (getattr(expert, "nom_denomination", "") or "")
            or (getattr(client, "nom", "") or "")
            or (encaissement.client_nom or "")
        )

        # Même formule d'appel que l'email : « Monsieur » / « Madame » selon le
        # sexe de la fiche, « Madame, Monsieur » pour une SEC ou une société.
        salutation = "\n".join(
            salutation_lignes(
                encaissement.type_client,
                nom_affiche,
                sexe=getattr(expert, "sexe", None) or getattr(client, "sexe", None),
                associe_gerant=getattr(expert, "associe_gerant", None),
            )
        )

        await notify_whatsapp(
            db,
            background_tasks,
            organisation_id=tenant_id,
            event_type=event_type,
            entity_type=entity_type,
            entity_id=entity_id or str(encaissement.id),
            recipients=[recipient],
            variables={
                "nom": str(nom_affiche).strip(),
                "salutation": salutation,
                "reference": encaissement.numero_recu or encaissement.numero_proforma or "",
                "date": date_operation.strftime("%d/%m/%Y") if date_operation else "",
                # `montant` = ce qui vient d'être encaissé ; à défaut, le
                # montant de la pièce (cas de la relance, où rien n'est reçu).
                "montant": _fmt_montant(total if montant_recu is None else montant_recu),
                "devise": encaissement.devise_perception or "USD",
                "motif": encaissement.libelle or "",
                # `total` = montant total de la pièce (cf. TEMPLATE_VARIABLES).
                "total": _fmt_montant(total),
                "reste_a_payer": _fmt_montant(reste),
                "mode_paiement": _mode_paiement_label(mode_paiement_recu or encaissement.mode_paiement),
                "canal": _mode_paiement_label(mode_paiement_recu or encaissement.mode_paiement)
                or ("Caisse" if (canal_recu or encaissement.canal or "") == "CAISSE" else "Banque"),
            },
            settings=settings_obj,
            nonce=nonce,
        )
    except Exception:
        # Ceinture et bretelles : `notify_whatsapp` avale déjà tout, mais la
        # résolution du destinataire ci-dessus interroge la base.
        logger.exception(
            "Échec de préparation de la notification WhatsApp (encaissement %s, %s)",
            getattr(encaissement, "id", None),
            event_type,
        )


async def _encaissement_financial_impact(
    db: AsyncSession,
    *,
    encaissement: Encaissement,
    tenant_id: int,
) -> dict[str, Any]:
    montant_paye = _clean_money(encaissement.montant_paye or 0)

    payment_total_res = await db.execute(
        select(func.coalesce(func.sum(PaymentHistory.montant), 0)).where(
            PaymentHistory.organisation_id == tenant_id,
            PaymentHistory.encaissement_id == encaissement.id,
        )
    )
    payment_history_total = _clean_money(payment_total_res.scalar_one() or 0)

    accounting_res = await db.execute(
        select(func.count()).select_from(ComptaEcriture).where(
            ComptaEcriture.organisation_id == tenant_id,
            ComptaEcriture.module_origine == "encaissements",
            ComptaEcriture.type_origine == "encaissement",
            ComptaEcriture.objet_origine_id == str(encaissement.id),
        )
    )
    accounting_entries = int(accounting_res.scalar_one() or 0)

    treasury_movement_recorded = montant_paye > 0 and not encaissement.est_proforma
    budget_execution_recorded = (
        encaissement.budget_poste_id is not None
        and not encaissement.est_proforma
        and (montant_paye > 0 or payment_history_total > 0)
    )

    return {
        "has_impact": any(
            [
                montant_paye > 0,
                payment_history_total > 0,
                accounting_entries > 0,
                treasury_movement_recorded,
                budget_execution_recorded,
            ]
        ),
        "montant_paye": str(montant_paye),
        "payment_history_total": str(payment_history_total),
        "accounting_entries": accounting_entries,
        "treasury_movement_recorded": treasury_movement_recorded,
        "budget_execution_recorded": budget_execution_recorded,
    }


async def _adjust_encaissement_budget_impact(
    db: AsyncSession,
    *,
    encaissement: Encaissement,
    tenant_id: int,
    direction: int,
) -> None:
    if (
        encaissement.budget_poste_id is None
        or encaissement.est_proforma
        or (encaissement.statut_operation or "ACTIVE").upper() != "ACTIVE"
    ):
        return
    if await reports_actifs(db, organisation_id=tenant_id, encaissement_id=encaissement.id):
        raise HTTPException(
            status_code=400,
            detail="Cette note a été reportée en arriérés à la clôture : annulez-la plutôt que de la supprimer.",
        )
    montant = _clean_money(encaissement.montant_paye or 0)
    if montant <= 0:
        return
    await verifier_postes_ouverts(
        db,
        organisation_id=tenant_id,
        poste_ids={encaissement.budget_poste_id},
        message="L'exercice {annee} est clôturé (poste {poste}) : cette note ne peut plus être supprimée ni restaurée.",
    )
    res = await db.execute(
        select(BudgetPoste)
        .where(
            BudgetPoste.id == encaissement.budget_poste_id,
            BudgetPoste.organisation_id == tenant_id,
        )
        .with_for_update()
    )
    poste = res.scalar_one_or_none()
    if poste is None:
        return
    current = _clean_money(poste.montant_paye or 0)
    next_value = current + (montant * direction)
    poste.montant_paye = max(Decimal("0.00"), _clean_money(next_value))
PIECE_TOO_LARGE_DETAIL = "Fichier trop volumineux (maximum 3 Mo)."
DEFAULT_UPLOAD_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "uploads")
)
# Même racine que secure_uploads.py : les pièces sont servies via
# /api/v1/secure-uploads/ (contrôle de tenant), pas par le montage statique.
PIECE_UPLOAD_ROOT = os.path.abspath(app_settings.upload_dir) if app_settings.upload_dir else DEFAULT_UPLOAD_ROOT


def _user_info(user: User | None) -> dict[str, Any] | None:
    if user is None:
        return None
    return {
        "id": str(user.id),
        "prenom": getattr(user, "prenom", None),
        "nom": getattr(user, "nom", None),
        "email": getattr(user, "email", None),
    }


def _clean_money(value: Decimal | str | int | float | None) -> Decimal:
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _parse_datetime(value: str | None, end_of_day: bool = False) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    if end_of_day and len(value) <= 10:
        dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    return dt


def _normalize_text(value: str | None) -> str:
    return " ".join((value or "").strip().lower().split())


def _cle_fonds_tiers(
    tiers_organisation_id: int | None,
    tiers_nom_libre: str | None,
    payeur_origine: str | None,
    reference: str | None,
) -> str:
    """Ce qui distingue deux fonds de tiers par ailleurs identiques.

    Un fonds de tiers part sans client : sans cette clé, deux versements du
    même montant le même jour pour des payeurs différents passaient pour un
    doublon.
    """
    return "|".join(
        [
            str(tiers_organisation_id or ""),
            _normalize_text(tiers_nom_libre),
            _normalize_text(payeur_origine),
            _normalize_text(reference),
        ]
    )


def _cle_fonds_tiers_payload(payload: EncaissementCreate) -> str | None:
    ft = payload.fonds_tiers
    if ft is None:
        return None
    return _cle_fonds_tiers(ft.tiers_organisation_id, ft.tiers_nom_libre, ft.payeur_origine, ft.reference)


def _build_duplicate_identity(
    tenant_id: int,
    payload: EncaissementCreate,
    service_id: int | None,
    montant_total: Decimal,
    montant_paye: Decimal,
    date_encaissement: datetime,
) -> str:
    if payload.type_client in TYPES_CLIENT_EXPERT and payload.expert_comptable_id:
        client_key = f"expert:{payload.expert_comptable_id}"
    else:
        client_key = f"client:{_normalize_text(payload.client_nom)}"
    service_key = str(service_id) if service_id is not None else "null"
    return "|".join(
        [
            str(tenant_id),
            payload.type_client,
            client_key,
            service_key,
            str(payload.budget_poste_id or ""),
            _normalize_text(payload.libelle),
            str(payload.mode_paiement or ""),
            str(montant_total),
            str(montant_paye),
            date_encaissement.date().isoformat(),
            _cle_fonds_tiers_payload(payload) or "",
        ]
    )


async def _expert_du_client(db: AsyncSession, payload: EncaissementCreate) -> uuid.UUID:
    """Vérifie l'expert choisi et que le type de client lui correspond.

    Une SEC se saisit en « sec », un expert-comptable en « expert_comptable » :
    c'est la fiche de l'expert (type_ec) qui tranche, pour que les totaux par
    type de client ne mêlent pas les deux.
    """
    if not payload.expert_comptable_id:
        raise HTTPException(status_code=400, detail="expert_comptable_id requis")
    res = await db.execute(select(ExpertComptable).where(ExpertComptable.id == payload.expert_comptable_id))
    expert = res.scalar_one_or_none()
    if expert is None:
        raise HTTPException(status_code=404, detail="Expert-comptable non trouvé")
    est_sec = expert.type_ec == "SEC"
    if est_sec and payload.type_client != "sec":
        raise HTTPException(
            status_code=400,
            detail=f"{expert.nom_denomination} est une société d'expertise comptable : choisissez le type « SEC »",
        )
    if not est_sec and payload.type_client == "sec":
        raise HTTPException(
            status_code=400,
            detail=f"{expert.nom_denomination} n'est pas une société d'expertise comptable : choisissez le type « Expert-comptable »",
        )
    return expert.id


def _advisory_lock_key(identity: str) -> int:
    digest = hashlib.sha256(identity.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _find_duplicate_encaissement(
    db: AsyncSession,
    tenant_id: int,
    payload: EncaissementCreate,
    service_id: int | None,
    montant_total: Decimal,
    montant_paye: Decimal,
    date_encaissement: datetime,
) -> Encaissement | None:
    start_dt = date_encaissement.replace(hour=0, minute=0, second=0, microsecond=0)
    end_dt = date_encaissement.replace(hour=23, minute=59, second=59, microsecond=999999)
    query = (
        select(Encaissement)
        .where(
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
            Encaissement.est_proforma.is_(False),
            Encaissement.type_client == payload.type_client,
            Encaissement.budget_poste_id == payload.budget_poste_id,
            Encaissement.mode_paiement == payload.mode_paiement,
            Encaissement.libelle == payload.libelle.strip(),
            Encaissement.montant_total == montant_total,
            Encaissement.montant_paye == montant_paye,
            Encaissement.date_encaissement >= start_dt,
            Encaissement.date_encaissement <= end_dt,
        )
        .order_by(Encaissement.created_at.desc())
        .limit(10)
    )
    if service_id is None:
        query = query.where(Encaissement.service_id.is_(None))
    else:
        query = query.where(Encaissement.service_id == service_id)

    if payload.type_client in TYPES_CLIENT_EXPERT:
        query = query.where(Encaissement.expert_comptable_id == payload.expert_comptable_id)
    else:
        query = query.where(Encaissement.client_nom == payload.client_nom)

    existing = (await db.execute(query)).scalars().all()
    expected_client = _normalize_text(payload.client_nom)
    expected_libelle = _normalize_text(payload.libelle)
    expected_fonds_tiers = _cle_fonds_tiers_payload(payload)
    cles_fonds_tiers: dict[uuid.UUID, str] = {}
    if expected_fonds_tiers is not None and existing:
        operations = (
            await db.execute(
                select(FondsTiersOperation).where(
                    FondsTiersOperation.organisation_id == tenant_id,
                    FondsTiersOperation.encaissement_id.in_([enc.id for enc in existing]),
                )
            )
        ).scalars().all()
        cles_fonds_tiers = {
            op.encaissement_id: _cle_fonds_tiers(
                op.tiers_organisation_id, op.tiers_nom_libre, op.payeur_origine, op.reference
            )
            for op in operations
        }
    for enc in existing:
        if expected_fonds_tiers is not None and cles_fonds_tiers.get(enc.id) != expected_fonds_tiers:
            continue
        same_client = (
            payload.type_client in TYPES_CLIENT_EXPERT
            and enc.expert_comptable_id == payload.expert_comptable_id
        ) or (
            payload.type_client not in TYPES_CLIENT_EXPERT
            and _normalize_text(enc.client_nom) == expected_client
        )
        if same_client and _normalize_text(enc.libelle) == expected_libelle:
            return enc
    return None


async def _user_has_permission(db: AsyncSession, user: User | AuthUser, permission_code: str) -> bool:
    if (user.role or "").lower() in {"admin", "super_admin"}:
        return True
    resolved_permissions = cached_permission_codes(user)
    if resolved_permissions is not None:
        return permission_code in resolved_permissions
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


def _est_hors_budget(enc: Encaissement) -> bool:
    """Vrai pour un encaissement encaissé hors budget, donc encore à imputer."""
    return (getattr(enc, "nature_mouvement", None) or "BUDGETAIRE").upper() == "HORS_BUDGET_A_REGULARISER"


def _encaissement_to_response(
    enc: Encaissement,
    expert: ExpertComptable | None = None,
    *,
    creator: User | None = None,
    canceller: User | None = None,
    montant_affecte_budget: Decimal | None = None,
    fonds_tiers_display_name: str | None = None,
    fonds_tiers_type: str | None = None,
    payes_lignes: dict[uuid.UUID, Decimal] | None = None,
) -> dict[str, Any]:
    articles = enc.__dict__.get("articles") or []

    def paye_de(article: EncaissementArticle) -> Decimal:
        # Une seule ligne : tout le payé de la note y est, sans rien à lire.
        if payes_lignes is not None and article.id in payes_lignes:
            return payes_lignes[article.id]
        if len(articles) == 1:
            return min(_clean_money(enc.montant_paye or 0), _clean_money(article.montant or 0))
        return Decimal("0.00")

    return {
        "id": str(enc.id),
        "numero_recu": enc.numero_recu,
        "numero_note_externe": getattr(enc, "numero_note_externe", None),
        "numero_proforma": enc.numero_proforma,
        "est_proforma": enc.est_proforma,
        "source_proforma_id": str(enc.source_proforma_id) if enc.source_proforma_id else None,
        "type_client": enc.type_client,
        "expert_comptable_id": str(enc.expert_comptable_id) if enc.expert_comptable_id else None,
        "client_nom": enc.client_nom,
        "client_id": str(enc.client_id) if getattr(enc, "client_id", None) else None,
        "relance_count": getattr(enc, "relance_count", 0) or 0,
        "derniere_relance_le": getattr(enc, "derniere_relance_le", None),
        "libelle": enc.libelle,
        "description": enc.description,
        "exercice": getattr(enc, "exercice", None),
        "date_echeance": getattr(enc, "date_echeance", None),
        "reference_decision": getattr(enc, "reference_decision", None),
        "montant": enc.montant,
        "montant_total": enc.montant_total,
        "montant_paye": enc.montant_paye,
        "montant_percu": enc.montant_percu,
        "devise_perception": enc.devise_perception,
        "taux_change_applique": enc.taux_change_applique,
        "budget_poste_id": enc.budget_poste_id,
        "budget_poste_code": enc.budget_poste_code,
        "budget_poste_libelle": enc.budget_poste_libelle,
        "service_id": enc.service_id,
        "project_activity_id": getattr(enc, "project_activity_id", None),
        "project_activity_name": None,
        "statut_paiement": enc.statut_paiement,
        "nature_mouvement": getattr(enc, "nature_mouvement", None) or "BUDGETAIRE",
        "impact_budgetaire": getattr(enc, "impact_budgetaire", None),
        "hors_budget_status": getattr(enc, "hors_budget_status", None),
        "fonds_tiers_display_name": fonds_tiers_display_name,
        "fonds_tiers_type": fonds_tiers_type,
        # Part déjà imputée au budget par régularisation : c'est elle qui donne
        # le reste à affecter, une régularisation pouvant être partielle.
        "montant_affecte_budget": montant_affecte_budget if montant_affecte_budget is not None else Decimal("0"),
        "statut_operation": enc.statut_operation,
        "statut_comptabilisation": getattr(enc, "statut_comptabilisation", "NON_COMPTABILISEE"),
        "message_comptabilisation": getattr(enc, "message_comptabilisation", None),
        "motif_annulation": enc.motif_annulation,
        "annulee_le": enc.annulee_le,
        "annulee_par_id": str(enc.annulee_par_id) if enc.annulee_par_id else None,
        "annulation_ip": enc.annulation_ip,
        "ancien_statut_operation": enc.ancien_statut_operation,
        "reste_annule_montant": getattr(enc, "reste_annule_montant", None),
        "reste_annule_le": getattr(enc, "reste_annule_le", None),
        "reste_annule_motif": getattr(enc, "reste_annule_motif", None),
        "mode_paiement": enc.mode_paiement,
        "reference": enc.reference,
        "canal": enc.canal,
        "compte_bancaire_id": enc.compte_bancaire_id,
        "piece_jointe": enc.piece_jointe,
        "date_encaissement": enc.date_encaissement,
        "date_paiement": enc.date_paiement,
        "created_by": str(enc.created_by) if enc.created_by else None,
        "created_by_user": _user_info(creator),
        "annulee_par_user": _user_info(canceller),
        "created_at": enc.created_at,
        "is_deleted": bool(enc.is_deleted),
        "deleted_at": enc.deleted_at,
        "deleted_by": str(enc.deleted_by) if enc.deleted_by else None,
        "is_reconciled": enc.is_reconciled,
        "reconciled_at": enc.reconciled_at,
        "reconciled_by_id": str(enc.reconciled_by_id) if enc.reconciled_by_id else None,
        "bank_statement_ref": enc.bank_statement_ref,
        "articles": [
            {
                "id": str(article.id),
                "encaissement_id": str(article.encaissement_id),
                "libelle": article.libelle,
                "description": article.description,
                "observation": article.description,
                "categorie": getattr(article, "categorie", None),
                "exercice": getattr(article, "exercice", None),
                "reference_decision": getattr(article, "reference_decision", None),
                "quantite": article.quantite,
                "prix_unitaire": article.prix_unitaire,
                "montant": article.montant,
                "budget_poste_id": article.budget_poste_id,
                "sort_order": article.sort_order,
                "created_at": article.created_at,
                "montant_paye": paye_de(article),
            }
            for article in sorted(articles, key=lambda item: item.sort_order)
        ],
        "expert_comptable": None
        if expert is None
        else {
            "id": str(expert.id),
            "numero_ordre": expert.numero_ordre,
            "nom_denomination": expert.nom_denomination,
            "type_ec": expert.type_ec,
            "active": expert.active,
        },
    }


async def _fonds_tiers_display_by_encaissement(
    db: AsyncSession,
    *,
    tenant_id: int,
    encaissement_ids: list[uuid.UUID],
) -> dict[uuid.UUID, tuple[str, str]]:
    """Deux lectures au total, quel que soit le nombre d'encaissements : les
    opérations, puis les noms d'organisations en un lot."""
    if not encaissement_ids:
        return {}
    res = await db.execute(
        select(FondsTiersOperation).where(
            FondsTiersOperation.organisation_id == tenant_id,
            FondsTiersOperation.encaissement_id.in_(encaissement_ids),
        )
    )
    operations = res.scalars().all()
    resolved = await resolve_fonds_tiers_display_names(db, operations)
    return {op.encaissement_id: resolved[op.id] for op in operations}


def _est_fonds_de_tiers(mouvement: Any) -> bool:
    return (getattr(mouvement, "nature_mouvement", None) or "").upper() == "FONDS_DE_TIERS"


async def _encaissement_response(
    db: AsyncSession,
    enc: Encaissement,
    expert: ExpertComptable | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Réponse unitaire, nom du tiers compris.

    Les réponses unitaires et la liste alimentent le même cache côté client :
    si seule la liste portait le tiers, le nom apparaîtrait puis disparaîtrait
    au premier rafraîchissement du détail. La lecture supplémentaire n'a lieu
    que pour un fonds de tiers — les autres mouvements n'ont pas de tiers.
    """
    display_name: str | None = None
    tiers_type: str | None = None
    if _est_fonds_de_tiers(enc):
        noms = await _fonds_tiers_display_by_encaissement(
            db,
            tenant_id=enc.organisation_id,
            encaissement_ids=[enc.id],
        )
        display_name, tiers_type = noms.get(enc.id) or (None, None)
    kwargs.setdefault("payes_lignes", await _payes_lignes(db, [enc]))
    return _encaissement_to_response(
        enc,
        expert,
        fonds_tiers_display_name=display_name,
        fonds_tiers_type=tiers_type,
        **kwargs,
    )


async def _repartition_mixte(
    db: AsyncSession,
    encaissements: list[Encaissement],
    condition_ici,
) -> dict[uuid.UUID, tuple[list[dict[str, Any]], Decimal | None]]:
    """Notes mixtes parmi `encaissements` : leurs destinations, et la part de
    l'espace consulté (`condition_ici`, None sans filtre de lieu).

    Une note n'est mixte que si ses versements actifs sont entrés par plus d'un
    endroit (canal, caisse, compte). Les montants sont dans l'unité de la note
    (des dollars pour une note perçue en francs), comme son payé.
    """
    if not encaissements:
        return {}
    par_id = {enc.id: enc for enc in encaissements}
    ici = case((condition_ici, True), else_=False) if condition_ici is not None else literal(True)
    rows = (
        await db.execute(
            select(
                PaymentHistory.encaissement_id,
                func.upper(func.coalesce(PaymentHistory.canal, "CAISSE")),
                PaymentHistory.caisse_id,
                PaymentHistory.compte_bancaire_id,
                PaymentHistory.montant,
                ici,
            ).where(
                PaymentHistory.encaissement_id.in_(list(par_id)),
                PaymentHistory.statut == "ACTIF",
            )
        )
    ).all()
    destinations: dict[uuid.UUID, dict[tuple, Decimal]] = {}
    parts_ici: dict[uuid.UUID, Decimal] = {}
    for enc_id, canal, caisse_id, compte_id, montant, est_ici in rows:
        facteur = facteur_devise(par_id[enc_id])
        en_note = Decimal(str(montant or 0)) / facteur if facteur != 1 else Decimal(str(montant or 0))
        cle = (canal, caisse_id if canal == "CAISSE" else None, compte_id if canal != "CAISSE" else None)
        destinations.setdefault(enc_id, {})
        destinations[enc_id][cle] = destinations[enc_id].get(cle, Decimal("0")) + en_note
        if est_ici:
            parts_ici[enc_id] = parts_ici.get(enc_id, Decimal("0")) + en_note
    resultat: dict[uuid.UUID, tuple[list[dict[str, Any]], Decimal | None]] = {}
    for enc_id, par_dest in destinations.items():
        if len(par_dest) < 2:
            continue
        liste = [
            {"canal": canal, "caisse_id": caisse_id, "compte_bancaire_id": compte_id, "montant": _clean_money(m)}
            for (canal, caisse_id, compte_id), m in par_dest.items()
        ]
        part = _clean_money(parts_ici.get(enc_id, Decimal("0"))) if condition_ici is not None else None
        resultat[enc_id] = (liste, part)
    return resultat


async def _lieux_par_note(db: AsyncSession, encaissements: list[Encaissement]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Où chaque note est entrée : ses versements actifs font foi, l'en-tête à
    défaut (note pas encore payée) — la règle des filtres de canal."""
    if not encaissements:
        return {}
    rows = (
        await db.execute(
            select(
                PaymentHistory.encaissement_id,
                func.upper(func.coalesce(PaymentHistory.canal, "CAISSE")),
                PaymentHistory.caisse_id,
                PaymentHistory.compte_bancaire_id,
            )
            .where(
                PaymentHistory.encaissement_id.in_([enc.id for enc in encaissements]),
                PaymentHistory.statut == "ACTIF",
            )
            .distinct()
        )
    ).all()
    resultat: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for enc_id, canal, caisse_id, compte_id in rows:
        lieu = {
            "canal": canal,
            "caisse_id": caisse_id if canal == "CAISSE" else None,
            "compte_bancaire_id": compte_id if canal != "CAISSE" else None,
        }
        if lieu not in resultat.setdefault(enc_id, []):
            resultat[enc_id].append(lieu)
    for enc in encaissements:
        if enc.id not in resultat:
            canal = (enc.canal or "CAISSE").upper()
            resultat[enc.id] = [{
                "canal": canal,
                "caisse_id": enc.caisse_id if canal == "CAISSE" else None,
                "compte_bancaire_id": enc.compte_bancaire_id if canal != "CAISSE" else None,
            }]
    return resultat


async def _deja_recu_par_note(db: AsyncSession, note_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Versements actifs de chaque note, du plus ancien au plus récent, avec le
    nom de la caisse ou du compte qui les a reçus."""
    if not note_ids:
        return {}
    rows = (
        await db.execute(
            select(
                PaymentHistory.encaissement_id,
                func.upper(func.coalesce(PaymentHistory.canal, "CAISSE")),
                PaymentHistory.montant,
                PaymentHistory.devise,
                PaymentHistory.date_paiement,
                CaisseCentrale.nom,
                CompteBancaire.intitule,
                Banque.nom,
            )
            .outerjoin(CaisseCentrale, CaisseCentrale.id == PaymentHistory.caisse_id)
            .outerjoin(CompteBancaire, CompteBancaire.id == PaymentHistory.compte_bancaire_id)
            .outerjoin(Banque, Banque.id == CompteBancaire.banque_id)
            .where(PaymentHistory.encaissement_id.in_(note_ids), PaymentHistory.statut == "ACTIF")
            .order_by(PaymentHistory.date_paiement.asc())
        )
    ).all()
    resultat: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for enc_id, canal, montant, devise, date_paiement, nom_caisse, intitule, nom_banque in rows:
        # Le nom tel qu'on le lit : « Caisse principale », « Banque Equity BCDC ».
        if canal == "CAISSE":
            lieu = nom_caisse if nom_caisse and "caisse" in nom_caisse.lower() else f"Caisse {nom_caisse}" if nom_caisse else "Caisse"
        else:
            lieu = f"Banque {nom_banque}" if nom_banque else intitule or "Banque"
        resultat.setdefault(enc_id, []).append({
            "canal": canal,
            "lieu": lieu,
            "montant": float(montant or 0),
            "devise": (devise or "USD").upper(),
            "date": date_paiement.isoformat() if date_paiement else None,
        })
    return resultat


async def _payes_lignes(db: AsyncSession, encaissements: list[Encaissement]) -> dict[uuid.UUID, Decimal]:
    """Payé de chaque ligne, pour les notes à plusieurs lignes déjà chargées."""
    return await payes_par_article(
        db, [enc.id for enc in encaissements if len(enc.__dict__.get("articles") or []) >= 2]
    )


# Partagé avec les réquisitions et les sorties directes.
_resolve_project_activity = resoudre_projet_activite


def _normalize_article_payloads(payload: EncaissementCreate, montant_total: Decimal) -> list[dict[str, Any]]:
    articles = payload.articles or []
    normalized: list[dict[str, Any]] = []

    for idx, article in enumerate(articles):
        libelle = (article.libelle or "").strip()
        if not libelle:
            raise HTTPException(status_code=400, detail="libelle article requis")

        quantite = _clean_money(article.quantite or 1)
        prix_unitaire = _clean_money(article.prix_unitaire or 0)
        montant = _clean_money(article.montant if article.montant is not None else quantite * prix_unitaire)
        if quantite <= 0:
            raise HTTPException(status_code=400, detail="quantite article invalide")
        if prix_unitaire < 0 or montant < 0:
            raise HTTPException(status_code=400, detail="montant article invalide")

        categorie = normaliser_categorie(article.categorie) if article.categorie else None
        if article.categorie and categorie not in CATEGORIES:
            raise HTTPException(status_code=400, detail=f"catégorie d'article inconnue : {article.categorie}")

        normalized.append(
            {
                "libelle": libelle,
                "description": article.observation if article.observation is not None else article.description,
                "quantite": quantite,
                "prix_unitaire": prix_unitaire,
                "montant": montant,
                "budget_poste_id": article.budget_poste_id,
                "categorie": categorie,
                "exercice": article.exercice or payload.exercice,
                "reference_decision": article.reference_decision,
                "sort_order": idx,
                # Payé sur cette ligne à la création : la caisse a dit où va l'argent.
                "montant_paye": _clean_money(article.montant_paye) if article.montant_paye is not None else None,
            }
        )

    if not normalized:
        normalized.append(
            {
                "libelle": payload.libelle.strip(),
                "description": payload.description,
                "quantite": Decimal("1.00"),
                "prix_unitaire": montant_total,
                "montant": montant_total,
                "budget_poste_id": payload.budget_poste_id,
                "categorie": None,
                "exercice": payload.exercice,
                "reference_decision": payload.reference_decision,
                "sort_order": 0,
            }
        )

    articles_total = _clean_money(sum((item["montant"] for item in normalized), Decimal("0.00")))
    if articles_total != montant_total:
        raise HTTPException(status_code=400, detail="Le total des articles doit correspondre au montant total")

    return normalized


async def _valider_postes_articles(
    db: AsyncSession,
    *,
    tenant_id: int,
    service_id: int | None,
    articles: list[dict[str, Any]],
    impact_budgetaire: bool,
) -> None:
    """Les postes désignés par les articles subissent les contrôles du poste
    principal : recette, actif, du bon conseil, autorisé au service.

    Sans cela, la ligne d'un reçu pourrait créditer une dépense, un poste
    désactivé ou la recette d'un service auquel l'agent n'a pas accès — que le
    poste de l'encaissement, lui, refuse déjà.
    """
    postes_demandes = sorted({
        int(article["budget_poste_id"])
        for article in articles
        if article.get("budget_poste_id") is not None
    })
    if not postes_demandes:
        return
    if not impact_budgetaire:
        raise HTTPException(
            status_code=400,
            detail="Un mouvement sans impact budgétaire ne doit pas porter de poste budgétaire",
        )

    trouves = {
        poste.id: poste
        for poste in (
            await db.execute(
                select(BudgetPoste).where(
                    BudgetPoste.id.in_(postes_demandes),
                    BudgetPoste.organisation_id == tenant_id,
                    BudgetPoste.is_deleted.is_(False),
                )
            )
        ).scalars().all()
    }
    for poste_id in postes_demandes:
        poste = trouves.get(poste_id)
        if poste is None or (poste.type or "").upper() != "RECETTE":
            raise HTTPException(
                status_code=400, detail=f"Poste budgétaire d'article invalide (type RECETTE requis) : {poste_id}"
            )
        if poste.active is False:
            raise HTTPException(status_code=400, detail=f"Rubrique budgétaire inactive : {poste.code}")
    await verifier_postes_ouverts(
        db,
        organisation_id=tenant_id,
        poste_ids=set(postes_demandes),
        message=(
            "L'exercice {annee} est clôturé : le poste {poste} ne reçoit plus de nouvelle note. "
            "Choisissez un poste de l'exercice en cours."
        ),
    )

    if service_id is not None:
        autorises = {
            row[0]
            for row in (
                await db.execute(
                    select(ServiceRubrique.budget_poste_id).where(
                        ServiceRubrique.service_id == service_id,
                        ServiceRubrique.budget_poste_id.in_(postes_demandes),
                    )
                )
            ).all()
        }
        refuses = [trouves[pid].code for pid in postes_demandes if pid not in autorises]
        if refuses:
            raise HTTPException(
                status_code=403, detail=f"Rubrique non autorisée pour ce service : {', '.join(refuses)}"
            )


def _add_encaissement_articles(
    db: AsyncSession,
    encaissement: Encaissement,
    tenant_id: int,
    articles: list[dict[str, Any]],
) -> list[EncaissementArticle]:
    crees: list[EncaissementArticle] = []
    for article in articles:
        crees.append(
            EncaissementArticle(
                organisation_id=tenant_id,
                encaissement_id=encaissement.id,
                libelle=article["libelle"],
                description=article["description"],
                quantite=article["quantite"],
                prix_unitaire=article["prix_unitaire"],
                montant=article["montant"],
                categorie=article.get("categorie"),
                exercice=article.get("exercice"),
                reference_decision=article.get("reference_decision"),
                # Le poste de l'encaissement reste le repli : une ligne qui n'en
                # désigne pas s'impute là où l'encaissement s'impute.
                budget_poste_id=article.get("budget_poste_id") or encaissement.budget_poste_id,
                # Sous quelle version réglée la ligne est passée, et si son prix
                # s'en est écarté. Renseignés par `appliquer_tarifs` ; nuls pour
                # une ligne qu'aucun tarif ne reconnaissait.
                tarif_id=article.get("tarif_id"),
                tarif_force=bool(article.get("tarif_force")),
                sort_order=article["sort_order"],
            )
        )
        db.add(crees[-1])
    return crees


async def _resolve_service(service_id: int, db: AsyncSession) -> Service:
    res = await db.execute(select(Service).where(Service.id == service_id, Service.is_active.is_(True)))
    service = res.scalar_one_or_none()
    if service is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="service_id invalide")
    return service


def _parse_order(order: str | None):
    if not order:
        return Encaissement.date_encaissement.desc()
    parts = order.split(".")
    field = parts[0]
    direction = parts[1] if len(parts) > 1 else "asc"
    column_map = {
        "date_encaissement": Encaissement.date_encaissement,
        "created_at": Encaissement.created_at,
        "numero_recu": Encaissement.numero_recu,
        "montant_total": Encaissement.montant_total,
        "montant_paye": Encaissement.montant_paye,
    }
    col = column_map.get(field)
    if col is None:
        return Encaissement.date_encaissement.desc()
    return col.desc() if direction.lower() == "desc" else col.asc()


async def _generate_numero_recu(tenant_id: int, db: AsyncSession) -> str:
    return await generate_document_number(db, doc_type="ND", tenant_id=tenant_id, service_id=None)


@router.post("/generate-numero-recu")
async def generate_numero_recu(
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> str:
    return await _generate_numero_recu(tenant_id=tenant_id, db=db)


@router.get("/verify")
async def verify_encaissement(
    numero_recu: str = Query(..., description="Numéro de note de débit"),
    amount: float = Query(..., description="Montant attendu"),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    res = await db.execute(
        select(Encaissement).where(
            Encaissement.numero_recu == numero_recu,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
            Encaissement.est_proforma.is_(False),
        )
    )
    enc = res.scalar_one_or_none()
    if enc is None:
        return {"ok": False, "reason": "not_found", "numero_recu": numero_recu, "amount": amount}

    montant = float(enc.montant_total or 0)
    ok = abs(montant - float(amount)) <= 0.01
    return {
        "ok": ok,
        "numero_recu": enc.numero_recu,
        "amount": amount,
        "montant_total": montant,
        "statut_paiement": enc.statut_paiement,
        "date_encaissement": enc.date_encaissement,
        "client_nom": enc.client_nom,
    }


@router.get("/suggestions-numero")
async def suggerer_numeros_note_debit(
    q: str = Query(..., min_length=1, description="Numéro, même partiel ou mal ponctué"),
    limit: int = Query(default=8, ge=1, le=20),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Propose les notes dont le numéro ressemble à ce qui est tapé.

    Le champ « N° Note de débit » filtrait la liste à chaque caractère : l'écran
    se réorganisait sous les doigts, les totaux sautaient, la pagination
    repartait à 1. Cette route sert le même rôle que la recherche de client du
    formulaire — proposer, sans rien changer derrière. Le filtre ne s'applique
    qu'au numéro choisi.

    Elle rend peu de colonnes, et peu de lignes : de quoi reconnaître la bonne
    note (client, montant, date), pas de quoi remplir un écran.
    """
    # Même restriction que la liste : sans accès au menu, on ne voit que ses
    # services. Une suggestion est une lecture comme une autre — la contourner
    # laisserait deviner l'existence de notes hors de son périmètre.
    conditions = await _portee_encaissements(db, user, tenant_id)
    if conditions is None:
        return []

    condition_recherche = condition_numero(
        q,
        Encaissement.numero_recu,
        Encaissement.numero_note_externe,
        Encaissement.numero_proforma,
    )
    if condition_recherche is None:
        return []
    conditions.append(condition_recherche)

    res = await db.execute(
        select(Encaissement)
        .where(*conditions)
        .order_by(Encaissement.date_encaissement.desc())
        .limit(limit)
    )
    return [
        {
            "numero": enc.numero_recu or enc.numero_proforma or "",
            "numero_note_externe": enc.numero_note_externe,
            "est_proforma": bool(enc.est_proforma),
            "client_nom": enc.client_nom or "",
            "montant_total": str(enc.montant_total or 0),
            "devise": enc.devise_perception or "USD",
            "date_encaissement": enc.date_encaissement.isoformat() if enc.date_encaissement else None,
            "statut_paiement": enc.statut_paiement,
        }
        for enc in res.scalars().all()
        if (enc.numero_recu or enc.numero_proforma)
    ]


@router.get("/suggestions-client")
async def suggerer_payeurs(
    q: str = Query(..., min_length=2, description="Nom, dénomination ou numéro d'ordre"),
    limit: int = Query(default=8, ge=1, le=20),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    """Propose les payeurs qui ont RÉELLEMENT des encaissements ici.

    Même geste que les propositions de numéro : on tape, on choisit, et c'est le
    choix qui filtre — la liste derrière ne bouge pas pendant la frappe.

    Les propositions viennent des encaissements eux-mêmes, jamais du référentiel
    clients. Un client du référentiel peut n'avoir aucune opération, ou en avoir
    sous un nom orthographié autrement : le proposer mènerait à une liste vide,
    exactement le défaut qu'on cherche à supprimer. Ici, tout ce qui est proposé
    rend au moins une ligne — et le compte annoncé le dit d'avance.

    Le filtre cherche sur trois colonnes (nom saisi, dénomination de l'expert,
    numéro d'ordre) : les propositions couvrent le même terrain, sinon elles
    désigneraient autre chose que ce qu'elles déclenchent.

    Chaque proposition dit aussi ce que le payeur doit encore (`reste_du`,
    `nb_impayes`), et les débiteurs passent devant. C'est au moment où l'on
    saisit un encaissement que la dette d'un client sert à quelque chose : la
    découvrir dans un rapport le mois suivant, c'est l'avoir laissée repartir.

    `identite_sure` dit sur quoi le rapprochement repose. Un expert est
    identifié par son numéro d'ordre, unique : sa dette est complète. Un payeur
    saisi à la main n'est groupé que sur son nom, et deux orthographes font deux
    payeurs — le montant annoncé est alors un minimum, pas un total.
    """
    terme = q.strip()
    if not terme:
        return []
    motif = f"%{terme}%"
    reste, impayees = agregats_creance()

    portee = await _portee_encaissements(db, user, tenant_id)
    if portee is None:
        return []

    # Les payeurs saisis à la main, groupés sur le nom tel qu'il a été écrit.
    noms = (await db.execute(
        select(
            Encaissement.client_nom,
            func.count().label("nb"),
            func.max(Encaissement.date_encaissement).label("dernier"),
            reste.label("reste_du"),
            impayees.label("nb_impayes"),
        )
        .where(*portee, Encaissement.client_nom.isnot(None), Encaissement.client_nom.ilike(motif))
        .group_by(Encaissement.client_nom)
        .order_by(func.count().desc())
        .limit(limit)
    )).all()

    # Les experts comptables, atteignables par leur dénomination OU leur numéro
    # d'ordre — c'est ce dernier qu'on retient comme valeur de filtre : il est
    # unique, là où deux experts peuvent porter des dénominations proches.
    experts = (await db.execute(
        select(
            ExpertComptable.nom_denomination,
            ExpertComptable.numero_ordre,
            func.count(Encaissement.id).label("nb"),
            func.max(Encaissement.date_encaissement).label("dernier"),
            reste.label("reste_du"),
            impayees.label("nb_impayes"),
        )
        .join(ExpertComptable, Encaissement.expert_comptable_id == ExpertComptable.id)
        .where(
            *portee,
            or_(
                ExpertComptable.nom_denomination.ilike(motif),
                ExpertComptable.numero_ordre.ilike(motif),
            ),
        )
        .group_by(ExpertComptable.nom_denomination, ExpertComptable.numero_ordre)
        .order_by(func.count(Encaissement.id).desc())
        .limit(limit)
    )).all()

    propositions = [
        {
            "valeur": ligne.client_nom,
            "libelle": ligne.client_nom,
            "detail": None,
            "type": "client",
            "nb": int(ligne.nb or 0),
            "dernier": ligne.dernier.isoformat() if ligne.dernier else None,
            "reste_du": float(ligne.reste_du or 0),
            "nb_impayes": int(ligne.nb_impayes or 0),
            # Un payeur saisi à la main n'est rapproché que par son nom : deux
            # orthographes font deux payeurs, et la dette annoncée peut donc
            # être incomplète. L'écran doit pouvoir le dire.
            "identite_sure": False,
        }
        for ligne in noms
    ] + [
        {
            "valeur": ligne.numero_ordre or ligne.nom_denomination,
            "libelle": ligne.nom_denomination or ligne.numero_ordre or "",
            "detail": ligne.numero_ordre,
            "type": "expert",
            "nb": int(ligne.nb or 0),
            "dernier": ligne.dernier.isoformat() if ligne.dernier else None,
            "reste_du": float(ligne.reste_du or 0),
            "nb_impayes": int(ligne.nb_impayes or 0),
            # Le numéro d'ordre est unique : la dette d'un expert est complète.
            "identite_sure": True,
        }
        for ligne in experts
    ]
    # Un payeur qui doit de l'argent passe devant, quel que soit son nombre
    # d'opérations : c'est l'information qu'on ne veut pas rater au moment de
    # saisir un encaissement. À dette égale, le plus fréquent reste en tête.
    propositions.sort(key=lambda p: (p["nb_impayes"] > 0, p["reste_du"], p["nb"]), reverse=True)
    return [p for p in propositions if p["valeur"]][:limit]


@router.get("/debiteurs")
async def lister_debiteurs(
    q: str | None = Query(default=None, description="Nom, dénomination ou numéro d'ordre"),
    type_client: str | None = Query(default=None),
    anciennete_min: int = Query(default=0, ge=0, description="Âge minimum de la plus vieille note, en jours"),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Qui nous doit de l'argent, et depuis combien de temps.

    La dette existe note de débit par note de débit ; personne n'en fait jamais
    la somme par personne. Un client avec trois règlements partiels apparaît
    trois fois, et son ardoise réelle n'est affichée nulle part.

    Le regroupement suit l'identité la plus sûre disponible : l'expert par son
    identifiant — son numéro d'ordre est unique —, le client du référentiel par
    le sien, et à défaut le payeur par son nom normalisé (casse, espaces
    multiples). Ce dernier cas est signalé (`identite_sure: false`) : deux
    orthographes font deux débiteurs, et le montant annoncé est alors un
    minimum, pas un total. Taire cette nuance donnerait un chiffre auquel on ne
    peut pas se fier.

    L'ancienneté n'est pas un ornement : une liste de débiteurs sans âge est une
    liste sur laquelle on ne peut pas agir. Le tri va donc du plus ancien au
    plus récent, et non du plus gros montant au plus petit.
    """
    portee = await _portee_encaissements(db, user, tenant_id)
    if portee is None:
        return {"total_du": 0.0, "nb_debiteurs": 0, "debiteurs": []}

    conditions = [*portee, est_exigible()]
    if type_client:
        conditions.append(Encaissement.type_client == type_client)

    # Le nom normalisé : c'est le seul rattrapage possible pour un payeur saisi
    # à la main. Même normalisation que le reste du produit — casse repliée,
    # espaces multiples ramenés à un seul, bords coupés.
    nom_normalise = func.regexp_replace(
        func.lower(func.btrim(Encaissement.client_nom)), r"\s+", " ", "g"
    )
    famille = case(
        (Encaissement.expert_comptable_id.isnot(None), "expert"),
        (Encaissement.client_id.isnot(None), "client"),
        else_="libre",
    )
    cle = case(
        (Encaissement.expert_comptable_id.isnot(None), cast(Encaissement.expert_comptable_id, String)),
        (Encaissement.client_id.isnot(None), cast(Encaissement.client_id, String)),
        else_=nom_normalise,
    )

    if q and q.strip():
        motif = f"%{q.strip()}%"
        conditions.append(
            or_(
                Encaissement.client_nom.ilike(motif),
                Encaissement.expert_comptable_id.in_(
                    select(ExpertComptable.id).where(
                        or_(
                            ExpertComptable.nom_denomination.ilike(motif),
                            ExpertComptable.numero_ordre.ilike(motif),
                        )
                    )
                ),
                Encaissement.client_id.in_(
                    select(Client.id).where(Client.nom.ilike(motif))
                ),
            )
        )

    groupe = (
        select(
            famille.label("famille"),
            cle.label("cle"),
            func.sum(montant_du()).label("reste_du"),
            func.count(Encaissement.id).label("nb_notes"),
            func.min(Encaissement.date_encaissement).label("plus_ancienne_le"),
            func.max(Encaissement.client_nom).label("nom_libre"),
            func.coalesce(func.sum(Encaissement.relance_count), 0).label("relances"),
            func.max(Encaissement.derniere_relance_le).label("derniere_relance_le"),
            func.max(Encaissement.type_client).label("type_client"),
        )
        .where(*conditions)
        .group_by(famille, cle)
    ).subquery()

    if anciennete_min > 0:
        seuil = datetime.now(timezone.utc) - timedelta(days=anciennete_min)
        filtre_age = [groupe.c.plus_ancienne_le <= seuil]
    else:
        filtre_age = []

    # Le total porte sur l'ensemble filtré, pas sur la page : c'est le chiffre
    # que cherche le trésorier, et une somme de page ne veut rien dire.
    totaux = (await db.execute(
        select(
            func.coalesce(func.sum(groupe.c.reste_du), 0),
            func.count(),
        ).select_from(groupe).where(*filtre_age)
    )).one()

    lignes = (await db.execute(
        select(groupe)
        .where(*filtre_age)
        .order_by(groupe.c.plus_ancienne_le.asc())
        .limit(limit)
        .offset(offset)
    )).all()

    # Les libellés vivent dans les référentiels : une requête par famille plutôt
    # qu'une jointure sur l'agrégat, qui obligerait à grouper aussi sur le nom.
    ids_experts = [uuid.UUID(l.cle) for l in lignes if l.famille == "expert"]
    ids_clients = [uuid.UUID(l.cle) for l in lignes if l.famille == "client"]
    experts = {
        str(e.id): e
        for e in (await db.execute(
            select(ExpertComptable).where(ExpertComptable.id.in_(ids_experts))
        )).scalars().all()
    } if ids_experts else {}
    clients = {
        str(c.id): c
        for c in (await db.execute(
            select(Client).where(Client.id.in_(ids_clients))
        )).scalars().all()
    } if ids_clients else {}

    maintenant = datetime.now(timezone.utc)
    debiteurs = []
    for ligne in lignes:
        expert = experts.get(ligne.cle)
        client = clients.get(ligne.cle)
        jours = (maintenant - ligne.plus_ancienne_le).days if ligne.plus_ancienne_le else 0
        debiteurs.append({
            "cle": ligne.cle,
            "famille": ligne.famille,
            "libelle": (
                (expert.nom_denomination if expert else None)
                or (client.nom if client else None)
                or ligne.nom_libre
                or "Payeur inconnu"
            ),
            "detail": expert.numero_ordre if expert else None,
            "type_client": ligne.type_client,
            "reste_du": float(ligne.reste_du or 0),
            "nb_notes": int(ligne.nb_notes or 0),
            "plus_ancienne_le": ligne.plus_ancienne_le.isoformat() if ligne.plus_ancienne_le else None,
            "jours": jours,
            "tranche": _tranche_anciennete(jours),
            "relances": int(ligne.relances or 0),
            "derniere_relance_le": (
                ligne.derniere_relance_le.isoformat() if ligne.derniere_relance_le else None
            ),
            "identite_sure": ligne.famille != "libre",
        })

    return {
        "total_du": float(totaux[0] or 0),
        "nb_debiteurs": int(totaux[1] or 0),
        "debiteurs": debiteurs,
    }


@router.get("/notes-impayees")
async def lister_notes_impayees(
    client_id: str | None = Query(default=None),
    expert_comptable_id: str | None = Query(default=None),
    nom: str | None = Query(
        default=None, description="Nom du payeur, pour les notes saisies au nom libre"
    ),
    numero: str | None = Query(
        default=None, description="N° de la note : retrouver une note impayée quel que soit son payeur"
    ),
    mots: str | None = Query(
        default=None,
        description="Nom approché (mots dans n'importe quel ordre, sans accents), notes au nom libre seulement",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Les notes de débit qu'un payeur n'a pas soldées, de la plus ancienne d'abord.

    La liste des débiteurs dit QUI doit ; celle-ci dit SUR QUOI, pour un payeur.
    C'est ce qui manquait pour aller de la dette au règlement : sans elle, un
    encaissement saisi pour un client qui doit déjà crée une seconde note et
    laisse la première ouverte pour toujours — l'argent rentre, la créance
    reste.

    Le rapprochement suit l'identité la plus sûre : l'expert ou le client du
    référentiel par son identifiant, et à défaut le nom normalisé (casse,
    espaces). Ce dernier cas est signalé (`identite_sure: false`) : deux
    orthographes font deux payeurs, et la liste est alors un minimum.

    Un client du référentiel est rapproché sur son seul identifiant, jamais
    aussi sur son nom : c'est ainsi que `GET /clients` compte la dette annoncée
    pendant la frappe, et deux comptes différents pour la même personne au même
    instant ne s'expliqueraient à personne.

    La règle de ce qui est dû est celle du module `creances` — jamais
    `statut_paiement`, qui est dérivé et qu'une reprise de données peut avoir
    laissé en arrière.
    """
    portee = await _portee_encaissements(db, user, tenant_id)
    if portee is None:
        return {"identite_sure": True, "total_du": 0.0, "nb_notes": 0, "notes": []}

    conditions = [*portee, est_exigible()]
    identite_sure = True
    if expert_comptable_id:
        try:
            conditions.append(Encaissement.expert_comptable_id == uuid.UUID(expert_comptable_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid expert_comptable_id UUID")
    elif client_id:
        try:
            conditions.append(Encaissement.client_id == uuid.UUID(client_id))
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid client_id UUID")
    elif isinstance(numero, str) and numero.strip():
        # Le client tend sa note : on la retrouve où qu'elle ait commencé.
        condition = condition_numero(numero, Encaissement.numero_recu, Encaissement.numero_note_externe)
        if condition is None:
            raise HTTPException(status_code=400, detail="Numéro de note illisible")
        conditions.append(condition)
    elif isinstance(mots, str) and mots_recherches(mots):
        # Saisie au nom libre : chaque mot tapé, dans n'importe quel ordre, sans
        # accents. Seulement les notes sans fiche (ni expert, ni client) : une
        # personne enregistrée est déjà proposée par sa fiche.
        termes = mots_recherches(mots)
        if len(termes) < 2 and len(termes[0]) < 4:
            # Un mot court ramènerait la moitié des payeurs : rien plutôt que du bruit.
            return {"identite_sure": False, "total_du": 0.0, "nb_notes": 0, "notes": []}
        conditions.append(Encaissement.expert_comptable_id.is_(None))
        conditions.append(Encaissement.client_id.is_(None))
        conditions.extend(compact_sql(Encaissement.client_nom).like(f"%{mot}%") for mot in termes)
        identite_sure = False
    elif nom and nom.strip():
        # Même normalisation que la liste des débiteurs : sans elle, « Jean
        # Kabeya » et « jean  kabeya » sont deux payeurs, et la note qu'on
        # cherche à solder n'apparaît pas.
        conditions.append(
            func.regexp_replace(func.lower(func.btrim(Encaissement.client_nom)), r"\s+", " ", "g")
            == re.sub(r"\s+", " ", nom.strip().lower())
        )
        identite_sure = False
    else:
        raise HTTPException(
            status_code=400,
            detail="Indiquez le payeur : client_id, expert_comptable_id, nom, mots ou numero",
        )

    # Le total porte sur toutes ses notes, pas sur la page : c'est le montant
    # annoncé par la bannière de créance, et les deux doivent dire la même chose.
    totaux = (
        await db.execute(
            select(
                func.coalesce(func.sum(montant_du()), 0),
                func.count(Encaissement.id),
            ).where(*conditions)
        )
    ).one()

    # De la plus ancienne à la plus récente : c'est celle-là qu'on solde en
    # premier, et c'est elle qui compte pour la relance.
    lignes = (
        await db.execute(
            select(Encaissement)
            .where(*conditions)
            .order_by(Encaissement.date_encaissement.asc())
            .limit(limit)
        )
    ).scalars().all()

    # Une note d'un exercice clôturé ne tombe pas : elle se recouvre sur les
    # arriérés de l'exercice suivant, et la liste le dit.
    arrieres = await arrieres_des_notes(
        db, organisation_id=tenant_id, encaissement_ids=[note.id for note in lignes]
    )

    deja_recu = await _deja_recu_par_note(db, [note.id for note in lignes])
    experts = {}
    ids_experts = {note.expert_comptable_id for note in lignes if note.expert_comptable_id}
    if ids_experts:
        experts = {
            e.id: e.nom_denomination
            for e in (
                await db.execute(select(ExpertComptable).where(ExpertComptable.id.in_(ids_experts)))
            ).scalars()
        }

    maintenant = datetime.now(timezone.utc)
    notes = []
    for note in lignes:
        jours = (maintenant - note.date_encaissement).days if note.date_encaissement else 0
        total = Decimal(note.montant_total or 0)
        paye = Decimal(note.montant_paye or 0)
        notes.append({
            "id": str(note.id),
            "numero_recu": note.numero_recu,
            "libelle": note.libelle,
            "date_encaissement": (
                note.date_encaissement.isoformat() if note.date_encaissement else None
            ),
            "montant_total": float(total),
            "montant_paye": float(paye),
            "reste_du": float(total - paye),
            "jours": jours,
            "tranche": _tranche_anciennete(jours),
            "statut_paiement": note.statut_paiement,
            "relance_count": int(note.relance_count or 0),
            "arrieres": arrieres.get(note.id, []),
            # Qui doit : utile quand la note a été retrouvée par son numéro ou
            # par un nom approché, sans que le payeur soit connu d'avance.
            "payeur": experts.get(note.expert_comptable_id) or note.client_nom,
            "canal": (note.canal or "CAISSE").upper(),
            # Ce qu'elle a déjà reçu, et où : la caisse doit voir qu'un acompte
            # a été versé à la banque, et inversement.
            "deja_recu": deja_recu.get(note.id, []),
        })

    return {
        "identite_sure": identite_sure,
        "total_du": float(totaux[0] or 0),
        "nb_notes": int(totaux[1] or 0),
        "notes": notes,
    }


@router.get("/entrees-caisse")
async def list_entrees_caisse(
    date_debut: str | None = Query(default=None),
    date_fin: str | None = Query(default=None),
    devise: str | None = Query(default=None, description="USD ou CDF"),
    limit: int = Query(default=200, ge=1, le=1000),
    caisse_id: int | None = Query(default=None, description="Une caisse précise ; absente, toutes"),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Entrées de caisse qui ne passent pas par une note de débit.

    `caisse_id` : l'espace d'une caisse ne montre que ce qu'elle a reçu.

    Les approvisionnements banque → caisse du chemin historique, et les
    transferts du moteur dédié dont la destination est la caisse. Les premiers
    sont enregistrés comme des sorties du compte bancaire, mais côté caisse ce
    sont bien des entrées — l'écran des encaissements doit pouvoir les montrer
    sans les confondre avec des recettes clients (elles sont donc renvoyées à
    part, et jamais additionnées aux totaux d'encaissements).
    """
    if devise and devise.upper() not in {"USD", "CDF"}:
        raise HTTPException(status_code=400, detail="devise invalide")
    caisse = await charger_caisse(db, tenant_id, caisse_id, active=False) if isinstance(caisse_id, int) else None
    lignes = await list_entrees_internes_caisse(
        db,
        tenant_id=tenant_id,
        date_debut=_parse_datetime(date_debut),
        date_fin=_parse_datetime(date_fin, end_of_day=True),
        devise=devise,
        limit=limit,
        caisse=caisse,
    )
    return _entrees_internes_reponse(lignes)


@router.get("/entrees-banque")
async def list_entrees_banque(
    compte_bancaire_id: int = Query(..., description="Le compte bancaire de l'espace Banque"),
    date_debut: str | None = Query(default=None),
    date_fin: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    tenant_id: int = Depends(get_current_tenant_id),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Entrées d'un compte bancaire qui ne passent pas par une note de débit.

    Le miroir de `/entrees-caisse` pour l'espace Banque : versements caisse →
    banque et transferts reçus par ce compte. Ce ne sont pas des recettes
    clients : renvoyées à part, jamais additionnées aux encaissements.
    """
    lignes = await list_entrees_internes_banque(
        db,
        tenant_id=tenant_id,
        date_debut=_parse_datetime(date_debut),
        date_fin=_parse_datetime(date_fin, end_of_day=True),
        limit=limit,
        compte_bancaire_id=compte_bancaire_id,
    )
    return _entrees_internes_reponse(lignes)


def _entrees_internes_reponse(lignes: list[dict]) -> dict[str, Any]:
    total_usd = sum((l["montant"] for l in lignes if l["devise"] == "USD"), Decimal("0"))
    total_cdf = sum((l["montant"] for l in lignes if l["devise"] == "CDF"), Decimal("0"))
    return {
        "items": [{**ligne, "montant": str(ligne["montant"])} for ligne in lignes],
        "total": len(lignes),
        "total_usd": str(total_usd),
        "total_cdf": str(total_cdf),
    }


@router.get("", response_model=list[EncaissementResponse] | EncaissementsListResponse)
async def list_encaissements(
    include: str | None = Query(default=None, description="Relations à inclure (expert_comptable)"),
    date_debut: str | None = Query(default=None),
    date_fin: str | None = Query(default=None),
    statut_paiement: str | None = Query(default=None),
    numero_recu: str | None = Query(default=None),
    client: str | None = Query(default=None),
    budget_poste_id: int | None = Query(default=None),
    type_client: str | None = Query(default=None),
    mode_paiement: str | None = Query(default=None),
    canal: str | None = Query(default=None),
    compte_bancaire_id: int | None = Query(default=None),
    caisse_id: int | None = Query(default=None, description="Une caisse précise"),
    expert_comptable_id: str | None = Query(default=None),
    operation_status: str | None = Query(default="ACTIVE", description="ACTIVE, ANNULEE, ALL"),
    deleted_status: str | None = Query(default="all", description="all, active, deleted"),
    est_proforma: bool | None = Query(default=False),
    nature_mouvement: str | None = Query(default=None, description="Ex: HORS_BUDGET_A_REGULARISER"),
    order: str | None = Query(default=None, description="Ex: date_encaissement.desc"),
    limit: int = Query(default=50, ge=1, le=5000),
    offset: int = Query(default=0, ge=0),
    include_summary: bool = Query(default=False),
    inclure_recettes_identifiees: bool = Query(
        default=False, description="Montrer aussi les recettes à identifier entièrement identifiées (0,00)",
    ),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    include_parts = {part.strip() for part in (include or "").split(",") if part.strip()}
    include_expert = "expert_comptable" in include_parts or bool(client)
    include_articles = "articles" in include_parts
    needs_expert_join = include_expert or bool(client)

    conditions = [Encaissement.organisation_id == tenant_id]
    op_status = (operation_status or "ACTIVE").strip().upper()
    if op_status not in {"ACTIVE", "ANNULEE", "ALL"}:
        raise HTTPException(status_code=400, detail="operation_status invalide (ACTIVE, ANNULEE, ALL)")
    deleted_filter = (deleted_status if isinstance(deleted_status, str) else "all").strip().lower()
    if deleted_filter not in {"all", "active", "deleted"}:
        raise HTTPException(status_code=400, detail="deleted_status invalide (all, active, deleted)")
    can_view_cancelled = await _user_has_permission(db, user, "view_cancelled_financial_operations")
    if op_status in {"ANNULEE", "ALL"} and not can_view_cancelled:
        raise HTTPException(status_code=403, detail="Privilèges insuffisants (view_cancelled_financial_operations)")

    service_ids = await _services_de_l_utilisateur(db, user)
    if service_ids is not None:
        if not service_ids:
            return []
        conditions.append(Encaissement.service_id.in_(service_ids))

    start_dt = _parse_datetime(date_debut)
    end_dt = _parse_datetime(date_fin, end_of_day=True)
    if start_dt:
        conditions.append(Encaissement.date_encaissement >= start_dt)
    if end_dt:
        conditions.append(Encaissement.date_encaissement <= end_dt)

    if statut_paiement:
        conditions.append(Encaissement.statut_paiement == statut_paiement)
    if numero_recu:
        # Le numéro est comparé sur ses lettres et ses chiffres : un numéro collé
        # depuis un courriel arrive avec des espaces, et recopié à la main il
        # arrive souvent sans ses tirets. Les deux doivent trouver la note.
        # `numero_proforma` est cherché aussi : une pro forma de note de débit
        # porte un numéro que l'utilisateur lit sur le même écran.
        condition_numero_recu = condition_numero(
            numero_recu,
            Encaissement.numero_recu,
            Encaissement.numero_note_externe,
            Encaissement.numero_proforma,
        )
        if condition_numero_recu is not None:
            conditions.append(condition_numero_recu)
    if est_proforma is not None:
        conditions.append(Encaissement.est_proforma.is_(est_proforma))
    if budget_poste_id:
        conditions.append(Encaissement.budget_poste_id == budget_poste_id)
    if type_client:
        conditions.append(Encaissement.type_client == type_client)
    # Appelée en direct (tests), la fonction reçoit l'objet `Query` par défaut.
    nature_demandee = isinstance(nature_mouvement, str) and nature_mouvement.strip()
    if nature_demandee:
        conditions.append(Encaissement.nature_mouvement == nature_mouvement.strip().upper())
    # Une recette à identifier soldée (0,00) n'est montrée que si on la cherche :
    # par son numéro, par sa nature, ou expressément.
    if not nature_demandee and not numero_recu and inclure_recettes_identifiees is not True:
        conditions.append(condition_hors_recettes_soldees())
    if mode_paiement:
        conditions.append(Encaissement.mode_paiement == mode_paiement)
    # Caisse ou banque : selon les versements de la note, l'en-tête à défaut.
    # Les totaux reprennent `conditions`, ils suivent donc le filtre.
    try:
        canal_filtre = normaliser_canal(canal)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if canal_filtre:
        conditions.append(condition_canal_note(canal_filtre))
    if compte_bancaire_id:
        conditions.append(condition_compte_note(compte_bancaire_id))
    if isinstance(caisse_id, int):
        caisse_filtre = await charger_caisse(db, tenant_id, caisse_id, active=False)
        conditions.append(condition_caisse_note(caisse_filtre))
    # Le lieu consulté : une note mixte n'y compte que pour sa part.
    condition_ici = condition_versement_ici(
        canal=canal_filtre,
        compte_bancaire_id=compte_bancaire_id if isinstance(compte_bancaire_id, int) else None,
        caisse=caisse_filtre if isinstance(caisse_id, int) else None,
    )
    if expert_comptable_id:
        try:
            exp_uid = uuid.UUID(expert_comptable_id)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid expert_comptable_id UUID")
        conditions.append(Encaissement.expert_comptable_id == exp_uid)

    if client:
        conditions.append(
            or_(
                Encaissement.client_nom.ilike(f"%{client}%"),
                ExpertComptable.nom_denomination.ilike(f"%{client}%"),
                ExpertComptable.numero_ordre.ilike(f"%{client}%"),
            )
        )

    if op_status == "ACTIVE":
        conditions.append((Encaissement.statut_operation.is_(None)) | (Encaissement.statut_operation == "ACTIVE"))
    elif op_status == "ANNULEE":
        conditions.append(Encaissement.statut_operation == "ANNULEE")

    if include_expert:
        query = select(Encaissement, ExpertComptable).outerjoin(
            ExpertComptable, Encaissement.expert_comptable_id == ExpertComptable.id
        )
    else:
        query = select(Encaissement)
    if include_articles:
        query = query.options(selectinload(Encaissement.articles))

    if deleted_filter == "active":
        conditions.append(Encaissement.is_deleted.is_(False))
    elif deleted_filter == "deleted":
        conditions.append(Encaissement.is_deleted.is_(True))
    if conditions:
        query = query.where(*conditions)

    query = query.order_by(_parse_order(order)).offset(offset).limit(limit)

    result = await db.execute(query)
    users_map: dict[uuid.UUID, User] = {}
    if include_expert:
        rows = result.all()
        user_ids = {
            user_id
            for enc, _expert in rows
            for user_id in (enc.created_by, enc.annulee_par_id)
            if user_id
        }
        if user_ids:
            u_res = await db.execute(select(User).where(User.id.in_(list(user_ids)), User.organisation_id == tenant_id))
            users_map = {u.id: u for u in u_res.scalars().all()}
        logger.info(
            "encaissements list date_debut=%s date_fin=%s count=%s",
            date_debut,
            date_fin,
            len(rows),
        )
        affectations = await sum_active_by_encaissement(
            db,
            organisation_id=tenant_id,
            encaissement_ids=[enc.id for enc, _ in rows if _est_hors_budget(enc)],
        )
        fonds_tiers_names = await _fonds_tiers_display_by_encaissement(
            db,
            tenant_id=tenant_id,
            encaissement_ids=[enc.id for enc, _ in rows if _est_fonds_de_tiers(enc)],
        )
        payes_lignes = await _payes_lignes(db, [enc for enc, _ in rows])
        items = [
            _encaissement_to_response(
                enc,
                expert,
                creator=users_map.get(enc.created_by) if enc.created_by else None,
                canceller=users_map.get(enc.annulee_par_id) if enc.annulee_par_id else None,
                montant_affecte_budget=affectations.get(enc.id),
                fonds_tiers_display_name=fonds_tiers_names.get(enc.id, (None, None))[0],
                fonds_tiers_type=fonds_tiers_names.get(enc.id, (None, None))[1],
                payes_lignes=payes_lignes,
            )
            for enc, expert in rows
        ]
    else:
        encaissements = result.scalars().all()
        user_ids = {
            user_id
            for enc in encaissements
            for user_id in (enc.created_by, enc.annulee_par_id)
            if user_id
        }
        if user_ids:
            u_res = await db.execute(select(User).where(User.id.in_(list(user_ids)), User.organisation_id == tenant_id))
            users_map = {u.id: u for u in u_res.scalars().all()}
        logger.info(
            "encaissements list date_debut=%s date_fin=%s count=%s",
            date_debut,
            date_fin,
            len(encaissements),
        )
        affectations = await sum_active_by_encaissement(
            db,
            organisation_id=tenant_id,
            encaissement_ids=[enc.id for enc in encaissements if _est_hors_budget(enc)],
        )
        fonds_tiers_names = await _fonds_tiers_display_by_encaissement(
            db,
            tenant_id=tenant_id,
            encaissement_ids=[enc.id for enc in encaissements if _est_fonds_de_tiers(enc)],
        )
        payes_lignes = await _payes_lignes(db, list(encaissements))
        items = [
            _encaissement_to_response(
                enc,
                creator=users_map.get(enc.created_by) if enc.created_by else None,
                canceller=users_map.get(enc.annulee_par_id) if enc.annulee_par_id else None,
                montant_affecte_budget=affectations.get(enc.id),
                fonds_tiers_display_name=fonds_tiers_names.get(enc.id, (None, None))[0],
                fonds_tiers_type=fonds_tiers_names.get(enc.id, (None, None))[1],
                payes_lignes=payes_lignes,
            )
            for enc in encaissements
        ]

    # Note mixte : ses destinations, et la part de l'espace consulté.
    mixtes = await _repartition_mixte(
        db,
        [enc for enc, _ in rows] if include_expert else list(encaissements),
        condition_ici,
    )
    for item in items:
        mixte = mixtes.get(uuid.UUID(item["id"]))
        if mixte:
            item["versements_par_destination"], item["paye_ici"] = mixte
    lieux = await _lieux_par_note(db, [enc for enc, _ in rows] if include_expert else list(encaissements))
    for item in items:
        item["lieux"] = lieux.get(uuid.UUID(item["id"]), [])

    # Une recette à identifier dit où son argent est parti.
    a_identifier = [uuid.UUID(item["id"]) for item in items if item.get("nature_mouvement") == "A_IDENTIFIER"]
    if a_identifier:
        destinations = await destinations_identification(db, tenant_id, a_identifier)
        for item in items:
            if item.get("nature_mouvement") == "A_IDENTIFIER":
                item["identifiee_vers"] = destinations.get(uuid.UUID(item["id"]), [])

    if not include_summary:
        return items

    count_query = select(func.count()).select_from(Encaissement).where(Encaissement.organisation_id == tenant_id)
    sum_query = select(
        func.coalesce(func.sum(func.coalesce(Encaissement.montant_total, Encaissement.montant, 0)), 0),
        func.coalesce(func.sum(func.coalesce(Encaissement.montant_paye, 0)), 0),
    ).select_from(Encaissement).where(Encaissement.organisation_id == tenant_id)
    if needs_expert_join:
        count_query = count_query.outerjoin(ExpertComptable, Encaissement.expert_comptable_id == ExpertComptable.id)
        sum_query = sum_query.outerjoin(ExpertComptable, Encaissement.expert_comptable_id == ExpertComptable.id)
    if conditions:
        count_query = count_query.where(*conditions)
        sum_query = sum_query.where(*conditions)
    sum_query = sum_query.where((Encaissement.statut_operation.is_(None)) | (Encaissement.statut_operation == "ACTIVE"))
    sum_query = sum_query.where(Encaissement.is_deleted.is_(False))

    total_count = int((await db.execute(count_query)).scalar_one() or 0)
    totals_row = (await db.execute(sum_query)).first()
    total_montant_facture = Decimal(totals_row[0] or 0) if totals_row else Decimal("0")
    total_montant_paye = Decimal(totals_row[1] or 0) if totals_row else Decimal("0")
    if condition_ici is not None:
        # Notes mixtes du filtre : seule la part de l'espace consulté compte.
        mixtes_query = select(Encaissement).where(
            Encaissement.organisation_id == tenant_id,
            (Encaissement.statut_operation.is_(None)) | (Encaissement.statut_operation == "ACTIVE"),
            Encaissement.is_deleted.is_(False),
            select(PaymentHistory.id)
            .where(
                PaymentHistory.encaissement_id == Encaissement.id,
                PaymentHistory.statut == "ACTIF",
                # NULL (versement sans compte, sans caisse) compte comme « ailleurs ».
                ~func.coalesce(condition_ici, False),
            )
            .exists(),
        )
        if needs_expert_join:
            mixtes_query = mixtes_query.outerjoin(ExpertComptable, Encaissement.expert_comptable_id == ExpertComptable.id)
        if conditions:
            mixtes_query = mixtes_query.where(*conditions)
        notes_mixtes = list((await db.execute(mixtes_query)).scalars().all())
        for enc_id, (_dest, part) in (await _repartition_mixte(db, notes_mixtes, condition_ici)).items():
            enc_mixte = next(e for e in notes_mixtes if e.id == enc_id)
            total_montant_paye -= Decimal(str(enc_mixte.montant_paye or 0)) - (part or Decimal("0"))

    return EncaissementsListResponse(
        items=items,
        total=total_count,
        total_montant_facture=total_montant_facture,
        total_montant_paye=total_montant_paye,
    )


@router.post("/proformas", response_model=EncaissementResponse, status_code=status.HTTP_201_CREATED)
async def create_proforma(
    payload: EncaissementCreate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    current_user_id = getattr(user, "id", None)
    if current_user_id is None:
        raise HTTPException(status_code=401, detail="Utilisateur invalide")
    if payload.type_client not in TYPE_CLIENTS:
        raise HTTPException(status_code=400, detail="type_client invalide")
    if normalize_nature(payload.nature_mouvement) != "BUDGETAIRE":
        raise HTTPException(status_code=400, detail="Une pro forma est réservée aux encaissements budgétaires")

    canal = (payload.canal or "CAISSE").upper()
    if canal not in CANAL_PAIEMENT:
        raise HTTPException(status_code=400, detail="canal invalide")

    if not payload.libelle or not payload.libelle.strip():
        raise HTTPException(status_code=400, detail="libelle requis")

    devise = (payload.devise_perception or "USD").upper()
    if devise not in {"USD", "CDF"}:
        raise HTTPException(status_code=400, detail="devise_perception invalide")

    compte_bancaire = None
    if payload.compte_bancaire_id is not None:
        res = await db.execute(
            select(CompteBancaire).where(
                CompteBancaire.id == payload.compte_bancaire_id,
                CompteBancaire.organisation_id == tenant_id,
            )
        )
        compte_bancaire = res.scalar_one_or_none()
        if compte_bancaire is None or compte_bancaire.is_active is False:
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
        if (compte_bancaire.devise or "").upper() != devise:
            raise HTTPException(status_code=400, detail="devise_perception incompatible avec le compte bancaire")
        if canal == "BANQUE" and (compte_bancaire.account_type or "").upper() != "BANK":
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
        if canal == "CAISSE" and (compte_bancaire.account_type or "").upper() != "CASH":
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
    if canal == "BANQUE" and payload.compte_bancaire_id is None:
        raise HTTPException(status_code=400, detail="compte_bancaire_id requis pour canal BANQUE")
    # La caisse de la note : celle choisie, la caisse par défaut sinon.
    caisse_id = (await charger_caisse(db, tenant_id, payload.caisse_id)).id if canal == "CAISSE" else None

    taux_change = _clean_money(payload.taux_change_applique or 0)
    if devise == "CDF":
        settings_res = await db.execute(
            select(PrintSettings).where(PrintSettings.organisation_id == tenant_id).limit(1)
        )
        ps = settings_res.scalar_one_or_none()
        try:
            if ps and ps.exchange_rate_cdf:
                taux_change = _clean_money(ps.exchange_rate_cdf or 0)
            else:
                taux_change = _clean_money(ps.exchange_rate or 0) if ps else Decimal("0")
        except Exception:
            taux_change = Decimal("0.00")
        if taux_change <= 0:
            raise HTTPException(status_code=400, detail="Taux de change invalide (paramètres)")

    montant_percu = _clean_money(payload.montant_percu or 0)
    montant_total = _clean_money(payload.montant_total or 0)
    montant = _clean_money(payload.montant or 0)

    if devise == "CDF":
        if montant_percu <= 0:
            montant_percu = montant_total or montant
        montant_total = (montant_percu / taux_change) if taux_change > 0 else Decimal("0.00")
    else:
        if montant_total == 0 and montant > 0:
            montant_total = montant
        if montant_percu == 0:
            montant_percu = montant_total or montant
        taux_change = Decimal("1.00")

    montant = _clean_money(montant)
    montant_total = _clean_money(montant_total)
    montant_percu = _clean_money(montant_percu)
    article_payloads = _normalize_article_payloads(payload, montant_total)

    nature_mouvement = normalize_nature(payload.nature_mouvement)
    if nature_mouvement == "TRANSFERT_INTERNE":
        raise HTTPException(status_code=400, detail="Un encaissement ne crée pas un transfert interne")

    expert_uid: uuid.UUID | None = None
    if payload.type_client in TYPES_CLIENT_EXPERT:
        expert_uid = await _expert_du_client(db, payload)
    elif nature_mouvement != "FONDS_DE_TIERS":
        if not payload.client_id and (not payload.client_nom or not payload.client_nom.strip()):
            raise HTTPException(status_code=400, detail="client_nom requis pour ce type_client")

    # Référentiel clients : retrouve ou crée la fiche (anti-doublons).
    proforma_client_id = await _resolve_or_create_client(db, tenant_id, payload, current_user_id)

    if payload.budget_poste_id is None:
        raise HTTPException(status_code=400, detail="budget_poste_id requis pour une pro forma de note de débit")

    budget_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.id == payload.budget_poste_id,
            BudgetPoste.is_deleted.is_(False),
        )
    )
    budget_line = budget_res.scalar_one_or_none()
    if budget_line is None or (budget_line.type or "").upper() != "RECETTE":
        raise HTTPException(status_code=400, detail="budget_poste_id invalide (type RECETTE requis)")
    if budget_line.active is False:
        raise HTTPException(status_code=400, detail="Rubrique budgétaire inactive")

    service_id = None
    if user.role != "admin":
        service_ids = await get_user_service_ids(db, user)
        if not service_ids:
            raise HTTPException(status_code=403, detail="Aucun service assigné")
        if payload.service_id is None:
            if len(service_ids) == 1:
                service_id = service_ids[0]
            else:
                raise HTTPException(status_code=400, detail="service_id requis")
        else:
            if payload.service_id not in service_ids:
                raise HTTPException(status_code=403, detail="Accès interdit à ce service")
            service_id = payload.service_id
    else:
        if payload.service_id is not None:
            await _resolve_service(payload.service_id, db)
            service_id = payload.service_id

    if service_id is not None:
        allowed_res = await db.execute(
            select(ServiceRubrique)
            .where(
                ServiceRubrique.service_id == service_id,
                ServiceRubrique.budget_poste_id == budget_line.id,
            )
        )
        if allowed_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=403, detail="Rubrique non autorisée pour ce service")

    date_emission = payload.date_encaissement
    if isinstance(date_emission, str):
        parsed = _parse_datetime(date_emission)
        if not parsed:
            raise HTTPException(status_code=400, detail="date_encaissement invalide")
        date_emission = parsed
    # L'horloge du serveur fait foi, sauf pour un super administrateur.
    date_emission = resoudre_date_operation(
        date_emission, user=user, champ="date_encaissement"
    )

    # Le tarif vaut aussi pour une proforma : elle annonce au client ce qu'il
    # devra payer. Un devis hors tarif ferait une promesse que l'encaissement
    # refuserait ensuite — le client verrait le prix changer entre le papier
    # qu'on lui a remis et la caisse.
    ecarts_tarifaires = await appliquer_tarifs(
        db,
        tenant_id,
        article_payloads,
        peut_forcer=await _user_has_permission(db, user, "can_edit_settings"),
        date_encaissement=date_emission.date(),
    )
    await _valider_postes_articles(
        db,
        tenant_id=tenant_id,
        service_id=service_id,
        articles=article_payloads,
        impact_budgetaire=True,
    )

    numero_proforma = await generate_document_number(
        db, doc_type="PF-ND", tenant_id=tenant_id, service_id=None
    )

    project_activity_id = await _resolve_project_activity(db, payload.project_activity_id, tenant_id)
    encaissement = Encaissement(
        numero_recu=None,
        numero_note_externe=payload.numero_note_externe,
        numero_proforma=numero_proforma,
        est_proforma=True,
        source_proforma_id=None,
        organisation_id=tenant_id,
        type_client=payload.type_client,
        expert_comptable_id=expert_uid,
        client_nom=None if payload.type_client in TYPES_CLIENT_EXPERT else payload.client_nom,
        client_id=proforma_client_id,
        libelle=payload.libelle.strip(),
        description=payload.description,
        exercice=payload.exercice,
        date_echeance=payload.date_echeance,
        reference_decision=payload.reference_decision,
        montant=montant,
        montant_total=montant_total,
        montant_paye=Decimal("0.00"),
        montant_percu=montant_percu,
        devise_perception=devise,
        taux_change_applique=taux_change,
        budget_poste_id=payload.budget_poste_id,
        budget_poste_code=budget_line.code,
        budget_poste_libelle=budget_line.libelle,
        service_id=service_id,
        project_activity_id=project_activity_id,
        statut_paiement="non_paye",
        mode_paiement=payload.mode_paiement,
        reference=payload.reference,
        canal=canal,
        compte_bancaire_id=payload.compte_bancaire_id,
        caisse_id=caisse_id,
        piece_jointe=payload.piece_jointe,
        date_encaissement=date_emission,
        date_paiement=None,
        created_by=current_user_id,
    )
    db.add(encaissement)
    await db.flush()
    _add_encaissement_articles(db, encaissement, tenant_id, article_payloads)
    # Forcer un tarif est permis, mais jamais silencieux — sur une proforma
    # autant que sur un encaissement : c'est le même écart au prix réglé.
    if ecarts_tarifaires:
        await log_action(
            db,
            user_id=current_user_id,
            action="ENCAISSEMENT_TARIF_FORCE",
            target_table="encaissements",
            target_id=str(encaissement.id),
            new_value={"ecarts": ecarts_tarifaires, "proforma": True},
        )
    await db.commit()
    res = await db.execute(
        select(Encaissement).options(selectinload(Encaissement.articles)).where(Encaissement.id == encaissement.id)
    )
    encaissement = res.scalar_one()

    expert = None
    if expert_uid:
        res = await db.execute(select(ExpertComptable).where(ExpertComptable.id == expert_uid))
        expert = res.scalar_one_or_none()

    return await _encaissement_response(db, encaissement, expert)


def _exiger_sexe(payload: EncaissementCreate, sexe_connu: str | None) -> None:
    if (
        payload.type_client in TYPES_CLIENT_AVEC_SEXE
        and payload.nature_mouvement != "FONDS_DE_TIERS"
        and not sexe_connu
    ):
        raise HTTPException(
            status_code=422,
            detail="Le sexe du client est obligatoire (M ou F).",
        )


async def _resolve_or_create_client(
    db: AsyncSession,
    tenant_id: int,
    payload: EncaissementCreate,
    user_id: uuid.UUID | None,
) -> uuid.UUID | None:
    """Référentiel clients (anti-doublons).

    - client_id fourni → réutilise la fiche existante (et la complète si
      email/téléphone sont fournis et absents de la fiche).
    - sinon, get-or-create sur lower(nom) : un client qui revient après des
      mois est retrouvé au lieu d'être dupliqué.
    Ne s'applique pas aux experts-comptables ni aux SEC (référentiel séparé).
    """
    if payload.type_client in TYPES_CLIENT_EXPERT:
        return None
    email = (payload.client_email or "").strip() or None
    telephone = (payload.client_telephone or "").strip() or None
    sexe = (payload.client_sexe or "").strip() or None

    client: Client | None = None
    if payload.client_id:
        res = await db.execute(
            select(Client).where(
                Client.id == payload.client_id,
                Client.organisation_id == tenant_id,
            )
        )
        client = res.scalar_one_or_none()
        if client is None:
            raise HTTPException(status_code=404, detail="Client introuvable")
        _exiger_sexe(payload, sexe or client.sexe)
    else:
        nom = (payload.client_nom or "").strip()
        if not nom:
            return None
        res = await db.execute(
            select(Client).where(
                Client.organisation_id == tenant_id,
                func.lower(Client.nom) == nom.lower(),
            )
        )
        client = res.scalar_one_or_none()
        _exiger_sexe(payload, sexe or (client.sexe if client else None))
        if client is None:
            client = Client(
                organisation_id=tenant_id,
                nom=nom,
                type_client=payload.type_client,
                email=email,
                telephone=telephone,
                sexe=sexe,
                active=True,
                created_by=user_id,
            )
            db.add(client)
            await db.flush()

    # Compléter la fiche sans écraser l'existant.
    if email and not client.email:
        client.email = email
    if telephone and not client.telephone:
        client.telephone = telephone
    if sexe and not client.sexe:
        client.sexe = sexe
    if payload.type_client and not client.type_client:
        client.type_client = payload.type_client
    client.updated_at = datetime.now(timezone.utc)
    # Snapshot du nom canonique sur l'encaissement.
    payload.client_nom = client.nom
    return client.id


@router.post("", response_model=EncaissementResponse, status_code=status.HTTP_201_CREATED)
async def create_encaissement(
    payload: EncaissementCreate,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    current_user_id = getattr(user, "id", None)
    if current_user_id is None:
        raise HTTPException(status_code=401, detail="Utilisateur invalide")
    if payload.type_client not in TYPE_CLIENTS:
        raise HTTPException(status_code=400, detail="type_client invalide")

    # Recette identifiée : l'argent est déjà en banque, sur la recette à
    # identifier. La nouvelle note en reprend la destination, la devise et le
    # taux du jour de réception — c'est ce même argent, pas un nouveau.
    source_identification: Encaissement | None = None
    if payload.identification_source_id is not None:
        if not await _user_has_permission(db, user, "treso.encaissements.identifier"):
            raise HTTPException(status_code=403, detail="Vous n'avez pas le droit d'identifier une recette")
        source_identification = (
            await db.execute(
                select(Encaissement).where(
                    Encaissement.id == payload.identification_source_id,
                    Encaissement.organisation_id == tenant_id,
                    Encaissement.is_deleted.is_(False),
                )
            )
        ).scalar_one_or_none()
        if source_identification is None or not est_recette_a_identifier(source_identification):
            raise HTTPException(status_code=404, detail="Recette à identifier introuvable")
        # En francs, la note est libellée en dollars et payée en francs : le
        # versement prélève sur la recette les francs perçus (`montant_percu`),
        # au taux du jour de réception, et la note en reçoit l'équivalent.
        payload = payload.model_copy(
            update={
                "canal": source_identification.canal,
                "compte_bancaire_id": source_identification.compte_bancaire_id,
                "devise_perception": source_identification.devise_perception,
                "mode_paiement": source_identification.mode_paiement,
                "reference": payload.reference or source_identification.reference,
            }
        )

    if payload.statut_paiement not in STATUT_PAIEMENT:
        raise HTTPException(status_code=400, detail="statut_paiement invalide")
    if payload.mode_paiement not in MODE_PAIEMENT:
        raise HTTPException(status_code=400, detail="mode_paiement invalide")

    canal = (payload.canal or "CAISSE").upper()
    if canal not in CANAL_PAIEMENT:
        raise HTTPException(status_code=400, detail="canal invalide")

    if not payload.libelle or not payload.libelle.strip():
        raise HTTPException(status_code=400, detail="libelle requis")

    devise = (payload.devise_perception or "USD").upper()
    if devise not in {"USD", "CDF"}:
        raise HTTPException(status_code=400, detail="devise_perception invalide")

    compte_bancaire = None
    if payload.compte_bancaire_id is not None:
        res = await db.execute(
            select(CompteBancaire).where(
                CompteBancaire.id == payload.compte_bancaire_id,
                CompteBancaire.organisation_id == tenant_id,
            )
        )
        compte_bancaire = res.scalar_one_or_none()
        if compte_bancaire is None or compte_bancaire.is_active is False:
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
        if (compte_bancaire.devise or "").upper() != devise:
            raise HTTPException(status_code=400, detail="devise_perception incompatible avec le compte bancaire")
        if canal == "BANQUE" and (compte_bancaire.account_type or "").upper() != "BANK":
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
        if canal == "CAISSE" and (compte_bancaire.account_type or "").upper() != "CASH":
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
    if canal == "BANQUE" and payload.compte_bancaire_id is None:
        raise HTTPException(status_code=400, detail="compte_bancaire_id requis pour canal BANQUE")
    # La caisse de la note : celle choisie, la caisse par défaut sinon.
    caisse_id = (await charger_caisse(db, tenant_id, payload.caisse_id)).id if canal == "CAISSE" else None
    # Espace de saisie : la note entre dans la poche de l'espace, pas dans une
    # autre (une recette à identifier impose son compte : elle s'identifie
    # depuis l'espace de ce compte).
    exiger_meme_espace(
        espace_canal=payload.espace_canal,
        espace_compte_bancaire_id=payload.espace_compte_bancaire_id,
        espace_caisse_id=payload.espace_caisse_id,
        canal=canal,
        compte_bancaire_id=payload.compte_bancaire_id if canal == "BANQUE" else None,
        caisse_id=caisse_id,
        sens="entree",
    )

    taux_change = _clean_money(payload.taux_change_applique or 0)
    if devise == "CDF":
        settings_res = await db.execute(
            select(PrintSettings).where(PrintSettings.organisation_id == tenant_id).limit(1)
        )
        ps = settings_res.scalar_one_or_none()
        try:
            if ps and ps.exchange_rate_cdf:
                taux_change = _clean_money(ps.exchange_rate_cdf or 0)
            else:
                taux_change = _clean_money(ps.exchange_rate or 0) if ps else Decimal("0")
        except Exception:
            taux_change = Decimal("0.00")
        if taux_change <= 0:
            raise HTTPException(status_code=400, detail="Taux de change invalide (paramètres)")
        if source_identification is not None:
            taux_change = _clean_money(source_identification.taux_change_applique or 0)

    montant_percu = _clean_money(payload.montant_percu or 0)
    montant_total = _clean_money(payload.montant_total or 0)
    montant = _clean_money(payload.montant or 0)
    montant_paye = _clean_money(payload.montant_paye or 0)

    if devise == "CDF":
        # La note est libellée en dollars (ses articles) et payée en francs :
        # `montant_percu` est l'argent reçu, `montant_paye` son équivalent. Un
        # paiement partiel en francs laisse donc un reste dû, comme en dollars.
        if montant_percu <= 0 and montant_paye > 0:
            montant_percu = montant_paye * taux_change
        if montant_total <= 0:
            montant_total = montant or ((montant_percu / taux_change) if taux_change > 0 else Decimal("0.00"))
        montant_paye = (montant_percu / taux_change) if taux_change > 0 else Decimal("0.00")
        # L'arrondi de conversion ne fait pas d'un paiement exact une avance.
        if abs(_clean_money(montant_paye) - _clean_money(montant_total)) <= Decimal("0.01"):
            montant_paye = montant_total
    else:
        if montant_total == 0 and montant > 0:
            montant_total = montant
        if montant_percu == 0:
            montant_percu = montant_paye or montant_total or montant
        taux_change = Decimal("1.00")

    montant = _clean_money(montant)
    montant_total = _clean_money(montant_total)
    montant_paye = _clean_money(montant_paye)
    montant_percu = _clean_money(montant_percu)
    initial_montant_paye = montant_paye
    article_payloads = _normalize_article_payloads(payload, montant_total)

    nature_mouvement = normalize_nature(payload.nature_mouvement)
    if nature_mouvement == "TRANSFERT_INTERNE":
        raise HTTPException(status_code=400, detail="Un encaissement ne crée pas un transfert interne")
    if nature_mouvement == "A_IDENTIFIER":
        raise HTTPException(
            status_code=400,
            detail="Une recette dont le payeur est inconnu se saisit dans « Recettes à identifier »",
        )
    if source_identification is not None and initial_montant_paye <= 0:
        raise HTTPException(status_code=400, detail="Le montant identifié doit être porté en paiement")

    statut_paiement = payload.statut_paiement
    if montant_paye > montant_total and statut_paiement != "avance":
        statut_paiement = "avance"
    elif montant_paye >= montant_total and montant_total > 0:
        statut_paiement = "complet"
    elif montant_paye > 0:
        statut_paiement = "partiel"
    else:
        statut_paiement = "non_paye"

    expert_uid: uuid.UUID | None = None
    if payload.type_client in TYPES_CLIENT_EXPERT:
        expert_uid = await _expert_du_client(db, payload)
    elif nature_mouvement != "FONDS_DE_TIERS":
        if not payload.client_id and (not payload.client_nom or not payload.client_nom.strip()):
            raise HTTPException(status_code=400, detail="client_nom requis pour ce type_client")

    impact_budgetaire = impact_for_nature(nature_mouvement)
    if payload.impact_budgetaire is not None and bool(payload.impact_budgetaire) != impact_budgetaire:
        raise HTTPException(status_code=400, detail="impact_budgetaire incompatible avec nature_mouvement")
    if nature_mouvement == "FONDS_DE_TIERS" and payload.fonds_tiers is None:
        raise HTTPException(status_code=400, detail="fonds_tiers requis pour un fonds de tiers")
    if nature_mouvement != "FONDS_DE_TIERS" and payload.fonds_tiers is not None:
        raise HTTPException(status_code=400, detail="fonds_tiers réservé aux mouvements FONDS_DE_TIERS")
    if nature_mouvement == "FONDS_DE_TIERS" and initial_montant_paye <= 0:
        raise HTTPException(status_code=400, detail="Un fonds de tiers doit être encaissé immédiatement")

    budget_line = None
    budget_poste_code = None
    budget_poste_libelle = None
    budget_line_id = None
    if impact_budgetaire:
        if payload.budget_poste_id is None:
            raise HTTPException(status_code=400, detail="budget_poste_id requis pour un encaissement budgétaire")
        budget_res = await db.execute(
            select(BudgetPoste).where(
                BudgetPoste.id == payload.budget_poste_id,
                BudgetPoste.organisation_id == tenant_id,
                BudgetPoste.is_deleted.is_(False),
            )
        )
        budget_line = budget_res.scalar_one_or_none()
        if budget_line is None or (budget_line.type or "").upper() != "RECETTE":
            raise HTTPException(status_code=400, detail="budget_poste_id invalide (type RECETTE requis)")
        if budget_line.active is False:
            raise HTTPException(status_code=400, detail="Rubrique budgétaire inactive")
        await verifier_postes_ouverts(
            db,
            organisation_id=tenant_id,
            poste_ids={budget_line.id},
            message=(
                "L'exercice {annee} est clôturé : le poste {poste} ne reçoit plus de nouvelle note. "
                "Choisissez un poste de l'exercice en cours."
            ),
        )
        budget_poste_code = budget_line.code
        budget_poste_libelle = budget_line.libelle
        budget_line_id = budget_line.id
    elif payload.budget_poste_id is not None:
        raise HTTPException(status_code=400, detail="Un mouvement sans impact budgétaire ne doit pas porter de poste budgétaire")

    service_id = None
    if user.role != "admin":
        service_ids = await get_user_service_ids(db, user)
        if not service_ids:
            raise HTTPException(status_code=403, detail="Aucun service assigné")
        if payload.service_id is None:
            if len(service_ids) == 1:
                service_id = service_ids[0]
            else:
                raise HTTPException(status_code=400, detail="service_id requis")
        else:
            if payload.service_id not in service_ids:
                raise HTTPException(status_code=403, detail="Accès interdit à ce service")
            service_id = payload.service_id
    else:
        if payload.service_id is not None:
            await _resolve_service(payload.service_id, db)
            service_id = payload.service_id

    if service_id is not None and budget_line is not None:
        allowed_res = await db.execute(
            select(ServiceRubrique)
            .where(
                ServiceRubrique.service_id == service_id,
                ServiceRubrique.budget_poste_id == budget_line.id,
            )
        )
        if allowed_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=403, detail="Rubrique non autorisée pour ce service")

    date_encaissement = payload.date_encaissement
    if isinstance(date_encaissement, str):
        parsed = _parse_datetime(date_encaissement)
        if not parsed:
            raise HTTPException(status_code=400, detail="date_encaissement invalide")
        date_encaissement = parsed
    # L'horloge du serveur fait foi, sauf pour un super administrateur et,
    # sur banque, pour le caissier dans la limite d'un mois.
    date_encaissement = resoudre_date_operation(
        date_encaissement, user=user, champ="date_encaissement", canal=canal
    )

    # Les tarifs ensuite : ils imposent aux lignes ce qu'ils définissent (prix,
    # poste, ou les deux) avant que ces postes ne soient contrôlés. La date est
    # résolue d'abord parce que c'est elle qui désigne la VERSION du tarif :
    # antidater un reçu ne doit pas lui appliquer un prix voté depuis.
    ecarts_tarifaires = await appliquer_tarifs(
        db,
        tenant_id,
        article_payloads,
        peut_forcer=await _user_has_permission(db, user, "can_edit_settings"),
        date_encaissement=date_encaissement.date(),
    )

    await _valider_postes_articles(
        db,
        tenant_id=tenant_id,
        service_id=service_id,
        articles=article_payloads,
        impact_budgetaire=impact_budgetaire,
    )

    duplicate_identity = _build_duplicate_identity(
        tenant_id=tenant_id,
        payload=payload,
        service_id=service_id,
        montant_total=montant_total,
        montant_paye=montant_paye,
        date_encaissement=date_encaissement,
    )
    await db.execute(select(func.pg_advisory_xact_lock(_advisory_lock_key(duplicate_identity))))
    duplicate = await _find_duplicate_encaissement(
        db=db,
        tenant_id=tenant_id,
        payload=payload,
        service_id=service_id,
        montant_total=montant_total,
        montant_paye=montant_paye,
        date_encaissement=date_encaissement,
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Un encaissement similaire existe déjà pour cette opération (note de débit {duplicate.numero_recu or '—'}).",
        )

    allow_custom_recu = (user.role or "").lower() == "super_admin"
    provided_recu = payload.numero_recu.strip() if allow_custom_recu and payload.numero_recu else ""
    should_regenerate = not provided_recu
    last_error: Exception | None = None
    max_attempts = 50

    for attempt in range(max_attempts):
        numero_recu = provided_recu or await _generate_numero_recu(tenant_id=tenant_id, db=db)
        # Référentiel clients (anti-doublons), résolu DANS la boucle : un rollback
        # de retry (numéro dupliqué) annulerait une fiche créée avant la boucle,
        # laissant un client_id orphelin → violation FK. On la (re)crée ici.
        client_id = await _resolve_or_create_client(db, tenant_id, payload, current_user_id)
        project_activity_id = await _resolve_project_activity(db, payload.project_activity_id, tenant_id)
        encaissement = Encaissement(
            numero_recu=numero_recu,
            numero_note_externe=(payload.numero_note_externe or "").strip() or None,
            numero_proforma=None,
            est_proforma=False,
            source_proforma_id=None,
            organisation_id=tenant_id,
            type_client=payload.type_client,
            expert_comptable_id=expert_uid,
            client_nom=None if payload.type_client in TYPES_CLIENT_EXPERT else payload.client_nom,
            client_id=client_id,
            libelle=payload.libelle.strip(),
            description=payload.description,
            exercice=payload.exercice,
            date_echeance=payload.date_echeance,
            reference_decision=payload.reference_decision,
            montant=montant,
            montant_total=montant_total,
            montant_paye=Decimal("0.00"),
            montant_percu=Decimal("0.00"),
            devise_perception=devise,
            taux_change_applique=taux_change,
            budget_poste_id=payload.budget_poste_id,
            budget_poste_code=budget_poste_code,
            budget_poste_libelle=budget_poste_libelle,
            service_id=service_id,
            project_activity_id=project_activity_id,
            statut_paiement="non_paye",
            mode_paiement=payload.mode_paiement,
            nature_mouvement=nature_mouvement,
            impact_budgetaire=impact_budgetaire,
            hors_budget_status=hors_budget_initial_status(nature_mouvement),
            reference=payload.reference,
            canal=canal,
            compte_bancaire_id=payload.compte_bancaire_id,
            caisse_id=caisse_id,
            piece_jointe=payload.piece_jointe,
            date_encaissement=date_encaissement,
            date_paiement=None,
            created_by=current_user_id,
        )
        db.add(encaissement)
        try:
            # Ensure encaissement.id is generated before creating payment history (FK not null).
            await db.flush()
            if nature_mouvement == "FONDS_DE_TIERS" and payload.fonds_tiers is not None:
                await create_fonds_tiers_operation(
                    db,
                    organisation_id=tenant_id,
                    encaissement=encaissement,
                    tiers_organisation_id=payload.fonds_tiers.tiers_organisation_id,
                    tiers_nom_libre=payload.fonds_tiers.tiers_nom_libre,
                    payeur_origine=payload.fonds_tiers.payeur_origine,
                    motif=payload.fonds_tiers.motif,
                    reference=payload.fonds_tiers.reference,
                    piece_justificative=payload.fonds_tiers.piece_justificative,
                    created_by=current_user_id,
                )
            articles_crees = _add_encaissement_articles(db, encaissement, tenant_id, article_payloads)
            # Le payé saisi ligne par ligne, s'il l'a été : `record_encaissement_payment`
            # contrôle que les lignes totalisent le montant payé.
            ventilation_initiale = None
            if any(item.get("montant_paye") for item in article_payloads):
                if initial_montant_paye <= 0:
                    raise HTTPException(
                        status_code=400,
                        detail="Un payé par ligne est saisi alors que le montant payé est nul.",
                    )
                await db.flush()
                ventilation_initiale = {
                    article.id: item.get("montant_paye") or Decimal("0.00")
                    for article, item in zip(articles_crees, article_payloads)
                }
            # Forcer un tarif est permis, mais jamais silencieux : l'écart au
            # prix réglé est ce qu'un contrôleur cherchera plus tard.
            if ecarts_tarifaires:
                await log_action(
                    db,
                    user_id=current_user_id,
                    action="ENCAISSEMENT_TARIF_FORCE",
                    target_table="encaissements",
                    target_id=str(encaissement.id),
                    new_value={"ecarts": ecarts_tarifaires},
                )
            # Note d'un tiers identifié qui laisse un reste dû : sa créance est constatée
            # (si la société le fait), avant le premier versement qui la soldera.
            if (
                (encaissement.expert_comptable_id is not None or encaissement.client_id is not None)
                and not encaissement.est_proforma
                and initial_montant_paye < montant_total
            ):
                await db.flush()
                await synchroniser_creance_note(
                    db, organisation_id=tenant_id, encaissement_id=encaissement.id, user_id=current_user_id
                )
            if initial_montant_paye > 0:
                notes_paiement = None
                if payload.notes_paiement and payload.notes_paiement.strip():
                    notes_paiement = payload.notes_paiement.strip()
                await record_encaissement_payment(
                    db,
                    organisation_id=tenant_id,
                    encaissement_id=encaissement.id,
                    montant=initial_montant_paye,
                    mode_paiement=payload.mode_paiement,
                    reference=payload.reference,
                    notes=notes_paiement,
                    user_id=current_user_id,
                    date_paiement=date_encaissement,
                    identification_source_id=payload.identification_source_id,
                    # En francs, l'argent reçu fait foi (cf. facteur_devise).
                    montant_devise=montant_percu if devise == "CDF" else None,
                    ventilation=ventilation_initiale,
                )

            await db.commit()
            await invalidate_report_summary_cache(tenant_id)
            res = await db.execute(
                select(Encaissement)
                .options(selectinload(Encaissement.articles))
                .where(Encaissement.id == encaissement.id)
            )
            encaissement = res.scalar_one()
            last_error = None
            break
        except IntegrityError as exc:
            last_error = exc
            await db.rollback()
            compte_bancaire = None
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
            is_unique = getattr(exc.orig, "pgcode", None) == "23505"
            if constraint in ("ck_encaissements_mode_paiement", "ck_payment_history_mode_paiement"):
                # Détail technique (migration à appliquer) réservé aux logs :
                # ne pas exposer la structure SQL au client.
                logger.error(
                    "Contrainte de mode de paiement violée (%s) — migration backend requise: %s",
                    constraint,
                    exc,
                    exc_info=True,
                )
                raise HTTPException(
                    status_code=500,
                    detail="Erreur de configuration côté serveur. Contactez l'administrateur.",
                )
            if constraint == "uq_enc_org_num_note_externe":
                raise HTTPException(status_code=409, detail="numero_note_externe déjà utilisé")
            if constraint and constraint != "uq_encaissements_org_numero":
                logger.error("Erreur d'intégrité encaissement: %s", exc, exc_info=True)
                raise HTTPException(status_code=500, detail="Erreur d'intégrité lors de la création")
            if constraint is None and not is_unique:
                logger.error("Erreur d'intégrité encaissement: %s", exc, exc_info=True)
                raise HTTPException(status_code=500, detail="Erreur d'intégrité lors de la création")
            if not should_regenerate:
                break
            provided_recu = ""
            continue

    if last_error is not None:
        raise HTTPException(status_code=409, detail="numero_recu déjà utilisé")

    # Note de débit par email au client (expert-comptable ou client externe), avec le
    # reste à payer le cas échéant.
    if montant_paye > 0:
        await schedule_client_payment_email(
            db,
            background_tasks,
            encaissement,
            tenant_id,
            # L'argent reçu : des francs pour une note payée en francs.
            montant_recu=montant_percu if devise == "CDF" else montant_paye,
            mode_paiement_recu=payload.mode_paiement,
            identification=source_identification,
        )

    expert = None
    if expert_uid:
        res = await db.execute(select(ExpertComptable).where(ExpertComptable.id == expert_uid))
        expert = res.scalar_one_or_none()

    # Accusé de réception WhatsApp, aux mêmes conditions que l'email ci-dessus :
    # une note de débit sans paiement immédiat ne notifie personne.
    if montant_paye > 0:
        await _notify_paiement_whatsapp(
            db,
            background_tasks,
            encaissement=encaissement,
            tenant_id=tenant_id,
            event_type=PAYMENT_RECEIVED,
            expert=expert,
            montant_recu=montant_paye,
        )

    return await _encaissement_response(db, encaissement, expert)


@router.post("/{encaissement_id}/affecter-budget", dependencies=[Depends(has_permission("treso.budget.update"))])
async def affecter_encaissement_budget(
    encaissement_id: str,
    payload: AffecterBudgetPayload,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        encaissement_uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="encaissement_id invalide")
    regularisation = await affecter_encaissement_hors_budget(
        db,
        organisation_id=tenant_id,
        encaissement_id=encaissement_uid,
        lignes=[(ligne.budget_poste_id, ligne.montant) for ligne in payload.lignes],
        justification=payload.justification,
        reference=payload.reference,
        idempotency_key=payload.idempotency_key,
        user_id=user.id,
    )
    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_HORS_BUDGET_AFFECTE",
        target_table="regularisations_budgetaires",
        target_id=str(regularisation.id),
        new_value={
            "encaissement_id": encaissement_id,
            "montant": str(regularisation.montant_mouvement),
            "reference": regularisation.reference,
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    return {"id": str(regularisation.id), "status": "ok"}


class ReimputationEncaissementIn(BaseModel):
    """Correction du poste de recette d'un encaissement, y compris payé."""
    budget_poste_id: int = Field(ge=1)
    motif: str = Field(min_length=3, max_length=500)
    # Les lignes à déplacer. Omis, toute la note suit — un reçu peut mêler
    # plusieurs natures de recette, donc plusieurs postes.
    article_ids: list[uuid.UUID] | None = None


async def _encaissement_pour_reimputation(db: AsyncSession, encaissement_id: str, tenant_id: int) -> Encaissement:
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="encaissement_id invalide")
    encaissement = (
        await db.execute(
            select(Encaissement).where(Encaissement.id == uid, Encaissement.organisation_id == tenant_id)
        )
    ).scalar_one_or_none()
    if encaissement is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement introuvable")
    return encaissement


@router.get(
    "/{encaissement_id}/reimputation",
    summary="Ce que déplacerait une ré-imputation, sans rien écrire",
    dependencies=[Depends(has_permission("treso.encaissements.reimputer"))],
)
async def previsualiser_reimputation_encaissement(
    encaissement_id: str,
    budget_poste_id: int = Query(..., ge=1),
    article_ids: list[uuid.UUID] | None = Query(None, description="Lignes à déplacer ; toutes si absent"),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    encaissement = await _encaissement_pour_reimputation(db, encaissement_id, tenant_id)
    return await apercu_reimputation_encaissement(
        db, encaissement=encaissement, nouveau_poste_id=budget_poste_id, article_ids=article_ids
    )


@router.post(
    "/{encaissement_id}/reimputation",
    summary="Ré-imputer un encaissement sur un autre poste de recette",
    dependencies=[Depends(has_permission("treso.encaissements.reimputer"))],
)
async def reimputer_encaissement_endpoint(
    encaissement_id: str,
    payload: ReimputationEncaissementIn,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Corrige le poste de recette d'un encaissement, payé ou non.

    Les lignes désignées changent de poste, et leur réalisé les suit :
    imputations des versements, compteurs des postes, brouillons comptables.
    Refusé si une écriture est déjà validée ou si l'exercice est clôturé.
    """
    encaissement = await _encaissement_pour_reimputation(db, encaissement_id, tenant_id)
    resultat = await reimputer_encaissement(
        db,
        encaissement=encaissement,
        nouveau_poste_id=payload.budget_poste_id,
        article_ids=payload.article_ids,
        user_id=user.id,
        motif=payload.motif,
    )
    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_REIMPUTE",
        target_table="encaissements",
        target_id=str(encaissement.id),
        old_value={"postes": resultat["postes_avant"], "entete": resultat["entete_avant"]},
        new_value={
            "poste": payload.budget_poste_id,
            "entete": resultat["entete_apres"],
            "motif": resultat["motif"],
            "lignes": [str(aid) for aid in payload.article_ids] if payload.article_ids else "toutes",
            "lignes_deplacees": f"{resultat['lignes_deplacees']}/{resultat['lignes_total']}",
            "paye_deplace": str(resultat["montant_paye_deplace"]),
            "ecritures_reecrites": resultat["ecritures_reecrites"],
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    # Du réalisé change de poste : les résumés mémorisés diraient encore
    # l'ancienne ventilation le temps du TTL.
    await invalidate_report_summary_cache(tenant_id)
    return {
        **resultat,
        "montant_paye_deplace": str(resultat["montant_paye_deplace"]),
    }


@router.get("/{encaissement_id}/pieces-justificatives")
async def list_pieces_justificatives(
    encaissement_id: str,
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    try:
        enc_id = uuid.UUID(encaissement_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Identifiant d'encaissement invalide") from exc
    exists = await db.scalar(select(Encaissement.id).where(Encaissement.id == enc_id, Encaissement.organisation_id == tenant_id))
    if exists is None:
        raise HTTPException(status_code=404, detail="Encaissement introuvable")
    result = await db.execute(
        select(EncaissementPieceJointe)
        .where(EncaissementPieceJointe.encaissement_id == enc_id, EncaissementPieceJointe.organisation_id == tenant_id)
        .order_by(EncaissementPieceJointe.uploaded_at.asc())
    )
    return [
        {
            "id": str(item.id),
            "original_name": item.original_name,
            "mime_type": item.mime_type,
            "size_bytes": item.size_bytes,
            "uploaded_by": str(item.uploaded_by) if item.uploaded_by else None,
            "uploaded_at": item.uploaded_at,
            "path": item.stored_path,
        }
        for item in result.scalars().all()
    ]


@router.post("/{encaissement_id}/pieces-justificatives", status_code=status.HTTP_201_CREATED)
async def upload_piece_justificative(
    encaissement_id: str,
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if content_length_exceeds(request.headers.get("content-length"), PIECE_MAX_SIZE_WITH_OVERHEAD):
        raise HTTPException(status_code=400, detail=PIECE_TOO_LARGE_DETAIL)
    try:
        enc_id = uuid.UUID(encaissement_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Identifiant d'encaissement invalide") from exc
    encaissement = await db.scalar(
        select(Encaissement).where(
            Encaissement.id == enc_id,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
        )
    )
    if encaissement is None:
        raise HTTPException(status_code=404, detail="Encaissement introuvable")

    content_type = (file.content_type or "").lower()
    original_name = file.filename or "piece-justificative"
    extension = os.path.splitext(original_name)[1].lower()
    if content_type not in PIECE_ALLOWED_TYPES or extension not in PIECE_ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=PIECE_FORMAT_DETAIL)
    contents = await read_upload_limited(file, PIECE_MAX_SIZE, error_detail=PIECE_TOO_LARGE_DETAIL)
    # Content-Type et extension sont déclarés par le client : on confirme le
    # format sur la signature binaire réelle du fichier.
    if not matches_declared_type(contents, content_type):
        raise HTTPException(status_code=400, detail=PIECE_FORMAT_DETAIL)

    organisation = await db.scalar(select(Organisation).where(Organisation.id == tenant_id))
    if organisation is None:
        raise HTTPException(status_code=400, detail="Organisation introuvable")
    now = datetime.now(timezone.utc)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(original_name)).strip(".-") or "piece"
    filename = f"{encaissement.numero_recu or encaissement.numero_proforma or enc_id}-piece-{uuid.uuid4().hex}{extension}"
    target_dir = os.path.join(PIECE_UPLOAD_ROOT, "tenants", str(organisation.uuid), "encaissements", f"{now.year:04d}", f"{now.month:02d}")
    os.makedirs(target_dir, exist_ok=True)
    fs_path = os.path.join(target_dir, filename)
    with open(fs_path, "wb") as handle:
        handle.write(contents)
    stored_path = f"/uploads/tenants/{organisation.uuid}/encaissements/{now.year:04d}/{now.month:02d}/{filename}"
    piece = EncaissementPieceJointe(
        organisation_id=tenant_id,
        encaissement_id=enc_id,
        original_name=safe_name,
        stored_path=stored_path,
        mime_type=content_type,
        size_bytes=len(contents),
        uploaded_by=user.id,
        uploaded_at=now,
    )
    db.add(piece)
    await db.flush()
    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_PIECE_JOINTE_AJOUTEE",
        target_table="encaissements",
        target_id=str(enc_id),
        new_value={"piece_id": str(piece.id), "nom": safe_name, "taille": len(contents), "type": content_type},
    )
    await db.commit()
    return {
        "id": str(piece.id),
        "original_name": piece.original_name,
        "mime_type": piece.mime_type,
        "size_bytes": piece.size_bytes,
        "uploaded_at": piece.uploaded_at,
        "path": piece.stored_path,
    }


@router.post("/{encaissement_id}/convertir", response_model=EncaissementResponse)
async def convertir_proforma(
    encaissement_id: str,
    payload: ProformaConversion,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid encaissement_id UUID")

    res = await db.execute(
        select(Encaissement).options(selectinload(Encaissement.articles)).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
        )
    )
    encaissement = res.scalar_one_or_none()
    if not encaissement:
        raise HTTPException(status_code=404, detail="Encaissement introuvable")
    if not encaissement.est_proforma:
        raise HTTPException(status_code=400, detail="Cet encaissement n'est pas une pro forma de note de débit")

    if user.role != "admin":
        service_ids = await get_user_service_ids(db, user)
        if encaissement.service_id and encaissement.service_id not in service_ids:
            raise HTTPException(status_code=403, detail="Accès interdit à ce service")

    canal = (payload.canal or encaissement.canal or "CAISSE").upper()
    if canal not in CANAL_PAIEMENT:
        raise HTTPException(status_code=400, detail="canal invalide")

    mode_paiement = payload.mode_paiement or encaissement.mode_paiement or "cash"
    if mode_paiement not in MODE_PAIEMENT:
        raise HTTPException(status_code=400, detail="mode_paiement invalide")

    devise = (encaissement.devise_perception or "USD").upper()
    if devise not in {"USD", "CDF"}:
        raise HTTPException(status_code=400, detail="devise_perception invalide")

    compte_bancaire_id = payload.compte_bancaire_id or encaissement.compte_bancaire_id
    compte_bancaire = None
    if compte_bancaire_id is not None:
        res = await db.execute(
            select(CompteBancaire).where(
                CompteBancaire.id == compte_bancaire_id,
                CompteBancaire.organisation_id == tenant_id,
            )
        )
        compte_bancaire = res.scalar_one_or_none()
        if compte_bancaire is None or compte_bancaire.is_active is False:
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
        if (compte_bancaire.devise or "").upper() != devise:
            raise HTTPException(status_code=400, detail="devise_perception incompatible avec le compte bancaire")
        if canal == "BANQUE" and (compte_bancaire.account_type or "").upper() != "BANK":
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
        if canal == "CAISSE" and (compte_bancaire.account_type or "").upper() != "CASH":
            raise HTTPException(status_code=400, detail="compte_bancaire_id invalide")
    if canal == "BANQUE" and compte_bancaire_id is None:
        raise HTTPException(status_code=400, detail="compte_bancaire_id requis pour canal BANQUE")

    taux_change = _clean_money(encaissement.taux_change_applique or 0)
    if devise == "CDF" and taux_change <= 0:
        raise HTTPException(status_code=400, detail="Taux de change invalide")

    montant_total = _clean_money(encaissement.montant_total or encaissement.montant or 0)
    montant = _clean_money(encaissement.montant or montant_total)
    montant_paye_input = payload.montant_paye

    if devise == "CDF":
        montant_percu = _clean_money(
            montant_paye_input if montant_paye_input is not None else (encaissement.montant_percu or 0)
        )
        if montant_percu <= 0:
            montant_percu = _clean_money(encaissement.montant_percu or 0)
        if montant_percu <= 0:
            raise HTTPException(status_code=400, detail="montant_percu requis pour devise CDF")
        # Même règle qu'à la création : le total reste celui de la pro forma (en
        # dollars), le payé est l'équivalent des francs perçus.
        if montant_total <= 0:
            montant_total = (montant_percu / taux_change) if taux_change > 0 else Decimal("0.00")
        montant_paye = _clean_money((montant_percu / taux_change) if taux_change > 0 else Decimal("0.00"))
        if abs(montant_paye - montant_total) <= Decimal("0.01"):
            montant_paye = montant_total
    else:
        montant_paye = _clean_money(
            montant_paye_input if montant_paye_input is not None else montant_total
        )
        montant_percu = montant_paye

    if montant_paye <= 0:
        raise HTTPException(status_code=400, detail="montant_paye invalide")

    statut_paiement = encaissement.statut_paiement
    if montant_paye > montant_total and statut_paiement != "avance":
        statut_paiement = "avance"
    elif montant_paye >= montant_total and montant_total > 0:
        statut_paiement = "complet"
    elif montant_paye > 0:
        statut_paiement = "partiel"
    else:
        statut_paiement = "non_paye"

    date_paiement = payload.date_paiement
    if isinstance(date_paiement, str):
        parsed = _parse_datetime(date_paiement)
        if not parsed:
            raise HTTPException(status_code=400, detail="date_paiement invalide")
        date_paiement = parsed
    # La conversion crée le reçu : même règle de date qu'une saisie directe,
    # sinon ce chemin permettait d'antidater sans contrôle.
    date_paiement = resoudre_date_operation(
        date_paiement, user=user, champ="date_paiement", canal=canal
    )


    numero_recu = await _generate_numero_recu(tenant_id=tenant_id, db=db)

    encaissement.numero_recu = numero_recu
    encaissement.est_proforma = False
    encaissement.source_proforma_id = encaissement.id
    encaissement.date_paiement = date_paiement
    encaissement.date_encaissement = date_paiement
    encaissement.mode_paiement = mode_paiement
    encaissement.reference = payload.reference or encaissement.reference
    encaissement.canal = canal
    encaissement.compte_bancaire_id = compte_bancaire_id
    encaissement.caisse_id = (
        (await charger_caisse(db, tenant_id, payload.caisse_id or encaissement.caisse_id)).id
        if canal == "CAISSE"
        else None
    )
    encaissement.montant = montant
    encaissement.montant_total = montant_total
    encaissement.montant_paye = Decimal("0.00")
    encaissement.montant_percu = Decimal("0.00")
    encaissement.statut_paiement = "non_paye"

    notes_paiement = None
    if payload.notes_paiement and payload.notes_paiement.strip():
        notes_paiement = payload.notes_paiement.strip()

    await record_encaissement_payment(
        db,
        organisation_id=tenant_id,
        encaissement_id=encaissement.id,
        montant=montant_paye,
        mode_paiement=mode_paiement,
        reference=payload.reference or encaissement.reference,
        notes=notes_paiement,
        user_id=getattr(user, "id", None),
        date_paiement=date_paiement,
        montant_devise=montant_percu if devise == "CDF" else None,
    )

    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    res = await db.execute(
        select(Encaissement).options(selectinload(Encaissement.articles)).where(Encaissement.id == encaissement.id)
    )
    encaissement = res.scalar_one()

    expert = None
    if encaissement.expert_comptable_id:
        res = await db.execute(
            select(ExpertComptable).where(ExpertComptable.id == encaissement.expert_comptable_id)
        )
        expert = res.scalar_one_or_none()

    # Note de débit par email au client, avec le reste à payer le cas échéant.
    await schedule_client_payment_email(
        db,
        background_tasks,
        encaissement,
        tenant_id,
        montant_recu=montant_percu if devise == "CDF" else montant_paye,
        mode_paiement_recu=mode_paiement,
    )

    # WhatsApp : le bloc artisanal qui vivait ici est absorbé par le service.
    # Trois différences voulues — le client non-expert n'est plus ignoré, la clé
    # API n'est plus lue en clair (elle est chiffrée depuis la migration
    # 20260823_whatsapp_notifs), et l'envoi laisse une trace dans
    # `notification_logs` au lieu de disparaître dans un `logger.exception`.
    await _notify_paiement_whatsapp(
        db,
        background_tasks,
        encaissement=encaissement,
        tenant_id=tenant_id,
        event_type=PAYMENT_PROFORMA_CONVERTED,
        expert=expert,
        montant_recu=montant_paye,
    )

    return await _encaissement_response(db, encaissement, expert)


@router.post("/{encaissement_id}/relance-solde")
async def relancer_solde_client(
    encaissement_id: str,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Relance par email un client qui n'a pas soldé son paiement."""
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid encaissement_id UUID")

    res = await db.execute(
        select(Encaissement).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
        )
    )
    encaissement = res.scalar_one_or_none()
    if encaissement is None:
        raise HTTPException(status_code=404, detail="Encaissement introuvable")
    if str(encaissement.statut_operation or "ACTIVE").upper() == "ANNULEE":
        raise HTTPException(status_code=400, detail="Opération annulée : relance impossible")

    reste = float(encaissement.montant_total or 0) - float(encaissement.montant_paye or 0)
    if reste <= 0.009:
        raise HTTPException(status_code=400, detail="Aucun solde restant : cette note de débit est déjà soldée")

    # --- Encadrement des relances : plafond et délai minimum. Sans cela,
    # un même client pourrait être relancé indéfiniment.
    relances_envoyees = int(encaissement.relance_count or 0)
    if relances_envoyees >= MAX_RELANCES_PAR_RECU:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Limite atteinte : {MAX_RELANCES_PAR_RECU} relances ont déjà été envoyées "
                "pour cette note de débit. Envisagez un contact direct ou une autre procédure de recouvrement."
            ),
        )
    if encaissement.derniere_relance_le is not None:
        derniere = encaissement.derniere_relance_le
        if derniere.tzinfo is None:
            derniere = derniere.replace(tzinfo=timezone.utc)
        ecart = datetime.now(timezone.utc) - derniere
        if ecart.days < RELANCE_DELAI_MIN_JOURS:
            restant_jours = RELANCE_DELAI_MIN_JOURS - ecart.days
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Relance déjà envoyée le {derniere.strftime('%d/%m/%Y')}. "
                    f"Prochaine relance possible dans {restant_jours} jour{'s' if restant_jours > 1 else ''} "
                    f"(délai minimum : {RELANCE_DELAI_MIN_JOURS} jours)."
                ),
            )

    # Envoi synchrone : la relance n'est comptée que si l'email part réellement.
    email = await schedule_client_payment_email(
        db, background_tasks, encaissement, tenant_id, relance=True, send_now=True
    )
    if not email:
        raise HTTPException(
            status_code=400,
            detail=(
                "Relance non envoyée : le client n'a pas d'adresse email enregistrée, "
                "le SMTP n'est pas configuré, ou l'envoi a échoué. Vérifiez la fiche client "
                "et la configuration email, puis réessayez."
            ),
        )

    encaissement.relance_count = relances_envoyees + 1
    encaissement.derniere_relance_le = datetime.now(timezone.utc)

    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_RELANCE_SOLDE",
        target_table="encaissements",
        target_id=str(encaissement.id),
        new_value={
            "numero_recu": encaissement.numero_recu,
            "email": email,
            "reste": round(reste, 2),
            "relance_numero": encaissement.relance_count,
        },
        ip_address=None,
    )
    await db.commit()

    # Relance WhatsApp, en doublon volontaire de l'email : deux canaux pour un
    # même rappel de solde. Contrairement à l'email ci-dessus, celle-ci n'est
    # PAS bloquante — un échec WhatsApp ne doit ni annuler la relance déjà
    # comptée ni renvoyer une erreur au caissier. Le `nonce` porte le numéro de
    # relance : sans lui, la dé-duplication (organisation, événement, entité,
    # canal, destinataire) avalerait en silence les relances 2 et 3.
    await _notify_paiement_whatsapp(
        db,
        background_tasks,
        encaissement=encaissement,
        tenant_id=tenant_id,
        event_type=PAYMENT_REMINDER,
        nonce=f"relance-{encaissement.relance_count}",
    )

    return {
        "detail": (
            f"Relance {encaissement.relance_count}/{MAX_RELANCES_PAR_RECU} envoyée à {email}"
        ),
        "email": email,
        "reste": round(reste, 2),
        "relance_count": encaissement.relance_count,
        "max_relances": MAX_RELANCES_PAR_RECU,
    }


@router.get("/{encaissement_id}", response_model=EncaissementResponse)
async def get_encaissement(
    encaissement_id: str,
    include: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    include_parts = {part.strip() for part in (include or "").split(",") if part.strip()}
    include_expert = "expert_comptable" in include_parts
    can_view_cancelled = await _user_has_permission(db, user, "view_cancelled_financial_operations")

    if include_expert:
        result = await db.execute(
            select(Encaissement, ExpertComptable)
            .options(selectinload(Encaissement.articles))
            .outerjoin(ExpertComptable, Encaissement.expert_comptable_id == ExpertComptable.id)
            .where(
                Encaissement.id == uid,
                Encaissement.organisation_id == tenant_id,
            )
        )
        row = result.first()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")
        enc, expert = row
        if (enc.statut_operation or "ACTIVE").upper() == "ANNULEE" and not can_view_cancelled:
            raise HTTPException(status_code=403, detail="Privilèges insuffisants (view_cancelled_financial_operations)")
        return await _encaissement_response(db, enc, expert)

    result = await db.execute(
        select(Encaissement).options(selectinload(Encaissement.articles)).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
        )
    )
    encaissement = result.scalar_one_or_none()
    if not encaissement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")
    if (encaissement.statut_operation or "ACTIVE").upper() == "ANNULEE" and not can_view_cancelled:
        raise HTTPException(status_code=403, detail="Privilèges insuffisants (view_cancelled_financial_operations)")
    return await _encaissement_response(db, encaissement)


@router.post("/{encaissement_id}/soft-delete", response_model=EncaissementResponse)
async def soft_delete_encaissement(
    encaissement_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(
        select(Encaissement).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
        ).with_for_update()
    )
    encaissement = result.scalar_one_or_none()
    if not encaissement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")

    old_value = {
        "is_deleted": encaissement.is_deleted,
        "deleted_at": encaissement.deleted_at.isoformat() if encaissement.deleted_at else None,
        "deleted_by": str(encaissement.deleted_by) if encaissement.deleted_by else None,
        "montant_paye": str(_clean_money(encaissement.montant_paye or 0)),
        "budget_poste_id": encaissement.budget_poste_id,
    }
    encaissement.is_deleted = True
    encaissement.deleted_at = datetime.now(timezone.utc)
    encaissement.deleted_by = user.id
    await _adjust_encaissement_budget_impact(db, encaissement=encaissement, tenant_id=tenant_id, direction=-1)
    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_SOFT_DELETED",
        target_table="encaissements",
        target_id=str(encaissement.id),
        old_value=old_value,
        new_value={
            "is_deleted": encaissement.is_deleted,
            "deleted_at": encaissement.deleted_at.isoformat() if encaissement.deleted_at else None,
            "deleted_by": str(encaissement.deleted_by),
            "financial_active_impact": "0.00",
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    await db.refresh(encaissement)
    return await _encaissement_response(db, encaissement)


@router.post("/{encaissement_id}/restore", response_model=EncaissementResponse)
async def restore_encaissement(
    encaissement_id: str,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(
        select(Encaissement).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(True),
        ).with_for_update()
    )
    encaissement = result.scalar_one_or_none()
    if not encaissement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")

    old_value = {
        "is_deleted": encaissement.is_deleted,
        "deleted_at": encaissement.deleted_at.isoformat() if encaissement.deleted_at else None,
        "deleted_by": str(encaissement.deleted_by) if encaissement.deleted_by else None,
        "montant_paye": str(_clean_money(encaissement.montant_paye or 0)),
        "budget_poste_id": encaissement.budget_poste_id,
    }
    encaissement.is_deleted = False
    encaissement.deleted_at = None
    encaissement.deleted_by = None
    await _adjust_encaissement_budget_impact(db, encaissement=encaissement, tenant_id=tenant_id, direction=1)
    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_RESTORED",
        target_table="encaissements",
        target_id=str(encaissement.id),
        old_value=old_value,
        new_value={
            "is_deleted": encaissement.is_deleted,
            "deleted_at": None,
            "deleted_by": None,
            "financial_active_impact": str(_clean_money(encaissement.montant_paye or 0)),
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    await db.refresh(encaissement)
    return await _encaissement_response(db, encaissement)


@router.post("/{encaissement_id}/cancel-proforma", response_model=EncaissementResponse)
async def cancel_proforma(
    encaissement_id: str,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(
        select(Encaissement).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
            Encaissement.est_proforma.is_(True),
            Encaissement.is_deleted.is_(False),
        )
    )
    encaissement = result.scalar_one_or_none()
    if not encaissement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pro forma de note de débit non trouvée")

    encaissement.is_deleted = True
    encaissement.deleted_at = datetime.now(timezone.utc)
    encaissement.deleted_by = user.id
    await db.commit()
    await db.refresh(encaissement)
    return await _encaissement_response(db, encaissement)


@router.post("/{encaissement_id}/annuler-reste", response_model=EncaissementResponse)
async def annuler_reste_encaissement(
    encaissement_id: str,
    payload: EncaissementCancelPayload,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Annule le reste dû d'une note partiellement payée (réclamation) : les versements restent."""
    if not await _user_has_permission(db, user, "cancel_encaissement"):
        raise HTTPException(status_code=403, detail="Privilèges insuffisants (cancel_encaissement)")
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")
    from app.services.notes_debit_remise import annuler_reste_du

    note = await annuler_reste_du(
        db,
        organisation_id=tenant_id,
        encaissement_id=uid,
        motif=payload.motif_annulation,
        user_id=user.id,
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(note)
    return await _encaissement_response(db, note)


@router.post("/{encaissement_id}/cancel-operation", response_model=EncaissementResponse)
async def cancel_encaissement_operation(
    encaissement_id: str,
    payload: EncaissementCancelPayload,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if not await _user_has_permission(db, user, "cancel_encaissement"):
        raise HTTPException(status_code=403, detail="Privilèges insuffisants (cancel_encaissement)")
    try:
        uid = uuid.UUID(encaissement_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(
        select(Encaissement).where(
            Encaissement.id == uid,
            Encaissement.organisation_id == tenant_id,
            Encaissement.is_deleted.is_(False),
            Encaissement.est_proforma.is_(False),
        ).with_for_update()
    )
    encaissement = result.scalar_one_or_none()
    if not encaissement:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Encaissement non trouvé")
    if (encaissement.statut_operation or "ACTIVE").upper() == "ANNULEE":
        raise HTTPException(status_code=400, detail="Cet encaissement est déjà annulé")
    if (getattr(encaissement, "nature_mouvement", "") or "").upper() == "FONDS_DE_TIERS":
        await assert_fonds_tiers_origin_can_be_cancelled(
            db,
            organisation_id=tenant_id,
            encaissement_id=encaissement.id,
        )
    if est_recette_a_identifier(encaissement):
        # Annuler la recette d'origine laisserait ses identifications sans
        # endroit où rendre l'argent si on les annulait ensuite.
        deja_identifiee = (
            await db.execute(
                select(PaymentHistory.id).where(
                    PaymentHistory.organisation_id == tenant_id,
                    PaymentHistory.identification_source_id == encaissement.id,
                    PaymentHistory.statut == "ACTIF",
                ).limit(1)
            )
        ).scalar_one_or_none()
        if deja_identifiee is not None:
            raise HTTPException(
                status_code=400,
                detail="Des encaissements sont tirés de cette recette à identifier : annulez-les d'abord.",
            )
        engagement = (
            await engagements_recettes(db, organisation_id=tenant_id, source_ids=[encaissement.id])
        ).get(encaissement.id)
        if engagement is not None and engagement.bloque > 0:
            raise HTTPException(
                status_code=400,
                detail="Un remboursement de cette recette est payé ou en cours : annulez-le d'abord.",
            )

    active_payments = (
        await db.execute(
            select(PaymentHistory)
            .where(
                PaymentHistory.encaissement_id == encaissement.id,
                PaymentHistory.organisation_id == tenant_id,
                PaymentHistory.statut == "ACTIF",
            )
            .order_by(PaymentHistory.created_at.asc())
        )
    ).scalars().all()
    payment_ids = [str(payment.id) for payment in active_payments]
    payment_ecriture_count = 0
    if payment_ids:
        payment_ecriture_count = int(
            (
                await db.execute(
                    select(func.count())
                    .select_from(ComptaEcriture)
                    .where(
                        ComptaEcriture.organisation_id == tenant_id,
                        ComptaEcriture.module_origine == "encaissements",
                        ComptaEcriture.type_origine == "payment_history",
                        ComptaEcriture.objet_origine_id.in_(payment_ids),
                    )
                )
            ).scalar_one()
            or 0
        )
    montant_paye = _clean_money(encaissement.montant_paye or 0)
    # Imputations portées par l'encaissement lui-même : elles viennent d'une
    # régularisation budgétaire, jamais d'un paiement. Elles doivent être
    # reprises que l'encaissement ait ou non des paiements actifs — sinon le
    # poste reste crédité d'un encaissement annulé.
    cancelled_persisted = await cancel_budget_imputations(
        db,
        organisation_id=tenant_id,
        encaissement_id=encaissement.id,
        user_id=user.id,
    )
    # Une note annulée ne doit plus rien : son reste dû quitte les arriérés.
    await annuler_reports_encaissement(
        db, organisation_id=tenant_id, encaissement_id=encaissement.id, user_id=user.id
    )
    if active_payments:
        for payment in active_payments:
            await cancel_encaissement_payment(
                db,
                organisation_id=tenant_id,
                payment_id=payment.id,
                motif_annulation=payload.motif_annulation.strip(),
                user_id=user.id,
                ip_address=get_request_ip(request),
            )
        if payment_ecriture_count == 0:
            await annuler_ecriture_operation(
                db,
                organisation_id=tenant_id,
                module_origine="encaissements",
                type_origine="encaissement",
                objet_origine_id=str(encaissement.id),
                motif=payload.motif_annulation.strip() or f"Annulation de l'encaissement {encaissement.numero_recu}",
                user_id=user.id,
            )
    else:
        if montant_paye > 0 and encaissement.canal == "CAISSE":
            caisse = await charger_caisse(
                db, tenant_id, encaissement.caisse_id, for_update=True, active=False
            )
            devise_note = encaissement.devise_perception or "USD"
            if montant_paye > solde_caisse(caisse, devise_note):
                raise HTTPException(
                    status_code=400,
                    detail="Solde caisse insuffisant pour neutraliser exactement cet encaissement.",
                )
            mouvementer(caisse, devise_note, -montant_paye)
        elif montant_paye > 0 and encaissement.compte_bancaire_id:
            res = await db.execute(
                select(CompteBancaire)
                .where(
                    CompteBancaire.id == encaissement.compte_bancaire_id,
                    CompteBancaire.organisation_id == tenant_id,
                )
                .with_for_update()
            )
            compte_bancaire = res.scalar_one_or_none()
            if compte_bancaire is None:
                raise HTTPException(status_code=400, detail="Compte de dépôt introuvable pour annuler cet encaissement")
            solde_courant = _clean_money(compte_bancaire.solde_actuel or 0)
            if montant_paye > solde_courant:
                raise HTTPException(
                    status_code=400,
                    detail="Solde bancaire insuffisant pour neutraliser exactement cet encaissement.",
                )
            compte_bancaire.solde_actuel = solde_courant - montant_paye
        if not cancelled_persisted and encaissement.budget_poste_id and montant_paye > 0:
            budget_res = await db.execute(
                select(BudgetPoste)
                .where(
                    BudgetPoste.id == encaissement.budget_poste_id,
                    BudgetPoste.organisation_id == tenant_id,
                )
                .with_for_update()
            )
            budget_poste = budget_res.scalar_one_or_none()
            if budget_poste is None:
                raise HTTPException(status_code=400, detail="Poste budgétaire introuvable pour annuler cet encaissement")
            montant_budget_execute = _clean_money(budget_poste.montant_paye or 0)
            if montant_paye > montant_budget_execute:
                raise HTTPException(
                    status_code=400,
                    detail="Exécution budgétaire insuffisante pour neutraliser exactement cet encaissement.",
                )
            budget_poste.montant_paye = montant_budget_execute - montant_paye
        await annuler_ecriture_operation(
            db,
            organisation_id=tenant_id,
            module_origine="encaissements",
            type_origine="encaissement",
            objet_origine_id=str(encaissement.id),
            motif=payload.motif_annulation.strip() or f"Annulation de l'encaissement {encaissement.numero_recu}",
            user_id=user.id,
        )
        encaissement.montant_paye = Decimal("0.00")
        encaissement.montant_percu = Decimal("0.00")
        encaissement.statut_paiement = "non_paye"

    previous_status = encaissement.statut_operation or "ACTIVE"
    encaissement.ancien_statut_operation = previous_status
    encaissement.statut_operation = "ANNULEE"
    encaissement.motif_annulation = payload.motif_annulation.strip()
    encaissement.annulee_le = datetime.now(timezone.utc)
    encaissement.annulee_par_id = user.id
    encaissement.annulation_ip = get_request_ip(request)
    if (getattr(encaissement, "nature_mouvement", "") or "BUDGETAIRE").upper() != "BUDGETAIRE":
        encaissement.hors_budget_status = "ANNULE"
    # Une note annulée ne laisse pas de créance au compte du membre.
    await db.flush()
    await synchroniser_creance_note(
        db, organisation_id=tenant_id, encaissement_id=encaissement.id, user_id=user.id
    )

    await log_action(
        db,
        user_id=user.id,
        action="ENCAISSEMENT_CANCELLED",
        target_table="encaissements",
        target_id=str(encaissement.id),
        old_value={"statut_operation": previous_status},
        new_value={
            "statut_operation": encaissement.statut_operation,
            "motif_annulation": encaissement.motif_annulation,
            "annulee_le": encaissement.annulee_le.isoformat() if encaissement.annulee_le else None,
            "montant_redebite": float(montant_paye),
        },
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await invalidate_report_summary_cache(tenant_id)
    await db.refresh(encaissement)
    return await _encaissement_response(db, encaissement)
