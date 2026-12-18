"""Transferts de membres d'un conseil à un autre.

Chaque conseil ne voit que ses propres membres ; un transfert, lui, est
national : le conseil d'origine et le conseil de destination le voient tous
deux, le Conseil National les voit tous. Rien d'autre de l'autre conseil
n'est exposé.

Circuit : le conseil qui reçoit la demande la crée, son accord est acquis ;
l'autre conseil accepte ou refuse. L'accord du conseil d'origine vaut quitus.
Quand l'autre conseil n'utilise pas ONEC Smart, il n'a qu'un nom : le conseil
présent valide seul, la référence (lettre, décision) tenant lieu d'accord.

Effets, à la validation, dans les seules tables du Tableau :
- le conseil d'origine reçoit une sortie « TRANSFERE » à la date d'effet ;
- si le membre revient dans un conseil qu'il avait quitté par transfert,
  la sortie qu'il y avait est retirée.
L'annulation défait les deux. Le registre national (`experts_comptables`)
n'est jamais modifié : il est réservé au Conseil National.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import HTTPException, UploadFile, status
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.expert_comptable import ExpertComptable
from app.models.organisation import Organisation
from app.models.user import User

from .audit import record_tableau_audit
from .models import (
    TableauCorrectionMembre,
    TableauDossier,
    TableauPersonneMoraleSnapshot,
    TableauPersonnePhysiqueSnapshot,
    TableauSortieMembre,
    TableauTransfert,
)
from .repository import cle_numero_sql
from .sorties import UPLOAD_ROOT, _enregistrer_piece, cle_numero, est_morale

Sens = Literal["depart", "arrivee"]

LIBELLES_STATUT = {
    "EN_COURS": "En cours",
    "VALIDE": "Validé",
    "REFUSE": "Refusé",
    "ANNULE": "Annulé",
}
# Une date d'effet à plus d'un an n'est pas un transfert, c'est une erreur de saisie.
HORIZON_JOURS = 366


def _refus(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)


def _texte(valeur: str | None, longueur: int) -> str | None:
    texte = " ".join((valeur or "").split())
    return texte[:longueur] or None


def voit_tout(user: User, organisation: Organisation | None) -> bool:
    """Le Conseil National et le super admin voient tous les transferts."""
    return (user.role or "").lower() == "super_admin" or (organisation is not None and (organisation.slug or "").lower() == "cn")


def role_du_conseil(transfert: TableauTransfert, organisation_id: int) -> str | None:
    if transfert.origine_id == organisation_id:
        return "origine"
    if transfert.destination_id == organisation_id:
        return "destination"
    return None


def accord_attendu_de(transfert: TableauTransfert) -> str | None:
    """Le côté dont l'accord manque encore (« origine » ou « destination »), s'il est dans l'application."""
    if transfert.statut != "EN_COURS":
        return None
    if transfert.accord_origine_le is None and transfert.origine_id is not None:
        return "origine"
    if transfert.accord_destination_le is None and transfert.destination_id is not None:
        return "destination"
    return None


def transfert_payload(transfert: TableauTransfert, organisation_id: int) -> dict[str, Any]:
    role = role_du_conseil(transfert, organisation_id)
    attendu = accord_attendu_de(transfert)
    return {
        "id": transfert.id,
        "numero_ordre": transfert.numero_ordre,
        "nom": transfert.nom,
        "personne": transfert.personne,
        "categorie": transfert.categorie,
        "fiche": transfert.fiche or {},
        "origine_id": transfert.origine_id,
        "origine_libelle": transfert.origine_libelle,
        "origine_externe": transfert.origine_id is None,
        "destination_id": transfert.destination_id,
        "destination_libelle": transfert.destination_libelle,
        "destination_externe": transfert.destination_id is None,
        "initie_par_id": transfert.initie_par_id,
        "date_effet": transfert.date_effet,
        "reference": transfert.reference,
        "observation": transfert.observation,
        "piece_nom": transfert.piece_nom,
        "a_piece": bool(transfert.piece_path),
        "accord_origine_le": transfert.accord_origine_le,
        "accord_destination_le": transfert.accord_destination_le,
        "statut": transfert.statut,
        "statut_libelle": LIBELLES_STATUT.get(transfert.statut, transfert.statut),
        "motif_cloture": transfert.motif_cloture,
        "clos_le": transfert.clos_le,
        "valide_seul": transfert.statut == "VALIDE" and (transfert.origine_id is None or transfert.destination_id is None),
        "mon_role": role,
        "accord_attendu_de": attendu,
        # Ce que ce conseil peut faire, pour que l'écran n'ait pas à le redéduire.
        "peut_decider": attendu is not None and attendu == role,
        "peut_annuler": role is not None and (
            (transfert.statut == "EN_COURS" and transfert.initie_par_id == organisation_id)
            or transfert.statut == "VALIDE"
        ),
        "created_at": transfert.created_at,
    }


