from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class RemboursementTransport(Base):
    __tablename__ = "remboursements_transport"
    __table_args__ = (
        UniqueConstraint("organisation_id", "numero_remboursement", name="uq_remboursements_transport_org_numero"),
        UniqueConstraint("organisation_id", "reference_numero", name="uq_remboursements_transport_org_reference"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    numero_remboursement: Mapped[str] = mapped_column(String(50), nullable=False)
    reference_numero: Mapped[str | None] = mapped_column(String(50), nullable=True)
    instance: Mapped[str] = mapped_column(String(100), nullable=False)
    type_reunion: Mapped[str] = mapped_column(String(30), nullable=False)
    nature_reunion: Mapped[str] = mapped_column(String(200), nullable=False)
    nature_travail: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    lieu: Mapped[str] = mapped_column(String(200), nullable=False)
    date_reunion: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    heure_debut: Mapped[str | None] = mapped_column(String(20), nullable=True)
    heure_fin: Mapped[str | None] = mapped_column(String(20), nullable=True)
    montant_total: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    #: Réquisition PROPRE de la réunion (mode REQUISITION_PROPRE). Une réunion
    #: imputée sur une autre réquisition laisse ce champ vide : la réquisition
    #: qui la finance se lit dans `imputations_reunion`.
    requisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requisitions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    #: REQUISITION_PROPRE (historique) ou IMPUTATION (reliquat d'une réquisition existante).
    mode_financement: Mapped[str] = mapped_column(
        String(20), nullable=False, default="REQUISITION_PROPRE", server_default="REQUISITION_PROPRE"
    )
    #: Service et poste de la réunion, connus sans passer par une réquisition.
    service_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("services.id", ondelete="SET NULL"), nullable=True, index=True
    )
    budget_poste_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("budget_postes.id", ondelete="SET NULL"), nullable=True
    )
    devise: Mapped[str] = mapped_column(String(3), nullable=False, default="USD", server_default="USD")
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    trans_titre_officiel_hist: Mapped[str | None] = mapped_column(String(200), nullable=True)
    trans_label_gauche_hist: Mapped[str | None] = mapped_column(String(200), nullable=True)
    trans_nom_gauche_hist: Mapped[str | None] = mapped_column(String(200), nullable=True)
    trans_label_droite_hist: Mapped[str | None] = mapped_column(String(200), nullable=True)
    trans_nom_droite_hist: Mapped[str | None] = mapped_column(String(200), nullable=True)
    signataire_g_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    signataire_g_nom: Mapped[str | None] = mapped_column(String(200), nullable=True)
    signataire_d_label: Mapped[str | None] = mapped_column(String(200), nullable=True)
    signataire_d_nom: Mapped[str | None] = mapped_column(String(200), nullable=True)
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class ParticipantTransport(Base):
    __tablename__ = "participants_transport"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    remboursement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("remboursements_transport.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    nom: Mapped[str] = mapped_column(String(200), nullable=False)
    titre_fonction: Mapped[str] = mapped_column(String(200), nullable=False)
    montant: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    type_participant: Mapped[str] = mapped_column(String(20), nullable=False)
    expert_comptable_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("experts_comptables.id", ondelete="SET NULL"),
        nullable=True,
    )
    # Rang d'impression choisi à la saisie ; absent sur les remboursements
    # antérieurs, classés alors par fonction.
    ordre: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class RemboursementTransportBrouillon(Base):
    """Remboursement en préparation, avant la réunion ou avant d'en connaître
    les montants. Il ne prend ni numéro REM ni réquisition : ceux-ci ne naissent
    qu'à la finalisation, qui supprime le brouillon. Le contenu est celui du
    formulaire, tel quel, pour qu'un membre du service puisse le reprendre."""

    __tablename__ = "remboursements_transport_brouillons"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    service_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("services.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    contenu: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    updated_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


#: Statuts d'une imputation qui occupent le reliquat de la réquisition.
IMPUTATION_STATUTS_ACTIFS = ("PROPOSEE", "AUTORISEE")


class ImputationReunion(Base):
    """Réunion financée sur le reliquat d'une réquisition existante.

    PROPOSEE : le service l'a demandée ; le montant est réservé sur le reliquat.
    AUTORISEE : le demandeur de la réquisition l'a acceptée ; elle est devenue
    une tranche (`ordre_decaissement_id`), dont le statut dit si elle est payée.
    REFUSEE (par le demandeur), RETIREE (par le service, avant décision) et
    ANNULEE (tranche annulée avant paiement) rendent le montant au reliquat.
    Une imputation n'est jamais supprimée : la table est le journal.
    """

    __tablename__ = "imputations_reunion"
    __table_args__ = (
        CheckConstraint("montant > 0", name="ck_imputations_reunion_montant_positif"),
        CheckConstraint(
            "statut IN ('PROPOSEE', 'AUTORISEE', 'REFUSEE', 'RETIREE', 'ANNULEE')",
            name="ck_imputations_reunion_statut",
        ),
        CheckConstraint(
            "(statut = 'AUTORISEE') = (ordre_decaissement_id IS NOT NULL) OR statut = 'ANNULEE'",
            name="ck_imputations_reunion_ordre",
        ),
        Index(
            "uq_imputations_reunion_active",
            "remboursement_id",
            unique=True,
            postgresql_where=text("statut IN ('PROPOSEE', 'AUTORISEE')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    remboursement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("remboursements_transport.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requisitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    budget_poste_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("budget_postes.id", ondelete="RESTRICT"), nullable=False
    )
    montant: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="PROPOSEE", server_default="PROPOSEE")
    ordre_decaissement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ordres_decaissement.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    #: Vrai si c'est cette autorisation qui a fait passer la réquisition en
    #: décaissement progressif.
    bascule_progressif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    proposee_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    proposee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    decidee_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    decidee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Motif du refus, du retrait ou de l'annulation.
    motif: Mapped[str | None] = mapped_column(Text, nullable=True)
