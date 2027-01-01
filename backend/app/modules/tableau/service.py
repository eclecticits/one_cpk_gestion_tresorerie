from __future__ import annotations

import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import unicodedata
import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from sqlalchemy import event
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import flag_modified, set_committed_value

from app.models.user import User
from app.models.organisation import Organisation
from . import corrections as corrections_service
from . import deliberations as deliberations_service
from . import gerants as gerants_service
from . import statuts_actifs as statuts_actifs_service
from . import verdict as verdict_engine
from .audit import record_tableau_audit
from .analyzer import compute_analyse_stats, detect_anomalies
from . import rapport_complet
from .rapport_complet import est_fiche_essai
from .comparison import compare_exercices
from .excel_import import parse_excel_bytes
from .models import (
    TableauAnalyse,
    TableauAnomalie,
    TableauDecision,
    TableauDossier,
    TableauImport,
    TableauCaDeclaration,
    TableauInsuranceDeclaration,
    TableauMemberIdentity,
    TableauPersonneMoraleSnapshot,
    TableauPersonnePhysiqueSnapshot,
    TableauReglagesConseil,
    TableauReport,
    TableauSourceRow,
)
from .official_reference import OfficialExpertRecord, list_official_experts_read_only
from .bilan_forco import CLE_MODE, MODE_HISTORIQUE, MODE_RETENUES, MODES, LectureBilan, lire_bilan
from .source_adapters import SOURCE_TYPES, SourceParseResult, file_sha256, parse_source_excel, row_sha256
from .report_generator import generate_analyse_report, generate_pv
from .signature import signature_commission
from .repository import (
    dernier_exercice,
    ActifAvecRetours,
    effectifs_situation,
    get_analyse_for_import,
    get_base_summary,
    get_import,
    get_stats,
    list_anomalies,
    actif_de,
    actifs_par_membre,
    statuts_declares_par_membre,
    sorties_par_membre,
    list_membres_a_completer,
    provinces_par_membre,
    list_base_tableau,
    list_dossiers,
    list_imports,
    list_reports,
)
from .sorties import sortie_payload
from .schemas import TableauDecisionCreate, TableauDossierCorrection, TableauPVCreate, TableauReportCreate


@dataclass
class ImportOutcome:
    """Résultat standardisé d'un import (aligné sur le procédé budget)."""
    imp: TableauImport
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    total: int = 0
    errors: list[dict] = field(default_factory=list)
    reprises: int = 0
    decisions_reportees: int = 0
    nouveaux_membres: int = 0
    duplicate_detected: bool = False
    source_type: str = "tableau"
    avertissements: list[str] = field(default_factory=list)


@dataclass
class PreparatoryTableauRow:
    identity_id: int
    organisation_id: int
    numero_ordre: str
    member_kind: str
    person_kind: str
    nom_denomination: str | None
    statut_professionnel: str | None
    tableau_category: str
    actif: bool | None
    cabinet_attache: str | None = None
    nif: str | None = None
    nom_employeur: str | None = None
    ca_present: bool = False
    ca_declaration_count: int = 0
    annees_ca_connues: list[int] = field(default_factory=list)
    devises_ca_connues: list[str] = field(default_factory=list)
    derniere_date_situation_ca: date | None = None
    insurance_status: str = "UNKNOWN"
    assure_source: bool | None = None
    insurance_source_mismatch: bool = False
    source_dates: dict[str, date | None] = field(default_factory=dict)
    anomaly_codes: list[str] = field(default_factory=list)
    projection_status: str = "READY"


@dataclass
class PreparatoryTableauProjection:
    evaluation_date: date
    rows: list[PreparatoryTableauRow] = field(default_factory=list)
    orphan_ca: list[TableauCaDeclaration] = field(default_factory=list)
    orphan_insurance: list[TableauInsuranceDeclaration] = field(default_factory=list)


# Les catégories corrigeables sont celles que le barème de délibération sait juger.
# Une liste tenue à part finissait par diverger : « SEC » y manquait, si bien
# qu'une société d'expertise ne pouvait plus être corrigée sans changer de
# catégorie.
_CATEGORIES_CONNUES = frozenset(verdict_engine.CATEGORIE_CRITERES)


def _norm_numero_ordre(value: str | None) -> str | None:
    """Normalisation prudente du n° d'ordre : trim, majuscules, espaces internes ôtés.

    La structure du numéro (EC/18.00062) n'est jamais retouchée : elle porte
    l'année d'inscription et sert de clé d'identité du membre au Tableau.
    """
    if not value:
        return None
    compact = "".join(str(value).strip().upper().split())
    return compact or None


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _date_situation_par_defaut(exercice: str) -> date:
    """Valeur de compatibilité pour les appels internes antérieurs au champ requis."""
    annees = [int(v) for v in re.findall(r"20\d{2}", str(exercice or ""))]
    return date(max(annees), 12, 31) if annees else _today()


_ORDER_PATTERN = re.compile(r"^(EC|SEC)/\d{2}\.\d{5}$")
# N° d'un stagiaire (ECS/24.99001) : il cède la place au N° EC à l'inscription.
_ORDER_STAGIAIRE = re.compile(r"^ECS/\d{2}\.\d{4,5}$")
#: Les fichiers dont chaque ligne est la fiche d'une personne physique.
SOURCES_PERSONNES_PHYSIQUES = ("personnes_physiques", "stagiaires")


def _classification_from_order(numero_ordre: str | None) -> tuple[str | None, str | None]:
    """Retourne le type structurel sans corriger la valeur source."""
    numero = _norm_numero_ordre(numero_ordre)
    if not numero or not _ORDER_PATTERN.fullmatch(numero):
        return None, None
    prefix = numero.split("/", 1)[0]
    return prefix, "PHYSIQUE" if prefix == "EC" else "MORALE"


def _normaliser_bool_source(value: Any) -> tuple[bool | None, bool]:
    if value is None or str(value).strip() == "":
        return None, False
    token = unicodedata.normalize("NFKD", str(value)).encode("ascii", "ignore").decode().strip().lower()
    # « N/A » est une réponse du portail (Assuré et AMLCO d'un salarié), pas une erreur.
    if token in {"n/a", "na"}:
        return None, False
    # « Actif » / « Inactif » : colonne Situation de la liste des stagiaires.
    if token in {"oui", "o", "yes", "y", "1", "true", "vrai", "x", "actif", "active"}:
        return True, False
    if token in {"non", "n", "no", "0", "false", "faux", "inactif", "inactive"}:
        return False, False
    return None, True


def _normaliser_decimal_source(value: Any) -> tuple[Decimal | None, bool]:
    if value is None or str(value).strip() == "":
        return None, False
    text = str(value).strip().replace(" ", "").replace("\u202f", "").replace(",", ".")
    try:
        return Decimal(text), False
    except (InvalidOperation, ValueError):
        return None, True


def _normaliser_ca_decimal(value: Any) -> tuple[Decimal | None, bool]:
    """Parse un montant sans perdre la valeur source."""
    if value is None or str(value).strip() == "":
        return None, False
    text = str(value).strip().replace(" ", "").replace("\u202f", "")
    if "," in text and "." in text:
        # Le dernier séparateur est généralement le séparateur décimal.
        decimal_sep = "," if text.rfind(",") > text.rfind(".") else "."
        thousands_sep = "." if decimal_sep == "," else ","
        text = text.replace(thousands_sep, "").replace(decimal_sep, ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return Decimal(text), False
    except (InvalidOperation, ValueError):
        return None, True


def _normaliser_annee_ca(value: Any) -> tuple[int | None, bool]:
    if value is None or str(value).strip() == "":
        return None, True
    try:
        year = int(str(value).strip())
    except (TypeError, ValueError):
        return None, True
    return (year, False) if 1900 <= year <= 2200 and len(str(year)) == 4 else (None, True)


def _normaliser_devise(value: Any) -> tuple[str | None, bool]:
    if value is None or str(value).strip() == "":
        return None, True
    value = str(value).strip().upper()
    return (value, False) if re.fullmatch(r"[A-Z]{3}", value) else (value, True)


def _normaliser_date_source(value: Any) -> tuple[date | None, bool]:
    if value is None or str(value).strip() == "":
        return None, False
    if isinstance(value, datetime):
        return value.date(), False
    if isinstance(value, date):
        return value, False
    # La date nulle du portail s'exporte « 30/11/-0001 » : elle veut dire « non renseignée ».
    if str(value).strip() in {"30/11/-0001", "0000-00-00"}:
        return None, False
    try:
        return datetime.fromisoformat(str(value).strip()).date(), False
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(str(value).strip(), fmt).date(), False
        except ValueError:
            continue
    return None, True


def _normaliser_presence_assurance(value: Any) -> tuple[bool | None, date | None, bool]:
    """Accepte les anciens Oui/Non et les dates du modèle Assurance CP."""
    presence, bool_bad = _normaliser_bool_source(value)
    if not bool_bad:
        return presence, None, False
    parsed_date, date_bad = _normaliser_date_source(value)
    if not date_bad and parsed_date is not None:
        return True, parsed_date, False
    return None, None, True


def _normaliser_statut(value: Any) -> str | None:
    token = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode().lower()
    token = " ".join(token.replace("_", " ").replace("-", " ").split())
    return {
        "en cabinet": "EN_CABINET",
        "cabinet": "EN_CABINET",
        "independant": "INDEPENDANT",
        "salarie": "SALARIE",
        "stagiaire": "STAGIAIRE",
    }.get(token)


def _looks_like_sec(value: Any) -> bool:
    return bool(value and re.fullmatch(r"SEC/\d{2}\.\d{5}", _norm_numero_ordre(str(value)) or ""))


def _looks_like_nif(value: Any) -> bool:
    return bool(value and re.fullmatch(r"[A-Z]\d{7}[A-Z]", str(value).strip().upper()))


def _exercice_annee(exercice: str | None) -> int | None:
    m = re.search(r"(20\d{2})", str(exercice or ""))
    return int(m.group(1)) if m else None


_MEMO_COTISATIONS = "tableau_cotisations_notes"
_MEMO_GERANTS = "tableau_gerants"


def _oublier_cotisations(session, *_args) -> None:
    """Une écriture (un paiement, une note) rend le calcul mémorisé caduc."""
    session.info.pop(_MEMO_COTISATIONS, None)
    session.info.pop(_MEMO_GERANTS, None)


for _evenement in ("after_flush", "after_commit", "after_rollback"):
    event.listen(Session, _evenement, _oublier_cotisations)


async def _situation_gerant(
    db: AsyncSession, organisation_id: int, exercice: str | None, categorie: str | None, nom: str | None,
    reglages: verdict_engine.TableauReglages,
) -> dict[str, Any] | None:
    """Où en est l'associé gérant de la société ; None si la condition n'est pas exigée."""
    if categorie not in ("Société", "SEC") or not gerants_service.condition_active(reglages):
        return None
    # Il faut toutes les personnes physiques du conseil, même hors de la page affichée :
    # une seule lecture par requête.
    memo = db.info.setdefault(_MEMO_GERANTS, {})
    if (organisation_id, exercice) not in memo:
        memo[(organisation_id, exercice)] = await gerants_service.gerants_du_conseil(db, organisation_id, exercice)
    return memo[(organisation_id, exercice)].situation(nom)


async def _cotisations_notes(db: AsyncSession, organisation_id: int, exercice: str | None) -> dict[str, dict[str, Any]]:
    """La cotisation de chaque membre selon les notes de débit, par n° d'ordre rapproché.

    Lecture seule : le Tableau n'écrit rien dans les notes de débit, il lit la
    même situation que l'onglet « Situation des membres ». Un membre sans
    cotisation émise n'y figure pas.
    """
    from app.services.notes_debit_situation import cotisations_par_numero

    annee = _exercice_annee(exercice)
    if annee is None:
        return {}
    # Calcul coûteux, demandé par la Base et par les retours : une fois par requête.
    memo = db.info.setdefault(_MEMO_COTISATIONS, {})
    if (organisation_id, annee) not in memo:
        memo[(organisation_id, annee)] = await cotisations_par_numero(db, organisation_id, annee)
    return memo[(organisation_id, annee)]


def _etat_cotisation(
    numero_ordre: str | None,
    categorie: str | None,
    valeur_import: bool | None,
    cotisations: dict[str, dict[str, Any]],
    reglages: verdict_engine.TableauReglages | None = None,
) -> str | None:
    """payee / partielle / non_payee selon la définition de la catégorie (voir `verdict.etat_cotisation`)."""
    from app.services.notes_debit_import import cle_numero_ordre

    notes = cotisations.get(cle_numero_ordre(numero_ordre)) if numero_ordre else None
    return verdict_engine.etat_cotisation(categorie, notes, valeur_import, reglages)


def _cotisation_effective(
    numero_ordre: str | None,
    valeur_import: bool | None,
    cotisations: dict[str, dict[str, Any]],
    categorie: str | None = None,
    reglages: verdict_engine.TableauReglages | None = None,
) -> bool | None:
    """Les notes de débit font foi quand le membre en a ; sinon, ce que disait l'import."""
    etat = _etat_cotisation(numero_ordre, categorie, valeur_import, cotisations, reglages)
    return None if etat is None else etat == "payee"


def _cotisation_partielle(
    numero_ordre: str | None,
    cotisations: dict[str, dict[str, Any]],
    categorie: str | None = None,
    reglages: verdict_engine.TableauReglages | None = None,
) -> bool:
    """Le membre a commencé à payer sans solder ce que sa catégorie exige."""
    return _etat_cotisation(numero_ordre, categorie, None, cotisations, reglages) == "partielle"


def valider_date_situation(exercice: str, date_situation: date) -> None:
    """Refuse une date sans rapport avec l'exercice annoncé.

    L'exercice N se termine en N+1 : un fichier extrait en janvier 2027 décrit
    encore l'exercice 2026. L'année suivante est donc admise, mais pas une date
    à venir : ce fichier primerait ensuite sur tous les vrais.
    """
    annees = {int(v) for v in re.findall(r"20\d{2}", str(exercice or ""))}
    if not annees:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="L'exercice doit contenir une année sur quatre chiffres.",
        )
    if date_situation.year in annees:
        return
    suivante = max(annees) + 1
    if date_situation.year != suivante:
        attendues = ", ".join(str(v) for v in sorted(annees))
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"La date de situation doit appartenir à l'exercice ({attendues}) ou à l'année qui le suit ({suivante}).",
        )
    # Un jour de marge : le serveur compte en UTC, le poste à l'heure locale.
    if date_situation > _today() + timedelta(days=1):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Pour un fichier établi en {suivante}, la date de situation ne peut pas être à venir.",
        )


def _anciennete_annees(numero_ordre: str | None, exercice: str | None) -> tuple[int | None, int | None]:
    """Année d'inscription lue dans le n° d'ordre, et ancienneté à l'exercice traité."""
    annee_inscription = verdict_engine.annee_ordre(numero_ordre)
    annee_exercice = _exercice_annee(exercice)
    if annee_inscription is None or annee_exercice is None:
        return annee_inscription, None
    return annee_inscription, max(0, annee_exercice - annee_inscription)


def _rang_situation(dossier: TableauDossier) -> tuple[date, datetime, int]:
    """Position d'une situation dans le temps métier : date du fichier, puis import."""
    imp = dossier.import_ref
    situation_date = imp.date_situation if imp and imp.date_situation else dossier.created_at.date()
    import_created = imp.created_at if imp and imp.created_at else dossier.created_at
    return situation_date, import_created, dossier.import_id


def _rang_fraicheur(dossier: TableauDossier) -> tuple[date, datetime, int, int]:
    """Fraîcheur d'une situation : sa position dans le temps, puis son rang d'insertion."""
    return (*_rang_situation(dossier), dossier.id or 0)


# Champs qu'un import peut reprendre de la situation précédente quand sa cellule est
# vide. Le parser distingue l'absence d'information (None) d'un « NON » ou d'un 0
# explicites : seule l'absence déclenche la reprise, jamais une infirmation.
_CHAMPS_REPRENABLES = (
    "prenom", "sexe", "date_naissance", "age", "nif", "email", "telephone",
    "adresse", "cabinet", "statut_membre", "anciennete", "categorie",
    "cotisation_payee", "cotisation_montant", "heures_forco", "assurance",
    "chiffre_affaires",
)


def _valeur_absente(champ: str, valeur: Any) -> bool:
    if valeur is None or valeur == "":
        return True
    # Le parser écrit « Inconnu » quand la feuille ne permet pas de trancher.
    return champ == "categorie" and valeur == "Inconnu"


def _valeur_json(valeur: Any) -> Any:
    if isinstance(valeur, (datetime, date)):
        return valeur.isoformat()
    if isinstance(valeur, Decimal):
        return float(valeur)
    return valeur


async def _invalider_analyses(
    db: AsyncSession,
    organisation_id: int,
    exercice: str,
    *,
    scopes: set[str] | None = None,
    dossier_id: int | None = None,
    import_id: int | None = None,
) -> None:
    """Marque les calculs touchés comme obsolètes sans effacer leur historique."""
    q = select(TableauAnalyse).where(
        TableauAnalyse.organisation_id == organisation_id,
        TableauAnalyse.exercice == exercice,
        TableauAnalyse.status == "completed",
    )
    if scopes:
        q = q.where(TableauAnalyse.scope.in_(scopes))
    if dossier_id is not None or import_id is not None:
        cibles = []
        if dossier_id is not None:
            cibles.append(TableauAnalyse.source_dossier_ids.contains([dossier_id]))
        if import_id is not None:
            cibles.append(TableauAnalyse.import_id == import_id)
        q = q.where(or_(*cibles))
    for analyse in (await db.execute(q)).scalars().all():
        analyse.status = "stale"
        analyse.updated_at = datetime.now(timezone.utc)


async def _situations_precedentes(
    db: AsyncSession,
    organisation_id: int,
    exercice: str,
    numeros: set[str],
    rang_import: tuple[date, datetime, int],
) -> dict[str, TableauDossier]:
    """Dernière situation connue de chaque membre, antérieure au fichier importé.

    L'antériorité s'apprécie au sens métier. Un fichier de mars téléversé après
    celui de juin reprend donc la situation qui le précédait vraiment, et jamais
    une information postérieure à ce qu'il décrit.
    """
    if not numeros:
        return {}
    res = await db.execute(
        select(TableauDossier)
        .options(selectinload(TableauDossier.import_ref))
        .where(
            TableauDossier.organisation_id == organisation_id,
            TableauDossier.exercice == exercice,
            TableauDossier.numero_ordre.in_(numeros),
        )
    )
    precedentes: dict[str, TableauDossier] = {}
    for candidat in res.scalars().all():
        numero = _norm_numero_ordre(candidat.numero_ordre)
        if not numero:
            continue
        rang = _rang_situation(candidat)
        if rang >= rang_import:
            continue
        retenu = precedentes.get(numero)
        if retenu is None or rang > _rang_situation(retenu):
            precedentes[numero] = candidat
    return precedentes


async def _numeros_deja_connus(
    db: AsyncSession,
    organisation_id: int,
    numeros: set[str],
    import_id: int,
) -> set[str]:
    """N° d'ordre que le Tableau de ce conseil connaissait déjà avant cet import.

    Tous exercices confondus : un membre n'est nouveau qu'une fois, et le rester
    d'un exercice à l'autre n'aurait pas de sens.
    """
    if not numeros:
        return set()
    res = await db.execute(
        select(TableauDossier.numero_ordre)
        .where(
            TableauDossier.organisation_id == organisation_id,
            TableauDossier.numero_ordre.in_(numeros),
            TableauDossier.import_id != import_id,
        )
        .distinct()
    )
    return {n for n in (_norm_numero_ordre(v) for v in res.scalars().all()) if n}


def _reprendre_valeurs_manquantes(row: dict[str, Any], precedente: TableauDossier) -> list[dict]:
    """Complète les cellules vides du fichier par la dernière valeur connue.

    Une actualisation dit ce qui a changé ; ce qu'elle ne dit pas ne doit pas
    disparaître de la base pour autant.
    """
    reprises: list[dict] = []
    for champ in _CHAMPS_REPRENABLES:
        if not _valeur_absente(champ, row.get(champ)):
            continue
        valeur = getattr(precedente, champ, None)
        if _valeur_absente(champ, valeur):
            continue
        row[champ] = valeur
        reprises.append({
            "champ": champ,
            "valeur": _valeur_json(valeur),
            "depuis_import": precedente.import_id,
        })
    return reprises


def _set_situation(dossier: TableauDossier, courante: bool, motif: str, **extra: Any) -> None:
    raw = dict(dossier.raw_data or {})
    situation = dict(raw.get("situation") or {})
    situation["courante"] = courante
    situation["motif"] = motif
    situation.update(extra)
    raw["situation"] = situation
    dossier.raw_data = raw
    flag_modified(dossier, "raw_data")


