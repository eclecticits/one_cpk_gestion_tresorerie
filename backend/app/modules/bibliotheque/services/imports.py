"""Import Excel en deux temps : un aperçu qui n'écrit rien au catalogue, puis une confirmation tout ou rien."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

from ..audit import journaliser
from ..erreurs import conflit, introuvable, invalide
from ..models import (
    ETATS, FORMATS, ORIGINES, BiblioConsultation, BiblioDomaine, BiblioEmplacement, BiblioExemplaire, BiblioImport,
    BiblioOuvrage, BiblioPret, BiblioRecolementLigne, BiblioReglages, BiblioReservation,
)
from . import calendrier, codes
from .reglages import initialiser, reserver_numeros

COLONNES = (
    "titre", "auteurs", "editeur", "annee", "edition", "isbn", "langue", "domaine", "format", "nb_exemplaires",
    "armoire", "etagere", "position", "etat", "date_acquisition", "origine", "prix", "devise", "pret_autorise",
)
OBLIGATOIRES = ("titre", "domaine")
TAILLE_MAX = 5 * 1024 * 1024
LIGNES_MAX = 5000
#: Un classeur de 5 Mo peut se déplier en gigaoctets : on refuse avant de l'ouvrir.
TAILLE_DEPLIEE_MAX = 100 * 1024 * 1024
EXEMPLAIRES_MAX = 100
TOTAL_EXEMPLAIRES_MAX = 20_000

NOUVEAU, AJOUTE, DOUBLON, ERREUR = "NOUVEAU", "EXEMPLAIRE_AJOUTE", "DOUBLON", "ERREUR"

EXEMPLES = (
    ("Audit et commissariat aux comptes", "MBAYE Keba ; NGOY Paul", "Éditions Droit et Gestion", 2021, "3e édition",
     "978-0-306-40615-7", "fr", "AUD", "PAPIER", 2, "A", "3", "12", "BON", "15/01/2026", "ACHAT", 45, "USD", "oui"),
)
AIDE = {
    "titre": "Obligatoire.",
    "auteurs": "NOM Prénom, séparés par un point-virgule. Le premier sert à la cote.",
    "annee": "Quatre chiffres.",
    "isbn": "10 ou 13 chiffres, tirets acceptés. Mettez la colonne au format Texte.",
    "langue": "fr par défaut.",
    "domaine": "Obligatoire : le code ou le libellé d'un domaine des réglages (CPT, AUD, FIS…).",
    "format": "PAPIER (par défaut) ou ELECTRONIQUE.",
    "nb_exemplaires": "1 par défaut, 100 au plus.",
    "armoire": "L'emplacement est créé s'il n'existe pas.",
    "etat": "NEUF, BON (par défaut), USAGE ou ABIME.",
    "date_acquisition": "jj/mm/aaaa.",
    "origine": "ACHAT (par défaut), DON ou AUTRE.",
    "prix": "Nombre, sans la devise.",
    "devise": "USD par défaut.",
    "pret_autorise": "oui (par défaut) ou non.",
}


# --- Modèle -------------------------------------------------------------------


def modele(domaines: list[tuple[str, str]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    classeur = Workbook()
    feuille = classeur.active
    feuille.title = "Livres"
    feuille.append([f"{c}*" if c in OBLIGATOIRES else c for c in COLONNES])
    for rang, colonne in enumerate(COLONNES, start=1):
        cellule = feuille.cell(1, rang)
        cellule.font = Font(bold=True, color="FFFFFF")
        cellule.fill = PatternFill("solid", fgColor="1F4E46")
        feuille.column_dimensions[get_column_letter(rang)].width = 34 if colonne in ("titre", "auteurs", "editeur") else 16
        if colonne == "isbn":
            for ligne in range(1, 1001):
                feuille.cell(ligne, rang).number_format = "@"
    feuille.freeze_panes = "A2"
    aide = classeur.create_sheet("Aide")
    aide.append(["Colonne", "Que mettre"])
    for colonne in COLONNES:
        aide.append([colonne, AIDE.get(colonne, "Facultatif.")])
    # L'exemple reste hors de l'onglet « Livres » : il serait importé comme un vrai livre.
    aide.append([])
    aide.append(["Exemple de ligne"])
    aide.append(COLONNES)
    for ligne in EXEMPLES:
        aide.append(ligne)
    aide.append([])
    aide.append(["Domaine", "Libellé"])
    for code, libelle in domaines:
        aide.append([code, libelle])
    for cellule in aide["A"]:
        cellule.font = Font(bold=True)
    for cellule in aide["B"]:
        cellule.alignment = Alignment(wrap_text=True, vertical="top")
    aide.column_dimensions["A"].width = 20
    aide.column_dimensions["B"].width = 90
    sortie = io.BytesIO()
    classeur.save(sortie)
    return sortie.getvalue()


# --- Lecture du fichier (fonctions pures) -------------------------------------


def _texte(valeur) -> str:
    if valeur is None:
        return ""
    if isinstance(valeur, float) and valeur.is_integer():
        valeur = int(valeur)
    return " ".join(str(valeur).split())


def lire_classeur(contenu: bytes) -> list[tuple[int, dict]]:
    """Lignes non vides du premier onglet : (numéro dans le fichier, valeurs brutes par colonne)."""
    from openpyxl import load_workbook

    try:
        with zipfile.ZipFile(io.BytesIO(contenu)) as archive:
            if sum(f.file_size for f in archive.infolist()) > TAILLE_DEPLIEE_MAX:
                raise invalide("FICHIER_TROP_LOURD", "Fichier trop volumineux une fois ouvert.")
        classeur = load_workbook(io.BytesIO(contenu), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
        raise invalide("FICHIER_ILLISIBLE", "Fichier illisible : un classeur .xlsx est attendu.") from exc
    try:
        rangees = classeur.worksheets[0].iter_rows(values_only=True)
        entete = next(rangees, None) or ()
        colonnes = ["_".join(codes.texte_simple(_texte(c)).rstrip("* ").split()) for c in entete]
        manquantes = [c for c in OBLIGATOIRES if c not in colonnes]
        if manquantes:
            raise invalide(
                "COLONNES_MANQUANTES", f"Colonne absente : {', '.join(manquantes)}. Partez du modèle à télécharger."
            )
        doubles = sorted({c for c in colonnes if c in COLONNES and colonnes.count(c) > 1})
        if doubles:
            raise invalide("COLONNES_EN_DOUBLE", f"Colonne présente deux fois : {', '.join(doubles)}.")
        lignes = []
        for numero, rangee in enumerate(rangees, start=2):
            brut = {c: v for c, v in zip(colonnes, rangee) if c in COLONNES}
            if not any(_texte(v) for v in brut.values()):
                continue
            if len(lignes) >= LIGNES_MAX:
                raise invalide("TROP_DE_LIGNES", f"Fichier trop long : {LIGNES_MAX} lignes au plus.")
            lignes.append((numero, brut))
        return lignes
    finally:
        classeur.close()


def _choix(valeur, admis: tuple[str, ...], defaut: str, nom: str) -> str:
    texte = codes.texte_simple(_texte(valeur)).upper()
    if not texte:
        return defaut
    if texte not in admis:
        raise ValueError(f"{nom} inconnu : « {_texte(valeur)} ». Attendu : {', '.join(admis)}.")
    return texte


def _entier(valeur, nom: str, minimum: int, maximum: int) -> int | None:
    texte = _texte(valeur)
    if not texte:
        return None
    if not re.fullmatch(r"\d+", texte) or not minimum <= int(texte) <= maximum:
        raise ValueError(f"{nom} invalide : « {texte} ».")
    return int(texte)


def _jour(valeur) -> str | None:
    if isinstance(valeur, datetime):
        return valeur.date().isoformat()
    if isinstance(valeur, date):
        return valeur.isoformat()
    texte = _texte(valeur)
    if not texte:
        return None
    for forme in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(texte, forme).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"Date d'acquisition invalide : « {texte} ». Attendu : jj/mm/aaaa.")


def _prix(valeur) -> str | None:
    texte = _texte(valeur).replace(" ", "").replace(",", ".")
    if not texte:
        return None
    try:
        montant = Decimal(texte).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"Prix invalide : « {_texte(valeur)} ».") from exc
    if not montant.is_finite() or not 0 <= montant < Decimal("1e12"):
        raise ValueError(f"Prix invalide : « {_texte(valeur)} ».")
    return str(montant)


def _court(valeur, nom: str, maximum: int) -> str:
    texte = _texte(valeur)
    if len(texte) > maximum:
        raise ValueError(f"{nom} trop long : {maximum} caractères au plus.")
    return texte


def lire_ligne(brut: dict, domaines: dict[str, int]) -> dict:
    """Valeurs normalisées, prêtes à enregistrer. ValueError avec un motif lisible."""
    titre = _court(brut.get("titre"), "Titre", 500)
    if not titre:
        raise ValueError("Titre manquant.")
    domaine = _texte(brut.get("domaine"))
    if not domaine:
        raise ValueError("Domaine manquant.")
    domaine_id = domaines.get(" ".join(codes.mots(domaine)))
    if domaine_id is None:
        raise ValueError(f"Domaine inconnu : « {domaine} ». Utilisez un code des réglages.")
    format_ = _choix(brut.get("format"), FORMATS, "PAPIER", "Format")
    armoire = _court(brut.get("armoire"), "Armoire", 50)
    etagere, position = _court(brut.get("etagere"), "Étagère", 50), _court(brut.get("position"), "Position", 50)
    if (etagere or position) and not armoire:
        raise ValueError("Étagère ou position sans armoire.")
    pret = codes.texte_simple(_texte(brut.get("pret_autorise")))
    if pret not in ("", "oui", "non", "o", "n", "1", "0", "vrai", "faux", "true", "false"):
        raise ValueError(f"Prêt autorisé : « oui » ou « non » attendu, pas « {pret} ».")
    devise = _texte(brut.get("devise")).upper() or "USD"
    if not re.fullmatch(r"[A-Z]{3}", devise):
        raise ValueError(f"Devise invalide : « {devise} ».")
    auteurs = [" ".join(a.split()) for a in _texte(brut.get("auteurs")).split(";") if a.strip()]
    if any(len(a) > 200 for a in auteurs) or len(auteurs) > 20:
        raise ValueError("Auteurs : 20 au plus, séparés par un point-virgule.")
    return {
        "titre": titre,
        "auteurs": auteurs,
        "editeur": _court(brut.get("editeur"), "Éditeur", 200) or None,
        "annee": _entier(brut.get("annee"), "Année", 1400, 2100),
        "edition": _court(brut.get("edition"), "Édition", 100) or None,
        "isbn13": codes.normaliser_isbn(_texte(brut.get("isbn"))),
        "langue": _court(brut.get("langue"), "Langue", 30) or "fr",
        "domaine_id": domaine_id,
        "format": format_,
        "nb_exemplaires": _entier(brut.get("nb_exemplaires"), "Nombre d'exemplaires", 1, EXEMPLAIRES_MAX) or 1,
        "armoire": armoire,
        "etagere": etagere,
        "position": position,
        "etat": _choix(brut.get("etat"), ETATS, "BON", "État"),
        "date_acquisition": _jour(brut.get("date_acquisition")),
        "origine": _choix(brut.get("origine"), ORIGINES, "ACHAT", "Origine"),
        "prix": _prix(brut.get("prix")),
        "devise": devise,
        "pret_autorise": pret not in ("non", "n", "0", "faux", "false"),
    }


def _signature(valeurs: dict) -> str:
    """Même contenu, même signature, même si Excel a réenregistré le fichier."""
    simple = {c: " ".join(codes.mots(v)) if isinstance(v, str) and c in ("titre", "editeur") else v for c, v in valeurs.items()}
    return hashlib.sha256(json.dumps(simple, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:32]


def _cle_ouvrage(titre: str, auteurs: list[str] | None, annee: int | None) -> str:
    premier = " ".join(sorted(codes.mots(auteurs[0]))) if auteurs else ""
    return f"{' '.join(codes.mots(titre))}|{premier}|{annee or ''}"


# --- Classement ---------------------------------------------------------------


async def _index_ouvrages(db: AsyncSession, organisation_id: int) -> tuple[dict[str, int], dict[str, int], dict[int, str]]:
    par_isbn, par_cle, titres = {}, {}, {}
    lignes = await db.execute(
        select(BiblioOuvrage.id, BiblioOuvrage.titre, BiblioOuvrage.auteurs, BiblioOuvrage.annee, BiblioOuvrage.isbn13)
        .where(BiblioOuvrage.organisation_id == organisation_id)
        .order_by(BiblioOuvrage.id)
    )
    for identifiant, titre, auteurs, annee, isbn13 in lignes.all():
        titres[identifiant] = titre
        if isbn13:
            par_isbn[isbn13] = identifiant
        par_cle.setdefault(_cle_ouvrage(titre, auteurs, annee), identifiant)
    return par_isbn, par_cle, titres


async def _deja_importees(db: AsyncSession, organisation_id: int) -> dict[str, str]:
    """Signature des lignes déjà entrées au catalogue, et le fichier d'où elles viennent."""
    signatures: dict[str, str] = {}
    imports = await db.execute(
        select(BiblioImport.nom_fichier, BiblioImport.lignes).where(
            BiblioImport.organisation_id == organisation_id, BiblioImport.statut == "CONFIRME"
        )
    )
    for nom, lignes in imports.all():
        for ligne in lignes:
            if ligne.get("signature") and ligne["statut"] in (NOUVEAU, AJOUTE):
                signatures.setdefault(ligne["signature"], nom)
    return signatures


