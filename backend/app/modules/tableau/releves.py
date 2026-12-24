"""Relevé de situation au Tableau, envoyé au membre par e-mail et WhatsApp.

Le relevé dit au membre ce que dit la Base du Tableau, ni plus ni moins :

* **les critères sont ceux de sa catégorie**, selon les réglages
  (`verdict.criteres_requis`) — un EC Cabinet n'a pas de ligne Assurance ;
* **la conclusion est celle de la colonne Conclusion** ;
* la cotisation se lit « soldée » ou « non soldée », sans montant ;
* la formation donne les heures validées (NHV) face au minimum de la catégorie ;
* un membre qui n'est pas en règle lit, sous la conclusion, **pourquoi** : un
  motif par critère non satisfait, chiffré quand c'est possible (heures manquantes).

Rien ne part pour un dossier « À délibérer » (la commission n'a pas tranché),
non analysé, ou d'un membre sorti du Tableau.

La civilité suit le sexe renseigné ; sans sexe, « Madame, Monsieur ». Un membre
du Bureau est appelé par sa fonction (« Madame la Trésorière »), seulement si
son N° d'ordre ou son e-mail le relie sans ambiguïté à sa fiche du Bureau. Une
société est saluée à l'attention de son associé gérant.

Le membre qui conteste ne répond pas au message : il déclare sur son espace
membre. Le relevé est signé par la Commission Tableau du conseil.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, inspect as sa_inspect, select
from sqlalchemy.orm import defer
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.commission_member import CommissionMember
from app.models.notification_log import STATUS_SENT, NotificationLog
from app.models.organisation import Organisation
from app.models.print_settings import PrintSettings
from app.models.user import User
from app.services.email_config import SMTPConfig, resolve_smtp_config
from app.services.mailer import (
    _releve_situation_html,
    normalize_email_list,
    send_in_thread,
    send_releve_situation_email,
)
from app.services.notifications import (
    TABLEAU_SITUATION,
    Recipient,
    WhatsAppSettings,
    load_bureau_members,
    load_whatsapp_settings,
    normalize_phone,
    notify_whatsapp,
)
from app.services.system_settings_service import get_system_settings
from app.utils.hierarchie_fonctions import RANG_ASSISTANT, rang_fonction

from . import verdict as verdict_engine
from .audit import record_tableau_audit
from .bilan_forco import CLE_MODE, MODE_HISTORIQUE, MODE_RETENUES, nombre as heures_lues
from .models import TableauDossier, TableauImport, TableauReleve, TableauReleveLot
from .service import _norm_numero_ordre, get_base_tableau, reglages_conseil
from .sorties import est_morale

logger = logging.getLogger("onec_cpk_api.tableau.releves")

ESPACE_MEMBRE_URL = "https://membres.onecrdc.com"
MARQUE = "ONEC-RDC"
ENTITY_TYPE = "tableau_releve"
CANAUX = ("email", "whatsapp")

CONCLUSIONS_ENVOYABLES = {
    verdict_engine.INSCRIT: "EN RÈGLE",
    verdict_engine.NON_INSCRIT: "NON EN RÈGLE",
}


# ── Civilité ────────────────────────────────────────────────────────────────

# Fonctions du Bureau qui donnent un titre d'appel. « Membre », « Assistant(e) »,
# « Autre » n'en donnent pas : « Monsieur le Membre » ne se dit pas.
_FONCTIONS_APPEL = ("président", "rapporteur", "trésorier", "secrétaire")

_FEMININS = {
    "président": "présidente",
    "vice-président": "vice-présidente",
    "trésorier": "trésorière",
    "rapporteur": "rapporteure",
    "adjoint": "adjointe",
    "exécutif": "exécutive",
    "général": "générale",
}


def _sexe(valeur: str | None) -> str | None:
    v = (valeur or "").strip().upper()
    if v in {"M", "H", "MASCULIN", "HOMME"}:
        return "M"
    if v in {"F", "FEMININ", "FÉMININ", "FEMME"}:
        return "F"
    return None


def fonction_accordee(libelle: str | None, sexe: str | None) -> str | None:
    """« Trésorier(e) adjoint » → « Trésorière adjointe » pour une femme.

    None si la fonction ne donne pas de titre d'appel, ou si le sexe n'est pas
    connu : on n'accorde pas au hasard.
    """
    libelle = (libelle or "").strip()
    sexe = _sexe(sexe)
    if not libelle or sexe is None or not any(f in libelle.casefold() for f in _FONCTIONS_APPEL):
        return None
    masculin = re.sub(r"\((?:e|ve|euse|rice)\)", "", libelle, flags=re.IGNORECASE)
    masculin = re.sub(r"\s+", " ", masculin).strip()
    if sexe == "M":
        return masculin

    def feminiser(match: re.Match[str]) -> str:
        mot = match.group(0)
        feminin = _FEMININS.get(mot.casefold())
        if feminin is None:
            return mot
        return feminin[0].upper() + feminin[1:] if mot[0].isupper() else feminin

    return re.sub(r"[\wÀ-ÿ-]+", feminiser, masculin)


def libelle_organisation(organisation: str | None) -> str:
    """« ONEC-RDC – Conseil Provincial de Kinshasa » : l'Ordre, puis le conseil qui écrit."""
    org = (organisation or "").strip()
    if not org or org.upper().startswith(MARQUE):
        return org or MARQUE
    return f"{MARQUE} – {org}"


def appel_confraternel(sexe: str | None, categorie: str | None) -> str:
    """« Cher Expert-Comptable, » / « Chère Experte-Comptable, » selon le sexe."""
    stagiaire = " stagiaire" if (categorie or "").casefold() == "stagiaire" else ""
    if sexe == "M":
        return f"Cher Expert-Comptable{stagiaire},"
    if sexe == "F":
        return f"Chère Experte-Comptable{stagiaire},"
    return f"Cher(e) Expert(e)-Comptable{stagiaire},"


def _appel_fonction(fonction: str, sexe: str) -> str:
    """« Madame la Trésorière », « Monsieur le Président »."""
    return f"Madame la {fonction}" if sexe == "F" else f"Monsieur le {fonction}"


# ── Le relevé ───────────────────────────────────────────────────────────────


@dataclass
class Releve:
    numero_ordre: str
    nom: str
    categorie: str | None
    conclusion: str | None
    raison: str | None = None
    sujet: str = ""
    corps: str = ""
    emails: list[str] = field(default_factory=list)
    telephone: str | None = None
    # Fonction tenue au Conseil (« Trésorière »), accordée au sexe du membre.
    fonction_conseil: str | None = None
    # Sa qualité telle que l'en-tête la donne : « Trésorière du Conseil Provincial »,
    # « Membre du Conseil Provincial ».
    qualite_conseil: str | None = None
    empreinte: str = ""
    # Pourquoi le relevé ne part pas : sorti, a_deliberer, sans_conclusion,
    # sans_numero, sans_contact. None quand il est envoyable.
    blocage: str | None = None
    # Les morceaux du message, que chaque canal met en forme à sa façon.
    reference: str = ""
    entete: list[str] = field(default_factory=list)
    appel: str = ""
    annonce: str = ""
    criteres: list[tuple[str, str]] = field(default_factory=list)
    # Pour chaque critère : True conforme, False à régulariser, None inconnu.
    conformites: list[bool | None] = field(default_factory=list)
    conclusion_libelle: str = ""
    # Sous la conclusion, pourquoi le membre n'est pas en règle : un motif par critère.
    # Pour une mise en règle par la commission : sa décision, et ce qui reste à remplir.
    motifs: list[str] = field(default_factory=list)
    # Titre du bloc des motifs, quand ce n'est pas « Motif(s) ».
    titre_motifs: str = ""
    # Heures validées année par année (bilan Forco), sous la ligne Formation.
    formation_detail: dict[str, Any] | None = None
    # Pour qui envoie, jamais dans le message : une incohérence des données importées.
    avertissements: list[str] = field(default_factory=list)
    en_regle: bool = False
    consigne: str = ""
    politesse: str = ""
    organisation: str = ""

    @property
    def envoyable(self) -> bool:
        return self.blocage is None


def _heures(valeur: float) -> str:
    return f"{int(valeur)}" if float(valeur).is_integer() else f"{valeur:g}".replace(".", ",")


def _date_fr(valeur: Any) -> str:
    if isinstance(valeur, datetime):
        valeur = valeur.date()
    if isinstance(valeur, date):
        return valeur.strftime("%d/%m/%Y")
    return date.today().strftime("%d/%m/%Y")


def _periode_formation(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None,
) -> str:
    """La période sur laquelle les heures sont validées : « sur les 3 dernières années ».

    Les anciens (dernière ligne des paliers) relèvent du règlement FORCO : les
    3 dernières années, quelles que soient les colonnes cochées. Les plus jeunes :
    autant d'années que de colonnes jugées par leur palier.
    """
    palier = reglages.palier_formation(membre.get("numero_ordre"), exercice_annee)
    if not palier or not palier["colonnes"]:
        return ""
    if palier is reglages.formation_paliers[-1]:
        annees = verdict_engine.PERIODE_FORMATION_ANCIENS_ANS
    else:
        annees = len(palier["colonnes"])
    periode = " sur la dernière année" if annees == 1 else f" sur les {annees} dernières années"
    retour = reglages.annee_retour(membre.get("numero_ordre"), exercice_annee)
    return f"{periode} (de retour au Tableau en {retour})" if retour is not None else periode


LIBELLE_FORMATION = "Formation (NHV)"


def _qualite_total(detail: dict[str, Any] | None) -> str:
    """Ce que totalise le chiffre jugé : Σ du mode 2 compte des heures retenues ;
    une seule année jugée, ce sont les heures que juge son minimum."""
    return verdict_engine.LIBELLES_HEURES[detail["total_sur"] if detail else verdict_engine.SUR_VALIDEES]


def _qualite_annee(detail: dict[str, Any]) -> str:
    """Les heures sur lesquelles se vérifie le minimum de chaque année."""
    return verdict_engine.LIBELLES_HEURES[detail["minimum_sur"]]


def _note_retenues(par_an: float | None, total_min: float | None, minimum_sur: str, total_sur: str) -> str | None:
    """Sur quelles heures se vérifie chaque minimum ; seulement ceux qui sont réglés.

    Dite quand une année compte moins d'heures retenues que validées, ou quand le
    minimum annuel se vérifie sur d'autres heures que les validées."""
    annuel, total = verdict_engine.LIBELLES_HEURES[minimum_sur], verdict_engine.LIBELLES_HEURES[total_sur]
    if par_an and total_min:
        if annuel == total:
            return f"Le minimum de chaque année et le total exigé se vérifient sur les heures {annuel}."
        return (
            f"Le minimum de chaque année se vérifie sur les heures {annuel} ; "
            f"le total exigé, sur les heures {total}."
        )
    if par_an:
        return f"Le minimum de chaque année se vérifie sur les heures {annuel}."
    return f"Le total exigé se vérifie sur les heures {total}." if total_min else None


def _note_deliberees(annees: list[dict[str, Any]]) -> str | None:
    """Les années où plus d'heures sont retenues que déclarées : c'est la commission
    qui les a accordées, le message le dit avec les deux chiffres. Information seule,
    sans effet sur la conclusion. Une année sans heures déclarées au fichier (« — »)
    ne se compare pas ; 0 heure déclarée, si."""
    accordees = [
        f"en {a['annee']}, {_heures(a['retenues'])} h retenues pour {_heures(a['declarees'])} h déclarées"
        for a in annees
        if a["declarees"] is not None and a["retenues"] is not None and a["declarees"] < a["retenues"]
    ]
    if not accordees:
        return None
    return f"Heures retenues par délibération de la Commission Tableau : {' ; '.join(accordees)}."


