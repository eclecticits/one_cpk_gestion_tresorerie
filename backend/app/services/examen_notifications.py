"""Examen : prévenir l'examinateur, et le relancer une fois.

Toute pièce soumise à l'examen — réquisition seule, remboursement de
transport, groupe de réquisitions — prévient l'examinateur par e-mail et par
WhatsApp. Sans validation ni rejet 24 heures ouvrées plus tard (le week-end ne
compte pas), une relance unique part, avec la « Copie de la relance ».

Les destinataires se choisissent dans les Paramètres, comme les autres listes
de notification : « Destinataires de l'examen » (e-mails, numéros WhatsApp). Repli
e-mail sur « Email rapporteur (validation 1) », qui recevait déjà ces
soumissions. La copie de la relance a ses propres champs.

Une relance, c'est un message par passage, pas un par pièce : dix demandes en
retard font un seul message qui les liste. La colonne
`requisitions.examen_relance_le` est posée AVANT l'envoi, par un UPDATE
conditionnel : deux passages concurrents ne relancent pas deux fois, et une
relance qui échoue n'est pas retentée en boucle.

Rien ici ne lève : une notification ratée ne doit jamais faire échouer la
soumission qui l'a déclenchée.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings as app_settings
from app.models.dossier_requisition import DossierRequisition
from app.models.organisation import Organisation
from app.models.remboursement_transport import RemboursementTransport
from app.models.requisition import Requisition
from app.models.service import Service
from app.models.user import User
from app.services.email_config import resolve_smtp_config
from app.services.mailer import (
    _tenant_portal_url,
    normalize_email_list,
    send_in_thread,
    send_requisition_workflow_email,
)
from app.services.notifications import events
from app.services.notifications.phone import normalize_phone, normalize_phone_list
from app.services.notifications.service import Recipient, notify_whatsapp
from app.services.notifications.settings_loader import load_whatsapp_settings
from app.services.system_settings_service import get_system_settings

logger = logging.getLogger("onec_cpk_api.examen_notifications")

#: Délai avant la relance, compté en heures ouvrées (lundi–vendredi).
DELAI_RELANCE = timedelta(hours=24)

ENTITY_REQUISITION = "requisition"
ENTITY_DOSSIER = "dossier_requisition"
ENTITY_RELANCE = "examen_relance"



def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _fuseau() -> ZoneInfo:
    try:
        return ZoneInfo((app_settings.weekly_report_timezone or "UTC").strip() or "UTC")
    except Exception:
        return ZoneInfo("UTC")


# ── Délai ouvré ──────────────────────────────────────────────────────────────


def echeance_ouvree(depart: datetime, delai: timedelta = DELAI_RELANCE, fuseau: ZoneInfo | None = None) -> datetime:
    """`depart` + `delai`, sans compter le samedi ni le dimanche.

    Le calendrier est celui de l'organisation (fuseau du déploiement) : une
    soumission du vendredi 17 h est relancée le lundi 17 h ; une soumission du
    samedi, le mardi 0 h — son délai commence le lundi.
    """
    fuseau = fuseau or _fuseau()
    if depart.tzinfo is None:
        depart = depart.replace(tzinfo=timezone.utc)
    t = depart.astimezone(fuseau)
    reste = delai
    while reste > timedelta(0):
        if t.weekday() >= 5:
            lundi = (t + timedelta(days=7 - t.weekday())).date()
            t = datetime(lundi.year, lundi.month, lundi.day, tzinfo=fuseau)
            continue
        lendemain = (t + timedelta(days=1)).date()
        minuit = datetime(lendemain.year, lendemain.month, lendemain.day, tzinfo=fuseau)
        pas = min(reste, minuit - t)
        t = t + pas
        reste -= pas
    return t.astimezone(timezone.utc)


# ── Destinataire ─────────────────────────────────────────────────────────────


@dataclass
class Examinateur:
    """Les destinataires choisis dans les Paramètres, tels qu'ils seront servis."""

    emails: list[str] = field(default_factory=list)
    telephones: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.emails or self.telephones)


