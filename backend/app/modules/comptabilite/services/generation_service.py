"""Moteur de génération automatique d'écritures (Lots 2 et 3).

Faits générateurs couverts : encaissement (y compris paiement en ligne),
sortie de fonds (simple et multi-postes), transfert interne (versement à la
banque, approvisionnement de caisse, virement autonome), paie, et annulation
de l'une de ces opérations (contre-passation).

Prérequis de branchement : la résolution de compte échoue de façon bloquante
(décision actée) si aucun mapping n'existe. Tout nouvel appel doit donc être
protégé par `est_comptabilite_activee` — une organisation sans le module ne
doit jamais voir sa saisie de trésorerie bloquée — et la couverture des
mappings doit être assurée en amont (`generer_mappings_par_defaut`).

Principes (cf. dossier d'architecture §4) :
- Génération dans la MÊME transaction que l'opération métier (C3) — ces
  fonctions ne committent jamais elles-mêmes, l'appelant le fait.
- Idempotence garantie en base (contrainte unique sur l'origine) — un rejeu
  ne peut pas créer de doublon ; on le détecte ici en amont pour renvoyer
  l'écriture existante plutôt que de heurter la contrainte.
- Aucun compte codé en dur : tout compte est résolu via les tables de
  mapping ; un mapping absent est un échec bloquant (décision actée),
  jamais un compte d'attente silencieux.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.caisse_centrale import CaisseCentrale
from app.modules.comptabilite.models import (
    RUBRIQUE_PAIE_CHARGES_PERSONNEL,
    RUBRIQUE_PAIE_ETAT_IPR,
    RUBRIQUE_PAIE_ORGANISMES_SOCIAUX,
    RUBRIQUE_PAIE_PERSONNEL_DU,
    ComptaCompte,
    ComptaEcriture,
    ComptaExercice,
    ComptaJournal,
    ComptaLigneEcriture,
    ComptaMappingCompteBancaire,
    ComptaMappingPosteBudgetaire,
    ComptaMappingRubrique,
    ComptaSociete,
)
from app.modules.comptabilite.services.change_service import (
    TauxIntrouvable,
    convertir_lignes,
    resoudre_taux,
)
from app.modules.comptabilite.services.ecriture_service import contrepasser_ecriture


async def est_comptabilite_activee(db: AsyncSession, organisation_id: int) -> bool:
    """Indique si l'organisation a activé la comptabilité (société par défaut
    provisionnée). Utilisé par les endpoints métier pour décider s'il faut
    tenter la génération automatique — les organisations qui n'ont pas
    activé le module ne doivent jamais voir leur saisie de trésorerie
    bloquée par ce moteur."""
    res = await db.execute(
        select(ComptaSociete.id).where(
            ComptaSociete.organisation_id == organisation_id, ComptaSociete.is_default.is_(True)
        )
    )
    return res.scalar_one_or_none() is not None


async def _get_default_societe(db: AsyncSession, organisation_id: int) -> ComptaSociete:
    res = await db.execute(
        select(ComptaSociete).where(
            ComptaSociete.organisation_id == organisation_id, ComptaSociete.is_default.is_(True)
        )
    )
    societe = res.scalar_one_or_none()
    if societe is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Comptabilité non activée pour cette organisation (aucune société par défaut).",
        )
    return societe


async def _get_exercice_for_date(
    db: AsyncSession, organisation_id: int, societe_id: int, operation_date: date
) -> ComptaExercice:
    res = await db.execute(
        select(ComptaExercice).where(
            ComptaExercice.organisation_id == organisation_id,
            ComptaExercice.societe_id == societe_id,
            ComptaExercice.date_debut <= operation_date,
            ComptaExercice.date_fin >= operation_date,
        )
    )
    exercice = res.scalar_one_or_none()
    if exercice is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Aucun exercice comptable ne couvre la date {operation_date}.",
        )
    return exercice


async def _get_journal(
    db: AsyncSession, organisation_id: int, societe_id: int, code: str
) -> ComptaJournal:
    res = await db.execute(
        select(ComptaJournal).where(
            ComptaJournal.organisation_id == organisation_id,
            ComptaJournal.societe_id == societe_id,
            ComptaJournal.code == code,
        )
    )
    journal = res.scalar_one_or_none()
    if journal is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Journal '{code}' introuvable — provisionnement comptable incomplet.",
        )
    return journal


async def resolve_compte_poste_budgetaire(
    db: AsyncSession, organisation_id: int, budget_poste_id: int
) -> ComptaCompte:
    """Résout le compte comptable d'un poste budgétaire. Échec bloquant si non mappé."""
    res = await db.execute(
        select(ComptaCompte)
        .join(ComptaMappingPosteBudgetaire, ComptaMappingPosteBudgetaire.compte_id == ComptaCompte.id)
        .where(
            ComptaMappingPosteBudgetaire.organisation_id == organisation_id,
            ComptaMappingPosteBudgetaire.budget_poste_id == budget_poste_id,
        )
    )
    compte = res.scalar_one_or_none()
    if compte is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Poste budgétaire #{budget_poste_id} sans compte comptable mappé. "
                "Configurez le mapping avant de générer des écritures pour ce poste."
            ),
        )
    return compte