def detail_formation(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None,
) -> dict[str, Any] | None:
    """Les heures validées de chaque année jugée pour l'ancienneté du membre, et leur somme.

    Chaque colonne du bilan Forco est une année : Hv3 celle de l'exercice, Hv2 la
    précédente, Hv1 celle d'avant. Le total est toujours Σ tel qu'importé (le NHV) ;
    `ecart` signale qu'il ne vaut pas la somme des trois colonnes. None sans bilan
    ou quand la formation n'est pas jugée.
    """
    bilan = membre.get("heures_bilan")
    if not isinstance(bilan, dict) or membre.get("formation_etat") == "non_requis":
        return None
    palier = reglages.palier_formation(membre.get("numero_ordre"), exercice_annee)
    if not palier or not palier["colonnes"]:
        return None
    colonnes = verdict_engine.COLONNES_BILAN_FORCO
    # Un minimum vide ou nul n'exige rien : il ne s'affiche pas.
    par_an = palier.get("par_an_min") or None
    # Mode 2 : Σ totalise les heures retenues, c'est à elles qu'il se compare.
    mode = MODE_RETENUES if bilan.get(CLE_MODE) == MODE_RETENUES else MODE_HISTORIQUE

    def autres_heures(colonne: str) -> dict[str, float | None]:
        """Déclarées et retenues de la même année ; None : le fichier ne les donne pas."""
        return {
            "declarees": heures_lues(bilan.get(f"Hd{colonne[-1]}")),
            "retenues": heures_lues(bilan.get(f"Hr{colonne[-1]}")) if mode == MODE_RETENUES else None,
        }

    # Les heures que choisit la ligne pour le minimum annuel, à défaut les validées.
    minimum_sur = verdict_engine.heures_du_minimum(palier, bilan)
    annees = []
    for colonne, jugees in zip(palier["colonnes"], verdict_engine.heures_jugees_par_an(palier, bilan)):
        heures = verdict_engine._heures_colonne(bilan.get(colonne))
        recul = len(colonnes) - 1 - colonnes.index(colonne)
        annees.append({
            "annee": str(exercice_annee - recul) if exercice_annee else colonne,
            "heures": heures,
            "jugees": jugees,
            "minimum": float(par_an) if par_an is not None else None,
            "conforme": jugees >= par_an if par_an is not None else None,
            **autres_heures(colonne),
        })
    sommees = ("Hr1", "Hr2", "Hr3") if mode == MODE_RETENUES else colonnes
    somme = sum(verdict_engine._heures_colonne(bilan.get(colonne)) for colonne in sommees)
    # Les années du bilan que le palier ne juge pas (nouveau membre, retour) : leurs
    # heures existent mais ne comptent pas, ce que le membre doit pouvoir lire.
    ecartees = []
    for colonne in colonnes:
        if colonne in palier["colonnes"]:
            continue
        heures = verdict_engine._heures_colonne(bilan.get(colonne))
        recul = len(colonnes) - 1 - colonnes.index(colonne)
        if heures > 0:
            ecartees.append({"annee": str(exercice_annee - recul) if exercice_annee else colonne, "heures": heures, **autres_heures(colonne)})
    retour = reglages.annee_retour(membre.get("numero_ordre"), exercice_annee)
    inscription = verdict_engine.annee_ordre(membre.get("numero_ordre"))
    origine = f"de retour en {retour}" if retour is not None else (f"inscrit en {inscription}" if inscription else None)
    nhv = membre.get("nhv")
    # Le total jugé, comme la règle : Σ dès que le palier juge plusieurs années ;
    # une seule année, ses heures à elle, et non le Σ des trois.
    total = verdict_engine._heures_formation({**membre, "heures_forco": nhv}, palier)
    total_min = reglages.total_palier(palier, membre.get("categorie")) or None
    plusieurs = len(annees) > 1
    if plusieurs:
        total_sur = "retenues" if mode == MODE_RETENUES else verdict_engine.SUR_VALIDEES
    else:
        total_sur = minimum_sur
    declarees = [a["declarees"] for a in annees if a["declarees"] is not None]
    reduites = any(a["retenues"] is not None and a["retenues"] < a["heures"] for a in annees)
    return {
        "annees": annees,
        "total": total,
        "total_declarees": sum(declarees) if declarees else None,
        # De quelles heures parlent le minimum annuel et le total jugé.
        "minimum_sur": minimum_sur,
        "total_sur": total_sur,
        "total_validees": total if total_sur == verdict_engine.SUR_VALIDEES else sum(a["heures"] for a in annees),
        "total_retenues": None if mode != MODE_RETENUES else (total if plusieurs else annees[0]["retenues"]),
        # Des heures validées ne sont pas toutes retenues : dire laquelle des deux compte, et où.
        "note_retenues": (
            _note_retenues(par_an, total_min, minimum_sur, total_sur)
            if (plusieurs and reduites) or minimum_sur != verdict_engine.SUR_VALIDEES else None
        ),
        "note_deliberees": _note_deliberees(annees),
        "total_min": total_min,
        "total_conforme": total >= total_min if total is not None and total_min is not None else None,
        "somme_colonnes": somme,
        "mode": mode,
        "ecart": len(palier["colonnes"]) > 1 and total is not None and abs(total - somme) > 1e-6,
        "ecartees": ecartees,
        "origine": origine,
        "note": _note_annees_ecartees(annees, ecartees, retour, inscription),
    }


def _enumerer(elements: list[str]) -> str:
    return elements[0] if len(elements) == 1 else f"{', '.join(elements[:-1])} et {elements[-1]}"


def _note_annees_ecartees(
    annees: list[dict[str, Any]], ecartees: list[dict[str, Any]], retour: int | None, inscription: int | None,
) -> str | None:
    """« Votre inscription au Tableau date de 2025 : seules les heures de 2026 comptent
    pour vous. Les 95 h validées en 2024 et 2025 ne sont pas retenues. » None quand
    aucune heure n'est écartée : rien à expliquer."""
    if not ecartees or not annees:
        return None
    depart = f"Votre retour au Tableau date de {retour}" if retour is not None else (
        f"Votre inscription au Tableau date de {inscription}" if inscription else "Selon votre ancienneté au Tableau"
    )
    retenues = [a["annee"] for a in annees]
    portee = f"les heures de {retenues[0]}" if len(retenues) == 1 else f"les heures de {_enumerer(retenues)}"
    total = sum(e["heures"] for e in ecartees)
    return (
        f"{depart} : seules {portee} comptent pour vous. "
        f"Les {_heures(total)} h validées en {_enumerer([e['annee'] for e in ecartees])} ne sont pas retenues."
    )


def lignes_detail_formation(detail: dict[str, Any]) -> list[str]:
    """Le détail des heures en texte, une année par ligne :

    « 2026 : 47 h déclarées · 83 h validées · 83 h retenues »
    « 2025 : aucune heure déclarée (minimum de 20 h non atteint) »

    Les retenues n'existent que dans un bilan du mode 2. Un bilan sans heures
    déclarées ni retenues tient sur une seule ligne : « 2024 : 30 h · 2025 : 20 h ».
    """
    annees = detail["annees"]
    if all(a["declarees"] is None and a["retenues"] is None for a in annees):
        def courte(a: dict[str, Any]) -> str:
            texte = f"{a['annee']} : {_heures(a['heures'])} h"
            if a["conforme"] is False and a["minimum"] is not None:
                texte += f" (moins de {_heures(a['minimum'])} h)"
            return texte
        return [" · ".join(courte(a) for a in annees)]

    def ligne(a: dict[str, Any]) -> str:
        if a["declarees"] == 0 and a["heures"] == 0 and not a["retenues"]:
            texte = "aucune heure déclarée"
        else:
            parts = [(a["declarees"], "déclarées"), (a["heures"], "validées"), (a["retenues"], "retenues")]
            texte = " · ".join(f"{_heures(valeur)} h {nom}" for valeur, nom in parts if valeur is not None)
        if a["conforme"] is False and a["minimum"] is not None:
            texte += f" (minimum de {_heures(a['minimum'])} h non atteint)"
        return f"{a['annee']} : {texte}"
    return [ligne(a) for a in annees]


def _notes_formation(detail: dict[str, Any]) -> list[str]:
    return [note for note in (detail.get("note_deliberees"), detail.get("note_retenues"), detail.get("note")) if note]


def _plancher_annuel(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None,
) -> str:
    """« (dont au moins 20 h chaque année) » quand le palier juge plusieurs années
    avec un minimum annuel ; sinon rien."""
    palier = reglages.palier_formation(membre.get("numero_ordre"), exercice_annee)
    par_an = palier.get("par_an_min") if palier else None
    if par_an and len(palier["colonnes"]) > 1:
        return f" (dont au moins {_heures(float(par_an))} h chaque année)"
    return ""


def _exigence_formation(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None,
) -> str:
    """« 120 h, dont au moins 20 h chaque année » : les seuls chiffres saisis dans
    « Ce qui est exigé » pour l'ancienneté du membre, jamais un total déduit.

    Total sans minimum annuel : « 40 h » ; l'inverse : « 20 h chaque année » ;
    aucun chiffre : rien. Une seule année jugée : le plus exigeant des deux."""
    palier = reglages.palier_formation(membre.get("numero_ordre"), exercice_annee)
    if not palier or not palier["colonnes"]:
        return f"{_heures(reglages.heures_min(membre.get('categorie')))} h"
    total = float(reglages.total_palier(palier, membre.get("categorie")) or 0)
    par_an = float(palier.get("par_an_min") or 0)
    if len(palier["colonnes"]) == 1:
        total, par_an = max(total, par_an), 0.0
    if total and par_an:
        return f"{_heures(total)} h, dont au moins {_heures(par_an)} h chaque année"
    if par_an:
        return f"{_heures(par_an)} h chaque année"
    return f"{_heures(total)} h" if total else ""


def criteres_releve(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None = None,
) -> list[tuple[str, str, bool | None]]:
    """Un critère de la catégorie par ligne, dans l'ordre des colonnes du Tableau :
    libellé, valeur lue par le membre, et conformité (None quand on ne sait pas).

    Une donnée inconnue s'affiche « - » : le relevé ne parle pas de donnée manquante."""
    categorie = membre.get("categorie")
    lignes: list[tuple[str, str, bool | None]] = []
    for critere in verdict_engine.criteres_requis(categorie, reglages) or []:
        if critere == "cotisation":
            etat = membre.get("cotisation_etat")
            # La ligne juge la cotisation, et ses pénalités si la catégorie les compte (Art. 12 du RI).
            libelle = "Cotisation (pénalités comprises)" if reglages.cotisation_penalites(categorie) else "Cotisation"
            # Ni note de débit ni valeur importée : un tiret, sans rien affirmer.
            if not etat:
                lignes.append((libelle, "-", None))
            else:
                lignes.append((libelle, "en ordre" if etat == "payee" else "non en ordre", etat == "payee"))
        elif critere == "formation":
            etat = membre.get("formation_etat")
            nhv = membre.get("nhv")
            # Les heures que juge le palier : une seule année jugée, ce sont les
            # siennes ; le Σ des trois années ne la décrit pas.
            detail = detail_formation(membre, reglages, exercice_annee)
            if detail and detail["total"] is not None:
                nhv = detail["total"]
            # Le minimum opposable au membre : celui du palier de son ancienneté.
            minimum = reglages.seuil_formation(membre, exercice_annee)
            periode = _periode_formation(membre, reglages, exercice_annee)
            conforme = {"atteint": True, "non_requis": True, "insuffisant": False}.get(etat or "")
            if etat == "non_requis":
                texte = "non requise (nouveau membre)"
            elif nhv is not None:
                exigence = _exigence_formation(membre, reglages, exercice_annee)
                texte = f"{_heures(float(nhv))} h {_qualite_total(detail)}{periode}" + (f" (minimum requis : {exigence})" if exigence else "")
                if conforme is None:
                    conforme = float(nhv) >= minimum
            else:
                texte = {"atteint": "conforme", "insuffisant": "insuffisante"}.get(etat or "", "-")
            lignes.append((LIBELLE_FORMATION, texte, conforme))
        elif critere == "assurance":
            valeur = membre.get("assurance")
            lignes.append(("Assurance", "-" if valeur is None else ("valide" if valeur else "non valide"), valeur))
        elif critere == "chiffre_affaires":
            valeur = membre.get("chiffre_affaires")
            lignes.append(("Chiffre d'affaires", "-" if valeur is None else ("déclaré" if valeur else "non déclaré"), valeur))
        elif critere == "gerant":
            gerant = membre.get("gerant_situation") or {}
            etat = gerant.get("etat")
            texte = "ne figure plus au Tableau" if gerant.get("sorti") else {"en_regle": "en règle", "non_en_regle": "non en règle", "a_deliberer": "à délibérer",
                     "introuvable": "à identifier"}.get(etat or "", "-")
            libelle = f"Associé gérant ({gerant['nom']})" if gerant.get("nom") else "Associé gérant"
            lignes.append((libelle, texte, {"en_regle": True, "non_en_regle": False}.get(etat or "")))
    return lignes


