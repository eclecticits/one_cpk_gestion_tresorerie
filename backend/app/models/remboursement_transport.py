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
    #: Dotation de l'unité qui a autorisé la réunion d'office ; vide quand
    #: c'est le demandeur qui a décidé.
    dotation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("dotations_reunion.id", ondelete="RESTRICT"), nullable=True, index=True
    )


DOTATION_STATUTS = ("ACTIVE", "RETIREE", "CLOTUREE")


class DotationReunion(Base):
    """Plafond qu'un demandeur réserve, sur sa réquisition, aux réunions d'une
    unité opérationnelle pour un poste budgétaire.

    Une réunion de l'unité qui tient dans le restant (montant moins réunions
    autorisées sur la dotation) devient une tranche autorisée d'office, au nom
    du demandeur : la réquisition est déjà approuvée, il n'y a pas d'examen.
    Au-delà, la réunion est proposée au demandeur comme les autres.

    Le restant est réservé sur le poste : ni une tranche saisie à la main ni
    une autre unité ne peuvent le consommer. RETIREE (par le demandeur) et
    CLOTUREE (clôture du reliquat) libèrent le restant ; ce qui a été consommé
    reste attaché à la dotation.
    """

    __tablename__ = "dotations_reunion"
    __table_args__ = (
        CheckConstraint("montant > 0", name="ck_dotations_reunion_montant_positif"),
        CheckConstraint("statut IN ('ACTIVE', 'RETIREE', 'CLOTUREE')", name="ck_dotations_reunion_statut"),
        Index(
            "uq_dotations_reunion_active",
            "requisition_id",
            "service_id",
            "budget_poste_id",
            unique=True,
            postgresql_where=text("statut = 'ACTIVE'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    requisition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requisitions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    service_id: Mapped[int] = mapped_column(Integer, ForeignKey("services.id", ondelete="RESTRICT"), nullable=False)
    budget_poste_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("budget_postes.id", ondelete="RESTRICT"), nullable=False
    )
    montant: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    devise: Mapped[str] = mapped_column(String(3), nullable=False)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", server_default="ACTIVE")
    creee_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    creee_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    modifiee_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    modifiee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Motif du retrait.
    motif: Mapped[str | None] = mapped_column(Text, nullable=True)
