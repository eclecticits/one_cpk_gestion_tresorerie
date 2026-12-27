"""Imports, étiquettes, notices en ligne, rapports, aide au retrait et récolement."""

from __future__ import annotations

from datetime import date
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Query, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.db.session import get_db
from app.models.user import User

from .audit import journaliser
from .models import BiblioExemplaire, BiblioImport, BiblioOuvrage, BiblioRecolement, BiblioRecolementLigne
from .presentation import exemplaire_out
from .schemas_outils import (
    ConfirmationIn, DecisionIn, EtiquettesIn, ExemplaireARetirer, ExemplaireEtiquette, ExemplairesEtiquettesPage,
    ImportLigne, ImportOut, ImportResume, ImportsPage, IndicateursOut, NoticeOut, RecolementIn, RecolementLigneOut,
    RecolementLignesPage, RecolementOut, RecolementScanIn, RecolementScanOut, RecolementsPage, Resultat,
)
from .services import codes, etiquettes, imports, notices, rapports, recolement
from .services.reglages import lister_domaines
from .services.taches import prevenir_en_arriere_plan

router = APIRouter()

VOIR = [Depends(has_permission("bibliotheque.view"))]
CATALOGUER = [Depends(has_permission("bibliotheque.catalogue"))]
IMPORTER = [Depends(has_permission("bibliotheque.import"))]
RETIRER = [Depends(has_permission("bibliotheque.retirer"))]
EXPORTER = [Depends(has_permission("bibliotheque.export"))]
RECOLER = [Depends(has_permission("bibliotheque.recolement"))]

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _fichier(contenu: bytes, nom: str, type_: str, disposition: str = "attachment") -> Response:
    return Response(contenu, media_type=type_, headers={"Content-Disposition": f'{disposition}; filename="{nom}"'})


# --- Imports ------------------------------------------------------------------


def _import_resume(i: BiblioImport) -> ImportResume:
    r = imports.resume(i.lignes)
    return ImportResume(
        id=i.id, nom_fichier=i.nom_fichier, statut=i.statut, created_at=i.created_at, confirme_le=i.confirme_le,
        annule_le=i.annule_le, nouveaux=r[imports.NOUVEAU], ajoutes=r[imports.AJOUTE], doublons=r[imports.DOUBLON],
        erreurs=r[imports.ERREUR], exemplaires=r["exemplaires"],
    )


def _import(i: BiblioImport) -> ImportOut:
    return ImportOut(
        **_import_resume(i).model_dump(),
        lignes=[
            ImportLigne(
                ligne=l["ligne"], titre=l["titre"], statut=l["statut"], motif=l["motif"], ouvrage_id=l["ouvrage_id"],
                nb_exemplaires=l["valeurs"]["nb_exemplaires"] if l["valeurs"] else None,
            )
            for l in i.lignes
        ],
    )


@router.get("/imports/modele", dependencies=IMPORTER)
async def modele_import(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)) -> Response:
    domaines = [(d.code, d.libelle) for d in await lister_domaines(db, tenant_id) if d.actif]
    return _fichier(await run_in_threadpool(imports.modele, domaines), "modele_bibliotheque.xlsx", XLSX)


@router.get("/imports", response_model=ImportsPage, dependencies=IMPORTER)
async def lister_imports(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ImportsPage:
    """Les imports confirmés ou annulés ; les aperçus sans suite n'y figurent pas."""
    conditions = (BiblioImport.organisation_id == tenant_id, BiblioImport.statut != "APERCU")
    total = await db.scalar(select(func.count(BiblioImport.id)).where(*conditions))
    lignes = await db.scalars(
        select(BiblioImport).where(*conditions).order_by(BiblioImport.id.desc()).limit(limit).offset(offset)
    )
    return ImportsPage(items=[_import_resume(i) for i in lignes], total=int(total or 0))


@router.get("/imports/{import_id}", response_model=ImportOut, dependencies=IMPORTER)
async def lire_import(
    import_id: int, db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)
) -> ImportOut:
    return _import(await imports.trouver(db, tenant_id, import_id))