def destinataires_examen(ns) -> Examinateur:
    """Destinataires des soumissions à l'examen : les champs des Paramètres.

    Choisis à la main, comme les autres listes de notification — l'application
    ne les déduit d'aucune fiche. Repli e-mail sur « Email rapporteur
    (validation 1) », l'adresse qui recevait déjà ces soumissions.
    """
    emails = normalize_email_list(getattr(ns, "examen_destinataire_emails", "") if ns else "")
    if not emails:
        repli = (getattr(ns, "email_validation_1", "") or "").strip() if ns else ""
        emails = [repli] if repli else []
    telephones = normalize_phone_list(getattr(ns, "examen_destinataire_whatsapp", "") if ns else "")
    return Examinateur(emails=emails, telephones=telephones)


def _sans_l_acteur(examinateur: Examinateur, acteur: User | None) -> Examinateur:
    """Celui qui soumet ne se prévient pas lui-même."""
    if acteur is None:
        return examinateur
    # L'acteur est souvent l'utilisateur de la session (`AuthUser`), qui ne
    # porte ni téléphone ni nom complet : tout se lit avec getattr.
    email = (getattr(acteur, "email", "") or "").strip().lower()
    telephone = normalize_phone(getattr(acteur, "telephone", None)) or ""
    return Examinateur(
        emails=[e for e in examinateur.emails if e.lower() != email],
        telephones=[t for t in examinateur.telephones if not telephone or t != telephone],
    )


# ── Mise en forme ────────────────────────────────────────────────────────────


def _montant(value) -> str:
    try:
        return f"{float(value or 0):,.2f}".replace(",", " ").replace(".", ",")
    except (TypeError, ValueError):
        return "0,00"


def _date_locale(value: datetime | None, *, heure: bool = True) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_fuseau()).strftime("%d/%m/%Y %H:%M" if heure else "%d/%m/%Y")


def _nom(user: User | None) -> str:
    if user is None:
        return ""
    return " ".join(filter(None, [getattr(user, "prenom", None), getattr(user, "nom", None)])) or getattr(user, "email", "") or ""


def lien_examen(organisation_slug: str | None) -> str:
    portail = _tenant_portal_url(organisation_slug)
    return portail.replace("/login", "/validation/examens") if portail else ""


@dataclass
class Piece:
    """Ce qu'un message dit d'une pièce soumise."""

    nature: str
    reference: str
    objet: str = ""
    montant: float = 0.0
    devise: str = "USD"
    service: str = ""
    demandeur: str = ""
    soumise_le: datetime | None = None
    lignes_detail: list[str] = field(default_factory=list)

    def ligne(self) -> str:
        bout = f"{self.nature} {self.reference}"
        if self.objet:
            bout += f" — {self.objet}"
        bout += f" — {_montant(self.montant)} {self.devise}"
        if self.soumise_le:
            bout += f" (soumise le {_date_locale(self.soumise_le)})"
        return bout


async def piece_depuis_requisition(db: AsyncSession, req: Requisition) -> Piece:
    nature = "Réquisition"
    reference = req.numero_requisition or str(req.id)
    if (req.type_requisition or "") == "remboursement_transport":
        nature = "Remboursement de transport"
        numero = await db.scalar(
            select(RemboursementTransport.numero_remboursement)
            .where(RemboursementTransport.requisition_id == req.id)
            .limit(1)
        )
        if numero:
            reference = numero
    service = ""
    if req.service_id:
        service = await db.scalar(select(Service.libelle).where(Service.id == req.service_id)) or ""
    demandeur = ""
    if req.created_by:
        demandeur = _nom(await db.scalar(select(User).where(User.id == req.created_by)))
    return Piece(
        nature=nature,
        reference=reference,
        objet=req.objet or "",
        montant=float(req.montant_total or 0),
        devise=req.devise or "USD",
        service=service,
        demandeur=demandeur,
        soumise_le=req.examen_soumis_le,
    )


# ── Envoi ────────────────────────────────────────────────────────────────────


async def _organisation(db: AsyncSession, organisation_id: int) -> tuple[str, str | None]:
    row = (
        await db.execute(
            select(Organisation.nom, Organisation.slug).where(Organisation.id == organisation_id).limit(1)
        )
    ).one_or_none()
    return (row[0] or "", row[1]) if row else ("", None)


