from __future__ import annotations

import json
import enum
from dataclasses import dataclass
from decimal import Decimal
from datetime import date, datetime, time, timezone
from pathlib import Path
import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.db.session import get_db
from app.models.budget import BudgetExercice, BudgetPoste, StatutBudget
from app.models.budget_audit_log import BudgetAuditLog
from app.models.budget_commentaire import BudgetPosteCommentaire
from app.models.encaissement import Encaissement
from app.models.service import Service
from app.models.service_rubrique import ServiceRubrique
from app.models.ligne_requisition import LigneRequisition
from app.models.requisition import Requisition
from app.models.sortie_fonds import SortieFonds
from app.models.print_settings import PrintSettings
from app.models.service_rubrique import ServiceRubrique
from app.models.user import User
from app.modules.comptabilite.models import ComptaMappingPosteBudgetaire
from app.services.budget_execution import (
    recettes_realisees_par_poste,
    bornes_periode,
    part_ecoulee,
    realise_par_poste,
    valider_periode_exercice,
)
from app.services.budget_engagement import ecarts_engagement, resynchroniser_engagements
from app.services.audit_service import log_action
from app.services.forecasting import PENDING_REQUISITION_STATUSES
from app.services.report_creances import (
    annuler_reports_exercice,
    apercu_report_exercice,
    reporter_creances_exercice,
    synthese_reports,
)
from app.services.service_access import can_view_all_services, get_user_service_ids
from app.utils.budget_code import cle_tri_code_budget
from app.schemas.budget import (
    BudgetPosteArrieresUpdate,
    BudgetAuditLogOut,
    BudgetClotureRequest,
    BudgetCommentaireCreate,
    BudgetCommentaireGeneralOut,
    BudgetCommentaireGeneralUpdate,
    BudgetCommentaireOut,
    BudgetCommentaireUpdate,
    BudgetCommentairesResponse,
    BudgetExerciseCreate,
    BudgetExerciseSummary,
    BudgetExercisesResponse,
    BudgetPosteCreate,
    BudgetPosteSummary,
    BudgetPosteTree,
    BudgetPosteUpdate,
    BudgetPostesResponse,
    BudgetPostesTreeResponse,
    BudgetLinesResponse,
    BudgetLinesTreeResponse,
    BudgetLineSummary,
    BudgetLineCreate,
    BudgetLineUpdate,
    BudgetPosteImportRequest,
    BudgetPosteImportResponse,
)

router = APIRouter()

REPLACE_BUDGET_CONFIRMATION = "REMPLACER BUDGET"


@dataclass(slots=True)
class _BudgetTreeLine:
    id: int
    exercice_id: int
    code: str
    libelle: str
    parent_code: str | None
    parent_id: int | None
    type: str | None
    active: bool
    is_global: bool
    inclure_dans_calculs: bool = True
    code_poste_arrieres: str | None = None
    montant_prevu: Decimal = Decimal("0")
    montant_engage: Decimal = Decimal("0")
    montant_paye: Decimal = Decimal("0")
    montant_paye_cumule: Decimal = Decimal("0")
    montant_prevu_a_date: Decimal = Decimal("0")


async def _get_or_create_budget_exercice(
    db: AsyncSession,
    *,
    organisation_id: int,
    annee: int,
    statut: StatutBudget = StatutBudget.BROUILLON,
) -> BudgetExercice:
    result = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == organisation_id,
        )
    )
    exercice = result.scalar_one_or_none()
    if exercice is not None:
        return exercice

    try:
        async with db.begin_nested():
            exercice = BudgetExercice(annee=annee, statut=statut, organisation_id=organisation_id)
            db.add(exercice)
            await db.flush()
            return exercice
    except IntegrityError:
        result = await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.annee == annee,
                BudgetExercice.organisation_id == organisation_id,
            )
        )
        exercice = result.scalar_one_or_none()
        if exercice is None:
            raise
        return exercice


def _base_consomme(
    *, is_depense: bool, montant_engage: Decimal, montant_paye: Decimal
) -> Decimal:
    """Part du crédit déjà consommée par un poste.

    Une seule définition du disponible dans toute l'application : celle que le
    contrôle de saisie applique (`prévu - engagé`). L'affichage retenait
    auparavant `prévu - payé` pour les dépenses, plus large que le contrôle : la
    page budget promettait un crédit que la création de réquisition refusait.

    Le `max` couvre la sortie de fonds directe, payée sans réquisition et donc
    sans engagement préalable : elle consomme le crédit sans l'avoir gelé, et
    ignorer `montant_paye` surestimerait le disponible.

    Les postes de recettes n'ont pas de circuit d'engagement : `montant_engage`
    y porte le réalisé, `montant_paye` le suit.
    """
    if is_depense:
        return max(Decimal(montant_engage or 0), Decimal(montant_paye or 0))
    return Decimal(montant_engage or 0)


async def _active_recettes_by_poste(
    db: AsyncSession,
    *,
    tenant_id: int,
    poste_ids: list[int],
    service_id: int | None = None,
) -> dict[int, Decimal]:
    # Lu dans le registre des imputations, et non plus en cumulant les notes
    # par poste d'en-tête : une note mêlant deux postes rangeait tout son
    # montant sous un seul, alors que le paiement l'avait réparti.
    if not poste_ids:
        return {}
    return await recettes_realisees_par_poste(
        db, organisation_id=tenant_id, poste_ids=poste_ids, service_id=service_id
    )


async def _appliquer_periode(
    db: AsyncSession,
    *,
    tenant_id: int,
    lines: list[_BudgetTreeLine],
    annee: int,
    date_debut: date | None,
    date_fin: date | None,
    service_id: int | None,
) -> None:
    """Réécrit le réalisé des lignes sur la période demandée.

    `montant_paye` des postes est un cumul à l'instant présent : il ne se filtre
    pas, il se recalcule depuis les mouvements (voir
    `app/services/budget_execution.py`). L'engagé, lui, reste celui du jour : le
    système ne conserve aucun historique d'engagement, et un montant inventé
    serait pire qu'une colonne assumée « à ce jour ».
    """
    if date_debut is None and date_fin is None:
        # Sans période, le réalisé est le cumul à ce jour : le repère est donc
        # la prévision ramenée à aujourd'hui (entière pour un exercice passé,
        # nulle pour un exercice à venir).
        part = part_ecoulee(annee, None)
        for line in lines:
            line.montant_paye_cumule = line.montant_paye
            line.montant_prevu_a_date = (Decimal(line.montant_prevu or 0) * part).quantize(Decimal("0.01"))
        return

    valider_periode_exercice(annee, date_debut, date_fin)
    debut, fin = bornes_periode(date_debut, date_fin)
    periode = await realise_par_poste(
        db,
        organisation_id=tenant_id,
        date_debut=debut,
        date_fin=fin,
        service_id=service_id,
    )
    ouverture, _ = bornes_periode(date(annee, 1, 1), None)
    cumul = (
        periode
        if debut is None or debut <= ouverture
        else await realise_par_poste(
            db,
            organisation_id=tenant_id,
            date_debut=ouverture,
            date_fin=fin,
            service_id=service_id,
        )
    )
    part = part_ecoulee(annee, date_fin)
    for line in lines:
        line.montant_paye = periode.get(line.id, Decimal("0"))
        line.montant_paye_cumule = cumul.get(line.id, Decimal("0"))
        line.montant_prevu_a_date = (Decimal(line.montant_prevu or 0) * part).quantize(Decimal("0.01"))


async def _log_budget_change(
    db: AsyncSession,
    *,
    exercice_id: int | None,
    budget_poste_id: int | None,
    action: str,
    field_name: str,
    old_value: Decimal | None,
    new_value: Decimal | None,
    user: User,
) -> None:
    db.add(
        BudgetAuditLog(
            organisation_id=user.organisation_id,
            exercice_id=exercice_id,
            budget_poste_id=budget_poste_id,
            action=action,
            field_name=field_name,
            old_value=old_value,
            new_value=new_value,
            user_id=user.id,
        )
    )


async def _is_locked_exercise(exercice_id: int, db: AsyncSession, organisation_id: int) -> bool:
    """Un exercice dont les postes ne se modifient plus.

    La règle suit le calendrier, pas le classement : est verrouillé un exercice
    clôturé — c'est le sens du mot — ou antérieur à l'année civile, parce que le
    passé ne se réécrit pas. Un exercice à venir, lui, ne verrouille rien.

    Jusqu'ici le seul exercice modifiable était le plus récent
    (`annee < max(annee)`). Ouvrir le budget N+1 en novembre gelait donc N :
    plus un poste à ajuster, et même sa clôture de fin d'année était refusée
    avec « Exercice verrouillé (année antérieure) ». Préparer l'année suivante
    ne doit pas coûter l'année en cours.
    """
    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.id == exercice_id,
            BudgetExercice.organisation_id == organisation_id,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice is None:
        return False
    if exercice.statut == StatutBudget.CLOTURE:
        return True
    return exercice.annee < datetime.now(timezone.utc).year


async def _resolve_parent_link(
    db: AsyncSession,
    *,
    exercice_id: int,
    parent_id: int | None,
    parent_code: str | None,
    organisation_id: int,
) -> tuple[int | None, str | None]:
    parent_code = _normalize_budget_code(parent_code) if parent_code else None
    if parent_id is None and not parent_code:
        return None, None

    parent_line: BudgetPoste | None = None
    if parent_id is not None:
        res = await db.execute(
            select(BudgetPoste).where(
                BudgetPoste.id == parent_id,
                BudgetPoste.is_deleted.is_(False),
                BudgetPoste.organisation_id == organisation_id,
            )
        )
        parent_line = res.scalar_one_or_none()
        if parent_line is None or parent_line.exercice_id != exercice_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rubrique parente invalide")
        if parent_code and parent_code != parent_line.code:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rubrique parente incohérente")
        return parent_line.id, parent_line.code

    if parent_code:
        res = await db.execute(
            select(BudgetPoste).where(
                BudgetPoste.exercice_id == exercice_id,
                BudgetPoste.code == parent_code,
                BudgetPoste.is_deleted.is_(False),
                BudgetPoste.organisation_id == organisation_id,
            )
        )
        parent_lines = res.scalars().all()
        if len(parent_lines) > 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Plusieurs postes parents trouvés pour le code {parent_code}.",
            )
        if parent_lines:
            return parent_lines[0].id, parent_lines[0].code
        return None, parent_code

    return None, None


def _normalize_budget_code(value: str | None) -> str | None:
    if not value:
        return None
    code = value.strip()
    code = re.sub(r"\s+", "", code)
    code = re.sub(r"\.+", ".", code)
    code = code.strip(".")
    return code or None


def _split_budget_code(code: str) -> list[str]:
    normalized = _normalize_budget_code(code) or ""
    return [part for part in normalized.split(".") if part]


async def _ensure_budget_parent_chain(
    db: AsyncSession,
    *,
    exercice_id: int,
    organisation_id: int,
    type_value: str,
    parent_code: str,
    existing_by_code: dict[str, BudgetPoste],
) -> tuple[int | None, str | None]:
    parts = _split_budget_code(parent_code)
    if not parts:
        return None, None

    current_parent_id: int | None = None
    current_parent_code: str | None = None
    for depth, part in enumerate(parts, start=1):
        prefix = ".".join(parts[:depth])
        normalized_prefix = (_normalize_budget_code(prefix) or "").lower()
        if not normalized_prefix:
            continue
        existing = existing_by_code.get(normalized_prefix)
        if existing is None:
            parent_line = BudgetPoste(
                organisation_id=organisation_id,
                exercice_id=exercice_id,
                code=prefix,
                libelle=f"Groupe {prefix}",
                parent_id=current_parent_id,
                parent_code=current_parent_code,
                type=type_value,
                active=True,
                montant_prevu=0,
                montant_engage=0,
                montant_paye=0,
                is_deleted=False,
            )
            db.add(parent_line)
            await db.flush()
            existing_by_code[normalized_prefix] = parent_line
            current_parent_id = parent_line.id
            current_parent_code = parent_line.code
            continue

        if current_parent_id is not None and existing.parent_id != current_parent_id:
            existing.parent_id = current_parent_id
            existing.parent_code = current_parent_code
        if existing.is_deleted:
            existing.is_deleted = False
            existing.deleted_at = None
            existing.deleted_by = None
        if not existing.type:
            existing.type = type_value
        await db.flush()
        current_parent_id = existing.id
        current_parent_code = existing.code

    return current_parent_id, current_parent_code


async def _has_children(db: AsyncSession, line_id: int) -> bool:
    res = await db.execute(
        select(func.count())
        .select_from(BudgetPoste)
        .where(
            BudgetPoste.parent_id == line_id,
            BudgetPoste.id != line_id,
            BudgetPoste.is_deleted.is_(False),
        )
    )
    return res.scalar_one() > 0


