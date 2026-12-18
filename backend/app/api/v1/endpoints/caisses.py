"""Caisses : lister, ajouter, renommer, désigner la caisse par défaut, retirer.

Les mouvements d'argent ne passent pas ici : une caisse s'alimente et se vide
par les opérations habituelles (encaissements, sorties, transferts). Seule une
caisse vide se retire.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.core.permissions import PERMISSION_GERER_CAISSES
from app.db.session import get_db
from app.models.caisse_centrale import CaisseCentrale
from app.models.user import User
from app.modules.comptabilite.models import ComptaCompte
from app.schemas.caisse import CaisseCreate, CaisseOut, CaisseRetrait, CaisseUpdate
from app.services.audit_service import get_request_ip, log_action
from app.services.caisses import charger_caisse, lister_caisses, solde

router = APIRouter()


async def _verifier_compte_comptable(db: AsyncSession, tenant_id: int, compte_id: int | None) -> None:
    if compte_id is None:
        return
    compte = await db.get(ComptaCompte, compte_id)
    if compte is None or compte.organisation_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="compte_comptable_id invalide")


async def _verifier_nom_libre(db: AsyncSession, tenant_id: int, nom: str, sauf_id: int | None = None) -> None:
    query = select(CaisseCentrale.id).where(
        CaisseCentrale.organisation_id == tenant_id,
        func.lower(CaisseCentrale.nom) == nom.lower(),
    )
    if sauf_id is not None:
        query = query.where(CaisseCentrale.id != sauf_id)
    if (await db.execute(query.limit(1))).first() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Une caisse « {nom} » existe déjà.")


@router.get("", response_model=list[CaisseOut])
async def list_caisses(
    toutes: bool = Query(default=False, description="Inclure les caisses retirées"),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> list[CaisseOut]:
    caisses = await lister_caisses(db, tenant_id, actives_seulement=not toutes)
    await db.commit()  # la caisse par défaut a pu être créée au passage
    return [CaisseOut.model_validate(c) for c in caisses]


@router.post(
    "",
    response_model=CaisseOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(has_permission(PERMISSION_GERER_CAISSES))],
)
async def create_caisse(
    payload: CaisseCreate,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> CaisseOut:
    nom = " ".join(payload.nom.split())
    await lister_caisses(db, tenant_id)  # garantit la caisse par défaut
    await _verifier_nom_libre(db, tenant_id, nom)
    await _verifier_compte_comptable(db, tenant_id, payload.compte_comptable_id)
    # Une caisse neuve est vide et fermée : elle s'ouvre comme les autres, avec
    # son comptage, et s'alimente par un transfert ou un approvisionnement.
    caisse = CaisseCentrale(
        organisation_id=tenant_id,
        nom=nom,
        is_default=False,
        is_active=True,
        solde_usd=Decimal("0"),
        solde_cdf=Decimal("0"),
        est_ouverte=False,
        compte_comptable_id=payload.compte_comptable_id,
        derniere_maj=datetime.now(timezone.utc),
    )
    db.add(caisse)
    await db.flush()
    await log_action(
        db,
        user_id=user.id,
        action="CAISSE_CREATED",
        target_table="caisse_centrale",
        target_id=str(caisse.id),
        new_value={"nom": nom, "compte_comptable_id": payload.compte_comptable_id},
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(caisse)
    return CaisseOut.model_validate(caisse)


@router.patch(
    "/{caisse_id}",
    response_model=CaisseOut,
    dependencies=[Depends(has_permission(PERMISSION_GERER_CAISSES))],
)
async def update_caisse(
    caisse_id: int,
    payload: CaisseUpdate,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> CaisseOut:
    caisse = await charger_caisse(db, tenant_id, caisse_id, for_update=True)
    data = payload.model_dump(exclude_unset=True)
    avant = {"nom": caisse.nom, "compte_comptable_id": caisse.compte_comptable_id, "is_default": caisse.is_default}

    if data.get("nom"):
        nom = " ".join(data["nom"].split())
        await _verifier_nom_libre(db, tenant_id, nom, sauf_id=caisse.id)
        caisse.nom = nom
    if "compte_comptable_id" in data:
        await _verifier_compte_comptable(db, tenant_id, data["compte_comptable_id"])
        caisse.compte_comptable_id = data["compte_comptable_id"]
    if data.get("is_default") is False and caisse.is_default:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Désignez une autre caisse par défaut : il en faut toujours une.",
        )
    if data.get("is_default") and not caisse.is_default:
        # Une seule caisse par défaut (index unique) : l'ancienne cède d'abord.
        ancienne = await charger_caisse(db, tenant_id, None, for_update=True)
        ancienne.is_default = False
        await db.flush()
        caisse.is_default = True

    await db.flush()
    await log_action(
        db,
        user_id=user.id,
        action="CAISSE_UPDATED",
        target_table="caisse_centrale",
        target_id=str(caisse.id),
        old_value=avant,
        new_value={"nom": caisse.nom, "compte_comptable_id": caisse.compte_comptable_id, "is_default": caisse.is_default},
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(caisse)
    return CaisseOut.model_validate(caisse)


@router.post(
    "/{caisse_id}/retrait",
    response_model=CaisseOut,
    dependencies=[Depends(has_permission(PERMISSION_GERER_CAISSES))],
)
async def retirer_caisse(
    caisse_id: int,
    payload: CaisseRetrait,
    request: Request,
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    db: AsyncSession = Depends(get_db),
) -> CaisseOut:
    """Retire une caisse vide.

    Une caisse qui contient encore de l'argent ne se retire pas : on la vide
    d'abord, par un transfert vers une autre caisse ou vers la banque, ou par
    une sortie. Chacune de ces opérations laisse sa trace (référence, écriture,
    pièce) ; un retrait qui déplacerait l'argent de lui-même la cacherait. La
    caisse retirée reste en base, inactive, avec tout son historique.
    """
    caisse = await charger_caisse(db, tenant_id, caisse_id, for_update=True)
    if caisse.is_default:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La caisse par défaut ne se retire pas : désignez d'abord une autre caisse par défaut.",
        )
    restes = {devise: solde(caisse, devise) for devise in ("USD", "CDF")}
    non_nuls = [f"{montant} {devise}" for devise, montant in restes.items() if montant != 0]
    if non_nuls:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"La caisse « {caisse.nom} » contient encore {' et '.join(non_nuls)}. "
                "Videz-la d'abord par un transfert ou une sortie, puis retirez-la."
            ),
        )
    now = datetime.now(timezone.utc)
    caisse.is_active = False
    caisse.est_ouverte = False
    caisse.ouverte_le = None
    caisse.ouverte_par_id = None
    caisse.retiree_le = now
    caisse.derniere_maj = now
    await log_action(
        db,
        user_id=user.id,
        action="CAISSE_RETIREE",
        target_table="caisse_centrale",
        target_id=str(caisse.id),
        new_value={"nom": caisse.nom, "motif": (payload.motif or "").strip() or None},
        ip_address=get_request_ip(request),
    )
    await db.commit()
    await db.refresh(caisse)
    return CaisseOut.model_validate(caisse)
