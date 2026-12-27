"""Tables du module Bibliothèque.

La disponibilité d'un exemplaire n'est pas une colonne : elle se calcule
(`services.catalogue.disponibilite`). Seul son statut d'objet est stocké.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.expert_comptable import ExpertComptable


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


TYPES_OUVRAGE = ("STANDARD", "REFERENCE", "REVUE")
FORMATS = ("PAPIER", "ELECTRONIQUE")
STATUTS_EXEMPLAIRE = ("EN_SERVICE", "EN_REPARATION", "PERDU", "RETIRE")
ETATS = ("NEUF", "BON", "USAGE", "ABIME")
ORIGINES = ("ACHAT", "DON", "AUTRE")
MOTIFS_RETRAIT = ("ABIME", "OBSOLETE", "DOUBLE", "DON", "PERTE_CONFIRMEE")
STATUTS_IMPORT = ("APERCU", "CONFIRME", "ANNULE")
PROFILS = ("EXPERT", "STAGIAIRE", "IMPETRANT")
STATUTS_PRET = ("EN_COURS", "RENDU", "LITIGE", "PERDU")
#: Un prêt ouvert tient encore l'exemplaire.
PRET_OUVERT = ("EN_COURS", "LITIGE")
MODES_REGLEMENT = ("REMPLACEMENT", "REMBOURSEMENT")
MOTIFS_VISITE = ("LECTURE", "EMPRUNT", "RETOUR", "ORDINATEUR", "AUTRE")
SOURCES_VISITE = ("QR", "GESTIONNAIRE")
STATUTS_RESERVATION = ("EN_ATTENTE", "DISPONIBLE", "HONOREE", "EXPIREE", "ANNULEE")
RESERVATION_ACTIVE = ("EN_ATTENTE", "DISPONIBLE")
STATUTS_NOTIFICATION = ("EN_ENVOI", "ENVOYE", "ECHEC")
STATUTS_RECOLEMENT = ("OUVERT", "CLOS")
RESULTATS_RECOLEMENT = (
    "PRESENT", "MAL_RANGE", "PRETE_PRESENT", "RETROUVE", "HORS_PERIMETRE", "EN_PRET", "MANQUANT", "CODE_INCONNU",
)


def _parmi(colonne: str, valeurs: tuple[str, ...]) -> str:
    return f"{colonne} IN ({', '.join(repr(v) for v in valeurs)})"


class _Commun:
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organisation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow, server_default=text("now()")
    )


class BiblioReglages(_Commun, Base):
    __tablename__ = "biblio_reglages"
    __table_args__ = (UniqueConstraint("organisation_id", name="uq_biblio_reglages_organisation"),)

    # Adresse portée par les QR codes : réglée, jamais déduite du navigateur.
    url_publique: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prochain_numero: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    jours_ouverture: Mapped[list] = mapped_column(
        JSONB, nullable=False, default=lambda: [1, 2, 3, 4, 5], server_default=text("'[1, 2, 3, 4, 5]'::jsonb")
    )
    delai_reservation_jours: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")
    rappels: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: {"avant": [2], "apres": [1, 7, 15]},
        server_default=text("""'{"avant": [2], "apres": [1, 7, 15]}'::jsonb"""),
    )
    conservation_mois: Mapped[int] = mapped_column(Integer, nullable=False, default=12, server_default="12")
    visites_publiques: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    annees_sans_pret: Mapped[int] = mapped_column(Integer, nullable=False, default=3, server_default="3")


class BiblioDomaine(_Commun, Base):
    __tablename__ = "biblio_domaines"
    __table_args__ = (UniqueConstraint("organisation_id", "code", name="uq_biblio_domaine_code"),)

    code: Mapped[str] = mapped_column(String(10), nullable=False)
    libelle: Mapped[str] = mapped_column(String(150), nullable=False)
    dewey: Mapped[str | None] = mapped_column(String(60), nullable=True)
    ordre: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    actif: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))


class BiblioEmplacement(_Commun, Base):
    __tablename__ = "biblio_emplacements"
    # Étagère et position absentes valent '' : avec NULL, l'unicité ne jouerait pas.
    __table_args__ = (
        UniqueConstraint("organisation_id", "armoire", "etagere", "position", name="uq_biblio_emplacement"),
    )

    armoire: Mapped[str] = mapped_column(String(50), nullable=False)
    etagere: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    position: Mapped[str] = mapped_column(String(50), nullable=False, default="", server_default="")
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)

    @property
    def libelle(self) -> str:
        morceaux = [f"Armoire {self.armoire}"]
        if self.etagere:
            morceaux.append(f"étagère {self.etagere}")
        if self.position:
            morceaux.append(f"position {self.position}")
        return ", ".join(morceaux)


class BiblioOuvrage(_Commun, Base):
    __tablename__ = "biblio_ouvrages"
    __table_args__ = (
        CheckConstraint(_parmi("type_ouvrage", TYPES_OUVRAGE), name="ck_biblio_ouvrage_type"),
        CheckConstraint(_parmi("format", FORMATS), name="ck_biblio_ouvrage_format"),
        Index(
            "uq_biblio_isbn",
            "organisation_id",
            "isbn13",
            unique=True,
            postgresql_where=text("isbn13 IS NOT NULL"),
        ),
    )

    titre: Mapped[str] = mapped_column(String(500), nullable=False)
    sous_titre: Mapped[str | None] = mapped_column(String(500), nullable=True)
    auteurs: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    editeur: Mapped[str | None] = mapped_column(String(200), nullable=True)
    annee: Mapped[int | None] = mapped_column(Integer, nullable=True)
    edition: Mapped[str | None] = mapped_column(String(100), nullable=True)
    isbn13: Mapped[str | None] = mapped_column(String(13), nullable=True)
    langue: Mapped[str] = mapped_column(String(30), nullable=False, default="fr", server_default="fr")
    domaine_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_domaines.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    type_ouvrage: Mapped[str] = mapped_column(String(20), nullable=False, default="STANDARD", server_default="STANDARD")
    format: Mapped[str] = mapped_column(String(20), nullable=False, default="PAPIER", server_default="PAPIER")
    mots_cles: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    resume: Mapped[str | None] = mapped_column(Text, nullable=True)
    couverture_chemin: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Livre électronique : où le lire. Le fichier protégé n'est jamais stocké.
    poste_lecture: Mapped[str | None] = mapped_column(String(150), nullable=True)
    logiciel: Mapped[str | None] = mapped_column(String(150), nullable=True)
    nb_licences: Mapped[int | None] = mapped_column(Integer, nullable=True)
    lien: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_notice: Mapped[str] = mapped_column(String(30), nullable=False, default="MANUELLE", server_default="MANUELLE")
    # Titre, auteurs, éditeur et mots-clés, en minuscules et sans accents.
    recherche: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")

    domaine: Mapped[BiblioDomaine] = relationship("BiblioDomaine")
    exemplaires: Mapped[list[BiblioExemplaire]] = relationship(
        "BiblioExemplaire", back_populates="ouvrage", order_by="BiblioExemplaire.id"
    )


class BiblioExemplaire(_Commun, Base):
    __tablename__ = "biblio_exemplaires"
    __table_args__ = (
        CheckConstraint(_parmi("statut", STATUTS_EXEMPLAIRE), name="ck_biblio_exemplaire_statut"),
        CheckConstraint(_parmi("etat", ETATS), name="ck_biblio_exemplaire_etat"),
        CheckConstraint(_parmi("origine", ORIGINES), name="ck_biblio_exemplaire_origine"),
        CheckConstraint(
            f"motif_retrait IS NULL OR {_parmi('motif_retrait', MOTIFS_RETRAIT)}", name="ck_biblio_exemplaire_motif"
        ),
        CheckConstraint(
            "(statut = 'RETIRE') = (retire_le IS NOT NULL AND motif_retrait IS NOT NULL)",
            name="ck_biblio_exemplaire_retrait",
        ),
        CheckConstraint("prix IS NULL OR prix >= 0", name="ck_biblio_exemplaire_prix"),
        Index("uq_biblio_code", "organisation_id", "code_inventaire", unique=True),
        Index("uq_biblio_jeton", "jeton", unique=True),
    )

    ouvrage_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_ouvrages.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    code_inventaire: Mapped[str] = mapped_column(String(20), nullable=False)
    jeton: Mapped[str] = mapped_column(String(10), nullable=False)
    cote: Mapped[str] = mapped_column(String(60), nullable=False)
    emplacement_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_emplacements.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="EN_SERVICE", server_default="EN_SERVICE")
    etat: Mapped[str] = mapped_column(String(20), nullable=False, default="BON", server_default="BON")
    pret_autorise: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    origine: Mapped[str] = mapped_column(String(20), nullable=False, default="ACHAT", server_default="ACHAT")
    date_acquisition: Mapped[date | None] = mapped_column(Date, nullable=True)
    prix: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    devise: Mapped[str] = mapped_column(String(3), nullable=False, default="USD", server_default="USD")
    requisition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("requisitions.id", ondelete="SET NULL"), nullable=True, index=True
    )
    import_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_imports.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    vu_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    motif_retrait: Mapped[str | None] = mapped_column(String(20), nullable=True)
    retire_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ouvrage: Mapped[BiblioOuvrage] = relationship("BiblioOuvrage", back_populates="exemplaires")
    emplacement: Mapped[BiblioEmplacement | None] = relationship("BiblioEmplacement")

    # Situation du moment, posée à la lecture par `services.catalogue` : jamais stockée.
    prete = False
    reserve = False


class BiblioJournal(Base):
    """Qui a fait quoi dans la bibliothèque. Mêmes colonnes que `tableau_audit_logs`."""

    __tablename__ = "biblio_journal"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organisation_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("organisations.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    target_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    target_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="success", server_default="success", index=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, server_default=text("now()"), index=True
    )


# --- Lot 2 : imports ----------------------------------------------------------


class BiblioImport(_Commun, Base):
    __tablename__ = "biblio_imports"
    __table_args__ = (CheckConstraint(_parmi("statut", STATUTS_IMPORT), name="ck_biblio_import_statut"),)

    nom_fichier: Mapped[str] = mapped_column(String(255), nullable=False)
    empreinte: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="APERCU", server_default="APERCU")
    # Une entrée par ligne du fichier : numéro, classement, motif, valeurs lues.
    lignes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb"))
    cree_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    confirme_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    annule_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --- Lot 3 : lecteurs, prêts, visites -----------------------------------------


class BiblioLecteur(_Commun, Base):
    """Qui emprunte. Pour un membre, `nom` reste vide : il se lit dans la fiche d'origine."""

    __tablename__ = "biblio_lecteurs"
    __table_args__ = (
        CheckConstraint(_parmi("profil", PROFILS), name="ck_biblio_lecteur_profil"),
        CheckConstraint("expert_id IS NOT NULL OR nom IS NOT NULL", name="ck_biblio_lecteur_identite"),
        Index(
            "uq_biblio_lecteur_expert", "organisation_id", "expert_id", unique=True,
            postgresql_where=text("expert_id IS NOT NULL"),
        ),
        Index(
            "uq_biblio_lecteur_email", "organisation_id", text("lower(email)"), unique=True,
            postgresql_where=text("expert_id IS NULL AND email IS NOT NULL"),
        ),
    )

    expert_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("experts_comptables.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    profil: Mapped[str] = mapped_column(String(20), nullable=False)
    nom: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # Pour un membre : complément saisi quand sa fiche d'origine n'a pas de contact.
    email: Mapped[str | None] = mapped_column(String(200), nullable=True)
    telephone: Mapped[str | None] = mapped_column(String(50), nullable=True)
    suspendu_jusqu_au: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    motif_suspension: Mapped[str | None] = mapped_column(String(300), nullable=True)
    anonymise_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    expert: Mapped[ExpertComptable | None] = relationship("ExpertComptable", lazy="joined", viewonly=True)


class BiblioReglePret(_Commun, Base):
    __tablename__ = "biblio_regles_pret"
    __table_args__ = (
        CheckConstraint(f"profil IS NULL OR {_parmi('profil', PROFILS)}", name="ck_biblio_regle_profil"),
        CheckConstraint(f"type_ouvrage IS NULL OR {_parmi('type_ouvrage', TYPES_OUVRAGE)}", name="ck_biblio_regle_type"),
        CheckConstraint(
            "max_prets >= 0 AND duree_jours >= 1 AND max_prolongations >= 0 AND max_reservations >= 0",
            name="ck_biblio_regle_valeurs",
        ),
        Index(
            "uq_biblio_regle", "organisation_id", text("coalesce(profil, '')"), text("coalesce(type_ouvrage, '')"),
            unique=True,
        ),
    )

    profil: Mapped[str | None] = mapped_column(String(20), nullable=True)
    type_ouvrage: Mapped[str | None] = mapped_column(String(20), nullable=True)
    max_prets: Mapped[int] = mapped_column(Integer, nullable=False)
    duree_jours: Mapped[int] = mapped_column(Integer, nullable=False)
    max_prolongations: Mapped[int] = mapped_column(Integer, nullable=False)
    max_reservations: Mapped[int] = mapped_column(Integer, nullable=False)


class BiblioPret(_Commun, Base):
    __tablename__ = "biblio_prets"
    __table_args__ = (
        CheckConstraint(_parmi("statut", STATUTS_PRET), name="ck_biblio_pret_statut"),
        CheckConstraint(_parmi("etat_sortie", ETATS), name="ck_biblio_pret_etat_sortie"),
        CheckConstraint(f"etat_retour IS NULL OR {_parmi('etat_retour', ETATS)}", name="ck_biblio_pret_etat_retour"),
        CheckConstraint("rendu_le IS NULL OR rendu_le >= sorti_le", name="ck_biblio_pret_dates"),
        CheckConstraint("(statut = 'RENDU') = (rendu_le IS NOT NULL)", name="ck_biblio_pret_rendu"),
        Index(
            "uq_biblio_pret_ouvert", "exemplaire_id", unique=True,
            postgresql_where=text("statut IN ('EN_COURS', 'LITIGE')"),
        ),
        Index("ix_biblio_prets_echeance", "organisation_id", "statut", "echeance"),
        Index("ix_biblio_prets_bon", "organisation_id", "numero_bon"),
    )

    numero_bon: Mapped[str] = mapped_column(String(40), nullable=False)
    exemplaire_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_exemplaires.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    lecteur_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_lecteurs.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="EN_COURS", server_default="EN_COURS")
    sorti_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    echeance: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rendu_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Livre rapporté mais contesté : le retour, une fois le litige clos, garde cette date.
    rapporte_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    etat_sortie: Mapped[str] = mapped_column(String(20), nullable=False)
    etat_retour: Mapped[str | None] = mapped_column(String(20), nullable=True)
    observations: Mapped[str | None] = mapped_column(Text, nullable=True)
    nb_prolongations: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    derogation_motif: Mapped[str | None] = mapped_column(String(500), nullable=True)
    cree_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    rendu_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)

    lecteur: Mapped[BiblioLecteur] = relationship("BiblioLecteur")
    exemplaire: Mapped[BiblioExemplaire] = relationship("BiblioExemplaire")
    dossier_perte: Mapped[BiblioDossierPerte | None] = relationship("BiblioDossierPerte", uselist=False)