def _json_safe(value):
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _model_payload(row) -> dict:
    return {column.name: _json_safe(getattr(row, column.name)) for column in row.__table__.columns}


async def _write_budget_replace_backup(
    db: AsyncSession,
    *,
    organisation_id: int,
    exercice: BudgetExercice,
) -> str:
    postes_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.organisation_id == organisation_id,
            BudgetPoste.exercice_id == exercice.id,
        )
    )
    postes = postes_res.scalars().all()
    poste_ids = [poste.id for poste in postes]

    service_rubriques = []
    mappings = []
    audit_logs = []
    if poste_ids:
        service_res = await db.execute(
            select(ServiceRubrique).where(ServiceRubrique.budget_poste_id.in_(poste_ids))
        )
        service_rubriques = service_res.scalars().all()
        mappings_res = await db.execute(
            select(ComptaMappingPosteBudgetaire).where(
                ComptaMappingPosteBudgetaire.organisation_id == organisation_id,
                ComptaMappingPosteBudgetaire.budget_poste_id.in_(poste_ids),
            )
        )
        mappings = mappings_res.scalars().all()
        audit_res = await db.execute(
            select(BudgetAuditLog).where(
                BudgetAuditLog.organisation_id == organisation_id,
                (
                    (BudgetAuditLog.exercice_id == exercice.id)
                    | (BudgetAuditLog.budget_poste_id.in_(poste_ids))
                ),
            )
        )
        audit_logs = audit_res.scalars().all()

    payload = {
        "operation": "budget_import_replace_exercise",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "organisation_id": organisation_id,
        "exercice": _model_payload(exercice),
        "budget_postes": [_model_payload(row) for row in postes],
        "service_rubriques": [_model_payload(row) for row in service_rubriques],
        "compta_mapping_poste_budgetaire": [_model_payload(row) for row in mappings],
        "budget_audit_logs": [_model_payload(row) for row in audit_logs],
    }

    backup_dir = Path("backups")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    backup_path = backup_dir / f"budget_import_replace_org{organisation_id}_{exercice.annee}_{stamp}.json"
    backup_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if not backup_path.exists() or backup_path.stat().st_size <= 0:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Sauvegarde budget vide ou absente")
    return str(backup_path)


async def _assert_budget_replace_has_no_operational_refs(
    db: AsyncSession,
    *,
    organisation_id: int,
    poste_ids: list[int],
) -> None:
    if not poste_ids:
        return
    checks = [
        ("encaissements", Encaissement, Encaissement.id, Encaissement.budget_poste_id),
        ("lignes_requisition", LigneRequisition, LigneRequisition.id, LigneRequisition.budget_poste_id),
        ("sorties_fonds", SortieFonds, SortieFonds.id, SortieFonds.budget_poste_id),
    ]
    blocking: list[dict] = []
    for table_name, model, id_column, budget_column in checks:
        res = await db.execute(
            select(id_column)
            .where(
                model.organisation_id == organisation_id,
                budget_column.in_(poste_ids),
            )
            .limit(10)
        )
        ids = [str(item) for item in res.scalars().all()]
        if ids:
            blocking.append({"table": table_name, "ids": ids})
    if blocking:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "message": "Remplacement impossible: des opérations référencent encore des postes budgétaires.",
                "references": blocking,
            },
        )


async def _delete_budget_exercise_poste_settings(
    db: AsyncSession,
    *,
    organisation_id: int,
    exercice_id: int,
    poste_ids: list[int],
) -> None:
    if not poste_ids:
        return
    await db.execute(delete(ServiceRubrique).where(ServiceRubrique.budget_poste_id.in_(poste_ids)))
    await db.execute(
        delete(ComptaMappingPosteBudgetaire).where(
            ComptaMappingPosteBudgetaire.organisation_id == organisation_id,
            ComptaMappingPosteBudgetaire.budget_poste_id.in_(poste_ids),
        )
    )
    await db.execute(
        delete(BudgetAuditLog).where(
            BudgetAuditLog.organisation_id == organisation_id,
            (
                (BudgetAuditLog.exercice_id == exercice_id)
                | (BudgetAuditLog.budget_poste_id.in_(poste_ids))
            ),
        )
    )
    await db.execute(
        update(BudgetPoste)
        .where(
            BudgetPoste.organisation_id == organisation_id,
            BudgetPoste.exercice_id == exercice_id,
        )
        .values(parent_id=None, parent_code=None)
    )
    await db.execute(
        delete(BudgetPoste).where(
            BudgetPoste.organisation_id == organisation_id,
            BudgetPoste.exercice_id == exercice_id,
        )
    )


async def _relink_budget_commentaires(
    db: AsyncSession,
    *,
    organisation_id: int,
    exercice_id: int,
) -> None:
    """Réattache les commentaires aux postes de l'exercice via leur code.

    Appelé après un import : le code est l'identité qui traverse un
    remplacement, `budget_poste_id` n'est qu'un raccourci qu'il faut refaire
    pointer sur les nouveaux ids.
    """
    await db.execute(
        update(BudgetPosteCommentaire)
        .where(
            BudgetPosteCommentaire.organisation_id == organisation_id,
            BudgetPosteCommentaire.exercice_id == exercice_id,
        )
        .values(
            budget_poste_id=(
                select(BudgetPoste.id)
                .where(
                    BudgetPoste.organisation_id == organisation_id,
                    BudgetPoste.exercice_id == exercice_id,
                    BudgetPoste.code == BudgetPosteCommentaire.code,
                    BudgetPoste.is_deleted.is_(False),
                )
                .limit(1)
                .scalar_subquery()
            )
        )
    )


async def _ajouter_commentaires_importes(
    db: AsyncSession,
    *,
    exercice: BudgetExercice,
    user: User,
    commentaires: list[tuple[BudgetPoste, str]],
) -> int:
    """Verse au fil de chaque ligne le commentaire lu dans le fichier importé.

    Le fil est en ajout seul : un texte différent s'ajoute aux précédents, et un
    texte déjà présent n'est pas répété quand on réimporte le même fichier.
    """
    if not commentaires:
        return 0
    connus = {
        (code, texte)
        for code, texte in (
            await db.execute(
                select(BudgetPosteCommentaire.code, BudgetPosteCommentaire.texte).where(
                    BudgetPosteCommentaire.organisation_id == exercice.organisation_id,
                    BudgetPosteCommentaire.exercice_id == exercice.id,
                )
            )
        ).all()
    }
    auteur_nom = f"{getattr(user, 'prenom', '') or ''} {getattr(user, 'nom', '') or ''}".strip()
    nouveaux = [(poste, texte) for poste, texte in commentaires if (poste.code, texte) not in connus]
    for poste, texte in nouveaux:
        db.add(
            BudgetPosteCommentaire(
                organisation_id=exercice.organisation_id,
                exercice_id=exercice.id,
                code=poste.code,
                budget_poste_id=poste.id,
                texte=texte,
                statut_budget=exercice.statut.value if exercice.statut else None,
                auteur_id=user.id,
                auteur_nom=auteur_nom or user.email,
            )
        )
    await db.flush()
    return len(nouveaux)


async def _propager_inclusion(db: AsyncSession, racine: BudgetPoste, inclure: bool) -> None:
    """Applique le drapeau « inclure dans les calculs » à toute la branche.

    Le drapeau est matérialisé sur chaque ligne plutôt que déduit des ancêtres à
    la lecture : les totaux sont calculés à cinq endroits différents (SQL de la
    synthèse, arbre de l'écran, formules du classeur Excel, PDF), et seul un
    drapeau autoportant y reste juste sans réimplémenter partout la remontée
    d'arborescence. Conséquence assumée : réinclure un poste réinclut toute sa
    branche, y compris des sous-postes exclus individuellement auparavant.
    """
    frontiere = [racine.id]
    while frontiere:
        enfants = list(
            (
                await db.execute(
                    select(BudgetPoste).where(
                        BudgetPoste.parent_id.in_(frontiere),
                        BudgetPoste.organisation_id == racine.organisation_id,
                        BudgetPoste.is_deleted.is_(False),
                    )
                )
            )
            .scalars()
            .all()
        )
        frontiere = []
        for enfant in enfants:
            if enfant.inclure_dans_calculs != inclure:
                enfant.inclure_dans_calculs = inclure
            frontiere.append(enfant.id)


async def _refresh_parent_totals(db: AsyncSession, parent_id: int | None) -> None:
    current_id = parent_id
    visited: set[int] = set()
    while current_id and current_id not in visited:
        visited.add(current_id)
        # Un sous-poste hors calcul ne remonte pas dans son parent : le total
        # d'un parent alimente le total général, l'y laisser reviendrait à ne
        # jamais pouvoir exclure une feuille.
        total_res = await db.execute(
            select(func.coalesce(func.sum(BudgetPoste.montant_prevu), 0)).where(
                BudgetPoste.parent_id == current_id,
                BudgetPoste.is_deleted.is_(False),
                BudgetPoste.inclure_dans_calculs.is_(True),
            )
        )
        total = Decimal(total_res.scalar_one() or 0)
        parent_res = await db.execute(select(BudgetPoste).where(BudgetPoste.id == current_id))
        parent = parent_res.scalar_one_or_none()
        if parent is None:
            break
        parent.montant_prevu = total
        await db.flush()
        current_id = parent.parent_id


def _build_tree_nodes(lines: list[BudgetPoste]) -> list[dict]:
    nodes: dict[int, dict] = {}
    by_code: dict[tuple[int, str], dict] = {}
    for line in lines:
        node = {"line": line, "children": []}
        nodes[line.id] = node
        if line.code:
            by_code[(line.exercice_id, line.code)] = node

    roots: list[dict] = []
    for line in lines:
        node = nodes[line.id]
        parent_node = None
        if line.parent_id:
            parent_node = nodes.get(line.parent_id)
        elif line.parent_code:
            parent_node = by_code.get((line.exercice_id, line.parent_code))
        if parent_node and parent_node is not node:
            parent_node["children"].append(node)
        else:
            roots.append(node)

    def _sort_children(item: dict) -> None:
        item["children"].sort(key=lambda child: cle_tri_code_budget(child["line"].code))
        for child in item["children"]:
            _sort_children(child)

    roots.sort(key=lambda child: cle_tri_code_budget(child["line"].code))
    for root in roots:
        _sort_children(root)

    return roots


def _compute_tree_totals(node: dict) -> dict:
    children = node["children"]
    if children:
        totals = {
            "montant_prevu": Decimal("0"),
            "montant_engage": Decimal("0"),
            "montant_paye": Decimal("0"),
            "montant_paye_cumule": Decimal("0"),
            "montant_prevu_a_date": Decimal("0"),
        }
        for child in children:
            # Les totaux de l'enfant sont calculés dans tous les cas : la ligne
            # exclue reste affichée avec ses propres montants. Seule son
            # addition au parent est sautée.
            child_totals = _compute_tree_totals(child)
            if not getattr(child["line"], "inclure_dans_calculs", True):
                continue
            totals["montant_prevu"] += child_totals["montant_prevu"]
            totals["montant_engage"] += child_totals["montant_engage"]
            totals["montant_paye"] += child_totals["montant_paye"]
            totals["montant_paye_cumule"] += child_totals["montant_paye_cumule"]
            totals["montant_prevu_a_date"] += child_totals["montant_prevu_a_date"]
    else:
        line = node["line"]
        totals = {
            "montant_prevu": Decimal(line.montant_prevu or 0),
            "montant_engage": Decimal(line.montant_engage or 0),
            "montant_paye": Decimal(line.montant_paye or 0),
            "montant_paye_cumule": Decimal(getattr(line, "montant_paye_cumule", 0) or 0),
            "montant_prevu_a_date": Decimal(getattr(line, "montant_prevu_a_date", 0) or 0),
        }

    line = node["line"]
    is_depense = (line.type or "").upper() == "DEPENSE"
    base_consomme = _base_consomme(
        is_depense=is_depense,
        montant_engage=totals["montant_engage"],
        montant_paye=totals["montant_paye"],
    )
    disponible = totals["montant_prevu"] - base_consomme
    if totals["montant_prevu"] > 0:
        pourcentage = (base_consomme / totals["montant_prevu"]) * Decimal("100")
    else:
        pourcentage = Decimal("0")

    totals["montant_disponible"] = disponible
    totals["pourcentage_consomme"] = pourcentage
    node["totals"] = totals
    return totals


