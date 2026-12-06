"""Transferts de membres entre conseils : deux conseils dans l'application, ou un seul."""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.organisation import Organisation
from app.modules.tableau import transferts as T
from app.modules.tableau.models import TableauSortieMembre
from app.modules.tableau.sorties import annuler_sortie, declarer_sortie


async def _conseil(db, nom: str) -> Organisation:
    conseil = Organisation(nom=nom, slug=f"ct-{uuid.uuid4().hex[:8]}")
    db.add(conseil)
    await db.flush()
    return conseil


def _numero() -> str:
    return f"EC/19.{uuid.uuid4().int % 100000:05d}"


async def _sortie(db, organisation_id: int, numero: str) -> TableauSortieMembre | None:
    return (await db.execute(
        select(TableauSortieMembre).where(
            TableauSortieMembre.organisation_id == organisation_id,
            TableauSortieMembre.numero_ordre == numero.replace(" ", "").upper(),
        )
    )).scalar_one_or_none()


async def _creer(db, user, organisation_id: int, numero: str, **options):
    valeurs = {
        "numero_ordre": numero, "nom": "MUKENDI Paul", "categorie": "EC Cabinet", "sens": "depart",
        "autre_conseil_id": None, "autre_conseil_libelle": None, "date_effet": date(2026, 6, 1),
        "reference": None, "observation": None, "valider_seul": False, "piece": None,
    }
    return await T.creer(db, user, organisation_id, "tenant-test", **{**valeurs, **options})


@pytest.mark.asyncio
async def test_deux_conseils_dans_l_application(db_session, test_admin_user):
    origine = await _conseil(db_session, "Conseil Origine Test")
    destination = await _conseil(db_session, "Conseil Destination Test")
    numero = _numero()

    transfert = await _creer(db_session, test_admin_user, origine.id, numero, autre_conseil_id=destination.id)
    assert transfert.statut == "EN_COURS"
    vu_origine = T.transfert_payload(transfert, origine.id)
    vu_destination = T.transfert_payload(transfert, destination.id)
    assert (vu_origine["mon_role"], vu_origine["peut_decider"]) == ("origine", False)
    assert (vu_destination["mon_role"], vu_destination["peut_decider"]) == ("destination", True)
    # Pas encore de sortie : la destination n'a pas accepté.
    assert await _sortie(db_session, origine.id, numero) is None

    # Le conseil d'origine ne peut pas décider à la place de l'autre.
    with pytest.raises(HTTPException):
        await T.decider(db_session, test_admin_user, origine.id, transfert.id, accord=True, motif=None)

    transfert = await T.decider(db_session, test_admin_user, destination.id, transfert.id, accord=True, motif=None)
    assert transfert.statut == "VALIDE"
    sortie = await _sortie(db_session, origine.id, numero)
    assert sortie is not None and sortie.situation == "TRANSFERE" and sortie.transfert_id == transfert.id
    assert sortie.conseil_destination == "Conseil Destination Test"

    # La sortie posée par le transfert ne se modifie ni ne s'annule à la main.
    with pytest.raises(HTTPException):
        await annuler_sortie(db_session, test_admin_user, origine.id, sortie.id)

    transfert = await T.annuler(db_session, test_admin_user, destination.id, transfert.id, motif="Erreur de saisie")
    assert transfert.statut == "ANNULE"
    assert await _sortie(db_session, origine.id, numero) is None


@pytest.mark.asyncio
async def test_seul_quand_l_autre_conseil_n_a_pas_l_application(db_session, test_admin_user):
    ici = await _conseil(db_session, "Conseil Seul Test")
    numero = _numero()

    with pytest.raises(HTTPException) as sans_confirmation:
        await _creer(db_session, test_admin_user, ici.id, numero, autre_conseil_libelle="Conseil Provincial du Kasaï", reference="Lettre 12/2026")
    assert "seul" in sans_confirmation.value.detail
    with pytest.raises(HTTPException) as sans_reference:
        await _creer(db_session, test_admin_user, ici.id, numero, autre_conseil_libelle="Conseil Provincial du Kasaï", valider_seul=True)
    assert "référence" in sans_reference.value.detail

    depart = await _creer(
        db_session, test_admin_user, ici.id, numero,
        autre_conseil_libelle="Conseil Provincial du Kasaï", valider_seul=True, reference="Lettre 12/2026",
    )
    assert depart.statut == "VALIDE"
    assert T.transfert_payload(depart, ici.id)["valide_seul"] is True
    assert (await _sortie(db_session, ici.id, numero)).conseil_destination == "Conseil Provincial du Kasaï"

    # Arrivée d'un conseil absent : validée seule, aucune sortie à poser.
    autre_numero = _numero()
    arrivee = await _creer(
        db_session, test_admin_user, ici.id, autre_numero, sens="arrivee",
        autre_conseil_libelle="Conseil Provincial du Katanga", valider_seul=True, reference="Décision 3/2026",
    )
    assert arrivee.statut == "VALIDE"
    assert (arrivee.origine_id, arrivee.destination_id) == (None, ici.id)
    assert await _sortie(db_session, ici.id, autre_numero) is None


