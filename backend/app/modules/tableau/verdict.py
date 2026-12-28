"""Moteur de verdict Tableau — En règle / Non en règle / À délibérer.

Les valeurs enregistrées restent INSCRIT / NON INSCRIT / À DÉLIBÉRER (historique,
décisions de commission) ; `libelle_conclusion` donne le libellé affiché.

Pour être en règle (barème `BAREME`, réglable par catégorie et par critère),
il faut remplir les colonnes de situation affichées pour la catégorie :
- Société        : cotisation, chiffre d'affaires déclaré, assurance valide ;
                   en option, associé gérant lui-même en règle
- EC Indépendant : cotisation, formation (NHV), assurance, chiffre d'affaires
- EC Cabinet     : cotisation, formation
- EC Salarié     : cotisation, formation (NHV)
- Stagiaire      : cotisation
Une cotisation partiellement réglée renvoie au conseil (À délibérer) ou rend
non en règle, selon la définition de la catégorie. Une donnée manquante rend
non en règle : sans information, le membre n'a pas démontré qu'il est en règle.

Exemptions de la formation continue :
- Paliers d'ancienneté (`formation_paliers`, réglables) : l'ancienneté tirée du
  N° d'ordre désigne les colonnes du bilan Forco à juger, le minimum par an et
  le cumul exigé. Un palier sans colonne -> formation NON REQUISE.
- Sans palier (liste vide ou N° d'ordre sans année) : inscrit depuis moins de
  N ans ou ancienneté « Nouveau » -> formation NON REQUISE.
- Âge supérieur au seuil réglable -> action configurable (par défaut
  « À DÉLIBÉRER », ou validation directe en INSCRIT selon les réglages).

TOUS les paramètres (seuil d'heures, seuil d'âge, action liée à l'âge, durée
« nouveau membre ») sont réglables via `TableauReglages` — configurables dans
l'application, sans valeur figée dans le code.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .bilan_forco import CLE_MODE, MODE_RETENUES, nombre

# ---- Valeurs par défaut (surchargées par les réglages de l'organisation) ----
DEFAULT_HEURES_FORMATION_MIN = 120.0
DEFAULT_AGE_SEUIL = 60
DEFAULT_AGE_ACTION = "a_deliberer"   # "a_deliberer" | "inscrit" | "aucune"
DEFAULT_NOUVEAU_ANS = 3

# Formation continue selon l'ancienneté (exercice - année du N° d'ordre). Un
# palier vaut pour son ancienneté et au-delà, jusqu'au palier suivant ; il nomme
# les colonnes d'heures validées du bilan Forco qu'il juge. Sans colonne, la
# formation est non applicable. `par_an_min` s'exige de chaque colonne ; `cumul`
# exige de leur somme le minimum d'heures de la catégorie (`heures_min`) ;
# `total_min`, à défaut, un total d'heures fixé pour la ligne (40 h sur 2 ans) :
# une année faible peut alors être compensée par une autre. Le dernier palier
# (« et plus ») exige toujours le minimum de la catégorie.
# Réglable ; une liste vide rend la main à `nouveau_anciennete_ans`.
# Trois années, de la plus ancienne (Hv1) à la plus récente (Hv3).
COLONNES_BILAN_FORCO: tuple[str, ...] = ("Hv1", "Hv2", "Hv3")
# Heures sur lesquelles se vérifie le minimum de chaque année (`par_an_sur`, par
# ligne) : préfixe de leur colonne dans le bilan. Les validées par défaut ; seul
# un autre choix s'enregistre. Le total de plusieurs années reste jugé sur Σ.
SUR_VALIDEES = "validees"
HEURES_JUGEABLES: dict[str, str] = {SUR_VALIDEES: "Hv", "declarees": "Hd", "retenues": "Hr"}
LIBELLES_HEURES: dict[str, str] = {SUR_VALIDEES: "validées", "declarees": "déclarées", "retenues": "retenues"}
# Règlement FORCO 2022 : les anciens doivent le minimum d'heures sur les
# 3 dernières années. C'est la période que nomment les relevés.
PERIODE_FORMATION_ANCIENS_ANS = 3
DEFAULT_FORMATION_PALIERS: list[dict[str, Any]] = [
    {"anciennete": 0, "colonnes": [], "par_an_min": None, "cumul": False, "total_min": None},
    {"anciennete": 1, "colonnes": ["Hv3"], "par_an_min": 20.0, "cumul": False, "total_min": None},
    {"anciennete": 2, "colonnes": ["Hv2", "Hv3"], "par_an_min": 20.0, "cumul": False, "total_min": None},
    {"anciennete": 3, "colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": 20.0, "cumul": True, "total_min": None},
]

# Retour au Tableau après une interruption (omis, démissionnaire, radié, ou
# inactif réactivé) d'au moins `retour_annees_min` années complètes. L'exercice
# du retour prépare le Tableau suivant (exercice X = Tableau X+1) : c'est lui que
# juge la ligne « De retour », à la place de celle de l'ancienneté. Être de retour
# ne met donc pas en règle : il faut ses heures. Ensuite, l'ancienneté se compte
# depuis le retour, et non plus depuis le N° d'ordre. Les trois colonnes restent cochées par défaut :
# c'est à l'utilisateur de juger lesquelles comptent. Règlement FORCO 2022,
# art. 28 : réintégration après 40 h.
DEFAULT_FORMATION_RETOUR: dict[str, Any] = {
    "colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": None, "cumul": False, "total_min": 40.0,
}
DEFAULT_RETOUR_ANNEES_MIN = 1
# Champs de `TableauReglages` calculés au chargement, jamais enregistrés.
CHAMPS_CALCULES: tuple[str, ...] = ("retours",)


def annees_completes(debut: Any, fin: Any) -> int:
    """Années civiles (janvier - décembre) entièrement comprises entre deux dates :
    sortie en mars 2022, retour en octobre 2025 -> 2023 et 2024, soit 2 années."""
    if debut is None or fin is None or fin <= debut:
        return 0
    premiere = debut.year if (debut.month, debut.day) == (1, 1) else debut.year + 1
    return max(0, fin.year - premiere)

# Rétro-compatibilité (constantes lues ailleurs)
HEURES_FORMATION_MIN = DEFAULT_HEURES_FORMATION_MIN
AGE_EXEMPTION = DEFAULT_AGE_SEUIL

# Valeurs enregistrées (inchangées pour l'historique) ; l'interface et les
# exports les affichent par `libelle_conclusion`.
INSCRIT = "INSCRIT"
NON_INSCRIT = "NON INSCRIT"
A_DELIBERER = "À DÉLIBÉRER"

LIBELLES_CONCLUSION = {
    INSCRIT: "En règle",
    NON_INSCRIT: "Non en règle",
    A_DELIBERER: "À délibérer",
}


def libelle_conclusion(conclusion: str | None) -> str | None:
    """« INSCRIT » → « En règle » : ce que lit l'utilisateur."""
    if conclusion is None:
        return None
    return LIBELLES_CONCLUSION.get(str(conclusion).strip().upper(), conclusion)