class BiblioDossierPerte(_Commun, Base):
    __tablename__ = "biblio_dossiers_perte"
    __table_args__ = (
        UniqueConstraint("pret_id", name="uq_biblio_dossier_perte_pret"),
        CheckConstraint(
            f"mode_reglement IS NULL OR {_parmi('mode_reglement', MODES_REGLEMENT)}", name="ck_biblio_dossier_mode"
        ),
    )

    pret_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_prets.id", ondelete="RESTRICT"), nullable=False
    )
    mode_reglement: Mapped[str | None] = mapped_column(String(20), nullable=True)
    montant: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    devise: Mapped[str] = mapped_column(String(3), nullable=False, default="USD", server_default="USD")
    reference_recu: Mapped[str | None] = mapped_column(String(100), nullable=True)
    clos_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BiblioVisite(_Commun, Base):
    __tablename__ = "biblio_visites"
    __table_args__ = (
        CheckConstraint(_parmi("motif", MOTIFS_VISITE), name="ck_biblio_visite_motif"),
        CheckConstraint(_parmi("source", SOURCES_VISITE), name="ck_biblio_visite_source"),
        Index("ix_biblio_visites_date", "organisation_id", "visite_le"),
    )

    lecteur_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_lecteurs.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    # Gardé seulement tant que la personne n'est pas reconnue.
    identifiant_saisi: Mapped[str | None] = mapped_column(String(200), nullable=True)
    motif: Mapped[str] = mapped_column(String(20), nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    visite_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    a_verifier: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))

    lecteur: Mapped[BiblioLecteur | None] = relationship("BiblioLecteur")