@pytest.mark.asyncio
async def test_refus_doublon_et_membre_deja_sorti(db_session, test_admin_user):
    origine = await _conseil(db_session, "Conseil Refus Test")
    destination = await _conseil(db_session, "Conseil Refus Destination")
    numero = _numero()
    transfert = await _creer(db_session, test_admin_user, origine.id, numero, autre_conseil_id=destination.id)

    with pytest.raises(HTTPException) as doublon:
        await _creer(db_session, test_admin_user, origine.id, numero, autre_conseil_id=destination.id)
    assert "déjà en cours" in doublon.value.detail
    with pytest.raises(HTTPException) as sans_motif:
        await T.decider(db_session, test_admin_user, destination.id, transfert.id, accord=False, motif="  ")
    assert "motif" in sans_motif.value.detail
    refuse = await T.decider(db_session, test_admin_user, destination.id, transfert.id, accord=False, motif="Dossier incomplet")
    assert (refuse.statut, refuse.motif_cloture) == ("REFUSE", "Dossier incomplet")

    decede = _numero()
    await declarer_sortie(
        db_session, test_admin_user, origine.id, "tenant-test", numero_ordre=decede, nom="DÉCÉDÉ Test",
        categorie="EC Cabinet", situation="DECEDE", date_effet=date(2026, 1, 5), lieu_deces="Kinshasa",
    )
    with pytest.raises(HTTPException) as sorti:
        await _creer(db_session, test_admin_user, origine.id, decede, autre_conseil_id=destination.id)
    assert "sorti du Tableau" in sorti.value.detail


@pytest.mark.asyncio
async def test_retour_dans_le_conseil_quitte_puis_annulation(db_session, test_admin_user):
    a = await _conseil(db_session, "Conseil Aller Test")
    b = await _conseil(db_session, "Conseil Retour Test")
    numero = _numero()
    aller = await _creer(db_session, test_admin_user, a.id, numero, autre_conseil_id=b.id, date_effet=date(2025, 3, 1))
    await T.decider(db_session, test_admin_user, b.id, aller.id, accord=True, motif=None)
    assert (await _sortie(db_session, a.id, numero)).situation == "TRANSFERE"

    retour = await _creer(db_session, test_admin_user, b.id, numero, autre_conseil_id=a.id, date_effet=date(2026, 3, 1))
    retour = await T.decider(db_session, test_admin_user, a.id, retour.id, accord=True, motif=None)
    assert retour.statut == "VALIDE"
    # Revenu en A : sa sortie y disparaît ; il sort de B.
    assert await _sortie(db_session, a.id, numero) is None
    assert (await _sortie(db_session, b.id, numero)).conseil_destination == "Conseil Aller Test"

    await T.annuler(db_session, test_admin_user, a.id, retour.id, motif="Retour non confirmé")
    assert await _sortie(db_session, b.id, numero) is None
    restauree = await _sortie(db_session, a.id, numero)
    assert restauree is not None and restauree.transfert_id == aller.id and restauree.date_effet == date(2025, 3, 1)


