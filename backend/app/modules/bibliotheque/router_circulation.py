"""Lecteurs, prêts, retours, réservations, visites, règles et fermetures."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_tenant_id, get_current_user, has_permission
from app.db.session import get_db
from app.models.user import User

from .audit import journaliser
from .erreurs import introuvable
from .models import BiblioFermeture, BiblioReservation
from .presentation_circulation import (
    candidat_out, lecteur_out, pret_out, reservation_out, situation_out, visite_out,
)
from .schemas_circulation import (
    BonOut, ConsultationIn, ConsultationOut, EvaluationIn, EvaluationOut, FermetureIn, FermetureOut, LecteurIn,
    LecteurModif, LecteurOut, LecteursPage, LitigeIn, LivreEvalue, PerteIn, PretIn, PretOut, PretsPage, Profil,
    ProlongationIn, RattachementIn, ReglePret, ReglesIn, ReservationIn, ReservationOut, ReservationsPage, RetourIn,
    RetourOut, StatutPret, StatutReservation, SuspensionIn, VisiteCreee, VisiteIn, VisiteModif, VisiteOut, VisitesPage,
)
from .services import calendrier, lecteurs, prets, rapports, regles, reservations, visites
from .services.catalogue import resoudre_code, trouver_ouvrage
from .services.taches import prevenir_en_arriere_plan

router = APIRouter()

VOIR = [Depends(has_permission("bibliotheque.view"))]
PRETER = [Depends(has_permission("bibliotheque.prets"))]
LECTEURS = [Depends(has_permission("bibliotheque.lecteurs"))]
REGLER = [Depends(has_permission("bibliotheque.settings"))]


async def _avec_compte(db: AsyncSession, tenant_id: int, lecteur) -> LecteurOut:
    comptes = await lecteurs.compteurs(db, tenant_id, [lecteur.id]) if lecteur.id is not None else {}
    return lecteur_out(lecteur, comptes.get(lecteur.id, (0, 0)))


# --- Lecteurs -----------------------------------------------------------------


@router.get("/lecteurs", response_model=LecteursPage, dependencies=VOIR)
async def lister_lecteurs(
    q: str | None = Query(default=None, max_length=200),
    profil: Profil | None = None,
    suspendus: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> LecteursPage:
    lignes, total = await lecteurs.lister(
        db, tenant_id, q=q, profil=profil, suspendus=suspendus, limit=limit, offset=offset
    )
    comptes = await lecteurs.compteurs(db, tenant_id, [l.id for l in lignes])
    return LecteursPage(items=[lecteur_out(l, comptes.get(l.id, (0, 0))) for l in lignes], total=total)


# Avant `/lecteurs/{id}`, qui la prendrait pour un identifiant.
@router.get("/lecteurs/recherche", response_model=list[LecteurOut], dependencies=VOIR)
async def chercher_lecteur(
    q: str = Query(min_length=1, max_length=200),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> list[LecteurOut]:
    """Au comptoir : lecteurs connus et membres qui n'ont encore rien emprunté."""
    candidats = await lecteurs.chercher(db, tenant_id, q)
    comptes = await lecteurs.compteurs(db, tenant_id, [c.id for c in candidats if isinstance(c.id, int)])
    return [candidat_out(c, comptes) for c in candidats]


@router.get("/lecteurs/{lecteur_id}", response_model=LecteurOut, dependencies=VOIR)
async def lire_lecteur(
    lecteur_id: int, db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)
) -> LecteurOut:
    return await _avec_compte(db, tenant_id, await lecteurs.trouver(db, tenant_id, lecteur_id))