class BiblioConsultation(_Commun, Base):
    __tablename__ = "biblio_consultations"

    exemplaire_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_exemplaires.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    lecteur_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_lecteurs.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    consulte_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class BiblioFermeture(_Commun, Base):
    __tablename__ = "biblio_fermetures"
    __table_args__ = (CheckConstraint("au >= du", name="ck_biblio_fermeture_dates"),)

    # Jours de calendrier, bornes comprises.
    du: Mapped[date] = mapped_column(Date, nullable=False)
    au: Mapped[date] = mapped_column(Date, nullable=False)
    motif: Mapped[str | None] = mapped_column(String(200), nullable=True)


# --- Lot 4 : réservations et envois -------------------------------------------


class BiblioReservation(_Commun, Base):
    __tablename__ = "biblio_reservations"
    __table_args__ = (
        CheckConstraint(_parmi("statut", STATUTS_RESERVATION), name="ck_biblio_reservation_statut"),
        CheckConstraint(
            "(statut = 'DISPONIBLE') = (exemplaire_id IS NOT NULL)", name="ck_biblio_reservation_mise_de_cote"
        ),
        Index(
            "uq_biblio_resa_active", "organisation_id", "ouvrage_id", "lecteur_id", unique=True,
            postgresql_where=text("statut IN ('EN_ATTENTE', 'DISPONIBLE')"),
        ),
        # Un exemplaire n'est mis de côté que pour une personne.
        Index("uq_biblio_resa_exemplaire", "exemplaire_id", unique=True, postgresql_where=text("exemplaire_id IS NOT NULL")),
    )

    ouvrage_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_ouvrages.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    lecteur_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_lecteurs.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="EN_ATTENTE", server_default="EN_ATTENTE")
    exemplaire_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_exemplaires.id", ondelete="RESTRICT"), nullable=True
    )
    disponible_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expire_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ouvrage: Mapped[BiblioOuvrage] = relationship("BiblioOuvrage")
    lecteur: Mapped[BiblioLecteur] = relationship("BiblioLecteur")
    exemplaire: Mapped[BiblioExemplaire | None] = relationship("BiblioExemplaire")