async def _classer(db: AsyncSession, organisation_id: int, lues: list[dict]) -> list[dict]:
    """Classe des lignes déjà lues ({ligne, valeurs | erreur}). Ne lit que la base, n'écrit rien."""
    par_isbn, par_cle, titres = await _index_ouvrages(db, organisation_id)
    importees = await _deja_importees(db, organisation_id)
    dans_le_fichier: dict[str, int] = {}
    # Ouvrages que ce fichier créerait lui-même : clé -> ligne.
    crees: dict[str, int] = {}
    resultat = []
    for lue in lues:
        ligne = {"ligne": lue["ligne"], "titre": lue["titre"], "ouvrage_id": None, "rejoint": None}
        resultat.append(ligne)
        if lue.get("erreur"):
            ligne |= {"statut": ERREUR, "motif": lue["erreur"], "valeurs": None, "signature": None}
            continue
        valeurs = lue["valeurs"]
        signature = _signature(valeurs)
        ligne |= {"valeurs": valeurs, "signature": signature}
        isbn = f"isbn:{valeurs['isbn13']}" if valeurs["isbn13"] else None
        cle = _cle_ouvrage(valeurs["titre"], valeurs["auteurs"], valeurs["annee"])
        if signature in importees:
            ligne |= {"statut": DOUBLON, "motif": f"Déjà importée avec « {importees[signature]} »."}
            continue
        if signature in dans_le_fichier:
            ligne |= {"statut": DOUBLON, "motif": f"Identique à la ligne {dans_le_fichier[signature]}."}
            continue
        dans_le_fichier[signature] = lue["ligne"]
        # Par ISBN ; sinon par titre, auteur et année, mais jamais contre un autre ISBN.
        existant = par_isbn.get(valeurs["isbn13"]) if isbn else par_cle.get(cle)
        rejoint = crees.get(isbn) if isbn else crees.get(cle)
        nombre = valeurs["nb_exemplaires"]
        pluriel = "s" if nombre > 1 else ""
        if existant is not None:
            ligne |= {
                "statut": AJOUTE, "ouvrage_id": existant,
                "motif": f"« {titres[existant]} » est déjà au catalogue : {nombre} exemplaire{pluriel} en plus.",
            }
        elif rejoint is not None:
            ligne |= {
                "statut": AJOUTE, "rejoint": rejoint,
                "motif": f"Même ouvrage que la ligne {rejoint} : {nombre} exemplaire{pluriel} en plus.",
            }
        else:
            ligne |= {"statut": NOUVEAU, "motif": f"Nouvel ouvrage, {nombre} exemplaire{pluriel}."}
            if isbn:
                crees[isbn] = lue["ligne"]
            crees.setdefault(cle, lue["ligne"])
    return resultat