async def _marquer_situations_courantes(db: AsyncSession, dossiers: list[TableauDossier]) -> None:
    """Désigne, pour chaque n° d'ordre touché, la situation qui fait foi sur l'exercice.

    Le Tableau conserve tous les imports : plusieurs situations coexistent donc
    pour un même membre. La plus récente au sens métier — la date de situation du
    fichier, pas la date de téléversement — l'emporte, de sorte que réimporter par
    erreur un ancien fichier ne fait pas revenir la situation opérationnelle en
    arrière. Organisation et exercice étant constants sur un import, une seule
    requête ramène toutes les situations concurrentes.
    """
    numeros: set[str] = set()
    for dossier in dossiers:
        numero = _norm_numero_ordre(dossier.numero_ordre)
        if numero:
            numeros.add(numero)
        else:
            _set_situation(dossier, False, "n° d'ordre absent : situation non rattachable")
    if not numeros:
        return

    res = await db.execute(
        select(TableauDossier)
        .options(selectinload(TableauDossier.import_ref))
        .where(
            TableauDossier.organisation_id.in_({d.organisation_id for d in dossiers}),
            TableauDossier.exercice.in_({d.exercice for d in dossiers}),
            TableauDossier.numero_ordre.in_(numeros),
        )
    )
    groupes: dict[tuple[int, str, str], list[TableauDossier]] = {}
    for candidat in res.scalars().all():
        numero = _norm_numero_ordre(candidat.numero_ordre)
        if numero:
            groupes.setdefault((candidat.organisation_id, candidat.exercice, numero), []).append(candidat)

    for candidats in groupes.values():
        courante = max(candidats, key=_rang_fraicheur)
        date_situation = (
            courante.import_ref.date_situation.isoformat()
            if courante.import_ref and courante.import_ref.date_situation
            else None
        )
        for candidat in candidats:
            est_courante = candidat.id == courante.id
            _set_situation(
                candidat,
                est_courante,
                "situation la plus récente pour ce membre sur l'exercice"
                if est_courante
                else "remplacée par une situation plus récente",
                import_id=courante.import_id,
                date_situation=date_situation,
            )


# Une décision de commission ne fixe une conclusion que si elle en nomme une ;
# les autres (« reporté », « à revoir »…) sont tracées sans rien trancher.
_CONCLUSIONS_DECIDEES = {
    "INSCRIT": verdict_engine.INSCRIT,
    "NONINSCRIT": verdict_engine.NON_INSCRIT,
    "ADELIBERER": verdict_engine.A_DELIBERER,
    # Les libellés affichés désignent les mêmes conclusions.
    "ENREGLE": verdict_engine.INSCRIT,
    "NONENREGLE": verdict_engine.NON_INSCRIT,
}


def _conclusion_de_decision(decision: str | None) -> str | None:
    """Conclusion fixée par une décision de commission, si elle en fixe une."""
    if not decision:
        return None
    sans_accent = unicodedata.normalize("NFKD", str(decision).upper())
    cle = "".join(c for c in sans_accent if c.isalnum())
    return _CONCLUSIONS_DECIDEES.get(cle)


def _decision_json(decision: TableauDecision) -> dict[str, Any]:
    return {
        "decision_id": decision.id,
        "dossier_id": decision.dossier_id,
        "type_decision": decision.type_decision,
        "decision": decision.decision,
        "motif": decision.motif,
        "prise_le": decision.created_at.isoformat() if decision.created_at else None,
    }


def _cle_decision(numero_ordre: str | None, nom: str | None, prenom: str | None) -> str | None:
    """Identité d'un membre pour lui rattacher une décision de commission.

    Le n° d'ordre fait foi. À défaut — cas des dossiers « à compléter », qui sont
    précisément ceux que la commission délibère — le nom prend le relais : sans
    cela, une décision prise sur un membre sans numéro n'était ni reportée d'un
    import à l'autre, ni reprise au procès-verbal.
    """
    numero = _norm_numero_ordre(numero_ordre)
    if numero:
        return f"ordre:{numero}"
    nom_seul = " ".join(str(nom or "").split()).lower()
    if not nom_seul:
        return None
    return f"nom:{nom_seul}|{' '.join(str(prenom or '').split()).lower()}"


def _cles_homonymes(cles: Iterable[str | None]) -> set[str]:
    """Clés de repli portées par plusieurs personnes du lot examiné.

    Deux homonymes sans n° d'ordre ne sont pas distinguables : plutôt que
    d'appliquer à l'un la décision prise sur l'autre, on n'applique rien et le
    procès-verbal signale la décision comme non rattachée.
    """
    vues: dict[str, int] = {}
    for cle in cles:
        if cle and cle.startswith("nom:"):
            vues[cle] = vues.get(cle, 0) + 1
    return {cle for cle, total in vues.items() if total > 1}


async def _decisions_par_membre(
    db: AsyncSession,
    organisation_id: int,
    exercice: str,
) -> dict[str, list[TableauDecision]]:
    """Décisions de la commission rattachées au membre, et non au seul import délibéré.

    Une décision est prise sur le dossier d'un import donné ; elle engage pourtant
    le membre pour tout l'exercice. On la retrouve donc par son identité — n°
    d'ordre, ou nom à défaut — afin qu'un import ultérieur ne la fasse pas
    disparaître. La plus récente prime.
    """
    res = await db.execute(
        select(TableauDecision, TableauDossier.numero_ordre, TableauDossier.nom, TableauDossier.prenom)
        .join(TableauDossier, TableauDecision.dossier_id == TableauDossier.id)
        .where(
            TableauDecision.organisation_id == organisation_id,
            TableauDossier.exercice == exercice,
        )
        .order_by(TableauDecision.created_at.desc(), TableauDecision.id.desc())
    )
    groupes: dict[str, list[TableauDecision]] = {}
    for decision, numero_ordre, nom, prenom in res.all():
        cle = _cle_decision(numero_ordre, nom, prenom)
        if cle:
            groupes.setdefault(cle, []).append(decision)
    return groupes


def _appliquer_decisions(
    dossiers: list[TableauDossier],
    verdicts: dict[int, dict],
    decisions_par_membre: dict[str, list[TableauDecision]],
) -> dict[int, dict]:
    """Fait primer ce que la commission a tranché sur le verdict automatique.

    Le verdict écarté est conservé : si les données importées depuis la
    délibération conduiraient désormais à une autre conclusion, la divergence est
    signalée pour que la commission puisse revoir sa décision — mais jamais
    appliquée dans son dos.
    """
    cles = {d.id: _cle_decision(d.numero_ordre, d.nom, d.prenom) for d in dossiers}
    homonymes = _cles_homonymes(cles.values())

    appliquees: dict[int, dict] = {}
    for dossier in dossiers:
        cle = cles[dossier.id]
        if not cle or cle in homonymes:
            continue
        retenue = conclusion_decidee = None
        for prise in decisions_par_membre.get(cle, []):
            conclusion = _conclusion_de_decision(prise.decision)
            if conclusion:
                retenue, conclusion_decidee = prise, conclusion
                break
        if not retenue:
            continue

        automatique = verdicts.get(dossier.id, {})
        conclusion_auto = automatique.get("conclusion")
        verdicts[dossier.id] = {
            **automatique,
            "conclusion": conclusion_decidee,
            "motif": retenue.motif or f"Décision de la commission ({retenue.type_decision})",
        }
        appliquees[dossier.id] = {
            **_decision_json(retenue),
            "verdict_automatique": conclusion_auto,
            "diverge": bool(conclusion_auto) and conclusion_auto != conclusion_decidee,
        }
    return appliquees


def _valider_lignes(rows: list[dict]) -> list[dict]:
    """Contrôles non bloquants ligne par ligne -> [{ligne, champ, message}]."""
    errors: list[dict] = []
    for idx, row in enumerate(rows):
        origine = row.get("raw_data") or {}
        # La ligne du classeur : un rang dans la liste ne dit rien dès qu'il y a
        # plusieurs feuilles ou des lignes de titre.
        ligne = origine.get("ligne") or idx + 2
        nom = row.get("nom") or row.get("numero_ordre") or "?"
        categorie = row.get("categorie")

        def signaler(champ: str, message: str) -> None:
            erreur = {"ligne": ligne, "champ": champ, "message": message}
            if origine.get("sheet"):
                erreur["feuille"] = origine["sheet"]
            errors.append(erreur)

        if not row.get("nom"):
            signaler("nom", f"Nom manquant ({nom})")
        if not row.get("numero_ordre"):
            signaler("numero_ordre", f"N° d'ordre manquant ({nom})")
        if categorie in (None, "", "Inconnu"):
            signaler("categorie", f"Catégorie non reconnue ({nom})")
        if verdict_engine.libelle_anciennete(row.get("numero_ordre"), _exercice_annee(row.get("exercice"))) == verdict_engine.ANCIENNETE_A_VERIFIER:
            signaler("numero_ordre", f"Année du N° d'ordre postérieure à l'exercice ({nom})")
        if categorie in ("EC Indépendant", "Société") and not row.get("nif"):
            signaler("nif", f"{'Indépendant' if categorie == 'EC Indépendant' else 'Société'} sans NIF ({nom})")
        if "cabinet" in row and not row["cabinet"]:
            if categorie == "EC Cabinet":
                signaler("cabinet", f"Cabinet d'attache manquant ({nom})")
            elif categorie == "EC Salarié":
                signaler("employeur", f"Employeur manquant ({nom})")
    return errors


def _colonnes_source(parsed_rows: list[Any]) -> dict[str, dict[str, list[str]]]:
    """Ordre des colonnes par feuille : `raw_data` (JSONB) ne le conserve pas."""
    colonnes: dict[str, list[str]] = {}
    for parsed in parsed_rows:
        colonnes.setdefault(parsed.feuille, list(parsed.raw_data))
    return {"colonnes_source": colonnes}


async def export_import_annote(db: AsyncSession, organisation_id: int, import_id: int) -> tuple[bytes, str]:
    """Le fichier importé, lignes signalées en rouge. Renvoie (octets, nom_fichier)."""
    from .import_report import build_import_report, nom_fichier_annote

    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    rows = (await db.execute(
        select(TableauSourceRow)
        .where(TableauSourceRow.import_id == imp.id, TableauSourceRow.organisation_id == organisation_id)
        .order_by(TableauSourceRow.id.asc())
    )).scalars().all()
    colonnes = (imp.metadata_json or {}).get("colonnes_source") or {}
    provinces = None
    if imp.source_type == "bilan_forco":
        provinces = {
            numero: province
            for (_, numero), province in (await provinces_par_membre(db, [organisation_id], imp.exercice)).items()
        }
    contenu = build_import_report(rows, colonnes, provinces=provinces, bilan_mode=imp.bilan_mode)
    return contenu, nom_fichier_annote(imp.file_name)


async def import_excel(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    file_name: str,
    content: bytes,
    exercice: str,
    date_situation: date | None = None,
) -> ImportOutcome:
    content_hash = file_sha256(content)
    duplicate_res = await db.execute(
        select(TableauImport).where(
            TableauImport.organisation_id == organisation_id,
            TableauImport.source_type == "tableau",
            TableauImport.exercice == exercice,
            TableauImport.date_situation == (date_situation or _date_situation_par_defaut(exercice)),
            TableauImport.file_sha256 == content_hash,
        ).order_by(TableauImport.id.desc()).limit(1)
    )
    duplicate = duplicate_res.scalars().first()
    if duplicate is not None:
        return ImportOutcome(imp=duplicate, total=duplicate.total_rows, duplicate_detected=True)

    rows, errors = parse_excel_bytes(content, exercice)
    situation_date = date_situation or _date_situation_par_defaut(exercice)

    if date_situation is not None:
        valider_date_situation(exercice, date_situation)

    # Les réglages ne voyagent pas avec les imports : `reglages_conseil` les lit à
    # part, et aucun import ne peut les faire revenir aux valeurs initiales.
    imp = TableauImport(
        organisation_id=organisation_id,
        user_id=user.id,
        exercice=exercice,
        date_situation=situation_date,
        source_type="tableau",
        file_name=file_name,
        file_sha256=content_hash,
        file_size=len(content),
        status="processing" if not errors else "error",
        total_rows=len(rows),
        imported_rows=0,
        accepted_rows=0,
        rejected_rows=0,
        error_count=len(errors),
        error_message="; ".join(errors) if errors else None,
        metadata_json=None,
    )
    db.add(imp)
    await db.flush()

    # Erreur bloquante : fichier illisible / en-tête introuvable
    if errors and not rows:
        await db.commit()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="; ".join(errors))

    for row in rows:
        row["numero_ordre"] = _norm_numero_ordre(row.get("numero_ordre")) or row.get("numero_ordre")

    # Une seule requête ramène la situation précédente de tous les membres du fichier.
    rang_import = (situation_date, imp.created_at, imp.id)
    numeros = {n for n in (_norm_numero_ordre(r.get("numero_ordre")) for r in rows) if n}
    precedentes = await _situations_precedentes(db, organisation_id, exercice, numeros, rang_import)
    decisions = await _decisions_par_membre(db, organisation_id, exercice)
    homonymes_import = _cles_homonymes(
        _cle_decision(r.get("numero_ordre"), r.get("nom"), r.get("prenom")) for r in rows
    )
    deja_connus = await _numeros_deja_connus(db, organisation_id, numeros, imp.id)
    total_reprises = 0
    total_decisions = 0
    nouveaux_vus: set[str] = set()

    dossiers: list[TableauDossier] = []
    for row in rows:
        annee_inscription, anciennete_annees = _anciennete_annees(row.get("numero_ordre"), exercice)
        numero = _norm_numero_ordre(row.get("numero_ordre"))
        precedente = precedentes.get(numero) if numero else None
        reprises = _reprendre_valeurs_manquantes(row, precedente) if precedente else []
        total_reprises += len(reprises)

        raw = dict(row.get("raw_data") or {})
        if reprises:
            raw["situation"] = {**(raw.get("situation") or {}), "reprises": reprises}
        if numero:
            nouveau = numero not in deja_connus
            raw["situation"] = {**(raw.get("situation") or {}), "nouveau": nouveau}
            if nouveau:
                nouveaux_vus.add(numero)
        cle_decision = _cle_decision(row.get("numero_ordre"), row.get("nom"), row.get("prenom"))
        prises = decisions.get(cle_decision) if cle_decision and cle_decision not in homonymes_import else None
        # Le n° d'ordre fait foi. Le libellé du fichier ne sert que s'il est illisible.
        libelle = verdict_engine.libelle_anciennete(row.get("numero_ordre"), _exercice_annee(exercice))
        if libelle:
            if row.get("anciennete") and row["anciennete"] != libelle:
                raw["anciennete_source"] = row["anciennete"]
            row["anciennete"] = libelle
        if prises:
            # La commission a déjà statué sur ce membre : la nouvelle situation en
            # porte la mémoire, pour qu'aucun import ne l'efface en silence.
            raw["decisions"] = [_decision_json(p) for p in prises]
            total_decisions += 1
        raw["source_import"] = {
            "file_name": file_name,
            "exercice": exercice,
            "import_id": imp.id,
            "date_situation": situation_date.isoformat(),
        }
        row["raw_data"] = raw

        dossier = TableauDossier(
            organisation_id=organisation_id,
            import_id=imp.id,
            annee_inscription=annee_inscription,
            anciennete_annees=anciennete_annees,
            **{k: v for k, v in row.items() if k != "id"},
        )
        db.add(dossier)
        dossiers.append(dossier)

    await db.flush()
    await _marquer_situations_courantes(db, dossiers)
    await _invalider_analyses(db, organisation_id, exercice, scopes={"base"})

    row_errors = _valider_lignes(rows)
    imp.imported_rows = len(rows)
    imp.accepted_rows = len(rows)
    imp.rejected_rows = 0
    imp.error_count = len(row_errors)
    imp.status = "completed"
    # Le snapshot brut est conservé même pour l'ancien format Tableau. Si le
    # parseur générique ne reconnaît pas une feuille, le flux historique reste
    # prioritaire et l'import métier n'est pas bloqué.
    raw_snapshot = parse_source_excel(content, "tableau")
    # Les signalements suivent la ligne brute : le fichier annoté en a besoin.
    signalements: dict[tuple[str, int], list[dict]] = {}
    for erreur in row_errors:
        signalements.setdefault((str(erreur.get("feuille") or ""), erreur["ligne"]), []).append(erreur)
    for parsed in raw_snapshot.rows:
        signales = signalements.pop((parsed.feuille, parsed.line_number), [])
        erreurs_ligne = [*parsed.errors, *signales]
        db.add(TableauSourceRow(
            organisation_id=organisation_id,
            import_id=imp.id,
            feuille=parsed.feuille,
            line_number=parsed.line_number,
            raw_data=parsed.raw_data,
            row_hash=row_sha256(parsed.raw_data),
            # Ces contrôles sont non bloquants : la ligne figure bien dans le dossier.
            normalization_status="warning" if erreurs_ligne else "accepted",
            normalization_errors=erreurs_ligne or None,
            business_key_candidate=parsed.business_key_candidate,
        ))
    # Une feuille lue par le parseur historique mais pas par le générique : sa ligne
    # signalée doit rester visible dans le fichier annoté.
    for (feuille, ligne), signales in signalements.items():
        raw_data = {"Message": " ; ".join(str(s.get("message") or "") for s in signales)}
        db.add(TableauSourceRow(
            organisation_id=organisation_id,
            import_id=imp.id,
            feuille=feuille,
            line_number=ligne,
            raw_data=raw_data,
            row_hash=row_sha256(raw_data),
            normalization_status="warning",
            normalization_errors=signales,
        ))
    imp.metadata_json = {**(imp.metadata_json or {}), **_colonnes_source(raw_snapshot.rows)}
    await db.commit()

    return ImportOutcome(
        imp=imp,
        imported=len(rows),
        updated=0,
        skipped=0,
        total=len(rows),
        errors=row_errors,
        reprises=total_reprises,
        decisions_reportees=total_decisions,
        nouveaux_membres=len(nouveaux_vus),
        source_type="tableau",
    )


async def import_source_snapshot(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    file_name: str,
    content: bytes,
    source_type: str,
    exercice: str,
    date_situation: date,
    bilan_mode: int | None = None,
    enregistrer: bool = True,
) -> ImportOutcome:
    """Importe une source détaillée jusqu'au snapshot/contrôle uniquement.

    `bilan_mode` ne vaut que pour le BilanForco (mode 1 par défaut) ; un fichier
    refusé n'y laisse aucune trace. `enregistrer=False` écrit sans valider la
    transaction : l'appelant l'annule (aperçu).
    """
    if source_type not in SOURCE_TYPES or source_type == "tableau":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Type de source détaillée invalide")
    if source_type == "bilan_forco":
        bilan_mode = MODE_HISTORIQUE if bilan_mode is None else bilan_mode
        if bilan_mode not in MODES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Mode d'import du BilanForco inconnu")
    else:
        bilan_mode = None
    valider_date_situation(exercice, date_situation)
    digest = file_sha256(content)
    existing_res = await db.execute(
        select(TableauImport).where(
            TableauImport.organisation_id == organisation_id,
            TableauImport.source_type == source_type,
            # En janvier, le même fichier peut servir à l'exercice clos et au nouveau.
            TableauImport.exercice == exercice,
            TableauImport.date_situation == date_situation,
            TableauImport.file_sha256 == digest,
            # Le même fichier dans l'autre mode est un autre import.
            *([func.coalesce(TableauImport.bilan_mode, MODE_HISTORIQUE) == bilan_mode] if bilan_mode else []),
        ).order_by(TableauImport.id.desc()).limit(1)
    )
    existing = existing_res.scalars().first()
    if existing is not None:
        return ImportOutcome(imp=existing, total=existing.total_rows, duplicate_detected=True, source_type=source_type)

    lecture: LectureBilan | None = None
    if bilan_mode:
        lecture = lire_bilan(content, _exercice_annee(exercice), bilan_mode)
        if lecture.refus:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Import refusé. " + " ".join(lecture.refus),
            )
        if bilan_mode == MODE_RETENUES:
            await _signaler_provinces_introuvables(db, organisation_id, exercice, lecture)
        parsed = SourceParseResult(lecture.rows, lecture.errors)
    else:
        parsed = parse_source_excel(content, source_type)
    official_rows = (
        await list_official_experts_read_only(db)
        if source_type in {*SOURCES_PERSONNES_PHYSIQUES, "personnes_morales"}
        else []
    )
    imp = TableauImport(
        organisation_id=organisation_id,
        user_id=user.id,
        exercice=exercice,
        date_situation=date_situation,
        source_type=source_type,
        bilan_mode=bilan_mode,
        file_name=file_name,
        file_sha256=digest,
        file_size=len(content),
        status="processing",
        total_rows=len(parsed.rows),
        imported_rows=0,
        accepted_rows=0,
        rejected_rows=0,
        error_count=len(parsed.errors),
        error_message=(
            # Le détail est sur chaque ligne ; des dizaines d'écarts de Σ mis bout à bout seraient illisibles.
            (f"{len({(e.get('feuille'), e.get('ligne')) for e in parsed.errors})} ligne(s) signalée(s)" if parsed.errors else None)
            if bilan_mode == MODE_RETENUES
            else "; ".join(str(item.get("message", "")) for item in parsed.errors) or None
        ),
        metadata_json={
            "pipeline": "raw_snapshot_only", "source_type": source_type,
            **({"bilan_mode": bilan_mode, "annees": lecture.annees} if lecture else {}),
        },
    )
    db.add(imp)
    try:
        await db.flush()
        source_row_objects: list[tuple[Any, TableauSourceRow]] = []
        for parsed_row in parsed.rows:
            has_error = bool(parsed_row.errors)
            source_row = TableauSourceRow(
                organisation_id=organisation_id,
                import_id=imp.id,
                feuille=parsed_row.feuille,
                line_number=parsed_row.line_number,
                raw_data=parsed_row.raw_data,
                row_hash=row_sha256(parsed_row.raw_data),
                normalization_status="error" if has_error else "accepted",
                normalization_errors=parsed_row.errors or None,
                business_key_candidate=parsed_row.business_key_candidate,
            )
            db.add(source_row)
            source_row_objects.append((parsed_row, source_row))
        await db.flush()

        if source_type in {*SOURCES_PERSONNES_PHYSIQUES, "personnes_morales", "chiffres_affaires", "assurances"}:
            for parsed_row, source_row in source_row_objects:
                if source_type == "chiffres_affaires":
                    await _materialize_ca_declaration(db, imp=imp, parsed_row=parsed_row, source_row=source_row)
                elif source_type == "assurances":
                    await _materialize_insurance_declaration(db, imp=imp, parsed_row=parsed_row, source_row=source_row)
                else:
                    await _materialize_member_snapshot(
                        db,
                        imp=imp,
                        source_type=source_type,
                        parsed_row=parsed_row,
                        source_row=source_row,
                        official_rows=official_rows,
                    )

        rejected = sum(1 for _parsed, source_row in source_row_objects if source_row.normalization_status == "blocking")
        accepted = len(source_row_objects) - rejected
        imp.accepted_rows = accepted
        imp.rejected_rows = rejected
        imp.imported_rows = accepted
        imp.status = "error" if not parsed.rows else ("partial" if rejected or parsed.errors else "completed")
        imp.error_count = len(parsed.errors) + rejected
        imp.metadata_json = {**(imp.metadata_json or {}), **_colonnes_source(parsed.rows)}
        if enregistrer:
            await db.commit()
        else:
            await db.flush()
    except Exception:
        await db.rollback()
        raise
    return ImportOutcome(
        imp=imp,
        imported=accepted,
        skipped=rejected,
        total=len(parsed.rows),
        # Les anomalies relevées à la matérialisation comptent aussi : sans elles,
        # le rapport annonce zéro avertissement sur des lignes marquées « warning ».
        # Celles d'une ligne y figurent déjà : seules s'y ajoutent celles du fichier.
        errors=[error for error in parsed.errors if error.get("champ") != "numero_ordre"] + [
            {**error, "feuille": source_row.feuille}
            for _parsed, source_row in source_row_objects
            for error in (source_row.normalization_errors or [])
        ],
        duplicate_detected=False,
        source_type=source_type,
        avertissements=lecture.avertissements if lecture else [],
    )