class BiblioNotification(_Commun, Base):
    """Un message à envoyer. La ligne est insérée AVANT l'envoi : elle désigne le processus qui s'en charge."""

    __tablename__ = "biblio_notifications"
    __table_args__ = (
        CheckConstraint(_parmi("statut", STATUTS_NOTIFICATION), name="ck_biblio_notification_statut"),
        CheckConstraint("(pret_id IS NULL) <> (reservation_id IS NULL)", name="ck_biblio_notification_objet"),
        Index(
            "uq_biblio_rappel", "pret_id", "type", "echeance_visee", unique=True,
            postgresql_where=text("pret_id IS NOT NULL"),
        ),
        Index(
            "uq_biblio_avis_reservation", "reservation_id", "type", "echeance_visee", unique=True,
            postgresql_where=text("reservation_id IS NOT NULL"),
        ),
    )

    pret_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_prets.id", ondelete="RESTRICT"), nullable=True
    )
    reservation_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_reservations.id", ondelete="RESTRICT"), nullable=True
    )
    type: Mapped[str] = mapped_column(String(40), nullable=False)
    echeance_visee: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="EN_ENVOI", server_default="EN_ENVOI")
    erreur: Mapped[str | None] = mapped_column(String(300), nullable=True)
    envoye_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --- Lot 5 : récolement -------------------------------------------------------