# ── La fiche du membre ──────────────────────────────────────────────────────
#
# Elle voyage avec le transfert : le nouveau conseil n'a aucun fichier sur lui, et
# ne voit pas ceux de l'autre conseil. Les clés sont celles des corrections à la
# main (`COLONNES_CORRIGEABLES`), que le nouveau conseil peut appliquer par-dessus.

CHAMPS_FICHE = ("categorie", "sexe", "email", "telephone", "province", "nif", "cabinet", "raison_sociale", "associe_gerant")

_CATEGORIE_STATUT = {"EN_CABINET": "EC Cabinet", "INDEPENDANT": "EC Indépendant", "SALARIE": "EC Salarié", "STAGIAIRE": "Stagiaire"}


def categorie_registre(type_ec: str | None, statut: str | None) -> str | None:
    """La catégorie du Tableau lue dans le registre national."""
    if (type_ec or "").upper() == "SEC":
        return "Société"
    statut = (statut or "").casefold()
    if "cabinet" in statut:
        return "EC Cabinet"
    if statut.startswith("salari"):
        return "EC Salarié"
    if statut.startswith("ind"):
        return "EC Indépendant"
    if statut.startswith("stagiaire"):
        return "Stagiaire"
    return None


def _propre(fiche: dict[str, Any]) -> dict[str, Any]:
    return {cle: v for cle, valeur in fiche.items() if (v := _texte(valeur, 300)) is not None}


async def fiche_registre(db: AsyncSession, cle: str) -> dict[str, Any]:
    e = (await db.execute(
        select(ExpertComptable)
        .where(cle_numero_sql(ExpertComptable.numero_ordre) == cle)
        .order_by(ExpertComptable.active.desc())
        .limit(1)
    )).scalar_one_or_none()
    if e is None:
        return {}
    return _propre({
        "nom": e.nom_denomination,
        "categorie": categorie_registre(e.type_ec, e.statut_professionnel),
        "sexe": e.sexe,
        "email": e.email,
        "telephone": e.telephone,
        "province": e.province_attache,
        "nif": e.nif,
        "cabinet": e.cabinet_attache or e.nom_employeur,
        "raison_sociale": e.raison_sociale,
        "associe_gerant": e.associe_gerant,
    })