async def _envoyer(
    db: AsyncSession,
    background_tasks,
    *,
    organisation_id: int,
    examinateur: Examinateur,
    event_type: str,
    entity_type: str,
    entity_id: str,
    variables: dict,
    sujet: str,
    titre: str,
    body_lines: list[str],
    copies_emails: str = "",
    copies_whatsapp: str = "",
    official_pdf_path: str | None = None,
    attachment_paths: list[str] | None = None,
    nonce: str = "",
) -> None:
    org_name, org_slug = await _organisation(db, organisation_id)
    ns = await get_system_settings(db, organisation_id)

    # WhatsApp : l'examinateur, puis les copies (relance seulement).
    try:
        wa_settings = await load_whatsapp_settings(db, organisation_id, org_name)
        if wa_settings.accepts(event_type):
            recipients: list[Recipient] = []
            vus: set[str] = set()
            for numero in examinateur.telephones:
                if numero not in vus:
                    vus.add(numero)
                    recipients.append(Recipient(phone=numero, name="", role="Examen"))
            for numero in normalize_phone_list(copies_whatsapp):
                if numero not in vus:
                    vus.add(numero)
                    recipients.append(Recipient(phone=numero, name="", role="Copie de la relance"))
            if recipients:
                await notify_whatsapp(
                    db,
                    background_tasks,
                    organisation_id=organisation_id,
                    event_type=event_type,
                    entity_type=entity_type,
                    entity_id=entity_id,
                    recipients=recipients,
                    variables={**variables, "organisation": org_name},
                    settings=wa_settings,
                    nonce=nonce,
                )
    except Exception:
        logger.exception("examen.whatsapp_failed event=%s entity=%s", event_type, entity_id)

    # E-mail : l'examinateur en « À », les copies en « Cc ».
    try:
        smtp_cfg = resolve_smtp_config(ns)
        if smtp_cfg is None:
            return
        a_qui = list(examinateur.emails)
        deja = {e.lower() for e in a_qui}
        cc = [e for e in normalize_email_list(copies_emails) if e.lower() not in deja]
        if not a_qui and cc:
            a_qui = [cc.pop(0)]
        if not a_qui:
            return
        to = ", ".join(a_qui)
        kwargs = dict(
            smtp_host=smtp_cfg.host,
            smtp_port=smtp_cfg.port,
            smtp_user=smtp_cfg.user,
            smtp_password=smtp_cfg.password,
            sender=smtp_cfg.sender,
            recipient=to,
            cc_emails=", ".join(cc) or None,
            subject=sujet,
            title=titre,
            body_lines=body_lines,
            brand_name="ONEC",
            organisation_name=org_name,
            organisation_slug=org_slug,
            official_pdf_path=official_pdf_path,
            attachment_paths=attachment_paths,
        )
        if background_tasks is not None:
            background_tasks.add_task(send_requisition_workflow_email, **kwargs)
        else:
            await send_in_thread(send_requisition_workflow_email, **kwargs)
    except Exception:
        logger.exception("examen.email_failed event=%s entity=%s", event_type, entity_id)