async def _signaler_provinces_introuvables(
    db: AsyncSession, organisation_id: int, exercice: str, lecture: LectureBilan,
) -> None:
    """La province absente du fichier se lit dans la Base ; introuvables, on dit combien.

    Un seul avertissement pour le fichier : une synthèse nationale liste des centaines
    de membres d'autres conseils, et les signaler un à un noierait les écarts de Σ.
    """
    sans_province = [r for r in lecture.rows if not str(r.normalized_data.get("province_attache") or "").strip()]
    if not sans_province:
        return
    provinces = await provinces_par_membre(db, [organisation_id], exercice)
    introuvables = sum(
        1 for r in sans_province
        if (organisation_id, _norm_numero_ordre(r.business_key_candidate) or "") not in provinces
    )
    if introuvables:
        lecture.avertissements.append(
            f"Province absente du fichier et introuvable dans la Base pour {introuvables} ligne(s) : "
            "elle affichera « — »."
        )


async def apercu_bilan_forco(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    file_name: str,
    content: bytes,
    exercice: str,
    date_situation: date,
    bilan_mode: int | None = None,
) -> dict[str, Any]:
    """Ce que donnerait l'import d'un BilanForco, sans rien enregistrer.

    Le bilan est importé pour de bon dans une transaction annulée ensuite : les
    verdicts annoncés sont ceux que la Base calculerait, pas une estimation.
    """
    if bilan_mode is not None and bilan_mode not in MODES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Mode d'import du BilanForco inconnu")
    valider_date_situation(exercice, date_situation)
    lecture = lire_bilan(content, _exercice_annee(exercice), bilan_mode)
    resultat: dict[str, Any] = {
        "mode_propose": lecture.mode_propose,
        "mode": lecture.mode,
        "refus": lecture.refus,
        "avertissements": lecture.avertissements,
        "annees": lecture.annees,
        "colonnes_presentes": lecture.colonnes_presentes,
        "lignes": len(lecture.rows),
        "ecarts_sigma": lecture.ecarts_sigma,
        "deja_importe": False,
        "deviennent_en_regle": [],
        "ne_sont_plus_en_regle": [],
        "autres_changements": 0,
        "membres_autre_mode": 0,
    }
    if lecture.refus:
        return resultat

    if lecture.mode == MODE_RETENUES:
        await _signaler_provinces_introuvables(db, organisation_id, exercice, lecture)

    async def situation() -> dict[tuple[str, str], tuple[str | None, int | None]]:
        base = await get_base_tableau(db, [organisation_id], exercice=exercice)
        membres: dict[tuple[str, str], tuple[str | None, int | None]] = {}
        for ligne in [*base["dossiers"], *base["membres_a_completer"]]:
            lire = ligne.get if isinstance(ligne, dict) else (lambda cle, source=ligne: getattr(source, cle, None))
            bilan = lire("heures_bilan")
            membres[(lire("numero_ordre") or "", lire("nom") or "")] = (
                lire("conclusion"), bilan.get(CLE_MODE) if isinstance(bilan, dict) else None,
            )
        return membres

    try:
        avant = await situation()
        outcome = await import_source_snapshot(
            db, user, organisation_id, file_name, content, "bilan_forco", exercice, date_situation,
            bilan_mode=lecture.mode, enregistrer=False,
        )
        if outcome.duplicate_detected:
            resultat["deja_importe"] = True
            return resultat
        apres = await situation()
    finally:
        await db.rollback()

    for cle in sorted(apres, key=lambda c: c[1]):
        nouvelle, mode_lu = apres[cle]
        ancienne = avant.get(cle, (None, None))[0]
        if mode_lu is not None and mode_lu != lecture.mode:
            resultat["membres_autre_mode"] += 1
        if nouvelle == ancienne:
            continue
        membre = {"numero_ordre": cle[0], "nom": cle[1]}
        if nouvelle == verdict_engine.INSCRIT:
            resultat["deviennent_en_regle"].append(membre)
        elif ancienne == verdict_engine.INSCRIT:
            resultat["ne_sont_plus_en_regle"].append(membre)
        else:
            resultat["autres_changements"] += 1
    return resultat


def _extract_order_from_member(value: Any) -> str | None:
    match = re.search(
        r"\b(?:(?:EC|SEC)/\d{2}\.\d{5}|[A-Z]{1,10}/[A-Z0-9.-]+)\b",
        str(value or "").upper(),
    )
    return _norm_numero_ordre(match.group(0)) if match else None


def _normaliser_annee_assurance(value: Any) -> tuple[int | None, bool]:
    return _normaliser_annee_ca(value)


async def _materialize_insurance_declaration(db: AsyncSession, *, imp: TableauImport, parsed_row: Any, source_row: TableauSourceRow) -> None:
    data = dict(parsed_row.normalized_data or {})
    errors = list(source_row.normalization_errors or [])
    line = parsed_row.line_number
    membre = data.get("membre")
    numero = _extract_order_from_member(membre)
    identity = None
    if not numero:
        _ajouter_anomalie(errors, ligne=line, champ="membre", message="Numéro d'ordre absent ou invalide", severity="WARNING")
    else:
        identity = (await db.execute(select(TableauMemberIdentity).where(
            TableauMemberIdentity.organisation_id == imp.organisation_id,
            TableauMemberIdentity.numero_ordre_normalise == numero,
        ).limit(1))).scalars().first()
        if identity is None:
            _ajouter_anomalie(errors, ligne=line, champ="membre", message="Membre non rapproché", severity="WARNING")
    declared, declaration_date, declared_bad = _normaliser_presence_assurance(data.get("declare"))
    subscribed, subscription_date, subscribed_bad = _normaliser_presence_assurance(data.get("souscrit"))
    end_date, end_bad = _normaliser_date_source(data.get("fin_couverture"))
    year, year_bad = _normaliser_annee_assurance(data.get("annee_souscription"))
    if declared_bad:
        _ajouter_anomalie(errors, ligne=line, champ="declare", message="Déclaré ambigu", severity="WARNING")
    elif _colonne_vide(data, "declare"):
        _ajouter_anomalie(errors, ligne=line, champ="declare", message="Déclaré manquant", severity="WARNING")
    if subscribed_bad:
        _ajouter_anomalie(errors, ligne=line, champ="souscrit", message="Souscrit ambigu", severity="WARNING")
    elif _colonne_vide(data, "souscrit"):
        _ajouter_anomalie(errors, ligne=line, champ="souscrit", message="Souscrit manquant", severity="WARNING")
    if end_bad:
        _ajouter_anomalie(errors, ligne=line, champ="fin_couverture", message="Fin de couverture invalide", severity="WARNING")
    elif subscribed is True and _colonne_vide(data, "fin_couverture"):
        _ajouter_anomalie(errors, ligne=line, champ="fin_couverture", message="Fin de couverture manquante", severity="WARNING")
    if _colonne_vide(data, "annee_souscription"):
        _ajouter_anomalie(errors, ligne=line, champ="annee_souscription", message="Année de souscription manquante", severity="WARNING")
    elif year_bad and "annee_souscription" in data:
        _ajouter_anomalie(errors, ligne=line, champ="annee_souscription", message="Année de souscription invalide", severity="WARNING")
    insurer_source = data.get("assureur")
    insurer_normalized = " ".join(str(insurer_source).strip().split()).casefold() if insurer_source not in (None, "") else None
    if subscribed is True and not insurer_normalized:
        _ajouter_anomalie(errors, ligne=line, champ="assureur", message="Souscrit sans assureur", severity="WARNING")
    period_source = data.get("periode")
    period_normalized = " ".join(str(period_source).strip().split()) if period_source not in (None, "") else None
    duplicate = (await db.execute(select(TableauInsuranceDeclaration.id).where(
        TableauInsuranceDeclaration.source_import_id == imp.id,
        TableauInsuranceDeclaration.row_hash == source_row.row_hash,
    ).limit(1))).scalar_one_or_none()
    if duplicate is not None:
        _ajouter_anomalie(errors, ligne=line, champ="ligne", message="Doublon exact dans le même import", severity="WARNING")
    if identity and year is not None:
        previous = (await db.execute(select(TableauInsuranceDeclaration).where(
            TableauInsuranceDeclaration.organisation_id == imp.organisation_id,
            TableauInsuranceDeclaration.member_identity_id == identity.id,
            TableauInsuranceDeclaration.annee_souscription == year,
        ).limit(20))).scalars().all()
        if any(p.souscrit_normalise is not None and subscribed is not None and p.souscrit_normalise != subscribed for p in previous):
            _ajouter_anomalie(errors, ligne=line, champ="souscrit", message="Déclarations contradictoires pour le même membre et la même année", severity="WARNING")
    source_row.business_key_candidate = numero or parsed_row.business_key_candidate
    source_row.normalization_errors = errors or None
    source_row.normalization_status = "warning" if errors else "accepted"
    db.add(TableauInsuranceDeclaration(
        organisation_id=imp.organisation_id, source_import_id=imp.id, source_row_id=source_row.id,
        member_identity_id=identity.id if identity else None, membre_source=str(membre) if membre is not None else None,
        numero_ordre_source=str(membre) if membre is not None else None, numero_ordre_normalise=numero,
        declare_source=str(data.get("declare")) if data.get("declare") is not None else None,
        declare_normalise=declared, date_declaration=declaration_date,
        souscrit_source=str(data.get("souscrit")) if data.get("souscrit") is not None else None,
        souscrit_normalise=subscribed, date_souscription=subscription_date,
        fin_couverture_source=str(data.get("fin_couverture")) if data.get("fin_couverture") is not None else None,
        fin_couverture=end_date, annee_souscription_source=str(data.get("annee_souscription")) if data.get("annee_souscription") is not None else None,
        annee_souscription=year, assureur_source=str(insurer_source) if insurer_source is not None else None,
        assureur_normalise=insurer_normalized, periode_source=str(period_source) if period_source is not None else None,
        periode_normalisee=period_normalized, date_situation=imp.date_situation, row_hash=source_row.row_hash,
    ))


async def get_insurance_declarations_at_date(db: AsyncSession, organisation_id: int, numero_ordre: str | None, situation_date: date) -> list[TableauInsuranceDeclaration]:
    numero = _norm_numero_ordre(numero_ordre)
    query = select(TableauInsuranceDeclaration).where(
        TableauInsuranceDeclaration.organisation_id == organisation_id,
        TableauInsuranceDeclaration.date_situation <= situation_date,
    )
    if numero:
        query = query.where(TableauInsuranceDeclaration.numero_ordre_normalise == numero)
    return list((await db.execute(query.order_by(TableauInsuranceDeclaration.date_situation.asc(), TableauInsuranceDeclaration.created_at.asc(), TableauInsuranceDeclaration.id.asc()))).scalars().all())


async def insurance_status_at_date(db: AsyncSession, organisation_id: int, numero_ordre: str, evaluated_date: date) -> str:
    declarations = await get_insurance_declarations_at_date(db, organisation_id, numero_ordre, evaluated_date)
    return _insurance_status_from_declarations(declarations, evaluated_date)


def _insurance_status_from_declarations(declarations: list[TableauInsuranceDeclaration], evaluated_date: date) -> str:
    if not declarations:
        return "UNKNOWN"
    has_unknown = False
    for declaration in declarations:
        if declaration.souscrit_normalise is False:
            return "FALSE"
        if declaration.souscrit_normalise is True:
            if declaration.fin_couverture is None:
                has_unknown = True
            elif declaration.fin_couverture >= evaluated_date:
                return "TRUE"
            else:
                return "FALSE"
        else:
            has_unknown = True
    return "UNKNOWN" if has_unknown else "FALSE"


async def build_preparatory_tableau_at_date(
    db: AsyncSession, organisation_id: int, evaluation_date: date
) -> PreparatoryTableauProjection:
    """Construit une projection explicable, sans lire le Tableau historique."""
    identities = (await db.execute(select(TableauMemberIdentity).where(
        TableauMemberIdentity.organisation_id == organisation_id,
    ).order_by(TableauMemberIdentity.id.asc()))).scalars().all()
    pp_snapshots = (await db.execute(select(TableauPersonnePhysiqueSnapshot).where(
        TableauPersonnePhysiqueSnapshot.organisation_id == organisation_id,
        TableauPersonnePhysiqueSnapshot.date_situation <= evaluation_date,
    ).order_by(TableauPersonnePhysiqueSnapshot.date_situation.desc(), TableauPersonnePhysiqueSnapshot.created_at.desc(), TableauPersonnePhysiqueSnapshot.id.desc()))).scalars().all()
    pm_snapshots = (await db.execute(select(TableauPersonneMoraleSnapshot).where(
        TableauPersonneMoraleSnapshot.organisation_id == organisation_id,
        TableauPersonneMoraleSnapshot.date_situation <= evaluation_date,
    ).order_by(TableauPersonneMoraleSnapshot.date_situation.desc(), TableauPersonneMoraleSnapshot.created_at.desc(), TableauPersonneMoraleSnapshot.id.desc()))).scalars().all()
    ca_rows = (await db.execute(select(TableauCaDeclaration).where(
        TableauCaDeclaration.organisation_id == organisation_id,
        TableauCaDeclaration.date_situation <= evaluation_date,
    ))).scalars().all()
    insurance_rows = (await db.execute(select(TableauInsuranceDeclaration).where(
        TableauInsuranceDeclaration.organisation_id == organisation_id,
        TableauInsuranceDeclaration.date_situation <= evaluation_date,
    ))).scalars().all()
    pp_by_identity: dict[int, list[TableauPersonnePhysiqueSnapshot]] = {}
    pm_by_identity: dict[int, list[TableauPersonneMoraleSnapshot]] = {}
    for snapshot in pp_snapshots:
        if snapshot.identity_id is not None:
            pp_by_identity.setdefault(snapshot.identity_id, []).append(snapshot)
    for snapshot in pm_snapshots:
        if snapshot.identity_id is not None:
            pm_by_identity.setdefault(snapshot.identity_id, []).append(snapshot)
    ca_by_identity: dict[int, list[TableauCaDeclaration]] = {}
    for declaration in ca_rows:
        if declaration.member_identity_id is not None:
            ca_by_identity.setdefault(declaration.member_identity_id, []).append(declaration)
    result = PreparatoryTableauProjection(evaluation_date=evaluation_date)
    result.orphan_ca = [row for row in ca_rows if row.member_identity_id is None]
    result.orphan_insurance = [row for row in insurance_rows if row.member_identity_id is None]
    insurance_by_identity: dict[int, list[TableauInsuranceDeclaration]] = {}
    for declaration in insurance_rows:
        if declaration.member_identity_id is not None:
            insurance_by_identity.setdefault(declaration.member_identity_id, []).append(declaration)
    for identity in identities:
        pp = pp_by_identity.get(identity.id, [])
        pm = pm_by_identity.get(identity.id, [])
        anomalies: list[str] = []
        if not pp and not pm:
            anomalies.append("IDENTITY_WITHOUT_SNAPSHOT")
        if identity.member_kind == "EC" and pm:
            anomalies.append("EC_WITH_PM_SNAPSHOT")
        if identity.member_kind == "SEC" and pp:
            anomalies.append("SEC_WITH_PP_SNAPSHOT")
        if pp and pm:
            anomalies.append("MULTIPLE_PERSON_KINDS")
        snapshots = pp if pp else pm
        snapshot = snapshots[0] if snapshots else None
        if len([s for s in snapshots if s.date_situation == snapshot.date_situation]) > 1 if snapshot else False:
            anomalies.append("AMBIGUOUS_SNAPSHOT_DATE")
        if snapshot is not None:
            status = snapshot.statut_normalise if isinstance(snapshot, TableauPersonnePhysiqueSnapshot) else None
            category = "Société" if identity.member_kind == "SEC" else {"EN_CABINET": "EC Cabinet", "INDEPENDANT": "EC Indépendant", "SALARIE": "EC Salarié", "STAGIAIRE": "Stagiaire"}.get(status, "UNKNOWN")
            name = snapshot.nom if isinstance(snapshot, TableauPersonnePhysiqueSnapshot) else snapshot.societe
            actif = getattr(snapshot, "actif", None)
            cabinet = getattr(snapshot, "cabinet_attache", None)
            nif = getattr(snapshot, "nif", None)
            employer = getattr(snapshot, "nom_employeur", None)
            assure = getattr(snapshot, "assure_synthetique", None)
            source_date = snapshot.date_situation
            if identity.member_kind == "EC" and status is None:
                anomalies.append("UNKNOWN_PP_STATUS")
        else:
            category = "Société" if identity.member_kind == "SEC" else "UNKNOWN"
            name = actif = cabinet = nif = employer = assure = source_date = status = None
        declarations = ca_by_identity.get(identity.id, [])
        ca_valid = [d for d in declarations if d.ca_present]
        insurance_status = _insurance_status_from_declarations(insurance_by_identity.get(identity.id, []), evaluation_date)
        if assure is not None and insurance_status != "UNKNOWN" and assure != (insurance_status == "TRUE"):
            anomalies.append("INSURANCE_SOURCE_MISMATCH")
        if any(d.member_identity_id is None for d in ca_rows):
            pass
        row = PreparatoryTableauRow(
            identity_id=identity.id, organisation_id=organisation_id, numero_ordre=identity.numero_ordre,
            member_kind=identity.member_kind, person_kind=identity.person_kind, nom_denomination=name,
            statut_professionnel=status, tableau_category=category, actif=actif, cabinet_attache=cabinet,
            nif=nif, nom_employeur=employer, ca_present=bool(ca_valid), ca_declaration_count=len(declarations),
            annees_ca_connues=sorted({d.annee for d in declarations if d.annee is not None}),
            devises_ca_connues=sorted({d.devise_normalisee for d in declarations if d.devise_normalisee}),
            derniere_date_situation_ca=max((d.date_situation for d in declarations), default=None),
            insurance_status=insurance_status, assure_source=assure, insurance_source_mismatch="INSURANCE_SOURCE_MISMATCH" in anomalies,
            source_dates={"personne": source_date, "ca": max((d.date_situation for d in declarations), default=None), "assurance": max((d.date_situation for d in insurance_by_identity.get(identity.id, [])), default=None)},
            anomaly_codes=anomalies, projection_status="BLOCKED" if any(code in {"IDENTITY_WITHOUT_SNAPSHOT", "EC_WITH_PM_SNAPSHOT", "SEC_WITH_PP_SNAPSHOT", "MULTIPLE_PERSON_KINDS"} for code in anomalies) else ("WARNING" if anomalies else "READY"),
        )
        result.rows.append(row)
    return result


