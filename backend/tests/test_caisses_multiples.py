"""Caisses multiples : une caisse par défaut, d'autres à ajouter ou retirer.

Chaque caisse tient ses deux soldes et sa session ; tout mouvement de caisse
touche une caisse précise. Les transferts vont dans les quatre sens, caisse →
caisse et banque → banque compris, et la somme des caisses reste le solde
caisse de l'organisation.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import BackgroundTasks, HTTPException

from app.api.v1.endpoints.caisses import create_caisse, retirer_caisse, update_caisse
from app.api.v1.endpoints.clotures import _compute_balance
from app.api.v1.endpoints.sorties_fonds import create_sortie_fonds, update_sortie_statut
from app.api.v1.endpoints.transferts import create_transfert
from app.api.v1.endpoints.treasury import _recalculate_treasury_balances
from app.models.caisse_centrale import CaisseCentrale
from app.schemas.caisse import CaisseCreate, CaisseRetrait, CaisseUpdate
from app.schemas.sortie_fonds import SortieFondsCreate, SortieFondsStatusUpdate
from app.schemas.transfert import TransfertInterneCreate
from app.services.caisses import charger_caisse, soldes_agreges
from app.services.transferts_internes_service import create_transfer
from tests.test_sorties_banque_cloisonnees import _utilisateur, registre  # noqa: F401 (fixture)
from tests.test_treasury_flows import (
    _FakeRequest,
    _admin,
    _banque,
    _caisse,
    _depense_poste,
    _org,
    _requisition_source,
    _service,
)


async def _seconde_caisse(db, org, *, nom="Guichet", usd=Decimal("0"), cdf=Decimal("0"), ouverte=True):
    caisse = CaisseCentrale(
        organisation_id=org.id,
        nom=nom,
        is_default=False,
        solde_usd=usd,
        solde_cdf=cdf,
        est_ouverte=ouverte,
    )
    db.add(caisse)
    await db.flush()
    return caisse


def _transfert(**valeurs):
    base = dict(montant=Decimal("100"), devise="USD")
    base.update(valeurs)
    return TransfertInterneCreate(**base)


@pytest.mark.asyncio
async def test_la_sortie_debite_la_caisse_choisie_et_l_annulation_la_recredite(db_session, monkeypatch):
    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org, usd=Decimal("200"))
    await db.commit()
    user = await _admin(db, org)

    async def numero(*_a, **_k):
        return f"PAY-{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr("app.api.v1.endpoints.sorties_fonds.generate_document_number", numero)
    requisition = await _requisition_source(db, org, poste=poste, service=service, montant=Decimal("120"))
    sortie = await create_sortie_fonds(
        payload=SortieFondsCreate(
            type_sortie="autre",
            requisition_id=requisition.id,
            montant_paye=Decimal("120"),
            mode_paiement="cash",
            devise="USD",
            canal="CAISSE",
            caisse_id=guichet.id,
            motif="Achat au guichet",
            beneficiaire="Fournisseur",
            service_id=service.id,
            budget_poste_id=poste.id,
        ),
        request=_FakeRequest(),
        background_tasks=BackgroundTasks(),
        user=user,
        tenant_id=org.id,
        db=db,
    )
    await db.refresh(principale)
    await db.refresh(guichet)
    assert (principale.solde_usd, guichet.solde_usd) == (Decimal("500"), Decimal("80"))

    await update_sortie_statut(
        sortie_id=str(sortie.id),
        payload=SortieFondsStatusUpdate(statut="ANNULEE", motif_annulation="Erreur de saisie"),
        request=_FakeRequest(),
        user=user,
        tenant_id=org.id,
        db=db,
    )
    await db.refresh(principale)
    await db.refresh(guichet)
    assert (principale.solde_usd, guichet.solde_usd) == (Decimal("500"), Decimal("200"))


@pytest.mark.asyncio
async def test_sortie_refusee_si_la_caisse_choisie_ne_couvre_pas(db_session):
    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    await _caisse(db, org, usd=Decimal("1000"))
    guichet = await _seconde_caisse(db, org, usd=Decimal("50"))
    await db.commit()
    user = await _admin(db, org)
    requisition = await _requisition_source(db, org, poste=poste, service=service, montant=Decimal("120"))

    with pytest.raises(HTTPException) as exc:
        await create_sortie_fonds(
            payload=SortieFondsCreate(
                type_sortie="autre",
                requisition_id=requisition.id,
                montant_paye=Decimal("120"),
                mode_paiement="cash",
                devise="USD",
                canal="CAISSE",
                caisse_id=guichet.id,
                motif="Trop gros pour le guichet",
                beneficiaire="Fournisseur",
                service_id=service.id,
                budget_poste_id=poste.id,
            ),
            request=_FakeRequest(),
            background_tasks=BackgroundTasks(),
            user=user,
            tenant_id=org.id,
            db=db,
        )
    # La caisse principale a de quoi payer, mais ce n'est pas elle qui paie.
    assert exc.value.status_code == 400
    assert "Guichet" in exc.value.detail


@pytest.mark.asyncio
async def test_transfert_caisse_vers_caisse(db_session):
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org)
    user = await _admin(db, org)

    transfert = await create_transfer(
        db,
        payload=_transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE", destination_id=guichet.id),
        tenant_id=org.id,
        user=user,
    )
    await db.refresh(principale)
    await db.refresh(guichet)
    assert (principale.solde_usd, guichet.solde_usd) == (Decimal("400"), Decimal("100"))
    assert (transfert.source_id, transfert.destination_id) == (principale.id, guichet.id)
    # Rien ne sort de l'organisation : la somme des caisses ne bouge pas.
    total_usd, _cdf, _maj = await soldes_agreges(db, org.id)
    assert total_usd == Decimal("500")


@pytest.mark.asyncio
async def test_transfert_vers_la_meme_caisse_refuse(db_session):
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    user = await _admin(db, org)
    with pytest.raises(HTTPException) as exc:
        await create_transfer(
            db,
            payload=_transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE"),
            tenant_id=org.id,
            user=user,
        )
    # Sans id, la destination est la caisse par défaut : c'est la même.
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_transfert_vers_une_caisse_fermee_refuse(db_session):
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org, ouverte=False)
    user = await _admin(db, org)
    with pytest.raises(HTTPException) as exc:
        await create_transfer(
            db,
            payload=_transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE", destination_id=guichet.id),
            tenant_id=org.id,
            user=user,
        )
    assert exc.value.status_code == 400
    assert "Guichet" in exc.value.detail


@pytest.mark.asyncio
async def test_transfert_banque_vers_banque(db_session):
    db = db_session
    org = await _org(db)
    await _caisse(db, org)
    rawbank = await _banque(db, org, solde=Decimal("1000"))
    equity = await _banque(db, org, solde=Decimal("10"))
    user = await _admin(db, org)

    await create_transfer(
        db,
        payload=_transfert(source_type="BANQUE", source_id=rawbank.id, destination_type="BANQUE", destination_id=equity.id, montant=Decimal("250")),
        tenant_id=org.id,
        user=user,
    )
    await db.refresh(rawbank)
    await db.refresh(equity)
    assert (rawbank.solde_actuel, equity.solde_actuel) == (Decimal("750"), Decimal("260"))


@pytest.mark.asyncio
async def test_transfert_banque_vers_banque_refuse_deux_devises(db_session):
    db = db_session
    org = await _org(db)
    await _caisse(db, org)
    compte_usd = await _banque(db, org, solde=Decimal("1000"))
    compte_cdf = await _banque(db, org, solde=Decimal("0"), devise="CDF")
    user = await _admin(db, org)
    with pytest.raises(HTTPException) as exc:
        await create_transfer(
            db,
            payload=_transfert(source_type="BANQUE", source_id=compte_usd.id, destination_type="BANQUE", destination_id=compte_cdf.id),
            tenant_id=org.id,
            user=user,
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_le_caissier_ne_tire_pas_sur_la_banque(db_session, registre):  # noqa: F811
    db = db_session
    org = await _org(db)
    await _caisse(db, org)
    rawbank = await _banque(db, org, solde=Decimal("1000"))
    equity = await _banque(db, org, solde=Decimal("0"))
    caissier = await _utilisateur(db, org, code="caissier", permissions=("sorties_fonds",), registre=registre)
    await db.commit()
    with pytest.raises(HTTPException) as exc:
        await create_transfert(
            payload=_transfert(source_type="BANQUE", source_id=rawbank.id, destination_type="BANQUE", destination_id=equity.id),
            request=_FakeRequest(),
            user=caissier,
            tenant_id=org.id,
            db=db,
            idempotency_key=None,
        )
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_recalcul_rend_a_chaque_caisse_ses_mouvements(db_session):
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org)
    guichet = await _seconde_caisse(db, org)
    banque = await _banque(db, org, solde=Decimal("1000"))
    user = await _admin(db, org)
    await create_transfer(
        db,
        payload=_transfert(source_type="BANQUE", source_id=banque.id, destination_type="CAISSE", destination_id=principale.id, montant=Decimal("300")),
        tenant_id=org.id,
        user=user,
    )
    await create_transfer(
        db,
        payload=_transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE", destination_id=guichet.id, montant=Decimal("120")),
        tenant_id=org.id,
        user=user,
    )
    # Soldes faussés à la main : le recalcul doit les refaire depuis les mouvements.
    principale.solde_usd = Decimal("9")
    guichet.solde_usd = Decimal("9")
    await db.flush()

    await _recalculate_treasury_balances(org.id, db)
    assert (principale.solde_usd, guichet.solde_usd) == (Decimal("180"), Decimal("120"))


@pytest.mark.asyncio
async def test_la_balance_de_cloture_ne_compte_que_sa_caisse(db_session):
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org)
    user = await _admin(db, org)
    await create_transfer(
        db,
        payload=_transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE", destination_id=guichet.id, montant=Decimal("70")),
        tenant_id=org.id,
        user=user,
    )
    balance_guichet = await _compute_balance(db, org.id, await charger_caisse(db, org.id, guichet.id))
    balance_principale = await _compute_balance(db, org.id, await charger_caisse(db, org.id, principale.id))
    assert (balance_guichet.total_entrees_usd, balance_guichet.total_sorties_usd) == (Decimal("70"), Decimal("0"))
    assert (balance_principale.total_entrees_usd, balance_principale.total_sorties_usd) == (Decimal("0"), Decimal("70"))


@pytest.mark.asyncio
async def test_une_caisse_non_vide_ne_se_retire_pas_il_faut_la_vider(db_session):
    """Le retrait ne déplace pas l'argent : transfert ou sortie d'abord."""
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"), cdf=Decimal("20000"))
    user = await _admin(db, org)
    await db.commit()

    nouvelle = await create_caisse(
        payload=CaisseCreate(nom="Guichet  Nord"), request=_FakeRequest(), user=user, tenant_id=org.id, db=db
    )
    assert (nouvelle.nom, nouvelle.is_default, nouvelle.est_ouverte) == ("Guichet Nord", False, False)
    with pytest.raises(HTTPException) as doublon:
        await create_caisse(
            payload=CaisseCreate(nom="guichet nord"), request=_FakeRequest(), user=user, tenant_id=org.id, db=db
        )
    assert doublon.value.status_code == 409

    guichet = await charger_caisse(db, org.id, nouvelle.id)
    guichet.est_ouverte = True
    await db.commit()
    await create_transfer(
        db,
        payload=_transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE", destination_id=guichet.id, montant=Decimal("40")),
        tenant_id=org.id,
        user=user,
    )

    # Il reste 40 USD : refusé, et rien ne bouge.
    with pytest.raises(HTTPException) as non_vide:
        await retirer_caisse(
            caisse_id=guichet.id, payload=CaisseRetrait(), request=_FakeRequest(), user=user, tenant_id=org.id, db=db
        )
    assert non_vide.value.status_code == 409
    assert "40" in non_vide.value.detail
    await db.refresh(guichet)
    assert (guichet.is_active, guichet.solde_usd) == (True, Decimal("40"))

    # Vidée par un transfert, elle se retire.
    await create_transfer(
        db,
        payload=_transfert(source_type="CAISSE", source_id=guichet.id, destination_type="CAISSE", destination_id=principale.id, montant=Decimal("40")),
        tenant_id=org.id,
        user=user,
    )
    retiree = await retirer_caisse(
        caisse_id=guichet.id,
        payload=CaisseRetrait(motif="Guichet fermé"),
        request=_FakeRequest(),
        user=user,
        tenant_id=org.id,
        db=db,
    )
    await db.refresh(principale)
    assert (retiree.is_active, retiree.solde_usd) == (False, Decimal("0"))
    assert principale.solde_usd == Decimal("500")
    # Une caisse retirée ne reçoit plus rien.
    with pytest.raises(HTTPException):
        await charger_caisse(db, org.id, guichet.id)


@pytest.mark.asyncio
async def test_la_caisse_par_defaut_ne_se_retire_pas_et_se_transmet(db_session):
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org)
    guichet = await _seconde_caisse(db, org)
    user = await _admin(db, org)
    await db.commit()

    with pytest.raises(HTTPException) as exc:
        await retirer_caisse(
            caisse_id=principale.id, payload=CaisseRetrait(), request=_FakeRequest(), user=user, tenant_id=org.id, db=db
        )
    assert exc.value.status_code == 400

    await update_caisse(
        caisse_id=guichet.id, payload=CaisseUpdate(is_default=True), request=_FakeRequest(), user=user, tenant_id=org.id, db=db
    )
    defaut = await charger_caisse(db, org.id, None)
    assert defaut.id == guichet.id
    await db.refresh(principale)
    assert principale.is_default is False


@pytest.mark.asyncio
async def test_la_liste_des_sorties_filtre_par_caisse(db_session):
    """Une sortie sans caisse (antérieure) appartient à la caisse par défaut."""
    from app.api.v1.endpoints.sorties_fonds import list_sorties_fonds
    from app.models.sortie_fonds import SortieFonds

    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org, usd=Decimal("500"))
    user = await _admin(db, org)

    def _sortie(montant: str, caisse_id: int | None) -> SortieFonds:
        return SortieFonds(
            organisation_id=org.id, type_sortie="autre", montant_paye=Decimal(montant),
            mode_paiement="cash", devise="USD", canal="CAISSE", caisse_id=caisse_id,
            motif="Dépense", beneficiaire="Fournisseur", statut="VALIDE",
            reference_numero=f"PAY-{uuid.uuid4().hex[:8]}", created_by=user.id,
        )

    ancienne, au_guichet = _sortie("30", None), _sortie("12", guichet.id)
    db.add_all([ancienne, au_guichet])
    await db.commit()

    async def _lister(caisse_id):
        return await list_sorties_fonds(
            include=None, date_debut=None, date_fin=None, type_sortie=None,
            mode_paiement=None, canal=None, compte_bancaire_id=None, caisse_id=caisse_id,
            statut=None, requisition_id=None, requisition_numero=None, reference=None,
            numero=None, nature_mouvement=None, order=None, limit=100, offset=0,
            include_summary=True, user=user, tenant_id=org.id, db=db,
        )

    assert [str(s.id) for s in (await _lister(principale.id)).items] == [str(ancienne.id)]
    assert [str(s.id) for s in (await _lister(guichet.id)).items] == [str(au_guichet.id)]
    assert (await _lister(None)).total == 2


@pytest.mark.asyncio
async def test_la_caisse_de_l_ordre_s_impose_au_paiement(db_session, monkeypatch):
    from app.models.ordre_decaissement import OrdreDecaissement

    db = db_session
    org = await _org(db)
    poste = await _depense_poste(db, org)
    service = await _service(db, org)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org, usd=Decimal("500"))
    await db.commit()
    user = await _admin(db, org)

    async def numero(*_a, **_k):
        return f"PAY-{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr("app.api.v1.endpoints.sorties_fonds.generate_document_number", numero)
    requisition = await _requisition_source(db, org, poste=poste, service=service, montant=Decimal("120"))
    requisition.decaissement_progressif = True
    ordre = OrdreDecaissement(
        organisation_id=org.id, requisition_id=requisition.id, numero_ordre=f"OD-{uuid.uuid4().hex[:6]}",
        beneficiaire="Fournisseur", beneficiaire_normalise="fournisseur",
        montant=Decimal("120"), devise="USD", mode_paiement="cash",
        canal="CAISSE", caisse_id=guichet.id, statut="AUTORISE", autorise_par=user.id,
    )
    db.add(ordre)
    await db.commit()

    def _payload(caisse_id):
        return SortieFondsCreate(
            type_sortie="autre", requisition_id=requisition.id, ordre_decaissement_id=str(ordre.id),
            montant_paye=Decimal("120"), mode_paiement="cash", devise="USD", canal="CAISSE",
            caisse_id=caisse_id, motif="Paiement de l'ordre", beneficiaire="Fournisseur",
            service_id=service.id, budget_poste_id=poste.id,
        )

    with pytest.raises(HTTPException) as autre:
        await create_sortie_fonds(
            payload=_payload(principale.id), request=_FakeRequest(), background_tasks=BackgroundTasks(),
            user=user, tenant_id=org.id, db=db,
        )
    assert "ordre" in autre.value.detail

    await create_sortie_fonds(
        payload=_payload(None), request=_FakeRequest(), background_tasks=BackgroundTasks(),
        user=user, tenant_id=org.id, db=db,
    )
    await db.refresh(principale)
    await db.refresh(guichet)
    assert (principale.solde_usd, guichet.solde_usd) == (Decimal("500"), Decimal("380"))


@pytest.mark.asyncio
async def test_approvisionnement_et_versement_dans_les_journaux_de_chaque_poche(db_session, monkeypatch):
    """Une sortie banque peut être un approvisionnement de caisse, et un
    versement à la banque une sortie de caisse : chacun touche exactement
    deux journaux, celui de la poche qui donne et celui de celle qui reçoit.
    Avec deux caisses, seule la caisse désignée voit le mouvement."""
    from app.api.v1.endpoints.encaissements import list_entrees_banque, list_entrees_caisse
    from app.api.v1.endpoints.reports import journal_tresorerie

    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org, usd=Decimal("0"))
    banque = await _banque(db, org, solde=Decimal("1000"))
    # Le relevé bancaire nomme la banque du compte : elle doit exister.
    from app.models.banque import Banque

    etablissement = Banque(organisation_id=org.id, nom="Rawbank")
    db.add(etablissement)
    await db.flush()
    banque.banque_id = etablissement.id
    await db.commit()
    user = await _admin(db, org)

    async def numero(*_a, **_k):
        return f"PAY-{uuid.uuid4().hex[:8]}"

    monkeypatch.setattr("app.api.v1.endpoints.sorties_fonds.generate_document_number", numero)

    async def sortie(**valeurs):
        return await create_sortie_fonds(
            payload=SortieFondsCreate(mode_paiement="cash", devise="USD", **valeurs),
            request=_FakeRequest(),
            background_tasks=BackgroundTasks(),
            user=user,
            tenant_id=org.id,
            db=db,
        )

    # Sortie banque → entrée au guichet.
    await sortie(
        type_sortie="approvisionnement_caisse", montant_paye=Decimal("300"), canal="BANQUE",
        compte_bancaire_id=banque.id, caisse_id=guichet.id,
        motif="Approvisionnement du guichet", beneficiaire="Guichet",
    )
    # Sortie du guichet → entrée sur le compte.
    await sortie(
        type_sortie="versement_banque", montant_paye=Decimal("120"), canal="CAISSE",
        compte_bancaire_id=banque.id, caisse_id=guichet.id,
        motif="Dépôt des recettes", beneficiaire="Banque",
    )

    for poche in (principale, guichet, banque):
        await db.refresh(poche)
    assert principale.solde_usd == Decimal("500")
    assert guichet.solde_usd == Decimal("180")  # 0 + 300 - 120
    assert banque.solde_actuel == Decimal("820")  # 1000 - 300 + 120

    async def journal(**filtre):
        return await journal_tresorerie(devise="USD", user=user, db=db, tenant_id=org.id, **filtre)

    releve_guichet = await journal(canal="CAISSE", caisse_id=guichet.id)
    assert (releve_guichet.total_entrees, releve_guichet.total_sorties) == (Decimal("300"), Decimal("120"))
    assert releve_guichet.solde_final == Decimal("180")

    releve_principale = await journal(canal="CAISSE", caisse_id=principale.id)
    assert (releve_principale.total_entrees, releve_principale.total_sorties) == (Decimal("0"), Decimal("0"))

    releve_banque = await journal(canal="BANQUE", compte_bancaire_id=banque.id)
    assert (releve_banque.total_entrees, releve_banque.total_sorties) == (Decimal("120"), Decimal("300"))
    assert releve_banque.solde_final == Decimal("820")

    # Les écrans d'encaissements de chaque espace montrent ces entrées hors
    # notes : le guichet son approvisionnement, le compte son versement.
    sans_filtre = dict(date_debut=None, date_fin=None, limit=200)
    entrees_guichet = await list_entrees_caisse(**sans_filtre, devise=None, caisse_id=guichet.id, tenant_id=org.id, user=user, db=db)
    assert [(l["montant"], l["caisse"]) for l in entrees_guichet["items"]] == [("300.00", "Guichet")]
    entrees_principale = await list_entrees_caisse(**sans_filtre, devise=None, caisse_id=principale.id, tenant_id=org.id, user=user, db=db)
    assert entrees_principale["items"] == []
    entrees_banque = await list_entrees_banque(**sans_filtre, compte_bancaire_id=banque.id, tenant_id=org.id, user=user, db=db)
    assert [(l["montant"], l["caisse"]) for l in entrees_banque["items"]] == [("120.00", "Guichet")]


# ── Permissions des espaces Caisse et Banque ────────────────────────────────


@pytest.mark.asyncio
async def test_transferer_entre_caisses_demande_la_permission_de_l_espace_caisse(db_session, registre):  # noqa: F811
    """Sorties de fonds ne suffit plus : le transfert est un geste de l'espace Caisse."""
    db = db_session
    org = await _org(db)
    principale = await _caisse(db, org, usd=Decimal("500"))
    guichet = await _seconde_caisse(db, org)
    sorties_seules = await _utilisateur(db, org, code="sorties", permissions=("menu_sorties_fonds",), registre=registre)
    espace = await _utilisateur(db, org, code="caisse", permissions=("treso.espace_caisse.transfert",), registre=registre)
    await db.commit()
    payload = _transfert(source_type="CAISSE", source_id=principale.id, destination_type="CAISSE", destination_id=guichet.id)

    with pytest.raises(HTTPException) as exc:
        await create_transfert(payload=payload, request=_FakeRequest(), user=sorties_seules,
                               tenant_id=org.id, db=db, idempotency_key=None)
    assert exc.value.status_code == 403
    assert "treso.espace_caisse.transfert" in exc.value.detail

    transfert = await create_transfert(payload=payload, request=_FakeRequest(), user=espace,
                                       tenant_id=org.id, db=db, idempotency_key=None)
    assert (transfert.source_id, transfert.destination_id) == (principale.id, guichet.id)


