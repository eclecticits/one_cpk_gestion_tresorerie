from __future__ import annotations

import logging
from collections import Counter
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select, func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_tenant_uuid, get_current_user, has_any_permission, has_permission
from app.db.session import get_db
from app.models.organisation import Organisation
from app.models.user import User
from .models import TableauImport, TableauActualisation, TableauActualisationInput, TableauActualisationRow, TableauCaDeclaration, TableauInsuranceDeclaration
from .repository import dernier_exercice, get_analyse_for_import, get_import, get_stats, list_anomalies, list_dossiers, list_imports, list_reports
from .assistant import run_tableau_assistant
from .audit import record_tableau_audit
from .models import TableauAuditLog
from .schemas import (
    TableauAnomalieOut,
    TableauAnalyseOut,
    TableauAssistantIn,
    TableauAssistantOut,
    TableauAuditLogOut,
    TableauBaseAnalyseItem,
    TableauBaseAnalyseResult,
    TableauBaseOut,
    TableauComparisonOut,
    TableauComparisonRequest,
    TableauDecisionCreate,
    TableauDeliberationOut,
    TableauDecisionOut,
    TableauDossierCorrection,
    TableauDossierOut,
    TableauImportOut,
    TableauImportResult,
    TableauPVCreate,
    TableauReglagesIn,
    TableauReportCreate,
    TableauReportOut,
    TableauRetourIn,
    TableauSortieOut,
    TableauStatutActifOut,
    TableauStatsOut,
    TableauActualisationListOut, TableauActualisationOut, TableauActualisationRowsOut,
    TableauActualisationRowOut, TableauActualisationStatsOut, TableauActualisationDetailOut,
)
from .service import (
    analyse_du_perimetre,
    create_decision,
    create_pv,
    create_report,
    corriger_dossier,
    export_import_annote,
    export_rapport_complet,
    export_tableau,
    get_base_tableau,
    get_stats_tableau,
    apercu_bilan_forco,
    import_source_snapshot,
    get_reglages,
    import_excel,
    run_analyse,
    run_analyse_base,
    run_comparison,
    set_reglages,
)
from .actualisation_service import get_current_tableau_actualisation
from .import_lignes import lignes_import
from .sorties import annuler_sortie, declarer_sortie, enregistrer_retour, sortie_payload
from . import corrections as corrections_service
from . import deliberations as deliberations_service
from . import statuts_actifs as statuts_actifs_service
from . import releves as releves_service
from . import signature as signature_service
from . import transferts as transferts_service

logger = logging.getLogger(__name__)

# Valeurs des filtres de la Base : les mêmes pour la page et pour l'envoi
# groupé à « tous les membres du filtre ».
FiltrePersonne = Literal["morale", "physique"]
FiltreSexe = Literal["M", "F"]
FiltreAnciennete = Literal["Ancien", "Nouveau"]
FiltreGerant = Literal["en_regle", "non_en_regle", "a_deliberer", "introuvable"]
FiltreSituation = Literal["en_exercice", "sortis", "tous", "DECEDE", "DEMISSIONNAIRE", "RADIE", "OMIS", "CESSE", "TRANSFERE"]
#: Statut « Actif » d'un membre inscrit : « inconnu » garde ceux dont le statut n'est pas renseigné.
FiltreActif = bool | Literal["inconnu", "retour", "sans_retour"]
_ACTIF_PARAMETRE = {
    "true": True, "false": False, "inconnu": "inconnu", "retour": "retour", "sans_retour": "sans_retour",
}
FiltreConclusion = Literal["INSCRIT", "NON INSCRIT", "À DÉLIBÉRER", "SANS"]
FiltreCotisation = Literal["payee", "partielle", "non_payee", "inconnue"]
FiltreOuiNon = Literal["oui", "non", "inconnu"]
FiltreFormation = Literal["atteint", "insuffisant", "non_requis", "inconnu"]
CanalReleve = Literal["email", "whatsapp"]

router = APIRouter(prefix="/tableau", tags=["Tableau"])

# Le Tableau ne s'ouvre plus sur le droit de consulter le Secrétariat : c'est un
# module à part, avec son propre droit de lecture.
VIEW_PERMS = ["tableau.view"]