#: Quand aucun critère n'explique la conclusion, c'est que la commission l'a tranchée.
MOTIF_DECISION = "Décision de la Commission Tableau."


def _liste_fr(elements: list[str]) -> str:
    return elements[0] if len(elements) == 1 else ", ".join(elements[:-1]) + " et " + elements[-1]


def _motif_formation(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None,
) -> str | None:
    """Ce qui manque en formation, d'après les réglages du moment : l'année qui
    pèche (minimum annuel du palier), le total sur la période, la tranche qui
    tient le membre pour non en règle. Aucun chiffre n'est écrit en dur."""
    etat = membre.get("formation_etat")
    if etat in ("atteint", "non_requis"):
        return None
    nhv = membre.get("nhv")
    minimum = reglages.seuil_formation(membre, exercice_annee)
    plancher = _plancher_annuel(membre, reglages, exercice_annee)
    detail = detail_formation(membre, reglages, exercice_annee)
    # La tranche « de … à … heures » qui le tient pour non en règle, s'il y tombe.
    tranche = ""
    trouvee = verdict_engine._dans_tranche({**membre, "heures_forco": nhv}, exercice_annee, reglages)
    if trouvee and trouvee[0] == "non_inscrit":
        de, a, _ = reglages.tranche_formation(membre.get("categorie")) or (0, None, "")
        borne = f"{_heures(de)} à {_heures(a)} h" if a is not None else f"{_heures(de)} h au minimum"
        tranche = f" Vos heures se situent dans la tranche de {borne}, que la Commission tient pour non en règle."

    if detail:
        annees = detail["annees"]
        if len(annees) == 1:
            # Une seule année jugée : ses heures, face à ce qu'exige le palier.
            seule = annees[0]
            if seule["jugees"] < minimum:
                return (
                    f"Formation insuffisante en {seule['annee']} : {_heures(seule['jugees'])} h {_qualite_annee(detail)}, "
                    f"sous le minimum annuel de {_heures(minimum)} h, soit {_heures(minimum - seule['jugees'])} h "
                    f"à compléter.{tranche}"
                )
        else:
            # Les deux règles sont toujours citées : d'abord le total sur la période
            # (atteint ou non), puis l'année qui n'atteint pas le minimum annuel.
            faibles = [a for a in annees if a["conforme"] is False]
            total, total_min = detail["total"], detail["total_min"]
            periode = f"{annees[0]['annee']} à {annees[-1]['annee']}"
            manque_total = total is not None and total_min is not None and total < total_min
            annees_faibles = ""
            if faibles:
                annees_faibles = (
                    _liste_fr([f"en {a['annee']} ({_heures(a['jugees'])} h {_qualite_annee(detail)})" for a in faibles])
                    + f", le minimum de {_heures(faibles[0]['minimum'])} h par an n'est pas atteint"
                )
            morceaux = []
            if manque_total:
                # Le plancher annuel est rappelé ici, sauf s'il est cité juste après pour une année faible.
                morceaux.append(
                    f"{_heures(total)} h {_qualite_total(detail)} de {periode}, sur {_heures(total_min)} h requises"
                    f"{'' if faibles else plancher}, soit {_heures(total_min - total)} h à compléter"
                )
                if annees_faibles:
                    morceaux.append(annees_faibles)
            elif annees_faibles:
                if total is not None and total_min is not None:
                    # Total atteint : on le dit, pour que seul le minimum annuel reste en cause.
                    morceaux.append(
                        f"{_heures(total)} h {_qualite_total(detail)} de {periode}, sur {_heures(total_min)} h requises, "
                        f"mais {annees_faibles}"
                    )
                else:
                    morceaux.append(annees_faibles)
            if morceaux:
                return "Formation insuffisante : " + " ; ".join(morceaux) + "." + tranche
            # Chaque année et Σ suffisent, la règle juge pourtant insuffisant (Σ ne vaut
            # pas la somme des colonnes) : rien de précis à dire, qui envoie est averti.
            return "Formation insuffisante au regard du minimum requis." + tranche

    periode = _periode_formation(membre, reglages, exercice_annee)
    if nhv is None:
        if etat == "insuffisant":
            exigence = _exigence_formation(membre, reglages, exercice_annee)
            if not exigence:
                return "Formation insuffisante." + tranche
            return f"Formation insuffisante : le minimum requis est de {exigence}{'' if 'dont' in exigence or 'chaque' in exigence else periode}.{tranche}"
        return "Formation : aucune heure validée n'est enregistrée à votre dossier."
    if float(nhv) < minimum:
        palier = reglages.palier_formation(membre.get("numero_ordre"), exercice_annee)
        if palier and len(palier["colonnes"]) > 1 and not reglages.total_palier(palier, membre.get("categorie")):
            # Seul un minimum annuel est réglé : ne pas annoncer un total que personne n'a fixé.
            return (
                f"Formation insuffisante : {_heures(float(nhv))} h validées{periode}, "
                f"pour au moins {_heures(float(palier['par_an_min']))} h exigées chaque année.{tranche}"
            )
        return (
            f"Formation insuffisante : {_heures(float(nhv))} h validées sur {_heures(minimum)} h requises"
            f"{periode}{plancher}, soit {_heures(minimum - float(nhv))} h à compléter.{tranche}"
        )
    if etat == "insuffisant":
        palier = reglages.palier_formation(membre.get("numero_ordre"), exercice_annee)
        par_an = palier.get("par_an_min") if palier else None
        if par_an:
            return f"Formation insuffisante : le minimum de {_heures(float(par_an))} h n'est pas atteint chaque année."
        return "Formation insuffisante au regard du minimum requis."
    return None


def _annee_ca(exercice_annee: int | None) -> str:
    """« 2025 » pour l'exercice 2026 : le Tableau 2027 se prépare en 2026, et le
    dernier chiffre d'affaires d'une année complète est alors celui de 2025."""
    return f" {exercice_annee - 1}" if exercice_annee else ""


def motifs_par_critere(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None = None,
) -> list[tuple[str, str]]:
    """Pourquoi le membre n'est pas en règle, dans l'ordre des critères du relevé.

    Chaque motif dit ce qui manque, pas seulement ce qui ne va pas : le solde de
    la cotisation, les heures à compléter, l'attestation à déclarer. Une
    donnée absente du dossier est un motif à part entière (la règle la tient
    pour non conforme), dit comme tel. Aucun montant n'est cité.
    """
    categorie = membre.get("categorie")
    motifs: list[tuple[str, str]] = []
    for critere in verdict_engine.criteres_requis(categorie, reglages) or []:
        if critere == "cotisation":
            etat = membre.get("cotisation_etat")
            notes = membre.get("cotisation_notes")
            # Les pénalités ne sont citées que si le membre en doit encore ; le
            # motif dit alors où en est la cotisation elle-même.
            penalites = reglages.cotisation_penalites(categorie) and (
                verdict_engine.penalites_dues(notes, reglages.cotisation_arrieres(categorie)) is True
            )
            if penalites:
                etat = verdict_engine.etat_cotisation(categorie, notes, None, reglages, penalites=False)
            if not etat:
                motifs.append((critere, "Cotisation : aucun paiement n'est enregistré à votre dossier."))
            elif etat == "payee" and penalites:
                motifs.append((critere, "Pénalités non réglées : la cotisation est payée, mais des pénalités restent dues."))
            elif etat == "partielle":
                motifs.append((critere,
                    "Cotisation partiellement réglée : le solde reste à régler"
                    + (", ainsi que les pénalités dues." if penalites else ".")
                ))
            elif etat != "payee":
                motifs.append((critere,
                    "Cotisation non réglée : elle reste due"
                    + (", ainsi que les pénalités." if penalites else ".")
                ))
        elif critere == "formation":
            motif = _motif_formation(membre, reglages, exercice_annee)
            if motif:
                motifs.append((critere, motif))
        elif critere == "assurance":
            valeur = membre.get("assurance")
            # Le membre doit être assuré pour l'année du Tableau en préparation
            # (exercice X -> Tableau X+1) : c'est elle que l'on nomme, pas la date
            # technique du réglage, qui ne sert qu'à juger.
            if exercice_annee:
                tableau = exercice_annee + 1
                attestation = f"une attestation couvrant l'année {tableau}"
            else:
                attestation = "une attestation en cours de validité"
            if valeur is None:
                motifs.append((critere,
                    f"Assurance : aucune attestation n'est enregistrée au dossier ; "
                    f"{attestation} est à déclarer sur votre espace membre."
                ))
            elif not valeur:
                motifs.append((critere, f"Assurance non valide : {attestation} est à déclarer sur votre espace membre."))
        elif critere == "chiffre_affaires":
            valeur = membre.get("chiffre_affaires")
            # Comme l'assurance, on nomme l'année attendue, pas la date technique du
            # réglage, qui ne sert qu'à juger.
            objet = f"Chiffre d'affaires{_annee_ca(exercice_annee)}"
            a_declarer = "il est à déclarer sur votre espace membre"
            if valeur is None:
                motifs.append((critere, f"{objet} : aucune déclaration n'est enregistrée au dossier ; {a_declarer}."))
            elif not valeur:
                motifs.append((critere, f"{objet} non déclaré : {a_declarer}."))
        elif critere == "gerant":
            gerant = membre.get("gerant_situation") or {}
            etat = gerant.get("etat")
            if gerant.get("sorti"):
                motifs.append((critere,
                    f"Associé gérant : {gerant['nom']} ne figure plus au Tableau de l'Ordre ; "
                    "merci de nous communiquer le nom et le N° d'ordre de l'associé gérant actuel."))
            elif etat == "non_en_regle":
                # Le détail de sa situation figure sur son propre relevé, pas sur celui de la société.
                motifs.append((critere,
                    f"Associé gérant non en règle : {gerant.get('nom') or 'le gérant'} n'est pas en règle à titre personnel "
                    "au Tableau de l'Ordre, et une société ne peut l'être que si son associé gérant l'est."))
            elif etat == "a_deliberer":
                motifs.append((critere, "Associé gérant : sa situation personnelle est à délibérer par la Commission Tableau."))
            elif etat == "introuvable":
                motifs.append((critere, "Associé gérant : il n'a pas été identifié parmi les membres du Tableau ; merci de nous communiquer son nom complet et son N° d'ordre."))
    return motifs


def motifs_releve(
    membre: dict[str, Any], reglages: verdict_engine.TableauReglages, exercice_annee: int | None = None,
) -> list[str]:
    """Les motifs du relevé d'un membre non en règle, dans l'ordre des critères."""
    return [motif for _, motif in motifs_par_critere(membre, reglages, exercice_annee)] or [MOTIF_DECISION]


def consigne_declaration(
    categorie: str | None, reglages: verdict_engine.TableauReglages, societe: bool,
    en_ordre: set[str] | frozenset[str] = frozenset(), exercice_annee: int | None = None,
) -> str:
    """La phrase type de la catégorie : ce qui peut ne pas apparaître, et quoi faire.

    * un paiement fait en banque non pris en compte : la preuve, à nous transmettre ;
    * une formation suivie, l'assurance, le chiffre d'affaires : à déclarer sur
      l'espace membre, seulement ceux que la catégorie exige.

    Un critère déjà en ordre (`en_ordre`) n'appelle aucune démarche : il est tu.
    """
    criteres = [c for c in verdict_engine.criteres_requis(categorie, reglages) or [] if c not in en_ordre]
    phrases: list[str] = []
    if "cotisation" in criteres:
        preuve = "la preuve de paiement" if societe else "votre preuve de paiement"
        phrases.append(
            "Si un paiement effectué à la banque n'a pas été pris en compte, "
            f"merci de nous transmettre {preuve} (bordereau ou avis de virement)."
        )
    ca = f"chiffre d'affaires{_annee_ca(exercice_annee)}"
    if societe:
        objets = {"assurance": "l'assurance", "chiffre_affaires": f"le {ca}"}
    else:
        objets = {"formation": "une formation suivie", "assurance": "votre assurance",
                  "chiffre_affaires": f"votre {ca}"}
    elements = [objets[c] for c in ("formation", "assurance", "chiffre_affaires") if c in criteres and c in objets]
    if elements:
        liste = elements[0] if len(elements) == 1 else ", ".join(elements[:-1]) + " ou " + elements[-1]
        if societe:
            liste += " de votre société"
        # Un seul objet : le pronom s'accorde (la formation, l'assurance) ; plusieurs : « le ».
        feminins = {"une formation suivie", "l'assurance", "votre assurance"}
        pronom = "la" if len(elements) == 1 and elements[0] in feminins else "le"
        phrases.append(f"Si {liste} n'apparaît pas ci-dessus, merci de {pronom} déclarer sur votre espace membre.")
    if societe and "gerant" in criteres:
        phrases.append(
            "La situation de votre société sera revue dès que son associé gérant aura régularisé la sienne ; "
            "le détail lui est communiqué personnellement."
        )
    if not phrases:
        return "Pour toute mise à jour de votre dossier, merci de la déclarer sur votre espace membre."
    return " ".join(phrases)