async def resolve_compte_rubrique(
    db: AsyncSession, organisation_id: int, code_rubrique: str
) -> ComptaCompte:
    """Résout le compte d'une rubrique technique (paie, produit d'un paiement
    en ligne). Échec bloquant si non mappée — même règle que les autres
    résolutions : jamais de compte d'attente silencieux.
    """
    res = await db.execute(
        select(ComptaCompte)
        .join(ComptaMappingRubrique, ComptaMappingRubrique.compte_id == ComptaCompte.id)
        .where(
            ComptaMappingRubrique.organisation_id == organisation_id,
            ComptaMappingRubrique.code_rubrique == code_rubrique,
        )
    )
    compte = res.scalar_one_or_none()
    if compte is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Rubrique comptable « {code_rubrique} » sans compte mappé. "
                "Configurez le mapping avant de générer des écritures pour cette rubrique."
            ),
        )
    return compte


async def resolve_compte_tresorerie(
    db: AsyncSession, organisation_id: int, societe: ComptaSociete, canal: Literal["CAISSE", "BANQUE"],
    compte_bancaire_id: int | None,
    caisse_id: int | None = None,
) -> ComptaCompte:
    """Résout le compte comptable de trésorerie (512x/571). Échec bloquant si non mappé.

    Deux façons pour une opération de référencer sa trésorerie :
    - `compte_bancaire_id` renseigné (BANQUE toujours, ou CAISSE via un
      compte CASH nommé individuellement — « caisse progressive ») : mappé
      via `ComptaMappingCompteBancaire`.
    - `compte_bancaire_id` absent en canal CAISSE : la caisse unique de
      l'organisation (`CaisseCentrale`) est utilisée ; résolue via
      `societe.compte_caisse_defaut_id`.

    Plusieurs caisses : `caisse_id` désigne la caisse ; son
    `compte_comptable_id` fait foi, le compte caisse de la société à défaut.
    """
    if compte_bancaire_id is not None:
        res = await db.execute(
            select(ComptaCompte)
            .join(ComptaMappingCompteBancaire, ComptaMappingCompteBancaire.compte_id == ComptaCompte.id)
            .where(
                ComptaMappingCompteBancaire.organisation_id == organisation_id,
                ComptaMappingCompteBancaire.compte_bancaire_id == compte_bancaire_id,
            )
        )
        compte = res.scalar_one_or_none()
        if compte is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Compte bancaire/caisse #{compte_bancaire_id} sans compte comptable mappé. "
                    "Configurez le mapping avant de générer des écritures pour ce compte."
                ),
            )
        return compte

    if canal != "CAISSE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Compte de trésorerie requis pour une opération en canal BANQUE.",
        )
    if caisse_id is not None:
        caisse = await db.get(CaisseCentrale, caisse_id)
        if caisse is not None and caisse.organisation_id == organisation_id and caisse.compte_comptable_id:
            compte_caisse = await db.get(ComptaCompte, caisse.compte_comptable_id)
            if compte_caisse is not None:
                return compte_caisse
    if societe.compte_caisse_defaut_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Aucun compte caisse par défaut configuré pour cette société. "
                "Configurez `compte_caisse_defaut_id` avant de générer des écritures pour la caisse."
            ),
        )
    compte = await db.get(ComptaCompte, societe.compte_caisse_defaut_id)
    if compte is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Le compte caisse par défaut configuré pour cette société est introuvable.",
        )
    return compte


