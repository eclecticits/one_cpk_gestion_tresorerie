from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Numeric, String, Text, Integer, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Encaissement(Base):
    __tablename__ = "encaissements"
    __table_args__ = (
        UniqueConstraint("organisation_id", "numero_recu", name="uq_encaissements_org_numero"),
        # date_encaissement n'avait aucun index alors que c'est la colonne de tri
        # par défaut de GET /encaissements et le champ des filtres date_debut/
        # date_fin : chaque listage triait en mémoire l'intégralité des lignes
        # actives du tenant.
        Index(
            "ix_encaissements_org_deleted_date",
            "organisation_id",
            "is_deleted",
            "date_encaissement",
        ),
        Index(
            "uq_enc_org_num_note_externe",
            "organisation_id",
            "numero_note_externe",
            unique=True,
            postgresql_where=text("numero_note_externe IS NOT NULL AND btrim(numero_note_externe) <> ''"),
        ),
        CheckConstraint("montant >= 0", name="ck_encaissements_montant_nonneg"),
        CheckConstraint("montant_total >= 0", name="ck_encaissements_montant_total_nonneg"),
        CheckConstraint("montant_paye >= 0", name="ck_encaissements_montant_paye_nonneg"),
        CheckConstraint("exercice IS NULL OR exercice BETWEEN 1900 AND 2100", name="ck_encaissements_exercice"),
        CheckConstraint(
            "type_client IN ('expert_comptable','sec','personne_physique','personne_morale','partenaire','autre')",
            name="ck_encaissements_type_client",
        ),
        CheckConstraint(
            "statut_paiement IN ('non_paye','partiel','complet','avance')",
            name="ck_encaissements_statut_paiement",
        ),
        CheckConstraint(
            "mode_paiement IN ('cash','mobile_money','virement','card','cheque')",
            name="ck_encaissements_mode_paiement",
        ),
        CheckConstraint(
            "devise_perception IN ('USD','CDF')",
            name="ck_encaissements_devise_perception",
        ),
        CheckConstraint(
            "canal IN ('CAISSE','BANQUE')",
            name="ck_encaissements_canal",
        ),
        CheckConstraint(
            "(canal = 'BANQUE' AND compte_bancaire_id IS NOT NULL) OR (canal = 'CAISSE')",
            name="ck_encaissements_compte_bancaire",
        ),
        CheckConstraint(
            "(nature_mouvement IN ('FONDS_DE_TIERS','A_IDENTIFIER')) OR "
            "(type_client IN ('expert_comptable','sec') AND expert_comptable_id IS NOT NULL) OR "
            "(type_client NOT IN ('expert_comptable','sec') AND client_nom IS NOT NULL AND length(trim(client_nom)) > 0)",
            name="ck_encaissements_client_ref",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    numero_recu: Mapped[str | None] = mapped_column(String(50), nullable=True)
    #: Numéro porté par une note historique avant son introduction dans ONEC
    #: Smart. Il ne remplace jamais `numero_recu`, qui reste la référence
    #: interne et continue d'alimenter les séquences et les paiements.
    numero_note_externe: Mapped[str | None] = mapped_column(String(100), nullable=True)
    numero_proforma: Mapped[str | None] = mapped_column(String(50), nullable=True)
    est_proforma: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    date_paiement: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    source_proforma_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encaissements.id", ondelete="SET NULL"),
        nullable=True,
    )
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
    
    # Type de client : voir app.schemas.client.TYPES_CLIENT
    type_client: Mapped[str] = mapped_column(String(50), nullable=False)
    
    # Si type_client == expert_comptable
    expert_comptable_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("experts_comptables.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    
    # Si autre type de client
    client_nom: Mapped[str | None] = mapped_column(String(300), nullable=True)

    # Référentiel clients (anti-doublons) : lien vers la fiche client.
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("clients.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Encadrement des relances de solde : compteur et date de la dernière.
    relance_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    derniere_relance_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    
    libelle: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Exercice métier appelé par la note, indépendant de l'année calendaire de
    #: saisie. Une ancienne note 2024 peut ainsi être importée en 2026.
    exercice: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    date_echeance: Mapped[date | None] = mapped_column(Date, nullable=True)
    reference_decision: Mapped[str | None] = mapped_column(String(255), nullable=True)
    
    # Montants
    montant: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    montant_total: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    montant_paye: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    montant_percu: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    devise_perception: Mapped[str] = mapped_column(String(10), nullable=False, default="USD")
    taux_change_applique: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False, default=1)
    canal: Mapped[str] = mapped_column(String(10), nullable=False, default="CAISSE")
    compte_bancaire_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("comptes_bancaires.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    piece_jointe: Mapped[str | None] = mapped_column(String(250), nullable=True)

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
    project_activity_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("projets_activites.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    
    # non_paye, partiel, complet, avance
    statut_paiement: Mapped[str] = mapped_column(String(20), nullable=False, default="non_paye")
    
    # cash, mobile_money, virement
    mode_paiement: Mapped[str] = mapped_column(String(30), nullable=False, default="cash")
    nature_mouvement: Mapped[str] = mapped_column(String(40), nullable=False, default="BUDGETAIRE", index=True)
    impact_budgetaire: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    hors_budget_status: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    statut_operation: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", index=True)
    statut_comptabilisation: Mapped[str] = mapped_column(String(40), nullable=False, default="NON_COMPTABILISEE", index=True)
    message_comptabilisation: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    reference: Mapped[str | None] = mapped_column(String(100), nullable=True)
    motif_annulation: Mapped[str | None] = mapped_column(Text, nullable=True)
    annulee_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    annulee_par_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    annulation_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ancien_statut_operation: Mapped[str | None] = mapped_column(String(20), nullable=True)
    #: Reste dû annulé après réclamation (cumulé) : la note est ramenée à ce
    #: qui a été payé. Une note qui en porte ne s'actualise plus par réimport.
    reste_annule_montant: Mapped[Decimal | None] = mapped_column(Numeric(15, 2), nullable=True)
    reste_annule_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reste_annule_par_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reste_annule_motif: Mapped[str | None] = mapped_column(Text, nullable=True)
    
    date_encaissement: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    
    created_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    is_deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    is_reconciled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, index=True)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reconciled_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    bank_statement_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)
    #: Import Excel dont la note est issue (notes de débit des experts). Nul
    #: pour une note saisie au formulaire.
    note_debit_import_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notes_debit_imports.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    service = relationship("Service", back_populates="encaissements")
    compte_bancaire = relationship("CompteBancaire", back_populates="encaissements")
    organisation = relationship("Organisation")
    articles = relationship("EncaissementArticle", back_populates="encaissement", cascade="all, delete-orphan")
    
    # Relation avec PaymentHistory (sera définie après)
    # payment_history = relationship("PaymentHistory", back_populates="encaissement")


class EncaissementArticle(Base):
    __tablename__ = "encaissement_articles"
    __table_args__ = (
        CheckConstraint("montant >= 0", name="ck_encaissement_articles_montant_nonneg"),
        CheckConstraint("exercice IS NULL OR exercice BETWEEN 1900 AND 2100", name="ck_enc_articles_exercice"),
        CheckConstraint(
            "categorie IS NULL OR categorie IN ('COTISATION_ANNUELLE','ARRIERE_COTISATION','PENALITE_APO',"
            "'ARRIERE_PENALITE_APO','AUTRE_PENALITE','ARRIERE_AUTRE_PENALITE','AUTRE_CREANCE','LEGACY')",
            name="ck_enc_articles_categorie",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    encaissement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encaissements.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    libelle: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: `description` conserve l'observation libre historique. Les champs
    #: suivants donnent à la ligne sa nature de créance, sans multiplier les
    #: colonnes pour chaque nouvelle pénalité.
    categorie: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    exercice: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    reference_decision: Mapped[str | None] = mapped_column(String(255), nullable=True)
    quantite: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=1)
    prix_unitaire: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    montant: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False, default=0)
    #: Poste de recette de CETTE ligne. Un même reçu mêle des natures
    #: différentes — une cotisation et des frais d'inscription ne tombent pas au
    #: même endroit. Nul = la ligne suit le poste de l'encaissement.
    budget_poste_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("budget_postes.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    #: Version du tarif sous laquelle CETTE ligne a été émise. Le libellé et le
    #: prix restent la photo qui fait foi ; ce lien dit en plus sous quelle
    #: définition réglée elle l'a été. En RESTRICT : la base interdit d'elle-
    #: même d'effacer un tarif qui a servi, sans dépendre d'un contrôle
    #: applicatif qu'on pourrait oublier.
    tarif_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("encaissement_tarifs.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    #: Le prix s'écarte du tarif, et quelqu'un en avait le droit. Se lit ligne
    #: par ligne, sans avoir à remonter le journal d'audit.
    tarif_force: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    encaissement = relationship("Encaissement", back_populates="articles")


class EncaissementArticleReglement(Base):
    """Part d'un versement portée sur une ligne de la note.

    Quelqu'un paie 50 sur une ligne de 100 et 260 sur une ligne de 400 : la
    note ne retient que 310, ceci retient où ils sont allés. Le budget, le reçu,
    l'export et la Situation lisent ces parts au lieu de les recalculer chacun
    à sa façon.

    Montant dans l'unité de la note (dollars, même pour un versement en
    francs). Seul compte le versement encore ACTIF : annulé, ses parts ne
    pèsent plus, sans avoir à les effacer. Ligne supprimée par un réimport :
    ses parts disparaissent avec elle, et l'argent retourne à la règle par
    défaut (`encaissement_ventilation`).
    """

    __tablename__ = "encaissement_article_reglements"
    __table_args__ = (
        UniqueConstraint("payment_history_id", "article_id", name="uq_enc_art_regl_versement_ligne"),
        CheckConstraint("montant >= 0", name="ck_enc_art_regl_montant_nonneg"),
        CheckConstraint("origine IN ('SAISIE','AUTO','REPRISE')", name="ck_enc_art_regl_origine"),
        Index("ix_enc_art_regl_organisation_id", "organisation_id"),
        Index("ix_enc_art_regl_payment_history_id", "payment_history_id"),
        Index("ix_enc_art_regl_article_id", "article_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organisation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("organisations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    payment_history_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payment_history.id", ondelete="CASCADE"),
        nullable=False,
    )
    article_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("encaissement_articles.id", ondelete="CASCADE"),
        nullable=False,
    )
    montant: Mapped[Decimal] = mapped_column(Numeric(15, 2), nullable=False)
    #: SAISIE : la caisse a dit où va l'argent. AUTO : la règle par défaut l'a
    #: placé (ligne la plus ancienne d'abord). REPRISE : versement antérieur à
    #: ce suivi, reconstitué au prorata, comme le budget l'avait imputé.
    origine: Mapped[str] = mapped_column(String(10), nullable=False, default="AUTO")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
