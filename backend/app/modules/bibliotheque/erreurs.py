"""Erreurs métier du module, toutes au même format."""

from __future__ import annotations

from fastapi import HTTPException


def erreur(statut: int, code: str, message: str, **complements) -> HTTPException:
    return HTTPException(
        status_code=statut, detail={"code": code, "message": message, "blocages": [], **complements}
    )


def introuvable(quoi: str) -> HTTPException:
    # Même réponse pour ce qui n'existe pas et ce qui appartient à une autre organisation.
    return erreur(404, "INTROUVABLE", f"{quoi} introuvable.")


def conflit(code: str, message: str, **complements) -> HTTPException:
    return erreur(409, code, message, **complements)


def invalide(code: str, message: str) -> HTTPException:
    return erreur(422, code, message)
