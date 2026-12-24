"""Rapport Tableau (PDF et Excel) : la synthèse graphique et la liste.

Le tableau de bord reprend les graphiques de la page Tableau : conformité de la base,
conformité par critère, conclusions par catégorie, profil des membres. Les listes suivent
le Tableau publié, une section par catégorie. La synthèse graphique ouvre le rapport :
première feuille de l'Excel, première page du PDF, avant les listes. Le rapport peut se
limiter à une catégorie : graphiques et liste ne portent alors que sur elle.

Tout vient des dossiers analysés et des réglages de l'exercice : aucun chiffre, seuil ni
date n'est écrit en dur. La conclusion retenue est celle de l'analyse, décisions de la
commission comprises. Le module ne fait que lire : rien n'est écrit en base.
"""
from __future__ import annotations

import io
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable
from xml.sax.saxutils import escape

from . import verdict as verdict_engine
from .bilan_forco import CLE_MODE, LIBELLES_MODES, MODE_HISTORIQUE, MODE_RETENUES, nombre as heures_lues
from .signature import ZONE_HAUTEUR_MM, ZONE_LARGEUR_MM, Signature

# Même découpage que le Tableau publié : une section, une liste, ses propres statistiques.
SECTIONS = [
    ("EC Cabinet", "SECTION A1 : EXPERTS-COMPTABLES EN CABINET", "EC EN CABINET"),
    ("EC Indépendant", "SECTION A2 : EXPERTS-COMPTABLES INDEPENDANTS", "EC INDEPENDANTS"),
    ("Société", "SECTION B : SOCIETES D'EXPERTISE COMPTABLE", "SOCIETES"),
    ("EC Salarié", "SECTION C : EXPERTS-COMPTABLES SALARIES", "EC SALARIES"),
]
ORDRE_CATEGORIES = [section[0] for section in SECTIONS]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]

CRITERES = [
    ("cotisation", "Cotisation"),
    ("formation", "Formation (heures Σ)"),
    ("assurance", "Assurance"),
    ("chiffre_affaires", "Chiffre d'affaires"),
    ("gerant", "Associé gérant"),
    ("nif", "NIF (EC indépendants)"),
]
# « - » ou « N/A » dans la colonne NIF disent justement qu'il n'y en a pas.
NIF_ABSENTS = {"", "-", "--", "N/A", "NA", "NEANT", "NÉANT", "AUCUN"}
# Conclusion non établie (membre sans dossier, cotisation absente des fichiers).
A_COMPLETER = "À compléter"
MOTIF_A_COMPLETER = "Conclusion non établie : la cotisation ne figure pas dans les fichiers importés."
VERT, MARINE = "3E9C76", "16324F"
GRIS_CLAIR, GRIS_MOYEN, GRIS_TEXTE = "F3F5F7", "D9E0E6", "44515C"

# Les couleurs du tableau de bord de la page Tableau : une couleur a le même sens partout.
# États des conclusions (réservés à elles), avec l'encre lisible sur chacun.
ETATS_CONCLUSION = [
    ("en_regle", "En règle", "0CA30C", "FFFFFF"),
    ("a_deliberer", "À délibérer", "FAB219", "0B0B0B"),
    ("non_en_regle", "Non en règle", "D03B3B", "FFFFFF"),
    ("sans_conclusion", "Sans conclusion", "C3C2B7", "0B0B0B"),
]
MARQUE, MARQUE_PISTE = "1F6B5C", "E4EDEB"
# Le nom de la partie graphique : titre dans le PDF, feuille dans l'Excel.
TITRE_SYNTHESE = "Synthèse graphique"
# Profil : la marque, une teinte moyenne, puis le gris des non renseignés. Validé pour les
# daltonismes (ΔE ≥ 12) ; les valeurs sont toujours écrites à côté.
TEINTES_PROFIL = ["1F6B5C", "5FA392", "C3C2B7"]
#: La colonne des heures de formation dans les listes exportées (le NHV de l'écran).
COLONNE_HEURES = "Heures (Σ)"
CRITERES_TABLEAU_DE_BORD = {
    "cotisation": ("Cotisation à jour", "à jour", "en défaut"),
    "formation": ("Formation (heures Σ) atteinte", "atteinte", "insuffisante"),
    "assurance": ("Assurance valide", "valide", "non valide"),
    "chiffre_affaires": ("Chiffre d'affaires déclaré", "déclaré", "non déclaré"),
    "gerant": ("Associé gérant en règle", "en règle", "non en règle"),
    "nif": ("NIF renseigné (EC indépendants)", "renseigné", "manquant"),
}


@dataclass
class ContexteRapport:
    exercice: str
    date_situation: date | None
    source: str
    organisation: str
    reglages: verdict_engine.TableauReglages
    exercice_annee: int | None
    genere_le: date
    contact: str = ""
    logo: bytes | None = None
    # Rapport limité à une catégorie (« EC Cabinet »…) ; None : toutes.
    categorie: str | None = None
    # Commission Tableau du conseil et son président, en fin du PDF.
    signature: Signature | None = None
    # Par défaut un projet : titre « Projet de… », filigrane, pas de signature.
    # Seul le rapport coché « définitif » porte le titre officiel et la signature.
    definitif: bool = False
    # Une seule colonne formation : « heures » affiche le total Σ, « oui_non » l'état (OUI/NON/N/A).
    formation: str = "heures"
    # Excel seulement, au choix : les heures du bilan Forco année par année (voir `_bilan_excel`).
    details_forco: bool = False
    # Mêmes filtres que le tableau de bord : « toutes » / « physique » / « morale »,
    # et « tous » / « oui » / « non » / « inconnu » pour le statut Actif.
    personne: str = "toutes"
    actif: str = "tous"


#: Numéro d'ordre factice : « SEC/99.99999 », ou un rang « .00000 » qu'aucun membre ne porte.
NUMERO_FACTICE = r"(99[./]99999|[./]00000)\s*$"


def est_fiche_essai(nom: Any, numero_ordre: Any = None) -> bool:
    """Fiche d'essai laissée dans un fichier source : pas un membre.

    Un nom dont le premier mot est « test » (« TEST TESTU Toto »), ou un numéro
    d'ordre factice (« SEC/99.99999 », « EC/17.00000 »).
    """
    mots = _txt(nom).casefold().split()
    return (bool(mots) and mots[0] == "test") or bool(re.search(NUMERO_FACTICE, _txt(numero_ordre)))


def fdate(valeur: date | None) -> str:
    if valeur is None:
        return "date non renseignée"
    return f"{'1er' if valeur.day == 1 else valeur.day} {MOIS[valeur.month - 1]} {valeur.year}"


def nombre(valeur: float, decimales: int = 1) -> str:
    return f"{valeur:,.{decimales}f}".replace(",", " ").replace(".", ",")


def heures_txt(valeur: float | None) -> str:
    return "—" if valeur is None else f"{float(valeur):g}".replace(".", ",")


def _txt(valeur: Any) -> str:
    return " ".join(str(valeur).split()) if valeur is not None else ""


def _maj(valeur: Any) -> str:
    return _txt(valeur).upper()


def nom_complet(dossier: dict[str, Any]) -> str:
    return " ".join(v for v in (_txt(dossier.get("nom")), _txt(dossier.get("prenom"))) if v)


def norm_categorie(valeur: Any) -> str:
    texte = _txt(valeur)
    return "Société" if texte == "SEC" else (texte or "Non classé")


def classe_conclusion(valeur: Any) -> str:
    texte = _maj(valeur)
    if texte.startswith("NON INSCRIT"):
        return verdict_engine.NON_INSCRIT
    if texte.startswith("INSCRIT"):
        return verdict_engine.INSCRIT
    if texte in {verdict_engine.A_DELIBERER, "A DELIBERER"}:
        return verdict_engine.A_DELIBERER
    return texte or A_COMPLETER


def membre_en_dossier(ligne: Any, ca_par_numero: dict[str, bool], assurance_par_numero: dict[str, bool], norm_numero) -> dict[str, Any]:
    """Membre issu des fichiers sources, sans dossier : mêmes champs, mais aucune conclusion."""
    cle = norm_numero(ligne.numero_ordre) or ""
    # Assurance et chiffre d'affaires ne concernent que les sociétés et les EC indépendants.
    criteres = verdict_engine.CATEGORIE_CRITERES.get(ligne.categorie, [])
    assurance = None
    if "assurance" in criteres:
        assurance = ligne.assurance if ligne.assurance is not None else assurance_par_numero.get(cle)
    chiffre_affaires = ca_par_numero.get(cle) if "chiffre_affaires" in criteres else None
    return {
        "id": f"{ligne.genre}-{ligne.id}",
        "numero_ordre": ligne.numero_ordre or None,
        "nom": ligne.nom,
        "prenom": None,
        "categorie": ligne.categorie,
        "cotisation_payee": None,
        "assurance": assurance,
        "chiffre_affaires": chiffre_affaires,
        "heures_forco": float(ligne.nhv) if ligne.nhv is not None else None,
        "heures_bilan": ligne.heures_bilan,
        "sexe": ligne.sexe,
        "age": None,
        "nif": ligne.nif,
        "anciennete": None,
        "telephone": ligne.telephone,
        "email": ligne.email,
        "cabinet": ligne.cabinet,
        "conclusion": None,
        "conclusion_motif": MOTIF_A_COMPLETER,
        "actif": ligne.actif,
        "province": ligne.province,
        "raw_data": {"signalements": [str(e.get("message")) for e in (ligne.erreurs or []) if e.get("message")]},
    }