async def _taux_vers_tenue(
    db: AsyncSession,
    *,
    organisation_id: int,
    exercice: ComptaExercice,
    devise: str,
    date_operation: date,
) -> Decimal:
    """Taux COMPTABLE de la devise de l'opération vers celle de tenue.

    Le taux appliqué par la trésorerie à l'opération n'est pas repris : il ne
    coïncide pas nécessairement avec le taux retenu en comptabilité. Échec
    bloquant sans taux comptable — porter un montant CDF au Grand Livre d'un
    exercice tenu en USD sans le convertir fausserait la Balance et tous les
    états financiers.
    """
    try:
        return await resoudre_taux(
            db,
            organisation_id=organisation_id,
            devise_source=devise,
            devise_cible=exercice.devise_tenue,
            date_operation=date_operation,
        )
    except TauxIntrouvable as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _ajouter_lignes(
    db: AsyncSession,
    *,
    ecriture: ComptaEcriture,
    organisation_id: int,
    societe_id: int,
    devise: str,
    taux: Decimal,
    lignes: list[tuple[int, Decimal, Decimal, str]],
) -> None:
    """Crée les lignes d'une écriture, converties en devise de tenue.

    `lignes` : (compte_id, débit, crédit, libellé) dans la devise de
    l'opération. La conversion applique le même taux à toutes les lignes et
    préserve l'équilibre (cf. `change_service.convertir_lignes`).
    """
    montants_tenue = convertir_lignes([(debit, credit) for _, debit, credit, _ in lignes], taux)
    for ordre, ((compte_id, debit, credit, libelle), (debit_tenue, credit_tenue)) in enumerate(
        zip(lignes, montants_tenue), start=1
    ):
        db.add(
            ComptaLigneEcriture(
                organisation_id=organisation_id,
                societe_id=societe_id,
                ecriture_id=ecriture.id,
                compte_id=compte_id,
                ordre=ordre,
                libelle=libelle,
                debit=debit,
                credit=credit,
                devise=devise,
                debit_tenue=debit_tenue,
                credit_tenue=credit_tenue,
                taux_change=taux,
            )
        )


async def _find_existing_ecriture(
    db: AsyncSession, organisation_id: int, module_origine: str, type_origine: str, objet_origine_id: str
) -> ComptaEcriture | None:
    """Idempotence côté application : évite de heurter la contrainte unique pour un rejeu identifié."""
    res = await db.execute(
        select(ComptaEcriture).where(
            ComptaEcriture.organisation_id == organisation_id,
            ComptaEcriture.module_origine == module_origine,
            ComptaEcriture.type_origine == type_origine,
            ComptaEcriture.objet_origine_id == objet_origine_id,
        )
    )
    return res.scalar_one_or_none()