class BiblioRecolement(_Commun, Base):
    __tablename__ = "biblio_recolements"
    __table_args__ = (
        CheckConstraint(_parmi("statut", STATUTS_RECOLEMENT), name="ck_biblio_recolement_statut"),
        Index(
            "uq_biblio_recolement_ouvert", "organisation_id", "perimetre_cle", unique=True,
            postgresql_where=text("statut = 'OUVERT'"),
        ),
    )

    libelle: Mapped[str] = mapped_column(String(200), nullable=False)
    perimetre: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # « TOUT », « ARMOIRE:A » ou « DOMAINE:12 » : une seule campagne ouverte pour chacun.
    perimetre_cle: Mapped[str] = mapped_column(String(80), nullable=False)
    statut: Mapped[str] = mapped_column(String(20), nullable=False, default="OUVERT", server_default="OUVERT")
    ouvert_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    clos_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ouvert_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)
    clos_par: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=True)


class BiblioRecolementLigne(_Commun, Base):
    __tablename__ = "biblio_recolement_lignes"
    __table_args__ = (
        CheckConstraint(
            f"resultat IS NULL OR {_parmi('resultat', RESULTATS_RECOLEMENT)}", name="ck_biblio_recolement_resultat"
        ),
        Index(
            "uq_biblio_recolement_exemplaire", "recolement_id", "exemplaire_id", unique=True,
            postgresql_where=text("exemplaire_id IS NOT NULL"),
        ),
        Index(
            "uq_biblio_recolement_inconnu", "recolement_id", "code_scanne", unique=True,
            postgresql_where=text("exemplaire_id IS NULL"),
        ),
    )

    recolement_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("biblio_recolements.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    exemplaire_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_exemplaires.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    attendu: Mapped[bool] = mapped_column(Boolean, nullable=False)
    code_scanne: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # Emplacement prévu, figé à l'ouverture.
    emplacement_attendu_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_emplacements.id", ondelete="RESTRICT"), nullable=True
    )
    emplacement_scanne_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("biblio_emplacements.id", ondelete="RESTRICT"), nullable=True
    )
    # Vide tant que la ligne n'est ni scannée ni close : l'absence se calcule.
    resultat: Mapped[str | None] = mapped_column(String(20), nullable=True)
    decision: Mapped[str | None] = mapped_column(String(30), nullable=True)
    scanne_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    exemplaire: Mapped[BiblioExemplaire | None] = relationship("BiblioExemplaire")
    emplacement_attendu: Mapped[BiblioEmplacement | None] = relationship(
        "BiblioEmplacement", foreign_keys=[emplacement_attendu_id]
    )
    emplacement_scanne: Mapped[BiblioEmplacement | None] = relationship(
        "BiblioEmplacement", foreign_keys=[emplacement_scanne_id]
    )
