from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import anyio
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import and_, case, false, func, or_, select, update
from sqlalchemy.exc import DataError, IntegrityError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession
from io import BytesIO

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.expert_comptable import ExpertComptable
from app.models.organisation import Organisation
from app.models.category_changes_history import CategoryChangesHistory
from app.models.user import User
from app.services.recherche_nom import compact_sql, mots_recherches, sans_accents_sql
from app.schemas.expert import (
    CATEGORIE_STAGIAIRE,
    CategoryChangeRequest,
    CategoryChangeResponse,
    ExpertComptableCreate,
    ExpertComptableResponse,
    ExpertComptableUpdate,
    ExpertsListResponse,
    ExpertImportRow,
    ExpertImportRequest,
    ExpertImportResponse,
)

router = APIRouter()
logger = logging.getLogger(__name__)


async def require_expert_admin(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> User:
    role = (user.role or "").lower()
    if role == "super_admin":
        return user
    if role == "admin" and user.organisation_id:
        org_res = await db.execute(select(Organisation.slug).where(Organisation.id == user.organisation_id))
        slug = (org_res.scalar_one_or_none() or "").lower()
        if slug == "cn":
            return user
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Action réservée au Conseil National (CN).",
    )


def _normalize_value(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _strip_accents(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", value) if not unicodedata.combining(c))


# Un stagiaire est rangé dans le même registre que les experts : il paie à la
# caisse et garde son historique lorsqu'il est inscrit au Tableau. Seul son
# statut professionnel le distingue ; la page lui réserve sa propre liste.
STATUT_STAGIAIRE = "Stagiaire"

# Durée du stage professionnel, en années : au-delà, le stage est « au terme »
# et le stagiaire attend son inscription au Tableau.
DUREE_STAGE_ANNEES = 3


def _normalize_statut_professionnel(value: str | None) -> str | None:
    if not value:
        return None
    trimmed = value.strip()
    compact = trimmed.replace("_", " ").replace("-", " ")
    compact = " ".join(compact.split())
    normalized = _strip_accents(compact).lower()
    mapping = {
        "en cabinet": "En Cabinet",
        "independant": "Indépendant",
        "salarie": "Salarié",
        "cabinet": "Cabinet",
        "stagiaire": STATUT_STAGIAIRE,
    }
    return mapping.get(normalized, trimmed)


def _statut_professionnel_variants(value: str) -> list[str]:
    canonical = _normalize_statut_professionnel(value)
    if not canonical:
        return []
    variants = {
        "En Cabinet": [
            "En Cabinet",
            "En cabinet",
            "en cabinet",
            "EN CABINET",
            "en_cabinet",
            "En_Cabinet",
            "en-cabinet",
            "En-Cabinet",
        ],
        "Indépendant": [
            "Indépendant",
            "indépendant",
            "Independant",
            "independant",
            "INDEPENDANT",
        ],
        "Salarié": [
            "Salarié",
            "salarié",
            "Salarie",
            "salarie",
            "SALARIE",
        ],
        "Cabinet": [
            "Cabinet",
            "cabinet",
            "CABINET",
        ],
        STATUT_STAGIAIRE: [
            "Stagiaire",
            "stagiaire",
            "STAGIAIRE",
        ],
    }
    return variants.get(canonical, [canonical])


def _coerce_json_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _coerce_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_coerce_json_value(v) for v in value]
    return str(value)


def _normalize_phone(raw: str) -> str | None:
    if not raw:
        return None
    raw = raw.strip()
    if not raw:
        return None
    has_plus = raw.startswith("+")
    digits = "".join(ch for ch in raw if ch.isdigit())
    if not digits:
        return None
    if has_plus:
        return f"+{digits}"
    if digits.startswith("0") and len(digits) == 10:
        return f"+243{digits[1:]}"
    if len(digits) == 9:
        return f"+243{digits}"
    if digits.startswith("243"):
        return f"+{digits}"
    return None


def _normalize_email(raw: str) -> str | None:
    if not raw:
        return None
    value = raw.strip().lower()
    return value or None


def _is_valid_email(value: str) -> bool:
    return re.match(r"^[^\s@]+@[^\s@]+\.[^\s@]+$", value) is not None


def _read_excel_rows(file_bytes: bytes) -> list[dict]:
    try:
        from openpyxl import load_workbook  # lazy import
    except Exception:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="openpyxl not installed")
    wb = load_workbook(filename=BytesIO(file_bytes), data_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return []
    # La liste nationale écrit « N° d’ordre » avec l’apostrophe typographique.
    headers = [str(h).strip().replace("\u2019", "'") if h is not None else "" for h in rows[0]]
    data_rows: list[dict] = []
    for row in rows[1:]:
        row_dict = {}
        for idx, header in enumerate(headers):
            if not header:
                continue
            row_dict[header] = row[idx] if idx < len(row) else None
        data_rows.append(row_dict)
    return data_rows


# Chefs-lieux des 26 provinces et principales villes, pour rattacher un
# expert de la liste nationale, qui ne donne que la ville.
_VILLE_PROVINCE: dict[str, str] = {
    "kinshasa": "Kinshasa",
    "matadi": "Kongo-Central",
    "boma": "Kongo-Central",
    "muanda": "Kongo-Central",
    "moanda": "Kongo-Central",
    "mbanza-ngungu": "Kongo-Central",
    "kenge": "Kwango",
    "bandundu": "Kwilu",
    "kikwit": "Kwilu",
    "inongo": "Mai-Ndombe",
    "tshikapa": "Kasaï",
    "kananga": "Kasaï-Central",
    "mbuji-mayi": "Kasaï-Oriental",
    "mbujimayi": "Kasaï-Oriental",
    "kabinda": "Lomami",
    "mwene-ditu": "Lomami",
    "lusambo": "Sankuru",
    "lodja": "Sankuru",
    "kindu": "Maniema",
    "bukavu": "Sud-Kivu",
    "uvira": "Sud-Kivu",
    "goma": "Nord-Kivu",
    "butembo": "Nord-Kivu",
    "beni": "Nord-Kivu",
    "bunia": "Ituri",
    "isiro": "Haut-Uele",
    "buta": "Bas-Uele",
    "kisangani": "Tshopo",
    "boende": "Tshuapa",
    "lisala": "Mongala",
    "gbadolite": "Nord-Ubangi",
    "gemena": "Sud-Ubangi",
    "mbandaka": "Équateur",
    "kamina": "Haut-Lomami",
    "kolwezi": "Lualaba",
    "lubumbashi": "Haut-Katanga",
    "likasi": "Haut-Katanga",
    "kalemie": "Tanganyika",
}


def _province_from_ville(ville: str | None) -> str | None:
    if not ville:
        return None
    key = "-".join(_strip_accents(ville).lower().replace("-", " ").split())
    return _VILLE_PROVINCE.get(key)


def _situation_to_active(situation: Any) -> bool | None:
    """État actif/inactif lu dans la colonne « Situation » ; None si vide ou illisible."""
    normalized = _strip_accents(_normalize_value(situation)).lower()
    if "inactif" in normalized:
        return False
    if "actif" in normalized:
        return True
    return None


def _category_fields_from_statut(statut: str) -> dict[str, str] | None:
    """Catégorie d'une ligne de la liste nationale, lue dans sa colonne « Statut »."""
    normalized = " ".join(_strip_accents(statut).lower().replace("_", " ").replace("-", " ").split())
    if normalized in {"sec", "cabinet", "societe", "societe d'expertise comptable"}:
        return {"type_ec": "SEC", "categorie_personne": "Personne Morale", "statut_professionnel": "Cabinet"}
    canonical = _normalize_statut_professionnel(statut)
    if canonical in {"En Cabinet", "Indépendant", "Salarié"}:
        return {"type_ec": "EC", "categorie_personne": "Personne Physique", "statut_professionnel": canonical}
    return None


def _cellule(row: dict, *entetes: str) -> str:
    """Valeur de la première colonne présente parmi `entetes`, casse et accents ignorés."""
    index = {_strip_accents(str(cle)).lower().strip(): valeur for cle, valeur in row.items()}
    for entete in entetes:
        valeur = index.get(_strip_accents(entete).lower().strip())
        if valeur is not None and _normalize_value(valeur) != "":
            if isinstance(valeur, datetime):
                return valeur.date().isoformat()
            if isinstance(valeur, date):
                return valeur.isoformat()
            return _normalize_value(valeur)
    return ""


def _parse_date_stage(valeur: str | None) -> date | None:
    """Date de début du stage : AAAA-MM-JJ (cellule date Excel) ou JJ/MM/AAAA.

    Lève ValueError si la valeur est illisible : l'import signale la ligne.
    """
    texte = (valeur or "").strip()
    if not texte:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(texte[:10], fmt).date()
        except ValueError:
            continue
    raise ValueError(texte)


def _row_to_import_row(category: str, row: dict) -> ExpertImportRow:
    if category == "stagiaires":
        return ExpertImportRow(
            numero_ordre=_cellule(row, "N° d'ordre", "N° ordre", "Numéro d'ordre"),
            nom_denomination=_cellule(row, "Noms", "Nom", "Nom et post-nom", "Nom du stagiaire"),
            type_ec="EC",
            categorie_personne="Personne Physique",
            statut_professionnel=STATUT_STAGIAIRE,
            sexe=_cellule(row, "Sexe").upper()[:1],
            telephone=_cellule(row, "N° de téléphone", "Téléphone"),
            email=_cellule(row, "E-mail", "Email"),
            province_attache=_cellule(row, "Province d'attache", "Province"),
            active=_situation_to_active(_cellule(row, "Situation")),
            maitre_stage=_cellule(row, "Maître de stage", "Maitre de stage"),
            cabinet_stage=_cellule(row, "Cabinet de stage"),
            date_debut_stage=_cellule(row, "Date de début du stage", "Début du stage", "Date de début"),
        )
    if category == "liste_nationale":
        # Sans statut, type_ec vide : une mise à jour ne touche pas à la catégorie.
        fields = _category_fields_from_statut(_normalize_value(row.get("Statut"))) or {"type_ec": ""}
        return ExpertImportRow(
            numero_ordre=_normalize_value(row.get("N° d'ordre")),
            nom_denomination=_normalize_value(row.get("Nom de l'expert-comptable")),
            sexe=_normalize_value(row.get("Sexe")).upper()[:1],
            ville=_normalize_value(row.get("Ville")),
            email=_normalize_value(row.get("E-mail")),
            telephone=_normalize_value(row.get("N° de téléphone")),
            active=_situation_to_active(row.get("Situation")),
            **fields,
        )

    base = {
        "numero_ordre": _normalize_value(row.get("N° d'ordre")),
        "email": _normalize_value(row.get("E-mail")),
        "telephone": _normalize_value(row.get("N° de téléphone")),
        "province_attache": _normalize_value(row.get("Province d'attache")),
        "active": _situation_to_active(row.get("Situation")),
    }

    if category == "sec":
        return ExpertImportRow(
            **base,
            nom_denomination=_normalize_value(row.get("Dénomination")),
            type_ec="SEC",
            categorie_personne="Personne Morale",
            statut_professionnel="Cabinet",
            raison_sociale=_normalize_value(row.get("Raison sociale")),
            associe_gerant=_normalize_value(row.get("Associé gérant")),
        )
    if category == "en_cabinet":
        return ExpertImportRow(
            **base,
            nom_denomination=_normalize_value(row.get("Noms")),
            type_ec="EC",
            categorie_personne="Personne Physique",
            statut_professionnel="En Cabinet",
            sexe=_normalize_value(row.get("Sexe")).upper(),
            cabinet_attache=_normalize_value(row.get("Cabinet d'attache")),
        )
    if category == "independant":
        return ExpertImportRow(
            **base,
            nom_denomination=_normalize_value(row.get("Noms")),
            type_ec="EC",
            categorie_personne="Personne Physique",
            statut_professionnel="Indépendant",
            sexe=_normalize_value(row.get("Sexe")).upper(),
            nif=_normalize_value(row.get("NIF")),
        )
    # salarie
    return ExpertImportRow(
        **base,
        nom_denomination=_normalize_value(row.get("Noms")),
        type_ec="EC",
        categorie_personne="Personne Physique",
        statut_professionnel="Salarié",
        sexe=_normalize_value(row.get("Sexe")).upper(),
        nom_employeur=_normalize_value(row.get("Nom de l'employeur")),
    )


def _get_category_from_expert(expert: ExpertComptable) -> str | None:
    """Détermine la catégorie à partir des champs de l'expert."""
    if expert.type_ec == "SEC":
        return "sec"
    if expert.statut_professionnel == "En Cabinet":
        return "en_cabinet"
    if expert.statut_professionnel == "Indépendant":
        return "independant"
    if expert.statut_professionnel == "Salarié":
        return "salarie"
    if expert.statut_professionnel == STATUT_STAGIAIRE:
        return CATEGORIE_STAGIAIRE
    return None


def _category_conditions(category: str | None) -> list[Any]:
    if not category:
        return []
    normalized = _strip_accents(category.replace("_", " ").replace("-", " ")).lower().strip()
    if normalized == "sec":
        return [ExpertComptable.type_ec == "SEC"]
    if normalized in {"en cabinet", "cabinet"}:
        variants = _statut_professionnel_variants("En Cabinet")
        return [func.trim(ExpertComptable.statut_professionnel).in_(variants)]
    if normalized == "independant":
        variants = _statut_professionnel_variants("Indépendant")
        return [func.trim(ExpertComptable.statut_professionnel).in_(variants)]
    if normalized == "salarie":
        variants = _statut_professionnel_variants("Salarié")
        return [func.trim(ExpertComptable.statut_professionnel).in_(variants)]
    if normalized == "stagiaire":
        return [_est_stagiaire()]
    return []


def _est_stagiaire() -> Any:
    return func.coalesce(func.trim(ExpertComptable.statut_professionnel), "").in_(
        _statut_professionnel_variants(STATUT_STAGIAIRE)
    )


def _annee_stage_conditions(annee: str | None, aujourd_hui: date | None = None) -> list[Any]:
    """Stagiaires dans leur 1re, 2e, 3e année, au terme du stage, ou sans date de début.

    L'année se compte en années révolues depuis le début : un stage commencé
    il y a 14 mois est en 2e année.
    """
    if not annee:
        return []
    jour = aujourd_hui or date.today()

    def il_y_a(ans: int) -> date:
        try:
            return jour.replace(year=jour.year - ans)
        except ValueError:  # 29 février
            return jour.replace(year=jour.year - ans, day=28)

    debut = ExpertComptable.date_debut_stage
    if annee == "inconnue":
        return [debut.is_(None)]
    if annee == "terme":
        return [debut <= il_y_a(DUREE_STAGE_ANNEES)]
    if annee in {"1", "2", "3"}:
        rang = int(annee)
        return [debut > il_y_a(rang), debut <= il_y_a(rang - 1)]
    return []


def _search_conditions(q: str | None) -> list[Any]:
    """Recherche globale de la page : partagée par la liste, ses compteurs et l'export."""
    if not q or not q.strip():
        return []
    q_value = f"%{q.strip()}%"
    return [
        or_(
            ExpertComptable.numero_ordre.ilike(q_value),
            ExpertComptable.nom_denomination.ilike(q_value),
            ExpertComptable.email.ilike(q_value),
            ExpertComptable.cabinet_attache.ilike(q_value),
            ExpertComptable.province_attache.ilike(q_value),
            ExpertComptable.nif.ilike(q_value),
            ExpertComptable.nom_employeur.ilike(q_value),
            ExpertComptable.raison_sociale.ilike(q_value),
            ExpertComptable.associe_gerant.ilike(q_value),
            ExpertComptable.maitre_stage.ilike(q_value),
            ExpertComptable.cabinet_stage.ilike(q_value),
        )
    ]


# Accents et séparateurs retirés côté base : partagé avec les notes impayées.
_sans_accents_sql = sans_accents_sql
_compact_sql = compact_sql
_mots_recherches = mots_recherches


def _identite_conditions(q: str | None) -> list[Any]:
    """Recherche d'une personne : numéro, nom ou associé gérant, chaque mot dans n'importe quel ordre.

    « Marie Kalala » trouve « KALALA Marie », « Andre » trouve « André »,
    « Ngoy » trouve « N'GOY » et « EC012 » trouve « EC-012 ». L'e-mail et la
    province n'y sont pas : « mai » ramènerait tous les « gmail », et la limite
    de résultats écarterait la personne cherchée.
    """
    mots = _mots_recherches(q)
    if q and q.strip() and not mots:
        return [false()]
    return [
        or_(
            _compact_sql(ExpertComptable.numero_ordre).like(f"%{mot}%"),
            _compact_sql(ExpertComptable.nom_denomination).like(f"%{mot}%"),
            _compact_sql(ExpertComptable.associe_gerant).like(f"%{mot}%"),
        )
        for mot in mots
    ]


def _identite_ordre(q: str | None) -> list[Any]:
    """Le plus proche d'abord : le numéro exact, puis ceux dont le nom commence par le mot."""
    mots = _mots_recherches(q)
    if not mots:
        return []
    numero = _compact_sql(ExpertComptable.numero_ordre)
    nom = _sans_accents_sql(ExpertComptable.nom_denomination)
    rang = case(
        (numero == "".join(mots), 0),
        (numero.like(f"{mots[0]}%"), 1),
        (nom.like(f"{mots[0]}%"), 2),
        (nom.like(f"% {mots[0]}%"), 3),
        else_=4,
    )
    return [rang, ExpertComptable.nom_denomination.asc()]


_CHAMPS_TEXTE_LIBRE = (
    "sexe",
    "province_attache",
    "nif",
    "cabinet_attache",
    "nom_employeur",
    "raison_sociale",
    "associe_gerant",
    "maitre_stage",
    "cabinet_stage",
)


def _clean_saisie(data: dict[str, Any], existing: ExpertComptable | None = None) -> dict[str, Any]:
    """Applique à la saisie manuelle les règles de l'import Excel.

    Une valeur déjà en base et inchangée passe sans contrôle : des contacts
    anciens sont invalides, ils ne doivent pas bloquer la correction d'un autre
    champ de la fiche.
    """
    cleaned = dict(data)
    for key in _CHAMPS_TEXTE_LIBRE:
        if isinstance(cleaned.get(key), str):
            cleaned[key] = cleaned[key].strip() or None

    if "telephone" in cleaned:
        telephone = (cleaned["telephone"] or "").strip()
        if not telephone or (existing is not None and telephone == existing.telephone):
            cleaned["telephone"] = telephone or None
        else:
            cleaned["telephone"] = _normalize_phone(telephone)
            if not cleaned["telephone"]:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Téléphone invalide : saisissez par exemple +243 812 345 678.",
                )

    if "email" in cleaned:
        email = (cleaned["email"] or "").strip()
        if not email or (existing is not None and email == existing.email):
            cleaned["email"] = email or None
        else:
            cleaned["email"] = _normalize_email(email)
            if not _is_valid_email(cleaned["email"]):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Adresse e-mail invalide.",
                )
    return cleaned