async def generer_ecriture_encaissement(
    db: AsyncSession,
    *,
    organisation_id: int,
    encaissement_id: str,
    date_operation: date,
    montant: Decimal,
    devise: str,
    canal: Literal["CAISSE", "BANQUE"],
    compte_bancaire_id: int | None,
    budget_poste_id: int | None,
    libelle: str,
    created_by=None,
    rubrique_produit_defaut: str | None = None,
    type_origine: str = "encaissement",
    objet_origine_id: str | None = None,
    imputations: list[tuple[int, Decimal]] | None = None,
    rubrique_contrepartie: str | None = None,
    compte_credit_id: int | None = None,
    reference_piece: str | None = None,
    caisse_id: int | None = None,
) -> ComptaEcriture:
    """Débit Trésorerie / Crédit Produit — cf. catalogue §4.5 du dossier d'architecture.

    `compte_bancaire_id` : optionnel en canal CAISSE (caisse unique — cf.
    `resolve_compte_tresorerie`), requis en canal BANQUE.

    `rubrique_produit_defaut` : rubrique technique utilisée pour résoudre le
    compte de produit quand l'encaissement n'a PAS de poste budgétaire — cas
    du paiement en ligne, créé par webhook sans imputation budgétaire. Reste
    un paramétrage en base (aucun compte en dur) et demeure bloquant si la
    rubrique n'est pas mappée.

    `imputations` : réservé aux recettes réparties sur plusieurs postes (des
    articles d'un même reçu qui ne tombent pas au même endroit) — une ligne de
    produit par poste `(budget_poste_id, montant_ligne)`, qui remplace
    `budget_poste_id` quand elle est fournie. Même convention que
    `generer_ecriture_sortie_fonds`, et la somme doit égaler `montant`.

    `rubrique_contrepartie` : rubrique technique débitée À LA PLACE de la
    trésorerie, au journal des opérations diverses. Sert au reclassement d'une
    recette identifiée : l'argent est entré en banque à sa réception, sur le
    compte d'attente ; l'identifier solde ce compte d'attente vers le produit,
    sans repasser par la banque.

    `compte_credit_id` : compte crédité À LA PLACE des produits, pour tout le
    montant. Sert au règlement d'une note dont la créance a déjà été constatée
    (cf. `creances_service`) : le produit est déjà au résultat, le règlement
    solde le compte du membre. `reference_piece` porte alors le numéro de la
    note, pour que créance et règlement se lettrent par la pièce.
    """
    origine_id = objet_origine_id or encaissement_id
    existing = await _find_existing_ecriture(db, organisation_id, "encaissements", type_origine, origine_id)
    if existing is not None:
        return existing

    if compte_credit_id is not None:
        imputations = None
    if imputations:
        total_impute = sum((m for _, m in imputations), Decimal("0"))
        if total_impute != montant:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Répartition budgétaire incohérente : somme des imputations "
                    f"({total_impute}) différente du montant encaissé ({montant})."
                ),
            )
    elif compte_credit_id is None and budget_poste_id is None and rubrique_produit_defaut is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Encaissement sans poste budgétaire : impossible de résoudre le compte de produit.",
        )

    societe = await _get_default_societe(db, organisation_id)
    exercice = await _get_exercice_for_date(db, organisation_id, societe.id, date_operation)
    if rubrique_contrepartie is not None:
        journal_code = "OD"
    else:
        journal_code = "BQ" if canal == "BANQUE" else "CA"
    journal = await _get_journal(db, organisation_id, societe.id, journal_code)

    compte_tresorerie = (
        await resolve_compte_rubrique(db, organisation_id, rubrique_contrepartie)
        if rubrique_contrepartie is not None
        else await resolve_compte_tresorerie(db, organisation_id, societe, canal, compte_bancaire_id, caisse_id)
    )
    lignes_produit: list[tuple[int, Decimal]] = []
    if compte_credit_id is not None:
        lignes_produit.append((compte_credit_id, montant))
    elif imputations:
        for poste_id, montant_ligne in imputations:
            compte = await resolve_compte_poste_budgetaire(db, organisation_id, poste_id)
            lignes_produit.append((compte.id, montant_ligne))
    else:
        compte_produit = (
            await resolve_compte_poste_budgetaire(db, organisation_id, budget_poste_id)
            if budget_poste_id is not None
            else await resolve_compte_rubrique(db, organisation_id, rubrique_produit_defaut)
        )
        lignes_produit.append((compte_produit.id, montant))

    taux = await _taux_vers_tenue(
        db, organisation_id=organisation_id, exercice=exercice, devise=devise,
        date_operation=date_operation,
    )

    ecriture = ComptaEcriture(
        organisation_id=organisation_id,
        societe_id=societe.id,
        exercice_id=exercice.id,
        journal_id=journal.id,
        numero=None,
        date_ecriture=date_operation,
        reference_piece=reference_piece,
        libelle=libelle,
        statut="BROUILLON",
        devise=devise,
        taux_change=taux,
        module_origine="encaissements",
        type_origine=type_origine,
        objet_origine_id=origine_id,
        est_automatique=True,
        created_by=created_by,
    )
    db.add(ecriture)
    await db.flush()

    _ajouter_lignes(
        db, ecriture=ecriture, organisation_id=organisation_id, societe_id=societe.id,
        devise=devise, taux=taux,
        lignes=[
            (compte_tresorerie.id, montant, Decimal("0"), libelle),
            *[(compte_id, Decimal("0"), montant_ligne, libelle) for compte_id, montant_ligne in lignes_produit],
        ],
    )
    await db.flush()
    return ecriture