def nif_renseigne(dossier: dict[str, Any]) -> bool:
    return _maj(dossier.get("nif")) not in NIF_ABSENTS


def criteres_rapport(categorie: Any, reglages: verdict_engine.TableauReglages | None = None) -> list[str]:
    """Critères du moteur de verdict (réglages compris), plus le NIF exigé des EC indépendants."""
    criteres = list(verdict_engine.criteres_requis(categorie or "", reglages) or [])
    return criteres + ["nif"] if categorie == "EC Indépendant" else criteres


def _etat_critere(dossier: dict[str, Any], critere: str, ctx: ContexteRapport) -> str:
    """conforme / defaut / exempte / inconnu, selon le moteur de verdict."""
    if critere == "nif":
        return "conforme" if nif_renseigne(dossier) else "defaut"
    raw = dossier.get("raw_data") or {}
    evaluation = {**dossier, "hformation": raw.get("hformation")}
    nouveau = verdict_engine.est_nouveau(evaluation, ctx.exercice_annee, ctx.reglages)
    if critere == "formation" and nouveau:
        return "exempte"
    valeur = verdict_engine._critere_ok(critere, evaluation, nouveau, ctx.reglages, ctx.exercice_annee)
    return "inconnu" if valeur is None else ("conforme" if valeur else "defaut")


def _oui_non(valeur: Any) -> str:
    return "OUI" if valeur is True else ("NON" if valeur is False else "")


def _libelle_anciennete(dossier: dict[str, Any], ctx: ContexteRapport) -> str | None:
    return verdict_engine.libelle_anciennete(dossier.get("numero_ordre"), ctx.exercice_annee) or _txt(dossier.get("anciennete")) or None


def _bilan_excel(groupe: list[dict[str, Any]], ctx: ContexteRapport, avec_sigma: bool) -> dict[str, Any] | None:
    """Le détail du bilan Forco de chaque membre, pour la liste Excel seulement.

    HD et HV par année ; HR en plus dès qu'un membre vient d'un bilan du mode 2.
    Une heure absente du fichier s'écrit « — », jamais 0. `etats` dit, cellule par
    cellule, l'année sous le minimum annuel (« court ») et celle que le palier du
    membre ne juge pas (« hors »). None si aucun membre n'a de bilan.
    """
    bilans = [d["heures_bilan"] if isinstance(d.get("heures_bilan"), dict) else None for d in groupe]
    if not any(bilans):
        return None
    modes = [b and (MODE_RETENUES if b.get(CLE_MODE) == MODE_RETENUES else MODE_HISTORIQUE) for b in bilans]
    presents = sorted({m for m in modes if m})
    lettres = "dvr" if MODE_RETENUES in presents else "dv"
    colonnes_hv = verdict_engine.COLONNES_BILAN_FORCO
    entetes = []
    for rang in range(1, len(colonnes_hv) + 1):
        # Hv3 est l'année de l'exercice, comme partout où les paliers la jugent.
        annee = ctx.exercice_annee - (len(colonnes_hv) - rang) if ctx.exercice_annee else f"année {rang}"
        entetes += [f"H{lettre.upper()} {annee}" for lettre in lettres]
    if avec_sigma:
        entetes.append("Σ")
    entetes.append("Heures manquantes")
    if len(presents) > 1:
        entetes.append("Mode du bilan")

    lignes, etats = [], []
    for d, bilan, mode in zip(groupe, bilans, modes):
        lire = (bilan or {}).get
        palier = ctx.reglages.palier_formation(d.get("numero_ordre"), ctx.exercice_annee)
        # La colonne que juge le minimum annuel : HV, sauf autre choix dans les réglages.
        jugee = verdict_engine.HEURES_JUGEABLES[verdict_engine.heures_du_minimum(palier or {}, bilan or {})][-1]
        ligne: list[Any] = []
        etat: list[str | None] = []
        for colonne in colonnes_hv:
            for lettre in lettres:
                valeur = heures_lues(lire(f"H{lettre}{colonne[-1]}"))
                ligne.append("—" if valeur is None else valeur)
                if not bilan or not palier:
                    etat.append(None)
                elif colonne not in palier["colonnes"]:
                    etat.append("hors")
                else:
                    minimum = palier.get("par_an_min")
                    etat.append("court" if lettre == jugee and minimum is not None and (valeur or 0) < minimum else None)
        if avec_sigma:
            sigma = heures_lues(lire("Σ"))
            ligne.append("—" if sigma is None else sigma)
        # Ce qui manque au total que juge la règle ; le minimum par année se lit en rouge.
        faites = verdict_engine._heures_formation(d, palier)
        if faites is None or _etat_critere(d, "formation", ctx) == "exempte":
            ligne.append("—")
        else:
            ligne.append(round(max(ctx.reglages.seuil_formation(d, ctx.exercice_annee) - faites, 0), 2))
        if len(presents) > 1:
            ligne.append(mode or "—")
        lignes.append(ligne)
        etats.append(etat + [None] * (len(ligne) - len(etat)))
    source = LIBELLES_MODES[presents[0]] if len(presents) == 1 else "modes 1 et 2, voir la dernière colonne du bilan"
    # La légende n'explique que ce que la feuille montre : sans minimum annuel réglé, pas de rouge.
    presentes = {e for etat in etats for e in etat}
    legende = f"Bilan Forco — {source}."
    if "court" in presentes:
        legende += " Rouge : année sous le minimum annuel."
    if "hors" in presentes:
        legende += " Gris : année non jugée pour ce membre."
    manquantes = entetes.index("Heures manquantes")
    if any(
        ligne[manquantes] not in ("—", 0) and classe_conclusion(d.get("conclusion")) == verdict_engine.INSCRIT
        for d, ligne in zip(groupe, lignes)
    ):
        legende += " En règle malgré des heures manquantes : admis par délibération."
    return {
        "entetes": entetes, "lignes": lignes, "etats": etats, "legende": legende,
    }


def _section(categorie: str, titre: str, feuille: str, groupe: list[dict[str, Any]], ctx: ContexteRapport) -> dict[str, Any]:
    """La liste d'une section, avec les seules colonnes de critères qui la concernent."""
    groupe = sorted(groupe, key=lambda d: nom_complet(d).casefold())
    criteres = criteres_rapport(categorie, ctx.reglages)

    def formation_txt(dossier: dict[str, Any]) -> str:
        return {"conforme": "OUI", "defaut": "NON", "exempte": "N/A"}.get(_etat_critere(dossier, "formation", ctx), "")

    societe = categorie == "Société"
    colonnes: list[tuple[str, Any, bool]] = [
        ("N° d'ordre", lambda d: _txt(d.get("numero_ordre")), False),
        ("Dénomination" if societe else "Nom, post-noms et prénoms", nom_complet, False),
    ]
    if societe:
        colonnes += [
            ("Raison sociale", lambda d: _txt((d.get("raw_data") or {}).get("raison_sociale")), True),
            ("Associé gérant", lambda d: _txt((d.get("raw_data") or {}).get("gerant")), True),
        ]
    else:
        colonnes.append(("Sexe", lambda d: _txt(d.get("sexe")), True))
        # Revenu cette année : ni « OUI » (le fichier le dit inactif) ni « NON » (il a soldé pour revenir).
        colonnes.append(("En exercice", lambda d: "DE RETOUR" if d.get("de_retour") else _oui_non(d.get("actif")), True))
    colonnes += [("N° téléphone", lambda d: _txt(d.get("telephone")), True), ("E-mail", lambda d: _txt(d.get("email")), True)]
    if categorie in {"EC Cabinet", "EC Salarié"}:
        colonnes.append(("Cabinet d'attache" if categorie == "EC Cabinet" else "Employeur", lambda d: _txt(d.get("cabinet")), True))
    if categorie in {"EC Indépendant", "Société"}:
        # Exigé des EC indépendants : la colonne reste, même vide, pour montrer ce qui manque.
        colonnes.append(("NIF", lambda d: _txt(d.get("nif")), categorie == "Société"))
    colonnes += [
        ("Ancienneté", lambda d: _libelle_anciennete(d, ctx) or "Non renseignée", False),
        ("Cotisation", lambda d: _oui_non(d.get("cotisation_payee")), False),
    ]
    if "assurance" in criteres:
        colonnes.append(("Assurance valide", lambda d: _oui_non(d.get("assurance")), False))
    if "formation" in criteres:
        # Une seule colonne, toujours nommée « Heures (Σ) » : l'auteur choisit les heures ou OUI/NON.
        lire_nhv = formation_txt if ctx.formation == "oui_non" else (lambda d: d.get("heures_forco"))
        colonnes.append((COLONNE_HEURES, lire_nhv, False))
    if "chiffre_affaires" in criteres:
        colonnes.append(("Chiffre d'affaires", lambda d: _oui_non(d.get("chiffre_affaires")), False))
    if "gerant" in criteres:
        # Sans elle, une société aux autres colonnes toutes à « OUI » serait non en règle sans raison visible.
        etats = {"en_regle": "OUI", "non_en_regle": "NON", "a_deliberer": "À délibérer", "introuvable": "À identifier"}
        colonnes.append(("Gérant en règle", lambda d: etats.get((d.get("gerant_situation") or {}).get("etat"), ""), False))
    colonnes.append(("Conclusion", lambda d: verdict_engine.libelle_conclusion(classe_conclusion(d.get("conclusion"))), False))
    # Une colonne facultative vide n'apporte rien : les fichiers ne la renseignent pas tous.
    colonnes = [(libelle, lire, False) for libelle, lire, facultative in colonnes if not facultative or any(lire(d) for d in groupe)]
    entetes = ["N°"] + [libelle for libelle, _, _ in colonnes]
    lignes = [[index] + [lire(d) for _, lire, _ in colonnes] for index, d in enumerate(groupe, 1)]
    return {"categorie": categorie, "titre": titre, "feuille": feuille, "total": len(groupe), "entetes": entetes, "lignes": lignes,
            # La colonne des heures est déjà le Σ du bilan ; affichée en OUI/NON, Σ s'ajoute au détail.
            "bilan": _bilan_excel(groupe, ctx, ctx.formation == "oui_non") if ctx.details_forco and "formation" in criteres else None}