def _empreinte(exercice: str, numero: str, conclusion: str, lignes: list[str]) -> str:
    """La situation, sans la date : un réimport qui ne change rien n'appelle pas un nouvel envoi."""
    brut = json.dumps([exercice, numero, conclusion, lignes], ensure_ascii=False)
    return hashlib.sha256(brut.encode("utf-8")).hexdigest()


def construire_releve(
    membre: dict[str, Any],
    *,
    exercice: str,
    reglages: verdict_engine.TableauReglages,
    organisation: str,
    fonction_conseil: str | None = None,
    conseil: str | None = None,
    date_arretee: date | None = None,
) -> Releve:
    """Le relevé d'un membre : texte, destinataires, et s'il peut partir.

    `date_arretee` : la date annoncée (« arrêtée au »), celle des derniers
    fichiers qui jugent la situation ; à défaut, celle du fichier du membre.
    """
    numero = membre.get("numero_ordre") or ""
    nom = " ".join(x for x in (membre.get("nom"), membre.get("prenom")) if x).strip()
    categorie = membre.get("categorie")
    conclusion = membre.get("conclusion")
    releve = Releve(
        numero_ordre=numero,
        nom=nom,
        categorie=categorie,
        conclusion=conclusion,
        emails=normalize_email_list(membre.get("email")),
        telephone=normalize_phone(membre.get("telephone")),
    )

    sortie = membre.get("sortie")
    if sortie:
        releve.blocage = "sorti"
        releve.raison = f"Membre sorti du Tableau ({sortie.get('libelle') or 'sortie déclarée'}) : aucun relevé n'est envoyé."
        return releve
    verdict = (conclusion or "").strip().upper()
    if verdict == verdict_engine.A_DELIBERER:
        releve.blocage = "a_deliberer"
        releve.raison = "Dossier à délibérer : le relevé partira quand la commission aura tranché."
        return releve
    if verdict not in CONCLUSIONS_ENVOYABLES:
        releve.blocage = "sans_conclusion"
        releve.raison = "Dossier sans conclusion : lancez l'analyse avant d'envoyer le relevé."
        return releve
    if not numero:
        releve.blocage = "sans_numero"
        releve.raison = "N° d'ordre manquant : le dossier est à compléter."
        return releve

    libelle = CONCLUSIONS_ENVOYABLES[verdict]
    en_regle = verdict == verdict_engine.INSCRIT
    annee = re.search(r"(?:19|20)\d{2}", str(exercice or ""))
    exercice_annee = int(annee.group(0)) if annee else None
    evalues = criteres_releve(membre, reglages, exercice_annee)
    criteres = [(label, valeur) for label, valeur, _ in evalues]
    arretee = _date_fr(date_arretee or membre.get("date_situation"))
    # Les données de l'exercice X préparent le Tableau X+1 : c'est lui que l'on nomme.
    tableau = verdict_engine.annee_tableau(exercice)
    societe = est_morale(categorie)
    sexe = _sexe(membre.get("sexe"))

    entete: list[str] = []
    politesse = "nos salutations distinguées"
    if societe:
        raison_sociale = membre.get("raison_sociale") or nom
        gerant = (membre.get("associe_gerant") or "").strip()
        if gerant and not (membre.get("gerant_situation") or {}).get("sorti"):
            entete.append(f"À l'attention de {gerant}, associé gérant")
        entete.append(f"Société : {raison_sociale} – N° d'ordre : {numero}")
        appel = formule = "Madame, Monsieur"
        objet = "de la situation de votre société"
        releve.sujet = f"Situation de votre société au Tableau de l'Ordre {tableau}"
    else:
        # Personne physique : on s'adresse au confrère, puis on le nomme.
        objet = "de votre situation"
        releve.sujet = f"Votre situation au Tableau de l'Ordre {tableau}"
        appel = appel_confraternel(sexe, categorie).rstrip(",")
        civilite = {"M": "Monsieur ", "F": "Madame "}.get(sexe, "")
        unite = conseil or "Conseil"
        if fonction_conseil and sexe:
            # Fonction au Conseil : dans l'identité et dans la formule finale.
            releve.qualite_conseil = f"{fonction_conseil} du {unite}"
            entete.append(f"{civilite}{nom}, {releve.qualite_conseil} – N° d'ordre : {numero}")
            formule = _appel_fonction(fonction_conseil, sexe)
            politesse = "notre haute considération"
            releve.fonction_conseil = fonction_conseil
        elif conseil:
            # Membre du Conseil sans fonction : sa qualité dans l'identité.
            releve.qualite_conseil = f"Membre du {unite}"
            entete.append(f"{civilite}{nom}, {releve.qualite_conseil} – N° d'ordre : {numero}")
            formule = {"M": "Monsieur", "F": "Madame"}.get(sexe, "Madame, Monsieur")
            politesse = "notre haute considération"
        else:
            entete.append(f"{civilite}{nom} – N° d'ordre : {numero}")
            formule = {"M": "Monsieur", "F": "Madame"}.get(sexe, "Madame, Monsieur")

    annonce = "Nous avons le plaisir de vous informer" if en_regle else "Nous vous informons"
    releve.reference = f"Tableau {tableau} · N° d'ordre {numero}"
    releve.entete = entete
    releve.appel = f"{appel},"
    releve.annonce = f"{annonce} {objet} au Tableau de l'Ordre {tableau}, arrêtée au {arretee} :"
    releve.criteres = criteres
    releve.conformites = [conforme for _, _, conforme in evalues]
    if "formation" in (verdict_engine.criteres_requis(categorie, reglages) or []):
        releve.formation_detail = detail_formation(membre, reglages, exercice_annee)
        detail = releve.formation_detail
        if detail and detail["ecart"]:
            releve.avertissements.append(
                f"Bilan Forco : Σ ({_heures(detail['total'])} h) ne vaut pas la somme des trois années "
                f"{'Hr1 + Hr2 + Hr3' if detail['mode'] == MODE_RETENUES else 'Hv1 + Hv2 + Hv3'} ({_heures(detail['somme_colonnes'])} h). La règle juge et le relevé affiche Σ "
                "tel qu'importé : vérifiez le fichier avant d'envoyer."
            )
    releve.conclusion_libelle = libelle
    releve.en_regle = en_regle
    deliberation = membre.get("deliberation") or deliberation_par_regle(membre.get("regle_deliberation"))
    requis = verdict_engine.criteres_requis(categorie, reglages) or []
    restants: list[str] = []
    mise_en_regle = (
        en_regle and deliberation is not None
        and deliberation.get("conclusion") == verdict_engine.INSCRIT
        and not all(conforme is True for conforme in releve.conformites)
    )
    if mise_en_regle:
        restants = _mise_en_regle_par_la_commission(releve, membre, deliberation, requis, reglages, exercice_annee)
    elif en_regle:
        releve.motifs = []
    elif deliberation and deliberation.get("motif"):
        # Retrait décidé par la commission : son motif, et non des critères peut-être remplis.
        releve.motifs = [f"Décision de la Commission Tableau : {deliberation['motif'].rstrip('.')}."]
    else:
        releve.motifs = motifs_releve(membre, reglages, exercice_annee)
    # La consigne ne vise que ce qui n'est pas en ordre : à quoi bon demander la
    # preuve d'un paiement quand la cotisation est réglée ?
    en_ordre = {
        critere for critere, (_, _, conforme) in zip(verdict_engine.criteres_requis(categorie, reglages) or [], evalues)
        if conforme is True
    }
    situation_gerant = membre.get("gerant_situation") or {}
    # Introuvable, à délibérer ou sorti : le gérant n'a rien à régulariser, le motif dit quoi faire.
    gerant_a_regulariser = situation_gerant.get("etat") == "non_en_regle" and not situation_gerant.get("sorti")
    sans_demarche = set() if gerant_a_regulariser else {"gerant"}
    if restants:
        # Mis en règle, mais des conditions restent à remplir : la démarche ne vise qu'elles.
        releve.consigne = consigne_declaration(categorie, reglages, societe, (set(requis) - set(restants)) | sans_demarche, exercice_annee)
    else:
        releve.consigne = "" if en_regle else consigne_declaration(categorie, reglages, societe, en_ordre | sans_demarche, exercice_annee)
    releve.politesse = f"Veuillez agréer, {formule}, l'expression de {politesse}."
    organisation = libelle_organisation(organisation)
    releve.organisation = organisation

    releve.corps = composer_corps(releve)
    # Les motifs découlent des critères : ils restent hors de l'empreinte, sans quoi
    # chaque relevé déjà envoyé paraîtrait nouveau et repartirait.
    lignes = [f"{label} : {valeur}" for label, valeur in releve.criteres]
    if mise_en_regle:
        # La décision change ce que dit le relevé : une nouvelle décision appelle un nouvel envoi.
        lignes.append(f"Décision : {deliberation.get('id')} {deliberation.get('portee')} {','.join(restants)}")
    releve.empreinte = _empreinte(exercice, numero, verdict, lignes)
    if not releve.emails and not releve.telephone:
        releve.blocage = "sans_contact"
        releve.raison = "Ni e-mail ni téléphone au dossier : complétez la fiche du membre."
    return releve


#: Ce que la commission a justifié, à la place de la valeur des fichiers.
JUSTIFIE = {
    "cotisation": "justifiée auprès de la Commission Tableau",
    "formation": "justifiée auprès de la Commission Tableau",
    "assurance": "justifiée auprès de la Commission Tableau",
    "chiffre_affaires": "justifié auprès de la Commission Tableau",
    "gerant": "justifié auprès de la Commission Tableau",
}


def deliberation_par_regle(regle: dict[str, Any] | None) -> dict[str, Any] | None:
    """La règle de délibération des réglages (tranche NHV, âge), lue comme une
    décision de la commission : c'est elle qui l'a arrêtée pour tous les membres
    dans le cas. Tranche : la formation reste à compléter ; âge : exemptée."""
    if not regle or not regle.get("critere"):
        return None
    libelle = (regle.get("libelle") or "").strip().rstrip(".")
    if regle.get("type") == "age":
        return {
            "id": "regle-age", "conclusion": verdict_engine.INSCRIT, "portee": "justifiee",
            "criteres": [regle["critere"]], "motif": libelle,
            "texte_justifie": "exemptée par la Commission Tableau",
        }
    return {
        "id": f"regle-{regle.get('type')}", "conclusion": verdict_engine.INSCRIT, "portee": None,
        "criteres": [regle["critere"]],
        "motif": f"Formation admise par délibération de la Commission Tableau : {libelle}" if libelle else "",
    }


def _en_date(valeur: Any) -> date | None:
    if isinstance(valeur, datetime):
        return valeur.date()
    if isinstance(valeur, date):
        return valeur
    if isinstance(valeur, str):
        try:
            return date.fromisoformat(valeur[:10])
        except ValueError:
            return None
    return None