async def fiche_conseil(db: AsyncSession, organisation_id: int, cle: str) -> dict[str, Any]:
    """Ce que le conseil d'origine sait du membre : son dernier fichier, ses corrections à la main."""
    pp, pm = TableauPersonnePhysiqueSnapshot, TableauPersonneMoraleSnapshot
    fiche: dict[str, Any] = {}
    date_fichier = None
    ligne_pp = (await db.execute(
        select(pp).where(pp.organisation_id == organisation_id, cle_numero_sql(pp.numero_ordre) == cle)
        .order_by(pp.date_situation.desc(), pp.id.desc()).limit(1)
    )).scalar_one_or_none()
    ligne_pm = None if ligne_pp else (await db.execute(
        select(pm).where(pm.organisation_id == organisation_id, cle_numero_sql(pm.numero_ordre) == cle)
        .order_by(pm.date_situation.desc(), pm.id.desc()).limit(1)
    )).scalar_one_or_none()
    if ligne_pp is not None:
        date_fichier = ligne_pp.date_situation
        fiche = {
            "nom": ligne_pp.nom,
            "categorie": _CATEGORIE_STATUT.get(ligne_pp.statut_normalise or ""),
            "sexe": ligne_pp.sexe,
            "email": ligne_pp.email,
            "telephone": ligne_pp.telephone,
            "province": ligne_pp.province_attache,
            "nif": ligne_pp.nif or ligne_pp.numero_impot,
            "cabinet": ligne_pp.cabinet_attache or ligne_pp.nom_employeur or ligne_pp.cabinet_stage,
        }
    elif ligne_pm is not None:
        date_fichier = ligne_pm.date_situation
        fiche = {
            "nom": ligne_pm.raison_sociale or ligne_pm.societe,
            "categorie": "Société",
            "email": ligne_pm.email,
            "telephone": ligne_pm.telephone,
            "province": ligne_pm.province_attache,
            "nif": ligne_pm.numero_impot,
            "raison_sociale": ligne_pm.raison_sociale,
            "associe_gerant": ligne_pm.associe_gerant,
        }
    dossier = (await db.execute(
        select(TableauDossier).where(TableauDossier.organisation_id == organisation_id, cle_numero_sql(TableauDossier.numero_ordre) == cle)
        .order_by(TableauDossier.exercice.desc(), TableauDossier.id.desc()).limit(1)
    )).scalar_one_or_none()
    if dossier is not None:
        # Le dossier complète le fichier, il ne le contredit pas.
        for champ, valeur in (
            ("nom", " ".join(filter(None, [dossier.nom, dossier.prenom]))), ("categorie", dossier.categorie),
            ("sexe", dossier.sexe), ("email", dossier.email), ("telephone", dossier.telephone),
            ("nif", dossier.nif), ("cabinet", dossier.cabinet),
        ):
            if not _texte(fiche.get(champ), 300):
                fiche[champ] = valeur
    # Les corrections à la main du conseil d'origine, selon la même règle que sa Base.
    from .corrections import applicable

    corrections = (await db.execute(
        select(TableauCorrectionMembre).where(
            TableauCorrectionMembre.organisation_id == organisation_id,
            TableauCorrectionMembre.numero_ordre == cle,
            TableauCorrectionMembre.annule_le.is_(None),
        )
    )).scalars().all()
    for correction in corrections:
        if correction.champ in (*CHAMPS_FICHE, "nom") and applicable(correction, date_fichier, fiche.get(correction.champ)):
            fiche[correction.champ] = correction.valeur
    return _propre(fiche)


async def composer_fiche(db: AsyncSession, origine_id: int | None, cle: str, categorie_saisie: str | None) -> dict[str, Any]:
    """Le registre national d'abord, le conseil d'origine par-dessus, la saisie en dernier."""
    fiche = await fiche_registre(db, cle)
    source = "registre" if fiche else None
    if origine_id is not None:
        du_conseil = await fiche_conseil(db, origine_id, cle)
        if du_conseil:
            fiche.update(du_conseil)
            source = "conseil"
    if _texte(categorie_saisie, 50):
        fiche["categorie"] = _texte(categorie_saisie, 50)
    if source:
        fiche["source"] = source
    return fiche


async def conseils_disponibles(db: AsyncSession, organisation_id: int) -> list[dict[str, Any]]:
    """Les autres conseils qui utilisent ONEC Smart, pour choisir l'autre côté du transfert."""
    lignes = (await db.execute(
        select(Organisation.id, Organisation.nom, Organisation.slug)
        .where(Organisation.id != organisation_id, Organisation.is_active.is_(True))
        .order_by(Organisation.sort_order, Organisation.nom)
    )).all()
    return [{"id": ligne.id, "nom": ligne.nom} for ligne in lignes if (ligne.slug or "").lower() != "cn"]


