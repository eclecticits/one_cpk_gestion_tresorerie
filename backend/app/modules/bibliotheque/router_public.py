"""Pages publiques de la bibliothèque : sans compte. Seule la visite de la salle y écrit.

L'organisation se déduit du jeton ou du slug de l'adresse, jamais d'un en-tête.
Le module doit être activé. Un livre n'y montre que `OuvragePublic`.

Pas de `from __future__ import annotations` ici : slowapi enveloppe les routes,
et FastAPI ne saurait plus résoudre des annotations écrites en texte.
"""

from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.limiter import limiter
from app.core.tenant_context import get_current_tenant_id, set_current_tenant_id
from app.db.session import get_db, tenant_scope_bypass
from app.models.organisation import Organisation
from app.models.organisation_settings import OrganisationSettings
from app.models.print_settings import PrintSettings

from .erreurs import introuvable
from .models import BiblioExemplaire
from .presentation import fiche_scannee, ouvrage_catalogue
from .schemas import CataloguePage, OuvrageCatalogue, OuvragePublic
from .schemas_circulation import MerciOut, SalleOut, VisitePubliqueIn
from .services import catalogue, codes, couvertures, visites
from .services.activation import module_actif
from .services.reglages import lire_reglages

router = APIRouter(prefix="/public/bibliotheque", tags=["Bibliothèque publique"])


@asynccontextmanager
async def _bibliotheque(db: AsyncSession, condition):
    """Pose le contexte de l'organisation le temps de la lecture, puis remet le précédent."""
    async with tenant_scope_bypass(db):
        ligne = (
            await db.execute(
                select(Organisation.id, Organisation.slug, OrganisationSettings.modules_config)
                .outerjoin(OrganisationSettings, OrganisationSettings.organisation_id == Organisation.id)
                .where(condition, Organisation.is_active.is_(True))
                .limit(1)
            )
        ).first()
    if ligne is None or not module_actif(ligne.modules_config):
        raise introuvable("Page")
    precedent = get_current_tenant_id()
    set_current_tenant_id(ligne.id)
    try:
        yield ligne.id, ligne.slug
    finally:
        set_current_tenant_id(precedent)


@router.get("/b/{jeton}", response_model=OuvragePublic)
@limiter.limit(lambda: settings.biblio_limite_fiche)
async def fiche_d_un_livre(request: Request, jeton: str, db: AsyncSession = Depends(get_db)) -> OuvragePublic:
    lecture = codes.lire_code(jeton)
    if lecture is None or lecture[0] != "jeton":
        raise introuvable("Livre")
    proprietaire = select(BiblioExemplaire.organisation_id).where(BiblioExemplaire.jeton == jeton).scalar_subquery()
    async with _bibliotheque(db, Organisation.id == proprietaire) as (organisation_id, slug):
        trouve = await catalogue.resoudre_code(db, organisation_id, jeton)
        ouvrage = await catalogue.trouver_ouvrage(db, organisation_id, trouve.ouvrage_id)
        exemplaire = next(e for e in ouvrage.exemplaires if e.id == trouve.id)
        return fiche_scannee(ouvrage, exemplaire, slug)


@router.get("/{slug}/ouvrages", response_model=CataloguePage)
@limiter.limit(lambda: settings.biblio_limite_recherche)
async def catalogue_public(
    request: Request,
    slug: str,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> CataloguePage:
    async with _bibliotheque(db, Organisation.slug == slug.lower()) as (organisation_id, slug_exact):
        ouvrages, total = await catalogue.chercher_ouvrages(
            db, organisation_id, q=q, public=True, limit=limit, offset=offset
        )
        return CataloguePage(items=[ouvrage_catalogue(o, slug_exact) for o in ouvrages], total=total)


@router.get("/{slug}/ouvrages/{ouvrage_id}", response_model=OuvrageCatalogue)
@limiter.limit(lambda: settings.biblio_limite_fiche)
async def ouvrage_public(
    request: Request, slug: str, ouvrage_id: int, db: AsyncSession = Depends(get_db)
) -> OuvrageCatalogue:
    async with _bibliotheque(db, Organisation.slug == slug.lower()) as (organisation_id, slug_exact):
        ouvrage = await catalogue.trouver_ouvrage(db, organisation_id, ouvrage_id, public=True)
        return ouvrage_catalogue(ouvrage, slug_exact)


@router.get("/{slug}/couvertures/{ouvrage_id}")
@limiter.limit(lambda: settings.biblio_limite_couverture)
async def couverture_publique(
    request: Request, slug: str, ouvrage_id: int, db: AsyncSession = Depends(get_db)
) -> FileResponse:
    async with _bibliotheque(db, Organisation.slug == slug.lower()) as (organisation_id, _):
        ouvrage = await catalogue.trouver_ouvrage(db, organisation_id, ouvrage_id)
        fichier = couvertures.chemin(ouvrage.couverture_chemin)
    if fichier is None:
        raise introuvable("Couverture")
    return FileResponse(
        fichier,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=604800", "X-Content-Type-Options": "nosniff"},
    )


@router.get("/{slug}/salle", response_model=SalleOut)
@limiter.limit(lambda: settings.biblio_limite_fiche)
async def salle(request: Request, slug: str, db: AsyncSession = Depends(get_db)) -> SalleOut:
    """Nom de la bibliothèque et mention sur les données, pour la page de visite."""
    async with _bibliotheque(db, Organisation.slug == slug.lower()) as (organisation_id, _):
        reglages = await lire_reglages(db, organisation_id)
        organisation = await db.get(Organisation, organisation_id)
        impression = await db.scalar(select(PrintSettings).where(PrintSettings.organisation_id == organisation_id).limit(1))
        contacts = (organisation.email_contact, getattr(impression, "email", None), organisation.telephone, getattr(impression, "phone", None))
        return SalleOut(
            nom=organisation.nom, visites_ouvertes=reglages.visites_publiques, conservation_mois=reglages.conservation_mois,
            contact=next((c.strip() for c in contacts if c and c.strip()), None),
        )


@router.post("/{slug}/visites", response_model=MerciOut)
@limiter.limit(lambda: settings.biblio_limite_visite)
async def signaler_visite(
    request: Request, slug: str, payload: VisitePubliqueIn, db: AsyncSession = Depends(get_db)
) -> MerciOut:
    """La réponse est la même que la personne soit connue ou non, et ne nomme jamais personne."""
    async with _bibliotheque(db, Organisation.slug == slug.lower()) as (organisation_id, _):
        if not (await lire_reglages(db, organisation_id)).visites_publiques:
            raise introuvable("Page")
        await visites.enregistrer(db, organisation_id, motif=payload.motif, source="QR", identifiant=payload.identifiant)
    return MerciOut(message="Merci, votre visite est enregistrée.")