def _expert_to_response(expert: ExpertComptable) -> dict[str, Any]:
    """Convertit un modèle Expert en dict pour la réponse."""
    return {
        "id": str(expert.id),
        "numero_ordre": expert.numero_ordre,
        "nom_denomination": expert.nom_denomination,
        "type_ec": expert.type_ec,
        "categorie_personne": expert.categorie_personne,
        "statut_professionnel": expert.statut_professionnel,
        "sexe": expert.sexe,
        "telephone": expert.telephone,
        "email": expert.email,
        "province_attache": expert.province_attache,
        "nif": expert.nif,
        "cabinet_attache": expert.cabinet_attache,
        "nom_employeur": expert.nom_employeur,
        "raison_sociale": expert.raison_sociale,
        "associe_gerant": expert.associe_gerant,
        "maitre_stage": expert.maitre_stage,
        "cabinet_stage": expert.cabinet_stage,
        "date_debut_stage": expert.date_debut_stage,
        "import_id": str(expert.import_id) if expert.import_id else None,
        "active": expert.active,
        "created_at": expert.created_at,
    }


def _parse_order(order: str | None):
    if not order:
        return ExpertComptable.numero_ordre.asc()
    parts = order.split(".")
    field = parts[0]
    direction = parts[1] if len(parts) > 1 else "asc"
    column_map = {
        "numero_ordre": ExpertComptable.numero_ordre,
        "nom_denomination": ExpertComptable.nom_denomination,
        "created_at": ExpertComptable.created_at,
        "statut_professionnel": ExpertComptable.statut_professionnel,
        "date_debut_stage": ExpertComptable.date_debut_stage,
    }
    col = column_map.get(field)
    if col is None:
        return ExpertComptable.numero_ordre.asc()
    return col.desc() if direction.lower() == "desc" else col.asc()