@pytest.mark.asyncio
async def test_le_transfert_releve_de_l_espace_d_ou_part_l_argent(db_session, registre):  # noqa: F811
    """Le droit de l'espace Caisse n'ouvre pas les transferts entre comptes bancaires."""
    db = db_session
    org = await _org(db)
    await _caisse(db, org)
    rawbank = await _banque(db, org, solde=Decimal("1000"))
    equity = await _banque(db, org, solde=Decimal("0"))
    caisse_seule = await _utilisateur(
        db, org, code="caisse", permissions=("treso.espace_caisse.transfert", "sorties_fonds_banque"), registre=registre)
    banque = await _utilisateur(
        db, org, code="banque", permissions=("treso.espace_banque.transfert", "sorties_fonds_banque"), registre=registre)
    await db.commit()
    payload = _transfert(source_type="BANQUE", source_id=rawbank.id, destination_type="BANQUE", destination_id=equity.id)

    with pytest.raises(HTTPException) as exc:
        await create_transfert(payload=payload, request=_FakeRequest(), user=caisse_seule,
                               tenant_id=org.id, db=db, idempotency_key=None)
    assert exc.value.status_code == 403
    assert "treso.espace_banque.transfert" in exc.value.detail

    await create_transfert(payload=payload, request=_FakeRequest(), user=banque,
                           tenant_id=org.id, db=db, idempotency_key=None)
    await db.refresh(rawbank)
    assert rawbank.solde_actuel == Decimal("900")