@router.get("/stats", response_model=TableauStatsOut, dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def tableau_stats(
    personne: Literal["toutes", "physique", "morale"] = Query(default="physique"),
    actif: Literal["tous", "oui_retour", "oui", "retour", "non", "inconnu"] = Query(
        default="oui_retour",
        description="Mêmes choix que la Base et le rapport : oui_retour (en exercice et de retour), "
        "oui (en exercice, sans les retours), retour, non (inactifs non revenus), inconnu.",
    ),
    exercice: str | None = Query(
        default=None, max_length=20, description="Par défaut, le dernier exercice qui ait des membres",
    ),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict:
    return await get_stats_tableau(db, tenant_id, personne=personne, actif=actif, exercice=exercice)


@router.get("/imports", response_model=list[TableauImportOut], dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def list_tableau_imports(
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list:
    return await list_imports(db, tenant_id)


@router.post(
    "/imports",
    response_model=TableauImportResult,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(has_permission("tableau.import"))],
)
async def upload_excel(
    exercice: str = Form(...),
    date_situation: date = Form(...),
    source_type: str = Form(default="tableau"),
    bilan_mode: int | None = Form(default=None, description="BilanForco : 1 (HD, HV) ou 2 (HD, HV, HR)"),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> TableauImportResult:
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Fichier Excel (.xlsx ou .xls) requis.")
    content = await file.read()
    if source_type == "tableau":
        outcome = await import_excel(db, user, tenant_id, file.filename, content, exercice, date_situation=date_situation)
    else:
        outcome = await import_source_snapshot(
            db, user, tenant_id, file.filename, content, source_type, exercice, date_situation, bilan_mode=bilan_mode,
        )
    n = outcome.imported
    avert = f" ({len(outcome.errors)} avertissement(s))" if outcome.errors else ""
    return TableauImportResult(
        success=True,
        import_id=outcome.imp.id,
        exercice=outcome.imp.exercice,
        date_situation=outcome.imp.date_situation,
        source_type=outcome.imp.source_type,
        bilan_mode=outcome.imp.bilan_mode,
        file_name=outcome.imp.file_name,
        status="duplicate" if outcome.duplicate_detected else outcome.imp.status,
        duplicate_detected=outcome.duplicate_detected,
        file_sha256=outcome.imp.file_sha256,
        imported=outcome.imported,
        updated=outcome.updated,
        skipped=outcome.skipped,
        total_lignes=outcome.total,
        accepted_rows=outcome.imp.accepted_rows,
        rejected_rows=outcome.imp.rejected_rows,
        error_count=outcome.imp.error_count,
        reprises=outcome.reprises,
        decisions_reportees=outcome.decisions_reportees,
        nouveaux_membres=outcome.nouveaux_membres,
        errors=[{"ligne": None, "champ": "headers", "message": texte} for texte in outcome.avertissements] + outcome.errors,
        message=("Réimport identique détecté : aucun nouveau snapshot créé."
                  if outcome.duplicate_detected else f"{n} ligne(s) traitée(s){avert}."),
    )


@router.post(
    "/imports/bilan-forco/apercu",
    summary="Aperçu d'un import BilanForco : mode, contrôles et effet sur les verdicts, sans rien enregistrer",
    dependencies=[Depends(has_permission("tableau.import"))],
)
async def apercu_import_bilan(
    exercice: str = Form(...),
    date_situation: date = Form(...),
    bilan_mode: int | None = Form(default=None),
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await apercu_bilan_forco(
        db, user, tenant_id, file.filename or "bilan.xlsx", await file.read(), exercice, date_situation, bilan_mode,
    )


@router.get(
    "/imports/{import_id}/fichier-annote",
    summary="Fichier importé, lignes à compléter en rouge",
    dependencies=[Depends(has_any_permission(["tableau.import", "tableau.export"]))],
)
async def download_import_annote(
    import_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> StreamingResponse:
    content, fname = await export_import_annote(db, tenant_id, import_id)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get(
    "/imports/{import_id}/lignes",
    summary="Lignes d'un import, avec les colonnes du fichier Excel dans leur ordre",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def lire_lignes_import(
    import_id: int,
    feuille: str | None = Query(default=None, max_length=120),
    q: str | None = Query(default=None, max_length=120),
    signalees: bool = Query(default=False, description="Seulement les lignes signalées à l'import"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await lignes_import(
        db, tenant_id, import_id, feuille=feuille, recherche=q, signalees=signalees, limit=limit, offset=offset,
    )


async def _est_conseil_national(db: AsyncSession, user: User) -> bool:
    """Le Conseil National (et le super-admin) peut consolider tous les conseils."""
    if (user.role or "").lower() == "super_admin":
        return True
    if (user.role or "").lower() == "admin" and user.organisation_id:
        res = await db.execute(select(Organisation.slug).where(Organisation.id == user.organisation_id))
        return (res.scalar_one_or_none() or "").lower() == "cn"
    return False


@router.get(
    "/base",
    response_model=TableauBaseOut,
    summary="Base consolidée du Tableau pour un exercice",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def get_base(
    exercice: str | None = Query(default=None, description="Par défaut, l'exercice du dernier import"),
    anomalie_only: bool = Query(default=False),
    national: bool = Query(default=False, description="Consolider tous les conseils — réservé au Conseil National"),
    q: str | None = Query(default=None, max_length=120),
    categorie: str | None = Query(default=None, max_length=50),
    organisation_id: int | None = Query(default=None, ge=1),
    personne: FiltrePersonne | None = Query(default=None),
    province: str | None = Query(default=None, max_length=100),
    sexe: FiltreSexe | None = Query(default=None),
    anciennete: FiltreAnciennete | None = Query(default=None),
    actif: Literal["true", "false", "inconnu", "retour", "sans_retour"] | None = Query(
        default=None,
        description="Statut « Actif » : true (membres de retour compris), false, inconnu (non renseigné), "
        "retour (de retour au Tableau cette année), ou sans_retour (en exercice, sans les membres de retour)",
    ),
    situation: FiltreSituation = Query(
        default="en_exercice", description="Par défaut, les membres sortis du Tableau sont écartés",
    ),
    # Filtres sur ce que calculent les règles de délibération.
    conclusion: FiltreConclusion | None = Query(default=None),
    cotisation: FiltreCotisation | None = Query(default=None),
    assurance: FiltreOuiNon | None = Query(default=None),
    chiffre_affaires: FiltreOuiNon | None = Query(default=None),
    formation: FiltreFormation | None = Query(default=None),
    deliberation: Literal["oui", "non"] | None = Query(default=None, description="Membres délibérés par la commission"),
    gerant: FiltreGerant | None = Query(default=None, description="Situation de l'associé gérant de la société"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> TableauBaseOut:
    """Situation qui fait foi pour chaque membre, tous imports de l'exercice confondus.

    Chaque conseil tient sa propre base ; seul le Conseil National peut demander
    la consolidation de l'ensemble.
    """
    organisation_ids = [tenant_id]
    if national:
        if not await _est_conseil_national(db, user):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Consolidation nationale réservée au Conseil National.",
            )
        res = await db.execute(select(TableauImport.organisation_id).distinct())
        organisation_ids = sorted({o for o in res.scalars().all() if o is not None}) or [tenant_id]

    base = await get_base_tableau(
        db,
        organisation_ids,
        exercice=exercice,
        anomalie_only=anomalie_only,
        national=national,
        recherche=q,
        categorie=categorie,
        organisation_id=organisation_id,
        personne=personne,
        province=province,
        sexe=sexe,
        anciennete=anciennete,
        actif=_ACTIF_PARAMETRE.get(actif) if actif else None,
        avec_effectifs=True,
        conclusion=conclusion,
        cotisation=cotisation,
        assurance=assurance,
        chiffre_affaires=chiffre_affaires,
        formation=formation,
        situation=situation,
        deliberation=deliberation,
        gerant=gerant,
        limit=limit,
        offset=offset,
    )
    return TableauBaseOut(**base)


@router.get("/dossiers", response_model=list[TableauDossierOut], dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def list_tableau_dossiers(
    import_id: int | None = Query(default=None),
    exercice: str | None = Query(default=None),
    anomalie_only: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list:
    return await list_dossiers(db, tenant_id, import_id=import_id, exercice=exercice, anomalie_only=anomalie_only)


@router.get(
    "/analyses",
    response_model=TableauAnalyseOut | None,
    summary="Analyse enregistrée pour un import et un périmètre",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def get_tableau_analyse(
    import_id: int = Query(...),
    scope: Literal["import", "base"] = Query(default="import"),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    """Renvoie l'analyse et son état — « completed » ou « stale » — ou null.

    Sans cette lecture, l'obsolescence d'une analyse ne se découvrait qu'au
    moment d'exporter, sous la forme d'un refus. La base se retrouve depuis
    n'importe quel import de l'exercice, comme au rapport complet.
    """
    imp = await get_import(db, tenant_id, import_id)
    if imp is None:
        return None
    return await analyse_du_perimetre(db, tenant_id, imp, scope)


@router.post(
    "/analyse",
    response_model=TableauAnalyseOut,
    dependencies=[Depends(has_permission("tableau.analyze"))],
)
async def analyse_import(
    import_id: int = Query(...),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    return await run_analyse(db, user, tenant_id, import_id)


@router.post(
    "/analyses/base",
    response_model=TableauBaseAnalyseResult,
    summary="Analyser la base consolidée de l'exercice",
    dependencies=[Depends(has_permission("tableau.analyze"))],
)
async def analyse_base(
    exercice: str | None = Query(default=None, description="Par défaut, l'exercice du dernier import"),
    national: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> TableauBaseAnalyseResult:
    """Délibère sur la situation qui fait foi pour chaque membre, et non sur un fichier isolé."""
    organisation_ids = [tenant_id]
    if national:
        if not await _est_conseil_national(db, user):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Analyse nationale réservée au Conseil National.")
        organisation_ids = sorted(set((await db.execute(select(TableauImport.organisation_id).distinct())).scalars().all()))
    exercice = exercice or await dernier_exercice(db, organisation_ids)
    if not exercice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Aucun import Tableau.")

    noms = dict((await db.execute(
        select(Organisation.id, Organisation.nom).where(Organisation.id.in_(organisation_ids))
    )).all())

    # Les analyses sont figées dès qu'elles sont faites : le rollback d'un conseil
    # en échec expire les objets de la session, et lire un objet expiré pour
    # bâtir la réponse relancerait une requête au milieu de la sérialisation.
    analyses: list[TableauAnalyseOut] = []
    resultats: list[TableauBaseAnalyseItem] = []
    for org_id in organisation_ids:
        existe = await db.execute(
            select(TableauImport.id).where(
                TableauImport.organisation_id == org_id,
                TableauImport.exercice == exercice,
            ).limit(1)
        )
        if existe.scalar_one_or_none() is None:
            continue
        if not national:
            # Un seul conseil : l'échec doit remonter tel quel à l'appelant.
            analyse = await run_analyse_base(db, user, org_id, exercice=exercice)
        else:
            # Chaque conseil est validé séparément. Sans cela, un conseil en
            # échec laissait les précédents déjà enregistrés et ne disait pas
            # lesquels : le résultat annonce désormais le sort de chacun.
            try:
                analyse = await run_analyse_base(db, user, org_id, exercice=exercice)
            except HTTPException as exc:
                await db.rollback()
                resultats.append(TableauBaseAnalyseItem(
                    organisation_id=org_id,
                    organisation_nom=noms.get(org_id),
                    status="erreur",
                    detail=str(exc.detail),
                ))
                continue
            except Exception:
                await db.rollback()
                logger.exception("Analyse de base en échec pour l'organisation %s", org_id)
                resultats.append(TableauBaseAnalyseItem(
                    organisation_id=org_id,
                    organisation_nom=noms.get(org_id),
                    status="erreur",
                    detail="Erreur interne pendant l'analyse de ce conseil.",
                ))
                continue
        figee = TableauAnalyseOut.model_validate(analyse)
        analyses.append(figee)
        resultats.append(TableauBaseAnalyseItem(
            organisation_id=org_id,
            organisation_nom=noms.get(org_id),
            status="ok",
            analyse=figee,
        ))
    return TableauBaseAnalyseResult(
        exercice=exercice,
        national=national,
        analyses_count=len(analyses),
        erreurs_count=sum(1 for item in resultats if item.status == "erreur"),
        total_dossiers=sum(a.total_dossiers for a in analyses),
        analyses=analyses,
        resultats=resultats,
    )


@router.get(
    "/reglages/{import_id}",
    summary="Règles de délibération en vigueur pour l'exercice de cet import",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def read_reglages(
    import_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict:
    return await get_reglages(db, tenant_id, import_id)


@router.put(
    "/reglages/{import_id}",
    dependencies=[Depends(has_permission("tableau.settings"))],
)
async def update_reglages(
    import_id: int,
    payload: TableauReglagesIn,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict:
    """Met à jour les réglages de délibération (seuils, action âge...) d'un import."""
    return await set_reglages(db, tenant_id, import_id, payload.model_dump(exclude_none=True))


class TableauSignatureIn(BaseModel):
    # Vides : repris de la composition de la Commission Tableau.
    signataire_nom: str | None = Field(default=None, max_length=200)
    signataire_qualite: str | None = Field(default=None, max_length=120)


async def _nom_organisation(db: AsyncSession, tenant_id: int) -> str:
    from app.services.journaux_annexes import _identite

    return (await _identite(db, tenant_id, "")).nom


@router.get(
    "/signature",
    summary="Signature du président de la Commission et sceau de l'institution",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def read_signature(
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict:
    return await signature_service.etat_signature(db, tenant_id, await _nom_organisation(db, tenant_id))


@router.put("/signature", dependencies=[Depends(has_permission("tableau.settings"))])
async def update_signature(
    payload: TableauSignatureIn,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> dict:
    await signature_service.enregistrer_signature(
        db, tenant_id, current_user.id, nom=payload.signataire_nom, qualite=payload.signataire_qualite,
    )
    await record_tableau_audit(
        db, organisation_id=tenant_id, user_id=current_user.id, action="tableau.signature.update", target_type="signature",
        metadata_json={"signataire_nom": payload.signataire_nom, "signataire_qualite": payload.signataire_qualite},
    )
    await db.commit()
    return await signature_service.etat_signature(db, tenant_id, await _nom_organisation(db, tenant_id))


class PlacementImageIn(BaseModel):
    # Centre de l'image dans la zone de signature et largeur, en mm ; ramenés dans la zone au serveur.
    x: float
    y: float
    largeur: float


class TableauDispositionIn(BaseModel):
    signature: PlacementImageIn
    sceau: PlacementImageIn
    sceau_dessus: bool = True


@router.put("/signature/disposition", dependencies=[Depends(has_permission("tableau.settings"))])
async def update_signature_disposition(
    payload: TableauDispositionIn | None = None,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Où poser la signature et le sceau, et à quelle taille ; sans corps : la disposition par défaut."""
    await signature_service.enregistrer_disposition(
        db, tenant_id, current_user.id, payload.model_dump() if payload is not None else None,
    )
    await record_tableau_audit(
        db, organisation_id=tenant_id, user_id=current_user.id, action="tableau.signature.disposition", target_type="signature",
        metadata_json=payload.model_dump() if payload is not None else {"defaut": True},
    )
    await db.commit()
    return await signature_service.etat_signature(db, tenant_id, await _nom_organisation(db, tenant_id))


@router.get("/signature/image/{genre}", dependencies=[Depends(has_permission("tableau.settings"))])
async def read_signature_image(
    genre: Literal["signature", "sceau"],
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    """L'image en vigueur (le sceau : celui du Tableau, sinon celui des Paramètres)."""
    signature = await signature_service.signature_commission(db, tenant_id, "")
    contenu = signature.image if genre == "signature" else signature.sceau
    if not contenu:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Aucune image.")
    return Response(content=contenu, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/signature/image/{genre}", dependencies=[Depends(has_permission("tableau.settings"))])
async def upload_signature_image(
    genre: Literal["signature", "sceau"],
    file: UploadFile = File(...),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> dict:
    contenu = signature_service.preparer_image(await file.read(signature_service.TAILLE_MAX_ENVOI + 1), genre)
    await signature_service.enregistrer_image(db, tenant_id, current_user.id, genre, contenu)
    await record_tableau_audit(
        db, organisation_id=tenant_id, user_id=current_user.id, action=f"tableau.{genre}.upload", target_type="signature",
    )
    await db.commit()
    return await signature_service.etat_signature(db, tenant_id, await _nom_organisation(db, tenant_id))


@router.delete("/signature/image/{genre}", dependencies=[Depends(has_permission("tableau.settings"))])
async def delete_signature_image(
    genre: Literal["signature", "sceau"],
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> dict:
    await signature_service.enregistrer_image(db, tenant_id, current_user.id, genre, None)
    await record_tableau_audit(
        db, organisation_id=tenant_id, user_id=current_user.id, action=f"tableau.{genre}.delete", target_type="signature",
    )
    await db.commit()
    return await signature_service.etat_signature(db, tenant_id, await _nom_organisation(db, tenant_id))


@router.get(
    "/export/{import_id}",
    dependencies=[Depends(has_permission("tableau.export"))],
)
async def export_tableau_xlsx(
    import_id: int,
    scope: Literal["import", "base"] = Query(default="import"),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> StreamingResponse:
    """Génère et télécharge le tableau provincial (.xlsx) avec les conclusions."""
    content, fname = await export_tableau(db, tenant_id, import_id, scope=scope)
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get(
    "/rapport-complet/{import_id}",
    dependencies=[Depends(has_permission("tableau.export"))],
)
async def export_rapport_complet_tableau(
    import_id: int,
    format: Literal["pdf", "xlsx"] = Query(default="pdf"),
    scope: Literal["import", "base"] = Query(default="import"),
    categorie: Literal["EC Cabinet", "EC Indépendant", "Société", "EC Salarié"] | None = Query(
        default=None, description="Limite le rapport à une catégorie ; absent : toutes.",
    ),
    formation: Literal["heures", "oui_non"] = Query(
        default="heures", description="Colonne « Heures (Σ) » : total chiffré (heures) ou OUI/NON (oui_non).",
    ),
    personne: Literal["toutes", "physique", "morale"] = Query(default="toutes"),
    actif: Literal["tous", "oui_retour", "oui", "retour", "non", "inconnu"] = Query(
        default="tous",
        description="oui_retour : en exercice et de retour cette année ; retour : de retour seulement ; "
        "non : inactifs non revenus.",
    ),
    definitif: bool = Query(
        default=False, description="Rapport définitif, signé ; absent : projet (filigrane, sans signature).",
    ),
    details_forco: bool = Query(
        default=False, description="Excel : ajoute les heures du bilan Forco, année par année.",
    ),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> StreamingResponse:
    """Télécharge le rapport complet : le tableau de bord, puis la liste des membres."""
    content, fname = await export_rapport_complet(
        db, tenant_id, import_id, format_sortie=format, scope=scope, categorie=categorie, formation=formation, personne=personne, actif=actif,
        definitif=definitif, details_forco=details_forco,
    )
    media_type = (
        "application/pdf" if format == "pdf"
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return StreamingResponse(
        iter([content]),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/anomalies", response_model=list[TableauAnomalieOut], dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def list_tableau_anomalies(
    import_id: int | None = Query(default=None),
    gravite: str | None = Query(default=None),
    scope: Literal["import", "base"] = Query(default="import"),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list:
    analyse_id = None
    if import_id is not None:
        analyse = await get_analyse_for_import(db, tenant_id, import_id, scope=scope)
        if analyse is not None:
            analyse_id = analyse.id
        elif scope == "base":
            return []
    return await list_anomalies(
        db,
        tenant_id,
        import_id=import_id if scope == "import" else None,
        gravite=gravite,
        analyse_id=analyse_id,
        legacy_only=import_id is not None and analyse_id is None,
    )


@router.post(
    "/compare",
    response_model=TableauComparisonOut,
    dependencies=[Depends(has_permission("tableau.compare"))],
)
async def compare_tableau(
    payload: TableauComparisonRequest,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict:
    return await run_comparison(db, tenant_id, payload.exercice_a, payload.exercice_b)


@router.post(
    "/decisions",
    response_model=TableauDecisionOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(has_permission("tableau.decide"))],
)
async def create_tableau_decision(
    payload: TableauDecisionCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    return await create_decision(db, user, tenant_id, payload)


@router.patch(
    "/dossiers/{dossier_id}",
    response_model=TableauDossierOut,
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def corriger_tableau_dossier(
    dossier_id: int,
    payload: TableauDossierCorrection,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    return await corriger_dossier(db, user, tenant_id, dossier_id, payload)


@router.post(
    "/sorties",
    response_model=TableauSortieOut,
    summary="Déclarer (ou modifier) la sortie du Tableau d'un membre",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def declarer_sortie_membre(
    numero_ordre: str = Form(..., max_length=50),
    nom: str = Form(..., max_length=300),
    categorie: str | None = Form(default=None, max_length=50),
    situation: Literal["DECEDE", "DEMISSIONNAIRE", "RADIE", "OMIS", "CESSE"] = Form(...),
    date_effet: date = Form(...),
    lieu_deces: str | None = Form(default=None, max_length=200),
    motif_cessation: str | None = Form(default=None, max_length=20),
    societe_absorbante: str | None = Form(default=None, max_length=300),
    reference_decision: str | None = Form(default=None, max_length=200),
    observation: str | None = Form(default=None, max_length=2000),
    piece: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    tenant_uuid: str = Depends(get_current_tenant_uuid),
) -> object:
    sortie = await declarer_sortie(
        db, user, tenant_id, tenant_uuid,
        numero_ordre=numero_ordre, nom=nom, categorie=categorie, situation=situation, date_effet=date_effet,
        lieu_deces=lieu_deces, motif_cessation=motif_cessation, societe_absorbante=societe_absorbante,
        reference_decision=reference_decision, observation=observation, piece=piece,
    )
    return sortie_payload(sortie)


@router.put(
    "/sorties/{sortie_id}/retour",
    response_model=TableauSortieOut,
    summary="Retour au Tableau d'un membre omis, démissionnaire ou radié ; sans date, le retour est retiré",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def retour_sortie_membre(
    sortie_id: int,
    payload: TableauRetourIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    sortie = await enregistrer_retour(
        db, user, tenant_id, sortie_id,
        date_retour=payload.date_retour, reference_retour=payload.reference_retour,
    )
    return sortie_payload(sortie)


@router.delete(
    "/sorties/{sortie_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Annuler une sortie déclarée à tort : le membre est réintégré",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def annuler_sortie_membre(
    sortie_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    await annuler_sortie(db, user, tenant_id, sortie_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/deliberations",
    summary="Situation d'un membre à délibérer, historique de ses délibérations et motifs proposés",
    dependencies=[Depends(has_permission("tableau.decide"))],
)
async def deliberations_du_membre(
    numero_ordre: str = Query(..., min_length=1, max_length=50),
    exercice: str | None = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    membre = await deliberations_service.situation_du_membre(db, tenant_id, exercice, numero_ordre)
    return {
        **membre,
        "historique": await deliberations_service.historique(db, tenant_id, membre["exercice"], numero_ordre),
        "motifs_suggeres": deliberations_service.motifs_suggeres(membre["categorie"]),
    }


@router.post(
    "/deliberations",
    response_model=TableauDeliberationOut,
    summary="Délibérer un membre : le mettre en règle, ou l'en retirer, avec un motif",
    dependencies=[Depends(has_permission("tableau.decide"))],
)
async def deliberer_membre(
    numero_ordre: str = Form(..., max_length=50),
    conclusion: Literal["INSCRIT", "NON INSCRIT", "À DÉLIBÉRER"] = Form(...),
    motif: str = Form(..., max_length=2000),
    exercice: str | None = Form(default=None, max_length=20),
    criteres: list[str] = Form(default_factory=list),
    reference_seance: str | None = Form(default=None, max_length=200),
    observation: str | None = Form(default=None, max_length=2000),
    portee: Literal["justifiee", "derogation"] | None = Form(default=None),
    delai_regularisation: date | None = Form(default=None),
    piece: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    tenant_uuid: str = Depends(get_current_tenant_uuid),
) -> object:
    # Nom, catégorie et verdict automatique sont relus dans la Base, jamais pris du client.
    membre = await deliberations_service.situation_du_membre(db, tenant_id, exercice, numero_ordre)
    deliberation = await deliberations_service.deliberer(
        db, user, tenant_id, tenant_uuid,
        exercice=membre["exercice"], numero_ordre=membre["numero_ordre"], nom=membre["nom"],
        categorie=membre["categorie"], conclusion=conclusion,
        conclusion_automatique=membre["conclusion_automatique"], criteres=criteres, motif=motif,
        reference_seance=reference_seance, observation=observation, piece=piece,
        portee=portee, delai_regularisation=delai_regularisation,
    )
    return deliberations_service.deliberation_payload(deliberation, membre["conclusion_automatique"])


class TableauRevocationIn(BaseModel):
    motif: str = Field(..., min_length=1, max_length=2000)


@router.post(
    "/deliberations/{deliberation_id}/revocation",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Révoquer une délibération, avec un motif : le calcul automatique reprend la main",
    dependencies=[Depends(has_permission("tableau.decide"))],
)
async def revoquer_deliberation(
    deliberation_id: int,
    payload: TableauRevocationIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    await deliberations_service.revoquer(db, user, tenant_id, deliberation_id, payload.motif)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/statuts-actifs",
    summary="Statut « Actif » d'un membre : ce qui est retenu, ce que dit le fichier, l'historique",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def statut_actif_du_membre(
    numero_ordre: str = Query(..., min_length=1, max_length=50),
    exercice: str | None = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    membre = await statuts_actifs_service.situation_du_membre(db, tenant_id, exercice, numero_ordre)
    return {
        **membre,
        "historique": await statuts_actifs_service.historique(db, tenant_id, numero_ordre),
        "motifs_suggeres": {
            etat: motifs[membre["personne"]] for etat, motifs in statuts_actifs_service.MOTIFS_SUGGERES.items()
        },
    }


@router.post(
    "/statuts-actifs",
    response_model=TableauStatutActifOut,
    summary="Déclarer un membre actif ou inactif : la déclaration prime sur le fichier",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def declarer_statut_actif(
    numero_ordre: str = Form(..., max_length=50),
    actif: bool = Form(...),
    date_effet: date = Form(...),
    motif: str = Form(..., max_length=2000),
    inactif_depuis: date | None = Form(default=None),
    exercice: str | None = Form(default=None, max_length=20),
    reference: str | None = Form(default=None, max_length=200),
    observation: str | None = Form(default=None, max_length=2000),
    piece: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
    tenant_uuid: str = Depends(get_current_tenant_uuid),
) -> object:
    # Nom, catégorie et statut du fichier sont relus dans la Base, jamais pris du client.
    membre = await statuts_actifs_service.situation_du_membre(db, tenant_id, exercice, numero_ordre)
    declaration = await statuts_actifs_service.declarer(
        db, user, tenant_id, tenant_uuid, membre=membre, actif=actif, date_effet=date_effet,
        motif=motif, inactif_depuis=inactif_depuis, reference=reference, observation=observation, piece=piece,
    )
    return statuts_actifs_service.statut_payload(declaration)


@router.post(
    "/statuts-actifs/{declaration_id}/annulation",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Annuler une déclaration de statut : le fichier fait de nouveau foi",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def annuler_statut_actif(
    declaration_id: int,
    payload: TableauRevocationIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    await statuts_actifs_service.annuler(db, user, tenant_id, declaration_id, payload.motif)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class TableauCorrectionMembreIn(BaseModel):
    numero_ordre: str = Field(..., min_length=1, max_length=50)
    exercice: str | None = Field(default=None, max_length=20)
    #: Champ → nouvelle valeur ; null ou vide efface le champ.
    changes: dict[str, str | None] = Field(default_factory=dict)
    motif: str = Field(..., min_length=3, max_length=2000)


@router.get(
    "/membres/corrections",
    summary="Informations d'un membre : ce qui est retenu, ce que disent ses fichiers, les corrections",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def corrections_du_membre(
    numero_ordre: str = Query(..., min_length=1, max_length=50),
    exercice: str | None = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    membre = await corrections_service.situation_du_membre(db, tenant_id, exercice, numero_ordre)
    return {**membre, "historique": await corrections_service.historique(db, tenant_id, numero_ordre)}


@router.post(
    "/membres/corrections",
    summary="Corriger les informations d'un membre (sauf le n° d'ordre) : vaut pour tous les exercices",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def corriger_membre(
    payload: TableauCorrectionMembreIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    # Valeurs retenues et valeurs des fichiers relues dans la Base, jamais prises du client.
    membre = await corrections_service.situation_du_membre(db, tenant_id, payload.exercice, payload.numero_ordre)
    return await corrections_service.corriger(db, user, tenant_id, membre=membre, changes=payload.changes, motif=payload.motif)


@router.post(
    "/membres/corrections/{correction_id}/annulation",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    summary="Annuler une correction : la valeur du fichier revient",
    dependencies=[Depends(has_permission("tableau.correct"))],
)
async def annuler_correction_membre(
    correction_id: int,
    payload: TableauRevocationIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    await corrections_service.annuler(db, user, tenant_id, correction_id, payload.motif)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class TableauReleveEnvoiIn(BaseModel):
    numero_ordre: str = Field(..., min_length=1, max_length=50)
    exercice: str | None = Field(default=None, max_length=20)
    canaux: list[CanalReleve] = Field(default_factory=lambda: ["email", "whatsapp"])
    renvoyer: bool = Field(default=False, description="Renvoyer même si la même situation est déjà partie.")
    # Passages repris à la main avant l'envoi ; absents, le texte calculé part tel quel.
    annonce: str | None = Field(default=None, max_length=releves_service.MAX_TEXTE_MODIFIE)
    consigne: str | None = Field(default=None, max_length=releves_service.MAX_TEXTE_MODIFIE)


@router.get(
    "/explication",
    summary="Pourquoi un membre est, ou n'est pas, en règle : critère par critère",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def explication_membre(
    numero_ordre: str = Query(..., min_length=1, max_length=50),
    exercice: str | None = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await releves_service.explication(db, tenant_id, exercice, numero_ordre)


@router.get(
    "/releves/apercu",
    summary="Relevé de situation d'un membre, tel qu'il partirait",
    dependencies=[Depends(has_permission("tableau.notify"))],
)
async def apercu_releve(
    numero_ordre: str = Query(..., min_length=1, max_length=50),
    exercice: str | None = Query(default=None, max_length=20),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await releves_service.apercu(db, tenant_id, exercice, numero_ordre)


@router.post(
    "/releves",
    summary="Envoyer au membre son relevé de situation (e-mail, WhatsApp)",
    dependencies=[Depends(has_permission("tableau.notify"))],
)
async def envoyer_releve(
    payload: TableauReleveEnvoiIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await releves_service.envoyer(
        db, user, tenant_id,
        exercice=payload.exercice, numero_ordre=payload.numero_ordre,
        canaux=payload.canaux, renvoyer=payload.renvoyer,
        annonce=payload.annonce, consigne=payload.consigne,
    )


class TableauReleveFiltres(BaseModel):
    """Les filtres de la Base, pour viser « tous les membres du filtre »."""

    q: str | None = Field(default=None, max_length=120)
    categorie: str | None = Field(default=None, max_length=50)
    personne: FiltrePersonne | None = None
    province: str | None = Field(default=None, max_length=100)
    sexe: FiltreSexe | None = None
    anciennete: FiltreAnciennete | None = None
    actif: FiltreActif | None = None
    situation: FiltreSituation = "en_exercice"
    conclusion: FiltreConclusion | None = None
    cotisation: FiltreCotisation | None = None
    assurance: FiltreOuiNon | None = None
    chiffre_affaires: FiltreOuiNon | None = None
    formation: FiltreFormation | None = None
    deliberation: Literal["oui", "non"] | None = None
    gerant: FiltreGerant | None = None
    anomalie_only: bool = False

    def en_criteres(self) -> dict[str, Any]:
        donnees = self.model_dump(exclude={"q"})
        donnees["recherche"] = self.q
        return donnees


class TableauSelectionMembresIn(BaseModel):
    """Des n° d'ordre choisis un à un, ou tous les membres d'un filtre de la Base."""

    exercice: str | None = Field(default=None, max_length=20)
    numeros: list[str] | None = Field(default=None, max_length=releves_service.MAX_LOT)
    filtres: TableauReleveFiltres | None = None

    def selection(self) -> dict[str, Any]:
        if self.numeros is None and self.filtres is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Sélectionnez des membres, ou un filtre.")
        return {
            "numeros": self.numeros,
            "filtres": None if self.numeros is not None else self.filtres.en_criteres(),
        }


class TableauReleveSelectionIn(TableauSelectionMembresIn):
    canaux: list[CanalReleve] = Field(default_factory=lambda: ["email", "whatsapp"])
    renvoyer: bool = False


class TableauDeliberationLotIn(TableauSelectionMembresIn):
    conclusion: Literal["INSCRIT", "NON INSCRIT", "À DÉLIBÉRER"]
    motif: str = Field(..., min_length=1, max_length=2000)
    criteres: list[str] = Field(default_factory=list)
    reference_seance: str | None = Field(default=None, max_length=200)
    observation: str | None = Field(default=None, max_length=2000)
    portee: Literal["justifiee", "derogation"] | None = None
    delai_regularisation: date | None = None


@router.post(
    "/deliberations/lot",
    summary="Délibération groupée : même décision, même motif pour toute une sélection",
    dependencies=[Depends(has_permission("tableau.decide"))],
)
async def deliberer_selection(
    payload: TableauDeliberationLotIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await deliberations_service.deliberer_lot(
        db, user, tenant_id,
        exercice=payload.exercice, conclusion=payload.conclusion, criteres=payload.criteres, motif=payload.motif,
        reference_seance=payload.reference_seance, observation=payload.observation,
        portee=payload.portee, delai_regularisation=payload.delai_regularisation, **payload.selection(),
    )


@router.get(
    "/deliberations/motifs",
    summary="Motifs proposés pour une délibération, selon qu'elle vise des sociétés ou non",
    dependencies=[Depends(has_permission("tableau.decide"))],
)
async def motifs_de_deliberation(categorie: str | None = Query(default=None, max_length=50)) -> dict[str, list[str]]:
    return deliberations_service.motifs_suggeres(categorie)


@router.post(
    "/releves/selection",
    summary="Envoi groupé : qui recevra sa situation, qui est écarté et pourquoi",
    dependencies=[Depends(has_permission("tableau.notify"))],
)
async def preparer_releves(
    payload: TableauReleveSelectionIn,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await releves_service.preparer_selection(
        db, tenant_id, exercice=payload.exercice, canaux=payload.canaux, **payload.selection(),
    )


@router.post(
    "/releves/lots",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Lancer l'envoi groupé des relevés de situation (en arrière-plan)",
    dependencies=[Depends(has_permission("tableau.notify"))],
)
async def lancer_lot_releves(
    payload: TableauReleveSelectionIn,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    lot = await releves_service.creer_lot(
        db, user, tenant_id, exercice=payload.exercice, canaux=payload.canaux,
        renvoyer=payload.renvoyer, **payload.selection(),
    )
    background_tasks.add_task(releves_service.traiter_lot, lot.id, tenant_id)
    return releves_service.lot_payload(lot)


@router.get(
    "/releves/lots/{lot_id}",
    summary="Avancement d'un envoi groupé",
    dependencies=[Depends(has_permission("tableau.notify"))],
)
async def avancement_lot_releves(
    lot_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    lot = await releves_service.lire_lot(db, tenant_id, lot_id)
    return releves_service.lot_payload(lot, await releves_service.echecs_du_lot(db, lot))


@router.post(
    "/releves/lots/{lot_id}/reprendre",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Reprendre un envoi groupé interrompu, là où il s'est arrêté",
    dependencies=[Depends(has_permission("tableau.notify"))],
)
async def reprendre_lot_releves(
    lot_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    lot = await releves_service.reprendre_lot(db, tenant_id, lot_id)
    background_tasks.add_task(releves_service.traiter_lot, lot.id, tenant_id)
    return releves_service.lot_payload(lot)


@router.get(
    "/releves/derniers",
    summary="Dernier relevé envoyé à chaque membre de l'exercice",
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def derniers_releves(
    exercice: str = Query(..., min_length=1, max_length=20),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict[str, Any]:
    return await releves_service.derniers_envois(db, tenant_id, exercice)


@router.get("/reports", response_model=list[TableauReportOut], dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def list_tableau_reports(
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list:
    return await list_reports(db, tenant_id)


@router.get("/reports/{report_id}/pdf", dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def download_tableau_report_pdf(
    report_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    """Le PV ou le rapport d'analyse en PDF, à l'en-tête du conseil ; le texte enregistré fait foi."""
    from app.services.journaux_annexes import _identite

    from .models import TableauReport
    from .report_pdf import build_report_pdf, nom_fichier_rapport

    report = (await db.execute(
        select(TableauReport).where(TableauReport.id == report_id, TableauReport.organisation_id == tenant_id)
    )).scalar_one_or_none()
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rapport introuvable")
    identite = await _identite(db, tenant_id, "")
    contenu = build_report_pdf(report.titre, report.contenu or "", identite.nom, identite.contact, identite.logo)
    return Response(
        content=contenu,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{nom_fichier_rapport(report.titre, report.type_rapport, report.id)}"'},
    )


@router.post(
    "/reports",
    response_model=TableauReportOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(has_permission("tableau.generate_report"))],
)
async def generate_tableau_report(
    payload: TableauReportCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    return await create_report(db, user, tenant_id, payload)


@router.post(
    "/pv",
    response_model=TableauReportOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(has_permission("tableau.generate_pv"))],
)
async def generate_tableau_pv(
    payload: TableauPVCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> object:
    return await create_pv(db, user, tenant_id, payload)


@router.get(
    "/audit",
    response_model=list[TableauAuditLogOut],
    summary="Journal des actions du module",
    dependencies=[Depends(has_permission("tableau.view_audit_logs"))],
)
async def list_tableau_audit(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=80),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list:
    q = select(TableauAuditLog).where(TableauAuditLog.organisation_id == tenant_id)
    if action:
        q = q.where(TableauAuditLog.action == action)
    q = q.order_by(TableauAuditLog.created_at.desc(), TableauAuditLog.id.desc()).limit(limit).offset(offset)
    return list((await db.execute(q)).scalars().all())


@router.post(
    "/assistant/chat",
    response_model=TableauAssistantOut,
    summary="Assistant du Tableau — questions sur la base, les anomalies et les règles",
    dependencies=[Depends(has_permission("tableau.use_assistant"))],
)
async def tableau_assistant_chat(
    payload: TableauAssistantIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> TableauAssistantOut:
    resultat = await run_tableau_assistant(
        message=payload.message,
        db=db,
        user=user,
        organisation_id=tenant_id,
        conversation_history=payload.conversation_history,
    )
    await record_tableau_audit(
        db,
        organisation_id=tenant_id,
        user_id=user.id,
        action="tableau.assistant.chat",
        target_type="ai_chat",
        metadata_json={
            "outils": resultat.get("actions_taken", []),
            "longueur_question": len(payload.message),
        },
    )
    await db.commit()
    return TableauAssistantOut(**resultat)


# Consultation des révisions matérialisées (lecture seule).
def _actualisation_row_payload(row):
    diffs = list(row.differences_json or [])
    anomalies = list(row.anomalies_json or [])
    return {"id": row.id, "actualisation_id": row.actualisation_id, "identity_id": row.identity_id,
            "official_expert_id": row.official_expert_id, "numero_ordre": row.numero_ordre,
            "reference_status": row.reference_status, "proposal_status": row.proposal_status,
            "official_values": row.official_values or {}, "proposed_values": row.proposed_values or {},
            "field_provenance": row.field_provenance or {}, "differences": diffs,
            "difference_codes": [d.get("field") for d in diffs if isinstance(d, dict) and d.get("field")],
            "anomalies": anomalies, "anomaly_codes": [a.get("code") for a in anomalies if isinstance(a, dict) and a.get("code")]}


async def _get_actual(
    db: AsyncSession, tenant_id: int, actualisation_id: int
) -> TableauActualisation:
    """L'actualisation demandée, à condition qu'elle appartienne à l'organisation.

    Appelée en tête de chaque lecture : les lignes et les entrées d'une
    actualisation ne portent pas d'`organisation_id`, elles sont cadrées par leur
    parent. Sans ce contrôle, un identifiant suffirait à lire les données d'une
    autre organisation.
    """
    obj = (await db.execute(
        select(TableauActualisation).where(
            TableauActualisation.id == actualisation_id,
            TableauActualisation.organisation_id == tenant_id,
        )
    )).scalar_one_or_none()
    if obj is None:
        raise HTTPException(404, "Actualisation introuvable")
    return obj


def _actualisation_resume(
    a: TableauActualisation, *, imports_count: int, total_rows: int, is_current: bool
) -> dict:
    """Le résumé commun à la liste et au détail, pour qu'ils ne divergent pas."""
    return {
        "id": a.id,
        "date_situation": a.date_situation,
        "revision_number": a.revision_number,
        "actualized_at": a.actualized_at,
        "status": a.status,
        "reference_snapshot_id": a.reference_snapshot_id,
        "imports_count": imports_count,
        "total_rows": total_rows,
        "is_current": is_current,
    }


@router.get(
    "/actualisations",
    response_model=TableauActualisationListOut,
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def tableau_actualisations(
    date_situation: date | None = Query(None),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
):
    where = [TableauActualisation.organisation_id == tenant_id]
    if date_situation:
        where.append(TableauActualisation.date_situation == date_situation)

    actuals = list((await db.execute(
        select(TableauActualisation)
        .where(*where)
        .order_by(
            TableauActualisation.date_situation.desc(),
            TableauActualisation.revision_number.desc(),
        )
    )).scalars().all())

    items = []
    for a in actuals:
        imports_count = (await db.execute(
            select(func.count(TableauActualisationInput.id))
            .where(TableauActualisationInput.actualisation_id == a.id)
        )).scalar_one()
        total_rows = (await db.execute(
            select(func.count(TableauActualisationRow.id))
            .where(TableauActualisationRow.actualisation_id == a.id)
        )).scalar_one()
        courante = await get_current_tableau_actualisation(
            db, organisation_id=tenant_id, date_situation=a.date_situation
        )
        items.append(_actualisation_resume(
            a,
            imports_count=imports_count,
            total_rows=total_rows,
            is_current=bool(courante and courante.id == a.id),
        ))
    return {"items": items, "total": len(items)}


@router.get(
    "/actualisations/{actualisation_id}",
    response_model=TableauActualisationOut,
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def tableau_actualisation(
    actualisation_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
):
    a = await _get_actual(db, tenant_id, actualisation_id)
    imports_count = (await db.execute(
        select(func.count(TableauActualisationInput.id))
        .where(TableauActualisationInput.actualisation_id == a.id)
    )).scalar_one()
    total_rows = (await db.execute(
        select(func.count(TableauActualisationRow.id))
        .where(TableauActualisationRow.actualisation_id == a.id)
    )).scalar_one()
    courante = await get_current_tableau_actualisation(
        db, organisation_id=tenant_id, date_situation=a.date_situation
    )
    resume = _actualisation_resume(
        a,
        imports_count=imports_count,
        total_rows=total_rows,
        is_current=bool(courante and courante.id == a.id),
    )
    resume["ruleset_version"] = a.ruleset_version
    resume["knowledge_cutoff_at"] = (a.metadata_json or {}).get("knowledge_cutoff_at")
    resume["metadata_json"] = a.metadata_json
    return resume


@router.get(
    "/actualisations/{actualisation_id}/lignes",
    response_model=TableauActualisationRowsOut,
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def tableau_actualisation_lignes(
    actualisation_id: int,
    q: str | None = Query(None, max_length=120),
    proposal_status: str | None = None,
    reference_status: str | None = None,
    anomaly_only: bool = False,
    sort: Literal["numero_ordre", "proposal_status", "reference_status", "id"] = "numero_ordre",
    order: Literal["asc", "desc"] = "asc",
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
):
    await _get_actual(db, tenant_id, actualisation_id)

    where = [TableauActualisationRow.actualisation_id == actualisation_id]
    if q:
        nom = TableauActualisationRow.proposed_values.op("->>")("nom_denomination")
        where.append(or_(
            TableauActualisationRow.numero_ordre.ilike(f"%{q}%"),
            nom.ilike(f"%{q}%"),
        ))
    if proposal_status:
        where.append(TableauActualisationRow.proposal_status == proposal_status)
    if reference_status:
        where.append(TableauActualisationRow.reference_status == reference_status)
    if anomaly_only:
        where.append(func.jsonb_array_length(TableauActualisationRow.anomalies_json) > 0)

    colonnes = {
        "numero_ordre": TableauActualisationRow.numero_ordre,
        "proposal_status": TableauActualisationRow.proposal_status,
        "reference_status": TableauActualisationRow.reference_status,
        "id": TableauActualisationRow.id,
    }
    tri = colonnes[sort].desc() if order == "desc" else colonnes[sort]

    total = (await db.execute(
        select(func.count(TableauActualisationRow.id)).where(*where)
    )).scalar_one()
    rows = list((await db.execute(
        select(TableauActualisationRow)
        .where(*where)
        .order_by(tri)
        .offset(offset)
        .limit(limit)
    )).scalars().all())

    return {
        "items": [_actualisation_row_payload(r) for r in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get(
    "/actualisations/{actualisation_id}/lignes/{ligne_id}",
    response_model=TableauActualisationDetailOut,
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def tableau_actualisation_ligne(
    actualisation_id: int,
    ligne_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
):
    await _get_actual(db, tenant_id, actualisation_id)

    row = (await db.execute(
        select(TableauActualisationRow).where(
            TableauActualisationRow.id == ligne_id,
            TableauActualisationRow.actualisation_id == actualisation_id,
        )
    )).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Ligne introuvable")

    out = _actualisation_row_payload(row)

    imports = (await db.execute(
        select(TableauActualisationInput)
        .where(TableauActualisationInput.actualisation_id == actualisation_id)
    )).scalars().all()
    out["source_imports"] = [
        {
            "id": i.id,
            "import_id": i.import_id,
            "source_type": i.source_type,
            "date_situation": i.date_situation,
            "file_name": i.file_name,
            "file_sha256": i.file_sha256,
        }
        for i in imports
    ]

    # Déclarations rattachées à l'identité de la ligne. Côté déclarations, la
    # colonne s'appelle `member_identity_id` : `identity_id` n'existe pas sur
    # ces modèles et faisait tomber la route en 500. Cadrage par organisation
    # en plus : les identités sont propres à un tenant, mais la requête ne
    # doit pas compter dessus.
    ca = (await db.execute(
        select(TableauCaDeclaration).where(
            TableauCaDeclaration.organisation_id == tenant_id,
            TableauCaDeclaration.member_identity_id == row.identity_id,
        )
    )).scalars().all()
    out["ca_declarations"] = [
        {
            "id": x.id,
            "date_situation": x.date_situation,
            "annee": x.annee,
            "ca_facture": x.ca_facture,
            "ca_collecte": x.ca_collecte,
        }
        for x in ca
    ]

    assurances = (await db.execute(
        select(TableauInsuranceDeclaration)
        .where(
            TableauInsuranceDeclaration.organisation_id == tenant_id,
            TableauInsuranceDeclaration.member_identity_id == row.identity_id,
        )
    )).scalars().all()
    out["insurance_declarations"] = [
        {
            "id": x.id,
            "date_situation": x.date_situation,
            "declare": x.declare_normalise,
            "date_declaration": x.date_declaration,
            "souscrit": x.souscrit_normalise,
            "date_souscription": x.date_souscription,
            "assureur": x.assureur_normalise,
        }
        for x in assurances
    ]
    return out


@router.get(
    "/actualisations/{actualisation_id}/stats",
    response_model=TableauActualisationStatsOut,
    dependencies=[Depends(has_any_permission(VIEW_PERMS))],
)
async def tableau_actualisation_stats(
    actualisation_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
):
    await _get_actual(db, tenant_id, actualisation_id)
    rows = list((await db.execute(
        select(TableauActualisationRow)
        .where(TableauActualisationRow.actualisation_id == actualisation_id)
    )).scalars().all())
    return {
        "total": len(rows),
        "proposal_status": dict(Counter(r.proposal_status for r in rows)),
        "anomaly_rows": sum(bool(r.anomalies_json) for r in rows),
        "reference_status": dict(Counter(r.reference_status for r in rows)),
    }


# ── Transferts de membres entre conseils ─────────────────────────────────────


class TransfertDecisionIn(BaseModel):
    accord: bool
    motif: str | None = Field(default=None, max_length=2000)


class TransfertAnnulationIn(BaseModel):
    motif: str = Field(min_length=1, max_length=2000)


@router.get("/transferts", dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def list_transferts(
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> list[dict]:
    """Les transferts qui concernent ce conseil (tous, pour le Conseil National)."""
    return await transferts_service.lister(db, current_user, tenant_id)


@router.get("/transferts/conseils", dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def list_conseils_transfert(
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list[dict]:
    return await transferts_service.conseils_disponibles(db, tenant_id)


@router.get("/transferts/membre", dependencies=[Depends(has_permission("tableau.correct"))])
async def rechercher_membre_transfert(
    numero: str = Query(..., min_length=1, max_length=50),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> dict | None:
    """Le membre par son N° d'ordre exact (Tableau du conseil, puis registre national)."""
    return await transferts_service.rechercher_membre(db, tenant_id, numero)


@router.post("/transferts", status_code=status.HTTP_201_CREATED, dependencies=[Depends(has_permission("tableau.correct"))])
async def create_transfert(
    numero_ordre: str = Form(...),
    nom: str = Form(...),
    sens: Literal["depart", "arrivee"] = Form(...),
    date_effet: date = Form(...),
    categorie: str | None = Form(default=None),
    autre_conseil_id: int | None = Form(default=None),
    autre_conseil_libelle: str | None = Form(default=None),
    reference: str | None = Form(default=None),
    observation: str | None = Form(default=None),
    valider_seul: bool = Form(default=False),
    piece: UploadFile | None = File(default=None),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    tenant_uuid: str = Depends(get_current_tenant_uuid),
    current_user: User = Depends(get_current_user),
) -> dict:
    transfert = await transferts_service.creer(
        db, current_user, tenant_id, str(tenant_uuid),
        numero_ordre=numero_ordre, nom=nom, categorie=categorie, sens=sens,
        autre_conseil_id=autre_conseil_id, autre_conseil_libelle=autre_conseil_libelle,
        date_effet=date_effet, reference=reference, observation=observation,
        valider_seul=valider_seul, piece=piece,
    )
    return transferts_service.transfert_payload(transfert, tenant_id)


@router.post("/transferts/{transfert_id}/decision", dependencies=[Depends(has_permission("tableau.correct"))])
async def decide_transfert(
    transfert_id: int,
    payload: TransfertDecisionIn,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> dict:
    """Accepter (pour le conseil d'origine : accorder le quitus) ou refuser, motif à l'appui."""
    transfert = await transferts_service.decider(db, current_user, tenant_id, transfert_id, accord=payload.accord, motif=payload.motif)
    return transferts_service.transfert_payload(transfert, tenant_id)


@router.post("/transferts/{transfert_id}/annulation", dependencies=[Depends(has_permission("tableau.correct"))])
async def cancel_transfert(
    transfert_id: int,
    payload: TransfertAnnulationIn,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> dict:
    transfert = await transferts_service.annuler(db, current_user, tenant_id, transfert_id, motif=payload.motif)
    return transferts_service.transfert_payload(transfert, tenant_id)


@router.get("/transferts/{transfert_id}/piece", dependencies=[Depends(has_any_permission(VIEW_PERMS))])
async def piece_transfert(
    transfert_id: int,
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
    current_user: User = Depends(get_current_user),
) -> FileResponse:
    """La pièce jointe, lisible des deux conseils concernés (elle est rangée chez celui qui l'a envoyée)."""
    chemin, nom = await transferts_service.chemin_piece(db, current_user, tenant_id, transfert_id)
    return FileResponse(chemin, filename=nom)