INCOMPLET = "INCOMPLET"
NON_APPLICABLE = "N/A"

# Critères requis par catégorie. La formation est traitée à part (exemptions).
CATEGORIE_CRITERES: dict[str, list[str]] = {
    "Société": ["cotisation", "assurance", "chiffre_affaires"],
    "SEC": ["cotisation", "assurance", "chiffre_affaires"],
    "EC Cabinet": ["cotisation", "formation"],
    "EC Salarié": ["cotisation", "formation"],
    "EC Indépendant": ["cotisation", "assurance", "chiffre_affaires", "formation"],
    "Stagiaire": [],
}

# Ordre d'affichage des critères (les colonnes du Tableau).
CRITERES: list[str] = ["cotisation", "formation", "assurance", "chiffre_affaires", "gerant"]

# Les colonnes de situation affichées pour chaque catégorie dans la Base du
# Tableau : une condition ne porte que sur l'une d'elles. Les colonnes
# descriptives (NIF, cabinet d'attache) ne jugent personne.
CRITERES_APPLICABLES: dict[str, list[str]] = {
    "Société": ["cotisation", "chiffre_affaires", "assurance", "gerant"],
    "EC Indépendant": ["cotisation", "formation", "assurance", "chiffre_affaires"],
    "EC Cabinet": ["cotisation", "formation"],
    "EC Salarié": ["cotisation", "formation"],
    "Stagiaire": ["cotisation"],
}
CATEGORIES_REGLABLES: list[str] = ["EC Cabinet", "EC Indépendant", "EC Salarié", "Société", "Stagiaire"]

# Ce qu'un critère pèse dans la conclusion, réglable par catégorie :
BLOQUANT = "bloquant"        # un défaut donne NON INSCRIT
A_DELIBERER_MODE = "a_deliberer"  # un défaut donne À DÉLIBÉRER
IGNORE = "ignore"            # le critère n'est pas exigé
MODES = (BLOQUANT, A_DELIBERER_MODE, IGNORE)

# Tranche de formation (« de … à … heures »), sous le minimum : ce qu'elle décide
# pour un membre dont le NHV y tombe. « inscrit » = délibérer en règle ;
# « aucune » = la tranche est sans effet, le « sinon » du critère s'applique.
TRANCHE_ACTIONS = ("a_deliberer", "inscrit", "non_inscrit", "aucune")

_LIBELLE_CRITERE = {
    "cotisation": "cotisation non réglée",
    "assurance": "assurance non valide",
    "chiffre_affaires": "chiffre d'affaires non déclaré",
}

_LIBELLE_MANQUANT = {
    "cotisation": "cotisation non renseignée",
    "assurance": "assurance non renseignée",
    "chiffre_affaires": "chiffre d'affaires non renseigné",
}

# Barème : chaque colonne de situation de la catégorie est bloquante. Tout est
# réglable (bloquant, à délibérer, non exigé) dans les règles de délibération.
BAREME: dict[str, dict[str, str]] = {
    categorie: {critere: "bloquant" for critere in criteres}
    for categorie, criteres in CRITERES_APPLICABLES.items()
}
# Le sort du gérant ne pèse sur la société que si le conseil le décide.
BAREME["Société"]["gerant"] = "ignore"