@pytest.mark.asyncio
async def test_le_droit_banque_ne_dispense_pas_de_voir_la_banque(db_session, registre):  # noqa: F811
    """Le cloisonnement reste : sans « sorties par banque », pas de débit d'un compte."""
    db = db_session
    org = await _org(db)
    await _caisse(db, org)
    rawbank = await _banque(db, org, solde=Decimal("1000"))
    equity = await _banque(db, org, solde=Decimal("0"))
    sans_banque = await _utilisateur(db, org, code="banque", permissions=("treso.espace_banque.transfert",), registre=registre)
    await db.commit()
    with pytest.raises(HTTPException) as exc:
        await create_transfert(
            payload=_transfert(source_type="BANQUE", source_id=rawbank.id, destination_type="BANQUE", destination_id=equity.id),
            request=_FakeRequest(), user=sans_banque, tenant_id=org.id, db=db, idempotency_key=None,
        )
    assert exc.value.status_code == 403
    assert "sorties_fonds_banque" in exc.value.detail


def _code_exige(route_path: str, methode: str, router) -> set[str]:
    """Les codes que `has_permission` vérifie sur une route (lus dans la fermeture de la garde)."""
    codes: set[str] = set()
    for route in router.routes:
        if getattr(route, "path", None) == route_path and methode in getattr(route, "methods", set()):
            for dependance in route.dependencies:
                fonction = dependance.dependency
                for cellule in fonction.__closure__ or ():
                    if isinstance(cellule.cell_contents, str):
                        codes.add(cellule.cell_contents)
    return codes