def resume(lignes: list[dict]) -> dict:
    compte = {statut: sum(l["statut"] == statut for l in lignes) for statut in (NOUVEAU, AJOUTE, DOUBLON, ERREUR)}
    return {
        **compte,
        "exemplaires": sum(l["valeurs"]["nb_exemplaires"] for l in lignes if l["statut"] in (NOUVEAU, AJOUTE)),
    }


# --- Opérations ---------------------------------------------------------------


async def trouver(db: AsyncSession, organisation_id: int, import_id: int, *, verrouiller: bool = False) -> BiblioImport:
    requete = select(BiblioImport).where(BiblioImport.id == import_id, BiblioImport.organisation_id == organisation_id)
    if verrouiller:
        requete = requete.with_for_update()
    trouve = await db.scalar(requete.execution_options(populate_existing=True))
    if trouve is None:
        raise introuvable("Import")
    return trouve


async def apercu(db: AsyncSession, organisation_id: int, user: User, nom_fichier: str, contenu: bytes) -> BiblioImport:
    """Classe chaque ligne. N'écrit ni ouvrage ni exemplaire : seulement l'aperçu lui-même."""
    if len(contenu) > TAILLE_MAX:
        raise invalide("FICHIER_TROP_LOURD", "Fichier trop lourd : 5 Mo au plus.")
    if not nom_fichier.lower().endswith(".xlsx"):
        raise invalide("FICHIER_ILLISIBLE", "Un classeur .xlsx est attendu.")
    await initialiser(db, organisation_id)
    domaines: dict[str, int] = {}
    for d in await db.scalars(
        select(BiblioDomaine).where(BiblioDomaine.organisation_id == organisation_id, BiblioDomaine.actif.is_(True))
    ):
        domaines[" ".join(codes.mots(d.libelle))] = d.id
        domaines[" ".join(codes.mots(d.code))] = d.id

    def lire() -> list[dict]:
        lues = []
        for numero, brut in lire_classeur(contenu):
            lue = {"ligne": numero, "titre": _texte(brut.get("titre"))[:200]}
            try:
                lue["valeurs"] = lire_ligne(brut, domaines)
            except ValueError as exc:
                lue["erreur"] = str(exc)
            lues.append(lue)
        return lues

    lues = await run_in_threadpool(lire)
    if not lues:
        raise invalide("FICHIER_VIDE", "Le fichier ne contient aucune ligne.")
    if sum(l["valeurs"]["nb_exemplaires"] for l in lues if l.get("valeurs")) > TOTAL_EXEMPLAIRES_MAX:
        raise invalide("TROP_D_EXEMPLAIRES", f"Trop d'exemplaires en une fois : {TOTAL_EXEMPLAIRES_MAX} au plus.")
    enregistre = BiblioImport(
        organisation_id=organisation_id, nom_fichier=nom_fichier[:255], empreinte=hashlib.sha256(contenu).hexdigest(),
        lignes=await _classer(db, organisation_id, lues), cree_par=user.id,
    )
    db.add(enregistre)
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="import.apercu", target_type="import",
        target_id=enregistre.id, details=resume(enregistre.lignes),
    )
    await db.commit()
    return enregistre


