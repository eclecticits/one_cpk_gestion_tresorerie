"""API de gestion de la bibliothèque. Chaque route porte sa permission."""

from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.db.session import get_db
from app.models.organisation import Organisation
from app.models.user import User

from .models import BiblioDomaine, BiblioEmplacement, BiblioJournal
from .presentation import emplacement_out, exemplaire_out, ouvrage_out, ouvrage_proche, ouvrage_resume
from .schemas import (
    DomaineIn, DomaineModif, DomaineOut, EmplacementIn, EmplacementModif, EmplacementOut, ExemplaireModif,
    ExemplairesIn, Format, JournalLigne, JournalPage, OuvrageIn, OuvrageModif, OuvrageOut, OuvragesPage,
    ReglagesIn, ReglagesOut, RetraitIn, ScanOut, StatsOut, TypeOuvrage, VerificationOut,
)
from . import router_circulation, router_outils
from .services import catalogue, couvertures, notices
from .services import reglages as reglages_service
from .services.taches import prevenir_en_arriere_plan
from .erreurs import introuvable

router = APIRouter(prefix="/bibliotheque", tags=["Bibliothèque"])
router.include_router(router_circulation.router)
router.include_router(router_outils.router)

VOIR = [Depends(has_permission("bibliotheque.view"))]
CATALOGUER = [Depends(has_permission("bibliotheque.catalogue"))]
RETIRER = [Depends(has_permission("bibliotheque.retirer"))]
REGLER = [Depends(has_permission("bibliotheque.settings"))]
JOURNAL = [Depends(has_permission("bibliotheque.view_audit_logs"))]


async def _slug(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)) -> str:
    return await db.scalar(select(Organisation.slug).where(Organisation.id == tenant_id)) or ""


@router.get("/stats", response_model=StatsOut, dependencies=VOIR)
async def stats(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)) -> dict:
    await reglages_service.initialiser(db, tenant_id)
    return await catalogue.statistiques(db, tenant_id)


# --- Ouvrages -----------------------------------------------------------------