async def reecrire_produits_ecriture_brouillon(
    db: AsyncSession,
    *,
    ecriture: ComptaEcriture,
    produits: list[tuple[int, Decimal]],
) -> None:
    """Refait les lignes de produit d'une écriture d'encaissement au brouillon.

    Sert à la ré-imputation d'un encaissement : le poste a choisi le compte de
    produit, il change, le compte suit. Seul un brouillon s'y prête — il n'a
    pas atteint le Grand Livre, et la base refuse de toucher aux lignes d'une
    écriture validée. La trésorerie (le débit) ne bouge pas ; les lignes sont
    reconstruites au taux de l'écriture, comme à sa génération.

    `produits` : (budget_poste_id, montant) dans la devise de l'écriture ; la
    somme doit égaler le débit, sinon l'écriture ne serait plus équilibrée.
    """
    if ecriture.statut != "BROUILLON":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Seule une écriture au brouillon peut voir ses comptes de produit changer.",
        )
    lignes = (
        await db.execute(
            select(ComptaLigneEcriture)
            .where(ComptaLigneEcriture.ecriture_id == ecriture.id)
            .order_by(ComptaLigneEcriture.ordre)
        )
    ).scalars().all()
    debits = [ligne for ligne in lignes if Decimal(str(ligne.debit or 0)) > 0]
    total_debit = sum((Decimal(str(ligne.debit)) for ligne in debits), Decimal("0"))
    total_produits = sum((montant for _poste, montant in produits), Decimal("0"))
    if total_produits != total_debit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Répartition budgétaire incohérente : les produits ({total_produits}) ne couvrent pas "
                f"la trésorerie de l'écriture ({total_debit})."
            ),
        )
    libelle = debits[0].libelle if debits else ecriture.libelle
    nouvelles: list[tuple[int, Decimal, Decimal, str]] = [
        (ligne.compte_id, Decimal(str(ligne.debit)), Decimal("0"), ligne.libelle) for ligne in debits
    ]
    for poste_id, montant in produits:
        compte = await resolve_compte_poste_budgetaire(db, ecriture.organisation_id, poste_id)
        nouvelles.append((compte.id, Decimal("0"), montant, libelle))

    for ligne in lignes:
        await db.delete(ligne)
    await db.flush()
    _ajouter_lignes(
        db, ecriture=ecriture, organisation_id=ecriture.organisation_id, societe_id=ecriture.societe_id,
        devise=ecriture.devise, taux=Decimal(str(ecriture.taux_change)), lignes=nouvelles,
    )
    await db.flush()


async def generer_ecriture_sortie_fonds(
    db: AsyncSession,
    *,
    organisation_id: int,
    sortie_fonds_id: str,
    date_operation: date,
    montant: Decimal,
    devise: str,
    canal: Literal["CAISSE", "BANQUE"],
    compte_bancaire_id: int | None,
    budget_poste_id: int | None,
    libelle: str,
    created_by=None,
    imputations: list[tuple[int, Decimal]] | None = None,
    rubrique_debit: str | None = None,
    caisse_id: int | None = None,
) -> ComptaEcriture:
    """Débit Charge / Crédit Trésorerie — cf. catalogue §4.5 du dossier d'architecture.

    `imputations` : réservé aux sorties réparties sur plusieurs postes
    budgétaires (ordre de décaissement multi-postes) — une ligne de débit par
    poste `(budget_poste_id, montant_ligne)`, remplace `budget_poste_id` quand
    fourni. La somme des montants doit égaler `montant`.

    `rubrique_debit` : rubrique technique débitée à la place d'une charge, pour
    une sortie qui ne consomme rien — le remboursement d'une recette à
    identifier solde le compte d'attente où elle avait été reçue.
    """
    existing = await _find_existing_ecriture(db, organisation_id, "sorties_fonds", "sortie_fonds", sortie_fonds_id)
    if existing is not None:
        return existing

    if imputations:
        total_impute = sum((m for _, m in imputations), Decimal("0"))
        if total_impute != montant:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Répartition budgétaire incohérente : somme des imputations "
                    f"({total_impute}) différente du montant de la sortie ({montant})."
                ),
            )
    elif budget_poste_id is None and rubrique_debit is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Sortie de fonds sans poste budgétaire : impossible de résoudre le compte de charge.",
        )

    societe = await _get_default_societe(db, organisation_id)
    exercice = await _get_exercice_for_date(db, organisation_id, societe.id, date_operation)
    journal_code = "BQ" if canal == "BANQUE" else "CA"
    journal = await _get_journal(db, organisation_id, societe.id, journal_code)

    compte_tresorerie = await resolve_compte_tresorerie(db, organisation_id, societe, canal, compte_bancaire_id, caisse_id)

    taux = await _taux_vers_tenue(
        db, organisation_id=organisation_id, exercice=exercice, devise=devise,
        date_operation=date_operation,
    )

    ecriture = ComptaEcriture(
        organisation_id=organisation_id,
        societe_id=societe.id,
        exercice_id=exercice.id,
        journal_id=journal.id,
        numero=None,
        date_ecriture=date_operation,
        libelle=libelle,
        statut="BROUILLON",
        devise=devise,
        taux_change=taux,
        module_origine="sorties_fonds",
        type_origine="sortie_fonds",
        objet_origine_id=sortie_fonds_id,
        est_automatique=True,
        created_by=created_by,
    )
    db.add(ecriture)
    await db.flush()

    lignes: list[tuple[int, Decimal, Decimal, str]] = []
    if rubrique_debit is not None:
        compte_debit = await resolve_compte_rubrique(db, organisation_id, rubrique_debit)
        lignes.append((compte_debit.id, montant, Decimal("0"), libelle))
    elif imputations:
        for poste_id, montant_ligne in imputations:
            compte_charge = await resolve_compte_poste_budgetaire(db, organisation_id, poste_id)
            lignes.append((compte_charge.id, montant_ligne, Decimal("0"), libelle))
    else:
        compte_charge = await resolve_compte_poste_budgetaire(db, organisation_id, budget_poste_id)
        lignes.append((compte_charge.id, montant, Decimal("0"), libelle))

    lignes.append((compte_tresorerie.id, Decimal("0"), montant, libelle))

    _ajouter_lignes(
        db, ecriture=ecriture, organisation_id=organisation_id, societe_id=societe.id,
        devise=devise, taux=taux, lignes=lignes,
    )
    await db.flush()
    return ecriture