def _mise_en_regle_par_la_commission(
    releve: Releve,
    membre: dict[str, Any],
    deliberation: dict[str, Any],
    requis: list[str],
    reglages: verdict_engine.TableauReglages,
    exercice_annee: int | None,
) -> list[str]:
    """Un membre que la commission met en règle sans qu'il remplisse toutes les conditions.

    Le relevé ne le laisse pas se croire en règle de plein droit : la conclusion
    nomme la décision, le motif et la séance suivent. Un critère que la
    commission tient pour justifié (portée « justifiee ») s'affiche comme tel ;
    tous les autres critères non remplis, en dérogation comme hors du champ de
    la décision, sont listés comme restant à remplir, avec le délai s'il y en a
    un. Renvoie ces critères restants.
    """
    portee = deliberation.get("portee")
    justifies = set(deliberation.get("criteres") or []) if portee == "justifiee" else set()
    conformites = dict(zip(requis, releve.conformites))
    restants = [c for c in requis if conformites.get(c) is not True and c not in justifies]
    for index, critere in enumerate(requis):
        if critere in justifies and conformites.get(critere) is not True:
            label, _ = releve.criteres[index]
            releve.criteres[index] = (label, deliberation.get("texte_justifie") or JUSTIFIE[critere])
            releve.conformites[index] = True
            if critere == "formation":
                # Les heures des fichiers contrediraient la justification.
                releve.formation_detail = None
                releve.avertissements = [a for a in releve.avertissements if not a.startswith("Bilan Forco")]

    releve.conclusion_libelle = (
        f"{CONCLUSIONS_ENVOYABLES[verdict_engine.INSCRIT]}, "
        + ("par dérogation de la Commission Tableau" if portee == "derogation" else "par décision de la Commission Tableau")
    )
    releve.titre_motifs = "Décision de la Commission Tableau"
    motif = (deliberation.get("motif") or "").strip().rstrip(".")
    seance = (deliberation.get("reference_seance") or "").strip()
    lignes = [f"{motif}{f' ({seance})' if seance else ''}." if motif else "Décision de la commission."]
    if restants:
        delai = _en_date(deliberation.get("delai_regularisation"))
        echeance = f", avant le {delai.strftime('%d/%m/%Y')}" if delai else ""
        lignes.append(f"Les conditions suivantes restent à remplir{echeance} :")
        lignes += [m for critere, m in motifs_par_critere(membre, reglages, exercice_annee) if critere in restants]
    releve.motifs = lignes
    releve.avertissements.append(
        "En règle par décision de la Commission Tableau, sans remplir toutes les conditions des fichiers : "
        "le relevé cite la décision"
        + (" et les conditions qui restent à remplir" if restants else "")
        + ". Relisez-le avant d'envoyer."
    )
    return restants


def _titre_motifs(releve: Releve) -> str:
    return releve.titre_motifs or titre_motifs(releve.motifs)


def composer_corps(releve: Releve) -> str:
    """Version texte : celle de l'e-mail sans mise en forme, et celle du journal."""
    if est_morale(releve.categorie):
        corps = [*releve.entete, "", releve.appel, ""]
    else:
        corps = [releve.appel, *releve.entete, ""]
    corps += [releve.annonce, ""]
    for label, valeur in releve.criteres:
        corps.append(f"- {label} : {valeur}")
        if label == LIBELLE_FORMATION and releve.formation_detail:
            corps += [f"  {ligne}" for ligne in lignes_detail_formation(releve.formation_detail)]
            corps += [f"  {note}" for note in _notes_formation(releve.formation_detail)]
    corps += ["", f"Conclusion : {releve.conclusion_libelle}"]
    if releve.motifs:
        corps += [f"{_titre_motifs(releve)} :", *(f"- {motif}" for motif in releve.motifs)]
    corps += [""]
    if releve.consigne:
        corps += [releve.consigne, ESPACE_MEMBRE_URL, ""]
    corps += [releve.politesse, "", "La Commission Tableau", releve.organisation]
    return "\n".join(corps)


def titre_motifs(motifs: list[str]) -> str:
    return "Motif" if len(motifs) == 1 else "Motifs"


#: Longueur maximale d'un passage modifié à la main.
MAX_TEXTE_MODIFIE = 1500


def personnaliser(releve: Releve, annonce: str | None = None, consigne: str | None = None) -> None:
    """Remplace, avant l'envoi, les passages rédigés que l'on peut reprendre à la main.

    Seuls le message d'introduction et la consigne se modifient : la situation
    (critères) et la conclusion restent celles que calculent les règles, et le
    gabarit WhatsApp n'a de place libre que pour ces deux passages. L'empreinte
    ne change pas : c'est la situation, pas sa formulation, qui dit si le
    relevé a déjà été envoyé.
    """
    if annonce is not None:
        texte = annonce.strip()
        if not texte:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Le message ne peut pas être vide.")
        releve.annonce = texte
    if consigne is not None:
        releve.consigne = consigne.strip()
    releve.corps = composer_corps(releve)


def html_releve(releve: Releve) -> str:
    return _releve_situation_html(
        titre="Situation au Tableau de l'Ordre",
        reference=releve.reference,
        entete=releve.entete,
        appel=releve.appel,
        annonce=releve.annonce,
        criteres=[(label, valeur, conforme) for (label, valeur), conforme in zip(releve.criteres, releve.conformites)],
        detail_formation=releve.formation_detail,
        libelle_formation=LIBELLE_FORMATION,
        conclusion=releve.conclusion_libelle,
        motifs=releve.motifs,
        titre_motifs=_titre_motifs(releve),
        apercu_boite=f"Conclusion : {releve.conclusion_libelle} – {releve.reference}",
        en_regle=releve.en_regle,
        consigne=releve.consigne,
        lien=ESPACE_MEMBRE_URL,
        politesse=releve.politesse,
        brand_label=releve.organisation,
    )


def _libelle_whatsapp(label: str) -> str:
    """« *Cotisation* _(pénalités comprises)_ » : la précision en italique, WhatsApp n'ayant pas de gris."""
    principal, sep, precision = label.partition(" (")
    return f"*{principal}* _({precision}_" if sep else f"*{label}*"


def _tableau_whatsapp(detail: dict[str, Any]) -> list[str]:
    """Les heures en colonnes, une par année, dans la police à chasse fixe de WhatsApp :

    Heures     2024  2025  2026
    Déclarées    35     0    47
    Retenues     35     0    83

    Les triples accents graves restent collés au texte : seuls sur leur ligne, le
    rendu des gabarits les retirerait comme une ligne vide."""
    annees = detail["annees"]

    def heures(valeur: float | None) -> str:
        return "–" if valeur is None else _heures(valeur)

    rangees = [("Heures", [a["annee"] for a in annees])]
    for nom, cle in (("Déclarées", "declarees"), ("Validées", "heures"), ("Retenues", "retenues")):
        if any(a[cle] is not None for a in annees):
            rangees.append((nom, [heures(a[cle]) for a in annees]))
    if any(a["minimum"] for a in annees):
        rangees.append(("Minimum", [heures(a["minimum"]) for a in annees]))
    marge = max(len(nom) for nom, _ in rangees)
    largeur = max(len(valeur) for _, valeurs in rangees for valeur in valeurs) + 2
    lignes = [nom.ljust(marge) + "".join(valeur.rjust(largeur) for valeur in valeurs) for nom, valeurs in rangees]
    lignes[0] = f"```{lignes[0]}"
    lignes[-1] = f"{lignes[-1]}```"
    return lignes


def _critere_whatsapp(label: str, valeur: str, detail: dict[str, Any] | None) -> str:
    """Un critère : sa valeur en gras, ce qui est exigé à la ligne, puis le tableau des heures."""
    principal, sep, exigence = valeur.partition(" (minimum requis : ")
    lignes = [f"▸ {_libelle_whatsapp(label)} : {principal if principal == '-' else f'*{principal}*'}"]
    if sep:
        lignes.append(f"Minimum requis : {exigence.removesuffix(')')}")
    if label == LIBELLE_FORMATION and detail:
        lignes += ["", *_tableau_whatsapp(detail)]
        for note in _notes_formation(detail):
            lignes += ["", f"_{note}_"]
    return "\n".join(lignes)


def variables_whatsapp(releve: Releve) -> dict[str, str]:
    """Les trous du gabarit TABLEAU_SITUATION, mis en forme comme les autres messages."""
    if est_morale(releve.categorie):
        salutation = [*releve.entete, "", releve.appel]
    else:
        salutation = [releve.appel, *releve.entete]
    return {
        "reference": releve.reference,
        "salutation": "\n".join(salutation) + "\n",
        "message": releve.annonce,
        "resume": "\n\n".join(
            _critere_whatsapp(label, valeur, releve.formation_detail) for label, valeur in releve.criteres
        ),
        "conclusion": releve.conclusion_libelle,
        # Titre sans deux-points : le rendu retire une ligne « Étiquette : » seule.
        "motifs": (
            f"*{_titre_motifs(releve)}*\n" + "\n\n".join(f"▸ {motif}" for motif in releve.motifs)
            if releve.motifs else ""
        ),
        "consigne": f"{releve.consigne}\n{ESPACE_MEMBRE_URL}" if releve.consigne else "",
        "organisation": releve.organisation or MARQUE,
    }


# ── Lecture du membre ───────────────────────────────────────────────────────


def _membre_depuis_dossier(dossier: TableauDossier) -> dict[str, Any]:
    """`sortie`, `cotisation_notes`, `assurance_valide`… sont posés par `get_base_tableau`."""
    notes = dossier.cotisation_notes
    etat = notes.get("etat") if notes else None
    if etat is None and dossier.cotisation_payee is not None:
        etat = "payee" if dossier.cotisation_payee else "non_payee"
    return {
        "numero_ordre": dossier.numero_ordre,
        "nom": dossier.nom,
        "prenom": dossier.prenom,
        "sexe": dossier.sexe,
        "email": dossier.email,
        "telephone": dossier.telephone,
        "categorie": dossier.categorie,
        "conclusion": dossier.conclusion,
        "sortie": dossier.sortie,
        "deliberation": getattr(dossier, "deliberation", None),
        "regle_deliberation": getattr(dossier, "regle_deliberation", None),
        "conclusion_motif": dossier.conclusion_motif,
        "cotisation_etat": etat,
        "cotisation_notes": notes,
        "nhv": float(dossier.heures_forco) if dossier.heures_forco is not None else None,
        "formation_etat": dossier.formation_etat,
        "assurance": dossier.assurance_valide,
        "chiffre_affaires": dossier.chiffre_affaires,
        "raison_sociale": dossier.raison_sociale,
        "associe_gerant": dossier.associe_gerant,
        "gerant_situation": getattr(dossier, "gerant_situation", None),
        "date_situation": dossier.date_situation,
    }


def _membre_depuis_ligne(ligne: dict[str, Any]) -> dict[str, Any]:
    notes = ligne.get("cotisation_notes")
    return {
        **{k: ligne.get(k) for k in (
            "numero_ordre", "nom", "sexe", "email", "telephone", "categorie", "conclusion", "sortie",
            "nhv", "formation_etat", "chiffre_affaires", "raison_sociale", "associe_gerant", "date_situation",
            "deliberation", "regle_deliberation", "heures_bilan", "conclusion_motif",
            "gerant_situation",
        )},
        "prenom": None,
        "cotisation_etat": notes.get("etat") if notes else None,
        "cotisation_notes": notes,
        "assurance": ligne.get("assurance_valide"),
    }


async def _reglages(db: AsyncSession, organisation_id: int, exercice: str) -> verdict_engine.TableauReglages:
    """Ceux du conseil, comme la Base."""
    return await reglages_conseil(db, organisation_id)


async def _organisation(db: AsyncSession, organisation_id: int) -> str:
    """Le nom du conseil tel qu'il s'imprime, à défaut celui de l'organisation."""
    imprime = (await db.execute(
        select(PrintSettings.organization_name).where(PrintSettings.organisation_id == organisation_id).limit(1)
    )).scalar_one_or_none()
    if (imprime or "").strip():
        return imprime.strip()
    return (await db.execute(
        select(Organisation.nom).where(Organisation.id == organisation_id).limit(1)
    )).scalar_one_or_none() or ""


@dataclass
class Personne:
    """Un membre de l'unité Conseil, toutes ses fiches réunies : celle du Conseil
    n'a souvent ni matricule ni e-mail, celle d'une commission ou du Bureau les a."""

    numeros: set[str] = field(default_factory=set)
    emails: set[str] = field(default_factory=set)
    noms: set[frozenset[str]] = field(default_factory=set)
    # (rang, libellé) des fonctions tenues au Conseil.
    fonctions: list[tuple[int, str]] = field(default_factory=list)
    # Libellé de l'unité Conseil où elle siège (« Conseil Provincial »).
    conseil: str | None = None


