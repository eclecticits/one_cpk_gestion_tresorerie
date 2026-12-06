"""Signature des rapports du Tableau : la Commission Tableau du conseil, puis son président.

« Président » pour un homme, « Présidente » pour une femme. Le sexe vient du compte
lié à la fiche du président, à défaut de ce que le Tableau sait de son N° d'ordre
(dossier, puis fiche des personnes physiques), à défaut d'une fonction écrite au féminin. Sans aucun des trois, « Président(e) » :
on n'accorde pas au hasard.

L'onglet « Signature et sceau » peut remplacer le nom et la qualité, et fournit
les images : la signature manuscrite du président et le sceau de l'institution
(à défaut, le cachet des Paramètres d'impression).
"""
from __future__ import annotations

import io
import os
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.commission_member import CommissionMember, CommissionRole
from app.core.config import settings
from app.models.print_settings import PrintSettings
from app.models.service import Service

from .models import TableauDossier, TableauPersonnePhysiqueSnapshot, TableauSignatureConseil

TypeImage = Literal["signature", "sceau"]
TAILLE_MAX_ENVOI = 4 * 1024 * 1024
COTE_MAX = 1200

# La zone de signature, entre la qualité et le nom, alignée à droite du document.
ZONE_LARGEUR_MM = 80.0
ZONE_HAUTEUR_MM = 36.0
# Bornes de largeur de chaque image, en mm.
LARGEURS_MM = {"signature": (15.0, 80.0), "sceau": (12.0, 45.0)}
# Centre de chaque image (x depuis la gauche, y depuis le haut de la zone) et largeur, en mm.
DISPOSITION_DEFAUT: dict = {
    "signature": {"x": 52.0, "y": 18.0, "largeur": 50.0},
    "sceau": {"x": 24.0, "y": 18.0, "largeur": 30.0},
    "sceau_dessus": True,
}


def normaliser_disposition(brute: dict | None) -> dict:
    """La disposition enregistrée, complétée par défaut et ramenée dans la zone."""
    brute = brute if isinstance(brute, dict) else {}
    sortie: dict = {"sceau_dessus": bool(brute.get("sceau_dessus", DISPOSITION_DEFAUT["sceau_dessus"]))}
    for genre in ("signature", "sceau"):
        defaut = DISPOSITION_DEFAUT[genre]
        valeurs = brute.get(genre) if isinstance(brute.get(genre), dict) else {}

        def nombre(cle: str) -> float:
            try:
                return float(valeurs.get(cle, defaut[cle]))
            except (TypeError, ValueError):
                return float(defaut[cle])

        mini, maxi = LARGEURS_MM[genre]
        sortie[genre] = {
            "x": round(min(max(nombre("x"), 0.0), ZONE_LARGEUR_MM), 1),
            "y": round(min(max(nombre("y"), 0.0), ZONE_HAUTEUR_MM), 1),
            "largeur": round(min(max(nombre("largeur"), mini), maxi), 1),
        }
    return sortie


@dataclass(frozen=True)
class Signature:
    commission: str
    qualite: str
    nom: str | None = None
    # PNG prêts à poser ; absents, la place reste vide pour signer à la main.
    image: bytes | None = None
    sceau: bytes | None = None
    # Placement de l'une et de l'autre (normaliser_disposition) ; None : par défaut.
    disposition: dict | None = None

    def placement(self) -> dict:
        return normaliser_disposition(self.disposition)

    def lignes(self) -> list[str]:
        """La commission, la qualité, puis le nom du président s'il est désigné."""
        return [self.commission, self.qualite, *([self.nom] if self.nom else [])]


def commission_du_conseil(organisation: str) -> str:
    """« Commission Tableau du Conseil Provincial de Kinshasa »."""
    nom = (organisation or "").strip()
    if not nom:
        return "Commission Tableau"
    return f"Commission Tableau {'du' if nom.casefold().startswith('conseil ') else 'de'} {nom}"


def qualite_president(sexe: str | None) -> str:
    return {"M": "Président", "F": "Présidente"}.get(sexe or "", "Président(e)")


def sexe_normalise(valeur: str | None) -> str | None:
    v = (valeur or "").strip().upper()
    if v in {"M", "H", "MASCULIN", "HOMME"}:
        return "M"
    if v in {"F", "FEMININ", "FÉMININ", "FEMME"}:
        return "F"
    return None


