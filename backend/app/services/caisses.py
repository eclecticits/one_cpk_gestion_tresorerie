"""Caisses d'une organisation : une par défaut, d'autres à ajouter ou retirer.

Point de passage unique de tout ce qui lit ou modifie le solde d'une caisse.
Chaque caisse tient deux soldes (USD, CDF) et sa propre session : elle
s'ouvre, se clôture et se compte (billetage) seule.

Règles :

- une opération de caisse touche toujours une caisse précise. Sans caisse
  désignée, c'est la caisse par défaut de l'organisation ;
- la caisse par défaut existe toujours, active ; elle ne se retire pas tant
  qu'une autre n'a pas pris sa place ;
- une caisse retirée reste en base, inactive, avec son historique. On ne la
  retire qu'à solde nul : le reste part d'abord par un transfert caisse → caisse.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.caisse_centrale import CaisseCentrale

NOM_CAISSE_PAR_DEFAUT = "Caisse principale"
DEVISES_CAISSE = ("USD", "CDF")


def _verrou_solde(query):
    """Verrou de solde : `FOR NO KEY UPDATE`, pas `FOR UPDATE`.

    Les mouvements référencent la caisse par clé étrangère (`caisse_id`) : les
    insérer pose un `FOR KEY SHARE` sur sa ligne. `FOR UPDATE` entrerait en
    conflit avec ce verrou, et deux caissiers qui encaissent ensemble
    s'interbloqueraient (chacun tient le partage, chacun attend l'exclusif).
    Mettre à jour un solde ne touche pas la clé : `NO KEY UPDATE` suffit.
    """
    return query.with_for_update(key_share=True).execution_options(populate_existing=True)


def _devise(devise: str | None) -> str:
    valeur = (devise or "").strip().upper()
    if valeur not in DEVISES_CAISSE:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="devise invalide (USD, CDF)")
    return valeur


async def caisse_par_defaut(db: AsyncSession, tenant_id: int, *, for_update: bool = False) -> CaisseCentrale:
    """La caisse par défaut de l'organisation, créée au premier besoin.

    Lire d'abord, n'insérer que si elle manque : un `INSERT … ON CONFLICT`
    systématique attend la fin de toute transaction qui vient de modifier la
    ligne (pour savoir si le conflit est réel) — deux caissiers qui encaissent
    ensemble s'interbloquaient ainsi avant même d'atteindre le verrou de caisse.
    """
    query = select(CaisseCentrale).where(
        CaisseCentrale.organisation_id == tenant_id,
        CaisseCentrale.is_default.is_(True),
    )
    if for_update:
        query = _verrou_solde(query)
    caisse = (await db.execute(query)).scalar_one_or_none()
    if caisse is not None:
        return caisse
    await db.execute(
        pg_insert(CaisseCentrale)
        .values(
            organisation_id=tenant_id,
            nom=NOM_CAISSE_PAR_DEFAUT,
            is_default=True,
            is_active=True,
            solde_usd=0,
            solde_cdf=0,
            est_ouverte=False,
            derniere_maj=datetime.now(timezone.utc),
        )
        .on_conflict_do_nothing(index_elements=["organisation_id"], index_where=text("is_default"))
    )
    return (await db.execute(query)).scalar_one()


async def charger_caisse(
    db: AsyncSession,
    tenant_id: int,
    caisse_id: int | None,
    *,
    for_update: bool = False,
    active: bool = True,
) -> CaisseCentrale:
    """La caisse désignée, ou la caisse par défaut si aucune ne l'est.

    `active=False` admet une caisse retirée : c'est le cas d'une lecture
    d'historique ou de l'annulation d'une opération ancienne.
    """
    if caisse_id is None:
        return await caisse_par_defaut(db, tenant_id, for_update=for_update)
    query = select(CaisseCentrale).where(
        CaisseCentrale.id == caisse_id,
        CaisseCentrale.organisation_id == tenant_id,
    )
    if for_update:
        query = _verrou_solde(query)
    caisse = (await db.execute(query)).scalar_one_or_none()
    if caisse is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="caisse_id invalide")
    if active and not caisse.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"La caisse « {caisse.nom} » est retirée : choisissez une autre caisse.",
        )
    return caisse


async def lister_caisses(db: AsyncSession, tenant_id: int, *, actives_seulement: bool = True) -> list[CaisseCentrale]:
    """Les caisses de l'organisation, la caisse par défaut en tête."""
    await caisse_par_defaut(db, tenant_id)
    query = select(CaisseCentrale).where(CaisseCentrale.organisation_id == tenant_id)
    if actives_seulement:
        query = query.where(CaisseCentrale.is_active.is_(True))
    query = query.order_by(CaisseCentrale.is_default.desc(), CaisseCentrale.nom.asc(), CaisseCentrale.id.asc())
    return list((await db.execute(query)).scalars().all())


async def soldes_agreges(db: AsyncSession, tenant_id: int) -> tuple[Decimal, Decimal, datetime | None]:
    """Somme des soldes de toutes les caisses : (USD, CDF, dernière mise à jour)."""
    row = (
        await db.execute(
            select(
                func.coalesce(func.sum(CaisseCentrale.solde_usd), 0),
                func.coalesce(func.sum(CaisseCentrale.solde_cdf), 0),
                func.max(CaisseCentrale.derniere_maj),
            ).where(CaisseCentrale.organisation_id == tenant_id)
        )
    ).one()
    return Decimal(row[0] or 0), Decimal(row[1] or 0), row[2]


def solde(caisse: CaisseCentrale, devise: str) -> Decimal:
    devise = _devise(devise)
    return Decimal((caisse.solde_usd if devise == "USD" else caisse.solde_cdf) or 0)


def exiger_ouverte(caisse: CaisseCentrale, operation: str) -> None:
    """Refuse l'opération sur une caisse fermée. `operation` complète la phrase."""
    if not caisse.est_ouverte:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Caisse « {caisse.nom} » fermée : ouvrez-la avant {operation}.",
        )


def mouvementer(caisse: CaisseCentrale, devise: str, delta: Decimal | int | float, *, controler_solde: bool = True) -> None:
    """Ajoute `delta` (négatif pour une sortie) au solde de la caisse dans `devise`.

    Une caisse ne descend jamais sous zéro : on ne sort pas d'un tiroir plus
    que ce qu'il contient. `controler_solde=False` laisse ce garde-fou à la
    contrainte de la base, pour les rares chemins qui l'ont déjà vérifié.
    """
    devise = _devise(devise)
    delta = Decimal(str(delta))
    nouveau = solde(caisse, devise) + delta
    if controler_solde and nouveau < 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Solde insuffisant dans la caisse « {caisse.nom} » ({devise}).",
        )
    if devise == "USD":
        caisse.solde_usd = nouveau
    else:
        caisse.solde_cdf = nouveau
    caisse.derniere_maj = datetime.now(timezone.utc)


def filtre_caisse(colonne, caisse: CaisseCentrale):
    """Condition SQL : la ligne appartient-elle à `caisse` ?

    Une ligne de caisse sans `caisse_id` (antérieure aux caisses multiples, ou
    écrite par un chemin qui n'en désigne pas) appartient à la caisse par
    défaut : c'est là que son argent est entré.
    """
    if caisse.is_default:
        return or_(colonne == caisse.id, colonne.is_(None))
    return colonne == caisse.id