@dataclass
class Contexte:
    """Ce qui vaut pour tous les relevés d'un conseil et d'un exercice : lu une fois."""

    exercice: str
    reglages: verdict_engine.TableauReglages
    organisation: str
    personnes: list[Personne]
    # Date annoncée dans chaque relevé : voir `date_arretee_releves`.
    date_arretee: date | None = None


def _cle_nom(nom: str | None) -> frozenset[str]:
    """Les mots du nom, sans accents ni casse, dans n'importe quel ordre."""
    import unicodedata

    texte = unicodedata.normalize("NFKD", nom or "").encode("ascii", "ignore").decode().upper()
    return frozenset(mot for mot in re.split(r"[^A-Z0-9]+", texte) if len(mot) > 1)


def unite_du_releve(fiches: list[CommissionMember], service_id: int = 0) -> int | None:
    """L'unité que cite le relevé : celle des réglages, à défaut l'unité Conseil."""
    services = {fiche.service.id: fiche.service.libelle for fiche in fiches}
    if service_id and service_id in services:
        return service_id
    return next((sid for sid, libelle in services.items() if "conseil" in (libelle or "").casefold()), None)


def _personnes(fiches: list[CommissionMember], service_id: int | None = None) -> list[Personne]:
    """Les membres de l'unité citée (par défaut le Conseil), chacun avec toutes ses
    fiches : même matricule, même e-mail, même compte ou même nom. Les autres
    unités ne servent qu'à relier les fiches ; un assistant ne siège pas."""
    if service_id is None:
        service_id = unite_du_releve(fiches)
    groupes: list[dict[str, Any]] = []
    for fiche in fiches:
        cles = set()
        if fiche.matricule and _norm_numero_ordre(fiche.matricule):
            cles.add(("n", _norm_numero_ordre(fiche.matricule)))
        if fiche.email and fiche.email.strip():
            cles.add(("e", fiche.email.strip().casefold()))
        if fiche.user_id:
            cles.add(("u", str(fiche.user_id)))
        nom = _cle_nom(fiche.full_name)
        if len(nom) >= 2:
            cles.add(("o", nom))
        lies = [g for g in groupes if g["cles"] & cles]
        groupe = {"cles": set(cles), "fiches": [fiche]}
        for lie in lies:
            groupe["cles"] |= lie["cles"]
            groupe["fiches"] += lie["fiches"]
            groupes.remove(lie)
        groupes.append(groupe)
    personnes: list[Personne] = []
    for groupe in groupes:
        personne = Personne(
            numeros={v for k, v in groupe["cles"] if k == "n"},
            emails={v for k, v in groupe["cles"] if k == "e"},
            noms={v for k, v in groupe["cles"] if k == "o"},
        )
        for fiche in groupe["fiches"]:
            if service_id is None or fiche.service.id != service_id:
                continue
            libelle = (fiche.function.label if fiche.function is not None else "") or fiche.custom_title or ""
            if rang_fonction(libelle) == RANG_ASSISTANT:
                continue
            if any(f in libelle.casefold() for f in _FONCTIONS_APPEL):
                personne.fonctions.append((rang_fonction(libelle), libelle))
            personne.conseil = fiche.service.libelle.strip()
        if personne.conseil:
            personnes.append(personne)
    return personnes


#: Les fichiers qui jugent la situation : formation, chiffre d'affaires, assurance.
SOURCES_ARRETE = ("bilan_forco", "chiffres_affaires", "assurances")


async def date_arretee_releves(db: AsyncSession, organisation_id: int, exercice: str) -> date | None:
    """La date de situation la plus récente des imports BilanForco, chiffres
    d'affaires et assurances de l'exercice : celle à laquelle la situation est
    arrêtée. Les fichiers des personnes physiques et morales n'en décident pas."""
    return (await db.execute(
        select(func.max(TableauImport.date_situation)).where(
            TableauImport.organisation_id == organisation_id,
            TableauImport.exercice == exercice,
            TableauImport.source_type.in_(SOURCES_ARRETE),
            TableauImport.status.in_(("completed", "partial")),
        )
    )).scalar_one_or_none()


async def _contexte(db: AsyncSession, organisation_id: int, exercice: str) -> Contexte:
    fiches = await load_bureau_members(db, organisation_id, only_opted_in=False)
    reglages = await _reglages(db, organisation_id, exercice)
    return Contexte(
        exercice=exercice,
        reglages=reglages,
        organisation=await _organisation(db, organisation_id),
        personnes=_personnes(fiches, unite_du_releve(fiches, reglages.unite_releve_service_id)),
        date_arretee=await date_arretee_releves(db, organisation_id, exercice),
    )


def _qualite(
    personnes: list[Personne], numero: str, emails: list[str], nom: str | None, sexe: str | None,
) -> tuple[str | None, str | None]:
    """(fonction accordée, unité Conseil) du membre, s'il y siège et qu'on l'y
    reconnaît sans doute : par N° d'ordre ou e-mail, à défaut par un nom qui ne
    désigne qu'une personne. Un nom compte s'il contient l'autre (un post-nom de
    plus d'un côté), à trois mots communs au moins."""
    adresses = {e.casefold() for e in emails}
    trouvees = [p for p in personnes if numero in p.numeros or p.emails & adresses]
    if not trouvees:
        cle = _cle_nom(nom)
        par_nom = [
            p for p in personnes
            if any(cle == autre or (len(cle & autre) >= 3 and (cle <= autre or autre <= cle)) for autre in p.noms)
        ] if len(cle) >= 2 else []
        trouvees = par_nom if len(par_nom) == 1 else []
    fonctions = [
        (rang, accordee) for p in trouvees for rang, libelle in p.fonctions
        if (accordee := fonction_accordee(libelle, sexe))
    ]
    conseil = next((p.conseil for p in trouvees if p.conseil), None)
    return (min(fonctions)[1] if fonctions else None), conseil


def _releve_de(membre: dict[str, Any], ctx: Contexte) -> Releve:
    numero = membre.get("numero_ordre") or ""
    # Une société ne siège pas : son e-mail peut être celui d'un conseiller.
    fonction, conseil = (
        _qualite(ctx.personnes, numero, normalize_email_list(membre.get("email")), membre.get("nom"), membre.get("sexe"))
        if numero and not est_morale(membre.get("categorie")) else (None, None)
    )
    return construire_releve(
        membre, exercice=ctx.exercice, reglages=ctx.reglages, organisation=ctx.organisation,
        fonction_conseil=fonction, conseil=conseil, date_arretee=ctx.date_arretee,
    )


def _membres_de_la_base(base: dict[str, Any]) -> list[dict[str, Any]]:
    """Dossiers puis membres sans dossier, dans l'ordre de la Base, n° d'ordre normalisé."""
    membres = [_membre_depuis_dossier(d) for d in base["dossiers"]]
    membres += [_membre_depuis_ligne(m) for m in base["membres_a_completer"]]
    for membre in membres:
        membre["numero_ordre"] = _norm_numero_ordre(membre.get("numero_ordre")) or None
    return membres


async def charger_releve(db: AsyncSession, organisation_id: int, exercice: str | None, numero_ordre: str) -> tuple[Releve, str]:
    """Le relevé d'un membre, d'après la Base du Tableau. Renvoie aussi l'exercice retenu."""
    membre, ctx = await _membre_et_contexte(db, organisation_id, exercice, numero_ordre)
    return _releve_de(membre, ctx), ctx.exercice


async def _membre_et_contexte(
    db: AsyncSession, organisation_id: int, exercice: str | None, numero_ordre: str,
) -> tuple[dict[str, Any], Contexte]:
    numero = _norm_numero_ordre(numero_ordre)
    if not numero:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="N° d'ordre manquant.")
    base = await get_base_tableau(db, [organisation_id], exercice=exercice, recherche=numero, situation="tous")
    exercice = base["exercice"]
    membre = next((m for m in _membres_de_la_base(base) if m["numero_ordre"] == numero), None)
    if membre is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Membre introuvable dans la Base du Tableau.")
    return membre, await _contexte(db, organisation_id, exercice)


#: Ce que veut dire le mode d'un critère pour la catégorie, en clair.
LIBELLES_MODE = {
    verdict_engine.BLOQUANT: "exigé : un défaut rend non en règle",
    verdict_engine.A_DELIBERER_MODE: "exigé : un défaut renvoie à la délibération",
}


async def explication(db: AsyncSession, organisation_id: int, exercice: str | None, numero_ordre: str) -> dict[str, Any]:
    """Pourquoi un membre est (ou n'est pas) en règle, critère par critère.

    Calculée avec le relevé, et non à côté : la fenêtre « Pourquoi ? », la Base
    et le message envoyé disent la même chose. Rien n'est envoyé.
    """
    membre, ctx = await _membre_et_contexte(db, organisation_id, exercice, numero_ordre)
    releve = _releve_de(membre, ctx)
    categorie = membre.get("categorie")
    regles = verdict_engine.regles_categorie(categorie, ctx.reglages) or {}
    requis = verdict_engine.criteres_requis(categorie, ctx.reglages) or []
    criteres = [
        {
            "critere": critere,
            "libelle": label,
            "valeur": valeur,
            "conforme": conforme,
            "exigence": LIBELLES_MODE.get(regles.get(critere, ""), ""),
        }
        for critere, (label, valeur), conforme in zip(requis, releve.criteres, releve.conformites)
    ]
    sortie = membre.get("sortie")
    return {
        "exercice": ctx.exercice,
        "numero_ordre": releve.numero_ordre,
        "nom": releve.nom,
        "categorie": categorie,
        "conclusion": membre.get("conclusion"),
        "conclusion_libelle": sortie["libelle"] if sortie else releve.conclusion_libelle,
        "en_regle": releve.en_regle,
        # Le motif du calcul, avec les réglages qui ont joué (tranche, âge, palier).
        "motif_calcul": membre.get("conclusion_motif"),
        "criteres": criteres,
        "formation_detail": releve.formation_detail,
        "titre_motifs": _titre_motifs(releve) if releve.motifs else "",
        "motifs": releve.motifs,
        "consigne": releve.consigne,
        "deliberation": membre.get("deliberation"),
        "regle_deliberation": membre.get("regle_deliberation"),
        "sortie": sortie,
        "avertissements": releve.avertissements,
    }


#: Filtres de la Base repris pour une sélection « tous les membres du filtre » :
#: les noms sont ceux de `get_base_tableau`.
FILTRES_BASE = (
    "recherche", "categorie", "personne", "province", "sexe", "anciennete", "actif", "situation",
    "conclusion", "cotisation", "assurance", "chiffre_affaires", "formation", "anomalie_only", "deliberation", "gerant",
)


