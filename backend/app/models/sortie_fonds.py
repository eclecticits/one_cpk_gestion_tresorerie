from __future__ import annotations

import uuid
from datetime import datetime, timezone

from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, DateTime, Index, Numeric, String, Text, Integer, ForeignKey, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SortieFonds(Base):
    __tablename__ = "sorties_fonds"
    __table_args__ = (
        # Couvre GET /sorties-fonds : filtre organisation_id systématique, tri
        # par défaut sur date_paiement desc, et les agrégats de reports.py
        # (sum(montant_paye) par période). date_paiement n'avait aucun index.
        Index(
            "ix_sorties_fonds_org_date_paiement",
            "organisation_id",
            "date_paiement",
        ),
        CheckConstraint(
            "canal IN ('CAISSE','BANQUE')",
            name="ck_sorties_fonds_canal",
        ),
        CheckConstraint(
            "devise IN ('USD','CDF')",
            name="ck_sorties_fonds_devise",
        ),
        CheckConstraint(
            "(canal = 'BANQUE' AND compte_bancaire_id IS NOT NULL) OR (canal = 'CAISSE')",
            name="ck_sorties_fonds_compte_bancaire",
        ),
        CheckConstraint(
            "(statut = 'BROUILLON' AND montant_paye >= 0) OR montant_paye > 0",
            name="ck_sorties_fonds_montant_paye_positif",
        ),
        UniqueConstraint("organisation_id", "reference_numero", name="uq_sorties_fonds_org_reference_numero"),
        UniqueConstraint("organisation_id", "idempotency_key", name="uq_sorties_fonds_org_idempotency_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type_sortie: Mapped[str] = mapped_column(String(50), nullable=False)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # Caisse touchée par l'opération (cf. `app.services.caisses`). Vide pour une
    # opération purement bancaire.
    caisse_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("caisse_centrale.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    requisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("requisitions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Quelle ligne ce décaissement a payée. Facultatif : `NULL` signifie que la
    # sortie couvre la réquisition entière — la forme de toutes les sorties
    # antérieures au lien, qu'aucune reprise ne peut rattacher après coup.
    ligne_requisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("lignes_requisition.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rubrique_code: Mapped[str | None] = mapped_column(String(50), nullable=True)
    budget_poste_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("budget_postes.id"),
        nullable=True,
        index=True,
    )
    budget_poste_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    budget_poste_libelle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    service_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("services.id"),
        nullable=True,
        index=True,
    )

    montant_paye: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False, default=0)
    date_paiement: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mode_paiement: Mapped[str] = mapped_column(String(50), nullable=False)
    reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    devise: Mapped[str] = mapped_column(String(3), nullable=False, default="USD")
    canal: Mapped[str] = mapped_column(String(10), nullable=False, default="CAISSE")
    compte_bancaire_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("comptes_bancaires.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reference_numero: Mapped[str | None] = mapped_column(String(50), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    idempotency_payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pdf_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    nature_mouvement: Mapped[str] = mapped_column(String(40), nullable=False, default="BUDGETAIRE", index=True)
    impact_budgetaire: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    hors_budget_status: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    fonds_tiers_operation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("fonds_tiers_operations.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    #: Recette à identifier que cette sortie rend à qui l'avait versée.
    recette_a_identifier_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encaissements.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="VALIDE")
    statut_comptabilisation: Mapped[str] = mapped_column(String(40), nullable=False, default="NON_COMPTABILISEE", index=True)
    message_comptabilisation: Mapped[str | None] = mapped_column(Text, nullable=True)
    motif_annulation: Mapped[str | None] = mapped_column(Text, nullable=True)
    annulee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    annulee_par_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    annulation_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ancien_statut: Mapped[str | None] = mapped_column(String(20), nullable=True)

    exchange_rate_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)

    motif: Mapped[str] = mapped_column(Text, nullable=False)
    beneficiaire: Mapped[str] = mapped_column(String(200), nullable=False)
    piece_justificative: Mapped[str | None] = mapped_column(String(200), nullable=True)
    commentaire: Mapped[str | None] = mapped_column(Text, nullable=True)
    annexes: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)

    # ── Bénéficiaire identifié ───────────────────────────────────────────────
    # `beneficiaire` reste le nom figé, imprimé sur le bon. Ces colonnes disent
    # QUI il est — expert-comptable, personnel ou personne externe — et comment
    # le joindre. Le contact est recopié au paiement : si la fiche change plus
    # tard, la sortie garde l'adresse à laquelle le message est réellement parti.
    #: EXPERT | PERSONNEL | UTILISATEUR | EXTERNE ; NULL pour les sorties antérieures.
    beneficiaire_type: Mapped[str | None] = mapped_column(String(20), nullable=True)
    beneficiaire_expert_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("experts_comptables.id", ondelete="SET NULL"),
        nullable=True,
    )
    beneficiaire_employe_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("hr_employees.id", ondelete="SET NULL"),
        nullable=True,
    )
    beneficiaire_externe_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("beneficiaires_externes.id", ondelete="SET NULL"),
        nullable=True,
    )
    beneficiaire_utilisateur_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    beneficiaire_email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    beneficiaire_telephone: Mapped[str | None] = mapped_column(String(50), nullable=True)

    # ── Justificatif attendu après le décaissement ──────────────────────────
    #: NON_REQUIS | ATTENDU | RECU | DISPENSE. « En retard » n'est pas stocké :
    #: il se lit de l'échéance, et ne peut donc pas rester faux.
    justificatif_statut: Mapped[str] = mapped_column(String(20), nullable=False, default="NON_REQUIS")
    #: Délai annoncé au bénéficiaire (48 h après le décaissement).
    justificatif_echeance: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Relance unique, avec les autorités en copie. Posée avant l'envoi : c'est
    #: elle qui garantit qu'un second passage du planificateur ne relance pas.
    justificatif_relance_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: Toutes relances confondues — l'automatique et celles du caissier, qui
    #: peut relancer à tout moment tant que la pièce est attendue.
    justificatif_derniere_relance_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    justificatif_nb_relances: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    justificatif_recu_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    justificatif_recu_par_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    #: Fichiers scannés par le caissier, distincts des annexes jointes au paiement.
    justificatif_pieces: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    justificatif_motif_dispense: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    # Personne qui a PROGRAMMÉ la sortie directe (le « demandeur »), distincte du
    # caissier (created_by) qui exécute le paiement. Repris de l'ordre de
    # décaissement à l'exécution.
    programme_par_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    is_reconciled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    #: Projet d'une sortie SANS réquisition (facultatif). Une sortie liée à
    #: une réquisition prend celui de la réquisition.
    project_activity_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("projets_activites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconciled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    bank_statement_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)

    service: Mapped["Service | None"] = relationship("Service", back_populates="sorties_fonds")
    compte_bancaire = relationship("CompteBancaire", back_populates="sorties_fonds")
    fonds_tiers_operation = relationship("FondsTiersOperation")
    organisation: Mapped["Organisation"] = relationship("Organisation")
