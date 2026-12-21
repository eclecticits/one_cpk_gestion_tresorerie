"""Note réglée en deux fois, banque puis caisse ; on annule le versement de la caisse.

Scénario signalé : 100 USD versés à la banque, le complément de 100 USD à la
caisse ; plus tard le versement de la caisse est annulé, et le total payé
restait à 200. Ce test fixe ce que l'annulation doit défaire : le payé de la
note, son statut, la caisse, le budget ; la banque garde ses 100.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import BackgroundTasks
from sqlalchemy import select

from app.models.caisse_centrale import CaisseCentrale
from app.models.compte_bancaire import CompteBancaire
from app.models.encaissement import Encaissement
from app.models.payment_history import PaymentHistory
from app.schemas.payment import EncaissementCreate
from tests.test_recettes_a_identifier import (  # noqa: F401 (fixture)
    _FakeRequest,
    _creer,
    _org,
    _poste,
    _suffix,
    _user,
    sans_notifications,
)


async def _liste(db, org, user, **filtre):
    from app.api.v1.endpoints.encaissements import list_encaissements

    base = dict(
        include=None, date_debut=None, date_fin=None, statut_paiement=None, numero_recu=None, client=None,
        budget_poste_id=None, type_client=None, mode_paiement=None, canal=None, compte_bancaire_id=None,
        caisse_id=None, expert_comptable_id=None, operation_status="ACTIVE", deleted_status="all",
        est_proforma=False, nature_mouvement=None, order=None, limit=50, offset=0, include_summary=True,
        inclure_recettes_identifiees=None,
    )
    base.update(filtre)
    res = await list_encaissements(**base, tenant_id=org.id, user=user, db=db)
    return res if isinstance(res, dict) else res.model_dump()


async def test_annuler_le_complement_caisse_rend_la_note_due(db_session, sans_notifications):
    from app.api.v1.endpoints.encaissements import get_encaissement
    from app.api.v1.endpoints.payments import cancel_payment, create_payment
    from app.schemas.payment import PaymentHistoryCancelPayload, PaymentHistoryCreate

    db = db_session
    org = await _org(db)
    user = await _user(db, org)
    poste = await _poste(db, org)
    caisse = CaisseCentrale(organisation_id=org.id, solde_usd=Decimal("0"), solde_cdf=Decimal("0"), est_ouverte=True)
    banque = CompteBancaire(
        organisation_id=org.id, intitule="Rawbank USD", numero_compte=f"USD-{_suffix()}",
        devise="USD", solde_initial=Decimal("0"), solde_actuel=Decimal("0"), is_active=True, account_type="BANK",
    )
    db.add_all([caisse, banque])
    await db.commit()

    # 1. Note de 200, 100 versés à la banque.
    out = await _creer(db, org, user, EncaissementCreate(
        type_client="personne_physique", client_sexe="M", client_nom="Jean Mukendi",
        libelle="Cotisation annuelle", montant=Decimal("200"), montant_total=Decimal("200"),
        montant_paye=Decimal("100"), montant_percu=Decimal("100"),
        mode_paiement="virement", canal="BANQUE", compte_bancaire_id=banque.id, budget_poste_id=poste.id,
    ))
    enc_id = uuid.UUID(str(out["id"] if isinstance(out, dict) else out.id))
    enc = await db.get(Encaissement, enc_id)
    await db.refresh(enc)
    assert (enc.montant_paye, enc.statut_paiement) == (Decimal("100.00"), "partiel")

    # 2. Le complément de 100 à la caisse.
    complement = await create_payment(
        payload=PaymentHistoryCreate(
            encaissement_id=enc_id, montant=Decimal("100"), mode_paiement="cash", canal="CAISSE",
            reference="COMPLEMENT-CAISSE",
        ),
        request=_FakeRequest(), background_tasks=BackgroundTasks(), tenant_id=org.id, user=user, db=db,
    )
    await db.refresh(enc)
    await db.refresh(caisse)
    await db.refresh(banque)
    await db.refresh(poste)
    assert (enc.montant_paye, enc.statut_paiement) == (Decimal("200.00"), "complet")

    # Chaque espace ne compte que sa part de la note mixte.
    cote_caisse = await _liste(db, org, user, caisse_id=caisse.id)
    (ligne,) = cote_caisse["items"]
    assert Decimal(str(ligne["paye_ici"])) == Decimal("100.00")
    assert Decimal(str(cote_caisse["total_montant_paye"])) == Decimal("100.00")
    assert sorted((d["canal"], Decimal(str(d["montant"]))) for d in ligne["versements_par_destination"]) == [
        ("BANQUE", Decimal("100.00")), ("CAISSE", Decimal("100.00")),
    ]
    cote_banque = await _liste(db, org, user, compte_bancaire_id=banque.id)
    assert Decimal(str(cote_banque["items"][0]["paye_ici"])) == Decimal("100.00")
    assert Decimal(str(cote_banque["total_montant_paye"])) == Decimal("100.00")
    tout = await _liste(db, org, user)
    assert tout["items"][0]["paye_ici"] is None, "sans lieu filtré, la note compte en entier"
    # Où elle se trouve, pour la retrouver depuis un autre espace.
    assert sorted((l["canal"], l["compte_bancaire_id"]) for l in tout["items"][0]["lieux"]) == [
        ("BANQUE", banque.id), ("CAISSE", None),
    ]
    assert Decimal(str(tout["total_montant_paye"])) == Decimal("200.00")

    # 3. On annule le versement de la caisse.
    await cancel_payment(
        payment_id=str(complement["id"] if isinstance(complement, dict) else complement.id),
        payload=PaymentHistoryCancelPayload(motif_annulation="Versement caisse saisi par erreur"),
        request=_FakeRequest(), tenant_id=org.id, user=user, db=db,
    )
    await db.refresh(enc)
    await db.refresh(caisse)
    await db.refresh(banque)
    await db.refresh(poste)
    vue = await get_encaissement(encaissement_id=str(enc_id), include=None, tenant_id=org.id, user=user, db=db)
    vue = vue if isinstance(vue, dict) else vue.model_dump()

    assert (enc.montant_paye, enc.statut_paiement) == (Decimal("100.00"), "partiel")
    assert caisse.solde_usd == Decimal("0.00")
    assert banque.solde_actuel == Decimal("100.00")
    assert poste.montant_paye == Decimal("100.00")
    assert Decimal(str(vue["montant_paye"])) == Decimal("100.00")
    versements = (await db.execute(
        select(PaymentHistory.canal, PaymentHistory.statut).where(PaymentHistory.encaissement_id == enc_id)
    )).all()
    assert sorted(versements) == [("BANQUE", "ACTIF"), ("CAISSE", "ANNULE")]

    # Après l'annulation : la note n'est plus dans la caisse, la banque garde ses 100.
    assert (await _liste(db, org, user, caisse_id=caisse.id))["items"] == []
    cote_banque = await _liste(db, org, user, compte_bancaire_id=banque.id)
    (ligne,) = cote_banque["items"]
    assert ligne["paye_ici"] is None and ligne["versements_par_destination"] == []
    assert Decimal(str(ligne["montant_paye"])) == Decimal("100.00")
    assert Decimal(str(cote_banque["total_montant_paye"])) == Decimal("100.00")


async def test_note_commencee_en_caisse_soldee_a_la_banque(db_session, sans_notifications):
    """Le sens inverse : acompte au guichet, solde par virement, puis annulation du virement."""
    from app.api.v1.endpoints.payments import cancel_payment, create_payment
    from app.schemas.payment import PaymentHistoryCancelPayload, PaymentHistoryCreate

    db = db_session
    org = await _org(db)
    user = await _user(db, org)
    poste = await _poste(db, org)
    caisse = CaisseCentrale(organisation_id=org.id, solde_usd=Decimal("0"), solde_cdf=Decimal("0"), est_ouverte=True)
    banque = CompteBancaire(
        organisation_id=org.id, intitule="Equity USD", numero_compte=f"USD-{_suffix()}",
        devise="USD", solde_initial=Decimal("0"), solde_actuel=Decimal("0"), is_active=True, account_type="BANK",
    )
    db.add_all([caisse, banque])
    await db.commit()

    out = await _creer(db, org, user, EncaissementCreate(
        type_client="personne_physique", client_sexe="M", client_nom="Marie Kabila",
        libelle="Cotisation annuelle", montant=Decimal("200"), montant_total=Decimal("200"),
        montant_paye=Decimal("100"), montant_percu=Decimal("100"),
        mode_paiement="cash", canal="CAISSE", budget_poste_id=poste.id,
    ))
    enc_id = uuid.UUID(str(out["id"] if isinstance(out, dict) else out.id))

    virement = await create_payment(
        payload=PaymentHistoryCreate(
            encaissement_id=enc_id, montant=Decimal("100"), mode_paiement="virement",
            canal="BANQUE", compte_bancaire_id=banque.id, reference="VIR-SOLDE",
        ),
        request=_FakeRequest(), background_tasks=BackgroundTasks(), tenant_id=org.id, user=user, db=db,
    )
    enc = await db.get(Encaissement, enc_id)
    await db.refresh(enc)
    await db.refresh(caisse)
    await db.refresh(banque)
    assert (enc.montant_paye, enc.statut_paiement) == (Decimal("200.00"), "complet")
    assert (caisse.solde_usd, banque.solde_actuel) == (Decimal("100.00"), Decimal("100.00"))
    assert Decimal(str((await _liste(db, org, user, compte_bancaire_id=banque.id))["items"][0]["paye_ici"])) == Decimal("100.00")
    assert Decimal(str((await _liste(db, org, user, caisse_id=caisse.id))["items"][0]["paye_ici"])) == Decimal("100.00")

    await cancel_payment(
        payment_id=str(virement["id"] if isinstance(virement, dict) else virement.id),
        payload=PaymentHistoryCancelPayload(motif_annulation="Virement rejeté"),
        request=_FakeRequest(), tenant_id=org.id, user=user, db=db,
    )
    await db.refresh(enc)
    await db.refresh(caisse)
    await db.refresh(banque)
    assert (enc.montant_paye, enc.statut_paiement) == (Decimal("100.00"), "partiel")
    assert (caisse.solde_usd, banque.solde_actuel) == (Decimal("100.00"), Decimal("0.00"))
    assert (await _liste(db, org, user, compte_bancaire_id=banque.id))["items"] == []


async def test_la_caisse_retrouve_la_dette_commencee_a_la_banque(db_session, sans_notifications):
    """Le client vient solder à la caisse une note commencée à la banque : la
    caisse la retrouve par son numéro ou par un nom approché, et voit l'acompte."""
    from app.api.v1.endpoints.encaissements import lister_notes_impayees

    db = db_session
    org = await _org(db)
    user = await _user(db, org)
    poste = await _poste(db, org)
    banque = CompteBancaire(
        organisation_id=org.id, intitule="Compte cotisations", numero_compte=f"USD-{_suffix()}",
        devise="USD", solde_initial=Decimal("0"), solde_actuel=Decimal("0"), is_active=True, account_type="BANK",
    )
    db.add(banque)
    await db.commit()
    out = await _creer(db, org, user, EncaissementCreate(
        type_client="personne_physique", client_sexe="M", client_nom="Jean-Pierre Mukéndi",
        libelle="Cotisation annuelle", montant=Decimal("200"), montant_total=Decimal("200"),
        montant_paye=Decimal("100"), montant_percu=Decimal("100"),
        mode_paiement="virement", canal="BANQUE", compte_bancaire_id=banque.id, budget_poste_id=poste.id,
    ))
    numero = out["numero_recu"] if isinstance(out, dict) else out.numero_recu
    # Une note ancienne, saisie au nom libre, sans fiche client.
    note_libre = await db.get(Encaissement, uuid.UUID(str(out["id"] if isinstance(out, dict) else out.id)))
    note_libre.client_id = None
    await db.commit()

    async def chercher(**critere):
        base = dict(client_id=None, expert_comptable_id=None, nom=None, numero=None, mots=None, limit=20)
        base.update(critere)
        return await lister_notes_impayees(**base, tenant_id=org.id, user=user, db=db)

    par_numero = await chercher(numero=numero.replace("-", " "))
    (note,) = par_numero["notes"]
    assert (note["numero_recu"], note["reste_du"], note["canal"]) == (numero, 100.0, "BANQUE")
    assert note["payeur"] == "Jean-Pierre Mukéndi"
    (recu,) = note["deja_recu"]
    assert (recu["canal"], recu["lieu"], recu["montant"]) == ("BANQUE", "Compte cotisations", 100.0)  # sans banque rattachée : l'intitulé

    # Le nom tapé autrement : ordre, accents, tiret.
    par_nom = await chercher(mots="mukendi jean pierre")
    assert [n["numero_recu"] for n in par_nom["notes"]] == [numero]
    assert par_nom["identite_sure"] is False
    # Un fragment trop court ne ramène rien plutôt que tout le monde.
    assert (await chercher(mots="je"))["notes"] == []


async def test_un_client_se_retrouve_dans_le_desordre_et_sans_accents(db_session):
    from app.api.v1.endpoints.clients import list_clients
    from app.models.client import Client

    db = db_session
    org = await _org(db)
    user = await _user(db, org)
    db.add(Client(organisation_id=org.id, nom="Jean-Pierre Mukéndi", type_client="personne_physique"))
    await db.commit()

    async def chercher(texte):
        res = await list_clients(search=texte, active=None, limit=20, offset=0, user=user, tenant_id=org.id, db=db)
        return [c.nom for c in res]

    assert await chercher("mukendi jean") == ["Jean-Pierre Mukéndi"]
    assert await chercher("Jean-Pierre") == ["Jean-Pierre Mukéndi"]
    assert await chercher("kabeya") == []