@dataclass
class TableauReglages:
    """Paramètres de délibération, réglables par organisation/exercice."""
    heures_formation_min: float = DEFAULT_HEURES_FORMATION_MIN
    age_seuil: int = DEFAULT_AGE_SEUIL          # ex. 50, 60, 99...
    age_action: str = DEFAULT_AGE_ACTION        # que faire au-delà du seuil d'âge
    age_conclusion_label: str = INSCRIT         # libellé si age_action == "inscrit"
    nouveau_anciennete_ans: int = DEFAULT_NOUVEAU_ANS
    # active/désactive l'exemption « nouveau membre »
    exempter_nouveaux: bool = True
    # Écarts au barème par catégorie : {"EC Salarié": {"formation": "a_deliberer"}}.
    # Une case absente garde le barème de `CATEGORIE_CRITERES`.
    criteres_par_categorie: dict[str, dict[str, str]] = field(default_factory=dict)
    # Ce que veut dire chaque condition, par catégorie (voir `DEFINITIONS`) :
    # {"EC Cabinet": {"heures_formation_min": 60, "cotisation_arrieres": False}}.
    definitions_par_categorie: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Unité opérationnelle dont le relevé de situation cite la qualité du membre
    # (« Trésorière du Conseil Provincial ») ; 0 = par défaut, l'unité Conseil.
    unite_releve_service_id: int = 0
    # Exigence de formation par ancienneté (voir `DEFAULT_FORMATION_PALIERS`).
    formation_paliers: list[dict[str, Any]] = field(default_factory=lambda: [dict(p) for p in DEFAULT_FORMATION_PALIERS])
    # Exigence de l'exercice du retour (voir `DEFAULT_FORMATION_RETOUR`).
    formation_retour: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_FORMATION_RETOUR))
    # Interruption minimale, en années civiles complètes, pour être « de retour ».
    retour_annees_min: int = DEFAULT_RETOUR_ANNEES_MIN
    # Postes de recette qui portent la cotisation, par exercice budgétaire :
    # {"2026": ["I.3.1", "I.3.5"]}. Les codes changent d'un budget à l'autre.
    postes_cotisation: dict[str, list[str]] = field(default_factory=dict)
    # Année de retour par N° d'ordre normalisé, lue des sorties et des statuts au
    # chargement (`service.reglages_conseil`) ; jamais enregistrée avec les réglages.
    retours: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "TableauReglages":
        if not data:
            return cls()
        allowed = {f.name for f in cls.__dataclass_fields__.values()} - set(CHAMPS_CALCULES)
        valeurs = {k: v for k, v in data.items() if k in allowed and v is not None}
        valeurs["criteres_par_categorie"] = _criteres_valides(valeurs.get("criteres_par_categorie"))
        valeurs["definitions_par_categorie"] = _definitions_valides(valeurs.get("definitions_par_categorie"))
        if "formation_paliers" in valeurs:
            valeurs["formation_paliers"] = _paliers_valides(valeurs["formation_paliers"])
        if "formation_retour" in valeurs:
            valeurs["formation_retour"] = _palier_retour_valide(valeurs["formation_retour"])
        valeurs["postes_cotisation"] = _postes_cotisation_valides(valeurs.get("postes_cotisation"))
        if "retour_annees_min" in valeurs:
            annees = valeurs["retour_annees_min"]
            valeurs["retour_annees_min"] = (
                annees if isinstance(annees, int) and not isinstance(annees, bool) and 1 <= annees <= 20
                else DEFAULT_RETOUR_ANNEES_MIN
            )
        return cls(**valeurs)

    def a_enregistrer(self) -> dict[str, Any]:
        """Les réglages tels qu'ils s'enregistrent et s'affichent, sans ce qui se calcule."""
        return {k: v for k, v in self.__dict__.items() if k not in CHAMPS_CALCULES}

    def annee_retour(self, numero_ordre: str | None, exercice_annee: int | None) -> int | None:
        """L'année du retour au Tableau qui vaut pour l'exercice ; None sans retour (ou retour postérieur)."""
        if exercice_annee is None:
            return None
        retour = self.retours.get("".join(str(numero_ordre or "").upper().split()))
        return retour if retour is not None and retour <= exercice_annee else None

    def palier_formation(self, numero_ordre: str | None, exercice_annee: int | None) -> dict[str, Any] | None:
        """Le palier de l'ancienneté du membre ; None si elle est inconnue ou sans palier.

        De retour au Tableau, l'exercice du retour relève de la ligne « De retour » :
        il prépare le Tableau suivant, pour lequel le membre doit avoir ses heures.
        Ensuite, l'ancienneté se compte depuis l'année du retour.
        """
        retour = self.annee_retour(numero_ordre, exercice_annee)
        if retour is not None:
            anciennete = exercice_annee - retour
            if anciennete == 0:
                return self.formation_retour
        else:
            annee = annee_ordre(numero_ordre)
            if annee is None or exercice_annee is None:
                return None
            anciennete = exercice_annee - annee
        atteints = [p for p in self.formation_paliers if p["anciennete"] <= anciennete]
        return atteints[-1] if atteints and anciennete >= 0 else None

    def total_palier(self, palier: dict[str, Any], categorie: str | None) -> float | None:
        """Total exigé de la somme des colonnes : le minimum de la catégorie, ou celui de la ligne."""
        if palier.get("cumul"):
            return self.heures_min(categorie)
        total = palier.get("total_min")
        return float(total) if total is not None else None

    def minimum_palier(self, palier: dict[str, Any], categorie: str | None) -> float:
        """Heures qu'il faut au moins pour satisfaire le palier, toutes colonnes réunies."""
        par_an = float(palier.get("par_an_min") or 0) * len(palier["colonnes"])
        return max(self.total_palier(palier, categorie) or 0.0, par_an)

    def seuil_formation(self, dossier: dict[str, Any], exercice_annee: int | None) -> float:
        """Le minimum d'heures opposable à ce membre : celui de son palier, sinon de sa catégorie."""
        palier = self.palier_formation(dossier.get("numero_ordre"), exercice_annee)
        if palier and palier["colonnes"]:
            return self.minimum_palier(palier, dossier.get("categorie"))
        return self.heures_min(dossier.get("categorie"))

    def _definition(self, categorie: str | None, cle: str) -> Any:
        categorie = "Société" if categorie == "SEC" else (categorie or "")
        valeur = self.definitions_par_categorie.get(categorie, {}).get(cle)
        return DEFINITIONS[cle] if valeur is None else valeur

    def heures_min(self, categorie: str | None) -> float:
        """Minimum d'heures (NHV) de la catégorie ; à défaut, le minimum général."""
        propre = self.definitions_par_categorie.get("Société" if categorie == "SEC" else (categorie or ""), {}).get("heures_formation_min")
        return float(propre) if propre is not None else float(self.heures_formation_min)

    def libelle_heures_min(self) -> str:
        """« 120 h », ou le détail quand une catégorie a son propre minimum."""
        def h(valeur: float) -> str:
            return f"{int(valeur) if float(valeur).is_integer() else valeur} h"
        soumises = [c for c, crit in CRITERES_APPLICABLES.items() if "formation" in crit]
        minima = {c: self.heures_min(c) for c in soumises}
        if len(set(minima.values())) <= 1:
            return h(next(iter(minima.values()), self.heures_formation_min))
        return " · ".join(f"{c} {h(v)}" for c, v in minima.items())

    def cotisation_arrieres(self, categorie: str | None) -> bool:
        """Les arriérés de cotisation doivent-ils être soldés pour être en règle ?"""
        return bool(self._definition(categorie, "cotisation_arrieres"))

    def cotisation_penalites(self, categorie: str | None) -> bool:
        """Les pénalités dues doivent-elles être soldées pour être en règle ?"""
        return bool(self._definition(categorie, "cotisation_penalites"))

    def cotisation_partielle(self, categorie: str | None) -> str:
        """Ce que donne une cotisation commencée mais pas soldée : a_deliberer ou bloquant."""
        return str(self._definition(categorie, "cotisation_partielle"))

    def tranche_formation(self, categorie: str | None) -> tuple[float, float | None, str] | None:
        """(de, à, action) de la tranche d'heures sous le minimum ; None si elle ne compte pas.

        Sans « de », pas de tranche. Sans « à », elle va jusqu'au minimum (exclu).
        """
        de = self._definition(categorie, "formation_tranche_de")
        action = str(self._definition(categorie, "formation_tranche_action"))
        if de is None or action == "aucune":
            return None
        a = self._definition(categorie, "formation_tranche_a")
        return float(de), (float(a) if a is not None else None), action