async def _materialize_ca_declaration(db: AsyncSession, *, imp: TableauImport, parsed_row: Any, source_row: TableauSourceRow) -> None:
    data = dict(parsed_row.normalized_data or {})
    errors = list(source_row.normalization_errors or [])
    line = parsed_row.line_number
    raw_numero = data.get("numero_ordre")
    numero = _norm_numero_ordre(raw_numero)
    identity = None
    if not numero:
        _ajouter_anomalie(errors, ligne=line, champ="numero_ordre", message="N° d'ordre absent ou invalide", severity="ERROR")
    else:
        identity = (await db.execute(select(TableauMemberIdentity).where(
            TableauMemberIdentity.organisation_id == imp.organisation_id,
            TableauMemberIdentity.numero_ordre_normalise == numero,
        ).limit(1))).scalars().first()
        if identity is None:
            _ajouter_anomalie(errors, ligne=line, champ="numero_ordre", message="Membre non rapproché", severity="WARNING")
    annee, annee_bad = _normaliser_annee_ca(data.get("annee"))
    devise, devise_bad = _normaliser_devise(data.get("devise"))
    facture, facture_bad = _normaliser_ca_decimal(data.get("ca_facture"))
    collecte, collecte_bad = _normaliser_ca_decimal(data.get("ca_collecte"))
    date_maj, date_bad = _normaliser_date_source(data.get("date_mise_a_jour"))
    actif, actif_bad = _normaliser_bool_source(data.get("actif"))
    if _colonne_vide(data, "membre"):
        _ajouter_anomalie(errors, ligne=line, champ="membre", message="Membre manquant", severity="WARNING")
    # Dire ce qui manque plutôt qu'une « valeur invalide » sur une cellule vide.
    for champ, libelle, severity in (
        ("annee", "Année manquante", "ERROR"), ("devise", "Devise manquante", "WARNING"),
        ("ca_facture", "CA facturé manquant", "WARNING"), ("ca_collecte", "CA collecté manquant", "WARNING"),
    ):
        if _colonne_vide(data, champ):
            _ajouter_anomalie(errors, ligne=line, champ=champ, message=libelle, severity=severity)
    for champ, bad, severity in (
        ("annee", annee_bad, "ERROR"), ("devise", devise_bad, "WARNING"),
        ("ca_facture", facture_bad, "ERROR"), ("ca_collecte", collecte_bad, "ERROR"),
        ("date_mise_a_jour", date_bad, "WARNING"), ("actif", actif_bad, "WARNING"),
    ):
        if bad and not _colonne_vide(data, champ) and champ in data:
            _ajouter_anomalie(errors, ligne=line, champ=champ, message="Valeur invalide ou inconnue", severity=severity)
    if facture is not None and collecte is not None and collecte > facture:
        _ajouter_anomalie(errors, ligne=line, champ="ca_collecte", message="CA collecté supérieur au CA facturé", severity="WARNING")
    if data.get("membre") and identity and str(data.get("membre")).strip().lower() != str(identity.numero_ordre).strip().lower():
        # Le libellé Membre est descriptif, il ne remplace jamais le rapprochement par numéro.
        pp = (await db.execute(select(TableauPersonnePhysiqueSnapshot.nom).where(
            TableauPersonnePhysiqueSnapshot.identity_id == identity.id
        ).order_by(TableauPersonnePhysiqueSnapshot.date_situation.desc()).limit(1))).scalar_one_or_none()
        pm = (await db.execute(select(TableauPersonneMoraleSnapshot.societe).where(
            TableauPersonneMoraleSnapshot.identity_id == identity.id
        ).order_by(TableauPersonneMoraleSnapshot.date_situation.desc()).limit(1))).scalar_one_or_none()
        known_label = pp or pm
        if known_label and str(data.get("membre")).strip().casefold() != str(known_label).strip().casefold():
            _ajouter_anomalie(errors, ligne=line, champ="membre", message="Libellé Membre divergent de l'identité préparatoire", severity="WARNING")
    duplicate = (await db.execute(select(TableauCaDeclaration.id).where(
        TableauCaDeclaration.source_import_id == imp.id,
        TableauCaDeclaration.row_hash == source_row.row_hash,
    ).limit(1))).scalar_one_or_none()
    if duplicate is not None:
        _ajouter_anomalie(errors, ligne=line, champ="ligne", message="Doublon exact dans le même import", severity="WARNING")
    source_row.business_key_candidate = numero or parsed_row.business_key_candidate
    source_row.normalization_errors = errors or None
    source_row.normalization_status = "error" if any(e.get("severity") == "ERROR" for e in errors) else ("warning" if errors else "accepted")
    db.add(TableauCaDeclaration(
        organisation_id=imp.organisation_id,
        source_import_id=imp.id,
        source_row_id=source_row.id,
        member_identity_id=identity.id if identity else None,
        numero_ordre_source=str(raw_numero) if raw_numero is not None else None,
        numero_ordre_normalise=numero,
        membre_libelle_source=str(data.get("membre")) if data.get("membre") is not None else None,
        actif_source=str(data.get("actif")) if data.get("actif") is not None else None,
        actif_normalise=actif,
        annee=annee,
        devise_source=str(data.get("devise")) if data.get("devise") is not None else None,
        devise_normalisee=devise,
        ca_facture_source=str(data.get("ca_facture")) if data.get("ca_facture") is not None else None,
        ca_facture=facture,
        ca_collecte_source=str(data.get("ca_collecte")) if data.get("ca_collecte") is not None else None,
        ca_collecte=collecte,
        date_mise_a_jour_source=str(data.get("date_mise_a_jour")) if data.get("date_mise_a_jour") is not None else None,
        date_mise_a_jour=date_maj,
        date_situation=imp.date_situation,
        row_hash=source_row.row_hash,
        ca_present=facture is not None or collecte is not None,
    ))


async def get_ca_declarations_at_date(
    db: AsyncSession, organisation_id: int, numero_ordre: str | None, situation_date: date
) -> list[TableauCaDeclaration]:
    """Retourne toutes les observations CA connues à une date donnée.

    Cette fonction ne sélectionne pas une « ligne courante » : plusieurs déclarations
    pour une même année ou devise restent visibles. La projection métier sera définie
    ultérieurement.
    """
    numero = _norm_numero_ordre(numero_ordre)
    query = select(TableauCaDeclaration).where(
        TableauCaDeclaration.organisation_id == organisation_id,
        TableauCaDeclaration.date_situation <= situation_date,
    )
    if numero:
        query = query.where(TableauCaDeclaration.numero_ordre_normalise == numero)
    return list((await db.execute(query.order_by(
        TableauCaDeclaration.date_situation.asc(), TableauCaDeclaration.created_at.asc(), TableauCaDeclaration.id.asc()
    ))).scalars().all())


async def ca_present_at_date(
    db: AsyncSession, organisation_id: int, numero_ordre: str, situation_date: date
) -> bool:
    declarations = await get_ca_declarations_at_date(db, organisation_id, numero_ordre, situation_date)
    return any(row.ca_present for row in declarations)


def _date_iso(value: Any) -> date | None:
    """Une date rangée en texte ISO dans raw_data ; illisible ou absente : aucune."""
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def _texte_source(value: Any, longueur: int) -> str | None:
    texte = " ".join(str(value).split()) if value is not None else ""
    return texte[:longueur] or None


def _colonne_vide(data: dict[str, Any], champ: str) -> bool:
    """La colonne existe et la cellule est vide. L'absence de la colonne ne dit rien du membre."""
    return champ in data and (data[champ] is None or not str(data[champ]).strip())


def _ajouter_anomalie(errors: list[dict[str, Any]], *, ligne: int, champ: str, message: str, severity: str) -> None:
    errors.append({"ligne": ligne, "champ": champ, "message": message, "severity": severity})


async def _materialize_member_snapshot(
    db: AsyncSession,
    *,
    imp: TableauImport,
    source_type: str,
    parsed_row: Any,
    source_row: TableauSourceRow,
    official_rows: list[OfficialExpertRecord],
) -> None:
    """Crée une identité/snapshot PP ou PM sans jamais corriger la source."""
    data = dict(parsed_row.normalized_data or {})
    errors = list(source_row.normalization_errors or [])
    line = parsed_row.line_number
    raw_numero = data.get("numero_ordre")
    numero = _norm_numero_ordre(raw_numero)
    member_kind, _expected_person_kind = _classification_from_order(numero)
    stagiaires = source_type == "stagiaires"
    physique = source_type in SOURCES_PERSONNES_PHYSIQUES
    # Un N° de stagiaire (ECS/…) est le format attendu de son fichier : une
    # personne physique, sans format historique à signaler.
    numero_stagiaire = bool(numero and _ORDER_STAGIAIRE.fullmatch(numero))
    if numero_stagiaire:
        member_kind = "EC"

    # Aucune information manquante n'écarte une ligne : elle est conservée, signalée
    # et, sans numéro exploitable, simplement non rattachée à un membre.
    if not numero:
        _ajouter_anomalie(errors, ligne=line, champ="numero_ordre", message="N° d'ordre absent ou invalide", severity="WARNING")
    expected_kind = "EC" if physique else "SEC"
    expected_person = "PHYSIQUE" if physique else "MORALE"
    if member_kind and member_kind != expected_kind:
        _ajouter_anomalie(
            errors,
            ligne=line,
            champ="numero_ordre",
            message=f"Préfixe {member_kind} incompatible avec la source {source_type}",
            severity="WARNING",
        )
    if stagiaires and member_kind == "EC" and not numero_stagiaire:
        # Signalé, jamais tranché : un expert inscrit n'a pas sa place dans ce fichier.
        _ajouter_anomalie(
            errors,
            ligne=line,
            champ="numero_ordre",
            message="N° d'expert inscrit dans le fichier des stagiaires",
            severity="WARNING",
        )
    if verdict_engine.libelle_anciennete(numero, _exercice_annee(imp.exercice)) == verdict_engine.ANCIENNETE_A_VERIFIER:
        _ajouter_anomalie(errors, ligne=line, champ="numero_ordre", message="Année du N° d'ordre postérieure à l'exercice", severity="WARNING")
    if numero and member_kind is None:
        _ajouter_anomalie(
            errors,
            ligne=line,
            champ="numero_ordre",
            message="Format historique/non standard accepté ; type déterminé par la source",
            severity="WARNING",
        )
    if not data.get("membre") or not str(data.get("membre")).strip():
        _ajouter_anomalie(errors, ligne=line, champ="nom" if expected_person == "PHYSIQUE" else "societe", message="Identité absente", severity="WARNING")

    identity: TableauMemberIdentity | None = None
    if numero:
        exact_matches = [row for row in official_rows if row.numero_ordre_normalise == numero]
        reference_status = "UNRESOLVED"
        reference_match_method = None
        expert_comptable_id = None
        match_metadata: dict[str, Any] = {}
        if len(exact_matches) == 1:
            reference_status = "MATCHED_OFFICIAL"
            reference_match_method = "EXACT_ORDER"
            expert_comptable_id = exact_matches[0].id
        elif len(exact_matches) > 1:
            reference_status = "AMBIGUOUS"
            match_metadata["candidate_official_ids"] = [str(row.id) for row in exact_matches]
            match_metadata["reason"] = "DUPLICATE_NORMALIZED_ORDER"
        else:
            reference_status = "ABSENT_DU_REFERENTIEL"
            candidate_ids: dict[str, set[str]] = {"name": set(), "email": set(), "phone": set()}
            source_name = " ".join(str(data.get("membre") or "").casefold().split())
            source_email = str(data.get("email") or "").strip().casefold()
            source_phone = "".join(ch for ch in str(data.get("telephone") or "") if ch.isdigit())
            for official in official_rows:
                official_name = " ".join(str(official.values.get("nom_denomination") or "").casefold().split())
                official_email = str(official.values.get("email") or "").strip().casefold()
                official_phone = "".join(ch for ch in str(official.values.get("telephone") or "") if ch.isdigit())
                if source_name and source_name == official_name:
                    candidate_ids["name"].add(str(official.id))
                if source_email and source_email == official_email:
                    candidate_ids["email"].add(str(official.id))
                if source_phone and source_phone == official_phone:
                    candidate_ids["phone"].add(str(official.id))
            match_metadata["suggested_candidates"] = {
                signal: sorted(values) for signal, values in candidate_ids.items() if values
            }
            candidate_union = set().union(*candidate_ids.values())
            if len(candidate_union) > 1:
                reference_status = "AMBIGUOUS"
                match_metadata["reason"] = "MULTIPLE_WEAK_CANDIDATES"
            elif len(candidate_union) == 1:
                reference_status = "UNRESOLVED"
                match_metadata["reason"] = "WEAK_CANDIDATE_REQUIRES_REVIEW"
        identity_res = await db.execute(
            select(TableauMemberIdentity).where(
                TableauMemberIdentity.organisation_id == imp.organisation_id,
                TableauMemberIdentity.numero_ordre_normalise == numero,
            ).order_by(TableauMemberIdentity.id.asc()).limit(1)
        )
        identity = identity_res.scalars().first()
        if identity is None:
            identity = TableauMemberIdentity(
                organisation_id=imp.organisation_id,
                numero_ordre=numero,
                numero_ordre_normalise=numero,
                expert_comptable_id=expert_comptable_id,
                member_kind=member_kind or expected_kind,
                person_kind=expected_person,
                classification_status="classified" if member_kind else "legacy_order",
                reference_status=reference_status,
                reference_match_method=reference_match_method,
                reference_match_metadata=match_metadata or None,
                origin_type="PP" if physique else "PM",
                first_seen_at=imp.created_at,
                first_seen_import_id=imp.id,
                last_seen_at=imp.created_at,
                last_seen_import_id=imp.id,
            )
            db.add(identity)
            await db.flush()
        else:
            if identity.member_kind != (member_kind or expected_kind) or identity.person_kind != expected_person:
                _ajouter_anomalie(errors, ligne=line, champ="numero_ordre", message="Collision de classification PP/PM", severity="WARNING")
                identity = None
            else:
                if (
                    identity.expert_comptable_id is not None
                    and expert_comptable_id is not None
                    and identity.expert_comptable_id != expert_comptable_id
                ):
                    # Une nouvelle ligne ne déplace jamais silencieusement une
                    # liaison officielle déjà établie vers un autre expert.
                    identity.reference_status = "AMBIGUOUS"
                    identity.reference_match_method = None
                    identity.reference_match_metadata = {
                        "reason": "EXISTING_OFFICIAL_LINK_CONFLICT",
                        "existing_official_id": str(identity.expert_comptable_id),
                        "candidate_official_id": str(expert_comptable_id),
                    }
                elif identity.expert_comptable_id is not None and expert_comptable_id is None:
                    # Conserver la liaison, mais exiger une revue si le numéro
                    # importé ne retrouve plus exactement l'expert courant.
                    identity.reference_status = "UNRESOLVED"
                    identity.reference_match_method = None
                    identity.reference_match_metadata = {
                        **match_metadata,
                        "reason": "EXISTING_LINK_ORDER_REQUIRES_REVIEW",
                        "existing_official_id": str(identity.expert_comptable_id),
                    }
                else:
                    identity.expert_comptable_id = expert_comptable_id
                    identity.reference_status = reference_status
                    identity.reference_match_method = reference_match_method
                    identity.reference_match_metadata = match_metadata or None
                identity.last_seen_at = imp.created_at
                identity.last_seen_import_id = imp.id

    source_row.business_key_candidate = numero or parsed_row.business_key_candidate
    if errors:
        source_row.normalization_errors = errors
    error = any(e.get("severity") == "ERROR" for e in errors)
    warning = any(e.get("severity") == "WARNING" for e in errors)
    source_row.normalization_status = "error" if error else ("warning" if warning else "accepted")

    identity_id = identity.id if identity is not None else None
    nom_source = str(data.get("membre") or "").strip()

    if physique:
        actif, actif_bad = _normaliser_bool_source(data.get("actif"))
        assure, assure_bad = _normaliser_bool_source(data.get("assure"))
        amlco, amlco_bad = _normaliser_bool_source(data.get("amlco"))
        naissance, naissance_bad = _normaliser_date_source(data.get("date_naissance"))
        pct120, pct120_bad = _normaliser_decimal_source(data.get("pourcentage_120_for"))
        pct80, pct80_bad = _normaliser_decimal_source(data.get("pourcentage_80_for"))
        for champ, bad in (("actif", actif_bad), ("assure", assure_bad), ("amlco", amlco_bad), ("date_naissance", naissance_bad), ("pourcentage_120_for", pct120_bad), ("pourcentage_80_for", pct80_bad)):
            if bad:
                _ajouter_anomalie(errors, ligne=line, champ=champ, message="Valeur inconnue ou invalide", severity="WARNING")
        statut_source = str(data.get("statut")) if data.get("statut") is not None else None
        if stagiaires:
            # Le fichier dit la catégorie : chacune de ses lignes est un stagiaire.
            statut_source = statut_source or "Stagiaire"
            statut_normalise = "STAGIAIRE"
        else:
            statut_normalise = _normaliser_statut(data.get("statut"))
        if statut_source and statut_normalise is None:
            _ajouter_anomalie(errors, ligne=line, champ="statut", message="Statut professionnel inconnu", severity="WARNING")
        numero_impot = str(data.get("numero_impot")).strip() if data.get("numero_impot") not in (None, "") else None
        cabinet_attache = nif = nom_employeur = None
        maitre_stage = cabinet_stage = debut_stage = None
        if statut_normalise == "EN_CABINET":
            contextual_value = data.get("cabinet_attache")
            cabinet_attache = str(contextual_value).strip() if contextual_value not in (None, "") else None
            # Le modèle PP CP n'a pas cette colonne : son absence ne dit rien du membre.
            if not cabinet_attache and "cabinet_attache" in data:
                _ajouter_anomalie(errors, ligne=line, champ="cabinet_attache", message="EN_CABINET sans cabinet d'attache", severity="WARNING")
        elif statut_normalise == "INDEPENDANT":
            # Dans le modèle PP CP, le NIF est intitulé « N° impôt ».
            contextual_value = data.get("nif") or numero_impot
            if contextual_value not in (None, "") and _looks_like_sec(contextual_value):
                _ajouter_anomalie(errors, ligne=line, champ="nif", message="Référence SEC dans un champ NIF d'indépendant", severity="WARNING")
            else:
                nif = str(contextual_value).strip() if contextual_value not in (None, "") else None
            if not nif:
                _ajouter_anomalie(errors, ligne=line, champ="nif", message="Indépendant sans NIF", severity="WARNING")
        elif statut_normalise == "SALARIE":
            contextual_value = data.get("nom_employeur")
            if contextual_value not in (None, "") and _looks_like_nif(contextual_value):
                _ajouter_anomalie(errors, ligne=line, champ="nom_employeur", message="Valeur ressemblant à un NIF chez un salarié", severity="WARNING")
            else:
                nom_employeur = str(contextual_value).strip() if contextual_value not in (None, "") else None
            if not nom_employeur and "nom_employeur" in data:
                _ajouter_anomalie(errors, ligne=line, champ="nom_employeur", message="SALARIE sans employeur", severity="WARNING")
        elif statut_normalise == "STAGIAIRE":
            maitre_stage = _texte_source(data.get("maitre_stage"), 200)
            cabinet_stage = _texte_source(data.get("cabinet_stage"), 200)
            debut_stage, debut_bad = _normaliser_date_source(data.get("date_debut_stage"))
            if debut_bad:
                _ajouter_anomalie(
                    errors, ligne=line, champ="date_debut_stage",
                    message="Date de début du stage illisible (attendu JJ/MM/AAAA) : laissée vide", severity="WARNING",
                )
        elif statut_source:
            _ajouter_anomalie(errors, ligne=line, champ="statut", message="Statut inconnu : valeur contextuelle non interprétée", severity="WARNING")
        snapshot = TableauPersonnePhysiqueSnapshot(
            organisation_id=imp.organisation_id,
            source_import_id=imp.id,
            source_row_id=source_row.id,
            identity_id=identity_id,
            date_situation=imp.date_situation,
            numero_ordre=numero or "",
            nom=nom_source,
            sexe=str(data.get("sexe")).strip() if data.get("sexe") is not None else None,
            actif=actif,
            date_naissance=naissance,
            telephone=str(data.get("telephone")).strip() if data.get("telephone") is not None else None,
            email=str(data.get("email")).strip().lower() if data.get("email") is not None else None,
            province_attache=str(data.get("province_attache")).strip() if data.get("province_attache") is not None else None,
            ville=str(data.get("ville")).strip() if data.get("ville") is not None else None,
            adresse=str(data.get("adresse")).strip() if data.get("adresse") is not None else None,
            statut_source=statut_source,
            statut_normalise=statut_normalise,
            cabinet_attache=cabinet_attache,
            numero_impot=numero_impot,
            nif=nif,
            nom_employeur=nom_employeur,
            assure_synthetique=assure,
            amlco=amlco,
            pourcentage_120_for=pct120,
            pourcentage_80_for=pct80,
            maitre_stage=maitre_stage,
            cabinet_stage=cabinet_stage,
            date_debut_stage=debut_stage,
        )
    else:
        assure, assure_bad = _normaliser_bool_source(data.get("assure"))
        solde, solde_bad = _normaliser_decimal_source(data.get("solde"))
        cotisation_raw = data.get("cotisation")
        cotisation_normalisee: dict | None = None
        cot_bool, cot_bool_bad = _normaliser_bool_source(cotisation_raw)
        if cot_bool_bad:
            cot_decimal, cot_decimal_bad = _normaliser_decimal_source(cotisation_raw)
            if not cot_decimal_bad:
                cotisation_normalisee = {"kind": "decimal", "value": str(cot_decimal)}
            elif cotisation_raw not in (None, ""):
                _ajouter_anomalie(errors, ligne=line, champ="cotisation", message="Interprétation incertaine", severity="WARNING")
        elif cot_bool is not None:
            cotisation_normalisee = {"kind": "boolean", "value": cot_bool}
        for champ, bad in (("assure", assure_bad), ("solde", solde_bad)):
            if bad:
                _ajouter_anomalie(errors, ligne=line, champ=champ, message="Valeur numérique ou booléenne invalide", severity="WARNING")

        def counter(field: str) -> int | None:
            value, bad = _normaliser_decimal_source(data.get(field))
            if bad:
                _ajouter_anomalie(errors, ligne=line, champ=field, message="Compteur non numérique", severity="WARNING")
                return None
            if value is not None and (value != value.to_integral_value() or value < 0):
                _ajouter_anomalie(errors, ligne=line, champ=field, message="Compteur négatif ou non entier", severity="WARNING")
                return None
            return int(value) if value is not None else None

        if data.get("numero_impot") in (None, "") and data.get("nif") in (None, ""):
            _ajouter_anomalie(errors, ligne=line, champ="numero_impot", message="Société sans NIF", severity="WARNING")

        snapshot = TableauPersonneMoraleSnapshot(
            organisation_id=imp.organisation_id,
            source_import_id=imp.id,
            source_row_id=source_row.id,
            identity_id=identity_id,
            date_situation=imp.date_situation,
            numero_ordre=numero or "",
            societe=nom_source,
            associe_gerant=str(data.get("associe_gerant")).strip() if data.get("associe_gerant") is not None else None,
            sigle=str(data.get("sigle")).strip() if data.get("sigle") is not None else None,
            raison_sociale=str(data.get("raison_sociale")).strip() if data.get("raison_sociale") is not None else None,
            lieu_creation=str(data.get("lieu_creation")).strip() if data.get("lieu_creation") is not None else None,
            telephone=str(data.get("telephone")).strip() if data.get("telephone") is not None else None,
            email=str(data.get("email")).strip().lower() if data.get("email") is not None else None,
            province_attache=str(data.get("province_attache")).strip() if data.get("province_attache") is not None else None,
            ville=str(data.get("ville")).strip() if data.get("ville") is not None else None,
            adresse=str(data.get("adresse")).strip() if data.get("adresse") is not None else None,
            numero_impot=(
                str(data.get("numero_impot") or data.get("nif")).strip()
                if (data.get("numero_impot") or data.get("nif")) is not None
                else None
            ),
            cotisation_source=str(cotisation_raw) if cotisation_raw is not None else None,
            cotisation_normalisee=cotisation_normalisee,
            solde=solde,
            assure_synthetique=assure,
            nb_employes=counter("nb_employes"),
            nb_ec=counter("nb_ec"),
            nb_sta=counter("nb_sta"),
        )

    if errors:
        source_row.normalization_errors = errors
        source_row.normalization_status = (
            "error" if any(error.get("severity") == "ERROR" for error in errors) else "warning"
        )
    db.add(snapshot)