async def membres_selection(
    db: AsyncSession,
    organisation_id: int,
    *,
    exercice: str | None,
    numeros: list[str] | None = None,
    filtres: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Les membres d'une sélection : des n° d'ordre choisis, ou tous les membres d'un filtre.

    La Base n'est consolidée qu'une fois pour toute la sélection. Sert à l'envoi
    groupé des relevés comme à la délibération groupée : les deux visent les
    mêmes membres.
    """
    if numeros is not None:
        voulus = list(dict.fromkeys(n for n in (_norm_numero_ordre(x) for x in numeros) if n))
        base = await get_base_tableau(db, [organisation_id], exercice=exercice, situation="tous")
        # Le premier l'emporte (le dossier avant la ligne sans dossier), comme
        # `charger_releve` et la sélection par filtre : le lot envoie ce que l'aperçu montre.
        par_numero: dict[str, dict[str, Any]] = {}
        for m in _membres_de_la_base(base):
            if m["numero_ordre"]:
                par_numero.setdefault(m["numero_ordre"], m)
        membres = [par_numero[n] for n in voulus if n in par_numero]
    else:
        criteres = {k: v for k, v in (filtres or {}).items() if k in FILTRES_BASE and v not in (None, "")}
        base = await get_base_tableau(db, [organisation_id], exercice=exercice, **criteres)
        vus: set[str] = set()
        membres = []
        for membre in _membres_de_la_base(base):
            cle = membre["numero_ordre"] or f"sans-numero-{len(membres)}"
            if cle not in vus:
                vus.add(cle)
                membres.append(membre)
    return membres, base["exercice"]


async def releves_selection(
    db: AsyncSession,
    organisation_id: int,
    *,
    exercice: str | None,
    numeros: list[str] | None = None,
    filtres: dict[str, Any] | None = None,
) -> tuple[list[Releve], str]:
    """Les relevés d'une sélection : des n° d'ordre choisis, ou tous les membres d'un filtre."""
    membres, exercice = await membres_selection(db, organisation_id, exercice=exercice, numeros=numeros, filtres=filtres)
    if not membres:
        return [], exercice
    ctx = await _contexte(db, organisation_id, exercice)
    return [_releve_de(m, ctx) for m in membres], exercice


# ── Journal ─────────────────────────────────────────────────────────────────


async def envois_du_membre(db: AsyncSession, organisation_id: int, exercice: str, numero: str) -> list[TableauReleve]:
    return list((await db.execute(
        select(TableauReleve)
        .options(defer(TableauReleve.corps))
        .where(
            TableauReleve.organisation_id == organisation_id,
            TableauReleve.exercice == exercice,
            TableauReleve.numero_ordre == numero,
        )
        .order_by(TableauReleve.created_at.desc(), TableauReleve.id.desc())
    )).scalars().all())


@dataclass(frozen=True)
class _Envoi:
    """Ce que la garde anti-doublon lit d'un relevé parti.

    Une copie, pas l'objet ORM : un lot annule la transaction d'un membre en
    échec, ce qui expirerait des objets ORM gardés en mémoire pour tout le lot.
    """

    canal: str
    empreinte: str
    statut: str
    created_at: datetime


async def _envoyes(db: AsyncSession, organisation_id: int, exercice: str, *colonnes: Any) -> list[Any]:
    """Les relevés partis de l'exercice, du plus récent au plus ancien, réduits aux colonnes voulues."""
    return list((await db.execute(
        select(TableauReleve.numero_ordre, TableauReleve.canal, TableauReleve.created_at, *colonnes)
        .where(
            TableauReleve.organisation_id == organisation_id,
            TableauReleve.exercice == exercice,
            TableauReleve.statut == "envoye",
        )
        .order_by(TableauReleve.created_at.desc())
    )).all())


async def _envois_de_l_exercice(db: AsyncSession, organisation_id: int, exercice: str) -> dict[str, list[_Envoi]]:
    """Tous les relevés partis de l'exercice, par n° d'ordre : la garde anti-doublon d'un lot."""
    out: dict[str, list[_Envoi]] = {}
    for numero, canal, quand, empreinte in await _envoyes(db, organisation_id, exercice, TableauReleve.empreinte):
        out.setdefault(numero, []).append(_Envoi(canal=canal, empreinte=empreinte, statut="envoye", created_at=quand))
    return out


async def derniers_envois(db: AsyncSession, organisation_id: int, exercice: str) -> dict[str, dict[str, Any]]:
    """Pour chaque N° d'ordre : le dernier relevé parti et ses canaux."""
    out: dict[str, dict[str, Any]] = {}
    for numero, canal, quand in await _envoyes(db, organisation_id, exercice):
        item = out.setdefault(numero, {"date": quand, "canaux": []})
        if canal not in item["canaux"]:
            item["canaux"].append(canal)
    return out


def _deja_envoye(envois: list[TableauReleve] | list[_Envoi], empreinte: str) -> dict[str, datetime]:
    """Canaux sur lesquels cette même situation est déjà partie, avec la date."""
    out: dict[str, datetime] = {}
    for envoi in envois:
        if envoi.statut == "envoye" and envoi.empreinte == empreinte and envoi.canal not in out:
            out[envoi.canal] = envoi.created_at
    return out


@dataclass
class Moyens:
    """Les canaux du conseil, lus une fois : SMTP et WhatsApp."""

    smtp: SMTPConfig | None
    whatsapp: WhatsAppSettings
    # Fabrique de sessions de la remise WhatsApp ; None : celle de l'application.
    session_factory: Any = None


async def _moyens(db: AsyncSession, organisation_id: int, organisation: str, session_factory: Any = None) -> Moyens:
    return Moyens(
        smtp=resolve_smtp_config(await get_system_settings(db, organisation_id)),
        whatsapp=await load_whatsapp_settings(db, organisation_id, organisation),
        session_factory=session_factory,
    )


async def apercu(db: AsyncSession, organisation_id: int, exercice: str | None, numero_ordre: str) -> dict[str, Any]:
    releve, exercice = await charger_releve(db, organisation_id, exercice, numero_ordre)
    envois = await envois_du_membre(db, organisation_id, exercice, releve.numero_ordre)
    moyens = await _moyens(db, organisation_id, "")
    return {
        "exercice": exercice,
        "numero_ordre": releve.numero_ordre,
        "nom": releve.nom,
        "categorie": releve.categorie,
        "envoyable": releve.envoyable,
        "raison": releve.raison,
        "avertissements": releve.avertissements,
        "sujet": releve.sujet,
        "corps": releve.corps,
        # Les deux passages modifiables avant l'envoi (voir `personnaliser`).
        "annonce": releve.annonce,
        "consigne": releve.consigne,
        "emails": releve.emails,
        "telephone": releve.telephone,
        "qualite_conseil": releve.qualite_conseil,
        "email_actif": moyens.smtp is not None,
        "whatsapp_actif": bool(moyens.whatsapp.enabled),
        "deja_envoye": _deja_envoye(envois, releve.empreinte) if releve.envoyable else {},
        "historique": [
            {"date": e.created_at, "canal": e.canal, "destinataire": e.destinataire, "statut": e.statut,
             "conclusion": e.conclusion, "erreur": e.erreur}
            for e in envois[:10]
        ],
    }


# ── Envoi ───────────────────────────────────────────────────────────────────


def _canaux_connus(canaux: list[str] | None) -> list[str]:
    """Les canaux demandés que l'on sait servir, dans l'ordre de CANAUX."""
    demandes = set(canaux or [])
    return [c for c in CANAUX if c in demandes]


def _voies(canaux: list[str]) -> list[str]:
    voies = _canaux_connus(canaux)
    if not voies:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Choisissez l'e-mail, WhatsApp, ou les deux.")
    return voies


async def _envoyer_releve(
    db: AsyncSession,
    releve: Releve,
    voies: list[str],
    *,
    deja: dict[str, datetime],
    renvoyer: bool,
    moyens: Moyens,
    organisation_id: int,
    exercice: str,
    user_id: Any,
    lot_id: int | None = None,
) -> tuple[list[dict[str, Any]], list[TableauReleve]]:
    """Envoie le relevé sur chaque canal demandé. Rien n'est ajouté à la session : l'appelant consigne."""
    resultats: list[dict[str, Any]] = []
    journal: list[TableauReleve] = []

    def consigner(canal: str, destinataire: str, statut: str, erreur: str | None = None, corps: str | None = None) -> None:
        # `corps` : le texte réellement remis sur ce canal ; à défaut, celui de l'e-mail.
        journal.append(TableauReleve(
            organisation_id=organisation_id, exercice=exercice, numero_ordre=releve.numero_ordre,
            nom=releve.nom[:300], categorie=releve.categorie, conclusion=(releve.conclusion or "")[:30],
            canal=canal, destinataire=destinataire[:255], sujet=releve.sujet[:300], corps=corps or releve.corps,
            empreinte=releve.empreinte, statut=statut, erreur=erreur, envoye_par=user_id, lot_id=lot_id,
        ))
        resultats.append({"canal": canal, "destinataire": destinataire, "statut": statut, "message": erreur})

    def ignorer(canal: str, message: str, destinataire: str = "") -> None:
        resultats.append({"canal": canal, "destinataire": destinataire, "statut": "ignore", "message": message})

    for canal in voies:
        if canal in deja and not renvoyer:
            resultats.append({
                "canal": canal, "destinataire": "", "statut": "deja_envoye",
                "message": f"Situation inchangée, déjà envoyée le {deja[canal].strftime('%d/%m/%Y')}.",
            })
            continue

        if canal == "email":
            if not releve.emails:
                ignorer(canal, "Pas d'adresse e-mail au dossier.")
                continue
            destinataire = ", ".join(releve.emails)
            if moyens.smtp is None:
                ignorer(canal, "L'envoi d'e-mails n'est pas configuré (paramètres SMTP).", destinataire)
                continue
            try:
                await send_in_thread(
                    send_releve_situation_email,
                    smtp_host=moyens.smtp.host, smtp_port=moyens.smtp.port, smtp_user=moyens.smtp.user,
                    smtp_password=moyens.smtp.password, sender=moyens.smtp.sender, to_emails=releve.emails,
                    subject=releve.sujet, texte=releve.corps,
                    html_body=html_releve(releve),
                )
                consigner(canal, destinataire, "envoye")
            except Exception as exc:  # noqa: BLE001 — l'échec est consigné et rapporté
                logger.exception("tableau.releve.email_failed numero=%s", releve.numero_ordre)
                consigner(canal, destinataire, "echec", str(exc) or exc.__class__.__name__)

        elif canal == "whatsapp":
            if not releve.telephone:
                ignorer(canal, "Pas de numéro de téléphone exploitable.")
                continue
            if not moyens.whatsapp.enabled:
                ignorer(canal, "Le canal WhatsApp est désactivé.", releve.telephone)
                continue
            # Une erreur ici est consignée sur ce seul canal : elle ne doit pas
            # emporter l'entrée de l'e-mail déjà parti, sans quoi la garde
            # anti-doublon ne le verrait pas et une reprise le renverrait.
            try:
                nonce = uuid.uuid4().hex
                await notify_whatsapp(
                    db, None,
                    organisation_id=organisation_id, event_type=TABLEAU_SITUATION, entity_type=ENTITY_TYPE,
                    entity_id=nonce,
                    recipients=[Recipient(phone=releve.telephone, name=releve.nom, role="Membre")],
                    variables=variables_whatsapp(releve), settings=moyens.whatsapp, nonce=nonce,
                    session_factory=moyens.session_factory,
                )
                logs = (await db.execute(
                    select(NotificationLog)
                    .where(
                        NotificationLog.organisation_id == organisation_id,
                        NotificationLog.entity_type == ENTITY_TYPE,
                        NotificationLog.entity_id == nonce,
                    )
                    .execution_options(populate_existing=True)
                )).scalars().all()
            except Exception as exc:  # noqa: BLE001 — l'échec est consigné et rapporté
                logger.exception("tableau.releve.whatsapp_failed numero=%s", releve.numero_ordre)
                # La transaction est peut-être compromise : on repart propre, le
                # journal n'est pas encore dans la session (l'appelant l'ajoute).
                await db.rollback()
                consigner(canal, releve.telephone, "echec", str(exc) or exc.__class__.__name__)
                continue
            # Le message tel que le gabarit l'a rendu, preuve de ce que le membre a reçu.
            remis = next((log.message for log in logs if log.message), None)
            if logs and all(log.status == STATUS_SENT for log in logs):
                consigner(canal, releve.telephone, "envoye", corps=remis)
            else:
                erreur = next((log.error_message for log in logs if log.error_message), None) or "Envoi non abouti."
                consigner(canal, releve.telephone, "echec", erreur, corps=remis)
    return resultats, journal


async def envoyer(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    *,
    exercice: str | None,
    numero_ordre: str,
    canaux: list[str],
    renvoyer: bool = False,
    annonce: str | None = None,
    consigne: str | None = None,
) -> dict[str, Any]:
    voies = _voies(canaux)
    releve, exercice = await charger_releve(db, organisation_id, exercice, numero_ordre)
    if not releve.envoyable:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=releve.raison or "Relevé non envoyable.")
    origine = (releve.annonce, releve.consigne)
    personnaliser(releve, annonce, consigne)
    texte_modifie = (releve.annonce, releve.consigne) != origine

    deja = _deja_envoye(await envois_du_membre(db, organisation_id, exercice, releve.numero_ordre), releve.empreinte)
    moyens = await _moyens(db, organisation_id, releve.organisation)
    resultats, journal = await _envoyer_releve(
        db, releve, voies, deja=deja, renvoyer=renvoyer, moyens=moyens,
        organisation_id=organisation_id, exercice=exercice, user_id=user.id,
    )
    db.add_all(journal)
    if journal:
        await record_tableau_audit(
            db, organisation_id=organisation_id, user_id=user.id, action="RELEVE_SITUATION_ENVOYE",
            target_type="membre", target_id=releve.numero_ordre,
            status="success" if all(j.statut == "envoye" for j in journal) else "partial",
            metadata_json={
                "exercice": exercice, "nom": releve.nom, "conclusion": releve.conclusion,
                "texte_modifie": texte_modifie,
                "envois": [{"canal": j.canal, "destinataire": j.destinataire, "statut": j.statut} for j in journal],
            },
        )
    await db.commit()
    return {"numero_ordre": releve.numero_ordre, "resultats": resultats}