# Définitions par défaut des conditions ; `heures_formation_min` absent = minimum général.
DEFINITIONS: dict[str, Any] = {
    "heures_formation_min": None,
    "cotisation_arrieres": True,
    # Des pénalités encore dues rendent non en règle (Art. 12 du RI) ; réglable.
    "cotisation_penalites": True,
    "cotisation_partielle": "a_deliberer",
    # Tranche d'heures (NHV) sous le minimum, avec sa conclusion (`TRANCHE_ACTIONS`) :
    # « de 80 à 119 h : à délibérer ». Sans « de », la tranche ne compte pas.
    "formation_tranche_de": None,
    "formation_tranche_a": None,
    "formation_tranche_action": "a_deliberer",
    # Date (AAAA-MM-JJ) jusqu'à laquelle l'assurance doit au moins couvrir ;
    # absente = la date de situation du fichier analysé.
    "assurance_fin_min": None,
    # Date (AAAA-MM-JJ) à partir de laquelle une déclaration de chiffre d'affaires
    # compte ; absente = toute déclaration de l'exercice (pas de condition de date).
    "ca_declaration_min": None,
}


def _exigence_lue(brut: dict[str, Any]) -> dict[str, Any]:
    """Colonnes, minimum annuel, cumul et total d'une ligne de formation, valeurs plausibles."""
    def heures(valeur: Any) -> float | None:
        if isinstance(valeur, (int, float)) and not isinstance(valeur, bool) and 0 < valeur <= 10_000:
            return float(valeur)
        return None

    choisies = brut.get("colonnes") if isinstance(brut.get("colonnes"), list) else []
    colonnes = [c for c in COLONNES_BILAN_FORCO if c in choisies]
    cumul = bool(colonnes) and brut.get("cumul") is True
    par_an = heures(brut.get("par_an_min")) if colonnes else None
    sur = brut.get("par_an_sur")
    autre_choix = par_an is not None and isinstance(sur, str) and sur in HEURES_JUGEABLES and sur != SUR_VALIDEES
    return {
        "colonnes": colonnes,
        "par_an_min": par_an,
        **({"par_an_sur": sur} if autre_choix else {}),
        "cumul": cumul,
        # Un total propre à la ligne ; le minimum de la catégorie, s'il est exigé, le remplace.
        "total_min": heures(brut.get("total_min")) if colonnes and not cumul else None,
    }


def _palier_retour_valide(data: Any) -> dict[str, Any]:
    """La ligne « De retour » ; illisible, celle par défaut."""
    if not isinstance(data, dict):
        return dict(DEFAULT_FORMATION_RETOUR)
    return _exigence_lue(data)


def _postes_cotisation_valides(data: Any) -> dict[str, list[str]]:
    """Codes de poste par exercice, sans doublon ; un exercice sans poste disparaît."""
    postes: dict[str, list[str]] = {}
    for annee, codes in (data.items() if isinstance(data, dict) else ()):
        if not re.fullmatch(r"20\d{2}", str(annee)) or not isinstance(codes, list):
            continue
        propres = {c.strip().upper() for c in codes if isinstance(c, str) and c.strip()}
        if propres:
            postes[str(annee)] = sorted(propres)
    return postes


def _paliers_valides(data: Any) -> list[dict[str, Any]]:
    """Paliers lisibles, un par ancienneté, du plus jeune au plus ancien."""
    paliers: dict[int, dict[str, Any]] = {}
    for brut in data if isinstance(data, list) else []:
        if not isinstance(brut, dict):
            continue
        anciennete = brut.get("anciennete")
        if not isinstance(anciennete, int) or isinstance(anciennete, bool) or not 0 <= anciennete <= 100:
            continue
        paliers[anciennete] = {"anciennete": anciennete, **_exigence_lue(brut)}
    tries = [paliers[a] for a in sorted(paliers)]
    # Le minimum de « Conditions pour être en règle » vaut pour les anciens : la
    # dernière ligne (« et plus ») l'exige toujours, case cochée ou non.
    if tries and tries[-1]["colonnes"]:
        tries[-1]["cumul"] = True
        tries[-1]["total_min"] = None
    return tries


def _definitions_valides(data: Any) -> dict[str, dict[str, Any]]:
    """Catégories connues, valeurs plausibles ; seuls les écarts aux défauts sont gardés."""
    if not isinstance(data, dict):
        return {}
    resultat: dict[str, dict[str, Any]] = {}
    for categorie, valeurs in data.items():
        categorie = "Société" if categorie == "SEC" else categorie
        if categorie not in CATEGORIES_REGLABLES or not isinstance(valeurs, dict):
            continue
        propres: dict[str, Any] = {}
        heures = valeurs.get("heures_formation_min")
        if isinstance(heures, (int, float)) and not isinstance(heures, bool) and 0 <= heures <= 10_000:
            if "formation" in CRITERES_APPLICABLES.get(categorie, []):
                propres["heures_formation_min"] = float(heures)
        if isinstance(valeurs.get("cotisation_arrieres"), bool) and valeurs["cotisation_arrieres"] != DEFINITIONS["cotisation_arrieres"]:
            propres["cotisation_arrieres"] = valeurs["cotisation_arrieres"]
        if isinstance(valeurs.get("cotisation_penalites"), bool) and valeurs["cotisation_penalites"] != DEFINITIONS["cotisation_penalites"]:
            propres["cotisation_penalites"] = valeurs["cotisation_penalites"]
        if valeurs.get("cotisation_partielle") in (BLOQUANT, A_DELIBERER_MODE) and valeurs["cotisation_partielle"] != DEFINITIONS["cotisation_partielle"]:
            propres["cotisation_partielle"] = valeurs["cotisation_partielle"]
        if "formation" in CRITERES_APPLICABLES.get(categorie, []):
            def heures_ok(valeur: Any) -> bool:
                return isinstance(valeur, (int, float)) and not isinstance(valeur, bool) and 0 <= valeur <= 10_000
            de, a = valeurs.get("formation_tranche_de"), valeurs.get("formation_tranche_a")
            if heures_ok(de):
                propres["formation_tranche_de"] = float(de)
                # Une borne haute sous la borne basse ne veut rien dire : jusqu'au minimum.
                if heures_ok(a) and a >= de:
                    propres["formation_tranche_a"] = float(a)
            action = valeurs.get("formation_tranche_action")
            if action in TRANCHE_ACTIONS and action != DEFINITIONS["formation_tranche_action"]:
                propres["formation_tranche_action"] = action
        if "assurance" in CRITERES_APPLICABLES.get(categorie, []) and valeurs.get("assurance_fin_min"):
            try:
                from datetime import date as _date

                propres["assurance_fin_min"] = _date.fromisoformat(str(valeurs["assurance_fin_min"])).isoformat()
            except ValueError:
                pass  # date illisible : la date de situation reste la référence
        if "chiffre_affaires" in CRITERES_APPLICABLES.get(categorie, []) and valeurs.get("ca_declaration_min"):
            try:
                from datetime import date as _date

                propres["ca_declaration_min"] = _date.fromisoformat(str(valeurs["ca_declaration_min"])).isoformat()
            except ValueError:
                pass  # date illisible : pas de condition de date
        if propres:
            resultat[categorie] = propres
    return resultat