async def get_personne_physique_at_date(
    db: AsyncSession, organisation_id: int, numero_ordre: str, situation_date: date
) -> TableauPersonnePhysiqueSnapshot | None:
    numero = _norm_numero_ordre(numero_ordre)
    if not numero:
        return None
    result = await db.execute(
        select(TableauPersonnePhysiqueSnapshot)
        .where(
            TableauPersonnePhysiqueSnapshot.organisation_id == organisation_id,
            TableauPersonnePhysiqueSnapshot.numero_ordre == numero,
            TableauPersonnePhysiqueSnapshot.date_situation <= situation_date,
        )
        .order_by(TableauPersonnePhysiqueSnapshot.date_situation.desc(), TableauPersonnePhysiqueSnapshot.created_at.desc(), TableauPersonnePhysiqueSnapshot.id.desc())
        .limit(1)
    )
    return result.scalars().first()


async def get_personne_morale_at_date(
    db: AsyncSession, organisation_id: int, numero_ordre: str, situation_date: date
) -> TableauPersonneMoraleSnapshot | None:
    numero = _norm_numero_ordre(numero_ordre)
    if not numero:
        return None
    result = await db.execute(
        select(TableauPersonneMoraleSnapshot)
        .where(
            TableauPersonneMoraleSnapshot.organisation_id == organisation_id,
            TableauPersonneMoraleSnapshot.numero_ordre == numero,
            TableauPersonneMoraleSnapshot.date_situation <= situation_date,
        )
        .order_by(TableauPersonneMoraleSnapshot.date_situation.desc(), TableauPersonneMoraleSnapshot.created_at.desc(), TableauPersonneMoraleSnapshot.id.desc())
        .limit(1)
    )
    return result.scalars().first()


async def get_base_tableau(
    db: AsyncSession,
    organisation_ids: list[int],
    exercice: str | None = None,
    anomalie_only: bool = False,
    national: bool = False,
    recherche: str | None = None,
    categorie: str | None = None,
    organisation_id: int | None = None,
    limit: int | None = None,
    offset: int = 0,
    personne: str | None = None,
    province: str | None = None,
    sexe: str | None = None,
    anciennete: str | None = None,
    actif: bool | str | None = None,
    avec_effectifs: bool = False,
    conclusion: str | None = None,
    cotisation: str | None = None,
    assurance: str | None = None,
    chiffre_affaires: str | None = None,
    formation: str | None = None,
    situation: str | None = "en_exercice",
    deliberation: str | None = None,
    gerant: str | None = None,
) -> dict[str, Any]:
    """Base consolidée du Tableau pour un exercice.

    Chaque conseil tient sa propre base ; le Conseil National peut demander la
    consolidation de tous les conseils à la fois.

    `conclusion`, `cotisation`, `assurance`, `chiffre_affaires` et `formation`
    filtrent sur ce que les règles de délibération calculent (voir
    `_filtrer_base`) : ils ne sont pas en base, on calcule puis on pagine.
    """
    filtres_calcules = {
        "conclusion": conclusion, "cotisation": cotisation, "assurance": assurance,
        "chiffre_affaires": chiffre_affaires, "formation": formation, "deliberation": deliberation, "gerant": gerant,
    }
    if any(filtres_calcules.values()):
        complet = await get_base_tableau(
            db, organisation_ids, exercice, anomalie_only, national, recherche, categorie,
            organisation_id, None, 0, personne, province, sexe, anciennete, actif,
            situation=situation,
        )
        return _filtrer_base(complet, filtres_calcules, limit, offset)
    exercice = exercice or await dernier_exercice(db, organisation_ids)
    if not exercice:
        return {
            "exercice": "",
            "national": national,
            "organisations": organisation_ids,
            "total_membres": 0,
            "total_dossiers": 0,
            "total_a_completer": 0,
            "membres_a_completer": [],
            "province_options": [],
            "membres_sans_numero": 0,
            "imports_couverts": [],
            "analysis_import_id": None,
            "organisation_options": [],
            "limit": limit or 50,
            "offset": offset,
            "dossiers": [],
        }

    if organisation_id is not None and organisation_id not in organisation_ids:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Conseil hors du périmètre autorisé.")

    # Les membres de retour cette année : comptés en exercice même si le fichier
    # les dit inactifs, et filtrables à part (« retour »).
    retours: tuple[str, ...] = ()
    if actif is not None or avec_effectifs:
        retours = await retours_de_l_annee(db, organisation_ids, _exercice_annee(exercice))
    if actif is not None and not isinstance(actif, ActifAvecRetours) and (retours or actif in ("retour", "sans_retour")):
        actif = ActifAvecRetours(actif, retours)

    analyse_import_res = await db.execute(
        select(TableauImport.id)
        .where(
            TableauImport.organisation_id.in_(organisation_ids),
            TableauImport.exercice == exercice,
        )
        .order_by(
            TableauImport.date_situation.desc(),
            TableauImport.created_at.desc(),
            TableauImport.id.desc(),
        )
        .limit(1)
    )
    analysis_import_id = analyse_import_res.scalar_one_or_none()
    dossiers = await list_base_tableau(
        db,
        organisation_ids,
        exercice,
        anomalie_only=anomalie_only,
        recherche=recherche,
        categorie=categorie,
        organisation_id=organisation_id,
        limit=limit,
        offset=offset,
        personne=personne,
        province=province,
        sexe=sexe,
        anciennete=anciennete,
        actif=actif,
        situation=situation,
    )
    resume = await get_base_summary(
        db,
        organisation_ids,
        exercice,
        anomalie_only=anomalie_only,
        recherche=recherche,
        categorie=categorie,
        organisation_id=organisation_id,
        personne=personne,
        province=province,
        sexe=sexe,
        anciennete=anciennete,
        actif=actif,
        situation=situation,
    )
    # Après les dossiers, dans la même pagination. Le filtre « anomalies » ne les
    # concerne pas : elles naissent de l'analyse, qui ne lit que les dossiers.
    lignes_a_completer: list[Any] = []
    resume_a_completer = {"total": 0, "sans_numero": 0, "imports": [], "organisations": []}
    if not anomalie_only:
        reste = None if limit is None else max(limit - len(dossiers), 0)
        lignes_a_completer, resume_a_completer = await list_membres_a_completer(
            db,
            organisation_ids,
            exercice,
            recherche=recherche,
            categorie=categorie,
            organisation_id=organisation_id,
            limit=reste,
            offset=max(offset - resume["total"], 0),
            personne=personne,
            province=province,
            sexe=sexe,
            anciennete=anciennete,
            actif=actif,
            situation=situation,
        )
    org_rows = await db.execute(
        select(Organisation.id, Organisation.nom)
        .where(Organisation.id.in_(organisation_ids))
        .order_by(Organisation.nom)
    )
    organisations = [{"id": org_id, "nom": nom} for org_id, nom in org_rows.all()]
    noms_organisations = {item["id"]: item["nom"] for item in organisations}
    provinces = await provinces_par_membre(db, organisation_ids, exercice)
    # Cotisation lue dans les notes de débit, conseil par conseil (vue nationale).
    from app.services.notes_debit_import import cle_numero_ordre

    cotisations_par_conseil: dict[int, dict[str, dict[str, Any]]] = {}
    reglages_par_conseil: dict[int, verdict_engine.TableauReglages] = {}
    couvertures_par_conseil: dict[int, dict[str, dict[str, Any]]] = {}
    situation_par_conseil: dict[int, Any] = {}
    ca_par_conseil: dict[int, dict[str, list[tuple[bool, Any]]]] = {}

    async def _charger_conseil(org_id: int) -> None:
        """Réglages, notes de débit et couvertures d'assurance d'un conseil, une fois."""
        if org_id in cotisations_par_conseil:
            return
        cotisations_par_conseil[org_id] = await _cotisations_notes(db, org_id, exercice)
        couvertures_par_conseil[org_id] = await _couvertures_par_numero(db, org_id, exercice)
        ca_par_conseil[org_id] = await _declarations_ca(db, org_id, exercice)
        dernier = (await db.execute(
            select(TableauImport.date_situation)
            .where(TableauImport.organisation_id == org_id, TableauImport.exercice == exercice)
            .order_by(TableauImport.date_situation.desc(), TableauImport.id.desc())
            .limit(1)
        )).first()
        reglages_par_conseil[org_id] = await reglages_conseil(db, org_id)
        situation_par_conseil[org_id] = dernier[0] if dernier else None

    async def _assurance_base(org_id: int | None, numero: str | None, categorie: str | None, valeur: bool | None) -> bool | None:
        """L'assurance selon la période de validité définie pour la catégorie."""
        if org_id is None:
            return valeur
        await _charger_conseil(org_id)
        return _assurance_effective(
            numero, categorie, valeur, couvertures_par_conseil[org_id], reglages_par_conseil[org_id],
            situation_par_conseil[org_id], exercice,
        )

    async def _verdict_membre(
        ligne: Any, cotisation_notes: dict[str, Any] | None, assurance: bool | None, gerant: dict[str, Any] | None,
    ) -> dict[str, Any]:
        """Les règles de délibération appliquées à un membre sans dossier, à la lecture.

        Mêmes règles que l'analyse : cotisation des notes de débit, assurance
        jugée sur sa date minimale, chiffre d'affaires des déclarations, NHV.
        Rien n'est écrit : la conclusion suit les données et les réglages.
        """
        await _charger_conseil(ligne.organisation_id)
        reglages = reglages_par_conseil[ligne.organisation_id]
        etat = verdict_engine.etat_cotisation(ligne.categorie, cotisation_notes, None, reglages)
        cle = _norm_numero_ordre(ligne.numero_ordre) or ""
        dossier = {
            "categorie": ligne.categorie,
            "numero_ordre": ligne.numero_ordre,
            "cotisation_payee": None if etat is None else etat == "payee",
            "cotisation_partielle": etat == "partielle",
            "assurance": assurance,
            "chiffre_affaires": verdict_engine.ca_declare(ligne.categorie, ca_par_conseil[ligne.organisation_id].get(cle), reglages),
            "heures_forco": float(ligne.nhv) if ligne.nhv is not None else None,
            "heures_bilan": ligne.heures_bilan,
            "anciennete": verdict_engine.libelle_anciennete(ligne.numero_ordre, annee_exercice),
            "age": None,
            "gerant_situation": gerant,
        }
        return verdict_engine.evaluer(dossier, annee_exercice, reglages)

    async def _situation_cotisation(org_id: int | None, numero: str | None, categorie: str | None) -> dict[str, Any] | None:
        """La situation des notes, avec l'état qu'en tire la définition de la catégorie."""
        if org_id is None or not numero:
            return None
        await _charger_conseil(org_id)
        situation = cotisations_par_conseil[org_id].get(cle_numero_ordre(numero))
        if situation is None:
            return None
        etat = verdict_engine.etat_cotisation(categorie, situation, None, reglages_par_conseil[org_id])
        return {**situation, "etat": etat, "payee": etat == "payee"}

    async def _conclure_dossiers(lignes: list[TableauDossier]) -> None:
        """La conclusion des dossiers suit les réglages en vigueur, à la lecture.

        Mêmes entrées que l'analyse (`_analyser_dossiers`), et la décision de la
        commission prime de la même façon. Rien n'est écrit : la conclusion
        enregistrée par la dernière analyse reste celle de l'export et du PV.
        """
        par_conseil: dict[int, list[TableauDossier]] = {}
        for dossier in lignes:
            if dossier.organisation_id is not None:
                par_conseil.setdefault(dossier.organisation_id, []).append(dossier)
        for org_id, groupe in par_conseil.items():
            await _charger_conseil(org_id)
            reglages = reglages_par_conseil[org_id]
            verdicts: dict[int, dict] = {}
            for dossier in groupe:
                notes = dossier.cotisation_notes
                etat = notes.get("etat") if notes else None
                if notes is None:
                    payee = dossier.cotisation_payee
                else:
                    payee = None if etat is None else etat == "payee"
                verdicts[dossier.id] = verdict_engine.evaluer({
                    "categorie": dossier.categorie,
                    "numero_ordre": dossier.numero_ordre,
                    "cotisation_payee": payee,
                    "cotisation_partielle": etat == "partielle",
                    "heures_forco": float(dossier.heures_forco) if dossier.heures_forco is not None else None,
                    "assurance": dossier.assurance_valide,
                    "chiffre_affaires": dossier.chiffre_affaires,
                    "hformation": (dossier.raw_data or {}).get("hformation"),
                    "anciennete": dossier.anciennete,
                    "age": dossier.age,
                    "gerant_situation": dossier.gerant_situation,
                }, annee_exercice, reglages)
            _appliquer_decisions(groupe, verdicts, await _decisions_par_membre(db, org_id, exercice))
            for dossier in groupe:
                dossier.deliberation = None
                dossier.regle_deliberation = None
                if dossier.sortie:
                    # Sorti du Tableau : plus de verdict, comme pour les membres sans dossier.
                    conclusion, motif = None, dossier.sortie["libelle"]
                else:
                    verdict = deliberations_service.appliquer(
                        verdicts[dossier.id],
                        deliberations_service.pour_membre(deliberations, dossier.organisation_id, dossier.numero_ordre),
                    )
                    conclusion, motif = verdict["conclusion"], verdict["motif"]
                    dossier.deliberation = verdict["deliberation"]
                    dossier.regle_deliberation = verdict.get("regle")
                # Valeurs d'affichage : la session ne doit pas les voir comme une modification.
                set_committed_value(dossier, "conclusion", conclusion)
                set_committed_value(dossier, "conclusion_motif", motif)

    actifs = await actifs_par_membre(db, organisation_ids, exercice)
    statuts_declares = await statuts_declares_par_membre(db, organisation_ids, exercice)
    sorties = await sorties_par_membre(db, organisation_ids, exercice)
    deliberations = await deliberations_service.deliberations_en_vigueur(db, organisation_ids, exercice)

    def _sortie(org_id: int | None, numero: str | None) -> dict[str, Any] | None:
        cle = _norm_numero_ordre(numero)
        return sortie_payload(sorties.get((org_id, cle))) if org_id is not None and cle else None

    annee_exercice = _exercice_annee(exercice)
    for dossier in dossiers:
        # Attribut d'affichage : la conclusion enregistrée n'est pas touchée (l'interface
        # affiche la sortie à sa place, un membre sorti n'étant plus jugé).
        dossier.sortie = _sortie(dossier.organisation_id, dossier.numero_ordre)
        dossier.province = provinces.get((dossier.organisation_id, dossier.numero_ordre))
        dossier.actif = actif_de(actifs, dossier.organisation_id, dossier.numero_ordre, dossier.categorie)
        dossier.statut_actif = statuts_actifs_service.statut_payload(
            statuts_declares.get((dossier.organisation_id, _norm_numero_ordre(dossier.numero_ordre) or "")),
        )
        dossier.anciennete_libelle = (
            verdict_engine.libelle_anciennete(dossier.numero_ordre, annee_exercice) or dossier.anciennete
        )
        dossier.date_situation = dossier.import_ref.date_situation if dossier.import_ref else None
        dossier.source_file_name = dossier.import_ref.file_name if dossier.import_ref else None
        dossier.organisation_nom = noms_organisations.get(dossier.organisation_id)
        brut = dossier.raw_data or {}
        dossier.raison_sociale = brut.get("raison_sociale") or None
        dossier.associe_gerant = brut.get("gerant") or None
        dossier.maitre_stage = brut.get("maitre_stage") or None
        dossier.date_debut_stage = _date_iso(brut.get("debut_stage"))
        dossier.cotisation_notes = await _situation_cotisation(dossier.organisation_id, dossier.numero_ordre, dossier.categorie)
        # Attribut d'affichage, jamais écrit : `assurance` reste ce que l'import disait.
        dossier.assurance_valide = await _assurance_base(dossier.organisation_id, dossier.numero_ordre, dossier.categorie, dossier.assurance)
        formation = {"categorie": dossier.categorie, "numero_ordre": dossier.numero_ordre, "heures_forco": dossier.heures_forco,
                     "hformation": (dossier.raw_data or {}).get("hformation"), "anciennete": dossier.anciennete}
        reglages_dossier = reglages_par_conseil.get(dossier.organisation_id)
        dossier.gerant_situation = await _situation_gerant(
            db, dossier.organisation_id, exercice, dossier.categorie, dossier.associe_gerant, reglages_dossier,
        ) if reglages_dossier else None
        dossier.formation_etat = verdict_engine.etat_formation(formation, annee_exercice, reglages_dossier)
        # Pour colorer le NHV comme il est jugé : minimum du membre (palier d'ancienneté) et tranche.
        dossier.formation_minimum = (reglages_dossier or verdict_engine.TableauReglages()).seuil_formation(formation, annee_exercice)
        dossier.formation_tranche = verdict_engine.tranche_formation_membre(formation, annee_exercice, reglages_dossier)
        dossier.annee_retour = (reglages_dossier or verdict_engine.TableauReglages()).annee_retour(dossier.numero_ordre, annee_exercice)
    await _conclure_dossiers(dossiers)
    membres_a_completer: list[dict[str, Any]] = []
    corrections_par_membre = await corrections_service.en_vigueur_par_membre(db, {
        (ligne.organisation_id, cle)
        for ligne in lignes_a_completer
        if (cle := _norm_numero_ordre(ligne.numero_ordre))
    })
    for ligne in lignes_a_completer:
        membre = {
            "id": f"{ligne.genre}-{ligne.id}",
            "import_id": ligne.import_id,
            "organisation_id": ligne.organisation_id,
            "organisation_nom": noms_organisations.get(ligne.organisation_id),
            "numero_ordre": ligne.numero_ordre or None,
            "nom": ligne.nom,
            "categorie": ligne.categorie,
            "nif": ligne.nif,
            "cabinet": ligne.cabinet,
            "raison_sociale": ligne.raison_sociale,
            "associe_gerant": ligne.gerant,
            "maitre_stage": ligne.maitre_stage,
            "date_debut_stage": ligne.debut_stage,
            "cotisation_notes": await _situation_cotisation(ligne.organisation_id, ligne.numero_ordre, ligne.categorie),
            "email": ligne.email,
            "telephone": ligne.telephone,
            "assurance": ligne.assurance,
            "assurance_valide": await _assurance_base(ligne.organisation_id, ligne.numero_ordre, ligne.categorie, ligne.assurance),
            "sexe": ligne.sexe,
            "nhv": float(ligne.nhv) if ligne.nhv is not None else None,
            "actif": ligne.actif,
            "province": ligne.province,
            "annee_inscription": verdict_engine.annee_ordre(ligne.numero_ordre),
            "anciennete_libelle": verdict_engine.libelle_anciennete(ligne.numero_ordre, annee_exercice),
            "date_situation": ligne.date_situation,
            "source_file_name": ligne.source_file_name,
            "signalements": list(dict.fromkeys(
                str(erreur.get("message")) for erreur in (ligne.erreurs or []) if erreur.get("message")
            )),
        }
        membre["corrections"] = corrections_service.payload_corrections(
            ligne, corrections_par_membre.get((ligne.organisation_id, _norm_numero_ordre(ligne.numero_ordre) or ""), []),
        )
        membre["sortie"] = _sortie(ligne.organisation_id, ligne.numero_ordre)
        membre["statut_actif"] = statuts_actifs_service.statut_payload(
            statuts_declares.get((ligne.organisation_id, _norm_numero_ordre(ligne.numero_ordre) or "")),
        )
        await _charger_conseil(ligne.organisation_id)
        membre["gerant_situation"] = await _situation_gerant(
            db, ligne.organisation_id, exercice, ligne.categorie, ligne.gerant, reglages_par_conseil[ligne.organisation_id],
        )
        if membre["sortie"]:
            # Sorti du Tableau : plus de verdict.
            membre["conclusion"] = None
            membre["conclusion_motif"] = membre["sortie"]["libelle"]
        else:
            # Les règles de délibération s'appliquent aussi aux membres sans dossier.
            verdict = deliberations_service.appliquer(
                await _verdict_membre(ligne, membre["cotisation_notes"], membre["assurance_valide"], membre["gerant_situation"]),
                deliberations_service.pour_membre(deliberations, ligne.organisation_id, ligne.numero_ordre),
            )
            membre["deliberation"] = verdict["deliberation"]
            membre["regle_deliberation"] = verdict.get("regle")
            membre["conclusion"] = verdict["conclusion"]
            membre["conclusion_motif"] = verdict["motif"]
        membre["chiffre_affaires"] = verdict_engine.ca_declare(
            ligne.categorie,
            ca_par_conseil[ligne.organisation_id].get(_norm_numero_ordre(ligne.numero_ordre) or ""),
            reglages_par_conseil[ligne.organisation_id],
        )
        formation = {"categorie": ligne.categorie, "numero_ordre": ligne.numero_ordre, "heures_forco": membre["nhv"],
                     "heures_bilan": ligne.heures_bilan, "anciennete": membre["anciennete_libelle"]}
        reglages_membre = reglages_par_conseil[ligne.organisation_id]
        membre["formation_etat"] = verdict_engine.etat_formation(formation, annee_exercice, reglages_membre)
        # Les heures de chaque année, pour le relevé de situation.
        membre["heures_bilan"] = ligne.heures_bilan
        membre["formation_minimum"] = reglages_membre.seuil_formation(formation, annee_exercice)
        membre["formation_tranche"] = verdict_engine.tranche_formation_membre(formation, annee_exercice, reglages_membre)
        membre["annee_retour"] = reglages_membre.annee_retour(ligne.numero_ordre, annee_exercice)
        # Les heures que la règle retient, année par année, comme le relevé les montre.
        from app.modules.tableau.releves import detail_formation
        membre["formation_detail"] = detail_formation(membre, reglages_membre, annee_exercice)
        membres_a_completer.append(membre)
    total_membres = resume["total"] + resume_a_completer["total"]
    effectifs = None
    if avec_effectifs:
        effectifs = await effectifs_situation(
            db, organisation_ids, exercice, anomalie_only=anomalie_only, recherche=recherche,
            categorie=categorie, organisation_id=organisation_id, personne=personne,
            province=province, sexe=sexe, anciennete=anciennete, retours=retours,
        )
    return {
        "exercice": exercice,
        # Effectif de chaque choix de « Situation au Tableau », pour l'écran de la Base seulement.
        "effectifs_situation": effectifs,
        "national": national,
        "organisations": sorted({*resume["organisations"], *resume_a_completer["organisations"]}) or organisation_ids,
        "total_membres": total_membres,
        "total_dossiers": resume["total"],
        "total_a_completer": resume_a_completer["total"],
        "membres_a_completer": membres_a_completer,
        "province_options": sorted(set(provinces.values())),
        "membres_sans_numero": resume["sans_numero"] + resume_a_completer["sans_numero"],
        "imports_couverts": sorted({*resume["imports"], *resume_a_completer["imports"]}),
        "analysis_import_id": analysis_import_id,
        "organisation_options": organisations,
        "limit": limit or max(1, total_membres),
        "offset": offset,
        "dossiers": dossiers,
    }