def _conclusions(groupe: list[dict[str, Any]]) -> dict[str, int]:
    """Les quatre états du tableau de bord : tout ce qui n'est pas tranché est « sans conclusion »."""
    classes = Counter(classe_conclusion(d.get("conclusion")) for d in groupe)
    comptes = {
        "en_regle": classes[verdict_engine.INSCRIT],
        "a_deliberer": classes[verdict_engine.A_DELIBERER],
        "non_en_regle": classes[verdict_engine.NON_INSCRIT],
    }
    comptes["sans_conclusion"] = len(groupe) - sum(comptes.values())
    return comptes


def _parts(comptes: Counter, libelles: list[tuple[str, str]], total: int) -> list[tuple[str, int]]:
    """Les parts d'un profil dans l'ordre voulu ; le reste du total va à « Non renseigné »."""
    parts = [(libelle, comptes[cle]) for cle, libelle in libelles]
    reste = total - sum(n for _, n in parts)
    return parts + ([("Non renseigné", reste)] if reste else [])


def dans_le_filtre(dossier: dict[str, Any], personne: str, actif: str) -> bool:
    """Filtre personne / statut du tableau de bord. Une société sans statut déclaré
    est tenue pour active."""
    morale = norm_categorie(dossier.get("categorie")) == "Société"
    if (personne == "physique" and morale) or (personne == "morale" and not morale):
        return False
    if actif == "tous":
        return True
    # Revenu cette année (inactif, cotisation soldée) : en exercice, jamais inactif.
    if dossier.get("de_retour"):
        return actif in ("retour", "oui_retour")
    if actif == "retour":
        return False
    valeur = dossier.get("actif")
    if valeur is None and morale:
        valeur = True
    etat = "inconnu" if valeur is None else ("oui" if valeur else "non")
    return etat == actif or (actif == "oui_retour" and etat == "oui")


def libelle_filtre(ctx: ContexteRapport) -> str:
    """« Personnes physiques · actives », vide sans filtre."""
    morceaux = []
    if ctx.personne == "physique":
        morceaux.append("Personnes physiques")
    elif ctx.personne == "morale":
        morceaux.append("Personnes morales")
    if ctx.actif != "tous":
        retour = f"de retour en {ctx.exercice_annee}" if ctx.exercice_annee else "de retour"
        statut = {
            "oui": "en exercice", "oui_retour": f"en exercice et {retour}", "retour": retour,
            "non": "inactives", "inconnu": "exercice non renseigné",
        }[ctx.actif]
        morceaux.append(statut if ctx.personne in ("physique", "morale") else {
            "oui": "membres en exercice", "oui_retour": f"membres en exercice et {retour}", "retour": f"membres {retour}",
            "non": "membres inactifs", "inconnu": "exercice non renseigné",
        }[ctx.actif])
    return " · ".join(morceaux)


def construire_donnees(dossiers: list[dict[str, Any]], ctx: ContexteRapport) -> dict[str, Any]:
    dossiers = [d for d in dossiers if dans_le_filtre(d, ctx.personne, ctx.actif)]
    stagiaires = [d for d in dossiers if d.get("categorie") == "Stagiaire"]
    membres = [d for d in dossiers if d.get("categorie") != "Stagiaire"]
    if ctx.categorie:
        membres = [d for d in membres if norm_categorie(d.get("categorie")) == ctx.categorie]
        stagiaires = []
    categories = ORDRE_CATEGORIES + sorted({norm_categorie(d.get("categorie")) for d in membres} - set(ORDRE_CATEGORIES))

    par_categorie = []
    for categorie in categories:
        groupe = [d for d in membres if norm_categorie(d.get("categorie")) == categorie]
        if groupe:
            par_categorie.append({"categorie": categorie, "total": len(groupe), **_conclusions(groupe)})

    criteres = []
    for critere, _ in CRITERES:
        etats = Counter(
            _etat_critere(d, critere, ctx) for d in membres
            if critere in criteres_rapport(d.get("categorie"), ctx.reglages)
        )
        # Comme la page Tableau : la part des membres soumis au critère qui le remplissent,
        # exemptés de formation (nouveaux membres) hors du compte.
        soumis = etats["conforme"] + etats["defaut"] + etats["inconnu"]
        if soumis:
            libelle, ok, ko = CRITERES_TABLEAU_DE_BORD[critere]
            criteres.append({
                "critere": critere, "libelle": libelle, "ok": ok, "ko": ko,
                "conformes": etats["conforme"], "defauts": etats["defaut"], "inconnus": etats["inconnu"], "soumis": soumis,
            })

    physiques = [d for d in membres if norm_categorie(d.get("categorie")) != "Société"]
    anciennete = Counter(_libelle_anciennete(d, ctx) for d in membres)
    profil = [
        ("Sexe", "personnes physiques", _parts(Counter(_maj(d.get("sexe"))[:1] for d in physiques), [("M", "Hommes"), ("F", "Femmes")], len(physiques))),
        ("Ancienneté", "selon le N° d'ordre", _parts(anciennete, [("Ancien", "Anciens"), ("Nouveau", "Nouveaux")], len(membres))),
        ("En exercice", "personnes physiques", _parts(Counter(True if d.get("de_retour") else d.get("actif") for d in physiques), [(True, "En exercice"), (False, "Inactifs")], len(physiques))),
    ]

    sections = [
        (categorie, titre, feuille) for categorie, titre, feuille in
        [*SECTIONS, *((c, c.upper(), c.upper()[:31]) for c in categories if c not in ORDRE_CATEGORIES)]
    ]
    return {
        "ctx": ctx,
        "total": len(membres),
        "conclusions": _conclusions(membres),
        "par_categorie": par_categorie,
        "criteres": criteres,
        "profil": [(rubrique, aide, parts) for rubrique, aide, parts in profil if sum(n for _, n in parts)],
        "sections": [
            _section(categorie, titre, feuille, [d for d in membres if norm_categorie(d.get("categorie")) == categorie], ctx)
            for categorie, titre, feuille in sections
            if any(norm_categorie(d.get("categorie")) == categorie for d in membres)
        ],
        "stagiaires": stagiaires,
        "retours": _section_retours(membres, ctx),
        # Filtre « De retour » : la section des retours seule, sans répéter les mêmes
        # membres dans les listes par catégorie.
        "retours_seuls": ctx.actif == "retour",
    }


TITRE_RETOURS = "MEMBRES DE RETOUR AU TABLEAU"


def sections_a_lister(d: dict[str, Any]) -> list[dict[str, Any]]:
    """Les listes du rapport : une par catégorie, puis les membres de retour.
    Filtre « De retour » : leur section seule."""
    sections = [] if d.get("retours_seuls") else list(d["sections"])
    if d.get("retours"):
        sections.append(d["retours"])
    return sections


