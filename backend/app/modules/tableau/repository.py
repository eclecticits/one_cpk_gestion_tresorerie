from __future__ import annotations

import re

from dataclasses import dataclass
from typing import Literal

from sqlalchemy import (
    Boolean,
    Date,
    Integer,
    Numeric,
    String,
    and_,
    case,
    cast,
    false,
    func,
    literal,
    literal_column,
    or_,
    select,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from .bilan_forco import CLE_MODE, MODE_HISTORIQUE
from .excel_import import _strip_accents
from .rapport_complet import NUMERO_FACTICE
from .models import (
    TableauTransfert,
    TableauAnomalie,
    TableauAnalyse,
    TableauDecision,
    TableauDossier,
    TableauImport,
    TableauPersonneMoraleSnapshot,
    TableauPersonnePhysiqueSnapshot,
    TableauReport,
    TableauSortieMembre,
    TableauSourceRow,
    TableauStatutActif,
    TableauCorrectionMembre,
)


async def get_import(db: AsyncSession, organisation_id: int, import_id: int) -> TableauImport | None:
    res = await db.execute(
        select(TableauImport).where(
            TableauImport.organisation_id == organisation_id,
            TableauImport.id == import_id,
        )
    )
    return res.scalar_one_or_none()


async def list_imports(db: AsyncSession, organisation_id: int) -> list[TableauImport]:
    res = await db.execute(
        select(TableauImport)
        .where(TableauImport.organisation_id == organisation_id)
        .order_by(TableauImport.created_at.desc())
    )
    return list(res.scalars().all())


async def list_dossiers(
    db: AsyncSession,
    organisation_id: int,
    import_id: int | None = None,
    exercice: str | None = None,
    anomalie_only: bool = False,
) -> list[TableauDossier]:
    q = select(TableauDossier).where(
        TableauDossier.organisation_id == organisation_id,
        pas_une_fiche_essai(TableauDossier.nom, TableauDossier.numero_ordre),
    )
    if import_id:
        q = q.where(TableauDossier.import_id == import_id)
    if exercice:
        q = q.where(TableauDossier.exercice == exercice)
    if anomalie_only:
        q = q.where(TableauDossier.anomalie_detectee.is_(True))
    q = q.order_by(TableauDossier.nom.asc())
    res = await db.execute(q)
    return list(res.scalars().all())


#: Les fichiers qui apportent des membres ; les autres ne font que les compléter.
SOURCES_MEMBRES = ("tableau", "personnes_physiques", "personnes_morales")


async def dernier_exercice(db: AsyncSession, organisation_ids: list[int]) -> str | None:
    """L'exercice par défaut : le plus récent qui ait des membres, à défaut le plus récent.

    Un premier fichier de chiffres d'affaires ou d'assurances de l'année suivante
    ne suffit pas à changer d'exercice : la Base et le tableau de bord s'y
    ouvriraient vides, alors que l'exercice précédent est encore en préparation.

    L'année de l'exercice passe avant la date de situation : un fichier de 2026
    établi en février 2027 ne fait pas repasser 2026 devant 2027.
    """
    avec_membres = TableauImport.source_type.in_(SOURCES_MEMBRES)
    res = await db.execute(
        select(TableauImport.exercice)
        .where(TableauImport.organisation_id.in_(organisation_ids))
        .order_by(
            case((avec_membres, 0), else_=1),
            func.substring(TableauImport.exercice, r".*(20\d{2})").desc().nullslast(),
            func.coalesce(TableauImport.date_situation, cast(TableauImport.created_at, Date)).desc(),
            TableauImport.created_at.desc(),
        )
        .limit(1)
    )
    return res.scalar_one_or_none()


def _cle_membre():
    """Identité d'un membre au Tableau : son n° d'ordre, à défaut la ligne elle-même.

    Une ligne sans n° d'ordre ne peut être rapprochée d'aucune autre : elle reste
    donc présente telle quelle dans la base, à charge pour l'Agent Tableau de la
    corriger.
    """
    return func.coalesce(
        func.nullif(func.trim(TableauDossier.numero_ordre), ""),
        literal("#") + cast(TableauDossier.id, String),
    )


def _base_classee(organisation_ids: list[int], exercice: str):
    """Sous-requête canonique désignant une seule situation par membre."""
    cle = _cle_membre()
    date_effective = func.coalesce(
        TableauImport.date_situation,
        cast(TableauImport.created_at, Date),
    )
    return (
        select(
            TableauDossier.id.label("dossier_id"),
            func.row_number().over(
                partition_by=(TableauDossier.organisation_id, cle),
                order_by=(
                    date_effective.desc(),
                    TableauImport.created_at.desc(),
                    TableauDossier.import_id.desc(),
                    TableauDossier.id.desc(),
                ),
            ).label("rang"),
        )
        .join(TableauImport, TableauImport.id == TableauDossier.import_id)
        .where(
            TableauDossier.organisation_id.in_(organisation_ids),
            TableauDossier.exercice == exercice,
        )
        .subquery()
    )


CATEGORIES_MORALES = ("Société", "SEC")


def _annee_exercice(exercice: str | None) -> int | None:
    m = re.search(r"(20\d{2})", str(exercice or ""))
    return int(m.group(1)) if m else None


def _annee_du_numero(numero):
    """Année d'inscription lue en SQL dans le n° d'ordre (EC/17.00002 -> 2017)."""
    return 2000 + cast(func.substring(numero, r"/(\d{2})\."), Integer)


def _filtre_anciennete(numero, exercice: str, anciennete: str):
    annee = _annee_du_numero(numero)
    reference = _annee_exercice(exercice)
    if reference is None:
        return literal(False)
    return annee == reference if anciennete == "Nouveau" else annee < reference


SITUATIONS_SORTIE = ("DECEDE", "DEMISSIONNAIRE", "RADIE", "OMIS", "CESSE", "TRANSFERE")


def _cle_numero(numero: str | None) -> str:
    """Le n° d'ordre comme `cle_numero_sql`, côté Python."""
    return "".join(str(numero or "").upper().split())


def cle_numero_sql(colonne):
    """Le n° d'ordre comme `_norm_numero_ordre` : majuscules, sans aucun espace."""
    return func.upper(func.regexp_replace(func.coalesce(colonne, ""), r"\s", "", "g"))


def _sortie_en_vigueur(reference: int | None):
    """La sortie vaut pour l'année : date d'effet au plus tard cette année-là, retour
    au Tableau après elle. Sans année, seules les sorties sans retour valent."""
    if reference is None:
        return TableauSortieMembre.date_retour.is_(None)
    return and_(
        func.extract("year", TableauSortieMembre.date_effet) <= reference,
        or_(
            TableauSortieMembre.date_retour.is_(None),
            func.extract("year", TableauSortieMembre.date_retour) > reference,
        ),
    )


def _sortie_du_membre(organisation, numero, exercice: str, situation: str | None = None):
    """Le membre a une sortie qui vaut pour l'exercice (date d'effet au plus tard cette année-là)."""
    conditions = [
        TableauSortieMembre.organisation_id == organisation,
        TableauSortieMembre.numero_ordre == cle_numero_sql(numero),
    ]
    conditions.append(_sortie_en_vigueur(_annee_exercice(exercice)))
    if situation:
        conditions.append(TableauSortieMembre.situation == situation)
    return select(TableauSortieMembre.id).where(*conditions).exists()


def _situation_sortie_sql(organisation, numero, exercice: str):
    """La situation de la sortie qui vaut pour l'exercice (la plus récente), NULL pour un inscrit."""
    return (
        select(TableauSortieMembre.situation)
        .where(
            TableauSortieMembre.organisation_id == organisation,
            TableauSortieMembre.numero_ordre == cle_numero_sql(numero),
            _sortie_en_vigueur(_annee_exercice(exercice)),
        )
        .order_by(TableauSortieMembre.date_effet.desc(), TableauSortieMembre.id.desc())
        .limit(1)
        .scalar_subquery()
    )


@dataclass(frozen=True)
class ActifAvecRetours:
    """Le filtre « Actif », avec les membres de retour au Tableau cette année-là.

    Un membre revenu (inactif, puis cotisation soldée) reste « inactif »
    dans le fichier : il compte pourtant parmi les membres en exercice, et non parmi
    les inactifs. « retour » ne garde que lui, « sans_retour » l'écarte des membres
    en exercice. `retours` : N° d'ordre normalisés.
    """
    valeur: bool | Literal["inconnu", "retour", "sans_retour"]
    retours: tuple[str, ...]


#: Filtre du statut « Actif » : vrai, faux, « inconnu » pour un statut non renseigné,
#: ou le même avec les membres de retour (voir `ActifAvecRetours`).
FiltreActifValeur = bool | Literal["inconnu"] | ActifAvecRetours | None


def condition_actif(colonne, actif: FiltreActifValeur, numero=None):
    """`colonne IS vrai/faux`, ou `IS NULL` pour un statut non renseigné.

    Avec les retours : « vrai » les inclut, « faux » et « inconnu » les écartent,
    « retour » ne garde qu'eux, « sans_retour » : les actifs sans eux."""
    if not isinstance(actif, ActifAvecRetours):
        if actif == "sans_retour":
            return colonne.is_(True)
        return colonne.is_(None if actif == "inconnu" else actif)
    revenu = cle_numero_sql(numero).in_(actif.retours) if actif.retours else false()
    if actif.valeur == "retour":
        return revenu
    if actif.valeur == "sans_retour":
        return and_(colonne.is_(True), ~revenu)
    if actif.valeur is True:
        return or_(colonne.is_(True), revenu)
    return and_(colonne.is_(None if actif.valeur == "inconnu" else False), ~revenu)


def filtre_situation(organisation, numero, exercice: str, situation: str | None):
    """« en_exercice » écarte les sortis, « sortis » ne garde qu'eux, un code garde cette sortie."""
    if not situation or situation == "tous":
        return None
    if situation == "en_exercice":
        return ~_sortie_du_membre(organisation, numero, exercice)
    if situation == "sortis":
        return _sortie_du_membre(organisation, numero, exercice)
    return _sortie_du_membre(organisation, numero, exercice, situation)


# Accents et séparateurs retirés côté base, sans dépendre de l'extension unaccent.
_LETTRES_ACCENTUEES = "àáâãäåçèéêëìíîïñòóôõöùúûüýÿÀÁÂÃÄÅÇÈÉÊËÌÍÎÏÑÒÓÔÕÖÙÚÛÜÝ"
_LETTRES_SIMPLES = "aaaaaaceeeeiiiinooooouuuuyyAAAAAACEEEEIIIINOOOOOUUUUY"
_SEPARATEURS = " -'’./_,"


def _sans_accents_sql(colonne):
    return func.lower(func.translate(colonne, _LETTRES_ACCENTUEES, _LETTRES_SIMPLES))


def pas_une_fiche_essai(nom, numero_ordre):
    """Écarte la fiche d'essai laissée dans un fichier source.

    Même règle que `rapport_complet.est_fiche_essai` : le premier mot du nom est
    « test », ou le numéro d'ordre est factice (« SEC/99.99999 », « EC/17.00000 »).
    """
    return and_(
        or_(nom.is_(None), ~func.lower(nom).op("~")(r"^\s*test(\s|$)")),
        or_(numero_ordre.is_(None), ~numero_ordre.op("~")(NUMERO_FACTICE)),
    )


def _compact_sql(colonne):
    # Un caractère sans correspondant dans le 3e argument de translate est supprimé.
    return func.translate(_sans_accents_sql(colonne), _SEPARATEURS, "")


def _mots_recherches(recherche: str | None) -> list[str]:
    return re.findall(r"[a-z0-9]+", _strip_accents(recherche or "").lower())


def _recherche_conditions(recherche: str | None, colonnes: list, email) -> list:
    """Même méthode que la recherche d'expert de l'encaissement : chaque mot, dans n'importe quel ordre.

    « Christian Musulubila » trouve « MUSULUBILA KIONI Christian », « Laurene » trouve « Laurène »,
    « Ngoy » trouve « N'GOY ». L'e-mail n'est lu que si la recherche en est un : « mai » ramènerait
    sinon tous les « gmail ».
    """
    if not recherche or not recherche.strip():
        return []
    if "@" in recherche:
        return [func.lower(email).contains(recherche.strip().lower(), autoescape=True)]
    mots = _mots_recherches(recherche)
    if not mots:
        return [literal(False)]
    return [or_(*(_compact_sql(colonne).like(f"%{mot}%") for colonne in colonnes)) for mot in mots]


def _recherche_ordre(recherche: str | None, numero, nom) -> list:
    """Le plus proche d'abord : le numéro exact, puis ceux dont le nom commence par le mot."""
    mots = _mots_recherches(recherche)
    if not mots:
        return []
    numero_compact = _compact_sql(numero)
    nom_simple = _sans_accents_sql(nom)
    return [case(
        (numero_compact == "".join(mots), 0),
        (numero_compact.like(f"{mots[0]}%"), 1),
        (nom_simple.like(f"{mots[0]}%"), 2),
        (nom_simple.like(f"% {mots[0]}%"), 3),
        else_=4,
    )]


def _sexe_normalise(colonne):
    return func.upper(func.left(func.trim(colonne), 1))


def _provinces_membres(organisation_ids: list[int], exercice: str):
    """Dernière province connue de chaque membre, d'après ses fiches de l'exercice."""
    def lignes(model):
        province = func.upper(func.trim(model.province_attache))
        return (
            select(
                model.organisation_id.label("organisation_id"),
                model.numero_ordre.label("numero_ordre"),
                province.label("province"),
                func.row_number().over(
                    partition_by=(model.organisation_id, model.numero_ordre),
                    order_by=(model.date_situation.desc(), model.id.desc()),
                ).label("rang"),
            )
            .join(TableauImport, TableauImport.id == model.source_import_id)
            .where(
                model.organisation_id.in_(organisation_ids),
                TableauImport.exercice == exercice,
                model.numero_ordre != "",
                func.coalesce(func.trim(model.province_attache), "") != "",
            )
        )

    union = union_all(
        lignes(TableauPersonnePhysiqueSnapshot), lignes(TableauPersonneMoraleSnapshot)
    ).subquery()
    # Calculée une fois par requête (CTE matérialisée) : en simple sous-requête,
    # Postgres la recalculait pour chaque fiche de la Base, faute de bien
    # estimer le nombre de fiches, soit les deux tiers du temps du comptage.
    return (
        select(union.c.organisation_id, union.c.numero_ordre, union.c.province)
        .where(union.c.rang == 1)
        .cte()
        .prefix_with("MATERIALIZED")
    )


async def provinces_par_membre(
    db: AsyncSession, organisation_ids: list[int], exercice: str
) -> dict[tuple[int, str], str]:
    provinces = _provinces_membres(organisation_ids, exercice)
    lignes = (await db.execute(select(provinces))).all()
    return {(ligne.organisation_id, ligne.numero_ordre): ligne.province for ligne in lignes}


def _actifs_membres(organisation_ids: list[int], exercice: str):
    """Dernier statut « Actif » de chaque membre : seul le fichier des personnes physiques le porte."""
    pp = TableauPersonnePhysiqueSnapshot
    classes = (
        select(
            pp.organisation_id.label("organisation_id"),
            pp.numero_ordre.label("numero_ordre"),
            pp.actif.label("actif"),
            func.row_number().over(
                partition_by=(pp.organisation_id, pp.numero_ordre),
                order_by=(pp.date_situation.desc(), pp.id.desc()),
            ).label("rang"),
        )
        .join(TableauImport, TableauImport.id == pp.source_import_id)
        .where(
            pp.organisation_id.in_(organisation_ids),
            TableauImport.exercice == exercice,
            pp.numero_ordre != "",
            pp.actif.is_not(None),
        )
        .subquery()
    )
    return select(classes.c.organisation_id, classes.c.numero_ordre, classes.c.actif).where(classes.c.rang == 1).subquery()


def _statut_declare_sql(organisation, numero, exercice: str):
    """Statut « Actif » déclaré à la main qui vaut pour l'exercice, ou NULL."""
    conditions = [
        TableauStatutActif.organisation_id == organisation,
        TableauStatutActif.numero_ordre == cle_numero_sql(numero),
        TableauStatutActif.annule_le.is_(None),
    ]
    reference = _annee_exercice(exercice)
    if reference is not None:
        conditions.append(func.extract("year", TableauStatutActif.date_effet) <= reference)
    return select(TableauStatutActif.actif).where(*conditions).limit(1).scalar_subquery()


def actif_effectif_sql(organisation, numero, exercice: str, actif_fichier, morale):
    """Le statut qui fait foi : la déclaration, sinon le fichier, sinon « actif » pour une société.

    Une société n'a pas de colonne « Actif » dans son fichier : elle est tenue pour
    active tant qu'on ne l'a pas déclarée inactive.
    """
    return func.coalesce(_statut_declare_sql(organisation, numero, exercice), actif_fichier, case((morale, true())))


async def statuts_declares_par_membre(
    db: AsyncSession, organisation_ids: list[int], exercice: str | None = None
) -> dict[tuple[int, str], TableauStatutActif]:
    """Déclarations en vigueur, par (conseil, n° d'ordre normalisé) ; avec un exercice, celles qui y valent."""
    q = select(TableauStatutActif).where(
        TableauStatutActif.organisation_id.in_(organisation_ids),
        TableauStatutActif.annule_le.is_(None),
    )
    reference = _annee_exercice(exercice) if exercice else None
    if reference is not None:
        q = q.where(func.extract("year", TableauStatutActif.date_effet) <= reference)
    return {(d.organisation_id, d.numero_ordre): d for d in (await db.execute(q)).scalars().all()}


async def sorties_par_membre(
    db: AsyncSession, organisation_ids: list[int], exercice: str | None = None
) -> dict[tuple[int, str], TableauSortieMembre]:
    """Les sorties des conseils, par (conseil, n° d'ordre normalisé).

    Avec un exercice, seules celles qui y valent : date d'effet au plus tard cette année-là.
    """
    q = select(TableauSortieMembre).where(TableauSortieMembre.organisation_id.in_(organisation_ids))
    q = q.where(_sortie_en_vigueur(_annee_exercice(exercice) if exercice else None))
    lignes = (await db.execute(q)).scalars().all()
    return {(ligne.organisation_id, ligne.numero_ordre): ligne for ligne in lignes}


async def actifs_par_membre(
    db: AsyncSession, organisation_ids: list[int], exercice: str
) -> dict[tuple[int, str], bool]:
    """Statut « Actif » de chaque membre : la déclaration prime sur le fichier des personnes physiques.

    Une société sans déclaration n'y figure pas : `actif_de` la tient pour active.
    """
    lignes = (await db.execute(select(_actifs_membres(organisation_ids, exercice)))).all()
    actifs = {(ligne.organisation_id, ligne.numero_ordre): ligne.actif for ligne in lignes}
    # Les numéros du fichier sont gardés tels quels ; une déclaration porte le numéro normalisé.
    normalises = {(org, _cle_numero(numero)): (org, numero) for org, numero in actifs}
    for (org, numero), declaration in (await statuts_declares_par_membre(db, organisation_ids, exercice)).items():
        actifs[normalises.get((org, numero), (org, numero))] = declaration.actif
    return actifs


def actif_de(actifs: dict[tuple[int, str], bool], organisation_id: int | None, numero: str | None, categorie: str | None) -> bool | None:
    """Le statut d'un membre lu dans `actifs_par_membre`, une société étant active par défaut."""
    valeur = actifs.get((organisation_id, numero)) if organisation_id is not None and numero else None
    if valeur is None and organisation_id is not None and numero:
        valeur = actifs.get((organisation_id, _cle_numero(numero)))
    if valeur is None and categorie in CATEGORIES_MORALES:
        return True
    return valeur


def _actif_dossier_sql(organisation_ids: list[int], exercice: str):
    """Statut « Actif » effectif d'un dossier : la déclaration, sinon le fichier des personnes physiques."""
    actifs = _actifs_membres(organisation_ids, exercice)
    actif_fichier = (
        select(actifs.c.actif)
        .where(
            actifs.c.organisation_id == TableauDossier.organisation_id,
            actifs.c.numero_ordre == TableauDossier.numero_ordre,
        )
        .scalar_subquery()
    )
    return actif_effectif_sql(
        TableauDossier.organisation_id, TableauDossier.numero_ordre, exercice,
        actif_fichier, TableauDossier.categorie.in_(CATEGORIES_MORALES),
    )


def _base_filtrage(
    q,
    *,
    organisation_ids: list[int],
    exercice: str,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    anomalie_only: bool = False,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    actif: FiltreActifValeur = None,
    situation: str | None = "en_exercice",
):
    q = q.where(pas_une_fiche_essai(TableauDossier.nom, TableauDossier.numero_ordre))
    condition = filtre_situation(TableauDossier.organisation_id, TableauDossier.numero_ordre, exercice, situation)
    if condition is not None:
        q = q.where(condition)
    if personne == "morale":
        q = q.where(TableauDossier.categorie.in_(CATEGORIES_MORALES))
    elif personne == "physique":
        q = q.where(TableauDossier.categorie.not_in(CATEGORIES_MORALES))
    if sexe:
        q = q.where(_sexe_normalise(TableauDossier.sexe) == sexe)
    if anciennete:
        # Sans année lisible dans le numéro, le libellé du fichier reste la seule information.
        q = q.where(or_(
            _filtre_anciennete(TableauDossier.numero_ordre, exercice, anciennete),
            and_(
                func.substring(TableauDossier.numero_ordre, r"/(\d{2})\.").is_(None),
                func.lower(TableauDossier.anciennete).like(f"%{anciennete.lower()}%"),
            ),
        ))
    if actif is not None:
        q = q.where(condition_actif(_actif_dossier_sql(organisation_ids, exercice), actif, TableauDossier.numero_ordre))
    if province:
        provinces = _provinces_membres(organisation_ids, exercice)
        q = q.where(
            select(provinces.c.numero_ordre)
            .where(
                provinces.c.organisation_id == TableauDossier.organisation_id,
                provinces.c.numero_ordre == TableauDossier.numero_ordre,
                provinces.c.province == province.strip().upper(),
            )
            .exists()
        )
    q = q.where(*_recherche_conditions(recherche, [
        TableauDossier.numero_ordre,
        TableauDossier.nom,
        TableauDossier.prenom,
        TableauDossier.raw_data["gerant"].as_string(),
        TableauDossier.nif,
        TableauDossier.cabinet,
    ], TableauDossier.email))
    if categorie:
        # Une société d'expertise comptable s'appelle « Société » ; un ancien dossier
        # peut encore porter « SEC » et doit répondre au même filtre.
        categories = ("Société", "SEC") if categorie in ("Société", "SEC") else (categorie,)
        q = q.where(TableauDossier.categorie.in_(categories))
    if organisation_id is not None:
        q = q.where(TableauDossier.organisation_id == organisation_id)
    if anomalie_only:
        # Le filtre intervient après le classement : une ancienne anomalie corrigée
        # ne doit jamais faire réapparaître une situation historique.
        q = q.where(TableauDossier.anomalie_detectee.is_(True))
    return q


async def list_base_tableau(
    db: AsyncSession,
    organisation_ids: list[int],
    exercice: str,
    anomalie_only: bool = False,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    actif: FiltreActifValeur = None,
    situation: str | None = "en_exercice",
) -> list[TableauDossier]:
    """Situation qui fait foi pour chaque membre de l'exercice, tous imports confondus.

    Le Tableau conserve tous les imports ; la base consolidée retient, par membre,
    la situation la plus récente au sens métier — la date de situation du fichier,
    et non sa date de téléversement. Réimporter un ancien fichier ne fait donc pas
    revenir la base en arrière. Le calcul ne dépend d'aucun marqueur stocké : il
    vaut aussi pour les imports antérieurs à cette consolidation.
    """
    classee = _base_classee(organisation_ids, exercice)
    q = (
        select(TableauDossier)
        .options(selectinload(TableauDossier.import_ref))
        .join(classee, classee.c.dossier_id == TableauDossier.id)
        .where(classee.c.rang == 1)
    )
    q = _base_filtrage(
        q,
        organisation_ids=organisation_ids,
        exercice=exercice,
        recherche=recherche,
        categorie=categorie,
        organisation_id=organisation_id,
        anomalie_only=anomalie_only,
        personne=personne,
        province=province,
        sexe=sexe,
        anciennete=anciennete,
        actif=actif,
        situation=situation,
    ).order_by(
        *_recherche_ordre(recherche, TableauDossier.numero_ordre, TableauDossier.nom),
        func.lower(TableauDossier.nom),
        TableauDossier.id,
    )
    if limit is not None:
        q = q.limit(limit).offset(offset)
    res = await db.execute(q)
    return list(res.scalars().all())


def cle_normalisee_source(colonne):
    """`upper(replace(clé, ' ', ''))` : le N° d'ordre d'une ligne importée, nettoyé.

    L'expression doit rester identique à celle de l'index
    `ix_tableau_source_rows_cle_normalisee`, constantes comprises : passées en
    paramètres, Postgres finirait par choisir un plan générique qui ne reconnaît
    plus l'index, et la Base du Tableau retomberait à plusieurs secondes.
    """
    return func.upper(func.replace(colonne, literal_column("' '"), literal_column("''")))


def _ligne_bilan_forco(organisation_id, numero_ordre, exercice: str, valeur):
    """Une valeur de la ligne du membre dans le dernier bilan Forco de l'exercice.

    Le bilan n'est conservé que tel qu'importé : la ligne source se rattache par
    le N° d'ordre. `valeur` reçoit cette ligne et son import, et rend
    l'expression à lire.
    Absent de tout bilan, la sous-requête ne rend rien.
    """
    ligne = aliased(TableauSourceRow)
    imp = aliased(TableauImport)
    return (
        select(valeur(ligne, imp))
        .join(imp, imp.id == ligne.import_id)
        .where(
            imp.source_type == "bilan_forco",
            imp.exercice == exercice,
            ligne.organisation_id == organisation_id,
            func.coalesce(func.trim(numero_ordre), "") != "",
            cle_normalisee_source(ligne.business_key_candidate) == numero_ordre,
        )
        .order_by(imp.date_situation.desc(), imp.created_at.desc(), imp.id.desc(), ligne.id.desc())
        .limit(1)
        .scalar_subquery()
    )


def _heures_et_mode(ligne, imp):
    """La ligne du bilan, avec le mode de l'import d'où elle vient."""
    return ligne.raw_data.op("||", return_type=JSONB)(
        func.jsonb_build_object(CLE_MODE, func.coalesce(imp.bilan_mode, MODE_HISTORIQUE), type_=JSONB)
    )


def _nhv_bilan_forco(organisation_id, numero_ordre, exercice: str):
    """Heures validées d'un membre : la colonne « Σ » du dernier bilan Forco.

    Un membre que le bilan liste sans cumul n'a rien validé : zéro, pas
    « inconnu ». Absent de tout bilan, l'appelant garde sa valeur de repli.
    """
    def cumul(ligne, _imp):
        texte = func.replace(func.trim(ligne.raw_data["Σ"].astext), ",", ".")
        return case((texte.op("~")(r"^\d+(\.\d+)?$"), cast(texte, Numeric(8, 2))), else_=literal(0))

    return _ligne_bilan_forco(organisation_id, numero_ordre, exercice, cumul)


def _arrivees_par_transfert(organisation_ids: list[int], exercice: str):
    """Les membres arrivés par un transfert validé, absents des fichiers de l'exercice.

    Un membre venu d'un autre conseil n'est dans aucun fichier de son nouveau conseil
    tant que celui-ci ne l'a pas réimporté : le transfert l'y fait figurer à partir de
    l'année de sa date d'effet. Dès qu'un fichier de l'exercice le porte, c'est le
    fichier qui fait foi et cette ligne s'efface.
    """
    t = TableauTransfert
    pp, pm = TableauPersonnePhysiqueSnapshot, TableauPersonneMoraleSnapshot

    def dans_les_fichiers(model):
        return (
            select(model.id)
            .join(TableauImport, TableauImport.id == model.source_import_id)
            .where(
                model.organisation_id == t.destination_id,
                TableauImport.exercice == exercice,
                cle_numero_sql(model.numero_ordre) == t.numero_ordre,
            )
            .exists()
        )

    morale = t.personne == "PM"

    def fiche(champ: str):
        """Ce que le transfert a apporté du membre (conseil d'origine ou registre national)."""
        return func.nullif(func.trim(t.fiche[champ].astext), "")

    conditions = [
        t.statut == "VALIDE",
        t.destination_id.in_(organisation_ids),
        ~dans_les_fichiers(pp),
        ~dans_les_fichiers(pm),
    ]
    annee = _annee_exercice(exercice)
    if annee is not None:
        conditions.append(func.extract("year", t.date_effet) <= annee)
    return (
        select(
            literal("TR").label("genre"),
            t.id.label("id"),
            t.destination_id.label("organisation_id"),
            cast(literal(None), Integer).label("import_id"),
            cast(literal(None), Integer).label("source_row_id"),
            cast(literal(None), Integer).label("identity_id"),
            t.numero_ordre.label("numero_ordre"),
            t.nom.label("nom"),
            case((morale, "Société"), else_=func.coalesce(t.categorie, fiche("categorie"), "Inconnu")).label("categorie"),
            fiche("nif").label("nif"),
            fiche("cabinet").label("cabinet"),
            fiche("email").label("email"),
            fiche("telephone").label("telephone"),
            cast(literal(None), Boolean).label("assurance"),
            fiche("sexe").label("sexe"),
            # Les heures du bilan Forco s'ajoutent une fois les lignes retenues (_avec_heures_bilan).
            cast(literal(None), Numeric(8, 2)).label("nhv"),
            cast(literal(None), JSONB).label("heures_bilan"),
            actif_effectif_sql(t.destination_id, t.numero_ordre, exercice, cast(literal(None), Boolean), morale).label("actif"),
            fiche("associe_gerant").label("gerant"),
            case((morale, func.coalesce(fiche("raison_sociale"), t.nom)), else_=cast(literal(None), String)).label("raison_sociale"),
            # La province d'origine n'est plus la sienne : celle de son nouveau conseil se saisit ici.
            cast(literal(None), String).label("province"),
            t.date_effet.label("date_situation"),
            func.concat("Transfert depuis ", t.origine_libelle).label("source_file_name"),
            cast(literal(None), String).label("maitre_stage"),
            cast(literal(None), Date).label("debut_stage"),
            # Le dernier transfert validé vers ce conseil, s'il y en a eu plusieurs.
            func.row_number().over(
                partition_by=(t.destination_id, t.numero_ordre),
                order_by=(t.date_effet.desc(), t.id.desc()),
            ).label("rang"),
            literal(1).label("rang_import"),
        )
        .where(*conditions)
    )


def _membres_a_completer(
    organisation_ids: list[int],
    exercice: str,
    *,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    actif: FiltreActifValeur = None,
    situation: str | None = "en_exercice",
):
    """Membres des fichiers personnes physiques et morales encore sans dossier.

    Sans les heures du bilan Forco : `nhv` porte seulement la valeur de repli du
    fichier, et `heures_bilan` est vide. `_avec_heures_bilan` les ajoute aux
    lignes retenues ; les chercher ici coûtait deux recherches dans les bilans
    importés pour chaque instantané, doublons et membres filtrés compris.

    Lecture seule, sans verdict : ces fichiers ne disent rien de la cotisation ni du CA.
    Le NHV affiché est le cumul « Σ » des heures validées du dernier bilan Forco de
    l'exercice ; pour un membre absent de tout bilan, la colonne « % 120 FOR » du fichier
    des personnes physiques, telle qu'importée. Un dossier du même exercice prime toujours. Une ligne non rattachée
    n'a pas de clé qui la relie à un import suivant : seul le dernier fichier de sa
    source la fait donc foi, sinon chaque réimport la dupliquerait.
    """
    def lignes(model, genre: str, nom, categorie_expr, nif, cabinet, sexe_expr, nhv, actif, gerant, raison_sociale, heures_bilan,
               maitre_stage, debut_stage):
        cle = case(
            (model.identity_id.is_(None), func.concat(genre, "#", cast(model.id, String))),
            else_=model.numero_ordre,
        )
        ordre = (model.date_situation.desc(), TableauImport.created_at.desc(), TableauImport.id.desc())
        return (
            select(
                literal(genre).label("genre"),
                model.id.label("id"),
                model.organisation_id.label("organisation_id"),
                model.source_import_id.label("import_id"),
                model.source_row_id.label("source_row_id"),
                model.identity_id.label("identity_id"),
                model.numero_ordre.label("numero_ordre"),
                nom.label("nom"),
                categorie_expr.label("categorie"),
                nif.label("nif"),
                cabinet.label("cabinet"),
                model.email.label("email"),
                model.telephone.label("telephone"),
                model.assure_synthetique.label("assurance"),
                sexe_expr.label("sexe"),
                nhv.label("nhv"),
                # La ligne du bilan Forco, pour juger les heures année par année.
                heures_bilan.label("heures_bilan"),
                actif.label("actif"),
                gerant.label("gerant"),
                raison_sociale.label("raison_sociale"),
                func.upper(func.trim(model.province_attache)).label("province"),
                model.date_situation.label("date_situation"),
                TableauImport.file_name.label("source_file_name"),
                maitre_stage.label("maitre_stage"),
                debut_stage.label("debut_stage"),
                func.row_number().over(partition_by=(model.organisation_id, cle), order_by=(*ordre, model.id.desc())).label("rang"),
                func.dense_rank().over(partition_by=model.organisation_id, order_by=ordre).label("rang_import"),
            )
            .join(TableauImport, TableauImport.id == model.source_import_id)
            .where(model.organisation_id.in_(organisation_ids), TableauImport.exercice == exercice)
        )

    pp = TableauPersonnePhysiqueSnapshot
    pm = TableauPersonneMoraleSnapshot
    union = union_all(
        lignes(
            pp, "PP", pp.nom,
            case(
                (pp.statut_normalise == "EN_CABINET", "EC Cabinet"),
                (pp.statut_normalise == "INDEPENDANT", "EC Indépendant"),
                (pp.statut_normalise == "SALARIE", "EC Salarié"),
                (pp.statut_normalise == "STAGIAIRE", "Stagiaire"),
                else_="Inconnu",
            ),
            func.coalesce(pp.nif, pp.numero_impot),
            func.coalesce(pp.cabinet_attache, pp.nom_employeur, pp.cabinet_stage),
            pp.sexe,
            # Repli : la colonne « % 120 FOR », si le membre n'est dans aucun bilan Forco.
            pp.pourcentage_120_for,
            actif_effectif_sql(pp.organisation_id, pp.numero_ordre, exercice, pp.actif, literal(False)),
            cast(literal(None), String),
            cast(literal(None), String),
            cast(literal(None), JSONB),
            pp.maitre_stage,
            pp.date_debut_stage,
        ),
        lignes(
            pm, "PM", pm.societe, literal("Société"), pm.numero_impot,
            cast(literal(None), String), cast(literal(None), String), cast(literal(None), Numeric(8, 2)),
            actif_effectif_sql(pm.organisation_id, pm.numero_ordre, exercice, cast(literal(None), Boolean), literal(True)),
            pm.associe_gerant,
            pm.raison_sociale,
            cast(literal(None), JSONB),
            cast(literal(None), String),
            cast(literal(None), Date),
        ),
        _arrivees_par_transfert(organisation_ids, exercice),
    ).subquery()
    union = _avec_province_connue(union, organisation_ids, exercice)
    union = _avec_corrections(union, organisation_ids)

    a_un_dossier = (
        select(TableauDossier.id)
        .where(
            func.coalesce(func.trim(union.c.numero_ordre), "") != "",
            TableauDossier.organisation_id == union.c.organisation_id,
            TableauDossier.exercice == exercice,
            TableauDossier.numero_ordre == union.c.numero_ordre,
        )
        .exists()
    )
    filtres = [
        union.c.rang == 1,
        or_(union.c.identity_id.is_not(None), union.c.rang_import == 1),
        ~a_un_dossier,
        pas_une_fiche_essai(union.c.nom, union.c.numero_ordre),
    ]
    filtres.extend(_recherche_conditions(recherche, [
        union.c.numero_ordre,
        union.c.nom,
        union.c.gerant,
        union.c.raison_sociale,
        union.c.nif,
        union.c.cabinet,
    ], union.c.email))
    if categorie:
        filtres.append(union.c.categorie == ("Société" if categorie == "SEC" else categorie))
    if personne:
        # Un membre arrivé par transfert (« TR ») se range selon sa catégorie.
        morale = or_(union.c.genre == "PM", and_(union.c.genre == "TR", union.c.categorie == "Société"))
        filtres.append(morale if personne == "morale" else ~morale)
    if province:
        filtres.append(union.c.province == province.strip().upper())
    if sexe:
        filtres.append(_sexe_normalise(union.c.sexe) == sexe)
    if anciennete:
        filtres.append(_filtre_anciennete(union.c.numero_ordre, exercice, anciennete))
    if actif is not None:
        filtres.append(condition_actif(union.c.actif, actif, union.c.numero_ordre))
    condition = filtre_situation(union.c.organisation_id, union.c.numero_ordre, exercice, situation)
    if condition is not None:
        filtres.append(condition)
    if organisation_id is not None:
        filtres.append(union.c.organisation_id == organisation_id)
    return union, filtres


#: Champ corrigeable → colonne de la ligne des fichiers personnes physiques et morales.
COLONNES_CORRIGEABLES: dict[str, str] = {
    "nom": "nom",
    "categorie": "categorie",
    "sexe": "sexe",
    "email": "email",
    "telephone": "telephone",
    "province": "province",
    "nif": "nif",
    "cabinet": "cabinet",
    "raison_sociale": "raison_sociale",
    "associe_gerant": "gerant",
}


def correction_applicable_sql(corrigee_le, date_situation, valeur_fichier):
    """La correction vaut tant qu'aucun fichier de date de situation postérieure
    ne donne de valeur ; un fichier qui laisse le champ vide ne la remplace pas."""
    return or_(
        cast(corrigee_le, Date) >= date_situation,
        func.coalesce(func.trim(cast(valeur_fichier, String)), "") == "",
    )


def _avec_province_connue(lignes, organisation_ids: list[int], exercice: str):
    """La province d'une ligne sans province : la dernière connue du membre dans l'exercice.

    Un fichier sans colonne Province (les fichiers récents portent « Ville ») ne
    l'efface pas. C'est la province que voient déjà les dossiers et la liste du
    filtre : sans cela, le filtre proposait une province qui ne trouvait personne.
    """
    connue = _provinces_membres(organisation_ids, exercice)
    colonnes = [
        func.coalesce(func.nullif(colonne, ""), connue.c.province).label("province") if colonne.name == "province" else colonne
        for colonne in lignes.c
    ]
    return (
        select(*colonnes)
        .select_from(lignes.outerjoin(connue, and_(
            connue.c.organisation_id == lignes.c.organisation_id,
            connue.c.numero_ordre == lignes.c.numero_ordre,
        )))
        .subquery()
    )


def _avec_corrections(lignes, organisation_ids: list[int]):
    """Les lignes des fichiers, les corrections à la main appliquées par-dessus.

    La valeur du fichier reste lisible sous `<colonne>_fichier`.
    """
    c = TableauCorrectionMembre
    pivot_colonnes = []
    for champ in COLONNES_CORRIGEABLES:
        pivot_colonnes += [
            func.bool_or(c.champ == champ).label(f"a_{champ}"),
            func.max(c.valeur).filter(c.champ == champ).label(f"v_{champ}"),
            func.max(c.created_at).filter(c.champ == champ).label(f"d_{champ}"),
        ]
    pivot = (
        select(c.organisation_id, c.numero_ordre, *pivot_colonnes)
        .where(c.organisation_id.in_(organisation_ids), c.annule_le.is_(None))
        .group_by(c.organisation_id, c.numero_ordre)
        .subquery()
    )
    par_colonne = {colonne: champ for champ, colonne in COLONNES_CORRIGEABLES.items()}
    colonnes = []
    for colonne in lignes.c:
        champ = par_colonne.get(colonne.name)
        if champ is None:
            colonnes.append(colonne)
            continue
        applicable = and_(
            pivot.c[f"a_{champ}"].is_(True),
            correction_applicable_sql(pivot.c[f"d_{champ}"], lignes.c.date_situation, colonne),
        )
        colonnes.append(case((applicable, pivot.c[f"v_{champ}"]), else_=colonne).label(colonne.name))
        colonnes.append(colonne.label(f"{colonne.name}_fichier"))
    return (
        select(*colonnes)
        .select_from(lignes.outerjoin(pivot, and_(
            pivot.c.organisation_id == lignes.c.organisation_id,
            pivot.c.numero_ordre == cle_numero_sql(lignes.c.numero_ordre),
        )))
        .subquery()
    )


def _avec_heures_bilan(lignes, exercice: str) -> list:
    """Les colonnes de `lignes`, avec les heures du dernier bilan Forco de l'exercice.

    `nhv` : le cumul « Σ » du bilan, à défaut la valeur de repli de la ligne
    (« % 120 FOR » du fichier des personnes physiques). `heures_bilan` : la ligne
    du bilan, pour juger les heures année par année. Une personne morale n'a pas
    d'heures de formation : ses deux colonnes restent vides.
    """
    morale = lignes.c.genre == "PM"
    colonnes = []
    for colonne in lignes.c:
        if colonne.name == "ordre_page":
            continue
        if colonne.name == "nhv":
            colonne = case(
                (morale, colonne),
                else_=func.coalesce(_nhv_bilan_forco(lignes.c.organisation_id, lignes.c.numero_ordre, exercice), colonne),
            ).label("nhv")
        elif colonne.name == "heures_bilan":
            colonne = case(
                (morale, colonne),
                else_=_ligne_bilan_forco(lignes.c.organisation_id, lignes.c.numero_ordre, exercice, _heures_et_mode),
            ).label("heures_bilan")
        colonnes.append(colonne)
    return colonnes


async def list_membres_a_completer(
    db: AsyncSession,
    organisation_ids: list[int],
    exercice: str,
    *,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    actif: FiltreActifValeur = None,
    situation: str | None = "en_exercice",
) -> tuple[list, dict]:
    """Renvoie (lignes de la page, résumé de l'ensemble)."""
    criteres = dict(
        recherche=recherche, categorie=categorie, organisation_id=organisation_id,
        personne=personne, province=province, sexe=sexe, anciennete=anciennete, actif=actif,
        situation=situation,
    )
    union, filtres = _membres_a_completer(organisation_ids, exercice, **criteres)
    # Le résumé compte sans les heures du bilan Forco : aucun filtre ne les lit.
    total, sans_numero, imports, organisations = (await db.execute(
        select(
            func.count(),
            func.count().filter(union.c.numero_ordre == ""),
            func.array_agg(func.distinct(union.c.import_id)),
            func.array_agg(func.distinct(union.c.organisation_id)),
        ).select_from(union).where(*filtres)
    )).one()
    ordre_page = func.row_number().over(order_by=(
        *_recherche_ordre(recherche, union.c.numero_ordre, union.c.nom), func.lower(union.c.nom), union.c.genre, union.c.id,
    )).label("ordre_page")
    retenues = (
        select(union, TableauSourceRow.normalization_errors.label("erreurs"), ordre_page)
        # Outer : un membre arrivé par transfert n'a pas de ligne de fichier.
        .outerjoin(TableauSourceRow, TableauSourceRow.id == union.c.source_row_id)
        .where(*filtres)
        .order_by(ordre_page)
    )
    if limit is not None:
        retenues = retenues.limit(limit).offset(offset)
    retenues = retenues.subquery()
    # Les heures se cherchent dans les bilans une fois par membre retenu (et
    # seulement pour la page demandée), l'ordre de la page conservé.
    lignes = (await db.execute(
        select(*_avec_heures_bilan(retenues, exercice)).order_by(retenues.c.ordre_page)
    )).all()
    return lignes, {
        "total": total or 0,
        "sans_numero": sans_numero or 0,
        # Un membre arrivé par transfert ne vient d'aucun import.
        "imports": sorted(i for i in imports or [] if i is not None),
        "organisations": sorted(organisations or []),
    }


#: Codes de sortie, dans l'ordre du filtre « Situation au Tableau ».
CODES_SORTIE = ("DECEDE", "DEMISSIONNAIRE", "RADIE", "OMIS", "CESSE", "TRANSFERE")


async def effectifs_situation(
    db: AsyncSession,
    organisation_ids: list[int],
    exercice: str,
    *,
    anomalie_only: bool = False,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    retours: tuple[str, ...] = (),
) -> dict[str, int]:
    """Effectif de chaque choix du filtre « Situation au Tableau », les autres filtres appliqués.

    `retours` : N° d'ordre normalisés des membres de retour cette année-là ; comptés
    en exercice (« en_exercice:true »), à part (« en_exercice:retour »), jamais inactifs ;
    « en_exercice:sans_retour » : les membres en exercice sans eux.

    Clés : les valeurs du filtre (« en_exercice », « en_exercice:true »,
    « en_exercice:false », « en_exercice:inconnu », « sortis », un code de sortie,
    « tous »). Deux requêtes groupées, l'une sur les dossiers, l'autre sur les
    membres sans dossier, comptés comme la Base les liste.
    """
    criteres = dict(
        recherche=recherche, categorie=categorie, organisation_id=organisation_id,
        personne=personne, province=province, sexe=sexe, anciennete=anciennete,
    )

    def revenu(numero):
        return (cle_numero_sql(numero).in_(retours) if retours else false()).label("revenu")

    classee = _base_classee(organisation_ids, exercice)
    dossiers = _base_filtrage(
        select(
            _situation_sortie_sql(TableauDossier.organisation_id, TableauDossier.numero_ordre, exercice).label("situation"),
            _actif_dossier_sql(organisation_ids, exercice).label("actif"),
            revenu(TableauDossier.numero_ordre),
        )
        .join(classee, classee.c.dossier_id == TableauDossier.id)
        .where(classee.c.rang == 1),
        organisation_ids=organisation_ids, exercice=exercice, anomalie_only=anomalie_only,
        situation="tous", **criteres,
    ).subquery()
    groupes = [dossiers]
    if not anomalie_only:
        union, filtres = _membres_a_completer(organisation_ids, exercice, situation="tous", **criteres)
        groupes.append(
            select(
                _situation_sortie_sql(union.c.organisation_id, union.c.numero_ordre, exercice).label("situation"),
                union.c.actif.label("actif"),
                revenu(union.c.numero_ordre),
            ).where(*filtres).subquery()
        )
    compte: dict[tuple[str | None, bool | None, bool], int] = {}
    for groupe in groupes:
        lignes = await db.execute(
            select(groupe.c.situation, groupe.c.actif, groupe.c.revenu, func.count())
            .group_by(groupe.c.situation, groupe.c.actif, groupe.c.revenu)
        )
        for situation, actif, est_revenu, nombre in lignes.all():
            cle = (situation, actif, bool(est_revenu))
            compte[cle] = compte.get(cle, 0) + nombre

    def somme(condition) -> int:
        return sum(nombre for cle, nombre in compte.items() if condition(*cle))

    effectifs = {
        "en_exercice": somme(lambda s, a, r: s is None),
        "en_exercice:true": somme(lambda s, a, r: s is None and (a is True or r)),
        "en_exercice:false": somme(lambda s, a, r: s is None and a is False and not r),
        "en_exercice:inconnu": somme(lambda s, a, r: s is None and a is None and not r),
        "en_exercice:retour": somme(lambda s, a, r: s is None and r),
        "en_exercice:sans_retour": somme(lambda s, a, r: s is None and a is True and not r),
        "sortis": somme(lambda s, a, r: s is not None),
        "tous": somme(lambda s, a, r: True),
    }
    for code in CODES_SORTIE:
        effectifs[code] = somme(lambda s, a, r, code=code: s == code)
    return effectifs


async def get_base_summary(
    db: AsyncSession,
    organisation_ids: list[int],
    exercice: str,
    *,
    anomalie_only: bool = False,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    actif: FiltreActifValeur = None,
    situation: str | None = "en_exercice",
) -> dict:
    classee = _base_classee(organisation_ids, exercice)
    q = (
        select(
            func.count(TableauDossier.id),
            func.count(TableauDossier.id).filter(TableauDossier.numero_ordre.is_(None)),
            func.array_agg(func.distinct(TableauDossier.import_id)),
            func.array_agg(func.distinct(TableauDossier.organisation_id)),
        )
        .join(classee, classee.c.dossier_id == TableauDossier.id)
        .where(classee.c.rang == 1)
    )
    q = _base_filtrage(
        q,
        organisation_ids=organisation_ids,
        exercice=exercice,
        recherche=recherche,
        categorie=categorie,
        organisation_id=organisation_id,
        anomalie_only=anomalie_only,
        personne=personne,
        province=province,
        sexe=sexe,
        anciennete=anciennete,
        actif=actif,
        situation=situation,
    )
    total, sans_numero, imports, organisations = (await db.execute(q)).one()
    return {
        "total": total or 0,
        "sans_numero": sans_numero or 0,
        "imports": sorted(imports or []),
        "organisations": sorted(organisations or []),
    }


async def list_anomalies(
    db: AsyncSession,
    organisation_id: int,
    import_id: int | None = None,
    gravite: str | None = None,
    analyse_id: int | None = None,
    legacy_only: bool = False,
) -> list[TableauAnomalie]:
    # Jointure externe : une anomalie de membre PP/PM n'a pas de dossier.
    q = (
        select(TableauAnomalie)
        .outerjoin(TableauDossier, TableauAnomalie.dossier_id == TableauDossier.id)
        .where(TableauAnomalie.organisation_id == organisation_id)
    )
    if import_id:
        q = q.where(TableauDossier.import_id == import_id)
    if gravite:
        q = q.where(TableauAnomalie.gravite == gravite)
    if analyse_id is not None:
        q = q.where(TableauAnomalie.analyse_id == analyse_id)
    elif legacy_only:
        q = q.where(TableauAnomalie.analyse_id.is_(None))
    q = q.order_by(TableauAnomalie.gravite.asc(), TableauAnomalie.created_at.desc())
    res = await db.execute(q)
    return list(res.scalars().all())


async def get_analyse_for_import(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
    scope: str = "import",
) -> TableauAnalyse | None:
    res = await db.execute(
        select(TableauAnalyse).where(
            TableauAnalyse.organisation_id == organisation_id,
            TableauAnalyse.import_id == import_id,
            TableauAnalyse.scope == scope,
        ).order_by(TableauAnalyse.created_at.desc())
    )
    return res.scalars().first()


async def list_reports(db: AsyncSession, organisation_id: int) -> list[TableauReport]:
    res = await db.execute(
        select(TableauReport)
        .where(TableauReport.organisation_id == organisation_id)
        .order_by(TableauReport.created_at.desc())
    )
    return list(res.scalars().all())


async def get_stats(db: AsyncSession, organisation_id: int, exercice: str | None = None) -> dict:
    """Compteurs du conseil pour `exercice` ; sans lui, l'exercice par défaut (`last_exercice`)."""
    imports_count_res = await db.execute(
        select(func.count()).where(TableauImport.organisation_id == organisation_id)
    )
    imports_count = imports_count_res.scalar_one() or 0

    last_exercice = exercice or await dernier_exercice(db, [organisation_id])
    dossiers_count = analyses_count = anomalies_count = decisions_count = 0
    # « Incomplet » ne se déduit pas d'une colonne : c'est le barème appliqué à la
    # catégorie qui le dit. Sans analyse de base à jour, le chiffre est inconnu —
    # et un zéro affiché à sa place se lirait comme « aucun dossier incomplet ».
    incomplets_count: int | None = None
    analyse_base_status: str | None = None
    if last_exercice:
        classee = _base_classee([organisation_id], last_exercice)
        dossiers_count_res = await db.execute(
            select(
                func.count(TableauDossier.id),
                func.count(TableauDossier.id).filter(TableauDossier.conclusion.is_not(None)),
                func.count(TableauDossier.id).filter(TableauDossier.anomalie_detectee.is_(True)),
            )
            .join(classee, classee.c.dossier_id == TableauDossier.id)
            .where(classee.c.rang == 1)
        )
        dossiers_count, analyses_count, anomalies_count = dossiers_count_res.one()

        analyse_res = await db.execute(
            select(TableauAnalyse)
            .where(
                TableauAnalyse.organisation_id == organisation_id,
                TableauAnalyse.exercice == last_exercice,
                TableauAnalyse.scope == "base",
            )
            .order_by(TableauAnalyse.updated_at.desc(), TableauAnalyse.id.desc())
            .limit(1)
        )
        analyse = analyse_res.scalars().first()
        analyse_base_status = analyse.status if analyse is not None else None
        if analyse is not None and analyse.status == "completed":
            analyses_count = analyse.total_dossiers
            incomplets_count = analyse.dossiers_incomplets
            anomalies_count = analyse.anomalies_count

        decisions_count_res = await db.execute(
            select(func.count(func.distinct(TableauDecision.id)))
            .join(TableauDossier, TableauDecision.dossier_id == TableauDossier.id)
            .where(
                TableauDecision.organisation_id == organisation_id,
                TableauDossier.organisation_id == organisation_id,
                TableauDossier.exercice == last_exercice,
            )
        )
        decisions_count = decisions_count_res.scalar_one() or 0

    return {
        "dossiers_importes": dossiers_count or 0,
        "dossiers_analyses": analyses_count or 0,
        "dossiers_incomplets": incomplets_count,
        "anomalies_detectees": anomalies_count,
        "decisions_a_valider": decisions_count,
        "imports_count": imports_count,
        "last_exercice": last_exercice,
        "analyse_base_status": analyse_base_status,
    }