def test_gerer_caisses_et_comptes_releve_des_espaces_et_non_plus_des_parametres():
    from app.api.v1.endpoints import banques, caisses

    for chemin, methode in (("", "POST"), ("/{caisse_id}", "PATCH"), ("/{caisse_id}/retrait", "POST")):
        codes = _code_exige(chemin, methode, caisses.router)
        assert "treso.espace_caisse.gerer" in codes and "can_edit_settings" not in codes, (chemin, methode, codes)
    for chemin, methode in (
        ("/banques", "POST"), ("/banques/{banque_id}", "PATCH"), ("/banques/{banque_id}", "DELETE"),
        ("/comptes-bancaires", "POST"), ("/comptes-bancaires/{compte_id}", "PATCH"),
        ("/comptes-bancaires/{compte_id}", "DELETE"),
    ):
        codes = _code_exige(chemin, methode, banques.router)
        assert "treso.espace_banque.gerer" in codes and "can_edit_settings" not in codes, (chemin, methode, codes)


def test_les_espaces_sont_des_menus_comme_les_autres():
    from app.core.permissions import ALL_MENUS, resolve_permission_code

    assert {"espace_caisse", "espace_banque"} <= set(ALL_MENUS)
    assert resolve_permission_code("espace_caisse") == "menu_espace_caisse"
    assert resolve_permission_code("espace_banque") == "menu_espace_banque"
    # Pendant la transition, les anciens menus restent.
    assert {"encaissements", "sorties_fonds"} <= set(ALL_MENUS)