@router.post("/imports/apercu", response_model=ImportOut, status_code=status.HTTP_201_CREATED, dependencies=IMPORTER)
async def apercu_import(
    fichier: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ImportOut:
    contenu = await fichier.read(imports.TAILLE_MAX + 1)
    return _import(await imports.apercu(db, tenant_id, user, fichier.filename or "", contenu))


@router.post("/imports/{import_id}/confirmer", response_model=ImportOut, dependencies=IMPORTER)
async def confirmer_import(
    import_id: int,
    payload: ConfirmationIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ImportOut:
    confirme, servies = await imports.confirmer(
        db, tenant_id, user, import_id, exclure_erreurs=payload.exclure_erreurs
    )
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return _import(confirme)


@router.post("/imports/{import_id}/annuler", response_model=ImportOut, dependencies=IMPORTER)
async def annuler_import(
    import_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ImportOut:
    return _import(await imports.annuler(db, tenant_id, user, import_id))


# --- Étiquettes ---------------------------------------------------------------


@router.get("/exemplaires", response_model=ExemplairesEtiquettesPage, dependencies=CATALOGUER)
async def lister_exemplaires(
    q: str | None = Query(default=None, max_length=200),
    import_id: int | None = None,
    ouvrage_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ExemplairesEtiquettesPage:
    """Exemplaires à étiqueter, les derniers enregistrés d'abord."""
    conditions = [
        BiblioExemplaire.organisation_id == tenant_id, BiblioExemplaire.statut != "RETIRE", BiblioOuvrage.format == "PAPIER",
    ]
    if import_id is not None:
        conditions.append(BiblioExemplaire.import_id == import_id)
    if ouvrage_id is not None:
        conditions.append(BiblioExemplaire.ouvrage_id == ouvrage_id)
    lecture = codes.lire_code(q or "")
    if lecture and lecture[0] == "code":
        conditions.append(BiblioExemplaire.code_inventaire == lecture[1])
    else:
        conditions += [BiblioOuvrage.recherche.like(f"%{mot}%") for mot in codes.mots(q)]
    joint = select(BiblioExemplaire).join(BiblioOuvrage, BiblioOuvrage.id == BiblioExemplaire.ouvrage_id).where(*conditions)
    total = await db.scalar(select(func.count()).select_from(joint.with_only_columns(BiblioExemplaire.id).subquery()))
    lignes = await db.scalars(
        joint.options(selectinload(BiblioExemplaire.ouvrage), selectinload(BiblioExemplaire.emplacement))
        .order_by(BiblioExemplaire.id.desc()).limit(limit).offset(offset)
    )
    return ExemplairesEtiquettesPage(
        items=[
            ExemplaireEtiquette(
                id=e.id, code_inventaire=e.code_inventaire, cote=e.cote, titre=e.ouvrage.titre,
                emplacement=e.emplacement.libelle if e.emplacement else None, created_at=e.created_at,
            )
            for e in lignes
        ],
        total=int(total or 0),
    )


@router.post("/etiquettes", dependencies=CATALOGUER)
async def imprimer_etiquettes(
    payload: EtiquettesIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    planche = etiquettes.Planche(**payload.model_dump(exclude={"exemplaire_ids"}))
    contenu = await etiquettes.imprimer(db, tenant_id, user, payload.exemplaire_ids, planche)
    return _fichier(contenu, "etiquettes_bibliotheque.pdf", "application/pdf", "inline")


# --- Notices ------------------------------------------------------------------


@router.get("/notices/{isbn}", response_model=NoticeOut, dependencies=CATALOGUER)
async def chercher_notice(isbn: str) -> dict:
    """Toujours une réponse : une panne des services en ligne n'empêche pas la saisie."""
    return await notices.chercher(isbn)


# --- Rapports et aide au retrait ----------------------------------------------


@router.get("/indicateurs", response_model=IndicateursOut, dependencies=VOIR)
async def lire_indicateurs(
    du: date | None = None,
    au: date | None = None,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict:
    return await rapports.indicateurs(db, tenant_id, *rapports.periode(du, au))


@router.get("/rapports/{type_rapport}", dependencies=EXPORTER)
async def telecharger_rapport(
    type_rapport: Literal["inventaire", "prets", "retards", "visites", "activite"],
    format: Literal["pdf", "xlsx"] = "pdf",
    du: date | None = None,
    au: date | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    contenu, nom = await rapports.generer(db, tenant_id, type_rapport, format, du, au)
    # Un export sort des noms et des contacts de l'application : on garde la trace.
    await journaliser(
        db, organisation_id=tenant_id, user_id=user.id, action="rapport.exporter", target_type="rapport",
        target_id=type_rapport, details={"format": format, "du": du, "au": au},
    )
    await db.commit()
    return _fichier(contenu, nom, "application/pdf" if format == "pdf" else XLSX)


@router.get("/retraits/propositions", response_model=list[ExemplaireARetirer], dependencies=RETIRER)
async def proposer_retraits(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)):
    return [
        ExemplaireARetirer(
            exemplaire=exemplaire_out(p["exemplaire"], p["exemplaire"].ouvrage), titre=p["exemplaire"].ouvrage.titre,
            annee=p["exemplaire"].ouvrage.annee, motifs=p["motifs"], dernier_usage=p["dernier_usage"],
        )
        for p in await rapports.a_retirer(db, tenant_id)
    ]


# --- Récolement ---------------------------------------------------------------


async def _campagne(db: AsyncSession, tenant_id: int, c: BiblioRecolement) -> RecolementOut:
    return RecolementOut(
        id=c.id, libelle=c.libelle, perimetre=c.perimetre, statut=c.statut, ouvert_le=c.ouvert_le, clos_le=c.clos_le,
        compte=await recolement.compter(db, tenant_id, c.id),
    )


def _ligne(ligne: BiblioRecolementLigne, resultat: str) -> RecolementLigneOut:
    return RecolementLigneOut(
        id=ligne.id, exemplaire_id=ligne.exemplaire_id,
        code=ligne.exemplaire.code_inventaire if ligne.exemplaire else ligne.code_scanne or "",
        titre=ligne.exemplaire.ouvrage.titre if ligne.exemplaire else None, attendu=ligne.attendu,
        emplacement_attendu=ligne.emplacement_attendu.libelle if ligne.emplacement_attendu else None,
        emplacement_scanne=ligne.emplacement_scanne.libelle if ligne.emplacement_scanne else None,
        resultat=resultat, decision=ligne.decision, decisions_possibles=list(recolement.DECISIONS[resultat]),
        scanne_le=ligne.scanne_le,
    )


@router.get("/recolements", response_model=RecolementsPage, dependencies=RECOLER)
async def lister_recolements(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RecolementsPage:
    lignes, total = await recolement.lister(db, tenant_id, limit, offset)
    return RecolementsPage(items=[await _campagne(db, tenant_id, c) for c in lignes], total=total)


@router.post("/recolements", response_model=RecolementOut, status_code=status.HTTP_201_CREATED, dependencies=RECOLER)
async def ouvrir_recolement(
    payload: RecolementIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RecolementOut:
    campagne = await recolement.ouvrir(
        db, tenant_id, user, type_=payload.type, armoire=payload.armoire, domaine_id=payload.domaine_id,
        libelle=payload.libelle,
    )
    return await _campagne(db, tenant_id, campagne)


@router.get("/recolements/{recolement_id}", response_model=RecolementOut, dependencies=RECOLER)
async def lire_recolement(
    recolement_id: int, db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)
) -> RecolementOut:
    return await _campagne(db, tenant_id, await recolement.trouver(db, tenant_id, recolement_id))


@router.get("/recolements/{recolement_id}/lignes", response_model=RecolementLignesPage, dependencies=RECOLER)
async def lire_lignes_recolement(
    recolement_id: int,
    resultat: Resultat | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RecolementLignesPage:
    await recolement.trouver(db, tenant_id, recolement_id)
    lignes = await recolement.lire_lignes(db, tenant_id, recolement_id, resultat=resultat)
    return RecolementLignesPage(items=[_ligne(l, r) for l, r in lignes[offset:offset + limit]], total=len(lignes))


@router.post("/recolements/{recolement_id}/scans", response_model=RecolementScanOut, dependencies=RECOLER)
async def scanner_recolement(
    recolement_id: int,
    payload: RecolementScanIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RecolementScanOut:
    ligne_id, resultat, deja = await recolement.scanner(
        db, tenant_id, user, recolement_id, payload.code, payload.emplacement_id
    )
    return RecolementScanOut(ligne=_ligne(await recolement.lire_ligne(db, tenant_id, ligne_id), resultat), deja_scanne=deja)


@router.post("/recolements/{recolement_id}/decisions", response_model=RecolementOut, dependencies=RECOLER)
async def decider_recolement(
    recolement_id: int,
    payload: DecisionIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RecolementOut:
    servies = await recolement.decider(db, tenant_id, user, recolement_id, payload.ligne_ids, payload.decision)
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return await _campagne(db, tenant_id, await recolement.trouver(db, tenant_id, recolement_id))


@router.post("/recolements/{recolement_id}/cloture", response_model=RecolementOut, dependencies=RECOLER)
async def clore_recolement(
    recolement_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RecolementOut:
    return await _campagne(db, tenant_id, await recolement.clore(db, tenant_id, user, recolement_id))


@router.get("/recolements/{recolement_id}/pv", dependencies=RECOLER)
async def imprimer_proces_verbal(
    recolement_id: int, db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)
) -> Response:
    document = await recolement.proces_verbal(db, tenant_id, recolement_id)
    return _fichier(await run_in_threadpool(document.octets), f"pv_recolement_{recolement_id}.pdf", "application/pdf")