@router.get("", response_model=list[ExpertComptableResponse] | ExpertsListResponse)
async def list_experts(
    numero_ordre: str | None = Query(default=None, description="Recherche exacte par numéro d'ordre"),
    nom: str | None = Query(default=None, description="Recherche partielle par nom"),
    q: str | None = Query(default=None, description="Recherche globale (nom, numéro, email, cabinet)"),
    identite: str | None = Query(default=None, description="Recherche d'une personne : numéro, nom ou associé gérant"),
    type_ec: str | None = Query(default=None, description="Filtrer par type (EC ou SEC)"),
    active: bool | None = Query(default=True, description="Filtrer par statut actif"),
    include_inactive: bool = Query(default=False, description="Inclure les experts inactifs"),
    statut_professionnel: str | None = Query(default=None),
    province_attache: str | None = Query(default=None),
    category: str | None = Query(default=None, description="SEC, En Cabinet, Indépendant, Salarié ou Stagiaire"),
    sans_stagiaires: bool = Query(
        default=False,
        description="Liste des experts de la page : les stagiaires ont la leur. L'encaissement les garde.",
    ),
    annee_stage: str | None = Query(default=None, description="1, 2, 3, terme ou inconnue"),
    order: str | None = Query(default=None, description="Ex: numero_ordre.asc"),
    limit: int = Query(default=50, le=200),
    offset: int = Query(default=0, ge=0),
    include_summary: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Liste des experts comptables avec filtres."""
    query = select(ExpertComptable)
    conditions = []

    if numero_ordre:
        conditions.append(ExpertComptable.numero_ordre == numero_ordre.strip())
    if nom:
        conditions.append(ExpertComptable.nom_denomination.ilike(f"%{nom}%"))
    conditions.extend(_search_conditions(q))
    conditions.extend(_identite_conditions(identite))
    if type_ec:
        conditions.append(ExpertComptable.type_ec == type_ec)
    if statut_professionnel:
        variants = _statut_professionnel_variants(statut_professionnel)
        if variants:
            conditions.append(func.trim(ExpertComptable.statut_professionnel).in_(variants))
    if province_attache:
        conditions.append(func.trim(ExpertComptable.province_attache) == province_attache.strip())
    conditions.extend(_category_conditions(category))
    conditions.extend(_annee_stage_conditions(annee_stage))
    if sans_stagiaires:
        conditions.append(~_est_stagiaire())
    if not include_inactive and active is not None:
        conditions.append(ExpertComptable.active == active)

    if conditions:
        query = query.where(*conditions)

    tri = _identite_ordre(identite) if not order else []
    query = query.order_by(*(tri or [_parse_order(order)])).offset(offset).limit(limit)

    result = await db.execute(query)
    experts = result.scalars().all()

    items = [_expert_to_response(e) for e in experts]

    if not include_summary:
        return items

    base_summary_conditions = []
    if numero_ordre:
        base_summary_conditions.append(ExpertComptable.numero_ordre == numero_ordre.strip())
    if nom:
        base_summary_conditions.append(ExpertComptable.nom_denomination.ilike(f"%{nom}%"))
    base_summary_conditions.extend(_search_conditions(q))
    base_summary_conditions.extend(_identite_conditions(identite))
    if province_attache:
        base_summary_conditions.append(func.trim(ExpertComptable.province_attache) == province_attache.strip())
    # Chaque liste a ses compteurs : ceux des experts ne comptent pas les
    # stagiaires, ceux des stagiaires ne comptent qu'eux.
    if sans_stagiaires:
        base_summary_conditions.append(~_est_stagiaire())
    elif category and _strip_accents(category).lower().strip() == "stagiaire":
        base_summary_conditions.append(_est_stagiaire())

    count_query = select(func.count()).select_from(ExpertComptable)
    if conditions:
        count_query = count_query.where(*conditions)
    total_count = int((await db.execute(count_query)).scalar_one() or 0)

    # Le chiffre d'une catégorie est celui de la liste obtenue en cliquant dessus :
    # il suit donc le filtre d'état, contrairement aux compteurs Actifs / Inactifs.
    state_conditions = [] if include_inactive or active is None else [ExpertComptable.active == active]
    summary_query = select(
        func.count().label("total"),
        func.count().filter(ExpertComptable.active == True).label("active"),  # noqa: E712
        func.count().filter(ExpertComptable.active == False).label("inactive"),  # noqa: E712
        func.count().filter(and_(*_category_conditions("SEC"), *state_conditions)).label("sec"),
        func.count().filter(and_(*_category_conditions("En Cabinet"), *state_conditions)).label("cabinet"),
        func.count().filter(and_(*_category_conditions("Indépendant"), *state_conditions)).label("independant"),
        func.count().filter(and_(*_category_conditions("Salarié"), *state_conditions)).label("salarie"),
        func.count().filter(and_(_est_stagiaire(), *state_conditions)).label("stagiaire"),
        func.count().filter(and_(_est_stagiaire(), *_annee_stage_conditions("1"), *state_conditions)).label("stage_1"),
        func.count().filter(and_(_est_stagiaire(), *_annee_stage_conditions("2"), *state_conditions)).label("stage_2"),
        func.count().filter(and_(_est_stagiaire(), *_annee_stage_conditions("3"), *state_conditions)).label("stage_3"),
        func.count().filter(and_(_est_stagiaire(), *_annee_stage_conditions("terme"), *state_conditions)).label("stage_terme"),
        func.count().filter(and_(_est_stagiaire(), *_annee_stage_conditions("inconnue"), *state_conditions)).label("stage_inconnue"),
    ).select_from(ExpertComptable)
    if base_summary_conditions:
        summary_query = summary_query.where(*base_summary_conditions)
    summary_row = (await db.execute(summary_query)).one()

    summary = {
        "total": int(summary_row.total or 0),
        "active": int(summary_row.active or 0),
        "inactive": int(summary_row.inactive or 0),
        "suspended": 0,
        "sec": int(summary_row.sec or 0),
        "cabinet": int(summary_row.cabinet or 0),
        "independant": int(summary_row.independant or 0),
        "salarie": int(summary_row.salarie or 0),
        "stagiaire": int(summary_row.stagiaire or 0),
        "stage_1": int(summary_row.stage_1 or 0),
        "stage_2": int(summary_row.stage_2 or 0),
        "stage_3": int(summary_row.stage_3 or 0),
        "stage_terme": int(summary_row.stage_terme or 0),
        "stage_inconnue": int(summary_row.stage_inconnue or 0),
    }

    return ExpertsListResponse(items=items, total=total_count, summary=summary)


@router.post("", response_model=ExpertComptableResponse, status_code=status.HTTP_201_CREATED)
async def create_expert(
    payload: ExpertComptableCreate,
    user: User = Depends(require_expert_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Crée un expert comptable."""
    numero_ordre = payload.numero_ordre.strip()
    if not numero_ordre:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="numero_ordre requis")

    res = await db.execute(select(ExpertComptable).where(ExpertComptable.numero_ordre == numero_ordre))
    existing = res.scalar_one_or_none()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="numero_ordre déjà existant")
    # « EC/16.00174 » et « ec 16-00174 » désignent le même membre : pas deux fiches.
    from app.services.notes_debit_import import cle_numero_ordre

    cle = cle_numero_ordre(numero_ordre)
    for autre in (await db.execute(select(ExpertComptable.numero_ordre))).scalars():
        if cle and cle_numero_ordre(autre) == cle:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=f"numero_ordre déjà existant, écrit « {autre} »",
            )

    saisie = _clean_saisie(payload.model_dump())
    expert = ExpertComptable(
        numero_ordre=numero_ordre,
        nom_denomination=payload.nom_denomination.strip(),
        type_ec=payload.type_ec or "EC",
        categorie_personne=payload.categorie_personne,
        statut_professionnel=payload.statut_professionnel,
        sexe=saisie["sexe"],
        telephone=saisie["telephone"],
        email=saisie["email"],
        province_attache=saisie["province_attache"],
        nif=saisie["nif"],
        cabinet_attache=saisie["cabinet_attache"],
        nom_employeur=saisie["nom_employeur"],
        raison_sociale=saisie["raison_sociale"],
        associe_gerant=saisie["associe_gerant"],
        maitre_stage=saisie["maitre_stage"],
        cabinet_stage=saisie["cabinet_stage"],
        date_debut_stage=payload.date_debut_stage,
        active=True,
    )
    db.add(expert)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        logger.exception("Create expert failed: numero_ordre already exists (%s)", numero_ordre)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="numero_ordre déjà existant")
    await db.refresh(expert)

    return _expert_to_response(expert)


