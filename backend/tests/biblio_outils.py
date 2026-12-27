"""Outils communs aux tests de la bibliothèque."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.models.organisation import Organisation
from app.models.organisation_settings import OrganisationSettings
from app.models.rbac import Permission, Role
from app.models.user import User

API = "/api/v1/bibliotheque"
PUBLIC = "/api/v1/public/bibliotheque"


@dataclass
class Biblio:
    """Une organisation neuve, son administrateur et ses appels authentifiés."""

    client: AsyncClient
    org_id: int
    org_uuid: str
    slug: str
    user_id: uuid.UUID
    entetes: dict
    envois: list = field(default_factory=list)

    async def appel(self, methode: str, chemin: str, *, attendu: int | None = None, **options):
        reponse = await self.client.request(methode, f"{API}{chemin}", headers=self.entetes, **options)
        if attendu is not None:
            assert reponse.status_code == attendu, f"{methode} {chemin} : {reponse.status_code} {reponse.text}"
        return reponse

    async def lire(self, chemin: str, **params):
        return (await self.appel("GET", chemin, attendu=200, params=params)).json()

    async def domaine(self, code: str = "AUD") -> int:
        return next(d["id"] for d in await self.lire("/domaines") if d["code"] == code)

    async def ouvrage(self, titre: str = "Audit légal", *, nombre: int = 1, exemplaire: dict | None = None, **champs) -> dict:
        corps = {"titre": titre, "domaine_id": await self.domaine(), **champs}
        if nombre:
            corps["exemplaires"] = {"nombre": nombre, **(exemplaire or {})}
        return (await self.appel("POST", "/ouvrages", attendu=201, json=corps)).json()


    async def exemplaire(self, titre: str = "Audit légal", **champs) -> dict:
        """Un livre à un seul exemplaire : on rend l'exemplaire."""
        return (await self.ouvrage(titre, **champs))["exemplaires"][0]

    async def impetrant(self, nom: str = "KABEYA Anne", **champs) -> dict:
        corps = {"nom": nom, "email": f"{uuid.uuid4().hex[:10]}@example.com", "telephone": "+243810000000", **champs}
        return (await self.appel("POST", "/lecteurs", attendu=201, json=corps)).json()

    async def preter(self, lecteur_id: int, *exemplaire_ids: int, attendu: int = 201, **champs) -> dict:
        corps = {"lecteur_id": lecteur_id, "exemplaire_ids": list(exemplaire_ids), **champs}
        return (await self.appel("POST", "/prets", attendu=attendu, json=corps)).json()

    async def rendre(self, code: str, attendu: int = 200, **champs) -> dict:
        return (await self.appel("POST", "/retours", attendu=attendu, json={"code": code, **champs})).json()

    async def regle(self, **champs) -> None:
        """Une seule règle, générale, plus large que celles par défaut."""
        regle = {"max_prets": 5, "duree_jours": 14, "max_prolongations": 1, "max_reservations": 5, **champs}
        await self.appel("PUT", "/regles", attendu=200, json={"regles": [regle]})


async def creer_expert(engine, **champs) -> dict:
    """Une fiche du référentiel commun."""
    from app.models.expert_comptable import ExpertComptable

    valeurs = {
        "numero_ordre": f"EC/{uuid.uuid4().int % 100:02d}.{uuid.uuid4().int % 100000:05d}", "nom_denomination": "MBUYI Paul",
        "type_ec": "EC", "statut_professionnel": "Indépendant", "email": f"{uuid.uuid4().hex[:10]}@example.com",
        "telephone": "+243820000000", **champs,
    }
    async with AsyncSession(engine, expire_on_commit=False) as session:
        expert = ExpertComptable(**valeurs)
        session.add(expert)
        await session.commit()
        return {"id": str(expert.id), **valeurs}


async def sql(engine, requete: str, **parametres):
    """Écrit ou lit directement : reculer une date, compter des lignes."""
    from sqlalchemy import text

    async with engine.begin() as connexion:
        resultat = await connexion.execute(text(requete), parametres)
        return resultat.all() if resultat.returns_rows else resultat.rowcount


def entetes(user: User, org: Organisation) -> dict:
    jeton, _ = create_access_token(
        subject=str(user.id), role=user.role, org_id=org.id, org_uuid=str(org.uuid), org_slug=org.slug,
        plan_status="ACTIVE",
    )
    return {"Authorization": f"Bearer {jeton}"}


async def creer_biblio(engine, client: AsyncClient, *, modules: dict | None = None, actif: bool = True) -> Biblio:
    async with AsyncSession(engine, expire_on_commit=False) as session:
        org = Organisation(
            nom="Conseil de test", slug=f"biblio-{uuid.uuid4().hex[:10]}", is_active=True,
            plan_type="STANDARD", status_abonnement="ACTIVE",
        )
        session.add(org)
        await session.flush()
        session.add(
            OrganisationSettings(
                organisation_id=org.id,
                modules_config=modules if modules is not None else {"bibliotheque": {"enabled": actif}},
            )
        )
        user = _utilisateur(org, "admin")
        session.add(user)
        await session.commit()
        return Biblio(client, org.id, str(org.uuid), org.slug, user.id, entetes(user, org))


def _utilisateur(org: Organisation, role: str, role_id: int | None = None) -> User:
    return User(
        email=f"biblio-{uuid.uuid4().hex[:10]}@example.com", nom="Test", prenom="Biblio", role=role, role_id=role_id,
        organisation_id=org.id, active=True, is_email_verified=True, is_first_login=False, must_change_password=False,
    )


async def avec_droits(engine, biblio: Biblio, *codes: str) -> Biblio:
    """La même bibliothèque, vue par un agent qui n'a que ces permissions."""
    from sqlalchemy import select

    async with AsyncSession(engine, expire_on_commit=False) as session:
        org = await session.get(Organisation, biblio.org_id)
        role = Role(code=f"biblio_{uuid.uuid4().hex[:10]}", label="Test")
        role.permissions = []
        for code in codes:
            permission = await session.scalar(select(Permission).where(Permission.code == code))
            role.permissions.append(permission or Permission(code=code))
        session.add(role)
        await session.flush()
        user = _utilisateur(org, "agent", role.id)
        session.add(user)
        await session.commit()
        return Biblio(biblio.client, org.id, str(org.uuid), org.slug, user.id, entetes(user, org))