def assurance_valide(
    categorie: str | None,
    couverture: dict[str, Any] | None,
    valeur_import: bool | None,
    reglages: "TableauReglages | None" = None,
    *,
    date_situation: Any = None,
) -> bool | None:
    """L'assurance couvre-t-elle au moins jusqu'à la date minimale de la catégorie ?

    `couverture` : {"souscrit", "debut", "fin"} tirée des déclarations
    d'assurance. Sans déclaration, la valeur de l'import décide. Sans date
    minimale réglée, la date de situation du fichier sert de minimum.
    """
    from datetime import date as _date

    reglages = reglages or TableauReglages()
    if not couverture:
        return valeur_import
    if couverture.get("souscrit") is False:
        return False
    brut = reglages._definition(categorie, "assurance_fin_min")
    minimum = _date.fromisoformat(brut) if brut else (date_situation if isinstance(date_situation, _date) else None)
    fin = couverture.get("fin")
    if minimum is None or fin is None:
        # Rien à comparer : la souscription déclarée fait foi.
        return couverture.get("souscrit") if couverture.get("souscrit") is not None else valeur_import
    return fin >= minimum


def ca_declare(
    categorie: str | None,
    declarations: list[tuple[bool, Any]] | None,
    reglages: "TableauReglages | None" = None,
) -> bool | None:
    """Le chiffre d'affaires est-il déclaré, selon la date réglée pour la catégorie ?

    `declarations` : (ca_present, date de la déclaration) pour chaque déclaration
    de l'exercice. Sans date réglée, une déclaration suffit, quelle que soit sa
    date. Avec une date, seule compte une déclaration faite ce jour-là ou après ;
    une déclaration sans date ne permet pas de trancher (None : à délibérer).
    """
    from datetime import date as _date

    if not declarations:
        return None
    reglages = reglages or TableauReglages()
    brut = reglages._definition(categorie, "ca_declaration_min")
    presentes = [quand for present, quand in declarations if present]
    if not brut:
        return bool(presentes)
    minimum = _date.fromisoformat(brut)
    if any(isinstance(quand, _date) and quand >= minimum for quand in presentes):
        return True
    if any(quand is None for quand in presentes):
        return None
    return False


def etat_formation(dossier: dict[str, Any], exercice_annee: int | None, reglages: "TableauReglages | None" = None) -> str:
    """« atteint », « insuffisant », « non_requis » (catégorie ou nouveau membre) ou « inconnu »."""
    reglages = reglages or TableauReglages()
    if "formation" not in (criteres_requis(dossier.get("categorie"), reglages) or []):
        return "non_requis"
    nouveau = est_nouveau(dossier, exercice_annee, reglages)
    if nouveau:
        return "non_requis"
    valeur = _formation_ok(dossier, nouveau, reglages, exercice_annee)
    return "inconnu" if valeur is None else ("atteint" if valeur else "insuffisant")


def etat_cotisation(
    categorie: str | None,
    notes: dict[str, Any] | None,
    valeur_import: bool | None,
    reglages: "TableauReglages | None" = None,
    *,
    penalites: bool = True,
) -> str | None:
    """« payee », « partielle », « non_payee » ou None, selon la définition de la catégorie.

    Les notes de débit font foi quand le membre en a : la cotisation de N doit
    être soldée et, si la catégorie l'exige, les arriérés de cotisation aussi.
    Sans note, la valeur de l'import (Oui/Non) décide.

    Si la catégorie compte les pénalités (par défaut), des pénalités encore dues
    (Art. 12 du RI) rendent le membre non en règle, cotisation soldée ou non :
    « non_payee », jamais « partielle », qui renverrait au conseil. Celles de N
    comptent toujours, les antérieures avec les arriérés.
    `penalites=False` dit où en est la cotisation seule (le motif du relevé).
    """
    reglages = reglages or TableauReglages()
    if not notes:
        return None if valeur_import is None else ("payee" if valeur_import else "non_payee")
    if notes.get("attestee"):
        # La comptabilité atteste le paiement (régularisation antérieure, banque
        # pas encore saisie en caisse) : la cotisation est réglée, arriérés compris.
        return "payee"
    from decimal import Decimal

    def nombre(cle: str) -> Decimal:
        return Decimal(str(notes.get(cle) or 0))

    avec_arrieres = reglages.cotisation_arrieres(categorie)
    if penalites and reglages.cotisation_penalites(categorie) and penalites_dues(notes, avec_arrieres):
        return "non_payee"
    du = nombre("du_n") + (nombre("du_anterieur") if avec_arrieres else 0)
    reste = nombre("reste_n") + (nombre("reste_anterieur") if avec_arrieres else 0)
    if du <= 0:
        # Rien d'exigible selon cette définition (ex. seuls des arriérés, non comptés).
        return "payee"
    if reste <= 0:
        return "payee"
    return "partielle" if reste < du else "non_payee"


def penalites_dues(notes: dict[str, Any] | None, avec_arrieres: bool = True) -> bool | None:
    """Reste-t-il des pénalités à payer selon les notes de débit ? None quand on ne sait pas."""
    if not notes or notes.get("attestee"):
        return None if not notes else False
    if notes.get("reste_penalites_n") is None:
        return None
    from decimal import Decimal, InvalidOperation

    try:
        reste = Decimal(str(notes.get("reste_penalites_n") or 0))
        if avec_arrieres:
            reste += Decimal(str(notes.get("reste_penalites_anterieures") or 0))
    except InvalidOperation:
        return None
    return reste > 0