async def _emplacements(db: AsyncSession, organisation_id: int, lignes: list[dict]) -> dict[tuple[str, str, str], int]:
    """Les emplacements cités, créés au besoin."""
    connus = {
        (e.armoire.lower(), e.etagere.lower(), e.position.lower()): e.id
        for e in await db.scalars(select(BiblioEmplacement).where(BiblioEmplacement.organisation_id == organisation_id))
    }
    for ligne in lignes:
        v = ligne["valeurs"]
        cle = (v["armoire"].lower(), v["etagere"].lower(), v["position"].lower())
        if v["armoire"] and cle not in connus:
            nouveau = BiblioEmplacement(
                organisation_id=organisation_id, armoire=v["armoire"], etagere=v["etagere"], position=v["position"]
            )
            db.add(nouveau)
            await db.flush()
            connus[cle] = nouveau.id
    return connus


async def confirmer(
    db: AsyncSession, organisation_id: int, user: User, import_id: int, *, exclure_erreurs: bool
) -> tuple[BiblioImport, list[int]]:
    """Tout ou rien, dans une transaction. Le classement est refait : le catalogue a pu changer depuis l'aperçu."""
    # Un seul import à la fois : la ligne des réglages sert de verrou, et tient la numérotation.
    await db.execute(select(BiblioReglages.id).where(BiblioReglages.organisation_id == organisation_id).with_for_update())
    enregistre = await trouver(db, organisation_id, import_id, verrouiller=True)
    if enregistre.statut != "APERCU":
        raise conflit("IMPORT_DEJA_TRAITE", "Cet import a déjà été confirmé ou annulé.")
    anciennes = enregistre.lignes
    lignes = await _classer(
        db, organisation_id,
        [
            {"ligne": l["ligne"], "titre": l["titre"], "valeurs": l["valeurs"],
             "erreur": l["motif"] if l["statut"] == ERREUR else None}
            for l in anciennes
        ],
    )
    if [(l["statut"], l["ouvrage_id"]) for l in lignes] != [(l["statut"], l["ouvrage_id"]) for l in anciennes]:
        raise conflit("APERCU_PERIME", "Le catalogue a changé depuis l'aperçu : relancez l'aperçu avant de confirmer.")
    erreurs = sum(l["statut"] == ERREUR for l in lignes)
    if erreurs and not exclure_erreurs:
        raise conflit("LIGNES_EN_ERREUR", f"{erreurs} ligne(s) en erreur : corrigez le fichier, ou confirmez sans elles.")
    a_creer = [l for l in lignes if l["statut"] in (NOUVEAU, AJOUTE)]
    if not a_creer:
        raise conflit("RIEN_A_IMPORTER", "Aucune ligne à importer.")

    domaines = dict(
        (
            await db.execute(
                select(BiblioDomaine.id, BiblioDomaine.code).where(BiblioDomaine.organisation_id == organisation_id)
            )
        ).all()
    )
    emplacements = await _emplacements(db, organisation_id, a_creer)
    par_ligne: dict[int, BiblioOuvrage] = {}
    for ligne in a_creer:
        if ligne["statut"] != NOUVEAU:
            continue
        v = ligne["valeurs"]
        ouvrage = BiblioOuvrage(
            organisation_id=organisation_id, source_notice="IMPORT",
            recherche=codes.texte_recherche(v["titre"], *v["auteurs"], v["editeur"]),
            **{c: v[c] for c in ("titre", "auteurs", "editeur", "annee", "edition", "isbn13", "langue", "domaine_id", "format")},
        )
        par_ligne[ligne["ligne"]] = ouvrage
    db.add_all(par_ligne.values())
    await db.flush()
    existants = {
        o.id: o
        for o in await db.scalars(
            select(BiblioOuvrage).where(
                BiblioOuvrage.organisation_id == organisation_id,
                BiblioOuvrage.id.in_({l["ouvrage_id"] for l in a_creer if l["ouvrage_id"]}),
            )
        )
    }
    numero = await reserver_numeros(db, organisation_id, sum(l["valeurs"]["nb_exemplaires"] for l in a_creer))
    exemplaires, premiers = [], set()
    for ligne in a_creer:
        v = ligne["valeurs"]
        if ligne["ouvrage_id"]:
            ouvrage = existants[ligne["ouvrage_id"]]
            premiers.add(ouvrage.id)
        else:
            ouvrage = par_ligne[ligne["rejoint"] or ligne["ligne"]]
            ligne["cree"] = ligne["statut"] == NOUVEAU
        ligne["ouvrage_id"] = ouvrage.id
        cote = codes.proposer_cote(domaines[ouvrage.domaine_id], ouvrage.auteurs, ouvrage.titre, ouvrage.annee)
        for _ in range(v["nb_exemplaires"]):
            exemplaires.append(
                BiblioExemplaire(
                    organisation_id=organisation_id, ouvrage_id=ouvrage.id, import_id=import_id,
                    code_inventaire=codes.code_inventaire(numero), jeton=codes.nouveau_jeton(), cote=cote,
                    emplacement_id=emplacements.get((v["armoire"].lower(), v["etagere"].lower(), v["position"].lower())),
                    etat=v["etat"], pret_autorise=v["pret_autorise"], origine=v["origine"], devise=v["devise"],
                    date_acquisition=date.fromisoformat(v["date_acquisition"]) if v["date_acquisition"] else None,
                    prix=Decimal(v["prix"]) if v["prix"] else None,
                )
            )
            numero += 1
    db.add_all(exemplaires)
    enregistre.lignes = lignes
    enregistre.statut = "CONFIRME"
    enregistre.confirme_le = calendrier.maintenant()
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="import.confirmer", target_type="import",
        target_id=import_id, details=resume(lignes),
    )
    # Des lecteurs attendaient peut-être ces ouvrages.
    from .reservations import servir_file

    servies: list[int] = []
    for ouvrage_id in sorted(premiers):
        servies += await servir_file(db, organisation_id, ouvrage_id)
    await db.commit()
    return await trouver(db, organisation_id, import_id), servies