async def notifier_soumission(
    db: AsyncSession,
    background_tasks,
    *,
    organisation_id: int,
    pieces: list[Piece],
    entity_type: str,
    entity_id: str,
    acteur: User | None = None,
    groupe_reference: str | None = None,
    motif_rejet_precedent: str | None = None,
    official_pdf_path: str | None = None,
    attachment_paths: list[str] | None = None,
) -> None:
    """Prévient l'examinateur d'une soumission. À appeler après le commit."""
    try:
        if not pieces:
            return
        ns = await get_system_settings(db, organisation_id)
        examinateur = _sans_l_acteur(destinataires_examen(ns), acteur)
        if not examinateur:
            logger.info("examen.sans_destinataire org=%s entity=%s", organisation_id, entity_id)
            return

        _, org_slug = await _organisation(db, organisation_id)
        lien = lien_examen(org_slug)
        premiere = pieces[0]
        groupe = groupe_reference is not None
        if groupe:
            nature = "Groupe de réquisitions"
            reference = groupe_reference
            devises = {p.devise for p in pieces}
            devise = devises.pop() if len(devises) == 1 else "USD"
            montant = sum(p.montant for p in pieces)
            objet = f"{len(pieces)} pièce(s)"
        else:
            nature, reference, devise, montant, objet = (
                premiere.nature, premiere.reference, premiere.devise, premiere.montant, premiere.objet
            )
        resoumission = (
            f"Pièce resoumise après rejet. Motif du rejet : {motif_rejet_precedent.strip()}"
            if (motif_rejet_precedent or "").strip()
            else ""
        )
        soumise = _date_locale(premiere.soumise_le or _utcnow())
        liste = "\n".join(f"▸ {p.ligne()}" for p in pieces) if groupe else ""
        salutation = "Bonjour,"

        variables = {
            "salutation": salutation,
            "reference": reference,
            "nature": nature,
            "motif": objet,
            "montant": _montant(montant),
            "devise": devise,
            "service": premiere.service if not groupe else ", ".join(sorted({p.service for p in pieces if p.service})),
            "demandeur": premiere.demandeur,
            "date": soumise,
            "resoumission": resoumission,
            "liste": liste,
            "lien": lien,
        }
        body = [
            salutation,
            f"Une pièce vient d'être soumise à votre examen : {nature.lower()} {reference}.",
        ]
        if resoumission:
            body.append(resoumission)
        body += [
            f"Objet : {objet or '-'}",
            f"Montant : {_montant(montant)} {devise}",
            f"Service : {variables['service'] or '-'}",
            f"Demandeur : {premiere.demandeur or '-'}",
            f"Soumise le : {soumise}",
        ]
        if groupe:
            body.append("Pièces du groupe :")
            body += [f"- {p.ligne()}" for p in pieces]
        body.append("Sans validation ni rejet sous 24 heures ouvrées, une relance vous sera adressée.")
        if lien:
            body.append(f"Examiner : {lien}")

        sujet_nature = "Groupe de réquisitions soumis" if groupe else (
            "Remboursement transport soumis" if premiere.nature.startswith("Remboursement") else "Réquisition soumise"
        )
        await _envoyer(
            db,
            background_tasks,
            organisation_id=organisation_id,
            examinateur=examinateur,
            event_type=events.EXAMEN_SOUMISSION,
            entity_type=entity_type,
            entity_id=entity_id,
            variables=variables,
            sujet=f"{sujet_nature} à l'examen - {reference}",
            titre=f"{sujet_nature} à l'examen",
            body_lines=body,
            official_pdf_path=official_pdf_path,
            attachment_paths=attachment_paths,
            # Une resoumission est un nouvel envoi : sans nonce, le journal
            # WhatsApp la prendrait pour un doublon de la première.
            nonce=(premiere.soumise_le or _utcnow()).isoformat(),
        )
    except Exception:
        logger.exception("examen.soumission_failed org=%s entity=%s", organisation_id, entity_id)


# ── Relance ──────────────────────────────────────────────────────────────────


async def pieces_a_relancer(db: AsyncSession, organisation_id: int, now: datetime | None = None) -> list[Requisition]:
    """Pièces en examen dont les 24 h ouvrées sont écoulées et pas encore relancées."""
    now = now or _utcnow()
    candidates = (
        await db.execute(
            select(Requisition).where(
                Requisition.organisation_id == organisation_id,
                Requisition.examen_status == "EN_EXAMEN",
                Requisition.examen_soumis_le.is_not(None),
                Requisition.examen_relance_le.is_(None),
                Requisition.is_deleted.is_(False),
                # Pré-filtre large : 24 h ouvrées ne tiennent jamais en moins
                # de 24 h calendaires.
                Requisition.examen_soumis_le <= now - DELAI_RELANCE,
            )
        )
    ).scalars().all()
    fuseau = _fuseau()
    return [r for r in candidates if echeance_ouvree(r.examen_soumis_le, fuseau=fuseau) <= now]