async def generer_ecriture_retour_caisse(
    db: AsyncSession,
    *,
    organisation_id: int,
    retour_caisse_id: str,
    date_operation: date,
    montant: Decimal,
    devise: str,
    canal: Literal["CAISSE", "BANQUE"],
    compte_bancaire_id: int | None,
    budget_poste_id: int | None,
    libelle: str,
    created_by=None,
    caisse_id: int | None = None,
) -> ComptaEcriture:
    """Débit Trésorerie / Crédit Charge — retour en caisse après une sortie de
    fonds (reliquat d'avance, correction, trop-perçu).

    C'est l'inverse exact de ``generer_ecriture_sortie_fonds`` : la trésorerie
    (caisse ou banque) est débitée du montant rendu, et le compte de charge du
    poste budgétaire d'origine est crédité — la dépense nette est ainsi réduite.
    Une écriture distincte (et non une modification de la sortie) préserve la
    piste d'audit ; l'idempotence est assurée par ``(module, type, objet)``.
    """
    existing = await _find_existing_ecriture(
        db, organisation_id, "retours_caisse", "retour_caisse", retour_caisse_id
    )
    if existing is not None:
        return existing

    if budget_poste_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Retour en trésorerie sans poste budgétaire : impossible de résoudre "
                "le compte de charge à créditer."
            ),
        )

    societe = await _get_default_societe(db, organisation_id)
    exercice = await _get_exercice_for_date(db, organisation_id, societe.id, date_operation)
    journal_code = "BQ" if canal == "BANQUE" else "CA"
    journal = await _get_journal(db, organisation_id, societe.id, journal_code)

    compte_tresorerie = await resolve_compte_tresorerie(
        db, organisation_id, societe, canal, compte_bancaire_id, caisse_id
    )
    compte_charge = await resolve_compte_poste_budgetaire(db, organisation_id, budget_poste_id)

    taux = await _taux_vers_tenue(
        db, organisation_id=organisation_id, exercice=exercice, devise=devise,
        date_operation=date_operation,
    )

    ecriture = ComptaEcriture(
        organisation_id=organisation_id,
        societe_id=societe.id,
        exercice_id=exercice.id,
        journal_id=journal.id,
        numero=None,
        date_ecriture=date_operation,
        libelle=libelle,
        statut="BROUILLON",
        devise=devise,
        taux_change=taux,
        module_origine="retours_caisse",
        type_origine="retour_caisse",
        objet_origine_id=retour_caisse_id,
        est_automatique=True,
        created_by=created_by,
    )
    db.add(ecriture)
    await db.flush()

    _ajouter_lignes(
        db, ecriture=ecriture, organisation_id=organisation_id, societe_id=societe.id,
        devise=devise, taux=taux,
        lignes=[
            (compte_tresorerie.id, montant, Decimal("0"), libelle),  # Débit trésorerie
            (compte_charge.id, Decimal("0"), montant, libelle),      # Crédit charge (dépense réduite)
        ],
    )
    await db.flush()
    return ecriture