# ── Envoi en masse ──────────────────────────────────────────────────────────

MAX_LOT = 3000
#: Un lot qui n'a pas avancé depuis ce délai est tenu pour interrompu (redémarrage
#: du serveur) : il peut être repris là où il s'est arrêté.
DELAI_INTERRUPTION_S = 600
#: Respiration entre deux membres, pour ne pas saturer le SMTP ni WhatsApp.
PAUSE_ENTRE_MEMBRES_S = 0.2

LIBELLES_BLOCAGE = {
    "a_deliberer": "À délibérer : la commission n'a pas tranché",
    "sans_conclusion": "Sans conclusion : analyse à lancer",
    "sorti": "Sortis du Tableau",
    "sans_numero": "Sans N° d'ordre",
    "sans_contact": "Ni e-mail ni téléphone",
}


async def preparer_selection(
    db: AsyncSession,
    organisation_id: int,
    *,
    exercice: str | None,
    numeros: list[str] | None,
    filtres: dict[str, Any] | None,
    canaux: list[str],
) -> dict[str, Any]:
    """Ce que donnerait l'envoi : qui le recevra, qui est écarté et pourquoi."""
    releves, exercice = await releves_selection(db, organisation_id, exercice=exercice, numeros=numeros, filtres=filtres)
    voies = _canaux_connus(canaux) or list(CANAUX)
    envoyables = [r for r in releves if r.envoyable]
    bloques = Counter(r.blocage for r in releves if not r.envoyable)
    envois = await _envois_de_l_exercice(db, organisation_id, exercice)
    moyens = await _moyens(db, organisation_id, "")
    par_canal: dict[str, dict[str, int]] = {}
    for canal in voies:
        joignables = [r for r in envoyables if (r.emails if canal == "email" else r.telephone)]
        deja = sum(1 for r in joignables if canal in _deja_envoye(envois.get(r.numero_ordre, []), r.empreinte))
        par_canal[canal] = {"joignables": len(joignables), "deja_envoye": deja}
    exemple = next((r for r in envoyables if not r.en_regle), None) or (envoyables[0] if envoyables else None)
    return {
        "exercice": exercice,
        "total": len(releves),
        "envoyables": len(envoyables),
        "en_regle": sum(1 for r in envoyables if r.en_regle),
        "non_en_regle": sum(1 for r in envoyables if not r.en_regle),
        "bloques": [
            {"code": code, "libelle": LIBELLES_BLOCAGE.get(code, code), "nombre": nombre}
            for code, nombre in bloques.most_common()
        ],
        "par_canal": par_canal,
        "email_actif": moyens.smtp is not None,
        "whatsapp_actif": bool(moyens.whatsapp.enabled),
        "max": MAX_LOT,
        "exemple": {"nom": exemple.nom, "sujet": exemple.sujet, "corps": exemple.corps} if exemple else None,
    }


def _statut_effectif(lot: TableauReleveLot) -> str:
    """Un lot « en cours » qui n'avance plus depuis DELAI_INTERRUPTION_S est interrompu."""
    if lot.statut == "en_cours" and lot.updated_at:
        if (datetime.now(timezone.utc) - lot.updated_at).total_seconds() > DELAI_INTERRUPTION_S:
            return "interrompu"
    return lot.statut


def lot_payload(lot: TableauReleveLot, echecs: list[Any] | None = None) -> dict[str, Any]:
    return {
        "id": lot.id,
        "exercice": lot.exercice,
        "canaux": lot.canaux,
        "statut": _statut_effectif(lot),
        "total": lot.total,
        "traites": lot.traites,
        "envoyes": lot.envoyes,
        "echecs": lot.echecs,
        "deja_envoyes": lot.deja_envoyes,
        "ignores": lot.ignores,
        "created_at": lot.created_at,
        "termine_le": lot.termine_le,
        "erreurs": [
            {"numero_ordre": e.numero_ordre, "nom": e.nom, "canal": e.canal, "destinataire": e.destinataire, "erreur": e.erreur}
            for e in (echecs or [])
        ],
    }


async def creer_lot(
    db: AsyncSession,
    user: User,
    organisation_id: int,
    *,
    exercice: str | None,
    numeros: list[str] | None,
    filtres: dict[str, Any] | None,
    canaux: list[str],
    renvoyer: bool,
) -> TableauReleveLot:
    """Enregistre le lot : seuls les membres envoyables y entrent, dans l'ordre de la Base."""
    voies = _voies(canaux)
    releves, exercice = await releves_selection(db, organisation_id, exercice=exercice, numeros=numeros, filtres=filtres)
    cibles = [r.numero_ordre for r in releves if r.envoyable]
    if not cibles:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Aucun membre de la sélection ne peut recevoir sa situation.")
    if len(cibles) > MAX_LOT:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{len(cibles)} membres : un envoi groupé en compte {MAX_LOT} au plus. Affinez le filtre.",
        )
    lot = TableauReleveLot(
        organisation_id=organisation_id, exercice=exercice, canaux=voies, renvoyer=renvoyer,
        numeros=cibles, total=len(cibles), statut="en_cours", cree_par=user.id,
    )
    db.add(lot)
    await db.flush()
    await record_tableau_audit(
        db, organisation_id=organisation_id, user_id=user.id, action="RELEVES_LOT_LANCE",
        target_type="lot_releves", target_id=lot.id,
        metadata_json={"exercice": exercice, "canaux": voies, "total": len(cibles), "renvoyer": renvoyer,
                       "selection": "numeros" if numeros is not None else "filtre", "filtres": filtres or {}},
    )
    await db.commit()
    await db.refresh(lot)
    return lot


async def lire_lot(db: AsyncSession, organisation_id: int, lot_id: int, *, verrou: bool = False) -> TableauReleveLot:
    requete = (
        select(TableauReleveLot).where(TableauReleveLot.id == lot_id, TableauReleveLot.organisation_id == organisation_id)
        .execution_options(populate_existing=True)
    )
    if verrou:
        requete = requete.with_for_update()
    lot = (await db.execute(requete)).scalar_one_or_none()
    if lot is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Envoi groupé introuvable.")
    return lot


async def echecs_du_lot(db: AsyncSession, lot: TableauReleveLot, limite: int = 100) -> list[Any]:
    """Les derniers échecs du lot, réduits à ce que le suivi affiche."""
    return list((await db.execute(
        select(TableauReleve.numero_ordre, TableauReleve.nom, TableauReleve.canal, TableauReleve.destinataire, TableauReleve.erreur)
        .where(TableauReleve.lot_id == lot.id, TableauReleve.statut == "echec")
        .order_by(TableauReleve.id.desc())
        .limit(limite)
    )).all())


async def reprendre_lot(db: AsyncSession, organisation_id: int, lot_id: int) -> TableauReleveLot:
    # Verrou : deux « Reprendre » simultanés ne lancent pas deux traitements du
    # même lot (chaque membre recevrait son relevé deux fois). Le second attend,
    # puis lit un lot « en cours » tout juste relancé.
    lot = await lire_lot(db, organisation_id, lot_id, verrou=True)
    if _statut_effectif(lot) != "interrompu":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cet envoi n'est pas interrompu.")
    lot.statut = "en_cours"
    lot.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(lot)
    return lot


def _compter_membre(lot: TableauReleveLot, statuts: set[str]) -> None:
    """Un membre compte une fois, sous l'issue la plus grave de ses canaux.

    Un échec sur un canal compte en échec, même si l'autre est parti : le bilan
    ne dit pas « succès » quand un canal tombe. Un nouvel envoi à ce membre ne
    repartira que sur le canal manqué.
    """
    if "echec" in statuts:
        lot.echecs += 1
    elif "envoye" in statuts:
        lot.envoyes += 1
    elif "deja_envoye" in statuts:
        lot.deja_envoyes += 1
    else:
        lot.ignores += 1


async def traiter_lot(lot_id: int, organisation_id: int, session_factory=None) -> None:
    """Envoie le lot membre par membre, en arrière-plan. Chaque membre est validé à part :
    un arrêt en cours de route laisse un lot qui se reprend là où il s'est arrêté."""
    from app.core.tenant_context import get_current_tenant_id, set_current_tenant_id

    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    # Une tâche de fond n'hérite pas du contexte tenant de la requête.
    precedent = get_current_tenant_id()
    set_current_tenant_id(organisation_id)
    try:
        async with session_factory() as db:
            lot = await lire_lot(db, organisation_id, lot_id)
            try:
                numeros = list(lot.numeros)
                releves, _ = await releves_selection(db, organisation_id, exercice=lot.exercice, numeros=numeros)
                par_numero = {r.numero_ordre: r for r in releves}
                envois = await _envois_de_l_exercice(db, organisation_id, lot.exercice)
                # Seul un relevé envoyable part, et il porte toujours l'organisation.
                organisation = next((r.organisation for r in releves if r.organisation), "")
                moyens = await _moyens(db, organisation_id, organisation, session_factory)
                voies = _canaux_connus(lot.canaux)
                for index in range(lot.traites, len(numeros)):
                    releve = par_numero.get(numeros[index])
                    if releve is None or not releve.envoyable:
                        # La situation a changé depuis le lancement (sortie, délibération…).
                        lot.ignores += 1
                    else:
                        try:
                            deja = _deja_envoye(envois.get(releve.numero_ordre, []), releve.empreinte)
                            resultats, journal = await _envoyer_releve(
                                db, releve, voies, deja=deja, renvoyer=lot.renvoyer, moyens=moyens,
                                organisation_id=organisation_id, exercice=lot.exercice, user_id=lot.cree_par, lot_id=lot.id,
                            )
                            db.add_all(journal)
                        except Exception:  # noqa: BLE001 — un membre en échec n'arrête pas le lot
                            logger.exception("tableau.releve.lot_membre_failed lot=%s numero=%s", lot_id, numeros[index])
                            # La transaction du membre est perdue ; le lot est relu
                            # (ses compteurs sont validés à chaque membre).
                            await db.rollback()
                            lot = await lire_lot(db, organisation_id, lot_id)
                            resultats = [{"statut": "echec"}]
                        if sa_inspect(lot).expired_attributes:
                            # La file WhatsApp annule sa propre transaction quand son
                            # commit échoue : le lot, expiré, est relu avant d'être compté.
                            lot = await lire_lot(db, organisation_id, lot_id)
                        _compter_membre(lot, {r["statut"] for r in resultats})
                    lot.traites = index + 1
                    lot.updated_at = datetime.now(timezone.utc)
                    await db.commit()
                    if PAUSE_ENTRE_MEMBRES_S:
                        await asyncio.sleep(PAUSE_ENTRE_MEMBRES_S)
                lot.statut = "termine"
                lot.termine_le = datetime.now(timezone.utc)
                lot.updated_at = lot.termine_le
                await record_tableau_audit(
                    db, organisation_id=organisation_id, user_id=lot.cree_par, action="RELEVES_LOT_TERMINE",
                    target_type="lot_releves", target_id=lot.id,
                    status="success" if not lot.echecs else "partial",
                    metadata_json={"envoyes": lot.envoyes, "echecs": lot.echecs,
                                   "deja_envoyes": lot.deja_envoyes, "ignores": lot.ignores},
                )
                await db.commit()
            except Exception:
                logger.exception("tableau.releve.lot_failed lot=%s", lot_id)
                await db.rollback()
                lot = await lire_lot(db, organisation_id, lot_id)
                lot.statut = "interrompu"
                await db.commit()
    finally:
        set_current_tenant_id(precedent)