async def rechercher_membre(db: AsyncSession, organisation_id: int, numero: str) -> dict[str, Any] | None:
    """Le membre par son N° d'ordre exact : le Tableau du conseil, puis le registre national (lecture seule).

    Seul un numéro exact répond : on ne parcourt pas les membres des autres conseils.
    """
    cle = cle_numero(numero)
    if not cle:
        return None
    dossier = (await db.execute(
        select(TableauDossier.nom, TableauDossier.prenom, TableauDossier.categorie)
        .where(TableauDossier.organisation_id == organisation_id, cle_numero_sql(TableauDossier.numero_ordre) == cle)
        .order_by(TableauDossier.exercice.desc(), TableauDossier.id.desc())
        .limit(1)
    )).first()
    if dossier:
        nom = " ".join(filter(None, [dossier.nom, dossier.prenom]))
        return {"numero_ordre": cle, "nom": nom, "categorie": dossier.categorie, "source": "tableau", "dans_ce_conseil": True}
    pp = (await db.execute(
        select(TableauPersonnePhysiqueSnapshot.nom)
        .where(TableauPersonnePhysiqueSnapshot.organisation_id == organisation_id, cle_numero_sql(TableauPersonnePhysiqueSnapshot.numero_ordre) == cle)
        .order_by(TableauPersonnePhysiqueSnapshot.date_situation.desc())
        .limit(1)
    )).first()
    if pp:
        return {"numero_ordre": cle, "nom": pp.nom, "categorie": None, "source": "tableau", "dans_ce_conseil": True}
    pm = (await db.execute(
        select(TableauPersonneMoraleSnapshot.raison_sociale)
        .where(TableauPersonneMoraleSnapshot.organisation_id == organisation_id, cle_numero_sql(TableauPersonneMoraleSnapshot.numero_ordre) == cle)
        .order_by(TableauPersonneMoraleSnapshot.date_situation.desc())
        .limit(1)
    )).first()
    if pm:
        return {"numero_ordre": cle, "nom": pm.raison_sociale or cle, "categorie": "Société", "source": "tableau", "dans_ce_conseil": True}
    registre = (await db.execute(
        select(ExpertComptable.nom_denomination, ExpertComptable.type_ec, ExpertComptable.statut_professionnel, ExpertComptable.province_attache)
        .where(cle_numero_sql(ExpertComptable.numero_ordre) == cle)
        .limit(1)
    )).first()
    if registre:
        return {
            "numero_ordre": cle,
            "nom": registre.nom_denomination,
            "categorie": categorie_registre(registre.type_ec, registre.statut_professionnel),
            "province": registre.province_attache,
            "source": "registre",
            "dans_ce_conseil": False,
        }
    return None


async def _organisation(db: AsyncSession, organisation_id: int) -> Organisation:
    organisation = await db.get(Organisation, organisation_id)
    if organisation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conseil introuvable.")
    return organisation


async def lister(db: AsyncSession, user: User, organisation_id: int) -> list[dict[str, Any]]:
    organisation = await db.get(Organisation, organisation_id)
    requete = select(TableauTransfert).order_by(TableauTransfert.created_at.desc(), TableauTransfert.id.desc())
    if not voit_tout(user, organisation):
        requete = requete.where(or_(
            TableauTransfert.origine_id == organisation_id,
            TableauTransfert.destination_id == organisation_id,
        ))
    transferts = (await db.execute(requete)).scalars().all()
    return [transfert_payload(t, organisation_id) for t in transferts]


