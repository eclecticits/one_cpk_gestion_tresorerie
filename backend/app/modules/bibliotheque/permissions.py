"""Droits du module Bibliothèque.

Tous les codes naissent au lot 1, y compris ceux des lots suivants : ils sont
semés sans être attribués, l'administrateur les coche dans Paramètres.
"""

from __future__ import annotations

BIBLIOTHEQUE_PERMISSIONS: list[tuple[str, str]] = [
    ("menu_bibliotheque", "Accès au module Bibliothèque"),
    ("bibliotheque.view", "Bibliothèque : consulter le catalogue, les registres et les rapports"),
    ("bibliotheque.catalogue", "Bibliothèque : créer et modifier ouvrages, exemplaires et étiquettes"),
    ("bibliotheque.import", "Bibliothèque : importer un fichier Excel"),
    ("bibliotheque.prets", "Bibliothèque : prêter, rendre, prolonger, réserver"),
    ("bibliotheque.deroger", "Bibliothèque : passer outre une règle, avec motif"),
    ("bibliotheque.lecteurs", "Bibliothèque : gérer les lecteurs et les visites"),
    ("bibliotheque.recolement", "Bibliothèque : mener un récolement"),
    ("bibliotheque.retirer", "Bibliothèque : retirer un exemplaire"),
    ("bibliotheque.export", "Bibliothèque : exporter en PDF et en Excel"),
    ("bibliotheque.settings", "Bibliothèque : régler le module"),
    ("bibliotheque.view_audit_logs", "Bibliothèque : consulter le journal"),
]

BIBLIOTHEQUE_PERMISSION_CODES = tuple(code for code, _ in BIBLIOTHEQUE_PERMISSIONS)