def _criteres_valides(data: Any) -> dict[str, dict[str, str]]:
    """Ne garde que des catégories, critères et modes connus — et seulement les écarts au barème."""
    if not isinstance(data, dict):
        return {}
    resultat: dict[str, dict[str, str]] = {}
    for categorie, regles in data.items():
        categorie = "Société" if categorie == "SEC" else categorie
        if categorie not in CATEGORIES_REGLABLES or not isinstance(regles, dict):
            continue
        defaut = bareme_categorie(categorie)
        ecarts = {
            critere: mode
            for critere, mode in regles.items()
            if critere in defaut and mode in MODES and mode != defaut[critere]
        }
        if ecarts:
            resultat[categorie] = ecarts
    return resultat


def bareme_categorie(categorie: str) -> dict[str, str]:
    """Le barème d'origine, limité aux colonnes de la catégorie (voir `CRITERES_APPLICABLES`)."""
    categorie = "Société" if categorie == "SEC" else categorie
    bareme = BAREME.get(categorie, {})
    return {critere: bareme.get(critere, IGNORE) for critere in CRITERES_APPLICABLES.get(categorie, [])}


def regles_categorie(categorie: str | None, reglages: "TableauReglages | None" = None) -> dict[str, str] | None:
    """Le mode de chaque critère pour cette catégorie, réglages compris. None si catégorie inconnue."""
    categorie = "Société" if categorie == "SEC" else (categorie or "")
    if categorie not in CATEGORIE_CRITERES:
        return None
    regles = bareme_categorie(categorie)
    if reglages is not None:
        regles.update(reglages.criteres_par_categorie.get(categorie, {}))
    return regles


def criteres_requis(categorie: str | None, reglages: "TableauReglages | None" = None) -> list[str] | None:
    """Les critères exigés (bloquants ou à délibérer), dans l'ordre des colonnes."""
    regles = regles_categorie(categorie, reglages)
    if regles is None:
        return None
    return [critere for critere in CRITERES if regles.get(critere, IGNORE) != IGNORE]


def annee_ordre(numero_ordre: str | None) -> int | None:
    """Extrait l'année d'inscription du N° d'ordre (ex. EC/25.00604 -> 2025)."""
    if not numero_ordre:
        return None
    m = re.search(r"/(\d{2})\.", str(numero_ordre))
    if m:
        return 2000 + int(m.group(1))
    return None


ANCIENNETE_A_VERIFIER = "À vérifier"


def annee_tableau(exercice: Any) -> str:
    """L'année du Tableau publié que prépare l'exercice : les données de l'exercice X
    désignent ceux qui seront publiés au Tableau X+1 (exercice 2026 -> Tableau 2027)."""
    m = re.search(r"(?:19|20)\d{2}", str(exercice or ""))
    return str(int(m.group(0)) + 1) if m else str(exercice or "")


def libelle_anciennete(numero_ordre: str | None, exercice_annee: int | None) -> str | None:
    """« Nouveau » si inscrit l'année de l'exercice traité, « Ancien » si avant.

    L'année de référence est celle de l'exercice, jamais une date figée : à
    l'exercice suivant, les inscrits de cette année deviennent des anciens. Ne pas
    confondre avec `est_nouveau`, qui décide de l'exemption de formation selon le
    réglage `nouveau_anciennete_ans`.
    """
    annee = annee_ordre(numero_ordre)
    if annee is None or exercice_annee is None:
        return None
    if annee > exercice_annee:
        # Personne n'est inscrit après l'exercice traité : numéro provisoire ou erroné.
        return ANCIENNETE_A_VERIFIER
    return "Nouveau" if annee == exercice_annee else "Ancien"


def est_nouveau(dossier: dict[str, Any], exercice_annee: int | None,
                reglages: "TableauReglages | None" = None) -> bool:
    reglages = reglages or TableauReglages()
    if not reglages.exempter_nouveaux:
        return False
    palier = reglages.palier_formation(dossier.get("numero_ordre"), exercice_annee)
    if palier is not None:
        # Le palier de son ancienneté décide : sans colonne à juger, non applicable.
        return not palier["colonnes"]
    anciennete = str(dossier.get("anciennete") or "").strip().lower()
    if "nouveau" in anciennete:
        return True
    if exercice_annee is not None:
        an = annee_ordre(dossier.get("numero_ordre"))
        if an is not None and exercice_annee - (reglages.nouveau_anciennete_ans - 1) <= an <= exercice_annee:
            return True
    return False


def _heures_colonne(valeur: Any) -> float:
    """Une cellule du bilan Forco en heures ; vide ou illisible = aucune heure validée."""
    try:
        return float(str(valeur).strip().replace(",", "."))
    except (TypeError, ValueError):
        return 0.0


def heures_du_minimum(palier: dict[str, Any], bilan: dict[str, Any]) -> str:
    """Les heures sur lesquelles se vérifie le minimum annuel de ce membre : celles
    que choisit la ligne, ou les validées quand son bilan ne donne pas les autres
    (retenues absentes du mode 1, déclarées non renseignées)."""
    sur = palier.get("par_an_sur") or SUR_VALIDEES
    if sur == "retenues":
        return sur if bilan.get(CLE_MODE) == MODE_RETENUES else SUR_VALIDEES
    if sur == "declarees" and all(nombre(bilan.get(f"Hd{c[-1]}")) is None for c in COLONNES_BILAN_FORCO):
        return SUR_VALIDEES
    return sur


def heures_jugees_par_an(palier: dict[str, Any], bilan: dict[str, Any]) -> list[float]:
    """Les heures de chaque année jugée, face au minimum annuel."""
    prefixe = HEURES_JUGEABLES[heures_du_minimum(palier, bilan)]
    return [_heures_colonne(bilan.get(f"{prefixe}{colonne[-1]}")) for colonne in palier["colonnes"]]