def _section_retours(membres: list[dict[str, Any]], ctx: ContexteRapport) -> dict[str, Any] | None:
    """Les membres revenus cette année : inactifs, puis cotisation soldée (arriérés
    compris s'il en a, ou attestation comptable). None quand il n'y en a pas."""
    groupe = sorted((d for d in membres if d.get("de_retour")), key=lambda d: nom_complet(d).casefold())
    if not groupe:
        return None
    annee = ctx.exercice_annee or ""

    def arrieres(d: dict[str, Any]) -> str:
        if d.get("attestee"):
            return "Attestation comptable"
        n = d.get("annees_arrieres")
        if n:
            return f"Cotisation et arriérés soldés ({n} an{'s' if n > 1 else ''})"
        return "Cotisation soldée"

    entetes = ["N°", "N° d'ordre", "Nom, post-noms et prénoms", "Catégorie", "Année du retour", "Régularisation", "Conclusion"]
    lignes = [
        [
            index, _txt(d.get("numero_ordre")), nom_complet(d), norm_categorie(d.get("categorie")), annee, arrieres(d),
            verdict_engine.libelle_conclusion(classe_conclusion(d.get("conclusion"))),
        ]
        for index, d in enumerate(groupe, 1)
    ]
    return {
        "categorie": "retours",
        "titre": f"{TITRE_RETOURS} EN {annee}".strip() if annee else TITRE_RETOURS,
        "feuille": "DE RETOUR",
        "aide": "Inactifs, revenus en soldant leur cotisation (arriérés compris) : comptés en exercice.",
        "total": len(groupe),
        "entetes": entetes,
        "lignes": lignes,
        "bilan": _bilan_excel(groupe, ctx, avec_sigma=True) if ctx.details_forco else None,
    }


MENTION_PROJET = "PROJET – document de travail, non signé"


def titre_rapport(ctx: ContexteRapport) -> str:
    titre = f"Rapport Tableau {verdict_engine.annee_tableau(ctx.exercice)}"
    if not ctx.definitif:
        titre = f"Projet de {titre[0].lower()}{titre[1:]}"
    return f"{titre} – {ctx.categorie}" if ctx.categorie else titre


# Le nom de fichier de chaque catégorie : lisible dans un dossier de téléchargements.
NOMS_FICHIER_CATEGORIE = {
    "EC Cabinet": "EC_Cabinet",
    "EC Indépendant": "EC_Independant",
    "EC Salarié": "EC_Salarie",
    "Société": "Societes",
}


def nom_fichier(ctx: ContexteRapport, extension: str, perimetre: str) -> str:
    """« Projet_Rapport_Tableau_2027_EC_Cabinet_En_exercice_Base.pdf ».

    Dans l'ordre : nature (projet ou non), Tableau, catégorie (« Complet » sans
    catégorie), filtres Personne et Statut s'il y en a, puis le périmètre.
    """
    morceaux = [] if ctx.definitif else ["Projet"]
    morceaux += ["Rapport_Tableau", verdict_engine.annee_tableau(ctx.exercice)]
    if ctx.categorie:
        morceaux.append(NOMS_FICHIER_CATEGORIE.get(ctx.categorie, ctx.categorie))
    else:
        # La catégorie dit déjà la personne : le filtre ne s'écrit que pour le rapport complet.
        morceaux.append({"physique": "Personnes_physiques", "morale": "Personnes_morales"}.get(ctx.personne, "Complet"))
    morceaux.append({
        "oui": "En_exercice", "oui_retour": "En_exercice_et_retours", "retour": "De_retour",
        "non": "Inactifs", "inconnu": "Exercice_non_renseigne",
    }.get(ctx.actif, ""))
    # Les deux versions de l'Excel se distinguent dans un dossier de téléchargements.
    if ctx.details_forco and extension == "xlsx":
        morceaux.append("Details_Forco")
    morceaux.append(perimetre)
    brut = "_".join(m for m in morceaux if m)
    ascii_ = unicodedata.normalize("NFKD", brut).encode("ascii", "ignore").decode()
    return re.sub(r"_+", "_", re.sub(r"[^0-9A-Za-z_-]+", "_", ascii_)).strip("_") + f".{extension}"


def signature_affichee(ctx: ContexteRapport) -> Signature | None:
    """Signature et sceau du PDF : un projet ne se signe pas, seul le définitif les porte.
    L'Excel, modifiable, n'en porte jamais."""
    return ctx.signature if ctx.definitif else None


def _part(valeur: int, total: int) -> float:
    return valeur / total if total else 0.0


# ── Excel ────────────────────────────────────────────────────────────────────