async def annuler(db: AsyncSession, organisation_id: int, user: User, import_id: int) -> BiblioImport:
    """Retire ce que l'import a créé, tant que rien n'a servi."""
    enregistre = await trouver(db, organisation_id, import_id, verrouiller=True)
    if enregistre.statut == "ANNULE":
        raise conflit("IMPORT_DEJA_TRAITE", "Cet import est déjà annulé.")
    if enregistre.statut == "CONFIRME":
        exemplaires = list(
            await db.scalars(
                select(BiblioExemplaire.id)
                .where(BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.import_id == import_id)
                .order_by(BiblioExemplaire.id)
                .with_for_update()
            )
        )
        for modele, motif in (
            (BiblioPret, "a déjà été prêté"),
            (BiblioConsultation, "a déjà été consulté"),
            (BiblioRecolementLigne, "figure dans un récolement"),
            (BiblioReservation, "est mis de côté pour un lecteur"),
        ):
            sert = await db.scalar(
                select(modele.id)
                .where(modele.organisation_id == organisation_id, modele.exemplaire_id.in_(exemplaires))
                .limit(1)
            )
            if sert is not None:
                raise conflit("IMPORT_UTILISE", f"Annulation impossible : un exemplaire de cet import {motif}.")
        await db.execute(
            delete(BiblioExemplaire)
            .where(BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.import_id == import_id)
            .execution_options(synchronize_session=False)
        )
        crees = [l["ouvrage_id"] for l in enregistre.lignes if l.get("cree")]
        # Un ouvrage reçu par l'import mais complété depuis (exemplaire, réservation) reste au catalogue.
        await db.execute(
            delete(BiblioOuvrage)
            .where(
                BiblioOuvrage.organisation_id == organisation_id,
                BiblioOuvrage.id.in_(crees),
                ~select(BiblioExemplaire.id).where(BiblioExemplaire.ouvrage_id == BiblioOuvrage.id).exists(),
                ~select(BiblioReservation.id).where(BiblioReservation.ouvrage_id == BiblioOuvrage.id).exists(),
            )
            .execution_options(synchronize_session=False)
        )
    enregistre.statut = "ANNULE"
    enregistre.annule_le = calendrier.maintenant()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="import.annuler", target_type="import",
        target_id=import_id,
    )
    await db.commit()
    return await trouver(db, organisation_id, import_id)