def _formation_ok(dossier: dict[str, Any], nouveau: bool, reglages: TableauReglages,
                  exercice_annee: int | None = None) -> bool | None:
    """True = satisfaite/exemptée, False = insuffisante, None = inconnu.

    `heures_bilan` : la ligne du membre dans le bilan Forco ({"Hv2": 40, ...}).
    Le palier de son ancienneté y juge chaque année puis leur cumul. Sans
    bilan, le NHV global se compare au minimum du palier.
    """
    if nouveau:
        return True
    categorie = dossier.get("categorie")
    palier = reglages.palier_formation(dossier.get("numero_ordre"), exercice_annee)
    palier = palier if palier and palier["colonnes"] else None
    bilan = dossier.get("heures_bilan")
    if palier and isinstance(bilan, dict):
        if palier["par_an_min"] is not None and min(heures_jugees_par_an(palier, bilan)) < palier["par_an_min"]:
            return False
        total = reglages.total_palier(palier, categorie)
        return total is None or _total_bilan(dossier, palier, bilan) >= total
    heures = dossier.get("heures_forco")
    if heures is not None:
        minimum = reglages.minimum_palier(palier, categorie) if palier else reglages.heures_min(categorie)
        return float(heures) >= minimum
    hf = dossier.get("hformation")
    return hf if hf is not None else None


def _total_bilan(dossier: dict[str, Any], palier: dict[str, Any], bilan: dict[str, Any]) -> float:
    """Le total jugé : Σ du bilan (le NHV, tel qu'importé) dès que le palier juge
    plusieurs années ; une seule année, les heures que juge son minimum (les deux se
    confondent). Sans Σ, la somme des heures validées."""
    nhv = dossier.get("heures_forco")
    if len(palier["colonnes"]) == 1:
        return heures_jugees_par_an(palier, bilan)[0]
    if nhv is not None:
        return float(nhv)
    return sum(_heures_colonne(bilan.get(colonne)) for colonne in palier["colonnes"])


def _heures_formation(dossier: dict[str, Any], palier: dict[str, Any] | None) -> float | None:
    """Les heures que juge le minimum : le total du palier (voir `_total_bilan`), sinon le NHV."""
    bilan = dossier.get("heures_bilan")
    if palier and palier["colonnes"] and isinstance(bilan, dict):
        return _total_bilan(dossier, palier, bilan)
    heures = dossier.get("heures_forco")
    return float(heures) if heures is not None else None


def _h(valeur: float) -> str:
    return f"{int(valeur) if float(valeur).is_integer() else valeur} h"


def _dans_tranche(dossier: dict[str, Any], exercice_annee: int | None,
                  reglages: TableauReglages) -> tuple[str, str] | None:
    """(conclusion, motif) de la tranche « de … à … heures » où tombe un NHV sous le minimum."""
    tranche = reglages.tranche_formation(dossier.get("categorie"))
    if tranche is None:
        return None
    heures = _heures_formation(dossier, reglages.palier_formation(dossier.get("numero_ordre"), exercice_annee))
    if heures is None:
        return None
    minimum = reglages.seuil_formation(dossier, exercice_annee)
    de, a, action = tranche
    if not (heures >= de and (heures <= a if a is not None else heures < minimum)):
        return None
    bornes = f"{_h(de)} à {_h(a)}" if a is not None else f"{_h(de)} au minimum"
    return action, f"NHV {_h(heures)}, sous les {_h(minimum)} requises, dans la tranche {bornes}"


def tranche_formation_membre(dossier: dict[str, Any], exercice_annee: int | None,
                             reglages: "TableauReglages | None" = None) -> str | None:
    """La conclusion de la tranche (a_deliberer, inscrit, non_inscrit) si le NHV,
    insuffisant, y tombe ; None sinon. Sert à colorer le NHV comme il est jugé."""
    reglages = reglages or TableauReglages()
    if etat_formation(dossier, exercice_annee, reglages) != "insuffisant":
        return None
    trouvee = _dans_tranche(dossier, exercice_annee, reglages)
    return trouvee[0] if trouvee else None


def libelle_palier(palier: dict[str, Any], reglages: TableauReglages, categorie: str | None,
                   bilan: dict[str, Any]) -> str:
    """« 20 h par an, 120 h sur 3 ans » : ce que le palier exige, en clair. Les heures
    du minimum annuel ne sont nommées que si ce ne sont pas les validées."""
    sur = heures_du_minimum(palier, bilan)
    nature = "" if sur == SUR_VALIDEES else f" {LIBELLES_HEURES[sur]}"
    def h(valeur: float) -> str:
        return f"{int(valeur) if float(valeur).is_integer() else valeur} h"
    annees = len(palier["colonnes"])
    total = reglages.total_palier(palier, categorie)
    if annees == 1 and total is not None:
        # Une seule année : minimum annuel et total se confondent, le plus exigeant compte.
        return f"{h(max(total, float(palier['par_an_min'] or 0)))}{nature} sur 1 an"
    morceaux = []
    if palier["par_an_min"] is not None:
        morceaux.append(f"{h(palier['par_an_min'])}{nature} par an")
    if total is not None:
        morceaux.append(f"{h(total)} sur {annees} an{'s' if annees > 1 else ''}")
    return ", ".join(morceaux)


def _critere_ok(nom: str, dossier: dict[str, Any], nouveau: bool, reglages: TableauReglages,
                exercice_annee: int | None = None) -> bool | None:
    if nom == "cotisation":
        return dossier.get("cotisation_payee")
    if nom == "assurance":
        return dossier.get("assurance")
    if nom == "chiffre_affaires":
        return dossier.get("chiffre_affaires")
    if nom == "gerant":
        return {"en_regle": True, "non_en_regle": False}.get((dossier.get("gerant_situation") or {}).get("etat"))
    if nom == "formation":
        return _formation_ok(dossier, nouveau, reglages, exercice_annee)
    return None