@router.post("/lecteurs", response_model=LecteurOut, status_code=status.HTTP_201_CREATED, dependencies=LECTEURS)
async def creer_lecteur(
    payload: LecteurIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> LecteurOut:
    return await _avec_compte(db, tenant_id, await lecteurs.creer(db, tenant_id, user, payload.model_dump()))


@router.patch("/lecteurs/{lecteur_id}", response_model=LecteurOut, dependencies=LECTEURS)
async def modifier_lecteur(
    lecteur_id: int,
    payload: LecteurModif,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> LecteurOut:
    modifie = await lecteurs.modifier(db, tenant_id, user, lecteur_id, payload.model_dump(exclude_unset=True))
    return await _avec_compte(db, tenant_id, modifie)


@router.post("/lecteurs/{lecteur_id}/rattacher", response_model=LecteurOut, dependencies=LECTEURS)
async def rattacher_lecteur(
    lecteur_id: int,
    payload: RattachementIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> LecteurOut:
    return await _avec_compte(
        db, tenant_id, await lecteurs.rattacher(db, tenant_id, user, lecteur_id, payload.expert_id)
    )


@router.post("/lecteurs/{lecteur_id}/suspension", response_model=LecteurOut, dependencies=LECTEURS)
async def suspendre_lecteur(
    lecteur_id: int,
    payload: SuspensionIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> LecteurOut:
    return await _avec_compte(
        db, tenant_id, await lecteurs.suspendre(db, tenant_id, user, lecteur_id, payload.jusqu_au, payload.motif)
    )


# --- Prêts --------------------------------------------------------------------


@router.get("/prets", response_model=PretsPage, dependencies=VOIR)
async def lister_prets(
    q: str | None = Query(default=None, max_length=200),
    statut: StatutPret | None = None,
    en_retard: bool = False,
    ouverts: bool = False,
    lecteur_id: int | None = None,
    ouvrage_id: int | None = None,
    exemplaire_id: int | None = None,
    du: date | None = None,
    au: date | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> PretsPage:
    lignes, total = await prets.lister(
        db, tenant_id, q=q, statut=statut, retard=en_retard, ouverts=ouverts, lecteur_id=lecteur_id,
        ouvrage_id=ouvrage_id, exemplaire_id=exemplaire_id, du=du, au=au, limit=limit, offset=offset,
    )
    return PretsPage(items=[pret_out(p) for p in lignes], total=total)


@router.get("/prets/{pret_id}", response_model=PretOut, dependencies=VOIR)
async def lire_pret(
    pret_id: int, db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)
) -> PretOut:
    return pret_out(await prets.lire(db, tenant_id, pret_id))


@router.post("/prets/evaluer", response_model=EvaluationOut, dependencies=PRETER)
async def evaluer_un_pret(
    payload: EvaluationIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> EvaluationOut:
    """Ce que dirait la validation. N'écrit rien."""
    evaluation = await prets.apercu(
        db, tenant_id, lecteur_id=payload.lecteur_id, expert_id=payload.expert_id, exemplaire_ids=payload.exemplaire_ids
    )
    blocages = [s for s in evaluation.situations if s.bloque]
    return EvaluationOut(
        lecteur=await _avec_compte(db, tenant_id, evaluation.lecteur),
        livres=[
            LivreEvalue(
                exemplaire_id=e.id, code_inventaire=e.code_inventaire, titre=e.ouvrage.titre, cote=e.cote, etat=e.etat,
                echeance=evaluation.echeances[e.id],
            )
            for e in evaluation.exemplaires
        ],
        situations=[situation_out(s) for s in evaluation.situations],
        accorde=not blocages,
        derogation_possible=bool(blocages)
        and all(s.effet == regles.DEROGEABLE for s in blocages)
        and await prets.peut_deroger(db, user),
    )


@router.post("/prets", response_model=BonOut, status_code=status.HTTP_201_CREATED, dependencies=PRETER)
async def creer_pret(
    payload: PretIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> BonOut:
    lignes, servies = await prets.preter(db, tenant_id, user, **payload.model_dump())
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return BonOut(numero_bon=lignes[0].numero_bon, prets=[pret_out(p) for p in lignes])


_MESSAGES_RETOUR = {
    "RENDU": "Retour enregistré.",
    "LITIGE": "Litige ouvert sur ce prêt.",
    "RETROUVE": "Livre retrouvé : il est de nouveau en service.",
    "NON_PRETE": "Ce livre n'était pas prêté.",
    "RETIRE": "Ce livre est retiré du fonds : ne le remettez pas en rayon.",
}


@router.post("/retours", response_model=RetourOut, dependencies=PRETER)
async def rendre(
    payload: RetourIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> RetourOut:
    trouve = await resoudre_code(db, tenant_id, payload.code)
    retour = await prets.rendre(
        db, tenant_id, user, trouve.id, etat=payload.etat, suite=payload.suite, commentaire=payload.commentaire,
        rendu_le=payload.rendu_le,
    )
    taches.add_task(prevenir_en_arriere_plan, tenant_id, retour.servies)
    ouvrage = await trouver_ouvrage(db, tenant_id, trouve.ouvrage_id)
    exemplaire = next(e for e in ouvrage.exemplaires if e.id == retour.exemplaire_id)
    # Mis de côté à l'instant, ou déjà : dans les deux cas il ne retourne pas en rayon.
    reservation_id = await db.scalar(
        select(BiblioReservation.id).where(
            BiblioReservation.organisation_id == tenant_id, BiblioReservation.exemplaire_id == exemplaire.id
        )
    )
    reservation = await reservations.lire(db, tenant_id, reservation_id) if reservation_id is not None else None
    return RetourOut(
        situation=retour.situation,
        message=_MESSAGES_RETOUR[retour.situation],
        exemplaire_id=exemplaire.id,
        code_inventaire=exemplaire.code_inventaire,
        titre=ouvrage.titre,
        cote=exemplaire.cote,
        emplacement=exemplaire.emplacement.libelle if exemplaire.emplacement else None,
        pret=pret_out(await prets.lire(db, tenant_id, retour.pret_id)) if retour.pret_id else None,
        reserve_pour=lecteurs.nom_de(reservation.lecteur) if reservation else None,
    )


@router.post("/prets/{pret_id}/prolonger", response_model=PretOut, dependencies=PRETER)
async def prolonger_pret(
    pret_id: int,
    payload: ProlongationIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> PretOut:
    return pret_out(await prets.prolonger(db, tenant_id, user, pret_id, payload.derogation_motif))


@router.post("/prets/{pret_id}/litige", response_model=PretOut, dependencies=PRETER)
async def traiter_litige(
    pret_id: int,
    payload: LitigeIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> PretOut:
    pret, servies = await prets.litige(db, tenant_id, user, pret_id, payload.action, payload.commentaire)
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return pret_out(pret)


@router.post("/prets/{pret_id}/perte", response_model=PretOut, dependencies=PRETER)
async def traiter_perte(
    pret_id: int,
    payload: PerteIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> PretOut:
    return pret_out(await prets.perte(db, tenant_id, user, pret_id, payload.model_dump()))


@router.get("/bons/{numero}", dependencies=PRETER)
async def imprimer_bon(
    numero: str, db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)
) -> Response:
    document = await rapports.bon(db, tenant_id, numero)
    return Response(
        await run_in_threadpool(document.octets), media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="bon_bibliotheque.pdf"'},
    )


# --- Réservations -------------------------------------------------------------


@router.get("/reservations", response_model=ReservationsPage, dependencies=PRETER)
async def lister_reservations(
    statut: StatutReservation | None = None,
    actives: bool = False,
    lecteur_id: int | None = None,
    ouvrage_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ReservationsPage:
    lignes, total = await reservations.lister(
        db, tenant_id, statut=statut, actives=actives, lecteur_id=lecteur_id, ouvrage_id=ouvrage_id, limit=limit,
        offset=offset,
    )
    rangs = await reservations.rangs(db, tenant_id, [r.ouvrage_id for r in lignes if r.statut == "EN_ATTENTE"])
    return ReservationsPage(items=[reservation_out(r, rangs.get(r.id)) for r in lignes], total=total)


@router.post("/reservations", response_model=ReservationOut, status_code=status.HTTP_201_CREATED, dependencies=PRETER)
async def reserver(
    payload: ReservationIn,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ReservationOut:
    reservation, servies = await reservations.creer(db, tenant_id, user, **payload.model_dump())
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    rangs = await reservations.rangs(db, tenant_id, [reservation.ouvrage_id])
    return reservation_out(reservation, rangs.get(reservation.id))


@router.post("/reservations/{reservation_id}/annuler", response_model=ReservationOut, dependencies=PRETER)
async def annuler_reservation(
    reservation_id: int,
    taches: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ReservationOut:
    reservation, servies = await reservations.annuler(db, tenant_id, user, reservation_id)
    taches.add_task(prevenir_en_arriere_plan, tenant_id, servies)
    return reservation_out(reservation)


# --- Visites et consultations -------------------------------------------------


@router.get("/visites", response_model=VisitesPage, dependencies=LECTEURS)
async def lister_visites(
    du: date | None = None,
    au: date | None = None,
    a_verifier: bool = False,
    lecteur_id: int | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
    tenant_id: int = Depends(get_current_tenant_id),
) -> VisitesPage:
    """Celles du jour, sauf période indiquée."""
    jour = calendrier.jour_local(calendrier.maintenant())
    lignes, total = await visites.lister(
        db, tenant_id, du=du or au or jour, au=au or max(jour, du or jour), a_verifier=a_verifier, lecteur_id=lecteur_id,
        limit=limit, offset=offset,
    )
    return VisitesPage(items=[visite_out(v) for v in lignes], total=total)


@router.post("/visites", response_model=VisiteCreee, status_code=status.HTTP_201_CREATED, dependencies=LECTEURS)
async def saisir_visite(
    payload: VisiteIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> VisiteCreee:
    visite_id, nouvelle = await visites.enregistrer(
        db, tenant_id, user=user, source="GESTIONNAIRE", **payload.model_dump()
    )
    return VisiteCreee(visite=visite_out(await visites.lire(db, tenant_id, visite_id)), nouvelle=nouvelle)


@router.patch("/visites/{visite_id}", response_model=VisiteOut, dependencies=LECTEURS)
async def corriger_visite(
    visite_id: int,
    payload: VisiteModif,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> VisiteOut:
    return visite_out(await visites.modifier(db, tenant_id, user, visite_id, payload.model_dump(exclude_unset=True)))


@router.post(
    "/consultations", response_model=ConsultationOut, status_code=status.HTTP_201_CREATED, dependencies=LECTEURS
)
async def noter_consultation(
    payload: ConsultationIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> ConsultationOut:
    exemplaire_id = await visites.consulter(db, tenant_id, user, payload.code, payload.lecteur_id)
    trouve = await resoudre_code(db, tenant_id, payload.code)
    ouvrage = await trouver_ouvrage(db, tenant_id, trouve.ouvrage_id)
    exemplaire = next(e for e in ouvrage.exemplaires if e.id == exemplaire_id)
    return ConsultationOut(
        code_inventaire=exemplaire.code_inventaire, titre=ouvrage.titre,
        emplacement=exemplaire.emplacement.libelle if exemplaire.emplacement else None,
    )


# --- Règles et fermetures -----------------------------------------------------


@router.get("/regles", response_model=list[ReglePret], dependencies=VOIR)
async def lire_regles(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)):
    return [ReglePret(**vars(r)) for r in await regles.lire_regles(db, tenant_id)]


@router.put("/regles", response_model=list[ReglePret], dependencies=REGLER)
async def modifier_regles(
    payload: ReglesIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
):
    enregistrees = await regles.remplacer_regles(db, tenant_id, user, [r.model_dump() for r in payload.regles])
    return [ReglePret(**vars(r)) for r in enregistrees]


def _fermeture(f: BiblioFermeture) -> FermetureOut:
    return FermetureOut(id=f.id, du=f.du, au=f.au, motif=f.motif)


@router.get("/fermetures", response_model=list[FermetureOut], dependencies=VOIR)
async def lister_fermetures(db: AsyncSession = Depends(get_db), tenant_id: int = Depends(get_current_tenant_id)):
    lignes = await db.scalars(
        select(BiblioFermeture).where(BiblioFermeture.organisation_id == tenant_id).order_by(BiblioFermeture.du.desc())
    )
    return [_fermeture(f) for f in lignes]


@router.post("/fermetures", response_model=FermetureOut, status_code=status.HTTP_201_CREATED, dependencies=REGLER)
async def ajouter_fermeture(
    payload: FermetureIn,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
):
    """Vaut pour les échéances calculées ensuite : celles des prêts en cours ne bougent pas."""
    fermeture = BiblioFermeture(organisation_id=tenant_id, **payload.model_dump())
    db.add(fermeture)
    await db.flush()
    reponse = _fermeture(fermeture)
    await journaliser(
        db, organisation_id=tenant_id, user_id=user.id, action="fermeture.creer", target_type="fermeture",
        target_id=fermeture.id, details={"du": payload.du, "au": payload.au},
    )
    await db.commit()
    return reponse


@router.delete("/fermetures/{fermeture_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=REGLER)
async def supprimer_fermeture(
    fermeture_id: int,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
    tenant_id: int = Depends(get_current_tenant_id),
) -> Response:
    fermeture = await db.scalar(
        select(BiblioFermeture).where(BiblioFermeture.id == fermeture_id, BiblioFermeture.organisation_id == tenant_id)
    )
    if fermeture is None:
        raise introuvable("Fermeture")
    await journaliser(
        db, organisation_id=tenant_id, user_id=user.id, action="fermeture.supprimer", target_type="fermeture",
        target_id=fermeture_id, details={"du": fermeture.du, "au": fermeture.au},
    )
    await db.delete(fermeture)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