@pytest.mark.asyncio
async def test_un_conseil_tiers_ne_voit_rien(db_session, test_admin_user):
    origine = await _conseil(db_session, "Conseil Visible Test")
    destination = await _conseil(db_session, "Conseil Visible Destination")
    tiers = await _conseil(db_session, "Conseil Tiers Test")
    transfert = await _creer(db_session, test_admin_user, origine.id, _numero(), autre_conseil_id=destination.id)

    role = test_admin_user.role
    test_admin_user.role = "admin"  # pas super admin : le filtre par conseil s'applique
    try:
        assert transfert.id not in [t["id"] for t in await T.lister(db_session, test_admin_user, tiers.id)]
        assert transfert.id in [t["id"] for t in await T.lister(db_session, test_admin_user, destination.id)]
        with pytest.raises(HTTPException) as cache:
            await T.decider(db_session, test_admin_user, tiers.id, transfert.id, accord=True, motif=None)
        assert cache.value.status_code == 404
    finally:
        test_admin_user.role = role


@pytest.mark.asyncio
async def test_routes(app_client, admin_access_token, db_session, test_admin_user):
    session = {"Authorization": f"Bearer {admin_access_token}"}
    numero = _numero()
    assert (await app_client.get("/api/v1/tableau/transferts")).status_code == 401
    cree = await app_client.post(
        "/api/v1/tableau/transferts", headers=session,
        data={
            "numero_ordre": numero, "nom": "KABONGO Jean", "sens": "depart", "date_effet": "2026-05-01",
            "autre_conseil_libelle": "Conseil Provincial de l'Équateur", "valider_seul": "true", "reference": "Lettre 7/2026",
        },
        files={"piece": ("lettre.pdf", b"%PDF-1.4 test", "application/pdf")},
    )
    assert cree.status_code == 201, cree.text
    corps = cree.json()
    assert corps["statut"] == "VALIDE" and corps["a_piece"] is True and corps["mon_role"] == "origine"
    liste = await app_client.get("/api/v1/tableau/transferts", headers=session)
    assert corps["id"] in [t["id"] for t in liste.json()]
    piece = await app_client.get(f"/api/v1/tableau/transferts/{corps['id']}/piece", headers=session)
    assert piece.status_code == 200 and piece.content.startswith(b"%PDF")
    annule = await app_client.post(f"/api/v1/tableau/transferts/{corps['id']}/annulation", headers=session, json={"motif": "Test"})
    assert annule.status_code == 200 and annule.json()["statut"] == "ANNULE"
    assert (await app_client.get("/api/v1/tableau/transferts/conseils", headers=session)).status_code == 200


@pytest.mark.asyncio
async def test_la_sortie_transferee_passe_le_schema_de_la_base(db_session, test_admin_user):
    from app.modules.tableau.schemas import TableauSortieOut
    from app.modules.tableau.sorties import sortie_payload

    ici = await _conseil(db_session, "Conseil Schéma Test")
    numero = _numero()
    await _creer(
        db_session, test_admin_user, ici.id, numero,
        autre_conseil_libelle="Conseil Provincial du Kwilu", valider_seul=True, reference="Lettre 1/2026",
    )
    sortie = TableauSortieOut.model_validate(sortie_payload(await _sortie(db_session, ici.id, numero)))
    assert sortie.situation == "TRANSFERE"
    assert sortie.libelle == "Transféré vers Conseil Provincial du Kwilu le 01/06/2026"


@pytest.mark.asyncio
async def test_le_membre_arrive_par_transfert_figure_dans_la_base(db_session, test_admin_user):
    from app.modules.tableau.repository import list_membres_a_completer

    ici = await _conseil(db_session, "Conseil Accueil Base Test")
    numero = _numero()
    await _creer(
        db_session, test_admin_user, ici.id, numero, sens="arrivee", nom="KAMBALE Test",
        autre_conseil_libelle="Conseil Provincial du Nord-Kivu", valider_seul=True, reference="Lettre 9/2026",
    )
    lignes, resume = await list_membres_a_completer(db_session, [ici.id], "2026")
    assert [(l.numero_ordre, l.nom, l.source_file_name) for l in lignes] == [
        (numero.upper(), "KAMBALE Test", "Transfert depuis Conseil Provincial du Nord-Kivu"),
    ]
    assert (resume["total"], resume["imports"]) == (1, [])
    # Avant l'année de la date d'effet, il n'y est pas encore.
    assert (await list_membres_a_completer(db_session, [ici.id], "2025"))[0] == []
    # Filtre « personnes morales » : il n'y est pas.
    assert (await list_membres_a_completer(db_session, [ici.id], "2026", personne="morale"))[0] == []


