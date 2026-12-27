"""Règles de prêt : lecture, choix de la plus précise, évaluation d'une demande.

`evaluer_pret` est pure : elle ne lit ni la base ni l'horloge. L'aperçu et la
validation l'appellent tous deux, avec les mêmes données.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User

from ..audit import journaliser
from ..models import BiblioReglePret
from .calendrier import jour_local


@dataclass(frozen=True)
class Regle:
    profil: str | None
    type_ouvrage: str | None
    max_prets: int
    duree_jours: int
    max_prolongations: int
    max_reservations: int


REGLES_DEFAUT = (
    Regle("EXPERT", None, 3, 14, 1, 2),
    Regle("STAGIAIRE", None, 2, 14, 1, 2),
    Regle("IMPETRANT", None, 1, 7, 0, 1),
)
#: Aucune règle ne couvre le cas : la plus prudente.
REGLE_DE_REPLI = Regle(None, None, 1, 7, 0, 1)


def regle_applicable(regles: Iterable[Regle], profil: str, type_ouvrage: str) -> Regle:
    """Profil + type, puis profil seul, puis type seul, puis règle générale."""
    par_cle = {(r.profil, r.type_ouvrage): r for r in regles}
    for cle in ((profil, type_ouvrage), (profil, None), (None, type_ouvrage), (None, None)):
        if cle in par_cle:
            return par_cle[cle]
    return REGLE_DE_REPLI


# --- Évaluation d'une demande de prêt -----------------------------------------

DEFINITIF = "DEFINITIF"
A_RETROUVER = "A_RETROUVER"
DEROGEABLE = "DEROGEABLE"
AVERTISSEMENT = "AVERTISSEMENT"


@dataclass(frozen=True)
class Situation:
    code: str
    effet: str
    message: str
    exemplaire_id: int | None = None
    #: Prêt en cours du même lecteur : l'écran propose de le prolonger.
    pret_id: int | None = None

    @property
    def bloque(self) -> bool:
        return self.effet != AVERTISSEMENT


@dataclass(frozen=True)
class EtatLecteur:
    profil: str
    suspendu_jusqu_au: datetime | None = None
    nb_retards: int = 0
    a_un_contact: bool = True
    #: Type d'ouvrage de chaque prêt encore ouvert.
    types_en_cours: tuple[str, ...] = ()


@dataclass(frozen=True)
class EtatExemplaire:
    id: int
    code: str
    titre: str
    type_ouvrage: str = "STANDARD"
    format: str = "PAPIER"
    statut: str = "EN_SERVICE"
    pret_autorise: bool = True
    pret_ouvert_id: int | None = None
    prete_au_meme_lecteur: bool = False
    reserve_a_un_autre: bool = False
    deja_emprunte: bool = False


def evaluer_pret(
    lecteur: EtatLecteur, exemplaires: Sequence[EtatExemplaire], regles: Iterable[Regle], instant: datetime
) -> list[Situation]:
    """Blocages et avertissements d'une demande, dans l'ordre où les dire."""
    regles = tuple(regles)
    trouvees: list[Situation] = []

    if lecteur.suspendu_jusqu_au is not None and lecteur.suspendu_jusqu_au > instant:
        trouvees.append(Situation(
            "LECTEUR_SUSPENDU", DEROGEABLE, f"Lecteur suspendu jusqu'au {jour_local(lecteur.suspendu_jusqu_au):%d/%m/%Y}.",
        ))
    if lecteur.nb_retards:
        trouvees.append(Situation(
            "LECTEUR_EN_RETARD", DEROGEABLE,
            "Un livre n'a pas été rendu à temps." if lecteur.nb_retards == 1
            else f"{lecteur.nb_retards} livres n'ont pas été rendus à temps.",
        ))
    if not lecteur.a_un_contact:
        trouvees.append(Situation(
            "FICHE_INCOMPLETE", AVERTISSEMENT, "Ni e-mail ni téléphone : complétez la fiche du lecteur.",
        ))

    # Le quota se compte par règle : une règle propre aux revues ne consomme pas celle des livres.
    pris: dict[Regle, int] = {}
    for type_ouvrage in lecteur.types_en_cours:
        regle = regle_applicable(regles, lecteur.profil, type_ouvrage)
        pris[regle] = pris.get(regle, 0) + 1

    for e in exemplaires:
        propre = f"{e.code} « {e.titre} »"

        def ajouter(code: str, effet: str, message: str, pret_id: int | None = None) -> None:
            trouvees.append(Situation(code, effet, message, e.id, pret_id))

        if e.statut == "RETIRE":
            ajouter("EXEMPLAIRE_RETIRE", DEFINITIF, f"{propre} est retiré du fonds.")
            continue
        if e.format == "ELECTRONIQUE":
            ajouter("EXEMPLAIRE_ELECTRONIQUE", DEFINITIF, f"{propre} est un livre électronique : il se lit sur place.")
            continue
        if e.pret_ouvert_id is not None:
            if e.prete_au_meme_lecteur:
                ajouter(
                    "EXEMPLAIRE_DEJA_PRETE", DEFINITIF, f"{propre} est déjà prêté à ce lecteur : prolongez le prêt.",
                    e.pret_ouvert_id,
                )
            else:
                ajouter("EXEMPLAIRE_DEJA_PRETE", DEFINITIF, f"{propre} est déjà prêté : enregistrez d'abord son retour.")
            continue
        if e.statut == "PERDU":
            ajouter("EXEMPLAIRE_PERDU", A_RETROUVER, f"{propre} est déclaré perdu : marquez-le comme retrouvé.")
            continue
        if e.statut == "EN_REPARATION":
            ajouter("EXEMPLAIRE_EN_REPARATION", DEROGEABLE, f"{propre} est en réparation.")
        if e.type_ouvrage == "REFERENCE" or not e.pret_autorise:
            ajouter("CONSULTATION_SUR_PLACE", DEROGEABLE, f"{propre} se consulte sur place.")
        if e.reserve_a_un_autre:
            ajouter("RESERVE_AUTRE_LECTEUR", DEROGEABLE, f"{propre} est mis de côté pour un autre lecteur.")
        if e.deja_emprunte:
            ajouter("DEJA_EMPRUNTE", AVERTISSEMENT, f"Ce lecteur a déjà emprunté « {e.titre} ».")
        regle = regle_applicable(regles, lecteur.profil, e.type_ouvrage)
        pris[regle] = pris.get(regle, 0) + 1
        if pris[regle] > regle.max_prets:
            ajouter(
                "QUOTA_ATTEINT", DEROGEABLE,
                f"{propre} dépasse la limite de {regle.max_prets} prêt{'s' if regle.max_prets > 1 else ''} pour ce lecteur.",
            )
    return trouvees


# --- Lecture et réglage -------------------------------------------------------


async def lire_regles(db: AsyncSession, organisation_id: int) -> list[Regle]:
    """Les règles de l'organisation ; celles par défaut sont créées au premier usage."""
    requete = select(BiblioReglePret).where(BiblioReglePret.organisation_id == organisation_id)
    lignes = list(await db.scalars(requete))
    if not lignes:
        await db.execute(
            pg_insert(BiblioReglePret)
            .values([{"organisation_id": organisation_id, **asdict(r)} for r in REGLES_DEFAUT])
            .on_conflict_do_nothing()
        )
        await db.commit()
        lignes = list(await db.scalars(requete))
    regles = [
        Regle(r.profil, r.type_ouvrage, r.max_prets, r.duree_jours, r.max_prolongations, r.max_reservations)
        for r in lignes
    ]
    # Profils d'abord, règle générale à la fin.
    return sorted(regles, key=lambda r: (r.profil is None, r.profil or "", r.type_ouvrage or ""))


async def remplacer_regles(db: AsyncSession, organisation_id: int, user: User, regles: list[dict]) -> list[Regle]:
    await db.execute(delete(BiblioReglePret).where(BiblioReglePret.organisation_id == organisation_id))
    db.add_all([BiblioReglePret(organisation_id=organisation_id, **r) for r in regles])
    await db.flush()
    await journaliser(
        db, organisation_id=organisation_id, user_id=user.id, action="regles.modifier", target_type="regles",
        details={"regles": regles},
    )
    await db.commit()
    return await lire_regles(db, organisation_id)