@router.get("/ouvrages", response_model=OuvragesPage, dependencies=VOIR)
async def lister_ouvrages(
    q: str | None = Query(default=None, max_length=200),
    domaine_id: int | None = None,
    type_ouvrage: TypeOuvrage | None = None,
    format: Format | None = None,
    disponible: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvragesPage:
    ouvrages, total = await catalogue.chercher_ouvrages(
        db, tenant_id, q=q, domaine_id=domaine_id, type_ouvrage=type_ouvrage, format=format, disponible=disponible,
        limit=limit, offset=offset,
    )
    return OuvragesPage(items=[ouvrage_resume(o, slug) for o in ouvrages], total=total)


# Avant `/ouvrages/{id}`, qui la prendrait pour un identifiant.
@router.get("/ouvrages/verification", response_model=VerificationOut, dependencies=CATALOGUER)
async def verifier_ouvrage(
    isbn: str | None = Query(default=None, max_length=40),
    titre: str | None = Query(default=None, max_length=500),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> VerificationOut:
    """Ouvrage déjà au catalogue (même ISBN) ou titres très proches, avant de créer une fiche."""
    isbn13, existant, proches = await catalogue.verifier(db, tenant_id, isbn=isbn, titre=titre)
    return VerificationOut(
        isbn13=isbn13,
        existant=ouvrage_proche(existant) if existant else None,
        proches=[ouvrage_proche(o) for o in proches],
    )


@router.get("/ouvrages/{ouvrage_id}", response_model=OuvrageOut, dependencies=VOIR)
async def lire_ouvrage(
    ouvrage_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    return ouvrage_out(await catalogue.trouver_ouvrage(db, tenant_id, ouvrage_id), slug)


@router.post("/ouvrages", response_model=OuvrageOut, status_code=status.HTTP_201_CREATED, dependencies=CATALOGUER)
async def creer_ouvrage(
    payload: OuvrageIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    exemplaires = payload.exemplaires
    ouvrage = await catalogue.creer_ouvrage(
        db, tenant_id, user, payload.model_dump(exclude={"exemplaires"}),
        nombre=exemplaires.nombre if exemplaires else 0,
        exemplaire=exemplaires.model_dump(exclude={"nombre"}) if exemplaires else None,
    )
    return ouvrage_out(ouvrage, slug)


@router.patch("/ouvrages/{ouvrage_id}", response_model=OuvrageOut, dependencies=CATALOGUER)
async def modifier_ouvrage(
    ouvrage_id: int,
    payload: OuvrageModif,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    ouvrage = await catalogue.modifier_ouvrage(
        db, tenant_id, user, ouvrage_id, payload.model_dump(exclude_unset=True)
    )
    return ouvrage_out(ouvrage, slug)


@router.post("/ouvrages/{ouvrage_id}/couverture", response_model=OuvrageOut, dependencies=CATALOGUER)
async def envoyer_couverture(
    ouvrage_id: int,
    fichier: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    contenu = await fichier.read(couvertures.TAILLE_MAX_ENVOI + 1)
    return ouvrage_out(await catalogue.changer_couverture(db, tenant_id, user, ouvrage_id, contenu), slug)


@router.post("/ouvrages/{ouvrage_id}/couverture-en-ligne", response_model=OuvrageOut, dependencies=CATALOGUER)
async def reprendre_couverture_en_ligne(
    ouvrage_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    """Couverture trouvée par ISBN, réencodée comme une image envoyée."""
    ouvrage = await catalogue.trouver_ouvrage(db, tenant_id, ouvrage_id)
    image = await notices.couverture(ouvrage.isbn13) if ouvrage.isbn13 else None
    if not image:
        raise introuvable("Couverture")
    return ouvrage_out(await catalogue.changer_couverture(db, tenant_id, user, ouvrage_id, image), slug)


# --- Exemplaires --------------------------------------------------------------


@router.post(
    "/ouvrages/{ouvrage_id}/exemplaires",
    response_model=OuvrageOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=CATALOGUER,
)
async def ajouter_exemplaires(
    ouvrage_id: int,
    payload: ExemplairesIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    ouvrage, servies = await catalogue.ajouter_exemplaires(
        db, tenant_id, user, ouvrage_id, payload.nombre, payload.model_dump(exclude={"nombre"})
    )
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return ouvrage_out(ouvrage, slug)


@router.patch("/exemplaires/{exemplaire_id}", response_model=OuvrageOut, dependencies=CATALOGUER)
async def modifier_exemplaire(
    exemplaire_id: int,
    payload: ExemplaireModif,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    ouvrage, servies = await catalogue.modifier_exemplaire(
        db, tenant_id, user, exemplaire_id, payload.model_dump(exclude_unset=True)
    )
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return ouvrage_out(ouvrage, slug)


@router.post("/exemplaires/{exemplaire_id}/retrait", response_model=OuvrageOut, dependencies=RETIRER)
async def retirer_exemplaire(
    exemplaire_id: int,
    payload: RetraitIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> OuvrageOut:
    ouvrage, servies = await catalogue.retirer_exemplaire(db, tenant_id, user, exemplaire_id, payload.motif)
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return ouvrage_out(ouvrage, slug)


# `:path` : un QR code contient une adresse complète, avec ses barres obliques.
@router.get("/scan/{code:path}", response_model=ScanOut, dependencies=VOIR)
async def scanner(
    code: str,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> ScanOut:
    trouve = await catalogue.resoudre_code(db, tenant_id, code)
    ouvrage = await catalogue.trouver_ouvrage(db, tenant_id, trouve.ouvrage_id)
    exemplaire = next(e for e in ouvrage.exemplaires if e.id == trouve.id)
    return ScanOut(ouvrage=ouvrage_resume(ouvrage, slug), exemplaire=exemplaire_out(exemplaire, ouvrage))


# --- Réglages -----------------------------------------------------------------


@router.get("/reglages", response_model=ReglagesOut, dependencies=VOIR)
async def lire_reglages(
    db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id), slug: str = Depends(_slug)
) -> ReglagesOut:
    return ReglagesOut.model_validate(await reglages_service.lire_reglages(db, tenant_id)).model_copy(update={"slug": slug})


@router.put("/reglages", response_model=ReglagesOut, dependencies=REGLER)
async def modifier_reglages(
    payload: ReglagesIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    slug: str = Depends(_slug),
) -> ReglagesOut:
    reglages = await reglages_service.modifier_reglages(db, tenant_id, user, payload.model_dump(exclude_unset=True))
    return ReglagesOut.model_validate(reglages).model_copy(update={"slug": slug})


@router.get("/domaines", response_model=list[DomaineOut], dependencies=VOIR)
async def lister_domaines(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)):
    return await reglages_service.lister_domaines(db, tenant_id)


@router.post("/domaines", response_model=DomaineOut, status_code=status.HTTP_201_CREATED, dependencies=REGLER)
async def creer_domaine(
    payload: DomaineIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
):
    await reglages_service.initialiser(db, tenant_id)
    return await reglages_service.enregistrer(
        db, tenant_id, user, BiblioDomaine(organisation_id=tenant_id), payload.model_dump(),
        genre="domaine", doublon=f"Le domaine {payload.code} existe déjà.",
    )


@router.patch("/domaines/{domaine_id}", response_model=DomaineOut, dependencies=REGLER)
async def modifier_domaine(
    domaine_id: int,
    payload: DomaineModif,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
):
    domaine = await reglages_service.trouver_domaine(db, tenant_id, domaine_id)
    return await reglages_service.enregistrer(
        db, tenant_id, user, domaine, payload.model_dump(exclude_unset=True),
        genre="domaine", doublon="Un autre domaine porte déjà ce code.",
    )


@router.get("/emplacements", response_model=list[EmplacementOut], dependencies=VOIR)
async def lister_emplacements(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)):
    return [emplacement_out(e, n) for e, n in await reglages_service.lister_emplacements(db, tenant_id)]


@router.post("/emplacements", response_model=EmplacementOut, status_code=status.HTTP_201_CREATED, dependencies=REGLER)
async def creer_emplacement(
    payload: EmplacementIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
):
    return emplacement_out(
        await reglages_service.enregistrer(
            db, tenant_id, user, BiblioEmplacement(organisation_id=tenant_id), payload.model_dump(),
            genre="emplacement", doublon="Cet emplacement existe déjà.",
        )
    )


@router.patch("/emplacements/{emplacement_id}", response_model=EmplacementOut, dependencies=REGLER)
async def modifier_emplacement(
    emplacement_id: int,
    payload: EmplacementModif,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
):
    emplacement = await reglages_service.trouver_emplacement(db, tenant_id, emplacement_id)
    return emplacement_out(
        await reglages_service.enregistrer(
            db, tenant_id, user, emplacement, payload.model_dump(exclude_unset=True),
            genre="emplacement", doublon="Cet emplacement existe déjà.",
        )
    )


@router.delete("/emplacements/{emplacement_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=REGLER)
async def supprimer_emplacement(
    emplacement_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    await reglages_service.supprimer_emplacement(db, tenant_id, user, emplacement_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Journal ------------------------------------------------------------------


@router.get("/journal", response_model=JournalPage, dependencies=JOURNAL)
async def lire_journal(
    action: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> JournalPage:
    conditions = [BiblioJournal.organisation_id == tenant_id]
    if action:
        conditions.append(BiblioJournal.action == action)
    total = await db.scalar(select(func.count(BiblioJournal.id)).where(*conditions))
    lignes = await db.execute(
        select(BiblioJournal, User.prenom, User.nom)
        .outerjoin(User, User.id == BiblioJournal.user_id)
        .where(*conditions)
        .order_by(BiblioJournal.id.desc())
        .limit(limit)
        .offset(offset)
    )
    return JournalPage(
        items=[
            JournalLigne(
                id=j.id, action=j.action, target_type=j.target_type, target_id=j.target_id, details=j.metadata_json,
                utilisateur=" ".join(p for p in (prenom, nom) if p) or None, created_at=j.created_at,
            )
            for j, prenom, nom in lignes.all()
        ],
        total=int(total or 0),
    )