@pytest.mark.asyncio
async def test_la_base_par_l_api_trouve_le_membre_arrive(app_client, admin_access_token):
    """La route de la Base, recherche par N° d'ordre : la ligne sans import ne la fait pas tomber."""
    session = {"Authorization": f"Bearer {admin_access_token}"}
    numero = _numero()
    cree = await app_client.post(
        "/api/v1/tableau/transferts", headers=session,
        data={
            "numero_ordre": numero, "nom": "KAMBALE Api", "sens": "arrivee", "date_effet": "2026-03-01",
            "autre_conseil_libelle": "Conseil Provincial du Nord-Kivu", "valider_seul": "true", "reference": "Lettre 4/2026",
        },
    )
    assert cree.status_code == 201, cree.text
    base = await app_client.get(
        "/api/v1/tableau/base", headers=session,
        params={"q": f" {numero}", "situation": "en_exercice", "exercice": "2026", "limit": 15},
    )
    assert base.status_code == 200, base.text
    membres = base.json()["membres_a_completer"]
    assert [(m["numero_ordre"], m["import_id"], m["source_file_name"]) for m in membres] == [
        (numero, None, "Transfert depuis Conseil Provincial du Nord-Kivu"),
    ]


@pytest.mark.asyncio
async def test_la_fiche_vient_du_registre_quand_l_origine_est_hors_application(db_session, test_admin_user):
    from app.models.expert_comptable import ExpertComptable
    from app.modules.tableau.repository import list_membres_a_completer

    ici = await _conseil(db_session, "Conseil Fiche Registre Test")
    numero = _numero()
    db_session.add(ExpertComptable(
        numero_ordre=numero, nom_denomination="KAMBALE Registre", type_ec="EC", statut_professionnel="Indépendant",
        sexe="F", email="kambale@exemple.org", telephone="+243990000000", province_attache="Nord-Kivu",
        cabinet_attache="CABINET NORD",
    ))
    await db_session.flush()
    trouve = await T.rechercher_membre(db_session, ici.id, numero)
    assert (trouve["source"], trouve["categorie"]) == ("registre", "EC Indépendant")

    transfert = await _creer(
        db_session, test_admin_user, ici.id, numero, sens="arrivee", nom="KAMBALE Registre", categorie=None,
        autre_conseil_libelle="Conseil Provincial du Nord-Kivu", valider_seul=True, reference="Lettre 5/2026",
    )
    assert transfert.fiche["source"] == "registre" and transfert.categorie == "EC Indépendant"
    (ligne,), _ = await list_membres_a_completer(db_session, [ici.id], "2026")
    assert (ligne.categorie, ligne.sexe, ligne.email, ligne.telephone, ligne.cabinet) == (
        "EC Indépendant", "F", "kambale@exemple.org", "+243990000000", "CABINET NORD",
    )
    # La province d'origine n'est pas reprise : ce n'est plus la sienne.
    assert ligne.province is None


@pytest.mark.asyncio
async def test_la_fiche_vient_du_conseil_d_origine_avec_ses_corrections(db_session, admin_isole):
    from app.modules.tableau import corrections
    from app.modules.tableau.repository import list_membres_a_completer
    from test_tableau_corrections import _pp

    numero = _numero()
    origine_id = admin_isole.organisation_id
    await _pp(db_session, admin_isole, [numero, "MBUYI Origine", "salarié", "M", "mbuyi@exemple.org", "Kinshasa", "oui"], date(2026, 10, 31))
    membre = await corrections.situation_du_membre(db_session, origine_id, "2026", numero)
    await corrections.corriger(db_session, admin_isole, origine_id, membre=membre, changes={"sexe": "F"}, motif="Erreur de fichier")

    destination = await _conseil(db_session, "Conseil Fiche Origine Test")
    transfert = await _creer(
        db_session, admin_isole, origine_id, numero, nom="MBUYI Origine", categorie=None, autre_conseil_id=destination.id,
    )
    await T.decider(db_session, admin_isole, destination.id, transfert.id, accord=True, motif=None)
    assert transfert.fiche["source"] == "conseil"
    (ligne,), _ = await list_membres_a_completer(db_session, [destination.id], "2026")
    assert (ligne.categorie, ligne.sexe, ligne.email) == ("EC Salarié", "F", "mbuyi@exemple.org")