async def _transfert_visible(db: AsyncSession, user: User, organisation_id: int, transfert_id: int, *, verrou: bool = False) -> TableauTransfert:
    requete = select(TableauTransfert).where(TableauTransfert.id == transfert_id)
    if verrou:
        requete = requete.with_for_update()
    transfert = (await db.execute(requete)).scalar_one_or_none()
    organisation = await db.get(Organisation, organisation_id)
    if transfert is None or (role_du_conseil(transfert, organisation_id) is None and not voit_tout(user, organisation)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transfert introuvable.")
    return transfert


async def _sortie(db: AsyncSession, organisation_id: int, cle: str) -> TableauSortieMembre | None:
    return (await db.execute(
        select(TableauSortieMembre).where(
            TableauSortieMembre.organisation_id == organisation_id,
            TableauSortieMembre.numero_ordre == cle,
        )
    )).scalar_one_or_none()


async def creer(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    tenant_uuid: str,
    *,
    numero_ordre: str,
    nom: str,
    categorie: str | None,
    sens: Sens,
    autre_conseil_id: int | None,
    autre_conseil_libelle: str | None,
    date_effet: date,
    reference: str | None,
    observation: str | None,
    valider_seul: bool,
    piece: UploadFile | None,
) -> TableauTransfert:
    cle = cle_numero(numero_ordre)
    if not cle:
        raise _refus("Le N° d'ordre est obligatoire.")
    nom_membre = _texte(nom, 300)
    if not nom_membre:
        raise _refus("Le nom du membre est obligatoire.")
    if sens not in ("depart", "arrivee"):
        raise _refus("Précisez si le membre quitte ce conseil ou le rejoint.")
    if date_effet > date.today() + timedelta(days=HORIZON_JOURS):
        raise _refus("La date d'effet est à plus d'un an : vérifiez-la.")
    ici = await _organisation(db, organisation_id)

    if autre_conseil_id is not None:
        if autre_conseil_id == organisation_id:
            raise _refus("Le conseil de départ et celui d'arrivée doivent être différents.")
        autre = await db.get(Organisation, autre_conseil_id)
        if autre is None or not autre.is_active:
            raise _refus("Ce conseil n'utilise pas ONEC Smart : choisissez « Conseil sans ONEC Smart » et saisissez son nom.")
        autre_libelle = autre.nom
    else:
        autre_libelle = _texte(autre_conseil_libelle, 200)
        if not autre_libelle:
            raise _refus("Indiquez l'autre conseil.")
        if autre_libelle.casefold() == (ici.nom or "").casefold():
            raise _refus("Le conseil de départ et celui d'arrivée doivent être différents.")
    externe = autre_conseil_id is None
    reference_propre = _texte(reference, 200)
    if externe:
        if not valider_seul:
            raise _refus("L'autre conseil n'utilise pas ONEC Smart : confirmez que vous validez seul ce transfert.")
        if not reference_propre:
            raise _refus("Sans l'autre conseil, la référence de la lettre ou de la décision est obligatoire : elle tient lieu de son accord.")

    en_cours = (await db.execute(
        select(TableauTransfert.id).where(TableauTransfert.numero_ordre == cle, TableauTransfert.statut == "EN_COURS")
    )).first()
    if en_cours:
        raise _refus("Un transfert de ce membre est déjà en cours : traitez-le ou annulez-le d'abord.")

    origine_id = organisation_id if sens == "depart" else autre_conseil_id
    if origine_id is not None:
        sortie = await _sortie(db, origine_id, cle)
        if sortie is not None and sortie.situation != "TRANSFERE" and not sortie.date_retour:
            raise _refus(
                "Ce membre est sorti du Tableau du conseil de départ "
                f"({sortie.situation.lower()}) : il ne peut pas être transféré."
            )

    maintenant = datetime.now(timezone.utc)
    fiche = await composer_fiche(db, origine_id, cle, categorie)
    if _texte(categorie, 50):
        # Choisie dans le formulaire : elle prime encore quand la fiche est relue à la validation.
        fiche["categorie_saisie"] = _texte(categorie, 50)
    categorie = categorie or fiche.get("categorie")
    transfert = TableauTransfert(
        numero_ordre=cle,
        nom=nom_membre,
        personne="PM" if est_morale(categorie) else "PP",
        categorie=_texte(categorie, 50),
        origine_id=origine_id,
        origine_libelle=ici.nom if sens == "depart" else autre_libelle,
        destination_id=autre_conseil_id if sens == "depart" else organisation_id,
        destination_libelle=autre_libelle if sens == "depart" else ici.nom,
        initie_par_id=organisation_id,
        date_effet=date_effet,
        reference=reference_propre,
        observation=_texte(observation, 2000),
        statut="EN_COURS",
        fiche=fiche or None,
        created_by=user.id,
    )
    # Le conseil qui crée donne son accord ; un conseil absent de l'application est
    # représenté par la référence saisie, sans auteur.
    if sens == "depart":
        transfert.accord_origine_le, transfert.accord_origine_par = maintenant, user.id
        if externe:
            transfert.accord_destination_le = maintenant
    else:
        transfert.accord_destination_le, transfert.accord_destination_par = maintenant, user.id
        if externe:
            transfert.accord_origine_le = maintenant
    if piece is not None and piece.filename:
        transfert.piece_path, transfert.piece_nom = await _enregistrer_piece(piece, tenant_uuid, cle, racine="tableau-transferts")
    db.add(transfert)
    await db.flush()
    await record_tableau_audit(
        db, organisation_id=organisation_id, user_id=user.id, action="tableau.transfert.cree",
        target_type="membre", target_id=cle,
        metadata_json={"transfert_id": transfert.id, "sens": sens, "autre_conseil": autre_libelle, "externe": externe, "date_effet": date_effet},
    )
    if transfert.accord_origine_le and transfert.accord_destination_le:
        await _valider(db, user, organisation_id, transfert)
    await db.commit()
    await db.refresh(transfert)
    return transfert


async def _valider(db: AsyncSession, user: User, organisation_id: int, transfert: TableauTransfert) -> None:
    """Les deux accords sont là : le membre quitte le Tableau du conseil d'origine."""
    transfert.statut = "VALIDE"
    transfert.clos_le = datetime.now(timezone.utc)
    # La fiche telle que le conseil d'origine la connaît au jour de la validation.
    fiche = await composer_fiche(db, transfert.origine_id, transfert.numero_ordre, (transfert.fiche or {}).get("categorie_saisie"))
    if fiche:
        transfert.fiche = {**(transfert.fiche or {}), **fiche}
        transfert.categorie = fiche.get("categorie") or transfert.categorie
    effets: dict[str, Any] = {}
    if transfert.origine_id is not None:
        sortie = await _sortie(db, transfert.origine_id, transfert.numero_ordre)
        if sortie is not None:
            # Une sortie « TRANSFERE » plus ancienne (il était déjà parti, puis revenu) est remplacée.
            effets["sortie_origine_remplacee"] = _instantane_sortie(sortie)
        else:
            sortie = TableauSortieMembre(organisation_id=transfert.origine_id, numero_ordre=transfert.numero_ordre, created_by=user.id)
            db.add(sortie)
        sortie.nom = transfert.nom
        sortie.personne = transfert.personne
        sortie.situation = "TRANSFERE"
        sortie.date_effet = transfert.date_effet
        sortie.lieu_deces = sortie.motif_cessation = sortie.societe_absorbante = sortie.reference_decision = None
        sortie.date_retour = sortie.reference_retour = None
        sortie.observation = transfert.reference
        sortie.transfert_id = transfert.id
        sortie.conseil_destination = transfert.destination_libelle
        sortie.updated_by = user.id
        effets["sortie_origine"] = True
    if transfert.destination_id is not None:
        # Il revient dans un conseil qu'il avait quitté par transfert : il y reprend sa place.
        ancienne = await _sortie(db, transfert.destination_id, transfert.numero_ordre)
        if ancienne is not None and ancienne.situation == "TRANSFERE":
            effets["sortie_destination_retiree"] = _instantane_sortie(ancienne)
            await db.delete(ancienne)
    transfert.effets = effets or None
    await db.flush()
    for conseil in {transfert.origine_id, transfert.destination_id} - {None}:
        await record_tableau_audit(
            db, organisation_id=conseil, user_id=user.id, action="tableau.transfert.valide",
            target_type="membre", target_id=transfert.numero_ordre,
            metadata_json={"transfert_id": transfert.id, "par_conseil": organisation_id, "date_effet": transfert.date_effet},
        )


def _instantane_sortie(sortie: TableauSortieMembre) -> dict[str, Any]:
    champs = (
        "nom", "personne", "situation", "date_effet", "lieu_deces", "motif_cessation", "societe_absorbante",
        "reference_decision", "date_retour", "reference_retour", "observation", "piece_path", "piece_nom",
        "transfert_id", "conseil_destination",
    )
    return {champ: (v.isoformat() if isinstance(v := getattr(sortie, champ), date) else v) for champ in champs}


def _restaurer_sortie(sortie: TableauSortieMembre, instantane: dict[str, Any]) -> None:
    for champ, valeur in instantane.items():
        if champ in ("date_effet", "date_retour") and valeur:
            valeur = date.fromisoformat(valeur)
        setattr(sortie, champ, valeur)


async def decider(
    db: AsyncSession, user: User, organisation_id: int, transfert_id: int, *, accord: bool, motif: str | None,
) -> TableauTransfert:
    """L'autre conseil accepte (pour l'origine : accorde le quitus) ou refuse."""
    transfert = await _transfert_visible(db, user, organisation_id, transfert_id, verrou=True)
    role = role_du_conseil(transfert, organisation_id)
    if transfert.statut != "EN_COURS":
        raise _refus("Ce transfert n'est plus en cours.")
    if role is None or accord_attendu_de(transfert) != role:
        raise _refus("Ce transfert n'attend pas l'accord de votre conseil.")
    maintenant = datetime.now(timezone.utc)
    if not accord:
        motif_propre = _texte(motif, 2000)
        if not motif_propre:
            raise _refus("Le motif du refus est obligatoire : il sera lu par l'autre conseil.")
        transfert.statut = "REFUSE"
        transfert.motif_cloture = motif_propre
        transfert.clos_par_org, transfert.clos_par, transfert.clos_le = organisation_id, user.id, maintenant
        action = "tableau.transfert.refuse"
    else:
        if role == "origine":
            transfert.accord_origine_le, transfert.accord_origine_par = maintenant, user.id
        else:
            transfert.accord_destination_le, transfert.accord_destination_par = maintenant, user.id
        action = "tableau.transfert.accepte"
    await db.flush()
    await record_tableau_audit(
        db, organisation_id=organisation_id, user_id=user.id, action=action, target_type="membre",
        target_id=transfert.numero_ordre, metadata_json={"transfert_id": transfert.id, "role": role, "motif": motif if not accord else None},
    )
    if accord and transfert.accord_origine_le and transfert.accord_destination_le:
        await _valider(db, user, organisation_id, transfert)
    await db.commit()
    await db.refresh(transfert)
    return transfert


async def annuler(db: AsyncSession, user: User, organisation_id: int, transfert_id: int, *, motif: str | None) -> TableauTransfert:
    """En cours : seul le conseil qui l'a créé le retire. Validé : l'un ou l'autre conseil
    l'annule, et ses effets sont défaits (la sortie du conseil d'origine disparaît)."""
    transfert = await _transfert_visible(db, user, organisation_id, transfert_id, verrou=True)
    role = role_du_conseil(transfert, organisation_id)
    organisation = await db.get(Organisation, organisation_id)
    if transfert.statut == "EN_COURS":
        if transfert.initie_par_id != organisation_id:
            raise _refus("Seul le conseil qui a créé la demande peut la retirer ; vous pouvez la refuser.")
    elif transfert.statut == "VALIDE":
        if role is None and not voit_tout(user, organisation):
            raise _refus("Seuls les conseils concernés peuvent annuler ce transfert.")
    else:
        raise _refus("Ce transfert est déjà clos.")
    motif_propre = _texte(motif, 2000)
    if not motif_propre:
        raise _refus("Le motif de l'annulation est obligatoire.")

    if transfert.statut == "VALIDE":
        effets = transfert.effets or {}
        if transfert.origine_id is not None and effets.get("sortie_origine"):
            sortie = await _sortie(db, transfert.origine_id, transfert.numero_ordre)
            if sortie is not None and sortie.transfert_id == transfert.id:
                if effets.get("sortie_origine_remplacee"):
                    _restaurer_sortie(sortie, effets["sortie_origine_remplacee"])
                else:
                    await db.delete(sortie)
        if transfert.destination_id is not None and effets.get("sortie_destination_retiree"):
            if await _sortie(db, transfert.destination_id, transfert.numero_ordre) is None:
                restauree = TableauSortieMembre(organisation_id=transfert.destination_id, numero_ordre=transfert.numero_ordre)
                _restaurer_sortie(restauree, effets["sortie_destination_retiree"])
                db.add(restauree)
    transfert.statut = "ANNULE"
    transfert.motif_cloture = motif_propre
    transfert.clos_par_org, transfert.clos_par, transfert.clos_le = organisation_id, user.id, datetime.now(timezone.utc)
    await db.flush()
    for conseil in {transfert.origine_id, transfert.destination_id, organisation_id} - {None}:
        await record_tableau_audit(
            db, organisation_id=conseil, user_id=user.id, action="tableau.transfert.annule", target_type="membre",
            target_id=transfert.numero_ordre, metadata_json={"transfert_id": transfert.id, "par_conseil": organisation_id, "motif": motif_propre},
        )
    await db.commit()
    await db.refresh(transfert)
    return transfert


async def chemin_piece(db: AsyncSession, user: User, organisation_id: int, transfert_id: int) -> tuple[str, str]:
    """La pièce, pour les seuls conseils qui voient le transfert ; jamais hors du dossier des envois."""
    transfert = await _transfert_visible(db, user, organisation_id, transfert_id)
    if not transfert.piece_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Aucune pièce.")
    relatif = transfert.piece_path.replace("/uploads/", "", 1).lstrip("/")
    chemin = os.path.abspath(os.path.join(UPLOAD_ROOT, relatif))
    if not chemin.startswith(UPLOAD_ROOT + os.sep) or not os.path.isfile(chemin):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pièce introuvable.")
    return chemin, transfert.piece_nom or os.path.basename(chemin)