def _node_to_tree_schema(node: dict) -> BudgetPosteTree:
    line = node["line"]
    totals = node.get("totals") or _compute_tree_totals(node)
    return BudgetPosteTree(
        id=line.id,
        code=line.code,
        libelle=line.libelle,
        parent_code=line.parent_code,
        parent_id=line.parent_id,
        type=line.type,
        active=line.active,
        is_global=line.is_global,
        inclure_dans_calculs=line.inclure_dans_calculs,
        code_poste_arrieres=line.code_poste_arrieres,
        montant_prevu=totals["montant_prevu"],
        montant_engage=totals["montant_engage"],
        montant_paye=totals["montant_paye"],
        montant_paye_cumule=totals["montant_paye_cumule"],
        montant_prevu_a_date=totals["montant_prevu_a_date"],
        montant_disponible=totals["montant_disponible"],
        pourcentage_consomme=totals["pourcentage_consomme"],
        children=[_node_to_tree_schema(child) for child in node["children"]],
    )


@router.get("/engagements/ecarts")
async def lister_ecarts_engagement(
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Postes dont l'engagement stocké diverge du calcul sur les lignes.

    `montant_engage` est une valeur dérivée (cf. app/services/budget_engagement.py) :
    en régime normal cette liste est vide. Un écart signale une transition de
    workflow qui n'a pas déclenché son recalcul — c'est le filet de sécurité qui
    a manqué le jour où une réquisition rejetée gardait son montant engagé.
    """
    if (user.role or "").lower() not in {"admin", "super_admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé aux administrateurs")
    ecarts = await ecarts_engagement(db, tenant_id=tenant_id)
    return {"nombre": len(ecarts), "ecarts": ecarts}


@router.post("/engagements/reconcilier")
async def reconcilier_engagements(
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Recale `montant_engage` sur les lignes des réquisitions engageantes."""
    if (user.role or "").lower() not in {"admin", "super_admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé aux administrateurs")
    ecarts = await ecarts_engagement(db, tenant_id=tenant_id)
    ajustes = await resynchroniser_engagements(db, tenant_id=tenant_id)
    for ecart in ecarts:
        await _log_budget_change(
            db,
            exercice_id=ecart["exercice_id"],
            budget_poste_id=ecart["budget_poste_id"],
            action="RECONCILIATION_ENGAGEMENT",
            field_name="montant_engage",
            old_value=ecart["montant_engage_stocke"],
            new_value=ecart["montant_engage_theorique"],
            user=user,
        )
    await db.commit()
    return {"postes_ajustes": ajustes, "ecarts_corriges": ecarts}


@router.post("/exercices/{annee}/cloture", dependencies=[Depends(has_permission("treso.budget.validate"))])
async def close_budget_exercise(
    annee: int,
    payload: BudgetClotureRequest | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = result.scalar_one_or_none()
    if exercice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exercice introuvable")
    # Clôturer un exercice à venir n'a pas de sens : il n'a rien exécuté. Un
    # exercice passé resté ouvert, en revanche, doit pouvoir l'être — c'est même
    # la seule façon de le refermer.
    if exercice.annee > datetime.now(timezone.utc).year:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"L'exercice {exercice.annee} n'a pas commencé : il ne peut pas être clôturé.",
        )
    if exercice.statut == StatutBudget.CLOTURE:
        return {"ok": True, "statut": exercice.statut.value, "report": None}
    # Les notes restées impayées ne tombent pas avec l'exercice : leur reste dû
    # passe sur les arriérés de N+1, dans la même transaction que la clôture.
    # S'il manque un poste d'arriérés, rien n'est reporté et rien n'est clôturé.
    # Les postes désignés dans la fenêtre de clôture suivent le même sort.
    if payload and payload.postes_arrieres:
        await _designer_postes_arrieres(db, exercice=exercice, choix=payload.postes_arrieres, user=user)
    report = await reporter_creances_exercice(
        db, organisation_id=tenant_id, exercice=exercice, user_id=user.id
    )
    exercice.statut = StatutBudget.CLOTURE
    await db.commit()
    return {"ok": True, "statut": exercice.statut.value, "report": report}


@router.post("/exercices/{annee}/ouvrir", dependencies=[Depends(has_permission("treso.budget.validate"))])
async def reopen_budget_exercise(
    annee: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = result.scalar_one_or_none()
    if exercice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exercice introuvable")
    if exercice.statut != StatutBudget.CLOTURE:
        return {"ok": True, "statut": exercice.statut.value if exercice.statut else None}
    # Rouvert, l'exercice reprend ses créances : les reports vers N+1 sont
    # annulés, et refusés s'ils ont déjà servi à un versement.
    reports_annules = await annuler_reports_exercice(
        db, organisation_id=tenant_id, exercice=exercice, user_id=user.id
    )
    exercice.statut = StatutBudget.VOTE
    await db.commit()
    return {"ok": True, "statut": exercice.statut.value, "reports_annules": reports_annules}


async def _exercice_de_l_annee(db: AsyncSession, *, annee: int, tenant_id: int) -> BudgetExercice:
    exercice = (
        await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.annee == annee,
                BudgetExercice.organisation_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if exercice is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exercice introuvable")
    return exercice


@router.post("/exercices/{annee}/reporter-creances", dependencies=[Depends(has_permission("treso.budget.validate"))])
async def reporter_creances(
    annee: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Reporte en arriérés les notes impayées d'un exercice déjà clôturé.

    La clôture le fait d'elle-même. Cet appel sert aux exercices clôturés avant
    que le report existe — leurs notes impayées ne peuvent plus être encaissées
    tant qu'elles n'ont pas été reportées — et se rejoue sans double report.
    """
    exercice = await _exercice_de_l_annee(db, annee=annee, tenant_id=tenant_id)
    if exercice.statut != StatutBudget.CLOTURE:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"L'exercice {annee} est ouvert : ses créances seront reportées à sa clôture.",
        )
    report = await reporter_creances_exercice(db, organisation_id=tenant_id, exercice=exercice, user_id=user.id)
    await db.commit()
    return report


@router.get("/exercices/{annee}/apercu-cloture", dependencies=[Depends(has_permission("treso.budget.validate"))])
async def apercu_cloture(
    annee: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Ce que la clôture ferait passer en arriérés, poste par poste. N'écrit rien."""
    exercice = await _exercice_de_l_annee(db, annee=annee, tenant_id=tenant_id)
    return await apercu_report_exercice(db, organisation_id=tenant_id, exercice=exercice)


@router.get("/exercices/{annee}/reports-creances")
async def lister_reports_creances(
    annee: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Par poste : ce que l'exercice a reporté en arriérés, et ce qu'il en a reçu."""
    exercice = await _exercice_de_l_annee(db, annee=annee, tenant_id=tenant_id)
    return await synthese_reports(db, organisation_id=tenant_id, exercice=exercice)


async def _designer_poste_arrieres(db: AsyncSession, *, line: BudgetPoste, code: str | None, user: User) -> None:
    """Pose le poste d'arriérés d'une ligne de recette et le journalise, sans valider la transaction."""
    if (line.type or "").upper() != "RECETTE":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Seul un poste de recette porte des créances à reporter.",
        )
    ancien = line.code_poste_arrieres
    code = (code or "").strip()
    nouveau = (_normalize_budget_code(code) or code) if code else None
    line.code_poste_arrieres = nouveau
    await log_action(
        db,
        user_id=user.id,
        action="BUDGET_POSTE_ARRIERES_DEFINI",
        target_table="budget_postes",
        target_id=str(line.id),
        old_value={"code_poste_arrieres": ancien},
        new_value={"code_poste_arrieres": nouveau},
    )


async def _designer_postes_arrieres(
    db: AsyncSession, *, exercice: BudgetExercice, choix: dict[int, str], user: User
) -> None:
    """Les postes d'arriérés choisis dans la fenêtre de clôture ; ceux qui ne changent pas sont laissés."""
    lignes = {
        line.id: line
        for line in (
            await db.execute(
                select(BudgetPoste).where(
                    BudgetPoste.id.in_(choix),
                    BudgetPoste.exercice_id == exercice.id,
                    BudgetPoste.organisation_id == exercice.organisation_id,
                )
            )
        ).scalars().all()
    }
    if len(lignes) != len(choix):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Poste introuvable dans le budget {exercice.annee}."
        )
    changes = [
        (lignes[poste_id], code) for poste_id, code in choix.items()
        if (code or "").strip() != (lignes[poste_id].code_poste_arrieres or "").strip()
    ]
    if not changes:
        return
    # Le même droit que depuis le menu de la ligne : clôturer n'y suffit pas.
    await has_permission("treso.budget.update")(user=user, db=db)
    for line, code in changes:
        await _designer_poste_arrieres(db, line=line, code=code, user=user)
    await db.flush()


@router.put("/postes/{poste_id}/poste-arrieres", response_model=BudgetPosteSummary, dependencies=[Depends(has_permission("treso.budget.update"))])
async def definir_poste_arrieres(
    poste_id: int,
    payload: BudgetPosteArrieresUpdate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPosteSummary:
    """Désigne le poste qui reprend, à la clôture, ce qui reste dû sur celui-ci.

    Séparé de la modification d'un poste, qui est refusée dès qu'un encaissement
    y est rattaché — c'est-à-dire justement sur les postes qui ont des créances.
    Ce réglage ne touche ni les montants ni l'historique : il vaut aussi sur un
    exercice clôturé, dont on rattrape les reports.
    """
    line = (
        await db.execute(
            select(BudgetPoste).where(
                BudgetPoste.id == poste_id,
                BudgetPoste.organisation_id == tenant_id,
                BudgetPoste.is_deleted.is_(False),
            )
        )
    ).scalar_one_or_none()
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ligne budgétaire introuvable")
    await _designer_poste_arrieres(db, line=line, code=payload.code_poste_arrieres, user=user)
    await db.commit()
    await db.refresh(line)
    return BudgetPosteSummary(
        id=line.id,
        code=line.code,
        libelle=line.libelle,
        parent_code=line.parent_code,
        parent_id=line.parent_id,
        type=line.type,
        active=line.active,
        is_global=line.is_global,
        inclure_dans_calculs=line.inclure_dans_calculs,
        code_poste_arrieres=line.code_poste_arrieres,
        montant_prevu=Decimal(line.montant_prevu or 0),
        montant_engage=Decimal(line.montant_engage or 0),
        montant_paye=Decimal(line.montant_paye or 0),
    )


@router.post("/exercices/{annee}/initialiser", dependencies=[Depends(has_permission("treso.budget.create"))])
async def initialize_next_exercise(
    annee: int,
    annee_cible: int | None = None,
    coefficient: float = 0.0,
    overwrite: bool = False,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    cible = annee_cible or (annee + 1)
    if cible == annee:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="annee_cible invalide")

    src_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    src = src_res.scalar_one_or_none()
    if src is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exercice source introuvable")

    tgt_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == cible,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    tgt = tgt_res.scalar_one_or_none()
    if tgt is not None and not overwrite:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Exercice cible déjà existant")

    if tgt is None:
        tgt = BudgetExercice(annee=cible, statut=StatutBudget.BROUILLON, organisation_id=tenant_id)
        db.add(tgt)
        await db.flush()
    else:
        await db.execute(
            select(BudgetPoste).where(
                BudgetPoste.exercice_id == tgt.id,
                BudgetPoste.organisation_id == tenant_id,
                BudgetPoste.is_deleted.is_(False),
            )
        )
        await db.execute(
            BudgetPoste.__table__.update()
            .where(
                BudgetPoste.exercice_id == tgt.id,
                BudgetPoste.organisation_id == tenant_id,
            )
            .values(is_deleted=True)
        )
        await db.flush()

    coeff = Decimal(str(coefficient))
    parent_ids_subq = (
        select(BudgetPoste.parent_id)
        .where(
            BudgetPoste.exercice_id == src.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.parent_id.is_not(None),
        )
        .distinct()
    )
    totals_res = await db.execute(
        select(
            func.coalesce(func.sum(BudgetPoste.montant_prevu), 0),
            func.coalesce(func.sum(BudgetPoste.montant_paye), 0),
        ).where(
            BudgetPoste.exercice_id == src.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
            # Une ligne hors calcul ne nourrit pas non plus le report calculé
            # pour l'exercice suivant : ce report est un total comme un autre.
            BudgetPoste.inclure_dans_calculs.is_(True),
            BudgetPoste.type == "DEPENSE",
            BudgetPoste.id.not_in(parent_ids_subq),
        )
    )
    total_prevu, total_paye = totals_res.one()
    report_amount = Decimal(total_prevu or 0) - Decimal(total_paye or 0)
    lines_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.exercice_id == src.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
        )
    )
    lines = lines_res.scalars().all()
    for line in lines:
        montant_prevu = Decimal(line.montant_prevu or 0)
        nouveau = montant_prevu + (montant_prevu * coeff)
        db.add(
            BudgetPoste(
                organisation_id=tenant_id,
                exercice_id=tgt.id,
                code=line.code,
                libelle=line.libelle,
                parent_code=line.parent_code,
                type=line.type,
                code_poste_arrieres=line.code_poste_arrieres,
                montant_prevu=nouveau,
                montant_engage=0,
                montant_paye=0,
            )
        )

    await db.flush()

    tgt_lines_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.exercice_id == tgt.id,
            BudgetPoste.organisation_id == tenant_id,
        )
    )
    tgt_lines = tgt_lines_res.scalars().all()
    code_map = {item.code: item for item in tgt_lines}
    for item in tgt_lines:
        if item.parent_code:
            parent = code_map.get(item.parent_code)
            if parent and parent.id != item.id:
                item.parent_id = parent.id

    report_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.exercice_id == tgt.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.code == "I",
            BudgetPoste.type == "RECETTE",
        )
    )
    report_line = report_res.scalar_one_or_none()
    # « I » n'est une ligne de report que dans un plan qui la réserve à cet
    # usage. Là où « I » est la racine des recettes — I.1, I.2… en dépendent —,
    # la réécrire renommait toutes les recettes de l'année en « Report N-1 » et
    # remplaçait leur total par le reliquat des dépenses. On ne touche alors à
    # rien : mieux vaut pas de ligne de report qu'une racine détournée.
    racine_des_recettes = report_line is not None and any(
        item.parent_id == report_line.id for item in tgt_lines
    )
    if report_line is not None and not racine_des_recettes:
        report_line.libelle = "Report N-1"
        report_line.parent_id = None
        report_line.parent_code = None
        report_line.montant_prevu = report_amount
        report_line.montant_engage = Decimal("0")
        report_line.montant_paye = Decimal("0")
        report_line.active = True
    elif report_line is None:
        db.add(
            BudgetPoste(
                organisation_id=tenant_id,
                exercice_id=tgt.id,
                code="I",
                libelle="Report N-1",
                parent_code=None,
                parent_id=None,
                type="RECETTE",
                active=True,
                montant_prevu=report_amount,
                montant_engage=Decimal("0"),
                montant_paye=Decimal("0"),
            )
        )

    await db.commit()
    return {"ok": True, "annee_source": annee, "annee_cible": cible}