async def get_stats_tableau(
    db: AsyncSession,
    organisation_id: int,
    personne: str = "physique",
    actif: str = "oui_retour",
    exercice: str | None = None,
) -> dict[str, Any]:
    """Chiffres du tableau de bord, lus dans la base consolidée.

    `exercice` : celui que l'utilisateur a choisi, à défaut l'exercice par défaut.

    `personne` : « toutes », « physique » ou « morale » (les sociétés).
    `actif` : les choix de la Base et du rapport (`rapport_complet.dans_le_filtre`) :
    « tous », « oui_retour » (en exercice et de retour), « oui » (sans les retours),
    « retour », « non » (inactifs non revenus) ou « inconnu ». Un membre de retour
    cette année compte en exercice, jamais parmi les inactifs. Une société n'a de
    statut que déclaré à la main : sans déclaration, elle compte parmi les actives.

    La base compte aussi les membres venus des seuls fichiers personnes physiques
    et morales, sans dossier du classeur Tableau : leur conclusion est calculée à
    la lecture. Compter les seuls dossiers laissait le tableau de bord à zéro
    tant qu'aucun classeur Tableau n'était importé.
    """
    stats = await get_stats(db, organisation_id, exercice)
    stats.update({
        "membres_base": 0, "en_regle": 0, "non_en_regle": 0, "a_deliberer": 0,
        "sans_conclusion": 0, "membres_signales": 0, "membres_sortis": 0,
        "par_categorie": [], "criteres": {}, "provinces": [], "profil": {},
        "filtre": {"personne": personne, "actif": actif},
        "membres_total": 0, "hors_filtre_actif_inconnu": 0,
    })
    exercice = stats.get("last_exercice")
    if not exercice:
        return stats
    base = await get_base_tableau(db, [organisation_id], exercice=exercice)
    compte = {"INSCRIT": "en_regle", "NON INSCRIT": "non_en_regle", "À DÉLIBÉRER": "a_deliberer"}
    ordre_categories = ["EC Cabinet", "EC Indépendant", "EC Salarié", "Société", "Stagiaire"]
    par_categorie: dict[str, dict[str, int]] = {}
    criteres = {c: {"ok": 0, "ko": 0, "inconnu": 0} for c in ("cotisation", "formation", "assurance", "chiffre_affaires", "gerant")}
    provinces: dict[str, int] = {}
    profil = {
        "sexe": {"M": 0, "F": 0, "inconnu": 0},
        "anciennete": {"Ancien": 0, "Nouveau": 0, "inconnu": 0},
        "actif": {"oui": 0, "non": 0, "inconnu": 0},
    }

    def lire(ligne: Any, cle: str) -> Any:
        return ligne.get(cle) if isinstance(ligne, dict) else getattr(ligne, cle, None)

    def oui_non(valeur: Any) -> str:
        return "inconnu" if valeur is None else ("ok" if valeur else "ko")

    def est_morale(ligne: Any) -> bool:
        return lire(ligne, "categorie") in ("SEC", "Société")

    annee = _exercice_annee(exercice)

    def de_retour(ligne: Any) -> bool:
        retour = lire(ligne, "annee_retour")
        return retour is not None and annee is not None and int(retour) == annee

    def statut(ligne: Any) -> str:
        if de_retour(ligne):
            # Revenu cette année (inactif, cotisation soldée) : en exercice, jamais inactif.
            return "oui"
        valeur = lire(ligne, "actif")
        if valeur is None and est_morale(ligne):
            # Une société sans statut déclaré compte parmi les actives.
            return "oui"
        return "inconnu" if valeur is None else ("oui" if valeur else "non")

    def garde(ligne: Any) -> bool:
        # La règle du rapport, pour que tableau de bord, Base et rapport comptent pareil.
        return rapport_complet.dans_le_filtre(
            {"categorie": lire(ligne, "categorie"), "actif": lire(ligne, "actif"), "de_retour": de_retour(ligne)},
            personne, actif,
        )

    toutes = [*base["dossiers"], *base["membres_a_completer"]]
    retenues = [ligne for ligne in toutes if garde(ligne)]
    stats["membres_total"] = len(toutes)
    # Ceux que le filtre « Actifs » écarte faute de statut : à montrer, pas à perdre en silence.
    if actif not in ("tous", "inconnu") and personne != "morale":
        stats["hors_filtre_actif_inconnu"] = sum(1 for ligne in toutes if not est_morale(ligne) and statut(ligne) == "inconnu")

    for ligne in retenues:
        conclusion = compte.get(lire(ligne, "conclusion") or "", "sans_conclusion")
        stats[conclusion] += 1
        if lire(ligne, "anomalie_detectee") or lire(ligne, "signalements"):
            stats["membres_signales"] += 1
        categorie = "Société" if lire(ligne, "categorie") == "SEC" else (lire(ligne, "categorie") or "Inconnu")
        ligne_categorie = par_categorie.setdefault(categorie, {
            "en_regle": 0, "a_deliberer": 0, "non_en_regle": 0, "sans_conclusion": 0, "total": 0,
        })
        ligne_categorie[conclusion] += 1
        ligne_categorie["total"] += 1
        province = (lire(ligne, "province") or "").strip().upper() or "NON RENSEIGNÉE"
        provinces[province] = provinces.get(province, 0) + 1
        if categorie != "Société":
            # Sexe et statut « Actif » ne se disent que d'une personne physique.
            sexe = (lire(ligne, "sexe") or "").strip().upper()[:1]
            profil["sexe"][sexe if sexe in ("M", "F") else "inconnu"] += 1
            profil["actif"][statut(ligne)] += 1
        anciennete = lire(ligne, "anciennete_libelle")
        profil["anciennete"][anciennete if anciennete in ("Ancien", "Nouveau") else "inconnu"] += 1
        # Chaque critère n'est compté que pour les catégories qui y sont soumises.
        applicables = verdict_engine.CRITERES_APPLICABLES.get(categorie, [])
        if "cotisation" in applicables:
            notes = lire(ligne, "cotisation_notes") or {}
            etat = notes.get("etat")
            if etat is None and not isinstance(ligne, dict):
                payee = lire(ligne, "cotisation_payee")
                etat = None if payee is None else ("payee" if payee else "non_payee")
            criteres["cotisation"]["inconnu" if etat is None else ("ok" if etat == "payee" else "ko")] += 1
        if "assurance" in applicables:
            criteres["assurance"][oui_non(lire(ligne, "assurance_valide"))] += 1
        if "chiffre_affaires" in applicables:
            criteres["chiffre_affaires"][oui_non(lire(ligne, "chiffre_affaires"))] += 1
        if gerant := lire(ligne, "gerant_situation"):
            criteres["gerant"][{"en_regle": "ok", "non_en_regle": "ko"}.get(gerant["etat"], "inconnu")] += 1
        if "formation" in applicables:
            etat = lire(ligne, "formation_etat")
            if etat != "non_requis":
                criteres["formation"]["ok" if etat == "atteint" else "ko" if etat == "insuffisant" else "inconnu"] += 1
    stats["par_categorie"] = [
        {"categorie": nom, **par_categorie[nom]}
        for nom in [*ordre_categories, *sorted(set(par_categorie) - set(ordre_categories))]
        if nom in par_categorie
    ]
    stats["criteres"] = criteres
    stats["profil"] = profil
    stats["provinces"] = [
        {"province": nom, "total": total}
        for nom, total in sorted(provinces.items(), key=lambda item: (-item[1], item[0]))
    ]
    stats["membres_base"] = len(retenues)
    sortis = await get_base_tableau(db, [organisation_id], exercice=exercice, situation="sortis", limit=1)
    stats["membres_sortis"] = sortis["total_membres"]
    return stats


def _filtrer_base(base: dict[str, Any], filtres: dict[str, str | None], limit: int | None, offset: int) -> dict[str, Any]:
    """Filtre la base complète sur les valeurs calculées, puis pagine (dossiers d'abord)."""
    def lire(ligne: Any, cle: str) -> Any:
        return ligne.get(cle) if isinstance(ligne, dict) else getattr(ligne, cle, None)

    def oui_non(valeur: bool | None) -> str:
        return "inconnu" if valeur is None else ("oui" if valeur else "non")

    def garde(ligne: Any) -> bool:
        if filtres["conclusion"]:
            valeur = lire(ligne, "conclusion") or "SANS"
            if valeur != filtres["conclusion"]:
                return False
        if filtres["cotisation"]:
            notes = lire(ligne, "cotisation_notes")
            etat = notes.get("etat") if notes else None
            if etat is None and not isinstance(ligne, dict):
                payee = lire(ligne, "cotisation_payee")
                etat = None if payee is None else ("payee" if payee else "non_payee")
            if (etat or "inconnue") != filtres["cotisation"]:
                return False
        if filtres["assurance"] and oui_non(lire(ligne, "assurance_valide")) != filtres["assurance"]:
            return False
        if filtres["chiffre_affaires"] and oui_non(lire(ligne, "chiffre_affaires")) != filtres["chiffre_affaires"]:
            return False
        if filtres["formation"] and (lire(ligne, "formation_etat") or "inconnu") != filtres["formation"]:
            return False
        if filtres.get("gerant") and (lire(ligne, "gerant_situation") or {}).get("etat") != filtres["gerant"]:
            return False
        if filtres.get("deliberation") and ("oui" if lire(ligne, "deliberation") else "non") != filtres["deliberation"]:
            return False
        return True

    dossiers = [d for d in base["dossiers"] if garde(d)]
    membres = [m for m in base["membres_a_completer"] if garde(m)]
    fin = None if limit is None else offset + limit
    page_dossiers = dossiers[offset:fin]
    reste = None if limit is None else max(limit - len(page_dossiers), 0)
    debut_membres = max(offset - len(dossiers), 0)
    page_membres = membres[debut_membres: None if reste is None else debut_membres + reste]
    total = len(dossiers) + len(membres)
    return {
        **base,
        "dossiers": page_dossiers,
        "membres_a_completer": page_membres,
        "total_membres": total,
        "total_dossiers": len(dossiers),
        "total_a_completer": len(membres),
        "membres_sans_numero": sum(1 for x in [*dossiers, *membres] if not lire(x, "numero_ordre")),
        "limit": limit or max(1, total),
        "offset": offset,
    }


async def run_analyse(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    import_id: int,
) -> TableauAnalyse:
    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")

    dossier_rows = await list_dossiers(db, organisation_id, import_id=import_id)
    if not dossier_rows:
        # Une analyse « réussie » sur zéro dossier ne change rien à l'écran : le bouton semble mort.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MESSAGE_SANS_DOSSIER)
    return await _analyser_dossiers(db, organisation_id, imp, dossier_rows, scope="import")


async def run_analyse_base(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    exercice: str | None = None,
) -> TableauAnalyse:
    """Analyse la base consolidée de l'exercice plutôt qu'un fichier isolé.

    Dès que la situation d'un exercice s'étale sur plusieurs imports, délibérer
    sur un seul fichier revient à juger sur des données périmées. L'analyse porte
    donc sur la situation qui fait foi pour chaque membre ; elle est rattachée à
    l'import le plus récent de l'exercice, qui en porte les réglages.
    """
    exercice = exercice or await dernier_exercice(db, [organisation_id])
    if not exercice:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Aucun import pour ce conseil.")

    res = await db.execute(
        select(TableauImport)
        .where(TableauImport.organisation_id == organisation_id, TableauImport.exercice == exercice)
        .order_by(TableauImport.date_situation.desc().nullslast(), TableauImport.created_at.desc())
        .limit(1)
    )
    imp = res.scalars().first()
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Aucun import pour l'exercice {exercice}.")

    dossier_rows = await list_base_tableau(db, [organisation_id], exercice)
    analyse = await _analyser_dossiers(db, organisation_id, imp, dossier_rows, scope="base")
    # Les membres des fichiers personnes physiques et morales, sans dossier du
    # classeur Tableau : la Base les juge à la lecture, l'analyse les compte aussi.
    base = await get_base_tableau(db, [organisation_id], exercice=exercice)
    membres = [m for m in base["membres_a_completer"] if not m.get("sortie")]
    if membres:
        reglages = await reglages_conseil(db, organisation_id)
        anomalies = _ajouter_membres_a_l_analyse(analyse, membres, reglages, _exercice_annee(exercice))
        for a_dict in anomalies:
            db.add(TableauAnomalie(organisation_id=organisation_id, analyse_id=analyse.id, **a_dict))
        await db.commit()
    return analyse


def _membre_pour_analyse(index: int, m: dict[str, Any]) -> dict[str, Any]:
    """Un membre PP/PM au format des dossiers que lisent `detect_anomalies` et les statistiques."""
    etat = (m.get("cotisation_notes") or {}).get("etat")
    return {
        "id": index,
        "numero_ordre": m.get("numero_ordre"),
        "nom": m.get("nom"),
        "prenom": None,
        "categorie": m.get("categorie"),
        "cotisation_payee": None if etat is None else etat == "payee",
        "heures_forco": m.get("nhv"),
        "heures_bilan": m.get("heures_bilan"),
        "hformation": None,
        "anciennete": m.get("anciennete_libelle"),
        "assurance": m.get("assurance_valide"),
        "chiffre_affaires": m.get("chiffre_affaires"),
    }


def _ajouter_membres_a_l_analyse(
    analyse: TableauAnalyse,
    membres: list[dict[str, Any]],
    reglages: verdict_engine.TableauReglages,
    exercice_annee: int | None = None,
) -> list[dict[str, Any]]:
    """Ajoute aux chiffres de l'analyse les membres PP/PM, jugés comme dans la Base,
    et rend leurs anomalies, désignées par N° d'ordre et nom (pas de dossier)."""
    dicts = [_membre_pour_analyse(i, m) for i, m in enumerate(membres)]
    anomalies = detect_anomalies(dicts, exercice_annee, reglages)
    verdicts = {i: {"conclusion": m.get("conclusion")} for i, m in enumerate(membres)}
    stats = compute_analyse_stats(dicts, anomalies, verdicts)
    for champ in ("total_dossiers", "dossiers_complets", "dossiers_incomplets", "anomalies_count", "doublons_count",
                  "cotisations_non_payees", "heures_forco_insuffisantes", "assurances_manquantes"):
        setattr(analyse, champ, (getattr(analyse, champ) or 0) + stats[champ])
    cumul = dict(analyse.stats_json or {})
    for cle in ("categories", "anomalies_par_type", "anomalies_par_gravite", "conclusions"):
        total = Counter(cumul.get(cle) or {})
        total.update(stats["stats_json"][cle])
        cumul[cle] = dict(total)
    cumul["membres_pp_pm"] = len(membres)
    analyse.stats_json = cumul
    flag_modified(analyse, "stats_json")
    for a in anomalies:
        membre = dicts[a.pop("dossier_id")]
        a["dossier_id"] = None
        a["numero_ordre"] = membre["numero_ordre"]
        a["membre_nom"] = membre["nom"]
    return anomalies


async def _analyser_dossiers(
    db: AsyncSession,
    organisation_id: int,
    imp: TableauImport,
    dossier_rows: list[TableauDossier],
    *,
    scope: str,
) -> TableauAnalyse:
    """Verdict, anomalies et statistiques sur un ensemble de dossiers donné."""
    # Sérialise les deux analyses possibles d'un même import et garantit l'unicité
    # (organisation, import, scope) même en cas de double clic concurrent.
    await db.execute(
        select(TableauImport.id)
        .where(TableauImport.id == imp.id, TableauImport.organisation_id == organisation_id)
        .with_for_update()
    )
    exercice_annee = _exercice_annee(imp.exercice)
    reglages = await reglages_conseil(db, organisation_id)
    import_id = imp.id

    # La cotisation se lit dans les notes de débit quand le membre en a : la
    # conclusion suit ce que la trésorerie a réellement encaissé.
    cotisations = await _cotisations_notes(db, organisation_id, imp.exercice)
    couvertures = await _couvertures_par_numero(db, organisation_id, imp.exercice)
    dossier_dicts = []
    for d in dossier_rows:
        raw = d.raw_data or {}
        dossier_dicts.append({
            "id": d.id,
            "numero_ordre": d.numero_ordre,
            "nom": d.nom,
            "prenom": d.prenom,
            "categorie": d.categorie,
            "cotisation_payee": _cotisation_effective(d.numero_ordre, d.cotisation_payee, cotisations, d.categorie, reglages),
            "cotisation_partielle": _cotisation_partielle(d.numero_ordre, cotisations, d.categorie, reglages),
            "heures_forco": float(d.heures_forco) if d.heures_forco is not None else None,
            "assurance": _assurance_effective(
                d.numero_ordre, d.categorie, d.assurance, couvertures, reglages, imp.date_situation, imp.exercice
            ),
            "chiffre_affaires": d.chiffre_affaires,
            "hformation": raw.get("hformation"),
            "anciennete": d.anciennete,
            "age": d.age,
            "gerant_situation": await _situation_gerant(
                db, organisation_id, imp.exercice, d.categorie, raw.get("gerant"), reglages,
            ),
        })

    verdicts = {
        dd["id"]: verdict_engine.evaluer(dd, exercice_annee, reglages) for dd in dossier_dicts
    }
    # Ce que la commission a tranché prime sur le verdict automatique, et doit le
    # faire avant le calcul des statistiques pour que les deux concordent.
    decisions = await _decisions_par_membre(db, organisation_id, imp.exercice)
    decisions_appliquees = _appliquer_decisions(dossier_rows, verdicts, decisions)
    # La délibération sur le membre prime à son tour, comme dans la Base.
    deliberations = await deliberations_service.deliberations_en_vigueur(db, [organisation_id], imp.exercice)
    for d in dossier_rows:
        verdicts[d.id] = deliberations_service.appliquer(
            verdicts[d.id], deliberations_service.pour_membre(deliberations, organisation_id, d.numero_ordre),
        )

    anomaly_dicts = detect_anomalies(dossier_dicts, exercice_annee, reglages)
    stats = compute_analyse_stats(dossier_dicts, anomaly_dicts, verdicts)

    existing = await get_analyse_for_import(db, organisation_id, import_id, scope=scope)
    if existing:
        for k, v in stats.items():
            setattr(existing, k, v)
        existing.status = "completed"
        existing.updated_at = datetime.now(timezone.utc)
        existing.source_dossier_ids = [d.id for d in dossier_rows]
        existing.source_import_ids = sorted({d.import_id for d in dossier_rows})
        analyse = existing
    else:
        analyse = TableauAnalyse(
            organisation_id=organisation_id,
            import_id=import_id,
            exercice=imp.exercice,
            scope=scope,
            status="completed",
            source_dossier_ids=[d.id for d in dossier_rows],
            source_import_ids=sorted({d.import_id for d in dossier_rows}),
            **stats,
        )
        db.add(analyse)

    await db.flush()

    dossiers_anormaux = {a["dossier_id"] for a in anomaly_dicts}
    for d in dossier_rows:
        d.anomalie_detectee = d.id in dossiers_anormaux
        v = verdicts.get(d.id, {})
        conclusion = v.get("conclusion") or "analysé"
        # colonnes dédiées
        d.conclusion = conclusion
        d.conclusion_motif = v.get("motif")
        # La lecture des gérants a pu poser la même valeur à l'affichage : l'écrire quand même.
        flag_modified(d, "conclusion")
        flag_modified(d, "conclusion_motif")
        d.statut_dossier = conclusion  # compat UI existante
        # exemptions conservées dans raw_data (JSONB)
        raw = dict(d.raw_data or {})
        raw["exemptions"] = v.get("exemptions")
        if d.id in decisions_appliquees:
            raw["decision_appliquee"] = decisions_appliquees[d.id]
        else:
            raw.pop("decision_appliquee", None)
        d.raw_data = raw
        flag_modified(d, "raw_data")

    cles_dossiers = [_cle_decision(d.numero_ordre, d.nom, d.prenom) for d in dossier_rows]
    homonymes = _cles_homonymes(cles_dossiers)
    decisions_source = {
        decision.id
        for cle in set(cles_dossiers) - homonymes
        if cle
        for decision in decisions.get(cle, [])
    }
    analyse.source_decision_ids = sorted(decisions_source)

    # Chaque analyse possède ses anomalies : rapports et PV restent cohérents
    # même si un autre périmètre est analysé ensuite.
    res = await db.execute(
        select(TableauAnomalie)
        .where(or_(
            TableauAnomalie.analyse_id == analyse.id,
            (
                TableauAnomalie.analyse_id.is_(None)
                & TableauAnomalie.dossier_id.in_([d.id for d in dossier_rows])
            ),
        ))
    )
    for old in res.scalars().all():
        await db.delete(old)
    await db.flush()

    for a_dict in anomaly_dicts:
        db.add(TableauAnomalie(
            organisation_id=organisation_id,
            analyse_id=analyse.id,
            **a_dict,
        ))

    await db.commit()
    return analyse