def evaluer(dossier: dict[str, Any], exercice_annee: int | None = None,
            reglages: "TableauReglages | None" = None) -> dict[str, Any]:
    """Retourne {conclusion, motif, exemptions} pour un dossier.

    `dossier` attend : categorie, numero_ordre, cotisation_payee (bool),
    assurance (bool), chiffre_affaires (bool), heures_forco (float),
    hformation (bool|None), anciennete (str), age (int|None).
    """
    reglages = reglages or TableauReglages()
    categorie = dossier.get("categorie") or "Inconnu"
    regles = regles_categorie(categorie, reglages)
    criteres = criteres_requis(categorie, reglages)
    if criteres is None or regles is None:
        return {"conclusion": A_DELIBERER, "motif": f"Catégorie non reconnue : {categorie}", "exemptions": []}
    if not criteres:
        return {"conclusion": NON_APPLICABLE, "motif": "Section sans critère automatique", "exemptions": []}

    nouveau = est_nouveau(dossier, exercice_annee, reglages)
    age = dossier.get("age")
    exemptions: list[str] = []
    palier = reglages.palier_formation(dossier.get("numero_ordre"), exercice_annee)
    retour = reglages.annee_retour(dossier.get("numero_ordre"), exercice_annee)
    if nouveau and retour is not None:
        exemptions.append(f"de retour au Tableau en {retour} : formation non requise")
    elif nouveau and palier is not None:
        exemptions.append("nouveau membre : formation non requise")
    elif nouveau:
        exemptions.append(f"nouveau membre (< {reglages.nouveau_anciennete_ans} ans) : formation non requise")

    motifs_echec: list[str] = []
    motifs_a_deliberer: list[str] = []
    motifs_manquants: list[str] = []
    formation_insuffisante = False
    # Formation sous le minimum mais dans la tranche « délibérer en règle ».
    formation_deliberee: str | None = None

    for critere in criteres:
        valeur = _critere_ok(critere, dossier, nouveau, reglages, exercice_annee)
        if critere == "gerant":
            # Sans rapprochement fourni par l'appelant, la condition ne se juge pas.
            gerant = dossier.get("gerant_situation")
            if gerant and valeur is not True:
                # Non en règle : le mode réglé. À délibérer, ou introuvable (un nom mal
                # écrit ne condamne pas la société) : le conseil tranche.
                bloque = valeur is False and regles[critere] == BLOQUANT
                (motifs_echec if bloque else motifs_a_deliberer).append(gerant["libelle"])
        elif critere == "formation":
            if valeur is False:
                formation_insuffisante = True
            elif valeur is None:
                motifs_manquants.append("heures de formation non renseignées")
        elif critere == "cotisation" and valeur is False and dossier.get("cotisation_partielle"):
            # Un membre qui a commencé à payer : la définition de la catégorie dit
            # s'il revient au conseil (par défaut) ou s'il n'est pas en règle.
            cible = motifs_echec if reglages.cotisation_partielle(categorie) == BLOQUANT else motifs_a_deliberer
            cible.append("cotisation partiellement réglée")
        else:
            if valeur is False:
                cible = motifs_a_deliberer if regles[critere] == A_DELIBERER_MODE else motifs_echec
                cible.append(_LIBELLE_CRITERE[critere])
            elif valeur is None:
                motifs_manquants.append(_LIBELLE_MANQUANT.get(critere, _LIBELLE_CRITERE[critere]))

    # 1) Échec « dur » (cotisation, assurance, CA) ou donnée manquante -> NON INSCRIT.
    # Pas d'information vaut non en règle : le motif dit laquelle manque.
    if motifs_echec or motifs_manquants:
        motifs = list(motifs_echec)
        if motifs_manquants:
            motifs.append("Données manquantes : " + " ; ".join(motifs_manquants))
        return {"conclusion": NON_INSCRIT, "motif": " ; ".join(motifs), "exemptions": exemptions}

    # 2) Formation insuffisante : exemption d'âge réglable, sinon NON INSCRIT
    if formation_insuffisante:
        depasse_age = age is not None and reglages.age_seuil is not None and age > reglages.age_seuil
        seuil_h = int(reglages.seuil_formation(dossier, exercice_annee))
        insuffisante = f"heures de formation < {seuil_h}h"
        if palier and palier["colonnes"] and isinstance(dossier.get("heures_bilan"), dict):
            insuffisante = f"heures de formation insuffisantes ({libelle_palier(palier, reglages, categorie, dossier['heures_bilan'])})"
        if retour is not None:
            insuffisante += f", de retour au Tableau en {retour}"
        if depasse_age and reglages.age_action != "aucune":
            if reglages.age_action == "inscrit":
                motif = f"Membre de plus de {reglages.age_seuil} ans ({age}) : exempté des {seuil_h}h"
                return {
                    "conclusion": reglages.age_conclusion_label,
                    "motif": motif,
                    "exemptions": exemptions + [f"âge > {reglages.age_seuil} ans"],
                    # Une règle des réglages, et non le calcul seul, met le membre en règle.
                    "regle": {"type": "age", "critere": "formation", "libelle": motif},
                }
            return {
                "conclusion": A_DELIBERER,
                "motif": f"Membre de plus de {reglages.age_seuil} ans ({age}) : exemption des {seuil_h}h à trancher par le conseil",
                "exemptions": exemptions + [f"âge > {reglages.age_seuil} ans"],
            }
        # La tranche « de … à … heures » décide avant le « sinon » du critère.
        trouvee = _dans_tranche(dossier, exercice_annee, reglages)
        dans_tranche = trouvee[1] if trouvee else None
        if trouvee:
            action, motif = trouvee
            if action == "inscrit":
                formation_deliberee = motif
            elif action == "non_inscrit":
                return {"conclusion": NON_INSCRIT, "motif": motif, "exemptions": exemptions}
            else:
                motifs_a_deliberer.append(motif)
        if dans_tranche is None:
            # Hors tranche (ou sans tranche) : le « sinon » du critère.
            if regles["formation"] == A_DELIBERER_MODE:
                motifs_a_deliberer.append(insuffisante)
            else:
                return {"conclusion": NON_INSCRIT, "motif": insuffisante, "exemptions": exemptions}

    # 3) Défaut d'un critère que les réglages renvoient au conseil
    if motifs_a_deliberer:
        return {
            "conclusion": A_DELIBERER,
            "motif": "À trancher par le conseil : " + " ; ".join(motifs_a_deliberer),
            "exemptions": exemptions,
        }

    # 4) Tous les critères satisfaits, la formation éventuellement par la tranche
    if formation_deliberee:
        return {
            "conclusion": INSCRIT, "motif": f"Délibéré en règle : {formation_deliberee}", "exemptions": exemptions,
            # La tranche réglée « En règle » admet une formation insuffisante : à dire au membre.
            "regle": {"type": "tranche", "critere": "formation", "libelle": formation_deliberee},
        }
    return {"conclusion": INSCRIT, "motif": "Tous les critères sont satisfaits", "exemptions": exemptions}
