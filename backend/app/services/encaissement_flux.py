"""Flux de trésorerie des encaissements : la destination se lit au versement.

Un encaissement porte une destination d'en-tête (canal + compte bancaire), mais
c'est chaque versement qui entre réellement en caisse ou en banque : un acompte
peut tomber en caisse et le solde arriver par virement. Sommer `montant_paye`
en filtrant `Encaissement.canal` compte alors tout du même côté et fait diverger
la clôture et le rapprochement du solde réel, que `_credit_treasury` a déjà
crédité versement par versement.

`flux_encaissements()` donne cette vue par versement. Elle replie sur l'en-tête
les encaissements sans aucune ligne de versement active — ceux d'avant
`payment_history`, dont le montant payé ne vit que sur l'encaissement : sans ce
repli, ils disparaîtraient des états.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import and_, case, func, null, or_, select, union_all
from sqlalchemy.dialects.postgresql import UUID

from app.models.caisse_centrale import CaisseCentrale
from app.models.encaissement import Encaissement
from app.models.payment_history import PaymentHistory
from app.services.caisses import filtre_caisse


PAYMENT_STATUS_ACTIVE = "ACTIF"


def encaissements_retenus(organisation_id: int):
    """Encaissements qui pèsent en trésorerie : ni pro forma, ni annulés, ni supprimés."""
    return (
        Encaissement.organisation_id == organisation_id,
        Encaissement.est_proforma.is_(False),
        Encaissement.is_deleted.is_(False),
        or_(
            Encaissement.statut_operation.is_(None),
            Encaissement.statut_operation == "ACTIVE",
        ),
    )


def facteur_devise_sql():
    """Expression SQL de `encaissement_payments.facteur_devise` : unités de la
    devise de perception par unité de la note (le taux pour une note en francs,
    libellée en dollars ; 1 sinon, et pour une recette à identifier, tenue dans
    la devise de son compte)."""
    return case(
        (
            and_(
                Encaissement.devise_perception == "CDF",
                func.coalesce(Encaissement.nature_mouvement, "BUDGETAIRE") != "A_IDENTIFIER",
                func.coalesce(Encaissement.taux_change_applique, 0) > 0,
            ),
            Encaissement.taux_change_applique,
        ),
        else_=1,
    )


def flux_encaissements(organisation_id: int):
    """Sous-requête des entrées d'argent, une ligne par versement encaissé.

    Colonnes : `encaissement_id`, `versement_id` (nul pour un repli d'en-tête),
    `canal`, `compte_bancaire_id`, `caisse_id`, `devise`, `mode_paiement`, `reference`,
    `montant` (dans la devise de perception), `date_flux` (la date à laquelle
    l'argent est entré, pas celle de la note) et `facteur` (cf.
    `facteur_devise_sql` : `montant / facteur` est le montant dans l'unité de
    la note, celle de son total).
    """
    versements = (
        select(
            PaymentHistory.encaissement_id.label("encaissement_id"),
            PaymentHistory.id.label("versement_id"),
            PaymentHistory.canal.label("canal"),
            PaymentHistory.compte_bancaire_id.label("compte_bancaire_id"),
            PaymentHistory.caisse_id.label("caisse_id"),
            PaymentHistory.devise.label("devise"),
            PaymentHistory.mode_paiement.label("mode_paiement"),
            PaymentHistory.reference.label("reference"),
            PaymentHistory.montant.label("montant"),
            func.coalesce(PaymentHistory.date_paiement, PaymentHistory.created_at).label("date_flux"),
            facteur_devise_sql().label("facteur"),
        )
        .join(Encaissement, Encaissement.id == PaymentHistory.encaissement_id)
        .where(
            PaymentHistory.organisation_id == organisation_id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
            *encaissements_retenus(organisation_id),
        )
    )

    sans_versement = (
        ~select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
        )
        .exists()
    )

    # Repli : l'en-tête fait foi tant qu'aucun versement ne le détaille. La date
    # reste `date_encaissement`, seule date connue de ces lignes.
    entetes = select(
        Encaissement.id.label("encaissement_id"),
        null().cast(UUID(as_uuid=True)).label("versement_id"),
        func.coalesce(Encaissement.canal, "CAISSE").label("canal"),
        Encaissement.compte_bancaire_id.label("compte_bancaire_id"),
        Encaissement.caisse_id.label("caisse_id"),
        func.coalesce(Encaissement.devise_perception, "USD").label("devise"),
        Encaissement.mode_paiement.label("mode_paiement"),
        Encaissement.reference.label("reference"),
        case(
            (
                Encaissement.devise_perception == "CDF",
                func.coalesce(Encaissement.montant_percu, 0),
            ),
            else_=func.coalesce(Encaissement.montant_paye, 0),
        ).label("montant"),
        Encaissement.date_encaissement.label("date_flux"),
        facteur_devise_sql().label("facteur"),
    ).where(
        *encaissements_retenus(organisation_id),
        sans_versement,
        or_(
            func.coalesce(Encaissement.montant_paye, 0) > 0,
            func.coalesce(Encaissement.montant_percu, 0) > 0,
        ),
    )

    return union_all(versements, entetes).subquery("flux_encaissements")


def versements_numerotes(organisation_id: int):
    """`flux_encaissements()` enrichi du rang de chaque versement dans sa note.

    Colonnes ajoutées : `rang` (1 = premier versement), `nombre` (versements
    actifs de la note) et `cumul` (payé sur la note APRÈS ce versement, dans
    l'unité de la note : il se compare à son total, même payée en francs). La
    numérotation porte sur toute l'histoire de la note : filtrer la période
    AUTOUR de cette sous-requête, jamais dedans, sans quoi un complément
    versé dans la période se verrait numéroté « 1 » et pris pour un acompte.
    """
    flux = flux_encaissements(organisation_id)
    fenetre = {
        "partition_by": flux.c.encaissement_id,
        "order_by": (flux.c.date_flux, flux.c.versement_id),
    }
    return select(
        *flux.c,
        func.row_number().over(**fenetre).label("rang"),
        func.count().over(partition_by=flux.c.encaissement_id).label("nombre"),
        func.sum(flux.c.montant / flux.c.facteur).over(**fenetre).label("cumul"),
    ).subquery("versements_numerotes")


CANAUX = ("CAISSE", "BANQUE")


def normaliser_canal(canal: object) -> str | None:
    """`CAISSE`, `BANQUE`, ou `None` pour « tous ». Lève `ValueError` sinon.

    Tout ce qui n'est pas une chaîne vaut « pas de filtre » : une route appelée
    en direct (tests) reçoit l'objet `Query` par défaut.
    """
    if not isinstance(canal, str):
        return None
    valeur = canal.strip().upper()
    if valeur in {"", "ALL"}:
        return None
    if valeur not in CANAUX:
        raise ValueError("canal invalide (CAISSE, BANQUE)")
    return valeur


def condition_canal_note(canal: str):
    """La note est-elle entrée par ce canal ? Même règle que `flux_encaissements`.

    Ses versements actifs font foi : un acompte en caisse puis un solde par
    virement rangent la note sous les deux canaux. Sans versement, l'en-tête
    décide — c'est la destination annoncée d'une note pas encore payée.
    """
    versement_sur_canal = (
        select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
            func.upper(PaymentHistory.canal) == canal,
        )
        .exists()
    )
    sans_versement = ~(
        select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
        )
        .exists()
    )
    return or_(
        versement_sur_canal,
        and_(sans_versement, func.upper(func.coalesce(Encaissement.canal, "CAISSE")) == canal),
    )


def condition_compte_note(compte_bancaire_id: int):
    """Même règle que le filtre de canal, mais pour une caisse/banque précise.

    Une note peut être mixte : les versements actifs font alors foi. Une note
    ancienne sans historique de versements reprend son compte d'en-tête.
    """
    versement_sur_compte = (
        select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
            PaymentHistory.compte_bancaire_id == compte_bancaire_id,
        )
        .exists()
    )
    sans_versement = ~(
        select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
        )
        .exists()
    )
    return or_(
        versement_sur_compte,
        and_(sans_versement, Encaissement.compte_bancaire_id == compte_bancaire_id),
    )


def condition_caisse_note(caisse: CaisseCentrale):
    """Même règle que le filtre de compte, pour une caisse précise.

    Un versement sans `caisse_id` versé en caisse appartient à la caisse par
    défaut (cf. `caisses.filtre_caisse`) : le canal est donc vérifié aussi,
    sans quoi les versements bancaires, eux aussi sans caisse, y entreraient.
    """
    canal_caisse_ph = func.upper(func.coalesce(PaymentHistory.canal, "CAISSE")) == "CAISSE"
    versement_en_caisse = (
        select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
            canal_caisse_ph,
            filtre_caisse(PaymentHistory.caisse_id, caisse),
        )
        .exists()
    )
    sans_versement = ~(
        select(PaymentHistory.id)
        .where(
            PaymentHistory.encaissement_id == Encaissement.id,
            PaymentHistory.statut == PAYMENT_STATUS_ACTIVE,
        )
        .exists()
    )
    return or_(
        versement_en_caisse,
        and_(
            sans_versement,
            func.upper(func.coalesce(Encaissement.canal, "CAISSE")) == "CAISSE",
            filtre_caisse(Encaissement.caisse_id, caisse),
        ),
    )


def condition_versement_ici(
    *,
    canal: str | None = None,
    compte_bancaire_id: int | None = None,
    caisse: CaisseCentrale | None = None,
):
    """Condition sur `PaymentHistory` : ce versement est-il entré par l'espace
    consulté (un canal, un compte, une caisse) ? `None` sans filtre de lieu.

    Sert à n'attribuer à un espace que sa part d'une note mixte (acompte à la
    banque, complément à la caisse) : sans elle, chaque espace affichait le
    payé de toute la note.
    """
    canal_ph = func.upper(func.coalesce(PaymentHistory.canal, "CAISSE"))
    conditions = []
    if canal:
        conditions.append(canal_ph == canal)
    if compte_bancaire_id:
        conditions.append(PaymentHistory.compte_bancaire_id == compte_bancaire_id)
    if caisse is not None:
        conditions.append(canal_ph == "CAISSE")
        conditions.append(filtre_caisse(PaymentHistory.caisse_id, caisse))
    return and_(*conditions) if conditions else None


def nature_versement(rang: int, montant_total: Decimal, cumul: Decimal) -> str:
    """Nomme un versement : ce qu'il représente pour la note à sa date.

    Le reste s'apprécie APRÈS ce versement, pas aujourd'hui : un acompte
    complété depuis reste un acompte dans le rapport de son jour.
    """
    solde = Decimal(cumul or 0) >= Decimal(montant_total or 0) - Decimal("0.01")
    if rang <= 1:
        return "Paiement intégral" if solde else "Acompte"
    return "Solde" if solde else "Complément"
