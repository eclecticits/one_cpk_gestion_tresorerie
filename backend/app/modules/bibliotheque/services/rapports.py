"""Rapports PDF et Excel, indicateurs, aide au retrait."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..erreurs import invalide
from ..models import (
    BiblioConsultation, BiblioExemplaire, BiblioLecteur, BiblioOuvrage, BiblioPret, BiblioReservation, BiblioVisite,
)
from . import calendrier, codes, lecteurs, prets, visites
from .conservation import limite
from .documents import Document, classeur, identite, jour
from .reglages import lire_reglages

TYPES = ("inventaire", "prets", "retards", "visites", "activite")
LIBELLES_STATUT = {
    "EN_SERVICE": "En service", "EN_REPARATION": "En réparation", "PERDU": "Perdu", "RETIRE": "Retiré",
    "EN_COURS": "En cours", "RENDU": "Rendu", "LITIGE": "En litige",
}
LIBELLES_ETAT = {"NEUF": "Neuf", "BON": "Bon", "USAGE": "Usagé", "ABIME": "Abîmé"}
LIBELLES_PROFIL = {"EXPERT": "Expert-comptable", "STAGIAIRE": "Stagiaire", "IMPETRANT": "Impétrant"}
LIBELLES_VISITE = {
    "LECTURE": "Lecture", "EMPRUNT": "Emprunt", "RETOUR": "Retour", "ORDINATEUR": "Ordinateur", "AUTRE": "Autre",
}
MOIS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")
JAMAIS_UTILISES_MAX = 200


def periode(du: date | None, au: date | None) -> tuple[date, date]:
    """Par défaut, les douze derniers mois, mois en cours compris."""
    au = au or calendrier.jour_local(calendrier.maintenant())
    if du is None:
        total = au.year * 12 + au.month - 1 - 11
        du = date(total // 12, total % 12 + 1, 1)
    if du > au:
        raise invalide("PERIODE_INVALIDE", "La date de début doit précéder la date de fin.")
    if (au - du).days > 366 * 10:
        raise invalide("PERIODE_TROP_LONGUE", "Période trop longue : dix ans au plus.")
    return du, au


def _mois(du: date, au: date) -> list[str]:
    premier, dernier = du.year * 12 + du.month - 1, au.year * 12 + au.month - 1
    return [f"{t // 12}-{t % 12 + 1:02d}" for t in range(premier, dernier + 1)]


async def _par_mois(db: AsyncSession, modele, colonne, organisation_id: int, bornes: tuple[datetime, datetime]) -> dict[str, int]:
    mois = func.to_char(func.timezone("Africa/Kinshasa", colonne), "YYYY-MM").label("mois")
    lignes = await db.execute(
        select(mois, func.count(modele.id))
        .where(modele.organisation_id == organisation_id, colonne.between(*bornes))
        .group_by(mois)
    )
    return dict(lignes.all())


def _part(nombre: int, total: int) -> float | None:
    return round(100 * nombre / total, 1) if total else None


async def indicateurs(db: AsyncSession, organisation_id: int, du: date, au: date) -> dict:
    bornes = (calendrier.debut_de_journee(du), calendrier.fin_de_journee(au))
    sortis = and_(BiblioPret.organisation_id == organisation_id, BiblioPret.sorti_le.between(*bornes))
    prets_mois = await _par_mois(db, BiblioPret, BiblioPret.sorti_le, organisation_id, bornes)
    visites_mois = await _par_mois(db, BiblioVisite, BiblioVisite.visite_le, organisation_id, bornes)
    consultations = await db.scalar(
        select(func.count(BiblioConsultation.id)).where(
            BiblioConsultation.organisation_id == organisation_id, BiblioConsultation.consulte_le.between(*bornes)
        )
    )
    empruntables = set(
        await db.scalars(
            select(BiblioExemplaire.id)
            .join(BiblioOuvrage, BiblioOuvrage.id == BiblioExemplaire.ouvrage_id)
            .where(
                BiblioExemplaire.organisation_id == organisation_id, BiblioExemplaire.statut == "EN_SERVICE",
                BiblioExemplaire.pret_autorise.is_(True), BiblioOuvrage.type_ouvrage != "REFERENCE",
                BiblioOuvrage.format == "PAPIER",
            )
        )
    )
    sortis_ids = set(await db.scalars(select(BiblioPret.exemplaire_id).where(sortis).distinct()))
    actifs, anonymes = (
        await db.execute(
            select(
                func.count(func.distinct(BiblioPret.lecteur_id)).filter(BiblioLecteur.anonymise_le.is_(None)),
                func.count(BiblioPret.id).filter(BiblioLecteur.anonymise_le.is_not(None)),
            )
            .select_from(BiblioPret)
            .join(BiblioLecteur, BiblioLecteur.id == BiblioPret.lecteur_id)
            .where(sortis)
        )
    ).one()
    retours = (
        await db.execute(
            select(func.count(BiblioPret.id), func.count(BiblioPret.id).filter(BiblioPret.rendu_le > BiblioPret.echeance))
            .where(BiblioPret.organisation_id == organisation_id, BiblioPret.rendu_le.between(*bornes))
        )
    ).one()
    demandes: Counter[int] = Counter()
    for requete in (
        select(BiblioExemplaire.ouvrage_id, func.count(BiblioPret.id))
        .join(BiblioPret, BiblioPret.exemplaire_id == BiblioExemplaire.id).where(sortis).group_by(BiblioExemplaire.ouvrage_id),
        # Un livre très attendu est demandé, même s'il sort peu.
        select(BiblioReservation.ouvrage_id, func.count(BiblioReservation.id)).where(
            BiblioReservation.organisation_id == organisation_id, BiblioReservation.created_at.between(*bornes),
            BiblioReservation.statut != "HONOREE",
        ).group_by(BiblioReservation.ouvrage_id),
    ):
        for ouvrage_id, nombre in (await db.execute(requete)).all():
            demandes[ouvrage_id] += nombre
    meilleurs = demandes.most_common(20)
    titres = dict(
        (
            await db.execute(
                select(BiblioOuvrage.id, BiblioOuvrage.titre).where(
                    BiblioOuvrage.organisation_id == organisation_id, BiblioOuvrage.id.in_([i for i, _ in meilleurs])
                )
            )
        ).all()
    ) if meilleurs else {}
    utilise = (
        select(BiblioExemplaire.id)
        .where(
            BiblioExemplaire.ouvrage_id == BiblioOuvrage.id,
            BiblioExemplaire.id.in_(select(BiblioPret.exemplaire_id).where(BiblioPret.organisation_id == organisation_id))
            | BiblioExemplaire.id.in_(
                select(BiblioConsultation.exemplaire_id).where(BiblioConsultation.organisation_id == organisation_id)
            ),
        )
        .correlate(BiblioOuvrage)
        .exists()
    )
    present = (
        select(BiblioExemplaire.id)
        .where(BiblioExemplaire.ouvrage_id == BiblioOuvrage.id, BiblioExemplaire.statut != "RETIRE")
        .correlate(BiblioOuvrage)
        .exists()
    )
    jamais = (BiblioOuvrage.organisation_id == organisation_id, BiblioOuvrage.format == "PAPIER", present, ~utilise)
    nb_jamais = await db.scalar(select(func.count(BiblioOuvrage.id)).where(*jamais))
    liste_jamais = (
        await db.execute(
            select(BiblioOuvrage.id, BiblioOuvrage.titre, BiblioOuvrage.annee).where(*jamais)
            .order_by(BiblioOuvrage.titre, BiblioOuvrage.id).limit(JAMAIS_UTILISES_MAX)
        )
    ).all()
    mois = _mois(du, au)
    nb_prets = sum(prets_mois.values())
    return {
        "du": du,
        "au": au,
        "par_mois": [{"mois": m, "prets": prets_mois.get(m, 0), "visites": visites_mois.get(m, 0)} for m in mois],
        "prets": nb_prets,
        "visites": sum(visites_mois.values()),
        "consultations": int(consultations or 0),
        "lecteurs_actifs": actifs,
        # Au-delà de la durée de conservation, on ne sait plus distinguer les personnes.
        "lecteurs_actifs_partiel": bool(anonymes),
        "exemplaires_empruntables": len(empruntables),
        "rotation": round(nb_prets / len(empruntables), 2) if empruntables else None,
        "part_fonds_sorti": _part(len(sortis_ids & empruntables), len(empruntables)),
        "retours": retours[0],
        "part_retours_en_retard": _part(retours[1], retours[0]),
        "plus_demandes": [{"id": i, "titre": titres[i], "demandes": n} for i, n in meilleurs if i in titres],
        "jamais_utilises": [{"id": i, "titre": t, "annee": a} for i, t, a in liste_jamais],
        "nb_jamais_utilises": int(nb_jamais or 0),
    }


# --- Rapports -----------------------------------------------------------------


async def _inventaire(db: AsyncSession, organisation_id: int):
    lignes = await db.scalars(
        select(BiblioExemplaire)
        .where(BiblioExemplaire.organisation_id == organisation_id)
        .options(
            selectinload(BiblioExemplaire.ouvrage).selectinload(BiblioOuvrage.domaine),
            selectinload(BiblioExemplaire.emplacement),
        )
        .order_by(BiblioExemplaire.code_inventaire)
    )
    colonnes = (
        ("Code", 1.1), ("Cote", 1.4), ("Titre", 3.6), ("Auteurs", 2.2), ("Année", 0.7), ("Domaine", 1.8),
        ("Emplacement", 1.9), ("Statut", 1.1), ("État", 0.8), ("Acquis le", 1), ("Prix", 0.9), ("Devise", 0.7),
    )
    return colonnes, [
        (
            e.code_inventaire, e.cote, e.ouvrage.titre, " ; ".join(e.ouvrage.auteurs or []), e.ouvrage.annee,
            e.ouvrage.domaine.libelle, e.emplacement.libelle if e.emplacement else None, LIBELLES_STATUT[e.statut],
            LIBELLES_ETAT[e.etat], e.date_acquisition, e.prix, e.devise if e.prix is not None else None,
        )
        for e in lignes
    ]


def _identite_lecteur(lecteur: BiblioLecteur) -> tuple[str, str | None, str]:
    return (
        lecteurs.nom_de(lecteur), lecteur.expert.numero_ordre if lecteur.expert else None, LIBELLES_PROFIL[lecteur.profil],
    )


async def _prets(db: AsyncSession, organisation_id: int, du: date, au: date):
    lignes, _ = await prets.lister(db, organisation_id, du=du, au=au, limit=None)
    colonnes = (
        ("Bon", 1.5), ("Code", 1.1), ("Titre", 3.2), ("Lecteur", 2.2), ("N° d'ordre", 1.1), ("Profil", 1.2),
        ("Sorti le", 1), ("À rendre le", 1), ("Rendu le", 1), ("Statut", 0.9), ("Retard (j)", 0.8),
    )
    return colonnes, [
        (
            p.numero_bon, p.exemplaire.code_inventaire, p.exemplaire.ouvrage.titre, *_identite_lecteur(p.lecteur),
            calendrier.jour_local(p.sorti_le), calendrier.jour_local(p.echeance),
            calendrier.jour_local(p.rendu_le) if p.rendu_le else None, LIBELLES_STATUT[p.statut],
            prets.jours_de_retard(p) or None,
        )
        for p in lignes
    ]


async def _retards(db: AsyncSession, organisation_id: int):
    lignes, _ = await prets.lister(db, organisation_id, retard=True, limit=None)
    colonnes = (
        ("Lecteur", 2.3), ("N° d'ordre", 1.1), ("Profil", 1.2), ("Téléphone", 1.4), ("E-mail", 2.2), ("Code", 1.1),
        ("Titre", 3.2), ("À rendre le", 1), ("Retard (j)", 0.8),
    )
    return colonnes, [
        (
            *_identite_lecteur(p.lecteur), lecteurs.telephone_de(p.lecteur), lecteurs.email_de(p.lecteur),
            p.exemplaire.code_inventaire, p.exemplaire.ouvrage.titre, calendrier.jour_local(p.echeance),
            prets.jours_de_retard(p),
        )
        for p in lignes
    ]


async def _visites(db: AsyncSession, organisation_id: int, du: date, au: date):
    lignes, _ = await visites.lister(db, organisation_id, du=du, au=au, limit=None)
    colonnes = (
        ("Date", 1), ("Heure", 0.7), ("Visiteur", 2.6), ("N° d'ordre", 1.2), ("Profil", 1.3), ("Motif", 1.2), ("À vérifier", 0.8),
    )
    return colonnes, [
        (
            calendrier.jour_local(v.visite_le), v.visite_le.astimezone(calendrier.FUSEAU).strftime("%H:%M"),
            *(_identite_lecteur(v.lecteur) if v.lecteur else (v.identifiant_saisi or "Non précisé", None, None)),
            LIBELLES_VISITE[v.motif], v.a_verifier,
        )
        for v in lignes
    ]


def _nombre(valeur: float | None, suffixe: str = "") -> str:
    return "Sans objet" if valeur is None else f"{valeur:g}{suffixe}".replace(".", ",")


async def generer(
    db: AsyncSession, organisation_id: int, type_: str, format_: str, du: date | None, au: date | None
) -> tuple[bytes, str]:
    """Contenu et nom du fichier."""
    from fastapi.concurrency import run_in_threadpool

    du, au = periode(du, au)
    aujourd_hui = calendrier.jour_local(calendrier.maintenant())
    sur_la_periode = f"Du {jour(du)} au {jour(au)}"
    titres = {
        "inventaire": ("Inventaire de la bibliothèque", f"Au {jour(aujourd_hui)}"),
        "prets": ("Registre des prêts", sur_la_periode),
        "retards": ("Livres en retard", f"Au {jour(aujourd_hui)}"),
        "visites": ("Registre des visites", sur_la_periode),
        "activite": ("Rapport d'activité de la bibliothèque", sur_la_periode),
    }
    titre, sous_titre = titres[type_]
    en_tete = await identite(db, organisation_id)
    nom = f"bibliotheque_{type_}_{aujourd_hui:%Y%m%d}.{format_}"
    if type_ == "activite":
        i = await indicateurs(db, organisation_id, du, au)
        resume = [
            ("Prêts", i["prets"]),
            ("Visites", i["visites"]),
            ("Consultations sur place", i["consultations"]),
            (
                "Lecteurs actifs (au moins un prêt)",
                f"{i['lecteurs_actifs']} ou plus (données anciennes anonymes)" if i["lecteurs_actifs_partiel"] else i["lecteurs_actifs"],
            ),
            ("Exemplaires empruntables", i["exemplaires_empruntables"]),
            ("Taux de rotation (prêts par exemplaire)", _nombre(i["rotation"])),
            ("Part du fonds sortie au moins une fois", _nombre(i["part_fonds_sorti"], " %")),
            ("Part des retours en retard", _nombre(i["part_retours_en_retard"], " %")),
            ("Ouvrages jamais utilisés", i["nb_jamais_utilises"]),
        ]
        mois = [(f"{MOIS[int(m['mois'][5:]) - 1]} {m['mois'][:4]}", m["prets"], m["visites"]) for m in i["par_mois"]]
        demandes = [(d["titre"], d["demandes"]) for d in i["plus_demandes"]]
        jamais = [(d["titre"], d["annee"]) for d in i["jamais_utilises"]]

        def fabriquer() -> bytes:
            if format_ == "xlsx":
                return classeur((
                    ("Indicateurs", ("Indicateur", "Valeur"), resume), ("Par mois", ("Mois", "Prêts", "Visites"), mois),
                    ("Plus demandés", ("Titre", "Demandes"), demandes), ("Jamais utilisés", ("Titre", "Année"), jamais),
                ))
            document = Document(titre, sous_titre, en_tete)
            document.intertitre("Indicateurs")
            document.tableau((("Indicateur", 3), ("Valeur", 2)), resume)
            document.intertitre("Prêts et visites par mois")
            document.tableau((("Mois", 2), ("Prêts", 1), ("Visites", 1)), mois)
            document.intertitre("Les 20 ouvrages les plus demandés")
            document.tableau((("Titre", 5), ("Demandes", 1)), demandes, "Aucune demande sur la période.")
            document.intertitre(f"Ouvrages jamais utilisés ({i['nb_jamais_utilises']})")
            document.tableau((("Titre", 5), ("Année", 1)), jamais, "Tous les ouvrages ont servi au moins une fois.")
            if i["nb_jamais_utilises"] > len(jamais):
                document.paragraphe(f"Les {len(jamais)} premiers par ordre alphabétique.", document.gris)
            return document.octets()

        return await run_in_threadpool(fabriquer), nom

    if type_ == "inventaire":
        colonnes, lignes = await _inventaire(db, organisation_id)
    elif type_ == "prets":
        colonnes, lignes = await _prets(db, organisation_id, du, au)
    elif type_ == "retards":
        colonnes, lignes = await _retards(db, organisation_id)
    else:
        colonnes, lignes = await _visites(db, organisation_id, du, au)

    def fabriquer_liste() -> bytes:
        if format_ == "xlsx":
            return classeur(((titre, [libelle for libelle, _ in colonnes], lignes),))
        document = Document(titre, f"{sous_titre}\n{len(lignes)} ligne(s)", en_tete, paysage=True)
        document.tableau(colonnes, lignes)
        return document.octets()

    return await run_in_threadpool(fabriquer_liste), nom


# --- Aide au retrait ----------------------------------------------------------


async def a_retirer(db: AsyncSession, organisation_id: int) -> list[dict]:
    """Exemplaires à examiner : jamais sortis depuis N années, abîmés, ou dépassés par une édition plus récente."""
    reglages = await lire_reglages(db, organisation_id)
    depuis = limite(calendrier.maintenant(), 12 * reglages.annees_sans_pret)
    exemplaires = list(
        await db.scalars(
            select(BiblioExemplaire)
            .join(BiblioOuvrage, BiblioOuvrage.id == BiblioExemplaire.ouvrage_id)
            .where(
                BiblioExemplaire.organisation_id == organisation_id,
                BiblioExemplaire.statut.in_(("EN_SERVICE", "EN_REPARATION")), BiblioOuvrage.format == "PAPIER",
            )
            .options(selectinload(BiblioExemplaire.ouvrage), selectinload(BiblioExemplaire.emplacement))
            .order_by(BiblioExemplaire.code_inventaire)
        )
    )
    usages: dict[int, datetime] = {}
    for modele, colonne in ((BiblioPret, BiblioPret.sorti_le), (BiblioConsultation, BiblioConsultation.consulte_le)):
        for exemplaire_id, dernier in (
            await db.execute(
                select(modele.exemplaire_id, func.max(colonne)).where(modele.organisation_id == organisation_id)
                .group_by(modele.exemplaire_id)
            )
        ).all():
            usages[exemplaire_id] = max(dernier, usages.get(exemplaire_id, dernier))
    ouverts = set(
        await db.scalars(
            select(BiblioPret.exemplaire_id).where(
                BiblioPret.organisation_id == organisation_id, BiblioPret.statut.in_(("EN_COURS", "LITIGE"))
            )
        )
    )

    def oeuvre(ouvrage: BiblioOuvrage) -> tuple:
        premier = tuple(sorted(codes.mots(ouvrage.auteurs[0]))) if ouvrage.auteurs else ()
        return " ".join(codes.mots(ouvrage.titre)), premier

    editions: dict[tuple, int] = defaultdict(int)
    for e in exemplaires:
        cle = oeuvre(e.ouvrage)
        editions[cle] = max(editions[cle], e.ouvrage.annee or 0)
    proposes = []
    for e in exemplaires:
        if e.id in ouverts:
            continue
        motifs = []
        dernier = usages.get(e.id)
        # On compte depuis l'enregistrement ici : les prêts d'avant le logiciel ne sont pas connus.
        if (dernier or e.created_at) < depuis:
            motifs.append("SANS_PRET")
        if e.etat == "ABIME":
            motifs.append("ABIME")
        if e.ouvrage.annee and editions[oeuvre(e.ouvrage)] > e.ouvrage.annee:
            motifs.append("EDITION_DEPASSEE")
        if motifs:
            proposes.append({"exemplaire": e, "motifs": motifs, "dernier_usage": dernier})
    # Les plus évidents d'abord.
    return sorted(proposes, key=lambda p: (-len(p["motifs"]), p["exemplaire"].code_inventaire))


# --- Bon de sortie-retour -----------------------------------------------------


async def bon(db: AsyncSession, organisation_id: int, numero: str) -> Document:
    lignes = await prets.lire_bon(db, organisation_id, numero)
    premier = lignes[0]
    nom, numero_ordre, profil = _identite_lecteur(premier.lecteur)
    document = Document(
        f"Bon de sortie-retour {numero}", f"Établi le {jour(premier.sorti_le, heure=True)}", await identite(db, organisation_id)
    )
    document.paragraphe(f"Lecteur : {nom}{f' (n° {numero_ordre})' if numero_ordre else ''}, {profil.lower()}")
    contact = " · ".join(c for c in (lecteurs.telephone_de(premier.lecteur), lecteurs.email_de(premier.lecteur)) if c)
    if contact:
        document.paragraphe(f"Contact : {contact}")
    document.espace(4)
    document.tableau(
        (("Code", 1.1), ("Titre", 3.8), ("Cote", 1.4), ("État à la sortie", 1.1), ("À rendre le", 1.1), ("Rendu le", 1.1), ("État au retour", 1.1)),
        [
            (
                p.exemplaire.code_inventaire, p.exemplaire.ouvrage.titre, p.exemplaire.cote, LIBELLES_ETAT[p.etat_sortie],
                calendrier.jour_local(p.echeance), calendrier.jour_local(p.rendu_le) if p.rendu_le else None,
                LIBELLES_ETAT.get(p.etat_retour or ""),
            )
            for p in lignes
        ],
    )
    document.intertitre("Règles du prêt")
    document.paragraphe(
        "Rapportez les livres au plus tard à la date indiquée. Tant qu'un livre est en retard, aucun autre prêt n'est possible.\n"
        "N'écrivez pas dans les livres et signalez tout dommage au retour.\n"
        "Un livre perdu est remplacé à l'identique ou remboursé au prix enregistré."
    )
    if any(p.derogation_motif for p in lignes):
        document.paragraphe("Prêt accordé par dérogation.", document.gris)
    document.signatures("Le lecteur", "Le gestionnaire de la bibliothèque")
    return document