async def _sexe_au_tableau(db: AsyncSession, organisation_id: int, matricule: str | None) -> str | None:
    """Le sexe que le Tableau connaît pour ce N° d'ordre : son dossier, sinon sa fiche
    du fichier des personnes physiques (un membre sans dossier analysé y figure aussi)."""
    numero = "".join((matricule or "").upper().split())
    if not numero:
        return None
    for modele, recent in (
        (TableauDossier, (TableauDossier.exercice.desc(), TableauDossier.id.desc())),
        (TableauPersonnePhysiqueSnapshot, (TableauPersonnePhysiqueSnapshot.date_situation.desc(), TableauPersonnePhysiqueSnapshot.id.desc())),
    ):
        valeurs = (await db.execute(
            select(modele.sexe)
            .where(
                modele.organisation_id == organisation_id,
                func.upper(func.replace(modele.numero_ordre, " ", "")) == numero,
                func.coalesce(modele.sexe, "") != "",
            )
            .order_by(*recent)
            .limit(1)
        )).scalars().all()
        sexe = sexe_normalise(valeurs[0]) if valeurs else None
        if sexe:
            return sexe
    return None


async def ligne_signature(db: AsyncSession, organisation_id: int) -> TableauSignatureConseil | None:
    return (await db.execute(
        select(TableauSignatureConseil).where(TableauSignatureConseil.organisation_id == organisation_id)
    )).scalar_one_or_none()


def _fichier_televerse(url: str | None) -> bytes | None:
    """Lit un fichier de `upload_dir` à partir de son URL /uploads/… ; rien hors du dossier."""
    url = (url or "").strip()
    if not url or not settings.upload_dir:
        return None
    rel = url.replace("/uploads/", "", 1).lstrip("/") if url.startswith("/uploads/") else url.lstrip("/")
    racine = os.path.abspath(settings.upload_dir)
    chemin = os.path.abspath(os.path.join(racine, rel))
    if not chemin.startswith(racine + os.sep) or not os.path.isfile(chemin):
        return None
    try:
        with open(chemin, "rb") as f:
            return f.read()
    except OSError:
        return None


async def sceau_institution(db: AsyncSession, organisation_id: int) -> bytes | None:
    """Le cachet des Paramètres d'impression : le sceau par défaut du Tableau."""
    url = (await db.execute(
        select(PrintSettings.stamp_url).where(PrintSettings.organisation_id == organisation_id).limit(1)
    )).scalar_one_or_none()
    return _fichier_televerse(url)


def preparer_image(contenu: bytes, genre: TypeImage) -> bytes:
    """PNG à fond transparent, recadré sur le tracé et réduit.

    Une signature photographiée ou scannée arrive sur fond blanc ou grisé : posée
    telle quelle, elle masquerait le texte et le sceau. Les pixels clairs
    deviennent transparents, les marges vides sont retirées.
    """
    from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError

    if not contenu:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Fichier vide.")
    if len(contenu) > TAILLE_MAX_ENVOI:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image trop lourde (4 Mo au plus).")
    try:
        image = Image.open(io.BytesIO(contenu))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Image illisible : PNG, JPEG ou WEBP attendu.")
    if image.format not in {"PNG", "JPEG", "WEBP"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Format non pris en charge : PNG, JPEG ou WEBP attendu.")
    image = ImageOps.exif_transpose(image).convert("RGBA")
    # Fond clair -> transparent. Le sceau garde un seuil plus haut : ses encres pâles comptent.
    seuil = 200 if genre == "signature" else 235
    gris = image.convert("L")
    alpha = image.getchannel("A")
    masque = gris.point(lambda v: 0 if v >= seuil else 255)
    image.putalpha(ImageChops.multiply(alpha, masque))
    cadre = image.getchannel("A").getbbox()
    if cadre is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="L'image paraît vide : aucun tracé détecté.")
    image = image.crop(cadre)
    image.thumbnail((COTE_MAX, COTE_MAX))
    sortie = io.BytesIO()
    image.save(sortie, format="PNG", optimize=True)
    return sortie.getvalue()


async def enregistrer_signature(
    db: AsyncSession, organisation_id: int, user_id, *, nom: str | None, qualite: str | None,
) -> None:
    ligne = await ligne_signature(db, organisation_id) or TableauSignatureConseil(organisation_id=organisation_id)
    ligne.signataire_nom = (nom or "").strip() or None
    ligne.signataire_qualite = (qualite or "").strip() or None
    ligne.modifie_par = user_id
    db.add(ligne)
    await db.flush()