async def run_comparison(
    db: AsyncSession,
    organisation_id: int,
    exercice_a: str,
    exercice_b: str,
) -> dict:
    dossiers_a_rows = await list_base_tableau(db, [organisation_id], exercice_a)
    dossiers_b_rows = await list_base_tableau(db, [organisation_id], exercice_b)

    if not dossiers_a_rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Aucun dossier pour l'exercice {exercice_a}")
    if not dossiers_b_rows:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Aucun dossier pour l'exercice {exercice_b}")

    def to_dict(d: TableauDossier) -> dict:
        return {
            "id": d.id,
            "numero_ordre": d.numero_ordre,
            "nom": d.nom,
            "prenom": d.prenom,
            "categorie": d.categorie,
        }

    return compare_exercices(
        [to_dict(d) for d in dossiers_a_rows],
        [to_dict(d) for d in dossiers_b_rows],
        exercice_a,
        exercice_b,
    )


async def create_decision(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    payload: TableauDecisionCreate,
) -> TableauDecision:
    dossier_res = await db.execute(
        select(TableauDossier).where(
            TableauDossier.id == payload.dossier_id,
            TableauDossier.organisation_id == organisation_id,
        )
    )
    dossier = dossier_res.scalar_one_or_none()
    if dossier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dossier introuvable")

    decision = TableauDecision(
        organisation_id=organisation_id,
        user_id=user.id,
        dossier_id=payload.dossier_id,
        type_decision=payload.type_decision,
        decision=payload.decision,
        motif=payload.motif,
        observations=payload.observations,
    )
    db.add(decision)
    await db.flush()
    await record_tableau_audit(
        db,
        organisation_id=organisation_id,
        user_id=user.id,
        action="tableau.decision.create",
        target_type="tableau_dossier",
        target_id=dossier.id,
        metadata_json={
            "decision_id": decision.id,
            "exercice": dossier.exercice,
            "numero_ordre": dossier.numero_ordre,
            "decision": payload.decision,
        },
    )
    await _invalider_analyses(db, organisation_id, dossier.exercice)
    await db.commit()
    return decision


_CHAMPS_CORRIGEABLES = {
    "numero_ordre", "nom", "prenom", "categorie", "statut_membre",
    "cotisation_montant", "cotisation_payee", "heures_forco", "assurance",
    "chiffre_affaires", "sexe", "date_naissance", "nif", "anciennete",
    "email", "telephone", "adresse", "cabinet",
}
_CHAMPS_EFFAÇABLES = _CHAMPS_CORRIGEABLES - {"nom", "categorie"}
_CHAMPS_BOOLEENS = {"cotisation_payee", "assurance", "chiffre_affaires"}
_CHAMPS_NUMERIQUES = {"cotisation_montant", "heures_forco"}
_TAILLES_TEXTE = {
    "numero_ordre": 50,
    "nom": 200,
    "prenom": 200,
    "categorie": 50,
    "statut_membre": 50,
    "sexe": 10,
    "nif": 50,
    "anciennete": 30,
    "email": 200,
    "telephone": 50,
    "cabinet": 200,
}


def _normaliser_correction(champ: str, valeur: Any) -> Any:
    if champ in _CHAMPS_BOOLEENS:
        if not isinstance(valeur, bool):
            raise ValueError("une valeur booléenne est requise")
        return valeur
    if champ in _CHAMPS_NUMERIQUES:
        if isinstance(valeur, bool):
            raise ValueError("un nombre est requis")
        try:
            nombre = Decimal(str(valeur))
        except Exception as exc:
            raise ValueError("un nombre est requis") from exc
        if not nombre.is_finite() or nombre < 0:
            raise ValueError("un nombre positif ou nul est requis")
        return nombre
    if champ == "date_naissance":
        if isinstance(valeur, datetime):
            return valeur.date()
        if isinstance(valeur, date):
            return valeur
        try:
            return date.fromisoformat(str(valeur))
        except (TypeError, ValueError) as exc:
            raise ValueError("une date ISO AAAA-MM-JJ est requise") from exc

    if not isinstance(valeur, str):
        raise ValueError("une valeur texte est requise")
    texte = valeur.strip()
    if not texte:
        raise ValueError("une valeur vide doit être envoyée dans clear_fields")
    if champ == "numero_ordre":
        texte = _norm_numero_ordre(texte) or texte
    if champ == "categorie" and texte not in _CATEGORIES_CONNUES:
        raise ValueError("catégorie inconnue")
    taille = _TAILLES_TEXTE.get(champ)
    if taille and len(texte) > taille:
        raise ValueError(f"{taille} caractères maximum")
    return texte


async def corriger_dossier(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    dossier_id: int,
    payload: TableauDossierCorrection,
) -> TableauDossier:
    """Corrige une situation importée et journalise précisément les champs touchés."""
    res = await db.execute(
        select(TableauDossier).where(
            TableauDossier.id == dossier_id,
            TableauDossier.organisation_id == organisation_id,
        ).with_for_update()
    )
    dossier = res.scalar_one_or_none()
    if dossier is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dossier introuvable")

    champs_inconnus = (set(payload.changes) | set(payload.clear_fields)) - _CHAMPS_CORRIGEABLES
    if champs_inconnus:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Champ(s) non corrigeable(s) : {', '.join(sorted(champs_inconnus))}",
        )
    effacements_interdits = set(payload.clear_fields) - _CHAMPS_EFFAÇABLES
    if effacements_interdits:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Le nom et la catégorie ne peuvent pas être effacés.",
        )
    chevauchement = set(payload.changes) & set(payload.clear_fields)
    if chevauchement:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Un champ ne peut pas être modifié et effacé à la fois : {', '.join(sorted(chevauchement))}.",
        )
    if not payload.changes and not payload.clear_fields:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Aucune correction fournie.")
    motif = payload.motif.strip()
    if len(motif) < 3:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Le motif doit contenir au moins 3 caractères.",
        )

    anciens: dict[str, Any] = {}
    numero_original = dossier.numero_ordre
    for champ, valeur in payload.changes.items():
        try:
            valeur = _normaliser_correction(champ, valeur)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Valeur invalide pour {champ} : {exc}.",
            ) from exc
        if champ in {"nom", "categorie"} and not str(valeur or "").strip():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"{champ} est obligatoire.")
        anciens[champ] = _valeur_json(getattr(dossier, champ))
        setattr(dossier, champ, valeur)
    for champ in payload.clear_fields:
        anciens.setdefault(champ, _valeur_json(getattr(dossier, champ)))
        setattr(dossier, champ, None)

    dossier.annee_inscription, dossier.anciennete_annees = _anciennete_annees(
        dossier.numero_ordre,
        dossier.exercice,
    )
    dossier.anciennete = (
        verdict_engine.libelle_anciennete(dossier.numero_ordre, _exercice_annee(dossier.exercice))
        or dossier.anciennete
    )
    if "date_naissance" in payload.changes or "date_naissance" in payload.clear_fields:
        naissance = dossier.date_naissance
        annee = _exercice_annee(dossier.exercice)
        dossier.age = annee - naissance.year if naissance and annee else None
    dossier.conclusion = None
    dossier.conclusion_motif = None
    dossier.statut_dossier = "corrigé_à_analyser"
    dossier.anomalie_detectee = False
    raw = dict(dossier.raw_data or {})
    historique = list(raw.get("corrections") or [])
    historique.append({
        "corrige_le": datetime.now(timezone.utc).isoformat(),
        "user_id": str(user.id),
        "motif": motif,
        "champs": sorted(anciens),
    })
    raw["corrections"] = historique
    dossier.raw_data = raw
    flag_modified(dossier, "raw_data")

    await record_tableau_audit(
        db,
        organisation_id=organisation_id,
        user_id=user.id,
        action="tableau.dossier.correct",
        target_type="tableau_dossier",
        target_id=dossier.id,
        metadata_json={
            "exercice": dossier.exercice,
            "numero_ordre": dossier.numero_ordre,
            "champs": sorted(anciens),
            "motif": motif,
        },
    )
    await _invalider_analyses(
        db,
        organisation_id,
        dossier.exercice,
        dossier_id=dossier.id,
        import_id=dossier.import_id,
    )
    if _norm_numero_ordre(numero_original) != _norm_numero_ordre(dossier.numero_ordre):
        anciennes_situations = []
        if numero_original:
            anciennes_situations = list((await db.execute(
                select(TableauDossier).where(
                    TableauDossier.organisation_id == organisation_id,
                    TableauDossier.exercice == dossier.exercice,
                    TableauDossier.numero_ordre == numero_original,
                )
            )).scalars().all())
        await _marquer_situations_courantes(db, [dossier, *anciennes_situations])
    await db.commit()
    await db.refresh(dossier)
    return dossier


async def get_reglages(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
) -> dict:
    """Réglages effectifs de l'exercice : ceux enregistrés, complétés par le barème.

    Sans cette lecture, la page de réglages afficherait les valeurs par défaut du
    code et non celles qui gouvernent réellement les conclusions.
    """
    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    reglages = await reglages_conseil(db, organisation_id)
    return await _reglages_affiches(db, organisation_id, reglages.a_enregistrer())


async def _reglages_affiches(db: AsyncSession, organisation_id: int, reglages: dict[str, Any]) -> dict[str, Any]:
    """Les réglages, avec ce que la page propose pour les choisir."""
    return {
        **reglages,
        "bareme": _bareme_reglages(),
        "unites_options": await _unites_options(db, organisation_id),
        "postes_cotisation_options": await _postes_cotisation_options(db, organisation_id),
    }


async def _postes_cotisation_options(db: AsyncSession, organisation_id: int) -> dict[str, list[dict[str, Any]]]:
    """Les postes de recette du budget de chaque exercice, sans les rubriques de regroupement.

    `propose` : le poste, ou une rubrique qui le contient (« Cotisation annuelle »),
    parle de cotisation. C'est une proposition : rien n'est retenu sans le choix du conseil.
    """
    from app.models.budget import BudgetExercice, BudgetPoste
    from app.services.notes_debit_rattachements import _sans_accents

    lignes = (await db.execute(
        select(BudgetExercice.annee, BudgetPoste.id, BudgetPoste.code, BudgetPoste.libelle, BudgetPoste.parent_id, BudgetPoste.parent_code)
        .join(BudgetExercice, BudgetExercice.id == BudgetPoste.exercice_id)
        .where(
            BudgetPoste.organisation_id == organisation_id,
            BudgetExercice.organisation_id == organisation_id,
            BudgetPoste.is_deleted.is_(False),
            BudgetPoste.active.is_(True),
            func.upper(BudgetPoste.type) == "RECETTE",
        )
        .order_by(BudgetExercice.annee, BudgetPoste.code)
    )).all()
    parents_id = {ligne.parent_id for ligne in lignes if ligne.parent_id}
    parents_code = {(ligne.annee, ligne.parent_code) for ligne in lignes if ligne.parent_code}
    par_id = {ligne.id: ligne for ligne in lignes}
    par_code = {(ligne.annee, ligne.code): ligne for ligne in lignes}

    def propose(ligne: Any) -> bool:
        if "penalit" in _sans_accents(ligne.libelle):
            return False
        vus: set[int] = set()
        while ligne is not None and ligne.id not in vus:
            if "cotis" in _sans_accents(ligne.libelle):
                return True
            vus.add(ligne.id)
            ligne = par_id.get(ligne.parent_id) or par_code.get((ligne.annee, ligne.parent_code))
        return False

    options: dict[str, list[dict[str, Any]]] = {}
    for ligne in lignes:
        if ligne.id in parents_id or (ligne.annee, ligne.code) in parents_code:
            continue
        options.setdefault(str(ligne.annee), []).append({
            "code": ligne.code.strip().upper(), "libelle": ligne.libelle, "propose": propose(ligne),
        })
    return options


async def _verifier_postes_cotisation(
    db: AsyncSession, organisation_id: int, avant: dict[str, list[str]], apres: dict[str, list[str]]
) -> None:
    """Refuse un code ajouté qui n'est pas au budget de son exercice ; un code déjà réglé reste permis."""
    ajouts = {annee: set(codes) - set(avant.get(annee, [])) for annee, codes in apres.items()}
    if not any(ajouts.values()):
        return
    options = await _postes_cotisation_options(db, organisation_id)
    for annee, codes in ajouts.items():
        inconnus = sorted(codes - {poste["code"] for poste in options.get(annee, [])})
        if inconnus:
            raise HTTPException(
                status_code=422,
                detail=f"Poste de recette introuvable au budget {annee} : {', '.join(inconnus)}.",
            )


async def _unites_options(db: AsyncSession, organisation_id: int) -> list[dict[str, Any]]:
    """Les unités opérationnelles actives du conseil, pour choisir celle que cite le relevé."""
    from app.models.service import Service

    lignes = (await db.execute(
        select(Service.id, Service.libelle)
        .where(Service.organisation_id == organisation_id, Service.is_active.is_(True))
        .order_by(Service.libelle)
    )).all()
    return [{"id": identifiant, "libelle": libelle} for identifiant, libelle in lignes]


def _bareme_reglages() -> dict[str, dict[str, str]]:
    """Le barème d'origine par catégorie : la page de réglages en part et y revient."""
    return {categorie: verdict_engine.bareme_categorie(categorie) for categorie in verdict_engine.CATEGORIES_REGLABLES}


async def _ligne_reglages(db: AsyncSession, organisation_id: int) -> TableauReglagesConseil | None:
    return (await db.execute(
        select(TableauReglagesConseil).where(TableauReglagesConseil.organisation_id == organisation_id)
    )).scalar_one_or_none()


async def invalider_tous_exercices(db: AsyncSession, organisation_id: int) -> None:
    """Marque obsolètes les analyses de tous les exercices du conseil."""
    exercices = (await db.execute(
        select(TableauImport.exercice).where(TableauImport.organisation_id == organisation_id).distinct()
    )).scalars().all()
    for exercice in exercices:
        await _invalider_analyses(db, organisation_id, exercice)


async def retours_de_l_annee(db: AsyncSession, organisation_ids: list[int], annee: int | None) -> tuple[str, ...]:
    """N° d'ordre normalisés des membres revenus au Tableau l'année de l'exercice,
    dans les conseils donnés : inactifs, puis cotisation soldée, ou
    retour déclaré (sortie levée, remise en exercice)."""
    from .retours import retours_du_conseil

    if annee is None:
        return ()
    numeros: set[str] = set()
    for org_id in organisation_ids:
        ligne = await _ligne_reglages(db, org_id)
        annees_min = verdict_engine.TableauReglages.from_dict(ligne.reglages if ligne else None).retour_annees_min
        numeros.update(n for n, a in (await retours_du_conseil(db, org_id, annees_min)).items() if a == annee)
    return tuple(sorted(numeros))


async def reglages_conseil(db: AsyncSession, organisation_id: int) -> verdict_engine.TableauReglages:
    """Les réglages du conseil, les mêmes pour tous les exercices et quel que soit l'import."""
    from .retours import retours_du_conseil

    ligne = await _ligne_reglages(db, organisation_id)
    reglages = verdict_engine.TableauReglages.from_dict(ligne.reglages if ligne else None)
    reglages.retours = await retours_du_conseil(db, organisation_id, reglages.retour_annees_min)
    return reglages


async def set_reglages(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
    reglages: dict,
) -> dict:
    """Enregistre les réglages de délibération sur un import (metadata_json)."""
    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    ligne = await _ligne_reglages(db, organisation_id)
    current = dict((ligne.reglages if ligne else None) or {})
    postes_avant = verdict_engine.TableauReglages.from_dict(current).postes_cotisation
    current.update({k: v for k, v in reglages.items() if v is not None})
    # valider via le dataclass (ignore les clés inconnues)
    validated = verdict_engine.TableauReglages.from_dict(current)
    await _verifier_postes_cotisation(db, organisation_id, postes_avant, validated.postes_cotisation)
    reglages_valides = validated.a_enregistrer()
    if ligne is None:
        ligne = TableauReglagesConseil(organisation_id=organisation_id)
        db.add(ligne)
    ligne.reglages = dict(reglages_valides)
    flag_modified(ligne, "reglages")
    # Les mêmes réglages valent pour tous les exercices : chacun est à recalculer.
    await invalider_tous_exercices(db, organisation_id)
    await db.commit()
    return await _reglages_affiches(db, organisation_id, reglages_valides)


async def export_tableau(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
    organisation_nom: str = "CONSEIL PROVINCIAL",
    scope: str = "import",
) -> tuple[bytes, str]:
    """Génère le tableau provincial de sortie (.xlsx). Renvoie (octets, nom_fichier)."""
    from .exporter import build_workbook

    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")

    analyse = await get_analyse_for_import(db, organisation_id, import_id, scope=scope)
    if analyse is None or analyse.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"L'analyse {scope} doit être exécutée ou relancée avant l'export.",
        )

    exercice_annee = _exercice_annee(imp.exercice)
    reglages = await reglages_conseil(db, organisation_id)
    dossier_rows = await _dossiers_de_l_analyse(db, organisation_id, import_id, analyse, scope)
    cotisations = await _cotisations_notes(db, organisation_id, imp.exercice)
    couvertures = await _couvertures_par_numero(db, organisation_id, imp.exercice)
    # Une analyse antérieure à la règle, ou celle d'un import, peut encore compter une fiche d'essai.
    dossiers = [
        _dossier_pour_sortie(d, cotisations, reglages, couvertures, imp) for d in dossier_rows
        if not est_fiche_essai(d.nom, d.numero_ordre)
    ]
    if scope == "base":
        # Les membres des fichiers PP/PM, sans dossier : leur conclusion est celle de la Base.
        base = await get_base_tableau(db, [organisation_id], exercice=imp.exercice)
        dossiers += [
            _membre_pour_sortie(m) for m in base["membres_a_completer"]
            if not m.get("sortie") and not est_fiche_essai(m.get("nom"), m.get("numero_ordre"))
        ]
    content = build_workbook(dossiers, imp.exercice, reglages, exercice_annee, organisation_nom)
    suffixe = "base" if scope == "base" else str(import_id)
    # Les données de l'exercice X préparent le Tableau X+1.
    fname = f"Tableau_{verdict_engine.annee_tableau(imp.exercice)}_{suffixe}.xlsx"
    return content, fname


async def _dossiers_de_l_analyse(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
    analyse: TableauAnalyse,
    scope: str,
) -> list[TableauDossier]:
    """Les dossiers sur lesquels l'analyse a réellement porté, quel que soit son périmètre."""
    source_ids = [int(value) for value in (analyse.source_dossier_ids or [])]
    if source_ids:
        return list((await db.execute(
            select(TableauDossier).where(
                TableauDossier.organisation_id == organisation_id,
                TableauDossier.id.in_(source_ids),
            ).order_by(TableauDossier.nom, TableauDossier.id)
        )).scalars().all())
    if scope == "import":
        # Compatibilité des analyses créées avant l'introduction des instantanés.
        return await list_dossiers(db, organisation_id, import_id=import_id)
    if (analyse.stats_json or {}).get("membres_pp_pm"):
        # Base sans classeur Tableau : seuls les membres PP/PM, ajoutés par l'export.
        return []
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="L'analyse de base doit être relancée avant l'export.",
    )


def _dossier_pour_sortie(
    d: TableauDossier,
    cotisations: dict[str, dict[str, Any]] | None = None,
    reglages: verdict_engine.TableauReglages | None = None,
    couvertures: dict[str, dict[str, Any]] | None = None,
    imp: TableauImport | None = None,
) -> dict[str, Any]:
    return {
        "id": d.id,
        "numero_ordre": d.numero_ordre,
        "nom": d.nom,
        "prenom": d.prenom,
        "categorie": d.categorie,
        "cotisation_payee": _cotisation_effective(d.numero_ordre, d.cotisation_payee, cotisations or {}, d.categorie, reglages),
        "cotisation_partielle": _cotisation_partielle(d.numero_ordre, cotisations or {}, d.categorie, reglages),
        "assurance": _assurance_effective(
            d.numero_ordre, d.categorie, d.assurance, couvertures or {}, reglages,
            imp.date_situation if imp else None, imp.exercice if imp else None,
        ),
        "chiffre_affaires": d.chiffre_affaires,
        "heures_forco": float(d.heures_forco) if d.heures_forco is not None else None,
        "sexe": d.sexe,
        "date_naissance": d.date_naissance.isoformat() if d.date_naissance else None,
        "age": d.age,
        "nif": d.nif,
        "anciennete": d.anciennete,
        "telephone": d.telephone,
        "email": d.email,
        "cabinet": d.cabinet,
        "conclusion": d.conclusion,
        "conclusion_motif": d.conclusion_motif,
        "raw_data": d.raw_data or {},
    }