@router.get("/provinces", response_model=list[str])
async def list_provinces(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[str]:
    """Provinces présentes au référentiel, toutes pages confondues (filtre de la page)."""
    province = func.trim(ExpertComptable.province_attache)
    result = await db.execute(
        select(province).where(province != "").distinct().order_by(province)
    )
    return [value for value in result.scalars().all() if value]


@router.get("/{expert_id}", response_model=ExpertComptableResponse)
async def get_expert(
    expert_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Récupère un expert comptable par son ID."""
    try:
        uid = uuid.UUID(expert_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(select(ExpertComptable).where(ExpertComptable.id == uid))
    expert = result.scalar_one_or_none()

    if not expert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expert non trouvé")

    return _expert_to_response(expert)


@router.patch("/{expert_id}", response_model=ExpertComptableResponse)
async def update_expert(
    expert_id: str,
    payload: ExpertComptableUpdate,
    user: User = Depends(require_expert_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Met à jour un expert comptable (PATCH partiel)."""
    try:
        uid = uuid.UUID(expert_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(select(ExpertComptable).where(ExpertComptable.id == uid))
    expert = result.scalar_one_or_none()

    if not expert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expert non trouvé")

    # Mise à jour partielle
    update_data = _clean_saisie(payload.model_dump(exclude_unset=True), expert)
    if update_data:
        for key, value in update_data.items():
            setattr(expert, key, value)
        await db.commit()
        await db.refresh(expert)

    return _expert_to_response(expert)


@router.put("/{expert_id}", response_model=ExpertComptableResponse)
async def replace_expert(
    expert_id: str,
    payload: ExpertComptableUpdate,
    user: User = Depends(require_expert_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Met à jour un expert comptable (PUT)."""
    try:
        uid = uuid.UUID(expert_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(select(ExpertComptable).where(ExpertComptable.id == uid))
    expert = result.scalar_one_or_none()

    if not expert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expert non trouvé")

    update_data = _clean_saisie(payload.model_dump(exclude_unset=True), expert)
    if not update_data:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Aucune donnée à mettre à jour")

    for key, value in update_data.items():
        setattr(expert, key, value)
    await db.commit()
    await db.refresh(expert)

    return _expert_to_response(expert)


@router.delete("/{expert_id}")
async def delete_expert(
    expert_id: str,
    user: User = Depends(require_expert_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Archive un expert comptable (suppression logique)."""
    try:
        uid = uuid.UUID(expert_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(select(ExpertComptable).where(ExpertComptable.id == uid))
    expert = result.scalar_one_or_none()

    if not expert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expert non trouvé")

    expert.active = False
    await db.commit()

    return {"message": "Expert archivé avec succès. L'historique est préservé."}


async def _import_experts_payload(
    payload: ExpertImportRequest,
    user: User,
    db: AsyncSession,
) -> ExpertImportResponse:
    if not payload.rows:
        return ExpertImportResponse(
            success=False,
            imported=0,
            message="Aucune ligne à importer",
            dry_run=payload.dry_run,
        )

    # Créer l'enregistrement d'import (optionnel si table absente ou colonne trop courte).
    # En mode dry_run, on ne persiste rien : pas d'historique, pas d'écriture en base.
    import_record: ImportsHistory | None = None
    if not payload.dry_run:
        try:
            safe_filename = (payload.filename or "").strip()[:300]
            safe_file_data = (
                _coerce_json_value(payload.file_data) if payload.file_data is not None else None
            )
            import_record = ImportsHistory(
                filename=safe_filename or "import.xlsx",
                category=str(payload.category)[:50],
                imported_by=user.id,
                rows_imported=0,
                status="success",
                file_data=safe_file_data,
            )
            db.add(import_record)
            await db.flush()
        except (ProgrammingError, DataError) as exc:
            await db.rollback()
            logger.warning(
                "Import history skipped (table missing or data too large): %s",
                exc,
            )
            import_record = None

    # Un seul aller-retour DB pour récupérer tous les experts existants concernés,
    # plutôt qu'une requête par ligne dans la boucle ci-dessous.
    requested_numeros = {
        _normalize_value(row.numero_ordre) for row in payload.rows if _normalize_value(row.numero_ordre)
    }
    existing_by_numero: dict[str, ExpertComptable] = {}
    if requested_numeros:
        existing_result = await db.execute(
            select(ExpertComptable).where(ExpertComptable.numero_ordre.in_(requested_numeros))
        )
        existing_by_numero = {e.numero_ordre: e for e in existing_result.scalars().all()}

    imported_count = 0
    created_count = 0
    updated_count = 0
    skipped_count = 0
    state_flag_count = 0
    national_import = payload.category == "liste_nationale"
    stagiaires_import = payload.category == "stagiaires"
    errors: list[dict] = []
    phone_warnings: list[str] = []
    total_rows = len(payload.rows)
    for idx, row in enumerate(payload.rows):
        row_active = row.active
        row_data = {k: _normalize_value(v) for k, v in row.model_dump(exclude={"active"}).items()}
        # La date ne passe pas telle quelle : une valeur illisible est signalée
        # et laissée vide, sans écarter le reste de la ligne.
        date_stage_brute = row_data.pop("date_debut_stage", "")
        try:
            date_stage = _parse_date_stage(date_stage_brute)
        except ValueError:
            date_stage = None
            errors.append({
                "ligne": idx + 2,
                "champ": "date_debut_stage",
                "message": f"Date de début du stage « {date_stage_brute} » illisible (attendu JJ/MM/AAAA) : laissée vide",
            })
        row_data["statut_professionnel"] = _normalize_statut_professionnel(
            row_data.get("statut_professionnel")
        )
        numero_ordre = row_data.get("numero_ordre", "").strip()
        if not numero_ordre:
            skipped_count += 1
            errors.append({
                "ligne": idx + 2,
                "champ": "numero_ordre",
                "message": "N° d'ordre manquant",
            })
            continue
        normalized_phone = _normalize_phone(row_data.get("telephone", ""))
        if row_data.get("telephone") and not normalized_phone:
            phone_warnings.append(numero_ordre or row_data.get("nom_denomination", "inconnu"))
            errors.append({
                "ligne": idx + 2,
                "champ": "telephone",
                "message": "Téléphone invalide (ignoré)",
            })
            logger.warning("Import experts: invalid phone at line %s (numero_ordre=%s)", idx + 2, numero_ordre)
        row_data["telephone"] = normalized_phone or ""
        email_value = _normalize_email(row_data.get("email", "")) or ""
        if email_value and not _is_valid_email(email_value):
            errors.append({
                "ligne": idx + 2,
                "champ": "email",
                "message": "Format e-mail invalide",
            })
            email_value = ""
            logger.warning("Import experts: invalid email at line %s (numero_ordre=%s)", idx + 2, numero_ordre)
        row_data["email"] = email_value
        ville = row_data.pop("ville", "")
        if ville and not row_data.get("province_attache"):
            province = _province_from_ville(ville)
            if province:
                row_data["province_attache"] = province
            else:
                errors.append({
                    "ligne": idx + 2,
                    "champ": "ville",
                    "message": f"Ville « {ville} » non rattachée à une province (province laissée vide)",
                })
        # Vérifier si l'expert existe déjà (upsert), depuis le lookup en masse
        existing = existing_by_numero.get(numero_ordre)

        # Le fichier des stagiaires ne déclasse jamais un expert inscrit : un
        # numéro déjà porté par un expert y est une erreur de saisie.
        if existing and stagiaires_import and existing.statut_professionnel != STATUT_STAGIAIRE:
            skipped_count += 1
            errors.append({
                "ligne": idx + 2,
                "champ": "numero_ordre",
                "message": "N° d'ordre déjà porté par un expert inscrit : ligne ignorée",
            })
            continue

        if existing:
            # L'import ne change jamais l'état d'un expert existant : un écart
            # avec la situation du fichier est seulement signalé, à trancher à
            # la main (désactivation / réactivation depuis la fiche).
            if row_active is not None and row_active != existing.active:
                state_flag_count += 1
                errors.append({
                    "ligne": idx + 2,
                    "champ": "situation",
                    "message": (
                        "Actif dans l'application, inactif dans le fichier : non désactivé, à vérifier"
                        if existing.active
                        else "Inactif dans l'application, actif dans le fichier : non réactivé, à vérifier"
                    ),
                })
            if payload.conflict_mode == "add_only":
                skipped_count += 1
                errors.append({
                    "ligne": idx + 2,
                    "champ": "numero_ordre",
                    "message": "N° d'ordre déjà existant, ligne ignorée",
                })
                continue
            if not payload.dry_run:
                for key, value in row_data.items():
                    if key == "numero_ordre":
                        continue
                    if value != "":
                        setattr(existing, key, value)
                if date_stage is not None:
                    existing.date_debut_stage = date_stage
                if import_record:
                    existing.import_id = import_record.id
            updated_count += 1
        else:
            # Liste nationale : sans situation lisible, l'expert n'est pas
            # publié au Tableau tant que son état n'est pas vérifié.
            if row_active is None and national_import:
                errors.append({
                    "ligne": idx + 2,
                    "champ": "situation",
                    "message": "Situation vide ou non reconnue : créé inactif",
                })
            if not payload.dry_run:
                new_expert = ExpertComptable(
                    numero_ordre=row_data.get("numero_ordre", ""),
                    nom_denomination=row_data.get("nom_denomination", ""),
                    type_ec=row_data.get("type_ec", "EC") or "EC",
                    categorie_personne=row_data.get("categorie_personne") or None,
                    statut_professionnel=row_data.get("statut_professionnel") or None,
                    sexe=row_data.get("sexe") or None,
                    telephone=row_data.get("telephone") or None,
                    email=row_data.get("email") or None,
                    province_attache=row_data.get("province_attache") or None,
                    nif=row_data.get("nif") or None,
                    cabinet_attache=row_data.get("cabinet_attache") or None,
                    nom_employeur=row_data.get("nom_employeur") or None,
                    raison_sociale=row_data.get("raison_sociale") or None,
                    associe_gerant=row_data.get("associe_gerant") or None,
                    maitre_stage=row_data.get("maitre_stage") or None,
                    cabinet_stage=row_data.get("cabinet_stage") or None,
                    date_debut_stage=date_stage,
                    import_id=import_record.id if import_record else None,
                    active=row_active if row_active is not None else not national_import,
                )
                db.add(new_expert)
            created_count += 1

        imported_count += 1

    # Le statut reflète le résultat réel : succès complet seulement si aucune
    # ligne n'a été ignorée ; sinon partiel (des lignes sont quand même passées)
    # ou en échec complet si rien n'a pu être importé.
    if skipped_count == 0 or (payload.conflict_mode == "add_only" and imported_count > 0):
        final_status = "success"
    elif imported_count > 0:
        final_status = "partial"
    else:
        final_status = "error"
    success = final_status == "success"

    if payload.dry_run:
        await db.rollback()
    else:
        if import_record:
            import_record.rows_imported = imported_count
            import_record.status = final_status
        await db.commit()

    logger.info(
        "Import experts: total=%s created=%s updated=%s skipped=%s errors=%s dry_run=%s status=%s",
        total_rows,
        created_count,
        updated_count,
        skipped_count,
        len(errors),
        payload.dry_run,
        final_status,
    )

    if final_status == "success":
        message = (
            f"{created_count} stagiaire(s) importé(s) avec succès"
            if stagiaires_import
            else f"{created_count} expert(s)-comptable(s) importé(s) avec succès"
        )
    elif final_status == "partial":
        message = f"Import partiel : {imported_count} ligne(s) importée(s), {skipped_count} ignorée(s)"
    else:
        message = f"Import échoué : {skipped_count} ligne(s) ignorée(s), aucune ligne importée"
    if state_flag_count:
        message += (
            f" | {state_flag_count} expert(s) dont la situation diffère de l'application :"
            " état inchangé, à vérifier"
        )
    if phone_warnings:
        sample = ", ".join(phone_warnings[:5])
        suffix = f" | Téléphones invalides ignorés: {len(phone_warnings)}"
        if sample:
            suffix += f" (ex: {sample})"
        message += suffix

    return ExpertImportResponse(
        success=success,
        imported=created_count,
        created=created_count,
        updated=updated_count,
        skipped=skipped_count,
        total_lignes=total_rows,
        errors=errors,
        import_id=str(import_record.id) if import_record else None,
        message=message,
        dry_run=payload.dry_run,
    )


@router.post("/import", response_model=ExpertImportResponse)
async def import_experts(
    request: Request,
    user: User = Depends(require_expert_admin),
    db: AsyncSession = Depends(get_db),
) -> ExpertImportResponse:
    """Import batch d'experts comptables depuis Excel (JSON ou multipart)."""
    content_type = (request.headers.get("content-type") or "").lower()
    try:
        if "multipart/form-data" in content_type:
            form = await request.form()
            upload = form.get("file")
            category = form.get("category")
            filename = form.get("filename")
            if upload is None or category is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="file et category requis")
            file_bytes = await upload.read()
            # Lecture openpyxl : CPU pur, proportionnel à la taille du fichier.
            # Dans la coroutine, un import volumineux figerait la boucle
            # d'événements pour toutes les requêtes en cours.
            rows = await anyio.to_thread.run_sync(_read_excel_rows, file_bytes)
            mapped_rows = [_row_to_import_row(str(category), r) for r in rows]
            payload = ExpertImportRequest(
                category=str(category),
                filename=filename or getattr(upload, "filename", "import.xlsx"),
                rows=mapped_rows,
                file_data=rows,
            )
            return await _import_experts_payload(payload, user, db)

        data = await request.json()
        payload = ExpertImportRequest.model_validate(data)
        return await _import_experts_payload(payload, user, db)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Import experts failed")
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Import failed: {exc}") from exc


@router.post("/category-change", response_model=CategoryChangeResponse)
async def change_category(
    payload: CategoryChangeRequest,
    user: User = Depends(require_expert_admin),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Change la catégorie d'un expert comptable avec historisation."""
    result = await db.execute(select(ExpertComptable).where(ExpertComptable.id == payload.expert_id))
    expert = result.scalar_one_or_none()

    if not expert:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Expert non trouvé")

    # Catégorie actuelle
    old_category = _get_category_from_expert(expert)

    # Vérifier que la nouvelle catégorie est différente
    if old_category == payload.new_category:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La nouvelle catégorie doit être différente de l'actuelle"
        )

    # Inscription d'un stagiaire au Tableau : il peut recevoir son N° d'expert.
    # Les paiements suivent la fiche, pas le numéro : rien n'est perdu.
    nouveau_numero = (payload.nouveau_numero_ordre or "").strip()
    if nouveau_numero and nouveau_numero != expert.numero_ordre:
        if old_category != CATEGORIE_STAGIAIRE:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Seule l'inscription d'un stagiaire au Tableau change le N° d'ordre.",
            )
        pris = (await db.execute(
            select(ExpertComptable.id).where(ExpertComptable.numero_ordre == nouveau_numero)
        )).scalar_one_or_none()
        if pris:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Le N° d'ordre {nouveau_numero} est déjà attribué.",
            )
    else:
        nouveau_numero = ""

    # Sauvegarder les anciennes données
    old_data = {
        "numero_ordre": expert.numero_ordre,
        "type_ec": expert.type_ec,
        "statut_professionnel": expert.statut_professionnel,
        "nif": expert.nif,
        "cabinet_attache": expert.cabinet_attache,
        "province_attache": expert.province_attache,
        "nom_employeur": expert.nom_employeur,
        "raison_sociale": expert.raison_sociale,
        "associe_gerant": expert.associe_gerant,
    }

    # Préparer les nouvelles données selon la catégorie
    new_data: dict[str, Any] = {
        "nif": None,
        "cabinet_attache": None,
        "nom_employeur": None,
        "raison_sociale": None,
        "associe_gerant": None,
    }

    if payload.new_category == "sec":
        new_data["type_ec"] = "SEC"
        new_data["categorie_personne"] = "Personne Morale"
        new_data["statut_professionnel"] = None
        new_data["raison_sociale"] = payload.raison_sociale
        new_data["associe_gerant"] = payload.associe_gerant
    elif payload.new_category == "en_cabinet":
        new_data["type_ec"] = "EC"
        new_data["categorie_personne"] = "Personne Physique"
        new_data["statut_professionnel"] = "En Cabinet"
        new_data["cabinet_attache"] = payload.cabinet_attache
    elif payload.new_category == "independant":
        new_data["type_ec"] = "EC"
        new_data["categorie_personne"] = "Personne Physique"
        new_data["statut_professionnel"] = "Indépendant"
        new_data["nif"] = payload.nif
    elif payload.new_category == "salarie":
        new_data["type_ec"] = "EC"
        new_data["categorie_personne"] = "Personne Physique"
        new_data["statut_professionnel"] = "Salarié"
        new_data["nom_employeur"] = payload.nom_employeur

    if nouveau_numero:
        new_data["numero_ordre"] = nouveau_numero

    # Appliquer les changements à l'expert
    for key, value in new_data.items():
        setattr(expert, key, value)

    # Créer l'historique
    history = CategoryChangesHistory(
        expert_id=expert.id,
        numero_ordre=expert.numero_ordre,
        old_category=old_category,
        new_category=payload.new_category,
        changed_by=user.id,
        reason=payload.reason,
        old_data=old_data,
        new_data=new_data,
    )
    db.add(history)

    await db.commit()
    await db.refresh(history)

    return {
        "id": str(history.id),
        "expert_id": str(history.expert_id),
        "numero_ordre": history.numero_ordre,
        "old_category": history.old_category,
        "new_category": history.new_category,
        "changed_by": str(history.changed_by) if history.changed_by else None,
        "reason": history.reason,
        "old_data": history.old_data,
        "new_data": history.new_data,
        "created_at": history.created_at,
    }


@router.get("/category-changes/{expert_id}", response_model=list[CategoryChangeResponse])
async def get_category_changes(
    expert_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[dict]:
    """Historique des changements de catégorie pour un expert."""
    try:
        uid = uuid.UUID(expert_id)
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid UUID")

    result = await db.execute(
        select(CategoryChangesHistory)
        .where(CategoryChangesHistory.expert_id == uid)
        .order_by(CategoryChangesHistory.created_at.desc())
    )
    changes = result.scalars().all()

    return [
        {
            "id": str(c.id),
            "expert_id": str(c.expert_id),
            "numero_ordre": c.numero_ordre,
            "old_category": c.old_category,
            "new_category": c.new_category,
            "changed_by": str(c.changed_by) if c.changed_by else None,
            "reason": c.reason,
            "old_data": c.old_data,
            "new_data": c.new_data,
            "created_at": c.created_at,
        }
        for c in changes
    ]
from app.models.imports_history import ImportsHistory