async def relancer_examens(
    db: AsyncSession, organisation_id: int, now: datetime | None = None, background_tasks=None
) -> int:
    """Une relance unique par pièce, un seul message par passage. Renvoie le nombre de pièces relancées."""
    now = now or _utcnow()
    dues = await pieces_a_relancer(db, organisation_id, now)
    if not dues:
        return 0
    # Verrou d'abord : seules les pièces dont ce passage a posé la date partent.
    reclamees = (
        await db.execute(
            update(Requisition)
            .where(
                Requisition.id.in_([r.id for r in dues]),
                Requisition.examen_relance_le.is_(None),
                Requisition.examen_status == "EN_EXAMEN",
            )
            .values(examen_relance_le=now)
            .returning(Requisition.id)
        )
    ).scalars().all()
    await db.commit()
    if not reclamees:
        return 0

    try:
        reqs = (
            await db.execute(select(Requisition).where(Requisition.id.in_(reclamees)))
        ).scalars().all()
        ns = await get_system_settings(db, organisation_id)
        examinateur = destinataires_examen(ns)
        copies_emails = getattr(ns, "examen_relance_copie_emails", "") if ns else ""
        copies_whatsapp = getattr(ns, "examen_relance_copie_whatsapp", "") if ns else ""
        if not examinateur and not (copies_emails or copies_whatsapp):
            logger.info("examen.relance_sans_destinataire org=%s", organisation_id)
            return len(reclamees)

        # Un groupe se relance comme il a été soumis : une ligne, ses pièces dessous.
        dossiers: dict[object, list[Requisition]] = {}
        seules: list[Requisition] = []
        for r in sorted(reqs, key=lambda x: (x.examen_soumis_le or now)):
            (dossiers.setdefault(r.dossier_id, []) if r.dossier_id else seules).append(r)
        lignes: list[str] = []
        for r in seules:
            lignes.append((await piece_depuis_requisition(db, r)).ligne())
        if dossiers:
            refs = dict(
                (
                    await db.execute(
                        select(DossierRequisition.id, DossierRequisition.reference).where(
                            DossierRequisition.id.in_(list(dossiers))
                        )
                    )
                ).all()
            )
            for dossier_id, membres in dossiers.items():
                total = sum(float(m.montant_total or 0) for m in membres)
                lignes.append(
                    f"Groupe de réquisitions {refs.get(dossier_id, '')} — {len(membres)} pièce(s) — "
                    f"{_montant(total)} {membres[0].devise or 'USD'} "
                    f"(soumis le {_date_locale(membres[0].examen_soumis_le)})"
                )

        _, org_slug = await _organisation(db, organisation_id)
        lien = lien_examen(org_slug)
        salutation = "Bonjour,"
        reference = f"{len(lignes)} pièce(s) en attente"
        body = [
            salutation,
            "Les pièces ci-dessous attendent votre examen depuis plus de 24 heures ouvrées, sans validation ni rejet :",
            *[f"- {l}" for l in lignes],
            "Merci de les examiner sans attendre. Ce message est l'unique relance.",
        ]
        if lien:
            body.append(f"Examiner : {lien}")
        await _envoyer(
            db,
            background_tasks,
            organisation_id=organisation_id,
            examinateur=examinateur,
            event_type=events.EXAMEN_RELANCE,
            entity_type=ENTITY_RELANCE,
            entity_id=now.isoformat(),
            variables={
                "salutation": salutation,
                "reference": reference,
                "liste": "\n".join(f"▸ {l}" for l in lignes),
                "lien": lien,
                "date": _date_locale(now),
            },
            sujet=f"Relance : examen en attente - {reference}",
            titre="Examen en attente",
            body_lines=body,
            copies_emails=copies_emails,
            copies_whatsapp=copies_whatsapp,
        )
    except Exception:
        logger.exception("examen.relance_failed org=%s", organisation_id)
    return len(reclamees)


async def run_relances_examen(session_factory=None) -> int:
    """Tâche planifiée (toutes les heures) : la relance unique de chaque organisation."""
    from app.core.tenant_context import set_current_tenant_id

    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal

    total = 0
    async with session_factory() as db:
        locked = await db.scalar(text("SELECT pg_try_advisory_lock(hashtext('examen_relance'))"))
        if not locked:
            logger.info("Relances d'examen : un autre processus tient le verrou.")
            return 0
        try:
            org_ids = (await db.execute(select(Organisation.id).order_by(Organisation.id))).scalars().all()
            for org_id in org_ids:
                try:
                    set_current_tenant_id(org_id)
                    total += await relancer_examens(db, org_id)
                except Exception:
                    await db.rollback()
                    logger.exception("Relances d'examen en échec pour organisation_id=%s", org_id)
                finally:
                    set_current_tenant_id(None)
        finally:
            await db.execute(text("SELECT pg_advisory_unlock(hashtext('examen_relance'))"))
            await db.commit()
    if total:
        logger.info("Relances d'examen : %s pièce(s) relancée(s)", total)
    return total