async def generer_ecriture_transfert_interne(
    db: AsyncSession,
    *,
    organisation_id: int,
    sortie_fonds_id: str,
    date_operation: date,
    montant: Decimal,
    devise: str,
    compte_origine_bancaire_id: int | None,
    compte_destination_bancaire_id: int | None,
    libelle: str,
    created_by=None,
    module_origine: str = "sorties_fonds",
    caisse_origine_id: int | None = None,
    caisse_destination_id: int | None = None,
) -> ComptaEcriture:
    """Débit Compte destination / Crédit Compte origine — transfert interne de
    trésorerie (versement à la banque, approvisionnement de la caisse, ou
    virement autonome saisi dans le module Transferts), cf. catalogue §4.5 :
    « Transfert interne | OD | Compte destination | Compte origine ». Aucun
    poste budgétaire : ce n'est pas une dépense.

    `compte_origine_bancaire_id`/`compte_destination_bancaire_id` : `None`
    désigne une caisse, précisée par `caisse_origine_id`/`caisse_destination_id`
    (la caisse par défaut à défaut, cf. `resolve_compte_tresorerie`). Un
    transfert caisse → caisse débite et crédite ainsi deux comptes distincts
    dès que chaque caisse a le sien.

    `module_origine` : `sorties_fonds` (versement/approvisionnement enregistré
    comme une sortie) ou `transferts` (virement autonome). Deux modules
    distincts pour que les identifiants d'objet, qui vivent dans des tables
    différentes, ne puissent jamais entrer en collision dans la clé
    d'idempotence.
    """
    existing = await _find_existing_ecriture(
        db, organisation_id, module_origine, "transfert_interne", sortie_fonds_id
    )
    if existing is not None:
        return existing

    societe = await _get_default_societe(db, organisation_id)
    exercice = await _get_exercice_for_date(db, organisation_id, societe.id, date_operation)
    journal = await _get_journal(db, organisation_id, societe.id, "OD")

    compte_origine = await resolve_compte_tresorerie(
        db, organisation_id, societe,
        "CAISSE" if compte_origine_bancaire_id is None else "BANQUE",
        compte_origine_bancaire_id,
        caisse_origine_id,
    )
    compte_destination = await resolve_compte_tresorerie(
        db, organisation_id, societe,
        "CAISSE" if compte_destination_bancaire_id is None else "BANQUE",
        compte_destination_bancaire_id,
        caisse_destination_id,
    )

    taux = await _taux_vers_tenue(
        db, organisation_id=organisation_id, exercice=exercice, devise=devise,
        date_operation=date_operation,
    )

    ecriture = ComptaEcriture(
        organisation_id=organisation_id,
        societe_id=societe.id,
        exercice_id=exercice.id,
        journal_id=journal.id,
        numero=None,
        date_ecriture=date_operation,
        libelle=libelle,
        statut="BROUILLON",
        devise=devise,
        taux_change=taux,
        module_origine=module_origine,
        type_origine="transfert_interne",
        objet_origine_id=sortie_fonds_id,
        est_automatique=True,
        created_by=created_by,
    )
    db.add(ecriture)
    await db.flush()

    _ajouter_lignes(
        db, ecriture=ecriture, organisation_id=organisation_id, societe_id=societe.id,
        devise=devise, taux=taux,
        lignes=[
            (compte_destination.id, montant, Decimal("0"), libelle),
            (compte_origine.id, Decimal("0"), montant, libelle),
        ],
    )
    await db.flush()
    return ecriture