@router.get("/exercices", response_model=BudgetExercisesResponse)
async def list_budget_exercices(
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetExercisesResponse:
    result = await db.execute(
        select(BudgetExercice)
        .where(BudgetExercice.organisation_id == tenant_id)
        .order_by(BudgetExercice.annee.desc())
    )
    exercices = [
        BudgetExerciseSummary(annee=ex.annee, statut=ex.statut.value if ex.statut else None)
        for ex in result.scalars().all()
    ]
    return BudgetExercisesResponse(exercices=exercices)


@router.post("/exercices", response_model=BudgetExerciseSummary, status_code=status.HTTP_201_CREATED, dependencies=[Depends(has_permission("treso.budget.create"))])
async def create_budget_exercise(
    payload: BudgetExerciseCreate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetExerciseSummary:
    exercice = await _get_or_create_budget_exercice(
        db,
        organisation_id=tenant_id,
        annee=payload.annee,
        statut=StatutBudget.BROUILLON,
    )
    await db.commit()
    await db.refresh(exercice)
    return BudgetExerciseSummary(annee=exercice.annee, statut=exercice.statut.value if exercice.statut else None)


@router.get("/summary")
async def budget_summary(
    annee: int | None = None,
    service_id: int | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    org_id = tenant_id

    async def _latest_exercice_with_lines() -> BudgetExercice | None:
        result = await db.execute(
            select(BudgetExercice)
            .join(BudgetPoste, BudgetPoste.exercice_id == BudgetExercice.id)
            .where(
                BudgetExercice.organisation_id == org_id,
                BudgetPoste.organisation_id == org_id,
                BudgetPoste.is_deleted.is_(False),
            )
            .order_by(BudgetExercice.annee.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def _latest_voted_exercice_with_lines() -> BudgetExercice | None:
        result = await db.execute(
            select(BudgetExercice)
            .join(BudgetPoste, BudgetPoste.exercice_id == BudgetExercice.id)
            .where(
                BudgetExercice.organisation_id == org_id,
                BudgetPoste.organisation_id == org_id,
                BudgetExercice.statut == StatutBudget.VOTE,
                BudgetPoste.is_deleted.is_(False),
            )
            .order_by(BudgetExercice.annee.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    if annee is None:
        settings_res = await db.execute(
            select(PrintSettings).where(PrintSettings.organisation_id == org_id).limit(1)
        )
        settings = settings_res.scalar_one_or_none()
        if settings and settings.fiscal_year:
            annee = settings.fiscal_year
    if annee is None:
        active_res = await db.execute(
            select(BudgetExercice)
            .where(
                BudgetExercice.organisation_id == org_id,
                BudgetExercice.statut != StatutBudget.CLOTURE,
            )
            .order_by(BudgetExercice.annee.desc())
            .limit(1)
        )
        active = active_res.scalar_one_or_none()
        if active:
            annee = active.annee
    if annee is None:
        max_res = await db.execute(
            select(func.max(BudgetExercice.annee)).where(BudgetExercice.organisation_id == org_id)
        )
        annee = max_res.scalar_one_or_none()
    if annee is None:
        return {
            "annee": None,
            "recettes": {"prevu": 0, "reel": 0},
            "depenses": {"prevu": 0, "reel": 0, "engage": 0, "paye": 0},
            "service_id": service_id,
            "total_recettes": 0,
            "total_depenses": 0,
            "solde": 0,
        }

    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.organisation_id == org_id,
            BudgetExercice.annee == annee,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice is None:
        exercice = await _latest_voted_exercice_with_lines()
        if exercice is None:
            exercice = await _latest_exercice_with_lines()
        if exercice is None:
            return {
                "annee": annee,
                "recettes": {"prevu": 0, "reel": 0},
                "depenses": {"prevu": 0, "reel": 0, "engage": 0, "paye": 0},
                "service_id": service_id,
                "total_recettes": 0,
                "total_depenses": 0,
                "solde": 0,
            }
        annee = exercice.annee
    else:
        count_res = await db.execute(
            select(func.count())
            .select_from(BudgetPoste)
            .where(
                BudgetPoste.organisation_id == org_id,
                BudgetPoste.exercice_id == exercice.id,
                BudgetPoste.is_deleted.is_(False),
            )
        )
        if count_res.scalar_one() == 0:
            fallback = await _latest_voted_exercice_with_lines()
            if fallback is None:
                fallback = await _latest_exercice_with_lines()
            if fallback:
                exercice = fallback
                annee = exercice.annee

    if service_id is not None:
        service_res = await db.execute(
            select(Service).where(Service.id == service_id, Service.organisation_id == org_id)
        )
        if service_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Service non trouvé")

        recettes_res = await db.execute(
            select(func.coalesce(func.sum(func.coalesce(Encaissement.montant_paye, 0)), 0))
            .select_from(Encaissement)
            .join(BudgetPoste, BudgetPoste.id == Encaissement.budget_poste_id)
            .where(
                Encaissement.service_id == service_id,
                Encaissement.organisation_id == org_id,
                BudgetPoste.organisation_id == org_id,
                BudgetPoste.exercice_id == exercice.id,
                BudgetPoste.type == "RECETTE",
                Encaissement.est_proforma.is_(False),
                Encaissement.is_deleted.is_(False),
                (Encaissement.statut_operation.is_(None)) | (Encaissement.statut_operation == "ACTIVE"),
            )
        )
        depenses_res = await db.execute(
            select(func.coalesce(func.sum(func.coalesce(SortieFonds.montant_paye, 0)), 0))
            .select_from(SortieFonds)
            .join(BudgetPoste, BudgetPoste.id == SortieFonds.budget_poste_id)
            .where(
                SortieFonds.service_id == service_id,
                SortieFonds.organisation_id == org_id,
                BudgetPoste.organisation_id == org_id,
                BudgetPoste.exercice_id == exercice.id,
                BudgetPoste.type == "DEPENSE",
                (SortieFonds.statut.is_(None)) | (func.upper(SortieFonds.statut) == "VALIDE"),
            )
        )
        total_recettes = float(recettes_res.scalar_one() or 0)
        total_depenses = float(depenses_res.scalar_one() or 0)
        return {
            "annee": annee,
            "recettes": {"prevu": 0, "reel": total_recettes},
            "depenses": {"prevu": 0, "reel": total_depenses, "engage": 0, "paye": total_depenses},
            "service_id": service_id,
            "total_recettes": total_recettes,
            "total_depenses": total_depenses,
            "solde": total_recettes - total_depenses,
        }

    child = aliased(BudgetPoste)
    leaf_condition = ~exists().where(
        child.parent_id == BudgetPoste.id,
        child.organisation_id == org_id,
        child.is_deleted.is_(False),
    )

    recettes_res = await db.execute(
        select(
            func.coalesce(func.sum(BudgetPoste.montant_prevu), 0).label("prevu"),
            func.coalesce(func.sum(BudgetPoste.montant_paye), 0).label("reel"),
        ).where(
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == org_id,
            BudgetPoste.type == "RECETTE",
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.inclure_dans_calculs.is_(True),
            leaf_condition,
        )
    )
    depenses_res = await db.execute(
        select(
            func.coalesce(func.sum(BudgetPoste.montant_prevu), 0).label("prevu"),
            func.coalesce(func.sum(BudgetPoste.montant_engage), 0).label("engage"),
            func.coalesce(func.sum(BudgetPoste.montant_paye), 0).label("paye"),
        ).where(
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == org_id,
            BudgetPoste.type == "DEPENSE",
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.inclure_dans_calculs.is_(True),
            leaf_condition,
        )
    )
    recettes = recettes_res.first()
    depenses = depenses_res.first()
    return {
        "annee": annee,
        "recettes": {"prevu": float(recettes.prevu or 0), "reel": float(recettes.reel or 0)},
        "depenses": {
            "prevu": float(depenses.prevu or 0),
            "reel": float(depenses.paye or 0),
            "engage": float(depenses.engage or 0),
            "paye": float(depenses.paye or 0),
        },
        "service_id": service_id,
        "total_recettes": float(recettes.reel or 0),
        "total_depenses": float(depenses.paye or 0),
        "solde": float(recettes.reel or 0) - float(depenses.paye or 0),
    }


@router.get("/summary/mine")
async def budget_summary_mine(
    service_id: int | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    if user.role != "admin":
        service_ids = await get_user_service_ids(db, user)
        if not service_ids:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Utilisateur sans service assigné.")
        if service_id is None:
            if len(service_ids) == 1:
                service_id = service_ids[0]
            else:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="service_id requis")
        if service_id not in service_ids:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Accès interdit")
    elif service_id is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="service_id requis")

    async def _resolve_exercice() -> BudgetExercice | None:
        settings_res = await db.execute(
            select(PrintSettings).where(PrintSettings.organisation_id == tenant_id).limit(1)
        )
        settings = settings_res.scalar_one_or_none()
        if settings and settings.fiscal_year:
            ex_res = await db.execute(
                select(BudgetExercice).where(
                    BudgetExercice.annee == settings.fiscal_year,
                    BudgetExercice.organisation_id == tenant_id,
                )
            )
            ex = ex_res.scalar_one_or_none()
            if ex:
                return ex

        active_res = await db.execute(
            select(BudgetExercice)
            .where(
                BudgetExercice.organisation_id == tenant_id,
                BudgetExercice.statut != StatutBudget.CLOTURE,
            )
            .order_by(BudgetExercice.annee.desc())
            .limit(1)
        )
        active = active_res.scalar_one_or_none()
        if active:
            return active

        max_res = await db.execute(
            select(func.max(BudgetExercice.annee)).where(BudgetExercice.organisation_id == tenant_id)
        )
        max_annee = max_res.scalar_one_or_none()
        if max_annee is None:
            return None
        ex_res = await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.annee == max_annee,
                BudgetExercice.organisation_id == tenant_id,
            )
        )
        return ex_res.scalar_one_or_none()

    exercice = await _resolve_exercice()
    if exercice is None:
        return {
            "annee": None,
            "total": 0,
            "total_depenses": 0,
            "total_recettes": 0,
            "consomme": 0,
            "en_attente": 0,
            "disponible": 0,
        }

    # Le montant d'un poste parent est un ROLLUP : il vaut déjà la somme de ses
    # sous-postes (cf. _refresh_parent_totals). Sommer parents ET enfants
    # compterait donc chaque montant deux fois. On ne retient que les feuilles,
    # exactement comme /budget/summary, l'export Excel et l'écran Budget.
    child = aliased(BudgetPoste)
    leaf_condition = ~exists().where(
        child.parent_id == BudgetPoste.id,
        child.organisation_id == tenant_id,
        child.is_deleted.is_(False),
    )

    total_depenses_res = await db.execute(
        select(func.coalesce(func.sum(func.coalesce(BudgetPoste.montant_prevu, 0)), 0))
        .select_from(BudgetPoste)
        .join(ServiceRubrique, ServiceRubrique.budget_poste_id == BudgetPoste.id)
        .where(
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.inclure_dans_calculs.is_(True),
            BudgetPoste.type == "DEPENSE",
            ServiceRubrique.service_id == service_id,
            leaf_condition,
        )
    )
    total_depenses = float(total_depenses_res.scalar_one() or 0)

    total_recettes_res = await db.execute(
        select(func.coalesce(func.sum(func.coalesce(BudgetPoste.montant_prevu, 0)), 0))
        .select_from(BudgetPoste)
        .join(ServiceRubrique, ServiceRubrique.budget_poste_id == BudgetPoste.id)
        .where(
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.inclure_dans_calculs.is_(True),
            BudgetPoste.type == "RECETTE",
            ServiceRubrique.service_id == service_id,
            leaf_condition,
        )
    )
    total_recettes = float(total_recettes_res.scalar_one() or 0)

    consomme_res = await db.execute(
        select(func.coalesce(func.sum(func.coalesce(SortieFonds.montant_paye, 0)), 0))
        .select_from(SortieFonds)
        .join(BudgetPoste, BudgetPoste.id == SortieFonds.budget_poste_id)
        .join(ServiceRubrique, ServiceRubrique.budget_poste_id == BudgetPoste.id)
        .where(
            SortieFonds.service_id == service_id,
            SortieFonds.organisation_id == tenant_id,
            ServiceRubrique.service_id == service_id,
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == tenant_id,
            (SortieFonds.statut.is_(None)) | (func.upper(SortieFonds.statut) == "VALIDE"),
        )
    )
    consomme = float(consomme_res.scalar_one() or 0)

    en_attente_res = await db.execute(
        select(func.coalesce(func.sum(func.coalesce(Requisition.montant_total, 0)), 0))
        .select_from(Requisition)
        .where(
            Requisition.service_id == service_id,
            Requisition.organisation_id == tenant_id,
            func.upper(Requisition.status).in_(PENDING_REQUISITION_STATUSES),
        )
    )
    en_attente = float(en_attente_res.scalar_one() or 0)

    return {
        "annee": exercice.annee,
        "total": total_depenses,
        "total_depenses": total_depenses,
        "total_recettes": total_recettes,
        "consomme": consomme,
        "en_attente": en_attente,
        "disponible": total_depenses - (consomme + en_attente),
    }


@router.get("/audit-logs", response_model=list[BudgetAuditLogOut])
async def list_budget_audit_logs(
    annee: int | None = None,
    limit: int = 200,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[BudgetAuditLogOut]:
    query = select(BudgetAuditLog).where(BudgetAuditLog.organisation_id == tenant_id)
    if annee is not None:
        ex_res = await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.annee == annee,
                BudgetExercice.organisation_id == tenant_id,
            )
        )
        exercice = ex_res.scalar_one_or_none()
        if exercice is None:
            return []
        query = query.where(BudgetAuditLog.exercice_id == exercice.id)
    query = query.order_by(BudgetAuditLog.created_at.desc()).limit(limit)
    res = await db.execute(query)
    logs = res.scalars().all()
    user_ids = {log.user_id for log in logs if log.user_id}
    user_map: dict[str, User] = {}
    if user_ids:
        users_res = await db.execute(select(User).where(User.id.in_(user_ids)))
        for u in users_res.scalars().all():
            user_map[str(u.id)] = u
    return [
        BudgetAuditLogOut(
            id=log.id,
            exercice_id=log.exercice_id,
            budget_poste_id=log.budget_poste_id,
            action=log.action,
            field_name=log.field_name,
            old_value=log.old_value,
            new_value=log.new_value,
            user_id=str(log.user_id) if log.user_id else None,
            user_name=(
                f"{user_map.get(str(log.user_id)).prenom} {user_map.get(str(log.user_id)).nom}".strip()
                if log.user_id and user_map.get(str(log.user_id))
                else None
            ),
            user_role=(user_map.get(str(log.user_id)).role if log.user_id and user_map.get(str(log.user_id)) else None),
            created_at=log.created_at.isoformat(),
        )
        for log in logs
    ]


def _exercice_est_brouillon(exercice: BudgetExercice) -> bool:
    """Un exercice au brouillon n'a pas encore été voté : ses commentaires sont
    des notes de travail, pas des pièces versées au dossier.

    On lit le statut COURANT de l'exercice, jamais le `statut_budget` figé dans
    le commentaire : c'est le vote qui gèle le fil, pas la date d'écriture.
    """
    return exercice.statut == StatutBudget.BROUILLON


def _commentaire_out(
    row: BudgetPosteCommentaire,
    *,
    brouillon: bool = False,
    user_id=None,
) -> BudgetCommentaireOut:
    # Modifiable si l'exercice est encore au brouillon ET si l'on en est
    # l'auteur : l'attribution est affichée, un tiers ne doit pas pouvoir
    # réécrire un texte qui restera signé du nom de quelqu'un d'autre.
    modifiable = bool(
        brouillon
        and user_id is not None
        and row.auteur_id is not None
        and str(row.auteur_id) == str(user_id)
    )
    return BudgetCommentaireOut(
        id=row.id,
        exercice_id=row.exercice_id,
        code=row.code,
        budget_poste_id=row.budget_poste_id,
        texte=row.texte,
        statut_budget=row.statut_budget,
        auteur_id=row.auteur_id,
        auteur_nom=row.auteur_nom,
        created_at=row.created_at.isoformat(),
        updated_at=row.updated_at.isoformat() if row.updated_at else None,
        modifiable=modifiable,
    )


@router.get("/commentaires", response_model=BudgetCommentairesResponse)
async def list_budget_commentaires(
    annee: int,
    code: str | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetCommentairesResponse:
    """Fil de commentaires d'un exercice, ou d'un seul poste si `code` est fourni.

    Sans `code`, tout l'exercice est renvoyé d'un coup : l'écran budgétaire
    affiche un compteur par ligne et un budget dépasse la centaine de postes —
    un appel par ligne écroulerait la page.
    """
    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice is None:
        return BudgetCommentairesResponse(annee=annee, commentaires=[])

    query = select(BudgetPosteCommentaire).where(
        BudgetPosteCommentaire.organisation_id == tenant_id,
        BudgetPosteCommentaire.exercice_id == exercice.id,
    )
    if code:
        normalise = _normalize_budget_code(code)
        if normalise:
            query = query.where(BudgetPosteCommentaire.code == normalise)
    # Ordre chronologique : un fil se lit du plus ancien au plus récent.
    query = query.order_by(BudgetPosteCommentaire.created_at.asc())
    rows = (await db.execute(query)).scalars().all()
    brouillon = _exercice_est_brouillon(exercice)
    user_id = getattr(user, "id", None)
    return BudgetCommentairesResponse(
        annee=annee,
        commentaires=[
            _commentaire_out(row, brouillon=brouillon, user_id=user_id) for row in rows
        ],
    )


@router.post(
    "/commentaires",
    response_model=BudgetCommentaireOut,
    status_code=status.HTTP_201_CREATED,
    # Un commentaire ne touche aucun montant, mais il est versé au dossier du
    # budget et repris dans ses exports : l'écrire, c'est modifier le budget.
    dependencies=[Depends(has_permission("treso.budget.update"))],
)
async def create_budget_commentaire(
    payload: BudgetCommentaireCreate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetCommentaireOut:
    """Ajoute un commentaire à une ligne budgétaire.

    Le fil est en ajout seul : ni modification ni suppression. Une justification
    budgétaire versée au dossier ne se réécrit pas — on en ajoute une nouvelle.

    Un exercice clôturé reste commentable : le commentaire ne touche aucun
    montant, et c'est précisément après clôture qu'on analyse l'exécution.
    """
    texte = (payload.texte or "").strip()
    if not texte:
        raise HTTPException(status_code=400, detail="Le commentaire ne peut pas être vide")

    code = _normalize_budget_code(payload.code)
    if not code:
        raise HTTPException(status_code=400, detail="Code de poste budgétaire invalide")

    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == payload.annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice is None:
        raise HTTPException(status_code=404, detail=f"Exercice budgétaire {payload.annee} introuvable")

    # Le poste doit exister pour qu'on puisse commenter : on refuse d'ancrer un
    # fil sur un code fantôme (faute de frappe), qui resterait invisible.
    poste_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.code == code,
            BudgetPoste.is_deleted.is_(False),
        )
    )
    poste = poste_res.scalar_one_or_none()
    if poste is None:
        raise HTTPException(
            status_code=404,
            detail=f"Poste budgétaire {code} introuvable pour l'exercice {payload.annee}",
        )

    auteur_nom = f"{getattr(user, 'prenom', '') or ''} {getattr(user, 'nom', '') or ''}".strip()
    row = BudgetPosteCommentaire(
        organisation_id=tenant_id,
        exercice_id=exercice.id,
        code=code,
        budget_poste_id=poste.id,
        texte=texte,
        statut_budget=exercice.statut.value if exercice.statut else None,
        auteur_id=getattr(user, "id", None),
        auteur_nom=auteur_nom or getattr(user, "email", None),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _commentaire_out(
        row, brouillon=_exercice_est_brouillon(exercice), user_id=getattr(user, "id", None)
    )


@router.put("/commentaires/{commentaire_id}", response_model=BudgetCommentaireOut, dependencies=[Depends(has_permission("treso.budget.update"))])
async def update_budget_commentaire(
    commentaire_id: int,
    payload: BudgetCommentaireUpdate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetCommentaireOut:
    """Modifie un commentaire, tant que l'exercice est au brouillon.

    Un budget non voté se travaille : ses commentaires sont des notes, on doit
    pouvoir les corriger. Le vote les fige — à partir de là, seule l'addition
    d'un nouveau commentaire est possible.

    Seul l'auteur peut modifier : le fil affiche l'attribution, un tiers ne doit
    pas pouvoir réécrire un texte qui restera signé du nom de quelqu'un d'autre.
    """
    texte = (payload.texte or "").strip()
    if not texte:
        raise HTTPException(status_code=400, detail="Le commentaire ne peut pas être vide")

    row = (
        await db.execute(
            select(BudgetPosteCommentaire).where(
                BudgetPosteCommentaire.id == commentaire_id,
                BudgetPosteCommentaire.organisation_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Commentaire introuvable")

    exercice = (
        await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.id == row.exercice_id,
                BudgetExercice.organisation_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if exercice is None:
        raise HTTPException(status_code=404, detail="Exercice budgétaire introuvable")

    if not _exercice_est_brouillon(exercice):
        raise HTTPException(
            status_code=409,
            detail=(
                "Le budget n'est plus au brouillon : les commentaires sont figés. "
                "Ajoutez-en un nouveau plutôt que de modifier celui-ci."
            ),
        )

    user_id = getattr(user, "id", None)
    if row.auteur_id is None or user_id is None or str(row.auteur_id) != str(user_id):
        raise HTTPException(
            status_code=403,
            detail="Seul l'auteur d'un commentaire peut le modifier.",
        )

    if texte != row.texte:
        row.texte = texte
        row.updated_at = datetime.now(timezone.utc)
        await db.commit()
        await db.refresh(row)

    return _commentaire_out(row, brouillon=True, user_id=user_id)


def _commentaire_general_out(exercice: BudgetExercice) -> BudgetCommentaireGeneralOut:
    return BudgetCommentaireGeneralOut(
        annee=exercice.annee,
        statut=exercice.statut.value if exercice.statut else None,
        depense=exercice.commentaire_general_depense,
        recette=exercice.commentaire_general_recette,
        modifiable=exercice.statut != StatutBudget.CLOTURE,
    )


@router.get("/commentaire-general", response_model=BudgetCommentaireGeneralOut)
async def get_budget_commentaire_general(
    annee: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetCommentaireGeneralOut:
    """Commentaire général de l'exercice, pour les deux vues.

    Un exercice inexistant renvoie un bloc vide plutôt qu'un 404 : l'écran
    budgétaire interroge cette route dès qu'une année est sélectionnée, y
    compris avant sa création, et une erreur y serait du bruit.
    """
    exercice = (
        await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.annee == annee,
                BudgetExercice.organisation_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if exercice is None:
        return BudgetCommentaireGeneralOut(annee=annee)
    return _commentaire_general_out(exercice)


@router.put("/commentaire-general", response_model=BudgetCommentaireGeneralOut, dependencies=[Depends(has_permission("treso.budget.update"))])
async def update_budget_commentaire_general(
    payload: BudgetCommentaireGeneralUpdate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetCommentaireGeneralOut:
    """Enregistre le commentaire général d'une vue de l'exercice.

    Contrairement aux commentaires de ligne, celui-ci reste modifiable après le
    vote : ce n'est pas une note signée versée au fil, c'est le chapeau du
    document exporté, qu'un budget voté peut encore avoir à préciser. La clôture
    de l'exercice, elle, le fige comme le reste.

    Un texte vide efface le commentaire : c'est la seule façon de retirer un
    bloc devenu faux d'un document qui continue de circuler.
    """
    exercice = (
        await db.execute(
            select(BudgetExercice).where(
                BudgetExercice.annee == payload.annee,
                BudgetExercice.organisation_id == tenant_id,
            )
        )
    ).scalar_one_or_none()
    if exercice is None:
        raise HTTPException(
            status_code=404,
            detail=f"Exercice budgétaire {payload.annee} introuvable",
        )

    if exercice.statut == StatutBudget.CLOTURE:
        raise HTTPException(
            status_code=409,
            detail="L'exercice est clôturé : son commentaire général est figé.",
        )

    texte = (payload.texte or "").strip() or None
    if payload.vue == "RECETTE":
        exercice.commentaire_general_recette = texte
    else:
        exercice.commentaire_general_depense = texte
    await db.commit()
    await db.refresh(exercice)
    return _commentaire_general_out(exercice)


@router.get("/postes", response_model=BudgetPostesResponse)
async def list_budget_postes(
    annee: int | None = None,
    type: str | None = None,
    active: bool | None = None,
    service_id: int | None = None,
    date_debut: date | None = None,
    date_fin: date | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPostesResponse:
    response = await list_budget_lines(
        annee=annee,
        type=type,
        active=active,
        service_id=service_id,
        date_debut=date_debut,
        date_fin=date_fin,
        user=user,
        tenant_id=tenant_id,
        db=db,
    )
    return BudgetPostesResponse(annee=response.annee, statut=response.statut, postes=response.lignes)


@router.get("/postes/tree", response_model=BudgetPostesTreeResponse)
async def list_budget_postes_tree(
    annee: int | None = None,
    type: str | None = None,
    active: bool | None = None,
    service_id: int | None = None,
    date_debut: date | None = None,
    date_fin: date | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPostesTreeResponse:
    response = await list_budget_lines_tree(
        annee=annee,
        type=type,
        active=active,
        service_id=service_id,
        date_debut=date_debut,
        date_fin=date_fin,
        user=user,
        tenant_id=tenant_id,
        db=db,
    )
    return BudgetPostesTreeResponse(annee=response.annee, statut=response.statut, postes=response.lignes)


@router.get("/lines", response_model=BudgetLinesResponse)
async def list_budget_lines(
    annee: int | None = None,
    type: str | None = None,
    active: bool | None = None,
    service_id: int | None = None,
    # Bornes incluses. Vides = l'exercice entier, comme avant.
    date_debut: date | None = None,
    date_fin: date | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetLinesResponse:
    if annee is None:
        result = await db.execute(
            select(func.max(BudgetExercice.annee)).where(BudgetExercice.organisation_id == tenant_id)
        )
        annee = result.scalar_one_or_none()

    if annee is None:
        return BudgetLinesResponse(annee=None, statut=None, lignes=[])

    exercice_result = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = exercice_result.scalar_one_or_none()
    if exercice is None:
        return BudgetLinesResponse(annee=annee, statut=None, lignes=[])

    query = select(BudgetPoste).where(
        BudgetPoste.exercice_id == exercice.id,
        BudgetPoste.organisation_id == tenant_id,
        BudgetPoste.is_deleted.is_(False),
    )
    if type:
        query = query.where(BudgetPoste.type == type.upper())
    if active is not None:
        query = query.where(BudgetPoste.active == active)
    query = query.order_by(BudgetPoste.code)

    lines_result = await db.execute(query)
    lines = lines_result.scalars().all()
    lines.sort(key=lambda line: cle_tri_code_budget(line.code))
    recette_ids = [line.id for line in lines if (line.type or "").upper() == "RECETTE"]
    active_recettes_map = await _active_recettes_by_poste(
        db,
        tenant_id=tenant_id,
        poste_ids=recette_ids,
        service_id=service_id,
    )

    service_sorties_map: dict[int, Decimal] = {}
    if service_id is not None:
        service_res = await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.organisation_id == tenant_id,
            )
        )
        if service_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Service non trouvé")

        sorties_res = await db.execute(
            select(
                SortieFonds.budget_poste_id,
                func.coalesce(func.sum(func.coalesce(SortieFonds.montant_paye, 0)), 0),
            )
            .where(
                SortieFonds.service_id == service_id,
                SortieFonds.organisation_id == tenant_id,
                (SortieFonds.statut.is_(None)) | (func.upper(SortieFonds.statut) == "VALIDE"),
            )
            .group_by(SortieFonds.budget_poste_id)
        )
        service_sorties_map = {int(row[0]): Decimal(row[1] or 0) for row in sorties_res.all() if row[0]}

    # Réalisé de la période, recalculé depuis les mouvements : les cumuls des
    # postes ne savent pas de quand ils datent.
    periode_map: dict[int, Decimal] = {}
    cumul_map: dict[int, Decimal] = {}
    # Sans date de fin, le repère prorata temporis se prend à aujourd'hui.
    part_exercice = part_ecoulee(annee, date_fin)
    if date_debut is not None or date_fin is not None:
        valider_periode_exercice(annee, date_debut, date_fin)
        debut_dt, fin_dt = bornes_periode(date_debut, date_fin)
        periode_map = await realise_par_poste(
            db,
            organisation_id=tenant_id,
            date_debut=debut_dt,
            date_fin=fin_dt,
            service_id=service_id,
        )
        ouverture_dt, _ = bornes_periode(date(annee, 1, 1), None)
        cumul_map = (
            periode_map
            if debut_dt is None or debut_dt <= ouverture_dt
            else await realise_par_poste(
                db,
                organisation_id=tenant_id,
                date_debut=ouverture_dt,
                date_fin=fin_dt,
                service_id=service_id,
            )
        )

    summaries: list[BudgetLineSummary] = []
    for line in lines:
        montant_prevu = Decimal(line.montant_prevu or 0)
        montant_engage = Decimal(line.montant_engage or 0)
        montant_paye = Decimal(line.montant_paye or 0)
        if service_id is not None:
            if (line.type or "").upper() == "DEPENSE":
                montant_paye = service_sorties_map.get(line.id, Decimal("0"))
                montant_engage = Decimal("0")
            else:
                montant_engage = active_recettes_map.get(line.id, Decimal("0"))
                montant_paye = montant_engage
        elif (line.type or "").upper() == "RECETTE":
            montant_engage = active_recettes_map.get(line.id, Decimal("0"))
            montant_paye = montant_engage
        montant_paye_cumule = montant_paye
        montant_prevu_a_date = (montant_prevu * part_exercice).quantize(Decimal("0.01"))
        if periode_map or cumul_map:
            montant_paye = periode_map.get(line.id, Decimal("0"))
            montant_paye_cumule = cumul_map.get(line.id, Decimal("0"))
        is_depense = (line.type or "").upper() == "DEPENSE"
        base_consomme = _base_consomme(
            is_depense=is_depense, montant_engage=montant_engage, montant_paye=montant_paye
        )
        disponible = montant_prevu - base_consomme
        if montant_prevu > 0:
            pourcentage = (base_consomme / montant_prevu) * Decimal("100")
        else:
            pourcentage = Decimal("0")

        summaries.append(
            BudgetLineSummary(
                id=line.id,
                code=line.code,
                libelle=line.libelle,
                parent_code=line.parent_code,
                parent_id=line.parent_id,
                type=line.type,
                active=line.active,
                is_global=line.is_global,
                inclure_dans_calculs=line.inclure_dans_calculs,
                code_poste_arrieres=line.code_poste_arrieres,
                montant_prevu=montant_prevu,
                montant_engage=montant_engage,
                montant_paye=montant_paye,
                montant_paye_cumule=montant_paye_cumule,
                montant_prevu_a_date=montant_prevu_a_date,
                montant_disponible=disponible,
                pourcentage_consomme=pourcentage,
            )
        )

    return BudgetLinesResponse(
        annee=annee,
        statut=exercice.statut.value if exercice.statut else None,
        lignes=summaries,
    )


@router.get("/lines/autorisees", response_model=BudgetLinesResponse)
async def list_allowed_budget_lines(
    annee: int | None = None,
    type: str | None = None,
    active: bool | None = None,
    service_id: int | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetLinesResponse:
    # Même périmètre que la création de réquisition : qui peut porter une
    # réquisition sur un service doit pouvoir en lister les postes autorisés.
    unrestricted = (user.role or "").lower() in {"admin", "super_admin"} or await can_view_all_services(db, user)
    if not unrestricted:
        service_ids = await get_user_service_ids(db, user)
        if not service_ids:
            return BudgetLinesResponse(annee=None, statut=None, lignes=[])
        if service_id is None:
            if len(service_ids) == 1:
                service_id = service_ids[0]
            else:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="service_id requis")
        if service_id not in service_ids:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Accès interdit")

    if unrestricted and service_id is None:
        return await list_budget_lines(
            annee=annee,
            type=type,
            active=active,
            service_id=None,
            user=user,
            tenant_id=tenant_id,
            db=db,
        )

    if annee is None:
        result = await db.execute(
            select(func.max(BudgetExercice.annee)).where(BudgetExercice.organisation_id == tenant_id)
        )
        annee = result.scalar_one_or_none()

    if annee is None:
        return BudgetLinesResponse(annee=None, statut=None, lignes=[])

    exercice_result = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = exercice_result.scalar_one_or_none()
    if exercice is None:
        return BudgetLinesResponse(annee=annee, statut=None, lignes=[])

    query = (
        select(BudgetPoste)
        .join(ServiceRubrique, ServiceRubrique.budget_poste_id == BudgetPoste.id)
        .where(
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
            ServiceRubrique.service_id == service_id,
        )
    )
    if type:
        query = query.where(BudgetPoste.type == type.upper())
    if active is not None:
        query = query.where(BudgetPoste.active == active)
    query = query.order_by(BudgetPoste.code)

    lines_result = await db.execute(query)
    lines = lines_result.scalars().all()
    lines.sort(key=lambda line: cle_tri_code_budget(line.code))
    recette_ids = [line.id for line in lines if (line.type or "").upper() == "RECETTE"]
    active_recettes_map = await _active_recettes_by_poste(
        db,
        tenant_id=tenant_id,
        poste_ids=recette_ids,
        service_id=service_id,
    )

    summaries: list[BudgetLineSummary] = []
    for line in lines:
        montant_prevu = Decimal(line.montant_prevu or 0)
        montant_engage = Decimal(line.montant_engage or 0)
        montant_paye = Decimal(line.montant_paye or 0)
        is_depense = (line.type or "").upper() == "DEPENSE"
        if not is_depense:
            montant_engage = active_recettes_map.get(line.id, Decimal("0"))
            montant_paye = montant_engage
        base_consomme = _base_consomme(
            is_depense=is_depense, montant_engage=montant_engage, montant_paye=montant_paye
        )
        disponible = montant_prevu - base_consomme
        pourcentage = (base_consomme / montant_prevu) * Decimal("100") if montant_prevu > 0 else Decimal("0")

        summaries.append(
            BudgetLineSummary(
                id=line.id,
                code=line.code,
                libelle=line.libelle,
                parent_code=line.parent_code,
                parent_id=line.parent_id,
                type=line.type,
                active=line.active,
                is_global=line.is_global,
                inclure_dans_calculs=line.inclure_dans_calculs,
                code_poste_arrieres=line.code_poste_arrieres,
                montant_prevu=montant_prevu,
                montant_engage=montant_engage,
                montant_paye=montant_paye,
                montant_disponible=disponible,
                pourcentage_consomme=pourcentage,
            )
        )

    return BudgetLinesResponse(
        annee=annee,
        statut=exercice.statut.value if exercice.statut else None,
        lignes=summaries,
    )


@router.get("/lines/tree", response_model=BudgetLinesTreeResponse)
async def list_budget_lines_tree(
    annee: int | None = None,
    type: str | None = None,
    active: bool | None = None,
    service_id: int | None = None,
    # Bornes incluses. Vides = l'exercice entier, comme avant.
    date_debut: date | None = None,
    date_fin: date | None = None,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetLinesTreeResponse:
    if annee is None:
        result = await db.execute(
            select(func.max(BudgetExercice.annee)).where(BudgetExercice.organisation_id == tenant_id)
        )
        annee = result.scalar_one_or_none()

    if annee is None:
        return BudgetLinesTreeResponse(annee=None, statut=None, lignes=[])

    exercice_result = await db.execute(
        select(BudgetExercice.id, BudgetExercice.statut).where(
            BudgetExercice.annee == annee,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice_row = exercice_result.one_or_none()
    if exercice_row is None:
        return BudgetLinesTreeResponse(annee=annee, statut=None, lignes=[])

    exercice_id, exercice_statut = exercice_row

    query = select(
        BudgetPoste.id,
        BudgetPoste.exercice_id,
        BudgetPoste.code,
        BudgetPoste.libelle,
        BudgetPoste.parent_code,
        BudgetPoste.parent_id,
        BudgetPoste.type,
        BudgetPoste.active,
        BudgetPoste.is_global,
        BudgetPoste.inclure_dans_calculs,
        BudgetPoste.code_poste_arrieres,
        BudgetPoste.montant_prevu,
        BudgetPoste.montant_engage,
        BudgetPoste.montant_paye,
    ).where(
        BudgetPoste.exercice_id == exercice_id,
        BudgetPoste.organisation_id == tenant_id,
        BudgetPoste.is_deleted.is_(False),
    )
    if type:
        query = query.where(BudgetPoste.type == type.upper())
    if active is not None:
        query = query.where(BudgetPoste.active == active)
    query = query.order_by(BudgetPoste.code)

    lines_result = await db.execute(query)
    lines = [
        _BudgetTreeLine(
            id=row.id,
            exercice_id=row.exercice_id,
            code=row.code,
            libelle=row.libelle,
            parent_code=row.parent_code,
            parent_id=row.parent_id,
            type=row.type,
            active=row.active,
            is_global=row.is_global,
            inclure_dans_calculs=row.inclure_dans_calculs,
            code_poste_arrieres=row.code_poste_arrieres,
            montant_prevu=Decimal(row.montant_prevu or 0),
            montant_engage=Decimal(row.montant_engage or 0),
            montant_paye=Decimal(row.montant_paye or 0),
        )
        for row in lines_result.all()
    ]
    lines.sort(key=lambda line: cle_tri_code_budget(line.code))
    recette_ids = [line.id for line in lines if (line.type or "").upper() == "RECETTE"]
    active_recettes_map = await _active_recettes_by_poste(
        db,
        tenant_id=tenant_id,
        poste_ids=recette_ids,
        service_id=service_id,
    )

    if service_id is not None:
        service_res = await db.execute(
            select(Service).where(
                Service.id == service_id,
                Service.organisation_id == tenant_id,
            )
        )
        if service_res.scalar_one_or_none() is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Service non trouvé")

        sorties_res = await db.execute(
            select(
                SortieFonds.budget_poste_id,
                func.coalesce(func.sum(func.coalesce(SortieFonds.montant_paye, 0)), 0),
            )
            .where(
                SortieFonds.service_id == service_id,
                SortieFonds.organisation_id == tenant_id,
                (SortieFonds.statut.is_(None)) | (func.upper(SortieFonds.statut) == "VALIDE"),
            )
            .group_by(SortieFonds.budget_poste_id)
        )
        service_sorties_map = {int(row[0]): Decimal(row[1] or 0) for row in sorties_res.all() if row[0]}

        for line in lines:
            if (line.type or "").upper() == "DEPENSE":
                line.montant_paye = service_sorties_map.get(line.id, Decimal("0"))
                line.montant_engage = Decimal("0")
            else:
                line.montant_engage = active_recettes_map.get(line.id, Decimal("0"))
                line.montant_paye = line.montant_engage
    else:
        for line in lines:
            if (line.type or "").upper() == "RECETTE":
                line.montant_engage = active_recettes_map.get(line.id, Decimal("0"))
                line.montant_paye = line.montant_engage

    # En dernier : la période réécrit le réalisé que les blocs ci-dessus
    # viennent de poser, sinon elle serait effacée par eux.
    await _appliquer_periode(
        db,
        tenant_id=tenant_id,
        lines=lines,
        annee=annee,
        date_debut=date_debut,
        date_fin=date_fin,
        service_id=service_id,
    )

    roots = _build_tree_nodes(lines)
    for root in roots:
        _compute_tree_totals(root)

    tree = [_node_to_tree_schema(root) for root in roots]

    return BudgetLinesTreeResponse(
        annee=annee,
        statut=exercice_statut.value if exercice_statut else None,
        lignes=tree,
    )


@router.post("/lines", response_model=BudgetLineSummary, status_code=status.HTTP_201_CREATED, dependencies=[Depends(has_permission("treso.budget.create"))])
async def create_budget_line(
    payload: BudgetLineCreate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetLineSummary:
    is_super_admin = (user.role or "").lower() == "super_admin"
    if payload.is_global and not is_super_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé au super admin")
    exercice = await _get_or_create_budget_exercice(
        db,
        organisation_id=tenant_id,
        annee=payload.annee,
        statut=StatutBudget.BROUILLON,
    )
    if exercice.statut == StatutBudget.CLOTURE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice clôturé")
    if await _is_locked_exercise(exercice.id, db, tenant_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice verrouillé : il est clôturé ou antérieur à l'année en cours.")
    if payload.montant_prevu is not None and payload.montant_prevu < 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Le montant prévu doit être positif")

    parent_id, parent_code = await _resolve_parent_link(
        db,
        exercice_id=exercice.id,
        parent_id=payload.parent_id,
        parent_code=payload.parent_code,
        organisation_id=tenant_id,
    )

    normalized_code = _normalize_budget_code(payload.code)
    line = BudgetPoste(
        organisation_id=tenant_id,
        exercice_id=exercice.id,
        code=normalized_code or payload.code.strip(),
        libelle=payload.libelle.strip(),
        parent_code=parent_code,
        parent_id=parent_id,
        type=payload.type.strip().upper(),
        active=payload.active,
        is_global=payload.is_global,
        inclure_dans_calculs=payload.inclure_dans_calculs,
        code_poste_arrieres=(payload.code_poste_arrieres or "").strip() or None,
        montant_prevu=payload.montant_prevu,
    )
    db.add(line)
    await db.flush()
    await _refresh_parent_totals(db, parent_id)
    await db.commit()
    await db.refresh(line)
    await _log_budget_change(
        db,
        exercice_id=exercice.id,
        budget_poste_id=line.id,
        action="create",
        field_name="montant_prevu",
        old_value=None,
        new_value=Decimal(line.montant_prevu or 0),
        user=user,
    )
    await db.commit()

    montant_prevu = Decimal(line.montant_prevu or 0)
    montant_engage = Decimal(line.montant_engage or 0)
    montant_paye = Decimal(line.montant_paye or 0)
    is_depense = (line.type or "").upper() == "DEPENSE"
    base_consomme = _base_consomme(
        is_depense=is_depense, montant_engage=montant_engage, montant_paye=montant_paye
    )
    disponible = montant_prevu - base_consomme
    pourcentage = (base_consomme / montant_prevu) * Decimal("100") if montant_prevu > 0 else Decimal("0")

    return BudgetLineSummary(
        id=line.id,
        code=line.code,
        libelle=line.libelle,
        parent_code=line.parent_code,
        parent_id=line.parent_id,
        type=line.type,
        active=line.active,
        is_global=line.is_global,
        inclure_dans_calculs=line.inclure_dans_calculs,
        code_poste_arrieres=line.code_poste_arrieres,
        montant_prevu=montant_prevu,
        montant_engage=montant_engage,
        montant_paye=montant_paye,
        montant_disponible=disponible,
        pourcentage_consomme=pourcentage,
    )


@router.post("/postes", response_model=BudgetPosteSummary, status_code=status.HTTP_201_CREATED, dependencies=[Depends(has_permission("treso.budget.create"))])
async def create_budget_poste(
    payload: BudgetPosteCreate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPosteSummary:
    return await create_budget_line(payload=payload, user=user, tenant_id=tenant_id, db=db)


@router.post("/postes/import", response_model=BudgetPosteImportResponse, dependencies=[Depends(has_permission("treso.budget.create"))])
async def import_budget_postes(
    payload: BudgetPosteImportRequest,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPosteImportResponse:
    total_rows = len(payload.rows)
    if not payload.rows:
        return BudgetPosteImportResponse(
            success=False,
            imported=0,
            created=0,
            skipped=0,
            total_lignes=0,
            error_count=0,
            errors=[],
            message="Aucune ligne à importer",
        )

    conflict_mode = payload.conflict_mode or "update_existing"
    if conflict_mode not in {"add_only", "update_existing", "replace_exercise"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Mode de conflit invalide.")
    if conflict_mode == "replace_exercise" and payload.replace_confirmation != REPLACE_BUDGET_CONFIRMATION:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Confirmation requise: {REPLACE_BUDGET_CONFIRMATION}",
        )

    type_value = (payload.type or "").strip().upper()
    if type_value not in {"DEPENSE", "RECETTE"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Type invalide (DEPENSE/RECETTE).")

    prepared_rows: list[dict] = []
    errors: list[dict] = []
    seen_codes: dict[str, int] = {}
    skipped_blank_rows = 0
    for idx, row in enumerate(payload.rows):
        line_no = idx + 2
        code = _normalize_budget_code(row.code) if row.code else None
        libelle = (row.libelle or "").strip()
        parent_code_value = _normalize_budget_code(row.parent_code) if row.parent_code else None
        plafond_value = row.plafond
        plafond_is_empty = plafond_value is None or str(plafond_value).strip() == ""
        plafond_decimal = Decimal("0")
        if not plafond_is_empty:
            try:
                plafond_decimal = Decimal(str(plafond_value))
            except Exception:
                errors.append({"ligne": line_no, "code": code, "champ": "plafond", "message": "Plafond invalide"})
                plafond_decimal = Decimal("0")

        commentaire = (row.commentaire or "").strip()
        # Un commentaire seul n'est pas une ligne vide : sans code, il serait perdu en silence.
        is_empty_row = (
            not code and not libelle and not parent_code_value and not commentaire
            and (plafond_is_empty or plafond_decimal == 0)
        )
        if is_empty_row:
            skipped_blank_rows += 1
            continue
        if not code:
            errors.append({"ligne": line_no, "code": code, "champ": "code", "message": "Code obligatoire"})
        if not libelle:
            errors.append({"ligne": line_no, "code": code, "champ": "libelle", "message": "Libellé obligatoire"})
        if plafond_decimal < 0:
            errors.append({"ligne": line_no, "code": code, "champ": "plafond", "message": "Plafond négatif interdit"})
        code_key = (code or "").lower()
        if code_key:
            if code_key in seen_codes:
                errors.append(
                    {
                        "ligne": line_no,
                        "code": code,
                        "champ": "code",
                        "message": f"Code dupliqué dans le fichier (première occurrence ligne {seen_codes[code_key]})",
                    }
                )
            else:
                seen_codes[code_key] = line_no
        if code and libelle and plafond_decimal >= 0:
            prepared_rows.append(
                {
                    "line_no": line_no,
                    "code": code,
                    "libelle": libelle,
                    "parent_id": row.parent_id,
                    "parent_code": parent_code_value,
                    "plafond": plafond_decimal,
                    "commentaire": commentaire,
                }
            )

    if errors:
        await db.rollback()
        return BudgetPosteImportResponse(
            success=False,
            imported=0,
            created=0,
            updated=0,
            skipped=skipped_blank_rows,
            error_count=len(errors),
            total_lignes=total_rows,
            errors=errors,
            message=f"{len(errors)} erreur(s) détectée(s). Aucun poste n'a été importé.",
        )

    exercice = await _get_or_create_budget_exercice(
        db,
        organisation_id=tenant_id,
        annee=payload.annee,
        statut=StatutBudget.BROUILLON,
    )

    existing_res = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.exercice_id == exercice.id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
        )
    )
    existing_lines = existing_res.scalars().all()
    existing_by_code = {
        (_normalize_budget_code(line.code) or "").lower(): line
        for line in existing_lines
        if (_normalize_budget_code(line.code) or "").lower()
    }

    imported_count = 0
    updated_count = 0
    skipped_count = skipped_blank_rows
    backup_path: str | None = None
    commentaires: list[tuple[BudgetPoste, str]] = []
    nb_commentaires = 0

    try:
        if conflict_mode == "replace_exercise":
            poste_ids = [line.id for line in existing_lines]
            await _assert_budget_replace_has_no_operational_refs(
                db,
                organisation_id=tenant_id,
                poste_ids=poste_ids,
            )
            backup_path = await _write_budget_replace_backup(db, organisation_id=tenant_id, exercice=exercice)
            await _delete_budget_exercise_poste_settings(
                db,
                organisation_id=tenant_id,
                exercice_id=exercice.id,
                poste_ids=poste_ids,
            )
            await db.flush()
            existing_by_code = {}

        for row in prepared_rows:
            code = row["code"]
            libelle = row["libelle"]
            parent_code_value = row["parent_code"]
            existing = existing_by_code.get(code.lower())
            if existing is not None and conflict_mode == "add_only":
                skipped_count += 1
                continue

            if row["parent_id"] is not None:
                parent_id, parent_code = await _resolve_parent_link(
                    db,
                    exercice_id=exercice.id,
                    parent_id=row["parent_id"],
                    parent_code=parent_code_value,
                    organisation_id=tenant_id,
                )
            else:
                if not parent_code_value:
                    code_parts = _split_budget_code(code)
                    if len(code_parts) > 1:
                        parent_code_value = ".".join(code_parts[:-1])
                parent_id, parent_code = await _ensure_budget_parent_chain(
                    db,
                    exercice_id=exercice.id,
                    organisation_id=tenant_id,
                    type_value=type_value,
                    parent_code=parent_code_value or "",
                    existing_by_code=existing_by_code,
                )

            if existing is not None:
                existing.libelle = libelle
                existing.montant_prevu = row["plafond"]
                existing.type = type_value
                existing.parent_id = parent_id
                existing.parent_code = parent_code
                if existing.is_deleted:
                    existing.is_deleted = False
                    existing.deleted_at = None
                    existing.deleted_by = None
                await db.flush()
                if row["commentaire"]:
                    commentaires.append((existing, row["commentaire"]))
                updated_count += 1
                continue

            poste = BudgetPoste(
                organisation_id=tenant_id,
                exercice_id=exercice.id,
                code=code,
                libelle=libelle,
                parent_id=parent_id,
                parent_code=parent_code,
                type=type_value,
                active=True,
                montant_prevu=row["plafond"],
                montant_engage=0,
                montant_paye=0,
            )
            db.add(poste)
            await db.flush()
            existing_by_code[code.lower()] = poste
            if row["commentaire"]:
                commentaires.append((poste, row["commentaire"]))
            imported_count += 1

        lines_res = await db.execute(
            select(BudgetPoste).where(
                BudgetPoste.exercice_id == exercice.id,
                BudgetPoste.organisation_id == tenant_id,
                BudgetPoste.is_deleted.is_(False),
            )
        )
        all_lines = lines_res.scalars().all()
        code_map = {(_normalize_budget_code(line.code) or "").lower(): line for line in all_lines}
        for line in all_lines:
            parent_code = _normalize_budget_code(line.parent_code)
            if not parent_code or line.parent_id:
                continue
            parent = code_map.get(parent_code.lower())
            if parent and parent.id != line.id:
                line.parent_id = parent.id

        parent_ids_res = await db.execute(
            select(BudgetPoste.parent_id)
            .where(
                BudgetPoste.exercice_id == exercice.id,
                BudgetPoste.organisation_id == tenant_id,
                BudgetPoste.is_deleted.is_(False),
                BudgetPoste.parent_id.is_not(None),
            )
            .distinct()
        )
        for parent_id in parent_ids_res.scalars().all():
            await _refresh_parent_totals(db, parent_id)

        # Les commentaires survivent au remplacement grâce à leur ancre `code`,
        # mais leur raccourci `budget_poste_id` a été mis à NULL avec les anciens
        # postes. On le réattache aux nouveaux ids : sans ça le fil resterait
        # lisible mais orphelin de toute jointure.
        await _relink_budget_commentaires(db, organisation_id=tenant_id, exercice_id=exercice.id)
        nb_commentaires = await _ajouter_commentaires_importes(
            db, exercice=exercice, user=user, commentaires=commentaires
        )

        await db.commit()
    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        raise

    message = f"{imported_count} poste(s) créé(s), {updated_count} mis à jour, {skipped_count} ignoré(s)."
    if nb_commentaires:
        message += f" {nb_commentaires} commentaire(s) ajouté(s)."
    return BudgetPosteImportResponse(
        success=True,
        imported=imported_count + updated_count,
        created=imported_count,
        updated=updated_count,
        skipped=skipped_count,
        commentaires=nb_commentaires,
        error_count=0,
        total_lignes=total_rows,
        errors=[],
        backup_path=backup_path,
        message=message,
    )


@router.put("/lines/{line_id}", response_model=BudgetLineSummary, dependencies=[Depends(has_permission("treso.budget.update"))])
async def update_budget_line(
    line_id: int,
    payload: BudgetLineUpdate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetLineSummary:
    result = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.id == line_id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(False),
        )
    )
    line = result.scalar_one_or_none()
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ligne budgétaire introuvable")
    is_super_admin = (user.role or "").lower() == "super_admin"
    if line.is_global and not is_super_admin:
        allowed_fields = {"montant_prevu"}
        if any(field not in allowed_fields for field in payload.model_fields_set):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé au super admin")
    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.id == line.exercice_id,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice and exercice.statut == StatutBudget.CLOTURE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice clôturé")
    if exercice and await _is_locked_exercise(exercice.id, db, tenant_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice verrouillé : il est clôturé ou antérieur à l'année en cours.")

    linked_requisitions = await db.execute(
        select(LigneRequisition.id).where(LigneRequisition.budget_poste_id == line.id).limit(1)
    )
    if linked_requisitions.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Action impossible : des réquisitions sont liées à cette rubrique",
        )
    linked_enc = await db.execute(
        select(Encaissement.id).where(Encaissement.budget_poste_id == line.id).limit(1)
    )
    if linked_enc.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Action impossible : des encaissements sont liés à cette rubrique",
        )
    linked_sorties = await db.execute(
        select(SortieFonds.id).where(SortieFonds.budget_poste_id == line.id).limit(1)
    )
    if linked_sorties.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Action impossible : des sorties de fonds sont liées à cette rubrique",
        )

    if payload.code is not None:
        line.code = _normalize_budget_code(payload.code) or payload.code.strip()
    if payload.libelle is not None:
        line.libelle = payload.libelle.strip()
    if payload.type is not None:
        line.type = payload.type.strip().upper()
    old_parent_id = line.parent_id
    if "parent_id" in payload.model_fields_set or "parent_code" in payload.model_fields_set:
        if payload.parent_id is not None and payload.parent_id == line.id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Rubrique parente invalide")
        parent_id, parent_code = await _resolve_parent_link(
            db,
            exercice_id=line.exercice_id,
            parent_id=payload.parent_id,
            parent_code=payload.parent_code,
            organisation_id=tenant_id,
        )
        line.parent_id = parent_id
        line.parent_code = parent_code
    if payload.active is not None:
        line.active = payload.active
    if payload.is_global is not None:
        if not is_super_admin:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé au super admin")
        line.is_global = payload.is_global
    inclusion_modifiee = (
        payload.inclure_dans_calculs is not None
        and payload.inclure_dans_calculs != line.inclure_dans_calculs
    )
    if payload.inclure_dans_calculs is not None:
        line.inclure_dans_calculs = payload.inclure_dans_calculs
        if inclusion_modifiee:
            await _propager_inclusion(db, line, payload.inclure_dans_calculs)
    if payload.montant_prevu is not None:
        if await _has_children(db, line.id):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Le montant d'une rubrique parente est calculé automatiquement.",
            )
        old_prevu = Decimal(line.montant_prevu or 0)
        if payload.montant_prevu < 0:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Le montant prévu doit être positif")
        line.montant_prevu = payload.montant_prevu
        new_prevu = Decimal(payload.montant_prevu or 0)
        if new_prevu != old_prevu:
            await _log_budget_change(
                db,
                exercice_id=line.exercice_id,
                budget_poste_id=line.id,
                action="update",
                field_name="montant_prevu",
                old_value=old_prevu,
                new_value=new_prevu,
                user=user,
            )

    await db.flush()
    # Basculer l'inclusion change le total du parent aussi sûrement qu'un
    # changement de montant : le recalcul doit suivre dans les deux cas.
    if payload.montant_prevu is not None or inclusion_modifiee or line.parent_id != old_parent_id:
        await _refresh_parent_totals(db, line.parent_id)
        if old_parent_id and old_parent_id != line.parent_id:
            await _refresh_parent_totals(db, old_parent_id)
    await db.commit()
    await db.refresh(line)

    montant_prevu = Decimal(line.montant_prevu or 0)
    montant_engage = Decimal(line.montant_engage or 0)
    montant_paye = Decimal(line.montant_paye or 0)
    is_depense = (line.type or "").upper() == "DEPENSE"
    base_consomme = _base_consomme(
        is_depense=is_depense, montant_engage=montant_engage, montant_paye=montant_paye
    )
    disponible = montant_prevu - base_consomme
    pourcentage = (base_consomme / montant_prevu) * Decimal("100") if montant_prevu > 0 else Decimal("0")

    return BudgetLineSummary(
        id=line.id,
        code=line.code,
        libelle=line.libelle,
        parent_code=line.parent_code,
        parent_id=line.parent_id,
        type=line.type,
        active=line.active,
        is_global=line.is_global,
        inclure_dans_calculs=line.inclure_dans_calculs,
        code_poste_arrieres=line.code_poste_arrieres,
        montant_prevu=montant_prevu,
        montant_engage=montant_engage,
        montant_paye=montant_paye,
        montant_disponible=disponible,
        pourcentage_consomme=pourcentage,
    )


@router.put("/postes/{poste_id}", response_model=BudgetPosteSummary, dependencies=[Depends(has_permission("treso.budget.update"))])
async def update_budget_poste(
    poste_id: int,
    payload: BudgetPosteUpdate,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> BudgetPosteSummary:
    return await update_budget_line(line_id=poste_id, payload=payload, user=user, tenant_id=tenant_id, db=db)


@router.delete("/lines/{line_id}", dependencies=[Depends(has_permission("treso.budget.delete"))])
async def delete_budget_line(
    line_id: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.id == line_id,
            BudgetPoste.organisation_id == tenant_id,
        )
    )
    line = result.scalar_one_or_none()
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ligne budgétaire introuvable")
    is_super_admin = (user.role or "").lower() == "super_admin"
    if line.is_global and not is_super_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Réservé au super admin")
    if await _has_children(db, line.id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Suppression impossible : la rubrique possède des sous-rubriques.",
        )
    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.id == line.exercice_id,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice and exercice.statut == StatutBudget.CLOTURE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice clôturé")
    if exercice and await _is_locked_exercise(exercice.id, db, tenant_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice verrouillé : il est clôturé ou antérieur à l'année en cours.")
    line.is_deleted = True
    line.deleted_at = datetime.now(timezone.utc)
    line.deleted_by = user.id
    await db.flush()
    await _refresh_parent_totals(db, line.parent_id)
    await _log_budget_change(
        db,
        exercice_id=line.exercice_id,
        budget_poste_id=line.id,
        action="delete",
        field_name="ligne",
        old_value=None,
        new_value=None,
        user=user,
    )
    await db.commit()
    return {"ok": True}


@router.delete("/postes/{poste_id}", dependencies=[Depends(has_permission("treso.budget.delete"))])
async def delete_budget_poste(
    poste_id: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await delete_budget_line(line_id=poste_id, user=user, tenant_id=tenant_id, db=db)


@router.post("/lines/{line_id}/restore", dependencies=[Depends(has_permission("treso.budget.delete"))])
async def restore_budget_line(
    line_id: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = await db.execute(
        select(BudgetPoste).where(
            BudgetPoste.id == line_id,
            BudgetPoste.organisation_id == tenant_id,
            BudgetPoste.is_deleted.is_(True),
        )
    )
    line = result.scalar_one_or_none()
    if line is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ligne budgétaire introuvable")
    ex_res = await db.execute(
        select(BudgetExercice).where(
            BudgetExercice.id == line.exercice_id,
            BudgetExercice.organisation_id == tenant_id,
        )
    )
    exercice = ex_res.scalar_one_or_none()
    if exercice and exercice.statut == StatutBudget.CLOTURE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice clôturé")
    if exercice and await _is_locked_exercise(exercice.id, db, tenant_id):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Exercice verrouillé : il est clôturé ou antérieur à l'année en cours.")

    line.is_deleted = False
    line.deleted_at = None
    line.deleted_by = None
    await db.flush()
    await _refresh_parent_totals(db, line.parent_id)
    await _log_budget_change(
        db,
        exercice_id=line.exercice_id,
        budget_poste_id=line.id,
        action="restore",
        field_name="ligne",
        old_value=None,
        new_value=None,
        user=user,
    )
    await db.commit()
    return {"ok": True}


@router.post("/postes/{poste_id}/restore", dependencies=[Depends(has_permission("treso.budget.delete"))])
async def restore_budget_poste(
    poste_id: int,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> dict:
    return await restore_budget_line(line_id=poste_id, user=user, tenant_id=tenant_id, db=db)