def _membre_pour_sortie(m: dict[str, Any]) -> dict[str, Any]:
    """Un membre PP/PM au format des lignes de l'export, conclusion de la Base comprise."""
    notes = m.get("cotisation_notes") or {}
    etat = notes.get("etat")
    return {
        "id": m.get("id"),
        "numero_ordre": m.get("numero_ordre"),
        "nom": m.get("nom"),
        "prenom": None,
        "categorie": m.get("categorie"),
        "cotisation_payee": None if etat is None else etat == "payee",
        "cotisation_partielle": etat == "partielle",
        "assurance": m.get("assurance_valide"),
        "chiffre_affaires": m.get("chiffre_affaires"),
        "heures_forco": m.get("nhv"),
        "sexe": m.get("sexe"),
        "date_naissance": None,
        "age": None,
        "nif": m.get("nif"),
        "anciennete": m.get("anciennete_libelle"),
        "telephone": m.get("telephone"),
        "email": m.get("email"),
        "cabinet": m.get("cabinet"),
        "conclusion": m.get("conclusion"),
        "conclusion_motif": m.get("conclusion_motif"),
        "raw_data": {"gerant": m.get("associe_gerant"), "raison_sociale": m.get("raison_sociale")},
    }


_MESSAGE_SANS_DOSSIER = (
    "Ce fichier ne contient aucun dossier à analyser : les fichiers de membres, de chiffres d'affaires et "
    "d'assurance ne portent pas la cotisation. Ses membres figurent dans la Base Tableau, et le rapport "
    "complet est disponible sur le périmètre « Base consolidée »."
)


async def _numeros_ecartes(db: AsyncSession, organisation_id: int, exercice: str) -> dict[str, str]:
    """Numéros que le conseil a déclarés erronés, conservés avec les imports de l'exercice."""
    metadonnees = (await db.execute(
        select(TableauImport.metadata_json).where(
            TableauImport.organisation_id == organisation_id,
            TableauImport.exercice == exercice,
        )
    )).scalars().all()
    ecartes: dict[str, str] = {}
    for metadonnee in metadonnees:
        ecartes.update((metadonnee or {}).get("numeros_ecartes") or {})
    return ecartes


async def _couvertures_par_numero(db: AsyncSession, organisation_id: int, exercice: str) -> dict[str, dict[str, Any]]:
    """Pour chaque N° d'ordre : la couverture d'assurance la plus récente de l'exercice.

    {"souscrit": bool|None, "debut": date|None, "fin": date|None} — de quoi
    juger si l'assurance est valide à la date de référence de la catégorie.
    """
    lignes = (await db.execute(
        select(
            TableauInsuranceDeclaration.numero_ordre_normalise,
            TableauInsuranceDeclaration.souscrit_normalise,
            TableauInsuranceDeclaration.date_souscription,
            TableauInsuranceDeclaration.fin_couverture,
        )
        .join(TableauImport, TableauImport.id == TableauInsuranceDeclaration.source_import_id)
        .where(TableauInsuranceDeclaration.organisation_id == organisation_id, TableauImport.exercice == exercice)
        .order_by(TableauInsuranceDeclaration.date_situation, TableauInsuranceDeclaration.id)
    )).all()
    resultat: dict[str, dict[str, Any]] = {}
    for numero, souscrit, debut, fin in lignes:
        cle = _norm_numero_ordre(numero)
        if not cle:
            continue
        precedente = resultat.get(cle)
        # La couverture qui finit le plus tard l'emporte : une nouvelle police
        # ne s'efface pas devant une ancienne relue plus tard.
        if precedente is None or (fin is not None and (precedente["fin"] is None or fin >= precedente["fin"])):
            resultat[cle] = {"souscrit": souscrit, "debut": debut, "fin": fin}
    return resultat


def _assurance_effective(
    numero_ordre: str | None,
    categorie: str | None,
    valeur_import: bool | None,
    couvertures: dict[str, dict[str, Any]],
    reglages: verdict_engine.TableauReglages | None,
    date_situation: Any,
    exercice: str | None,
) -> bool | None:
    couverture = couvertures.get(_norm_numero_ordre(numero_ordre) or "") if numero_ordre else None
    # Un fichier établi en N+1 juge encore l'exercice N : la couverture n'a pas à
    # dépasser le 31 décembre de N.
    if isinstance(date_situation, date) and re.search(r"20\d{2}", str(exercice or "")):
        date_situation = min(date_situation, _date_situation_par_defaut(exercice))
    return verdict_engine.assurance_valide(categorie, couverture, valeur_import, reglages, date_situation=date_situation)


async def _declarations_ca(db: AsyncSession, organisation_id: int, exercice: str) -> dict[str, list[tuple[bool, Any]]]:
    """Pour chaque N° d'ordre : (ca_present, date de mise à jour) de chaque déclaration de l'exercice."""
    lignes = (await db.execute(
        select(TableauCaDeclaration.numero_ordre_normalise, TableauCaDeclaration.ca_present, TableauCaDeclaration.date_mise_a_jour)
        .join(TableauImport, TableauImport.id == TableauCaDeclaration.source_import_id)
        .where(TableauCaDeclaration.organisation_id == organisation_id, TableauImport.exercice == exercice)
    )).all()
    resultat: dict[str, list[tuple[bool, Any]]] = {}
    for numero, present, quand in lignes:
        cle = _norm_numero_ordre(numero)
        if cle and present is not None:
            resultat.setdefault(cle, []).append((bool(present), quand))
    return resultat


async def _declarations_par_numero(db: AsyncSession, organisation_id: int, exercice: str, modele, champ) -> dict[str, bool]:
    """Pour chaque N° d'ordre : vrai si au moins une déclaration de l'exercice le dit."""
    lignes = (await db.execute(
        select(modele.numero_ordre_normalise, champ)
        .join(TableauImport, TableauImport.id == modele.source_import_id)
        .where(modele.organisation_id == organisation_id, TableauImport.exercice == exercice)
    )).all()
    resultat: dict[str, bool] = {}
    for numero, valeur in lignes:
        cle = _norm_numero_ordre(numero)
        if cle and valeur is not None:
            resultat[cle] = resultat.get(cle, False) or bool(valeur)
    return resultat


async def analyse_du_perimetre(
    db: AsyncSession, organisation_id: int, imp: TableauImport, scope: str
) -> TableauAnalyse | None:
    if scope == "base":
        # L'analyse de la base est rattachée à l'import le plus récent de l'exercice,
        # qui n'est pas forcément celui sélectionné à l'écran.
        return (await db.execute(
            select(TableauAnalyse).where(
                TableauAnalyse.organisation_id == organisation_id,
                TableauAnalyse.exercice == imp.exercice,
                TableauAnalyse.scope == "base",
            ).order_by(TableauAnalyse.updated_at.desc(), TableauAnalyse.id.desc()).limit(1)
        )).scalars().first()
    return await get_analyse_for_import(db, organisation_id, imp.id, scope="import")


async def export_rapport_complet(
    db: AsyncSession,
    organisation_id: int,
    import_id: int,
    format_sortie: str = "pdf",
    scope: str = "import",
    categorie: str | None = None,
    formation: str = "heures",
    personne: str = "toutes",
    actif: str = "tous",
    definitif: bool = False,
    details_forco: bool = False,
) -> tuple[bytes, str]:
    """Génère le rapport complet (PDF ou Excel) de l'analyse. Renvoie (octets, nom_fichier).

    `categorie` (« EC Cabinet »…) limite le rapport à une catégorie : tableau de bord et liste.
    `definitif` : sans lui, c'est un projet (titre, filigrane, sans signature, fichier « Projet_… »).
    `details_forco` : ajoute à l'Excel les heures du bilan Forco année par année (sans effet
    pour les sociétés, que la formation ne concerne pas).
    """
    # Import différé : le service des journaux dépend d'endpoints qui importent des services.
    from app.services.journaux_annexes import _identite

    from . import rapport_complet

    imp = await get_import(db, organisation_id, import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    filtre_perimetre = (
        TableauDossier.exercice == imp.exercice if scope == "base" else TableauDossier.import_id == import_id
    )
    a_des_dossiers = (await db.execute(
        select(TableauDossier.id)
        .where(TableauDossier.organisation_id == organisation_id, filtre_perimetre)
        .limit(1)
    )).first() is not None

    # Sans dossier, il n'y a rien à analyser : la base se présente telle qu'importée.
    analyse: TableauAnalyse | None = None
    if a_des_dossiers:
        analyse = await analyse_du_perimetre(db, organisation_id, imp, scope)
        consigne = (
            "Cliquez sur « Analyser la base » dans l'onglet de la base du Tableau." if scope == "base"
            else "Cliquez sur « Analyser cet import » dans l'onglet des imports."
        )
        if analyse is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Aucune analyse pour ce périmètre. {consigne}")
        if analyse.status != "completed":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"L'analyse n'est plus à jour : des données ont changé depuis. {consigne}")
        import_id = analyse.import_id
        imp = await get_import(db, organisation_id, import_id) or imp
    elif scope != "base":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_MESSAGE_SANS_DOSSIER)

    dossier_rows = await _dossiers_de_l_analyse(db, organisation_id, import_id, analyse, scope) if analyse else []
    actifs = await actifs_par_membre(db, [organisation_id], imp.exercice)
    cotisations = await _cotisations_notes(db, organisation_id, imp.exercice)
    reglages_rapport = await reglages_conseil(db, organisation_id)
    couvertures = await _couvertures_par_numero(db, organisation_id, imp.exercice)
    dossiers = [
        {
            **_dossier_pour_sortie(d, cotisations, reglages_rapport, couvertures, imp),
            "actif": actif_de(actifs, organisation_id, d.numero_ordre, d.categorie),
        }
        for d in dossier_rows
    ]
    # Après les dossiers : ils gardent la conclusion enregistrée par l'analyse.
    for d in dossiers:
        d["gerant_situation"] = await _situation_gerant(
            db, organisation_id, imp.exercice, d["categorie"], d["raw_data"].get("gerant"), reglages_rapport,
        )
    if scope == "base":
        membres, _ = await list_membres_a_completer(db, [organisation_id], imp.exercice)
        if membres:
            deliberations = await deliberations_service.deliberations_en_vigueur(db, [organisation_id], imp.exercice)
            declarations_ca = await _declarations_ca(db, organisation_id, imp.exercice)
            # Jugé membre par membre : la date à partir de laquelle une déclaration compte dépend de la catégorie.
            ca = {
                cle: verdict_engine.ca_declare(m.categorie, declarations_ca.get(cle), reglages_rapport)
                for m in membres
                if (cle := _norm_numero_ordre(m.numero_ordre))
            }
            assurances = await _declarations_par_numero(db, organisation_id, imp.exercice, TableauInsuranceDeclaration, TableauInsuranceDeclaration.souscrit_normalise)
            for m in membres:
                membre = rapport_complet.membre_en_dossier(m, ca, assurances, _norm_numero_ordre)
                membre["cotisation_payee"] = _cotisation_effective(
                    m.numero_ordre, membre["cotisation_payee"], cotisations, m.categorie, reglages_rapport
                )
                membre["cotisation_partielle"] = _cotisation_partielle(m.numero_ordre, cotisations, m.categorie, reglages_rapport)
                if membre["assurance"] is not None or _norm_numero_ordre(m.numero_ordre) in couvertures:
                    membre["assurance"] = _assurance_effective(
                        m.numero_ordre, m.categorie, membre["assurance"], couvertures, reglages_rapport,
                        imp.date_situation, imp.exercice,
                    )
                membre["gerant_situation"] = await _situation_gerant(
                    db, organisation_id, imp.exercice, m.categorie, m.gerant, reglages_rapport,
                )
                # Mêmes règles de délibération que la Base : le membre sans dossier
                # reçoit sa conclusion, calculée sur ce que les fichiers disent de lui.
                verdict = deliberations_service.appliquer(
                    verdict_engine.evaluer(
                        {**membre, "anciennete": verdict_engine.libelle_anciennete(m.numero_ordre, _exercice_annee(imp.exercice))},
                        _exercice_annee(imp.exercice),
                        reglages_rapport,
                    ),
                    deliberations_service.pour_membre(deliberations, organisation_id, m.numero_ordre),
                )
                membre["conclusion"] = verdict["conclusion"]
                membre["conclusion_motif"] = verdict["motif"]
                dossiers.append(membre)
    ecartes = await _numeros_ecartes(db, organisation_id, imp.exercice)
    dossiers = [d for d in dossiers if not rapport_complet.est_fiche_essai(d.get("nom"), d.get("numero_ordre"))]
    numeros_ecartes = {
        numero_normalise
        for numero in ecartes
        if (numero_normalise := _norm_numero_ordre(numero)) is not None
    }
    dossiers = [d for d in dossiers if _norm_numero_ordre(d.get("numero_ordre")) not in numeros_ecartes]
    if not dossiers:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Aucun membre pour l'exercice {imp.exercice}.")
    # De retour au Tableau cette année : inactif dans le fichier, mais revenu en soldant
    # leur cotisation. Le rapport le compte en exercice et le présente à part.
    from app.services.notes_debit_import import cle_numero_ordre

    from .retours import annees_d_arrieres

    annee_rapport = _exercice_annee(imp.exercice)
    for d in dossiers:
        retour = reglages_rapport.annee_retour(d.get("numero_ordre"), annee_rapport)
        d["de_retour"] = retour is not None and retour == annee_rapport
        if d["de_retour"]:
            notes = cotisations.get(cle_numero_ordre(d.get("numero_ordre"))) or {}
            d["annees_arrieres"] = annees_d_arrieres(notes) if notes else None
            d["attestee"] = bool(notes.get("attestee")) and not notes.get("nb_notes")
    dossiers_filtres = [d for d in dossiers if rapport_complet.dans_le_filtre(d, personne, actif)]
    if not dossiers_filtres:
        if actif == "retour":
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Aucun membre de retour au Tableau en {imp.exercice}.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Aucun membre ne correspond aux filtres Personne et Statut pour l'exercice {imp.exercice}.")
    if categorie and not any(rapport_complet.norm_categorie(d.get("categorie")) == categorie for d in dossiers_filtres):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"Aucun membre de la catégorie {categorie} pour l'exercice {imp.exercice}.")
    identite = await _identite(db, organisation_id, "")
    source = "Base consolidée de l'exercice" if scope == "base" else f"Fichier {imp.file_name}"
    contexte = rapport_complet.ContexteRapport(
        exercice=imp.exercice,
        date_situation=imp.date_situation,
        source=source,
        organisation=identite.nom,
        contact=identite.contact,
        logo=identite.logo,
        reglages=reglages_rapport,
        exercice_annee=_exercice_annee(imp.exercice),
        genere_le=datetime.now(timezone.utc).date(),
        categorie=categorie,
        formation=formation,
        personne=personne,
        actif=actif,
        signature=await signature_commission(db, organisation_id, identite.nom),
        definitif=definitif,
        details_forco=details_forco and format_sortie == "xlsx" and categorie != "Société" and personne != "morale",
    )
    donnees = rapport_complet.construire_donnees(dossiers, contexte)
    # Le périmètre clôt le nom : la base, ou le fichier importé (sans extension, raccourci).
    fichier = re.sub(r"\.[^.]+$", "", imp.file_name or "")[:40] or str(import_id)
    perimetre = "Base" if scope == "base" else f"Fichier_{fichier}"
    if format_sortie == "xlsx":
        return rapport_complet.build_excel(donnees), rapport_complet.nom_fichier(contexte, "xlsx", perimetre)
    return rapport_complet.build_pdf(donnees), rapport_complet.nom_fichier(contexte, "pdf", perimetre)


async def create_report(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    payload: TableauReportCreate,
) -> TableauReport:
    imp = await get_import(db, organisation_id, payload.import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    if payload.exercice != imp.exercice:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="L'exercice ne correspond pas à l'import.")

    # La base : son analyse est rattachée au dernier import de l'exercice, pas forcément à celui choisi.
    analyse = await analyse_du_perimetre(db, organisation_id, imp, payload.scope)
    if analyse is None or analyse.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"L'analyse {payload.scope} doit être exécutée avant de générer le rapport.",
        )
    anomaly_rows = await list_anomalies(db, organisation_id, analyse_id=analyse.id)
    anomaly_dicts = [
        {"dossier_id": a.dossier_id, "type_anomalie": a.type_anomalie, "gravite": a.gravite, "description": a.description}
        for a in anomaly_rows
    ]

    stats = {
        "total_dossiers": analyse.total_dossiers if analyse else 0,
        "dossiers_complets": analyse.dossiers_complets if analyse else 0,
        "dossiers_incomplets": analyse.dossiers_incomplets if analyse else 0,
        "anomalies_count": analyse.anomalies_count if analyse else 0,
        "doublons_count": analyse.doublons_count if analyse else 0,
        "cotisations_non_payees": analyse.cotisations_non_payees if analyse else 0,
        "heures_forco_insuffisantes": analyse.heures_forco_insuffisantes if analyse else 0,
        "assurances_manquantes": analyse.assurances_manquantes if analyse else 0,
        "stats_json": analyse.stats_json if analyse else {},
    }

    from app.services.journaux_annexes import _identite

    identite = await _identite(db, organisation_id, "")
    contenu = generate_analyse_report(
        payload.exercice,
        stats,
        anomaly_dicts,
        payload.instructions,
        scope=payload.scope,
        signature=(await signature_commission(db, organisation_id, identite.nom)).lignes(),
    )

    report = TableauReport(
        organisation_id=organisation_id,
        user_id=user.id,
        import_id=payload.import_id,
        exercice=payload.exercice,
        type_rapport=payload.type_rapport,
        titre=payload.titre,
        contenu=contenu,
        format_sortie="text",
        status="draft",
        metadata_json={
            "analyse_id": analyse.id,
            "scope": payload.scope,
            "source_import_ids": analyse.source_import_ids or [],
            "source_dossier_ids": analyse.source_dossier_ids or [],
        },
    )
    db.add(report)
    await db.commit()
    return report


def _decision_pv(
    decision: TableauDecision,
    numero_ordre: str | None,
    nom: str | None,
    prenom: str | None,
) -> dict[str, Any]:
    """Décision telle qu'elle doit apparaître au PV : nommée, pas seulement numérotée."""
    return {
        "decision_id": decision.id,
        "dossier_id": decision.dossier_id,
        "numero_ordre": numero_ordre,
        "membre": " ".join(part for part in [(nom or "").strip(), (prenom or "").strip()] if part),
        "type_decision": decision.type_decision,
        "decision": decision.decision,
        "motif": decision.motif,
    }


async def create_pv(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    payload: TableauPVCreate,
) -> TableauReport:
    imp = await get_import(db, organisation_id, payload.import_id)
    if imp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Import introuvable")
    if payload.exercice != imp.exercice:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="L'exercice ne correspond pas à l'import.")

    # La base : son analyse est rattachée au dernier import de l'exercice, pas forcément à celui choisi.
    analyse = await analyse_du_perimetre(db, organisation_id, imp, payload.scope)
    if analyse is None or analyse.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"L'analyse {payload.scope} doit être exécutée avant de générer le PV.",
        )
    stats = {
        "total_dossiers": analyse.total_dossiers if analyse else 0,
        "dossiers_complets": analyse.dossiers_complets if analyse else 0,
        "anomalies_count": analyse.anomalies_count if analyse else 0,
    }

    decision_ids = [int(v) for v in (analyse.source_decision_ids or [])]
    res = await db.execute(
        select(TableauDecision, TableauDossier.numero_ordre, TableauDossier.nom, TableauDossier.prenom)
        .join(TableauDossier, TableauDecision.dossier_id == TableauDossier.id)
        .where(
            TableauDecision.organisation_id == organisation_id,
            TableauDecision.id.in_(decision_ids),
        )
        .order_by(TableauDecision.created_at.asc(), TableauDecision.id.asc())
    )
    decisions = [_decision_pv(d, numero, nom, prenom) for d, numero, nom, prenom in res.all()]

    # Une décision de l'exercice qui ne retombe sur aucun dossier analysé — membre
    # sans n° d'ordre écarté de la consolidation, homonymes indistinguables,
    # dossier hors du périmètre choisi — ne doit pas disparaître du PV sans que
    # la commission le sache.
    hors_perimetre = select(TableauDecision, TableauDossier.numero_ordre, TableauDossier.nom, TableauDossier.prenom).join(
        TableauDossier, TableauDecision.dossier_id == TableauDossier.id
    ).where(
        TableauDecision.organisation_id == organisation_id,
        TableauDossier.exercice == imp.exercice,
    ).order_by(TableauDecision.created_at.asc(), TableauDecision.id.asc())
    if decision_ids:
        hors_perimetre = hors_perimetre.where(TableauDecision.id.notin_(decision_ids))
    orphelines = [
        _decision_pv(d, numero, nom, prenom)
        for d, numero, nom, prenom in (await db.execute(hors_perimetre)).all()
    ]

    contenu = generate_pv(
        payload.exercice,
        stats,
        decisions,
        payload.instructions,
        scope=payload.scope,
        decisions_hors_perimetre=orphelines,
    )

    report = TableauReport(
        organisation_id=organisation_id,
        user_id=user.id,
        import_id=payload.import_id,
        exercice=payload.exercice,
        type_rapport="pv",
        titre=f"Procès-verbal Commission Tableau — {payload.exercice}",
        contenu=contenu,
        format_sortie="text",
        status="draft",
        metadata_json={
            "analyse_id": analyse.id,
            "scope": payload.scope,
            "source_import_ids": analyse.source_import_ids or [],
            "source_dossier_ids": analyse.source_dossier_ids or [],
            "source_decision_ids": decision_ids,
            "decisions_hors_perimetre": [d["decision_id"] for d in orphelines],
        },
    )
    db.add(report)
    await db.commit()
    return report