async def generer_ecriture_paie(
    db: AsyncSession,
    *,
    organisation_id: int,
    payroll_entry_id: int,
    devise: str,
    date_operation: date,
    total_brut: Decimal,
    total_net: Decimal,
    total_cnss: Decimal,
    total_ipr: Decimal,
    libelle: str,
    created_by=None,
) -> ComptaEcriture:
    """Écriture de paie (journal SAL) — cf. catalogue §4.5 : « Paie | SAL |
    Charges de personnel (66) | Personnel (42) / Organismes (43) ».

    Débit  : charges de personnel, pour le BRUT ;
    Crédit : personnel — rémunérations dues, pour le NET à payer ;
    Crédit : organismes sociaux, pour la retenue CNSS salarié ;
    Crédit : État — impôts retenus à la source, pour l'IPR.

    C'est la CONSTATATION de la charge, pas son règlement : le paiement des
    salaires reste un décaissement ordinaire (sortie de fonds). Pour éviter de
    comptabiliser la charge deux fois, le poste budgétaire « salaires » doit
    être mappé sur le compte de dette envers le personnel (42), pas sur un
    compte de charge — le règlement solde alors la dette (D 42 / C trésorerie)
    au lieu de recréer une charge. Ce choix est du paramétrage, pas du code.

    Une écriture PAR DEVISE : un run de paie peut mêler des bulletins en USD
    et en CDF, alors qu'une écriture porte une devise unique. La devise fait
    donc partie de la clé d'idempotence.
    """
    objet_origine_id = f"{payroll_entry_id}:{devise}"
    existing = await _find_existing_ecriture(db, organisation_id, "hr", "paie", objet_origine_id)
    if existing is not None:
        return existing

    total_credit = total_net + total_cnss + total_ipr
    if total_brut != total_credit:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Run de paie #{payroll_entry_id} ({devise}) incohérent : brut {total_brut} ≠ "
                f"net {total_net} + CNSS {total_cnss} + IPR {total_ipr} ({total_credit})."
            ),
        )
    if total_brut <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Run de paie #{payroll_entry_id} ({devise}) sans montant : aucune écriture à générer.",
        )

    societe = await _get_default_societe(db, organisation_id)
    exercice = await _get_exercice_for_date(db, organisation_id, societe.id, date_operation)
    journal = await _get_journal(db, organisation_id, societe.id, "SAL")

    compte_charge = await resolve_compte_rubrique(db, organisation_id, RUBRIQUE_PAIE_CHARGES_PERSONNEL)
    compte_personnel = await resolve_compte_rubrique(db, organisation_id, RUBRIQUE_PAIE_PERSONNEL_DU)

    taux = await _taux_vers_tenue(
        db, organisation_id=organisation_id, exercice=exercice, devise=devise,
        date_operation=date_operation,
    )

    ecriture = ComptaEcriture(
        organisation_id=organisation_id,
        societe_id=societe.id,
        exercice_id=exercice.id,
        journal_id=journal.id,
        numero=None,
        date_ecriture=date_operation,
        libelle=libelle,
        statut="BROUILLON",
        devise=devise,
        taux_change=taux,
        module_origine="hr",
        type_origine="paie",
        objet_origine_id=objet_origine_id,
        est_automatique=True,
        created_by=created_by,
    )
    db.add(ecriture)
    await db.flush()

    lignes: list[tuple[int, Decimal, Decimal, str]] = [
        (compte_charge.id, total_brut, Decimal("0"), libelle),
        (compte_personnel.id, Decimal("0"), total_net, libelle),
    ]
    # Les retenues nulles ne produisent pas de ligne : une ligne d'écriture au
    # montant nul est interdite en base (ck_compta_ligne_non_nulle).
    for montant_retenue, code_rubrique in (
        (total_cnss, RUBRIQUE_PAIE_ORGANISMES_SOCIAUX),
        (total_ipr, RUBRIQUE_PAIE_ETAT_IPR),
    ):
        if montant_retenue <= 0:
            continue
        compte_retenue = await resolve_compte_rubrique(db, organisation_id, code_rubrique)
        lignes.append((compte_retenue.id, Decimal("0"), montant_retenue, libelle))

    _ajouter_lignes(
        db, ecriture=ecriture, organisation_id=organisation_id, societe_id=societe.id,
        devise=devise, taux=taux, lignes=lignes,
    )
    await db.flush()
    return ecriture


async def annuler_ecriture_operation(
    db: AsyncSession,
    *,
    organisation_id: int,
    module_origine: str,
    type_origine: str,
    objet_origine_id: str,
    motif: str,
    user_id=None,
    date_annulation: date | None = None,
) -> ComptaEcriture | None:
    """Annule l'écriture générée par une opération métier annulée (cf. §4.4).

    Trois cas, selon l'état de l'écriture d'origine :
    - **aucune écriture** (opération antérieure à l'activation du module, ou
      organisation sans comptabilité) → rien à faire, retourne `None` ;
    - **BROUILLON** → passage direct à ANNULEE : le brouillon n'a jamais
      atteint le Grand Livre, une contre-passation n'aurait rien à annuler et
      polluerait le journal de deux écritures fantômes ;
    - **VALIDEE / CLOTUREE** → contre-passation datée du jour de l'annulation
      (l'écriture d'origine n'est jamais modifiée).

    Idempotent : une écriture déjà ANNULEE est retournée telle quelle.
    """
    ecriture = await _find_existing_ecriture(
        db, organisation_id, module_origine, type_origine, objet_origine_id
    )
    if ecriture is None:
        return None
    if ecriture.statut == "ANNULEE":
        return ecriture

    if ecriture.statut == "BROUILLON":
        ecriture.statut = "ANNULEE"
        ecriture.motif_annulation = (motif or "").strip() or "Opération d'origine annulée"
        ecriture.annule_par = user_id
        ecriture.annule_le = datetime.now(timezone.utc)
        ecriture.updated_at = ecriture.annule_le
        await db.flush()
        return ecriture

    return await contrepasser_ecriture(
        db,
        ecriture_id=ecriture.id,
        organisation_id=organisation_id,
        user_id=user_id,
        motif=motif,
        date_contrepassation=date_annulation,
    )