def build_excel(d: dict[str, Any]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, DoughnutChart, Reference
    from openpyxl.chart.axis import ChartLines
    from openpyxl.chart.label import DataLabel, DataLabelList
    from openpyxl.chart.marker import DataPoint
    from openpyxl.chart.shapes import GraphicalProperties
    from openpyxl.chart.text import RichText
    from openpyxl.drawing.line import LineProperties
    from openpyxl.drawing.text import CharacterProperties, Paragraph, ParagraphProperties
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.pagebreak import Break
    from openpyxl.worksheet.table import Table, TableStyleInfo

    ctx: ContexteRapport = d["ctx"]
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = titre_rapport(ctx)
    wb.properties.creator = ctx.organisation
    ligne_fine = Border(bottom=Side(style="hair", color=GRIS_MOYEN))
    tables = {"n": 0}

    def sure(valeur: Any) -> Any:
        # Une valeur importée commençant par « = » resterait sinon une formule exécutable.
        if isinstance(valeur, str) and valeur.startswith("="):
            return "'" + valeur
        return valeur

    def feuille(nom: str, texte: str, sous_titre: str):
        ws = wb.create_sheet(nom[:31])
        ws["A1"] = texte
        ws["A1"].font = Font(size=16, bold=True, color=MARINE)
        ws["A2"] = sous_titre
        ws["A2"].font = Font(size=10, italic=True, color=GRIS_TEXTE)
        ws.sheet_view.showGridLines = False
        ws.sheet_properties.tabColor = VERT
        ws.page_setup.orientation = "landscape"
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToHeight = 0
        ws.oddFooter.center.text = f"{ctx.organisation} · Tableau {verdict_engine.annee_tableau(ctx.exercice)}"
        if not ctx.definitif:
            ws.oddHeader.center.text = MENTION_PROJET
            ws.oddHeader.center.color = "B91C1C"
            ws.sheet_properties.tabColor = "B91C1C"
        ws.oddFooter.right.text = "Page &P / &N"
        return ws

    def bloc(ws, ligne: int, titre: str, aide: str) -> None:
        ws.cell(ligne, 1, titre).font = Font(size=12, bold=True, color=MARINE)
        ws.cell(ligne + 1, 1, aide).font = Font(size=9, italic=True, color=GRIS_TEXTE)

    def matrice(ws, ligne: int, entetes: list[str], lignes: list[list[Any]], tableau: bool = False, formats: dict[int, str] | None = None) -> int:
        for colonne, entete in enumerate(entetes, 1):
            cellule = ws.cell(ligne, colonne, entete)
            cellule.fill = PatternFill("solid", fgColor=VERT)
            cellule.font = Font(bold=True, color="FFFFFF")
            cellule.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        for decalage, valeurs in enumerate(lignes, 1):
            for colonne, valeur in enumerate(valeurs, 1):
                cellule = ws.cell(ligne + decalage, colonne, sure(valeur))
                cellule.alignment = Alignment(vertical="top", wrap_text=True)
                cellule.border = ligne_fine
                if formats and colonne in formats:
                    cellule.number_format = formats[colonne]
        fin = ligne + len(lignes)
        if tableau and lignes:
            # Le tableau porte ses filtres : ne pas ajouter de filtre de feuille sur la même plage.
            tables["n"] += 1
            t = Table(displayName=f"Rapport{tables['n']}", ref=f"A{ligne}:{get_column_letter(len(entetes))}{fin}")
            t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium4", showRowStripes=True)
            ws.add_table(t)
            ws.freeze_panes = ws.cell(ligne + 1, 1)
        return fin

    # ── Graphiques : sans cadre, une seule valeur par étiquette, axes discrets ──
    sans_trait = LineProperties(noFill=True)

    def texte(taille: float, couleur: str, gras: bool = False) -> RichText:
        police = CharacterProperties(sz=int(taille * 100), b=gras, solidFill=couleur)
        return RichText(p=[Paragraph(pPr=ParagraphProperties(defRPr=police), endParaRPr=police)])

    def etiquettes(encre: str, masquees: list[int]) -> DataLabelList:
        """La valeur seule, dans l'encre lisible sur la couleur. Excel ajoute sinon le nom de
        la série, la catégorie et le pourcentage. `masquees` : les points sans étiquette."""
        seule = {"showSerName": False, "showCatName": False, "showLegendKey": False, "showPercent": False, "showBubbleSize": False}
        return DataLabelList(
            showVal=True, showLeaderLines=False, txPr=texte(9, encre, gras=True), **seule,
            dLbl=[DataLabel(idx=index, showVal=False, **seule) for index in masquees],
        )

    def sans_cadre(graphique) -> None:
        graphique.roundedCorners = False
        graphique.graphical_properties = GraphicalProperties(noFill=True, ln=sans_trait)
        graphique.legend.txPr = texte(9, GRIS_TEXTE)
        # Sans cela, Excel pose la légende par-dessus le tracé.
        graphique.legend.overlay = False

    def rangs(hauteur_cm: float) -> int:
        """Lignes de feuille (0,53 cm chacune) que couvre un graphique, plus une de marge."""
        return int(hauteur_cm / 0.53) + 2

    def barres_100(ws, ligne_entete: int, valeurs: list[list[int]], couleurs: list[tuple[str, str]], ancre: str) -> float:
        """Barres horizontales empilées à 100 %, une par ligne, les nombres écrits dessus.

        `valeurs` : les nombres de chaque ligne, série par série ; `couleurs` : (fond, encre)
        de chaque série. Renvoie la hauteur du graphique en centimètres.
        """
        nombre, colonnes = len(valeurs), len(couleurs)
        hauteur_cm = 2.4 + 1.1 * nombre
        graphique = BarChart()
        graphique.type = "bar"
        graphique.grouping = "percentStacked"
        graphique.overlap = 100
        graphique.gapWidth = 55
        graphique.height, graphique.width = hauteur_cm, 18
        sans_cadre(graphique)
        graphique.legend.position = "t"
        graphique.x_axis.delete = graphique.y_axis.delete = False
        # Les catégories de haut en bas, dans l'ordre du tableau ; l'échelle reste en bas.
        graphique.x_axis.scaling.orientation = "maxMin"
        graphique.x_axis.majorTickMark = "none"
        graphique.x_axis.graphicalProperties = GraphicalProperties(ln=LineProperties(solidFill=GRIS_MOYEN))
        graphique.x_axis.txPr = texte(9, GRIS_TEXTE)
        graphique.y_axis.crosses = "max"
        graphique.y_axis.numFmt = "0%"
        graphique.y_axis.majorUnit = 0.25
        graphique.y_axis.majorTickMark = "none"
        graphique.y_axis.majorGridlines = ChartLines(spPr=GraphicalProperties(ln=LineProperties(solidFill="E9EDF1")))
        graphique.y_axis.graphicalProperties = GraphicalProperties(ln=sans_trait)
        graphique.y_axis.txPr = texte(8, "7A8794")
        graphique.add_data(Reference(ws, min_col=2, max_col=1 + colonnes, min_row=ligne_entete, max_row=ligne_entete + nombre), titles_from_data=True)
        graphique.set_categories(Reference(ws, min_col=1, min_row=ligne_entete + 1, max_row=ligne_entete + nombre))
        for index, (serie, (fond, encre)) in enumerate(zip(graphique.series, couleurs)):
            serie.graphicalProperties.solidFill = fond
            serie.graphicalProperties.line.solidFill = "FFFFFF"
            # Pas d'étiquette sur un zéro ni sur un segment trop étroit pour son nombre :
            # elle déborderait sur le voisin. Le tableau d'à côté donne toujours la valeur.
            serie.dLbls = etiquettes(encre, [
                rang for rang, ligne_valeurs in enumerate(valeurs)
                if _part(ligne_valeurs[index], sum(ligne_valeurs)) < 0.02 + 0.015 * len(str(ligne_valeurs[index]))
            ])
        ws.add_chart(graphique, ancre)
        return hauteur_cm

    total = d["total"]
    comptes = d["conclusions"]
    ws = feuille(
        TITRE_SYNTHESE, titre_rapport(ctx),
        " · ".join(filter(None, [ctx.organisation, ctx.source, libelle_filtre(ctx), f"situation du {fdate(ctx.date_situation)}", f"généré le {fdate(ctx.genere_le)}"])),
    )
    if not ctx.definitif:
        ws["A3"] = MENTION_PROJET
        ws["A3"].font = Font(size=10, bold=True, color="B91C1C")
    largeurs = [34, 13, 13, 14, 15, 10]
    for index, largeur in enumerate(largeurs, 1):
        ws.column_dimensions[get_column_letter(index)].width = largeur

    # 1. Conformité de la base
    ligne = 4
    bloc(ws, ligne, "Conformité de la base", f"Tableau {verdict_engine.annee_tableau(ctx.exercice)} · {total} membres")
    ws.cell(ligne + 2, 1, "Taux en règle").font = Font(bold=True, color=GRIS_TEXTE)
    taux = ws.cell(ligne + 2, 2, _part(comptes["en_regle"], total))
    taux.number_format = "0.0%"
    taux.font = Font(size=14, bold=True, color=MARQUE)
    debut = ligne + 4
    lignes = [[libelle, comptes[cle], _part(comptes[cle], total)] for cle, libelle, _, _ in ETATS_CONCLUSION if cle != "sans_conclusion" or comptes[cle]]
    fin = matrice(ws, debut, ["Conclusion", "Membres", "Part"], lignes + [["Total", total, 1 if total else 0]], formats={3: "0.0%"})
    ws.cell(fin, 1).font = ws.cell(fin, 2).font = Font(bold=True)
    anneau = DoughnutChart(holeSize=62)
    anneau.height, anneau.width = 6.5, 11
    sans_cadre(anneau)
    anneau.add_data(Reference(ws, min_col=2, min_row=debut, max_row=debut + len(lignes)), titles_from_data=True)
    anneau.set_categories(Reference(ws, min_col=1, min_row=debut + 1, max_row=debut + len(lignes)))
    couleurs = {libelle: couleur for _, libelle, couleur, _ in ETATS_CONCLUSION}
    for index, (libelle, _, _) in enumerate(lignes):
        point = DataPoint(idx=index)
        point.graphicalProperties.solidFill = couleurs[libelle]
        point.graphicalProperties.line.solidFill = "FFFFFF"
        anneau.series[0].dPt.append(point)
    # Une part trop mince n'a pas la place de son nombre ; chaque part porte son encre.
    encres = {libelle: encre for _, libelle, _, encre in ETATS_CONCLUSION}
    anneau.series[0].dLbls = etiquettes("FFFFFF", [index for index, (_, nombre_, part) in enumerate(lignes) if part < 0.06])
    for index, (libelle, _, part) in enumerate(lignes):
        if part >= 0.06 and encres[libelle] != "FFFFFF":
            anneau.series[0].dLbls.dLbl.append(DataLabel(idx=index, showVal=True, showSerName=False, showCatName=False, showLegendKey=False, showPercent=False, txPr=texte(9, encres[libelle], gras=True)))
    anneau.legend.position = "r"
    ws.add_chart(anneau, f"H{ligne}")
    ligne = max(fin, ligne + rangs(anneau.height)) + 2

    # 2. Conformité par critère
    if d["criteres"]:
        bloc(ws, ligne, "Conformité par critère", "Part des membres soumis au critère qui le remplissent")
        debut = ligne + 2
        lignes = [[c["libelle"], c["conformes"], c["defauts"], c["inconnus"], _part(c["conformes"], c["soumis"])] for c in d["criteres"]]
        fin = matrice(ws, debut, ["Critère", "Remplis", "Non remplis", "Non renseignés", "Taux"], lignes, formats={5: "0.0%"})
        hauteur = barres_100(ws, debut, [l[1:4] for l in lignes], [("0CA30C", "FFFFFF"), ("D03B3B", "FFFFFF"), ("C3C2B7", "0B0B0B")], f"H{ligne}")
        ligne = max(fin, ligne + rangs(hauteur)) + 2

    # 3. Conclusions par catégorie
    if len(d["par_categorie"]) > 1:
        # À l'impression, ce bloc ouvre une page : son graphique ne se coupe pas en deux.
        ws.row_breaks.append(Break(id=ligne - 1))
        bloc(ws, ligne, "Conclusions par catégorie", "Répartition en pourcentage ; le nombre de membres en dernière colonne")
        debut = ligne + 2
        etats = [(cle, libelle, couleur, encre) for cle, libelle, couleur, encre in ETATS_CONCLUSION if cle != "sans_conclusion" or comptes[cle]]
        lignes = [[l["categorie"], *(l[cle] for cle, _, _, _ in etats), l["total"]] for l in d["par_categorie"]]
        fin = matrice(ws, debut, ["Catégorie", *(libelle for _, libelle, _, _ in etats), "Total"], lignes)
        hauteur = barres_100(ws, debut, [l[1:-1] for l in lignes], [(couleur, encre) for _, _, couleur, encre in etats], f"H{ligne}")
        ligne = max(fin, ligne + rangs(hauteur)) + 2

    # 4. Profil des membres
    if d["profil"]:
        bloc(ws, ligne, "Profil des membres", "Qui compose la base de l'exercice")
        lignes = [
            [f"{rubrique} ({aide})" if rang == 0 else "", libelle, nombre_, _part(nombre_, sum(n for _, n in parts))]
            for rubrique, aide, parts in d["profil"]
            for rang, (libelle, nombre_) in enumerate(parts)
        ]
        matrice(ws, ligne + 2, ["Rubrique", "Valeur", "Effectif", "Part"], lignes, formats={4: "0.0%"})

    # Ensuite, la liste : une feuille par section, comme le Tableau publié.
    tailles = {"N°": 6, "N° d'ordre": 15, "E-mail": 30, "N° téléphone": 18, "Sexe": 6, "En exercice": 12, COLONNE_HEURES: 10}
    larges = {"Nom, post-noms et prénoms", "Dénomination", "Raison sociale", "Cabinet d'attache", "Employeur", "Associé gérant"}
    tailles |= {entete: 10 for section in sections_a_lister(d) if section.get("bilan") for entete in section["bilan"]["entetes"]}
    tailles |= {"Heures manquantes": 12, "Mode du bilan": 10, "Catégorie": 16, "Année du retour": 14, "Régularisation": 38, "Conclusion": 16}
    for section in sections_a_lister(d):
        ws = feuille(section["feuille"], section["titre"], f"{ctx.organisation} · {section['total']} membres")
        entetes, lignes, bilan = section["entetes"], section["lignes"], section.get("bilan")
        if bilan:
            # Le détail suit le total des heures ; sans cette colonne, il précède la conclusion.
            place = entetes.index(COLONNE_HEURES) + 1 if COLONNE_HEURES in entetes else len(entetes) - 1
            entetes = [*entetes[:place], *bilan["entetes"], *entetes[place:]]
            lignes = [[*l[:place], *b, *l[place:]] for l, b in zip(lignes, bilan["lignes"])]
        matrice(ws, 4, entetes, lignes, tableau=True)
        if bilan:
            ws["A3"] = bilan["legende"]
            ws["A3"].font = Font(size=9, color=GRIS_TEXTE)
            # Beaucoup de colonnes : le numéro et le nom restent visibles en défilant.
            ws.freeze_panes = ws.cell(5, 4)
            for colonne in range(place + 1, place + 1 + len(bilan["entetes"])):
                ws.cell(4, colonne).fill = PatternFill("solid", fgColor=MARINE)
                for rang, etats in enumerate(bilan["etats"]):
                    cellule = ws.cell(5 + rang, colonne)
                    cellule.alignment = Alignment(horizontal="right", vertical="top")
                    etat = etats[colonne - place - 1]
                    if etat == "court":
                        cellule.fill = PatternFill("solid", fgColor="FDE2E2")
                        cellule.font = Font(bold=True, color="B91C1C")
                    elif etat == "hors":
                        cellule.font = Font(color="8A95A0")
        for colonne, entete in enumerate(entetes, 1):
            ws.column_dimensions[get_column_letter(colonne)].width = tailles.get(entete, 36 if entete in larges else 13)

    if d["stagiaires"]:
        ws = feuille("Stagiaires", "Stagiaires", "Sans critère automatique : hors du tableau de bord")
        lignes = [[_txt(s.get("numero_ordre")), nom_complet(s), _txt(s.get("sexe")), _txt(s.get("telephone")), _txt(s.get("email"))] for s in d["stagiaires"]]
        matrice(ws, 4, ["N° d'ordre", "Nom", "Sexe", "Téléphone", "E-mail"], lignes, tableau=True)
        for index, largeur in enumerate([15, 34, 6, 18, 30], 1):
            ws.column_dimensions[get_column_letter(index)].width = largeur

    tampon = io.BytesIO()
    wb.save(tampon)
    return tampon.getvalue()


# ── PDF ──────────────────────────────────────────────────────────────────────


def build_pdf(d: dict[str, Any]) -> bytes:
    # Helvetica : son jeu de caractères couvre le français, sans police à embarquer dans l'image.
    from reportlab.graphics.shapes import Circle, Drawing, Rect, String, Wedge
    from reportlab.lib import colors
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Flowable, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ctx: ContexteRapport = d["ctx"]
    largeur, hauteur = A4
    utile = 180 * mm
    # Les graphiques vivent dans des cartes encadrées : leur largeur est celle de l'intérieur.
    marge_carte = 5 * mm
    large = utile - 2 * marge_carte
    gris = HexColor(f"#{GRIS_TEXTE}")
    marine = HexColor(f"#{MARINE}")
    marque = HexColor(f"#{MARQUE}")
    piste = HexColor(f"#{MARQUE_PISTE}")
    filet = HexColor(f"#{GRIS_MOYEN}")
    corps = ParagraphStyle("corps", fontName="Helvetica", fontSize=9, leading=13, textColor=gris, spaceAfter=6)
    h1 = ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=13, leading=17, textColor=marque, spaceBefore=4, spaceAfter=1, keepWithNext=1)
    petit = ParagraphStyle("petit", fontName="Helvetica", fontSize=7.5, leading=10, textColor=gris, spaceAfter=4)
    titre_carte = ParagraphStyle("titre_carte", fontName="Helvetica-Bold", fontSize=9.5, leading=12, textColor=marine)
    aide_carte = ParagraphStyle("aide_carte", fontName="Helvetica", fontSize=7.5, leading=10, textColor=gris, alignment=TA_RIGHT)
    cellule = ParagraphStyle("cellule", fontName="Helvetica", fontSize=7.5, leading=9.5, textColor=gris)
    cellule_centree = ParagraphStyle("cellule_c", parent=cellule, alignment=TA_CENTER)
    entete = ParagraphStyle("entete", fontName="Helvetica-Bold", fontSize=6.8, leading=8.5, textColor=marine)
    total = d["total"]
    comptes = d["conclusions"]
    etats = [e for e in ETATS_CONCLUSION if e[0] != "sans_conclusion" or comptes["sans_conclusion"]]

    def fmt_pct(valeur: float) -> str:
        return f"{nombre(valeur * 100, 1 if 0 < valeur < 0.1 else 0)} %"

    def texte(dessin: Drawing, x: float, y: float, contenu: str, taille: float = 7.5, gras: bool = False, encre=None, ancre: str = "start") -> None:
        dessin.add(String(x, y, contenu, fontName="Helvetica-Bold" if gras else "Helvetica", fontSize=taille, fillColor=encre or gris, textAnchor=ancre))

    def anneau(dessin: Drawing, cx: float, cy: float, rayon: float, epaisseur: float, part: float) -> None:
        """La piste complète, puis l'arc de la part, depuis midi, dans le sens des aiguilles."""
        dessin.add(Circle(cx, cy, rayon - epaisseur / 2, fillColor=None, strokeColor=piste, strokeWidth=epaisseur))
        if part >= 0.999:
            dessin.add(Circle(cx, cy, rayon - epaisseur / 2, fillColor=None, strokeColor=marque, strokeWidth=epaisseur))
        elif part > 0:
            dessin.add(Wedge(cx, cy, rayon, 90 - 360 * part, 90, radius1=rayon - epaisseur, fillColor=marque, strokeColor=None))

    def barre(dessin: Drawing, x: float, y: float, large: float, haut: float, parts: list[tuple[int, str, str]], somme: int, etiquettes: bool) -> None:
        """Barre à 100 %, un filet blanc entre les parts ; le nombre dessus quand il tient."""
        if not somme:
            dessin.add(Rect(x, y, large, haut, fillColor=piste, strokeColor=None))
            return
        for valeur, couleur, encre in parts:
            if not valeur:
                continue
            l = large * valeur / somme
            dessin.add(Rect(x, y, l, haut, fillColor=HexColor(f"#{couleur}"), strokeColor=colors.white, strokeWidth=0.8))
            if etiquettes and l > stringWidth(str(valeur), "Helvetica-Bold", 7.5) + 3 * mm:
                texte(dessin, x + l / 2, y + haut / 2 - 2.6, str(valeur), 7.5, True, HexColor(f"#{encre}"), "middle")
            x += l

    def legende(dessin: Drawing, x: float, y: float, items: list[tuple[str, str, str]], pas: float | None = None) -> None:
        """Pastille, libellé, valeur : l'identité n'est jamais portée par la seule couleur."""
        for libelle, couleur, valeur in items:
            dessin.add(Rect(x, y, 2.6 * mm, 2.6 * mm, fillColor=HexColor(f"#{couleur}"), strokeColor=None))
            texte(dessin, x + 3.6 * mm, y + 0.5 * mm, libelle, 7.5)
            avance = 3.6 * mm + stringWidth(libelle, "Helvetica", 7.5) + 1.5 * mm
            if valeur:
                texte(dessin, x + avance, y + 0.5 * mm, valeur, 7.5, True, marine)
                avance += stringWidth(valeur, "Helvetica-Bold", 7.5)
            if pas is None:
                x += avance + 5 * mm
            else:
                y -= pas

    def carte_conformite() -> Drawing:
        dessin = Drawing(large, 38 * mm)
        part = _part(comptes["en_regle"], total)
        anneau(dessin, 19 * mm, 19 * mm, 18.5 * mm, 4.2 * mm, part)
        texte(dessin, 19 * mm, 19.4 * mm, fmt_pct(part), 15, True, marine, "middle")
        texte(dessin, 19 * mm, 14.8 * mm, "en règle", 8, False, gris, "middle")
        x = 46 * mm
        texte(dessin, x, 29.5 * mm, f"{total}", 20, True, marine)
        texte(dessin, x + stringWidth(str(total), "Helvetica-Bold", 20) + 2 * mm, 30 * mm, "membres analysés selon les règles de délibération", 8.5)
        barre(dessin, x, 14.5 * mm, large - x, 9.5 * mm, [(comptes[cle], couleur, encre) for cle, _, couleur, encre in etats], total, True)
        # La part suit le nombre : la barre montre les proportions, la légende les chiffre.
        legende(dessin, x, 6 * mm, [(libelle, couleur, f"{comptes[cle]} · {fmt_pct(_part(comptes[cle], total))}") for cle, libelle, couleur, _ in etats])
        return dessin

    def carte_criteres() -> Drawing:
        criteres = d["criteres"]
        colonne = large / max(len(criteres), 4)
        # Moins de quatre critères (une seule catégorie) : les anneaux restent centrés.
        marge = (large - colonne * len(criteres)) / 2
        dessin = Drawing(large, 41 * mm)
        for rang, c in enumerate(criteres):
            cx = marge + colonne * rang + colonne / 2
            part = _part(c["conformes"], c["soumis"])
            anneau(dessin, cx, 28.5 * mm, 12 * mm, 2.8 * mm, part)
            texte(dessin, cx, 27.1 * mm, fmt_pct(part), 11, True, marine, "middle")
            # Un libellé plus large que sa colonne passe sur deux lignes au lieu d'empiéter.
            y = 11.6 * mm
            for morceau in lignes_a_largeur(c["libelle"], "Helvetica-Bold", 7.8, colonne - 3 * mm):
                texte(dessin, cx, y, morceau, 7.8, True, marine, "middle")
                y -= 3.4 * mm
            texte(dessin, cx, y - 0.6 * mm, f"{c['conformes']} {c['ok']} · {c['defauts']} {c['ko']}", 7.2, False, gris, "middle")
            if c["inconnus"]:
                texte(dessin, cx, y - 4.4 * mm, f"{c['inconnus']} non renseigné{'s' if c['inconnus'] > 1 else ''} ({fmt_pct(_part(c['inconnus'], c['soumis']))})", 6.8, False, gris, "middle")
        return dessin

    def carte_categories() -> Drawing:
        lignes = d["par_categorie"]
        pas = 7.2 * mm
        dessin = Drawing(large, 6 * mm + pas * len(lignes))
        legende(dessin, 0, dessin.height - 3.4 * mm, [(libelle, couleur, "") for _, libelle, couleur, _ in etats])
        y = dessin.height - 6 * mm
        for ligne in lignes:
            y -= pas
            texte(dessin, 0, y + 2.2 * mm, ligne["categorie"], 8, True, marine)
            barre(dessin, 32 * mm, y + 0.4 * mm, large - 46 * mm, 5.8 * mm, [(ligne[cle], couleur, encre) for cle, _, couleur, encre in etats], ligne["total"], True)
            texte(dessin, large, y + 2.2 * mm, str(ligne["total"]), 8.5, True, marine, "end")
        return dessin

    def carte_profil() -> Drawing:
        profils = d["profil"]
        colonne = large / 3
        dessin = Drawing(large, 27 * mm)
        for rang, (rubrique, aide, parts) in enumerate(profils):
            x = colonne * rang
            somme = sum(n for _, n in parts)
            texte(dessin, x, 22.5 * mm, rubrique, 9, True, marine)
            texte(dessin, x + stringWidth(rubrique, "Helvetica-Bold", 9) + 2 * mm, 22.5 * mm, f"{aide} · {somme}", 7.2)
            # Deux parts nommées, puis « Non renseigné » s'il y en a : le gris lui revient toujours.
            teintes = TEINTES_PROFIL[:len(parts)]
            barre(dessin, x, 15.6 * mm, colonne - 8 * mm, 4 * mm, [(n, teinte, "FFFFFF") for (_, n), teinte in zip(parts, teintes)], somme, False)
            legende(dessin, x, 9.4 * mm, [(libelle, teinte, f"{n} · {fmt_pct(_part(n, somme))}") for (libelle, n), teinte in zip(parts, teintes)], pas=4.6 * mm)
        return dessin

    def lignes_a_largeur(contenu: str, police: str, taille: float, largeur_max: float) -> list[str]:
        mots, lignes = contenu.split(), [""]
        for mot in mots:
            essai = f"{lignes[-1]} {mot}".strip()
            if lignes[-1] and stringWidth(essai, police, taille) > largeur_max:
                lignes.append(mot)
            else:
                lignes[-1] = essai
        return lignes

    def carte(titre: str, aide: str, dessin: Drawing) -> KeepTogether:
        """Carte encadrée, dans le dessin de la fiche d'informations : bandeau pâle portant
        le titre et, à droite, ce que le graphique mesure ; le graphique dessous."""
        t = Table(
            [[Paragraph(escape(titre), titre_carte), Paragraph(escape(aide), aide_carte)], [dessin, ""]],
            colWidths=[utile * 0.4, utile * 0.6], hAlign="LEFT",
        )
        t.setStyle(TableStyle([
            ("SPAN", (0, 1), (1, 1)),
            ("BOX", (0, 0), (-1, -1), 0.8, filet),
            ("BACKGROUND", (0, 0), (-1, 0), piste),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, marque),
            ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), marge_carte),
            ("RIGHTPADDING", (0, 0), (-1, -1), marge_carte),
            ("TOPPADDING", (0, 0), (-1, 0), 3.5),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 3.5),
            ("TOPPADDING", (0, 1), (-1, 1), 7),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 5),
        ]))
        return KeepTogether([t, Spacer(1, 3 * mm)])

    def pastille_conclusion(valeur: Any) -> tuple[str, str] | None:
        """Fond pâle et encre soutenue de la conclusion, comme les badges d'état d'Odoo."""
        classe = classe_conclusion(valeur)
        libelle = _maj(valeur)
        if classe == verdict_engine.INSCRIT or libelle == "EN RÈGLE":
            return "E7F5E7", "0A7A0A"
        if classe == verdict_engine.NON_INSCRIT or libelle == "NON EN RÈGLE":
            return "FBE9E9", "A82E2E"
        if classe == verdict_engine.A_DELIBERER or libelle == "À DÉLIBÉRER":
            return "FEF3D7", "805300"
        return ("F1F0EB", "5B5A52") if _txt(valeur) else None

    def liste(entetes: list[str], lignes: list[list[Any]], tailles: list[float]) -> Table:
        """Tableau à la manière d'Odoo : en-tête sans aplat souligné d'un filet marqué,
        lignes séparées d'un filet fin, aucun quadrillage vertical."""
        rang_conclusion = entetes.index("Conclusion") if "Conclusion" in entetes else None
        contenu = [[Paragraph(escape(e), entete) for e in entetes]]
        styles_cellules: list[tuple] = []
        for i, ligne in enumerate(lignes, start=1):
            rangee = []
            for j, valeur in enumerate(ligne):
                pastille = pastille_conclusion(valeur) if j == rang_conclusion else None
                if pastille:
                    fond, encre = pastille
                    rangee.append(Paragraph(f'<font color="#{encre}"><b>{escape(_txt(valeur))}</b></font>', cellule_centree))
                    styles_cellules.append(("BACKGROUND", (j, i), (j, i), HexColor(f"#{fond}")))
                else:
                    rangee.append(Paragraph(escape(_txt(valeur)), cellule))
            contenu.append(rangee)
        t = Table(contenu, colWidths=[taille * mm for taille in tailles], repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("VALIGN", (0, 0), (-1, 0), "BOTTOM"),
            ("LINEBELOW", (0, 0), (-1, 0), 1.2, marine),
            ("LINEBELOW", (0, 1), (-1, -1), 0.4, filet),
            ("TOPPADDING", (0, 0), (-1, -1), 3.2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3.2),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            *[("BACKGROUND", (0, i), (-1, i), HexColor(f"#{GRIS_CLAIR}")) for i in range(2, len(contenu), 2)],
            *styles_cellules,
        ]))
        return t

    def bloc_informations(paires: list[tuple[str, str]]) -> Table:
        """Fiche d'identité du rapport : un tableau encadré, libellés sur fond pâle, valeurs dessous."""
        etiquette = ParagraphStyle("info_lib", fontName="Helvetica-Bold", fontSize=6.8, leading=9, textColor=marque)
        valeur = ParagraphStyle("info_val", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=marine)
        t = Table(
            [[Paragraph(escape(libelle.upper()), etiquette) for libelle, _ in paires],
             [Paragraph(escape(contenu), valeur) for _, contenu in paires]],
            # Le périmètre, premier, porte les filtres : il prend deux parts de largeur.
            colWidths=[utile * (2 if rang == 0 else 1) / (len(paires) + 1) for rang in range(len(paires))], hAlign="LEFT",
        )
        t.setStyle(TableStyle([
            ("BOX", (0, 0), (-1, -1), 0.8, filet),
            ("INNERGRID", (0, 0), (-1, -1), 0.5, filet),
            ("BACKGROUND", (0, 0), (-1, 0), piste),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, marque),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, 0), 4),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 3),
            ("TOPPADDING", (0, 1), (-1, 1), 5),
            ("BOTTOMPADDING", (0, 1), (-1, 1), 6),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]))
        return t

    def entete_page(canvas) -> None:
        """Logo à gauche, organisation à droite, filet de marque : sur chaque page, comme Odoo."""
        haut = hauteur - 10 * mm
        if ctx.logo:
            try:
                canvas.drawImage(ImageReader(io.BytesIO(ctx.logo)), 15 * mm, haut - 14 * mm, width=30 * mm, height=14 * mm, preserveAspectRatio=True, anchor="w", mask="auto")
            except (OSError, ValueError):
                pass  # Un logo illisible ne doit pas priver du rapport.
        canvas.setFillColor(marine)
        canvas.setFont("Helvetica-Bold", 9.5)
        canvas.drawRightString(largeur - 15 * mm, haut - 4.5 * mm, ctx.organisation[:80])
        if ctx.contact:
            canvas.setFont("Helvetica", 7)
            canvas.setFillColor(gris)
            canvas.drawRightString(largeur - 15 * mm, haut - 9 * mm, ctx.contact[:120])
        canvas.setStrokeColor(marque)
        canvas.setLineWidth(1.4)
        canvas.line(15 * mm, haut - 16.5 * mm, largeur - 15 * mm, haut - 16.5 * mm)

    def filigrane(canvas) -> None:
        """« PROJET » en travers de la page, là où le définitif porte la signature."""
        canvas.saveState()
        canvas.setFillColor(HexColor("#B91C1C"), alpha=0.08)
        canvas.setFont("Helvetica-Bold", 110)
        canvas.translate(largeur / 2, hauteur / 2)
        canvas.rotate(45)
        canvas.drawCentredString(0, -38, "PROJET")
        canvas.restoreState()

    def habillage(canvas, doc) -> None:
        canvas.saveState()
        entete_page(canvas)
        canvas.restoreState()

    class CanevasPagine(Canvas):
        """Retient chaque page pour écrire « Page x / y » une fois le total connu."""

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self):
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            nombre_pages = len(self._pages)
            for etat in self._pages:
                self.__dict__.update(etat)
                self._pied(nombre_pages)
                super().showPage()
            super().save()

        def _pied(self, nombre_pages: int) -> None:
            self.saveState()
            self.setStrokeColor(filet)
            self.setLineWidth(0.5)
            self.line(15 * mm, 14 * mm, largeur - 15 * mm, 14 * mm)
            self.setFont("Helvetica", 7)
            self.setFillColor(gris)
            self.drawCentredString(largeur / 2, 9.5 * mm, f"{titre_rapport(ctx)} · situation du {fdate(ctx.date_situation)} · {'usage interne' if ctx.definitif else 'projet non signé'}")
            self.setFillColor(marine)
            self.setFont("Helvetica-Bold", 7)
            self.drawRightString(largeur - 15 * mm, 9.5 * mm, f"Page {self._pageNumber} / {nombre_pages}")
            self.restoreState()
            # Le filigrane, sur la dernière page seulement : celle qui porterait la signature.
            if not ctx.definitif and self._pageNumber == nombre_pages:
                filigrane(self)

    class BlocSignature(Flowable):
        """La zone de signature, alignée à droite : chaque image à la place et à la taille
        choisies dans « Signature et sceau », l'une sur l'autre dans l'ordre choisi."""

        def __init__(self, signature: Signature):
            super().__init__()
            self.signature = signature
            self.placement = signature.placement()

        def wrap(self, disponible_largeur, disponible_hauteur):
            self.largeur = disponible_largeur
            return disponible_largeur, ZONE_HAUTEUR_MM * mm

        def _poser(self, contenu: bytes | None, genre: str) -> None:
            if not contenu:
                return
            try:
                lecteur = ImageReader(io.BytesIO(contenu))
                l_px, h_px = lecteur.getSize()
                place = self.placement[genre]
                l = place["largeur"] * mm
                h = l * h_px / l_px
                gauche = self.largeur - ZONE_LARGEUR_MM * mm
                hauteur_zone = ZONE_HAUTEUR_MM * mm
                self.canv.drawImage(
                    lecteur, gauche + place["x"] * mm - l / 2, hauteur_zone - place["y"] * mm - h / 2,
                    width=l, height=h, mask="auto",
                )
            except (OSError, ValueError, ZeroDivisionError):
                pass  # Une image illisible ne prive pas du rapport : la place reste blanche.

        def draw(self):
            ordre = [("signature", self.signature.image), ("sceau", self.signature.sceau)]
            if not self.placement["sceau_dessus"]:
                ordre.reverse()
            for genre, contenu in ordre:
                self._poser(contenu, genre)

    tampon = io.BytesIO()
    doc = SimpleDocTemplate(
        tampon, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=33 * mm, bottomMargin=20 * mm,
        title=titre_rapport(ctx), author=ctx.organisation,
    )
    perimetre = " · ".join(filter(None, [ctx.categorie, libelle_filtre(ctx)])) or "Toutes catégories"
    S: list[Any] = [
        # Titre aligné à gauche, couleur de marque, sans soulignement : la sobriété d'un document Odoo.
        Paragraph(escape(titre_rapport(ctx)), ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=19, leading=24, textColor=marque, spaceAfter=7)),
        *([] if ctx.definitif else [Paragraph(escape(MENTION_PROJET), ParagraphStyle("projet", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=HexColor("#B91C1C"), spaceAfter=6))]),
        bloc_informations([
            ("Périmètre", perimetre),
            ("Situation du", fdate(ctx.date_situation)),
            ("Source", ctx.source or "—"),
            ("Généré le", fdate(ctx.genere_le)),
            ("Membres", str(total)),
        ]),
        Spacer(1, 4 * mm),
    ]

    # D'abord la synthèse graphique, comme sur la page Tableau : elle tient la première page.
    if total:
        S.append(Paragraph(escape(TITRE_SYNTHESE), h1))
        S.append(Spacer(1, 1.5 * mm))
        S.append(carte("Conformité de la base", f"Tableau {verdict_engine.annee_tableau(ctx.exercice)} · {total} membres", carte_conformite()))
        if d["criteres"]:
            S.append(carte("Conformité par critère", "Part des membres soumis au critère qui le remplissent", carte_criteres()))
        if len(d["par_categorie"]) > 1:
            S.append(carte("Conclusions par catégorie", "Répartition en pourcentage ; le nombre de membres à droite", carte_categories()))
        if d["profil"]:
            S.append(carte("Profil des membres", "Qui compose la base de l'exercice", carte_profil()))
    else:
        S.append(Paragraph("Aucun membre dans ce périmètre.", corps))

    # Ensuite la liste : chaque section ouvre sa page.
    tailles = {
        "N°": 7, "N° d'ordre": 20, "En exercice": 17, "Cotisation": 15, "Assurance valide": 15, "Chiffre d'affaires": 14,
        "Conclusion": 21, COLONNE_HEURES: 15, "NIF": 18, "Catégorie": 24, "Année du retour": 16, "Régularisation": 44,
    }
    for section in sections_a_lister(d):
        S.append(PageBreak())
        S.append(Paragraph(escape(section["titre"]), h1))
        S.append(Paragraph(f"{section['total']} membres" + (f" · {section['aide']}" if section.get("aide") else ""), petit))
        # L'ancienneté reste dans l'Excel et dans la synthèse graphique, pas dans la liste du PDF.
        masque = {"N° téléphone", "E-mail", "Sexe", "Ancienneté", "Raison sociale", "Associé gérant", "Cabinet d'attache", "Employeur"} | ({"NIF"} if section["categorie"] != "EC Indépendant" else set())
        gardees = [
            i for i, entete_ in enumerate(section["entetes"])
            if entete_ not in masque and not (entete_ == "Cotisation" and not any(ligne[i] for ligne in section["lignes"]))
        ]
        occupe = sum(tailles.get(section["entetes"][i], 0) for i in gardees)
        tailles_pdf = [tailles.get(section["entetes"][i], 180 - occupe) for i in gardees]
        lignes_liste = [["" if ligne[i] is None else (heures_txt(ligne[i]) if isinstance(ligne[i], float) else ligne[i]) for i in gardees] for ligne in section["lignes"]]
        S.append(liste([section["entetes"][i] for i in gardees], lignes_liste, tailles_pdf))

    signature = signature_affichee(ctx)
    if signature:
        signe = ParagraphStyle("signe", fontName="Helvetica-Bold", fontSize=9.5, leading=13, textColor=marine, alignment=TA_RIGHT)
        qualite = ParagraphStyle("qualite", parent=signe, fontName="Helvetica")
        commission, titre_president, *nom = signature.lignes()
        S.append(KeepTogether([
            Spacer(1, 10 * mm),
            Paragraph(escape(commission), signe),
            Paragraph(escape(titre_president), qualite),
            # Sans image, la place reste blanche pour signer à la main.
            BlocSignature(signature) if (signature.image or signature.sceau) else Spacer(1, 14 * mm),
            *[Paragraph(escape(n), signe) for n in nom],
        ]))

    doc.build(S, onFirstPage=habillage, onLaterPages=habillage, canvasmaker=CanevasPagine)
    return tampon.getvalue()