async def enregistrer_disposition(db: AsyncSession, organisation_id: int, user_id, disposition: dict | None) -> None:
    """None revient à la disposition par défaut."""
    ligne = await ligne_signature(db, organisation_id) or TableauSignatureConseil(organisation_id=organisation_id)
    ligne.disposition = normaliser_disposition(disposition) if disposition is not None else None
    ligne.modifie_par = user_id
    db.add(ligne)
    await db.flush()


async def enregistrer_image(db: AsyncSession, organisation_id: int, user_id, genre: TypeImage, contenu: bytes | None) -> None:
    """`contenu` déjà préparé ; None retire l'image."""
    ligne = await ligne_signature(db, organisation_id) or TableauSignatureConseil(organisation_id=organisation_id)
    setattr(ligne, "signature_image" if genre == "signature" else "sceau_image", contenu)
    ligne.modifie_par = user_id
    db.add(ligne)
    await db.flush()


async def signature_calculee(db: AsyncSession, organisation_id: int, organisation: str) -> Signature:
    """Ce que dit la composition de la Commission Tableau, sans les valeurs saisies."""
    membres = (await db.execute(
        select(CommissionMember)
        .join(Service, Service.id == CommissionMember.service_id)
        .where(
            Service.organisation_id == organisation_id,
            func.lower(Service.libelle).like("%tableau%"),
            CommissionMember.role_type == CommissionRole.PRESIDENT,
        )
        .options(selectinload(CommissionMember.user), selectinload(CommissionMember.function))
        .order_by(CommissionMember.id)
    )).scalars().all()
    commission = commission_du_conseil(organisation)
    if not membres:
        return Signature(commission=commission, qualite=qualite_president(None))
    president = membres[0]
    fonction = (president.function.label if president.function is not None else "") or president.custom_title or ""
    sexe = (
        sexe_normalise(getattr(president.user, "sexe", None))
        or await _sexe_au_tableau(db, organisation_id, president.matricule)
        or ("F" if "présidente" in fonction.casefold() else None)
    )
    return Signature(commission=commission, qualite=qualite_president(sexe), nom=(president.full_name or "").strip() or None)


async def signature_commission(db: AsyncSession, organisation_id: int, organisation: str) -> Signature:
    """Signature de la Commission Tableau du conseil ; sans président désigné, la commission seule.

    Le nom et la qualité saisis dans « Signature et sceau » priment ; les images
    viennent du même écran, le sceau à défaut des Paramètres d'impression.
    """
    calculee = await signature_calculee(db, organisation_id, organisation)
    ligne = await ligne_signature(db, organisation_id)
    return Signature(
        commission=calculee.commission,
        qualite=(ligne.signataire_qualite if ligne and ligne.signataire_qualite else calculee.qualite),
        nom=(ligne.signataire_nom if ligne and ligne.signataire_nom else calculee.nom),
        image=ligne.signature_image if ligne else None,
        sceau=(ligne.sceau_image if ligne and ligne.sceau_image else None) or await sceau_institution(db, organisation_id),
        disposition=ligne.disposition if ligne else None,
    )


async def etat_signature(db: AsyncSession, organisation_id: int, organisation: str) -> dict:
    """Ce que l'écran affiche : les valeurs calculées, les valeurs saisies, les images présentes."""
    calculee = await signature_calculee(db, organisation_id, organisation)
    ligne = await ligne_signature(db, organisation_id)
    sceau_tableau = bool(ligne and ligne.sceau_image)
    return {
        "commission": calculee.commission,
        "nom_calcule": calculee.nom,
        "qualite_calculee": calculee.qualite,
        "signataire_nom": ligne.signataire_nom if ligne else None,
        "signataire_qualite": ligne.signataire_qualite if ligne else None,
        "a_signature": bool(ligne and ligne.signature_image),
        # « tableau » : propre au Tableau ; « institution » : repris des Paramètres ; None : aucun.
        "sceau_source": "tableau" if sceau_tableau else ("institution" if await sceau_institution(db, organisation_id) else None),
        "disposition": normaliser_disposition(ligne.disposition if ligne else None),
        "disposition_personnalisee": bool(ligne and ligne.disposition),
        "zone": {"largeur": ZONE_LARGEUR_MM, "hauteur": ZONE_HAUTEUR_MM},
        "largeurs": {genre: {"min": mini, "max": maxi} for genre, (mini, maxi) in LARGEURS_MM.items()},
        "updated_at": ligne.updated_at.isoformat() if ligne and ligne.updated_at else None,
    }
