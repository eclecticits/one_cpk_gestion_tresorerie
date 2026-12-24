"""Relevé de situation au Tableau : texte, civilité, critères, blocages."""

from __future__ import annotations

import io
from datetime import date
from types import SimpleNamespace

import openpyxl
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.modules.tableau import releves as releves_module
from app.modules.tableau import verdict as verdict_engine
from app.modules.tableau.models import TableauImport, TableauReglagesConseil, TableauReleve, TableauReleveLot
from app.modules.tableau.releves import (
    ESPACE_MEMBRE_URL,
    appel_confraternel,
    construire_releve,
    fonction_accordee,
    html_releve,
    libelle_organisation,
    variables_whatsapp,
)
from app.modules.tableau.service import import_source_snapshot
from app.services.notifications import TABLEAU_SITUATION
from app.services.notifications import templates

REGLAGES = verdict_engine.TableauReglages()


def _membre(**extra):
    base = {
        "numero_ordre": "EC/18.00245",
        "nom": "MUKENDI",
        "prenom": "Patrick",
        "sexe": "M",
        "email": "p.mukendi@example.org",
        "telephone": "+243810000000",
        "categorie": "EC Cabinet",
        "conclusion": "NON INSCRIT",
        "sortie": None,
        "cotisation_etat": "partielle",
        "nhv": 80.0,
        "formation_etat": "insuffisant",
        "assurance": None,
        "chiffre_affaires": None,
        "raison_sociale": None,
        "associe_gerant": None,
        "date_situation": date(2026, 11, 5),
    }
    base.update(extra)
    return base


def _releve(membre, fonction=None, conseil="Conseil Provincial"):
    return construire_releve(
        membre, exercice="2026", reglages=REGLAGES,
        organisation="Conseil Provincial de Kinshasa", fonction_conseil=fonction, conseil=conseil if fonction else None,
    )


def test_ec_cabinet_non_en_regle_sans_assurance_ni_montant():
    r = _releve(_membre())
    assert r.envoyable
    # L'exercice d'import 2026 prépare le Tableau 2027 : c'est lui que l'on nomme.
    assert r.sujet == "Votre situation au Tableau de l'Ordre 2027"
    assert r.corps.startswith("Cher Expert-Comptable,\nMonsieur MUKENDI Patrick – N° d'ordre : EC/18.00245\n")
    assert "arrêtée au 05/11/2026 :" in r.corps
    assert "- Cotisation (pénalités comprises) : non en ordre" in r.corps
    assert "- Formation (NHV) : 80 h validées sur les 3 dernières années (minimum requis : 120 h, dont au moins 20 h chaque année)\n" in r.corps
    assert "Assurance" not in r.corps
    assert "USD" not in r.corps
    assert "Conclusion : NON EN RÈGLE" in r.corps
    assert ESPACE_MEMBRE_URL in r.corps
    assert r.consigne == (
        "Si un paiement effectué à la banque n'a pas été pris en compte, merci de nous transmettre votre "
        "preuve de paiement (bordereau ou avis de virement). Si une formation suivie n'apparaît pas ci-dessus, "
        "merci de la déclarer sur votre espace membre."
    )
    assert r.consigne in r.corps
    assert "Veuillez agréer, Monsieur, l'expression de nos salutations distinguées." in r.corps
    assert r.corps.endswith("La Commission Tableau\nONEC-RDC – Conseil Provincial de Kinshasa")
    assert "sanction" not in r.corps


def test_membre_du_bureau_en_regle_appele_par_sa_fonction():
    membre = _membre(nom="KASONGO", prenom="Esther", sexe="F", conclusion="INSCRIT",
                     cotisation_etat="payee", nhv=132.0, formation_etat="atteint")
    r = _releve(membre, fonction=fonction_accordee("Trésorier", "F"))
    assert r.corps.startswith(
        "Chère Experte-Comptable,\nMadame KASONGO Esther, Trésorière du Conseil Provincial – N° d'ordre : EC/18.00245\n"
    )
    assert "Nous avons le plaisir de vous informer" in r.corps
    assert "- Cotisation (pénalités comprises) : en ordre" in r.corps
    assert "Conclusion : EN RÈGLE" in r.corps
    assert ESPACE_MEMBRE_URL not in r.corps
    assert "Veuillez agréer, Madame la Trésorière, l'expression de notre haute considération." in r.corps


def test_sexe_inconnu_madame_monsieur():
    r = _releve(_membre(sexe=None))
    assert r.corps.startswith("Cher(e) Expert(e)-Comptable,\nMUKENDI Patrick – N° d'ordre : EC/18.00245\n")
    assert "Veuillez agréer, Madame, Monsieur," in r.corps


def test_societe_a_l_attention_de_l_associe_gerant():
    membre = _membre(categorie="Société", numero_ordre="SEC/20.00031", nom="CABINET ILUNGA", prenom=None,
                     sexe=None, raison_sociale="CABINET ILUNGA & ASSOCIÉS SARL", associe_gerant="ILUNGA David",
                     cotisation_etat="payee", chiffre_affaires=False, assurance=False)
    r = _releve(membre)
    assert r.sujet.startswith("Situation de votre société")
    assert r.corps.startswith(
        "À l'attention de ILUNGA David, associé gérant\n"
        "Société : CABINET ILUNGA & ASSOCIÉS SARL – N° d'ordre : SEC/20.00031\n\nMadame, Monsieur,"
    )
    assert "- Chiffre d'affaires : non déclaré" in r.corps
    assert "- Assurance : non valide" in r.corps
    assert "Formation" not in r.corps
    # Cotisation en ordre : pas de preuve de paiement à demander.
    assert r.consigne == (
        "Si l'assurance ou le chiffre d'affaires 2025 de votre société "
        "n'apparaît pas ci-dessus, merci de le déclarer sur votre espace membre."
    )


def test_rien_ne_part_pour_un_dossier_a_deliberer_un_sorti_ou_sans_contact():
    assert _releve(_membre(conclusion="À DÉLIBÉRER")).blocage == "a_deliberer"
    assert _releve(_membre(conclusion=None)).blocage == "sans_conclusion"
    assert _releve(_membre(sortie={"libelle": "Décédé"})).blocage == "sorti"
    sans_contact = _releve(_membre(email=None, telephone=None))
    assert not sans_contact.envoyable
    assert sans_contact.blocage == "sans_contact"
    assert "Ni e-mail ni téléphone" in sans_contact.raison


def test_empreinte_ignore_la_date_mais_suit_la_situation():
    a = _releve(_membre())
    b = _releve(_membre(date_situation=date(2026, 12, 1)))
    c = _releve(_membre(cotisation_etat="payee"))
    assert a.empreinte == b.empreinte
    assert a.empreinte != c.empreinte


def test_formation_suit_les_reglages_de_la_categorie():
    reglages = verdict_engine.TableauReglages.from_dict(
        {"definitions_par_categorie": {"EC Cabinet": {"heures_formation_min": 60}}}
    )
    r = construire_releve(_membre(), exercice="2026", reglages=reglages, organisation="")
    assert "80 h validées sur les 3 dernières années (minimum requis : 60 h, dont au moins 20 h chaque année)" in r.corps


def test_periode_de_formation_selon_l_anciennete():
    reglages = verdict_engine.TableauReglages.from_dict({"formation_paliers": [
        {"anciennete": 0, "colonnes": []},
        {"anciennete": 1, "colonnes": ["Hv3"], "par_an_min": 20},
        {"anciennete": 2, "colonnes": ["Hv2", "Hv3"], "par_an_min": 20},
        # Deux colonnes cochées : le relevé nomme quand même les 3 dernières années.
        {"anciennete": 3, "colonnes": ["Hv2", "Hv3"]},
    ]})

    def formation(numero):
        r = construire_releve(_membre(numero_ordre=numero, nhv=15.0), exercice="2026", reglages=reglages, organisation="")
        return dict(r.criteres)["Formation (NHV)"]

    assert formation("EC/25.00001") == "15 h validées sur la dernière année (minimum requis : 20 h)"
    assert formation("EC/24.00001") == "15 h validées sur les 2 dernières années (minimum requis : 20 h chaque année)"
    assert formation("EC/16.00001") == "15 h validées sur les 3 dernières années (minimum requis : 120 h)"


def test_cotisation_inconnue_affiche_un_tiret_sans_bloquer():
    r = _releve(_membre(cotisation_etat=None))
    assert r.envoyable
    assert "- Cotisation (pénalités comprises) : -\n" in r.corps
    texte = templates.render_event(TABLEAU_SITUATION, {**variables_whatsapp(r), "organisation": "CPK"})
    assert "▸ *Cotisation* _(pénalités comprises)_ : -" in texte


def test_cotisation_ignoree_par_les_reglages_ne_bloque_pas():
    reglages = verdict_engine.TableauReglages.from_dict(
        {"criteres_par_categorie": {"EC Cabinet": {"cotisation": "ignore"}}}
    )
    r = construire_releve(_membre(cotisation_etat=None), exercice="2026", reglages=reglages, organisation="")
    assert r.envoyable and "Cotisation" not in r.corps


def test_fonction_accordee():
    assert fonction_accordee("Président(e)", "F") == "Présidente"
    assert fonction_accordee("Président(e)", "M") == "Président"
    assert fonction_accordee("Trésorier(e) adjoint", "F") == "Trésorière adjointe"
    assert fonction_accordee("Vice-président(e)", "F") == "Vice-présidente"
    assert fonction_accordee("Membre", "M") is None
    assert fonction_accordee("Président", None) is None


def test_whatsapp_et_email_reprennent_la_mise_en_forme_existante():
    r = _releve(_membre())
    texte = templates.render_event(TABLEAU_SITUATION, variables_whatsapp(r))
    assert texte.startswith("*ONEC-RDC – Conseil Provincial de Kinshasa* · ONEC Smart\n━━━━━━━━━━━━━━\n*SITUATION AU TABLEAU*\n_Tableau 2027 · N° d'ordre EC/18.00245_")
    assert "Cher Expert-Comptable,\nMonsieur MUKENDI Patrick – N° d'ordre" in texte
    assert texte.endswith("_La Commission Tableau – ONEC-RDC – Conseil Provincial de Kinshasa_")
    assert "▸ *Cotisation* _(pénalités comprises)_ : *non en ordre*\n\n▸ *Formation* _(NHV)_ : *80 h validées" in texte
    assert "Conclusion : *NON EN RÈGLE*" in texte
    assert ESPACE_MEMBRE_URL in texte
    page = html_releve(r)
    assert "Accéder à mon espace membre" in page and "Conclusion : NON EN RÈGLE" in page
    assert "ONEC-RDC – Conseil Provincial de Kinshasa" in page


# ── Bout en bout : Base du Tableau → aperçu → envoi → doublon ────────────────


def _xlsx(headers, rows) -> bytes:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(headers)
    for row in rows:
        sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@pytest_asyncio.fixture
async def base_releves(db_session, test_admin_user):
    org = test_admin_user.organisation_id
    pp = _xlsx(
        ["N° Ordre", "Nom", "Statut", "Sexe", "Email", "Actif"],
        [
            ["EC/32.96070", "TSHIBANDA Rose", "en cabinet", "F", "rose@example.org", "Oui"],
            ["EC/32.96071", "LUMBU Marc", "en cabinet", "M", None, "Oui"],
        ],
    )
    await import_source_snapshot(db_session, test_admin_user, org, "pp-2032.xlsx", pp, "personnes_physiques", "2032", date(2032, 6, 1))
    # Inscrits en 2032 : nouveaux, la formation ne leur est pas demandée ; la
    # cotisation est écartée par les réglages. La conclusion est donc tranchée
    # (En règle) sans notes de débit.
    # Un envoi enregistre la session : la ligne d'un test précédent peut être restée.
    await db_session.execute(delete(TableauReglagesConseil).where(TableauReglagesConseil.organisation_id == org))
    db_session.add(TableauReglagesConseil(
        organisation_id=org, reglages={"criteres_par_categorie": {"EC Cabinet": {"cotisation": "ignore"}}},
    ))
    await db_session.flush()
    yield org
    await db_session.rollback()
    await db_session.execute(delete(TableauReglagesConseil).where(TableauReglagesConseil.organisation_id == org))
    await db_session.execute(delete(TableauReleve).where(TableauReleve.numero_ordre.like("%.9607%")))
    await db_session.execute(delete(TableauReleveLot).where(TableauReleveLot.exercice == "2032"))
    await db_session.commit()


@pytest.mark.asyncio
async def test_apercu_puis_envoi_puis_doublon(db_session, test_admin_user, base_releves, monkeypatch):
    envoyes = _faux_smtp(monkeypatch)

    apercu = await releves_module.apercu(db_session, base_releves, "2032", "ec/32.96070")
    assert apercu["numero_ordre"] == "EC/32.96070"
    assert apercu["envoyable"], apercu["raison"]
    assert apercu["corps"].startswith("Chère Experte-Comptable,\nMadame TSHIBANDA Rose – N° d'ordre")
    assert "Formation (NHV) : non requise (nouveau membre)" in apercu["corps"]
    assert "Cotisation" not in apercu["corps"]
    assert "Conclusion : EN RÈGLE" in apercu["corps"]
    assert apercu["emails"] == ["rose@example.org"]

    premier = await releves_module.envoyer(
        db_session, test_admin_user, base_releves, exercice="2032", numero_ordre="EC/32.96070", canaux=["email"],
    )
    assert [r["statut"] for r in premier["resultats"]] == ["envoye"]
    assert envoyes and envoyes[0]["to_emails"] == ["rose@example.org"]

    second = await releves_module.envoyer(
        db_session, test_admin_user, base_releves, exercice="2032", numero_ordre="EC/32.96070", canaux=["email"],
    )
    assert second["resultats"][0]["statut"] == "deja_envoye"
    assert len(envoyes) == 1

    derniers = await releves_module.derniers_envois(db_session, base_releves, "2032")
    assert derniers["EC/32.96070"]["canaux"] == ["email"]


@pytest.mark.asyncio
async def test_date_arretee_celle_des_fichiers_qui_jugent(db_session, test_admin_user, base_releves):
    """« Arrêtée au » : le dernier BilanForco, chiffre d'affaires ou assurance de
    l'exercice ; un fichier des personnes physiques, même plus récent, n'en décide pas."""
    sans_juges = await releves_module.apercu(db_session, base_releves, "2032", "EC/32.96070")
    # Aucun de ces fichiers : la date du fichier du membre.
    assert "arrêtée au 01/06/2032 :" in sans_juges["corps"]

    for source, jour, statut in (
        ("bilan_forco", date(2032, 7, 10), "completed"),
        ("assurances", date(2032, 7, 3), "completed"),
        ("chiffres_affaires", date(2032, 9, 1), "failed"),
        # Autre exercice : ignoré.
        ("bilan_forco", date(2032, 12, 15), "completed"),
    ):
        db_session.add(TableauImport(
            organisation_id=base_releves, user_id=test_admin_user.id,
            exercice="2031" if jour.month == 12 else "2032",
            date_situation=jour, source_type=source, file_name=f"{source}.xlsx", status=statut,
        ))
    pp = _xlsx(["N° Ordre", "Nom", "Statut", "Sexe", "Email", "Actif"],
               [["EC/32.96070", "TSHIBANDA Rose", "en cabinet", "F", "rose@example.org", "Oui"]])
    await import_source_snapshot(
        db_session, test_admin_user, base_releves, "pp-2032-bis.xlsx", pp, "personnes_physiques", "2032", date(2032, 8, 1),
    )
    await db_session.flush()

    apercu = await releves_module.apercu(db_session, base_releves, "2032", "EC/32.96070")
    assert "arrêtée au 10/07/2032 :" in apercu["corps"]


@pytest.mark.asyncio
async def test_membre_inconnu(db_session, base_releves):
    with pytest.raises(HTTPException) as exc:
        await releves_module.apercu(db_session, base_releves, "2032", "EC/99.99999")
    assert exc.value.status_code == 404


def _faux_smtp(monkeypatch):
    envoyes: list[dict] = []

    async def faux_envoi(fn, /, **kwargs):
        envoyes.append(kwargs)

    monkeypatch.setattr(releves_module, "resolve_smtp_config", lambda ns: type("Cfg", (), {
        "host": "smtp", "port": 465, "user": "u", "password": "p", "sender": "tableau@example.org"})())
    monkeypatch.setattr(releves_module, "send_in_thread", faux_envoi)
    monkeypatch.setattr(releves_module, "PAUSE_ENTRE_MEMBRES_S", 0)
    return envoyes


@pytest.mark.asyncio
async def test_envoi_groupe_par_selection(db_session, async_session, test_admin_user, base_releves, monkeypatch):
    envoyes = _faux_smtp(monkeypatch)
    org = base_releves
    numeros = ["EC/32.96070", "EC/32.96071"]

    resume = await releves_module.preparer_selection(
        db_session, org, exercice="2032", numeros=numeros, filtres=None, canaux=["email"],
    )
    assert resume["total"] == 2
    assert resume["envoyables"] == 1
    assert resume["bloques"] == [{"code": "sans_contact", "libelle": "Ni e-mail ni téléphone", "nombre": 1}]
    assert resume["par_canal"]["email"] == {"joignables": 1, "deja_envoye": 0}

    lot = await releves_module.creer_lot(
        db_session, test_admin_user, org, exercice="2032", numeros=numeros, filtres=None, canaux=["email"], renvoyer=False,
    )
    assert lot.numeros == ["EC/32.96070"] and lot.total == 1
    await releves_module.traiter_lot(lot.id, org, session_factory=async_session)
    fini = releves_module.lot_payload(await releves_module.lire_lot(db_session, org, lot.id))
    assert (fini["statut"], fini["traites"], fini["envoyes"], fini["echecs"]) == ("termine", 1, 1, 0)
    assert len(envoyes) == 1

    # Relancé sur la même sélection : la situation n'a pas changé, rien ne repart.
    second = await releves_module.creer_lot(
        db_session, test_admin_user, org, exercice="2032", numeros=numeros, filtres=None, canaux=["email"], renvoyer=False,
    )
    await releves_module.traiter_lot(second.id, org, session_factory=async_session)
    refait = releves_module.lot_payload(await releves_module.lire_lot(db_session, org, second.id))
    assert (refait["envoyes"], refait["deja_envoyes"]) == (0, 1)
    assert len(envoyes) == 1


@pytest.mark.asyncio
async def test_envoi_groupe_par_filtre(db_session, test_admin_user, base_releves, monkeypatch):
    _faux_smtp(monkeypatch)
    resume = await releves_module.preparer_selection(
        db_session, base_releves, exercice="2032", numeros=None,
        filtres={"recherche": "96070", "situation": "en_exercice"}, canaux=["email"],
    )
    assert resume["total"] == 1 and resume["envoyables"] == 1, resume
    assert resume["exemple"]["corps"].startswith("Chère Experte-Comptable,")


@pytest.mark.asyncio
async def test_lot_sans_destinataire_refuse(db_session, test_admin_user, base_releves):
    with pytest.raises(HTTPException) as exc:
        await releves_module.creer_lot(
            db_session, test_admin_user, base_releves, exercice="2032", numeros=["EC/32.96071"],
            filtres=None, canaux=["email"], renvoyer=False,
        )
    assert exc.value.status_code == 409


def test_appel_confraternel_et_libelle_de_l_ordre():
    assert appel_confraternel("M", "EC Cabinet") == "Cher Expert-Comptable,"
    assert appel_confraternel("F", "EC Salarié") == "Chère Experte-Comptable,"
    assert appel_confraternel("F", "Stagiaire") == "Chère Experte-Comptable stagiaire,"
    assert appel_confraternel(None, "EC Cabinet") == "Cher(e) Expert(e)-Comptable,"
    assert libelle_organisation("Conseil Provincial de Kinshasa") == "ONEC-RDC – Conseil Provincial de Kinshasa"
    assert libelle_organisation("ONEC-RDC Kinshasa") == "ONEC-RDC Kinshasa"
    assert libelle_organisation("") == "ONEC-RDC"


def test_couleurs_de_l_email_selon_la_conclusion():
    non = html_releve(_releve(_membre()))
    assert "background:#7f1d2d" in non and "#1e40af" not in non.split("Votre situation")[0]
    assert "Conclusion : NON EN RÈGLE – Tableau 2027" in non  # texte d'aperçu de la boîte de réception
    oui = html_releve(_releve(_membre(conclusion="INSCRIT", cotisation_etat="payee", nhv=130.0, formation_etat="atteint")))
    assert "background:#1e40af" in oui and "#7f1d2d" not in oui
    assert "#0f7b62" not in non and "#0f7b62" not in oui


def test_conformite_de_chaque_critere():
    r = _releve(_membre(cotisation_etat=None))
    assert r.criteres == [("Cotisation (pénalités comprises)", "-"), ("Formation (NHV)", "80 h validées sur les 3 dernières années (minimum requis : 120 h, dont au moins 20 h chaque année)")]
    assert r.conformites == [None, False]
    # Aucune donnée inconnue n'est signalée comme manquante : un tiret, partout.
    sans_nhv = _releve(_membre(cotisation_etat=None, nhv=None, formation_etat=None))
    assert sans_nhv.criteres == [("Cotisation (pénalités comprises)", "-"), ("Formation (NHV)", "-")]
    assert "renseign" not in sans_nhv.corps.lower() and "manquant" not in sans_nhv.corps.lower()


@pytest.mark.asyncio
async def test_panne_whatsapp_garde_l_email_parti_au_journal(monkeypatch):
    """L'e-mail est parti, WhatsApp lève : l'entrée de l'e-mail reste, WhatsApp est en échec."""

    async def faux_envoi(fn, /, **kwargs):
        return None

    async def whatsapp_en_panne(*args, **kwargs):
        raise RuntimeError("passerelle injoignable")

    class FausseSession:
        annulations = 0

        async def rollback(self):
            self.annulations += 1

    monkeypatch.setattr(releves_module, "send_in_thread", faux_envoi)
    monkeypatch.setattr(releves_module, "notify_whatsapp", whatsapp_en_panne)
    db = FausseSession()
    moyens = releves_module.Moyens(smtp=SimpleNamespace(host="h", port=465, user="u", password="p", sender="s"),
                                   whatsapp=SimpleNamespace(enabled=True))
    resultats, journal = await releves_module._envoyer_releve(
        db, _releve(_membre()), ["email", "whatsapp"], deja={}, renvoyer=False, moyens=moyens,
        organisation_id=1, exercice="2026", user_id=None,
    )
    assert [(j.canal, j.statut) for j in journal] == [("email", "envoye"), ("whatsapp", "echec")]
    assert "passerelle injoignable" in journal[1].erreur
    assert [r["statut"] for r in resultats] == ["envoye", "echec"]
    assert db.annulations == 1


def test_texte_modifie_avant_envoi_sans_toucher_a_la_situation():
    from fastapi import HTTPException

    from app.modules.tableau.releves import html_releve, personnaliser

    r = _releve(_membre())
    criteres, conclusion, empreinte = list(r.criteres), r.conclusion_libelle, r.empreinte
    personnaliser(r, annonce="  Voici votre situation, mise à jour après la réunion du Bureau.  ", consigne="Passez au secrétariat.")
    assert r.annonce == "Voici votre situation, mise à jour après la réunion du Bureau."
    assert "mise à jour après la réunion du Bureau" in r.corps and "Passez au secrétariat." in r.corps
    assert "Passez au secrétariat." in html_releve(r)
    # La situation et la conclusion ne bougent pas, ni l'empreinte qui sert à repérer un doublon.
    assert r.criteres == criteres and r.conclusion_libelle == conclusion and r.empreinte == empreinte
    with pytest.raises(HTTPException):
        personnaliser(r, annonce="   ")


def test_l_exercice_d_import_prepare_le_tableau_suivant():
    from app.modules.tableau.verdict import annee_tableau

    # Aucune année en dur : l'exercice X prépare toujours le Tableau X+1.
    assert annee_tableau("2026") == "2027"
    assert annee_tableau("2027") == "2028"
    assert annee_tableau(2030) == "2031"
    assert annee_tableau("") == ""


def test_consigne_type_selon_la_categorie():
    def consigne(categorie):
        return _releve(_membre(categorie=categorie)).consigne

    assert consigne("EC Indépendant") == (
        "Si un paiement effectué à la banque n'a pas été pris en compte, merci de nous transmettre votre "
        "preuve de paiement (bordereau ou avis de virement). Si une formation suivie, votre assurance ou "
        "votre chiffre d'affaires 2025 n'apparaît pas ci-dessus, merci de le déclarer sur votre espace membre."
    )
    assert consigne("EC Salarié") == consigne("EC Cabinet")


def test_la_consigne_accorde_le_pronom_avec_l_assurance():
    societe = _membre(categorie="Société", numero_ordre="SEC/20.00031", raison_sociale="CABINET X SARL",
                      cotisation_etat="payee", chiffre_affaires=True, assurance=False)
    assert _releve(societe).consigne == (
        "Si l'assurance de votre société n'apparaît pas ci-dessus, merci de la déclarer sur votre espace membre."
    )


def test_la_consigne_tait_les_criteres_en_ordre():
    # Cotisation réglée, formation insuffisante : seule la formation est à déclarer.
    r = _releve(_membre(cotisation_etat="payee"))
    assert r.consigne == "Si une formation suivie n'apparaît pas ci-dessus, merci de la déclarer sur votre espace membre."
    assert "preuve de paiement" not in r.corps
    # Formation atteinte, cotisation due : seule la preuve de paiement.
    r = _releve(_membre(nhv=130.0, formation_etat="atteint"))
    assert "preuve de paiement" in r.consigne and "formation" not in r.consigne


def test_ligne_cotisation_penalites_et_arrieres():
    from app.modules.tableau.releves import html_releve

    r = _releve(_membre(cotisation_etat="payee"))
    assert r.criteres[0] == ("Cotisation (pénalités comprises)", "en ordre")
    # La précision entre parenthèses est grisée dans l'e-mail.
    html = html_releve(r)
    assert "<strong>Cotisation <span style=\"color:" in html and "(pénalités comprises)</span> :</strong>" in html


def test_motifs_sous_la_conclusion_d_un_membre_non_en_regle():
    r = _releve(_membre())
    assert r.motifs == [
        "Cotisation partiellement réglée : le solde reste à régler.",
        "Formation insuffisante : 80 h validées sur 120 h requises sur les 3 dernières années (dont au moins 20 h chaque année), soit 40 h à compléter.",
    ]
    assert (
        "Conclusion : NON EN RÈGLE\nMotifs :\n- Cotisation partiellement réglée" in r.corps
    )
    texte = templates.render_event(TABLEAU_SITUATION, variables_whatsapp(r))
    assert "Conclusion : *NON EN RÈGLE*\n━━━━━━━━━━━━━━\n\n*Motifs*\n▸ Cotisation partiellement réglée" in texte
    page = html_releve(r)
    assert "Motifs" in page and "soit 40 h à compléter" in page

    # Société : données absentes et défauts, chacun nommé.
    societe = _releve(_membre(categorie="Société", numero_ordre="SEC/20.00031", cotisation_etat=None,
                              chiffre_affaires=False, assurance=None))
    assert societe.motifs == [
        "Cotisation : aucun paiement n'est enregistré à votre dossier.",
        "Assurance : aucune attestation n'est enregistrée au dossier ; une attestation couvrant l'année 2027"
        " est à déclarer sur votre espace membre.",
        "Chiffre d'affaires 2025 non déclaré : il est à déclarer sur votre espace membre.",
    ]


def test_motifs_absents_en_regle_et_decision_sans_critere_en_defaut():
    en_regle = _releve(_membre(conclusion="INSCRIT", cotisation_etat="payee", nhv=132.0, formation_etat="atteint"))
    assert en_regle.motifs == [] and "Motif" not in en_regle.corps
    assert "Motif" not in templates.render_event(TABLEAU_SITUATION, variables_whatsapp(en_regle))
    # Tout est conforme, mais la commission a conclu autrement.
    tranche = _releve(_membre(cotisation_etat="payee", nhv=132.0, formation_etat="atteint"))
    assert tranche.motifs == [releves_module.MOTIF_DECISION]
    assert "Motif :\n- Décision de la Commission Tableau." in tranche.corps
    # L'empreinte ne bouge pas : un relevé déjà envoyé ne repart pas.
    assert tranche.empreinte == releves_module._empreinte(
        "2026", "EC/18.00245", "NON INSCRIT",
        [f"{label} : {valeur}" for label, valeur in tranche.criteres],
    )



def _notes(reste_n="0", reste_penalites_n="0", reste_penalites_anterieures="0"):
    return {"du_n": "600", "reste_n": reste_n, "du_anterieur": "0", "reste_anterieur": "0",
            "reste_penalites_n": reste_penalites_n, "reste_penalites_anterieures": reste_penalites_anterieures}


def test_penalites_citees_dans_le_motif_seulement_si_elles_restent_dues():
    def motif(etat, notes):
        return _releve(_membre(nhv=132.0, formation_etat="atteint", cotisation_etat=etat,
                               cotisation_notes=notes)).motifs[0]

    assert motif("non_payee", _notes(reste_penalites_n="50")) == (
        "Pénalités non réglées : la cotisation est payée, mais des pénalités restent dues."
    )
    assert motif("non_payee", _notes(reste_n="200", reste_penalites_anterieures="50")) == (
        "Cotisation partiellement réglée : le solde reste à régler, ainsi que les pénalités dues."
    )
    assert motif("non_payee", _notes(reste_n="600", reste_penalites_n="50")) == (
        "Cotisation non réglée : elle reste due, ainsi que les pénalités."
    )
    # Aucune pénalité due, ou aucune note pour le savoir : le mot n'apparaît pas.
    assert motif("non_payee", _notes(reste_n="600")) == "Cotisation non réglée : elle reste due."
    assert "pénalit" not in motif("partielle", None)



def test_penalites_hors_releve_quand_la_categorie_ne_les_compte_pas():
    reglages = verdict_engine.TableauReglages.from_dict(
        {"definitions_par_categorie": {"EC Cabinet": {"cotisation_penalites": False}}})
    r = construire_releve(
        _membre(nhv=132.0, formation_etat="atteint", cotisation_etat="non_payee",
                cotisation_notes=_notes(reste_n="600", reste_penalites_n="50")),
        exercice="2026", reglages=reglages, organisation="Conseil Provincial de Kinshasa",
    )
    assert "pénalit" not in r.corps
    assert r.motifs == ["Cotisation non réglée : elle reste due."]




@pytest.mark.asyncio
async def test_un_import_ne_fait_pas_revenir_les_reglages_aux_valeurs_initiales(base_releves, db_session, test_admin_user):
    from app.modules.tableau import service

    org = base_releves
    imp = (await db_session.execute(
        select(TableauImport).where(TableauImport.organisation_id == org, TableauImport.exercice == "2032")
    )).scalars().first()
    try:
        await service.set_reglages(db_session, org, imp.id, {"age_seuil": 77})
        # Un fichier source plus récent arrive : les réglages ne bougent pas.
        pp = _xlsx(
            ["N° Ordre", "Nom", "Statut", "Sexe", "Email", "Actif"],
            [["EC/32.96072", "KALALA Ana", "en cabinet", "F", None, "Oui"]],
        )
        recent = await import_source_snapshot(
            db_session, test_admin_user, org, "pp-2032b.xlsx", pp, "personnes_physiques", "2032", date(2032, 9, 1),
        )
        reglages = await service.get_reglages(db_session, org, recent.imp.id)
        assert reglages["age_seuil"] == 77
        # Ceux de la fixture, enregistrés avant, sont toujours là.
        assert reglages["criteres_par_categorie"] == {"EC Cabinet": {"cotisation": "ignore"}}
        assert (await service.reglages_conseil(db_session, org)).age_seuil == 77
    finally:
        await db_session.rollback()


def test_la_ligne_formation_detaille_chaque_annee_du_bilan_forco():
    bilan = {"Hv1": 30, "Hv2": 20, "Hv3": 50}
    r = _releve(_membre(nhv=100.0, heures_bilan=bilan))
    assert r.formation_detail["total"] == 100 and r.formation_detail["total_min"] == 120
    assert [a["annee"] for a in r.formation_detail["annees"]] == ["2024", "2025", "2026"]
    assert "- Formation (NHV) : 100 h validées sur les 3 dernières années (minimum requis : 120 h, dont au moins 20 h chaque année)\n" \
        "  2024 : 30 h · 2025 : 20 h · 2026 : 50 h\n" in r.corps
    assert "20 h à compléter" in " ".join(r.motifs)
    assert r.avertissements == []
    html_ = html_releve(r)
    assert "Minimum exigé" in html_ and ">2024<" in html_ and ">100 h<" in html_
    assert (
        "*100 h validées sur les 3 dernières années*\nMinimum requis : 120 h, dont au moins 20 h chaque année\n\n"
        "```Heures    2024  2025  2026\nValidées    30    20    50\nMinimum     20    20    20```"
    ) in templates.render_event(TABLEAU_SITUATION, variables_whatsapp(r))


def test_le_total_reste_sigma_et_un_ecart_est_signale_a_qui_envoie():
    r = _releve(_membre(nhv=130.0, heures_bilan={"Hv1": 30, "Hv2": 20, "Hv3": 50}))
    assert r.formation_detail["total"] == 130
    assert "130 h validées" in r.corps and ">130 h<" in html_releve(r)
    assert len(r.avertissements) == 1 and "130 h" in r.avertissements[0] and "100 h" in r.avertissements[0]
    # L'avertissement ne part pas chez le membre.
    assert "Hv1 + Hv2" not in r.corps and "Hv1 + Hv2" not in html_releve(r)


def test_un_membre_d_un_an_ne_voit_que_son_annee():
    r = _releve(_membre(numero_ordre="EC/25.00010", nhv=40.0, formation_etat="atteint", heures_bilan={"Hv2": 5, "Hv3": 40}))
    assert [a["annee"] for a in r.formation_detail["annees"]] == ["2026"]
    assert "  2026 : 40 h\n" in r.corps
    # Sans bilan Forco, la ligne reste celle du NHV.
    assert _releve(_membre()).formation_detail is None


def test_le_message_donne_par_annee_les_heures_declarees_validees_et_retenues():
    r = _releve(_membre(nhv=118.0, heures_bilan={
        "Hd1": 35, "Hv1": 35, "Hr1": 35, "Hd2": 0, "Hv2": 0, "Hr2": 0, "Hd3": 47, "Hv3": 83, "Hr3": 83, "Σ": 118, "__mode": 2,
    }))
    lignes = [
        "2024 : 35 h déclarées · 35 h validées · 35 h retenues",
        "2025 : aucune heure déclarée (minimum de 20 h non atteint)",
        "2026 : 47 h déclarées · 83 h validées · 83 h retenues",
    ]
    assert "118 h retenues sur les 3 dernières années" in r.corps
    assert "\n  " + "\n  ".join(lignes) + "\n" in r.corps
    assert (
        "```Heures     2024  2025  2026\nDéclarées    35     0    47\nValidées     35     0    83\n"
        "Retenues     35     0    83\nMinimum      20    20    20```"
    ) in templates.render_event(TABLEAU_SITUATION, variables_whatsapp(r))
    html_ = html_releve(r)
    rangs = [html_.index(t) for t in ("Heures déclarées", "Heures validées", "Heures retenues", "Minimum exigé")]
    assert rangs == sorted(rangs)
    d = r.formation_detail
    assert (d["total_declarees"], d["total_validees"], d["total_retenues"]) == (82, 118, 118)
    # Tout ce qui est validé est retenu : rien à expliquer.
    assert d["note_retenues"] is None


def test_des_heures_validees_non_retenues_sont_expliquees():
    r = _releve(_membre(nhv=120.0, formation_etat="atteint", heures_bilan={
        "Hd1": 109, "Hv1": 109, "Hr1": 80, "Hd2": 38, "Hv2": 38, "Hr2": 0, "Hd3": 72, "Hv3": 72, "Hr3": 40, "Σ": 120, "__mode": 2,
    }))
    note = "Le minimum de chaque année se vérifie sur les heures validées ; le total exigé, sur les heures retenues."
    assert "  2025 : 38 h déclarées · 38 h validées · 0 h retenues\n" in r.corps
    assert note in r.corps and note in html_releve(r) and f"_{note}_" in variables_whatsapp(r)["resume"]
    assert (r.formation_detail["total_validees"], r.formation_detail["total_retenues"]) == (219, 120)


def test_un_bilan_du_mode_1_n_affiche_pas_d_heures_retenues():
    r = _releve(_membre(nhv=100.0, heures_bilan={"Hd1": "45.00", "Hv1": "30.00", "Hd2": 20, "Hv2": 20, "Hd3": 50, "Hv3": 50, "__mode": 1}))
    assert "  2024 : 45 h déclarées · 30 h validées\n" in r.corps
    assert "retenues" not in r.corps and "Heures retenues" not in html_releve(r)


@pytest.mark.parametrize("ligne, exigence, minima, total_min, note", [
    ({"par_an_min": 20}, " (minimum requis : 20 h chaque année)", [20, 20], None,
     "Le minimum de chaque année se vérifie sur les heures validées."),
    ({"total_min": 40}, " (minimum requis : 40 h)", [None, None], 40, "Le total exigé se vérifie sur les heures retenues."),
    ({"par_an_min": 20, "total_min": 60}, " (minimum requis : 60 h, dont au moins 20 h chaque année)", [20, 20], 60,
     "Le minimum de chaque année se vérifie sur les heures validées ; le total exigé, sur les heures retenues."),
    ({}, "", [None, None], None, None),
])
def test_un_minimum_ne_s_affiche_que_s_il_est_regle_pour_l_anciennete(ligne, exigence, minima, total_min, note):
    reglages = _reglages_releve(formation_paliers=[
        {"anciennete": 0, "colonnes": []},
        {"anciennete": 2, "colonnes": ["Hv2", "Hv3"], **ligne},
        {"anciennete": 3, "colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": 20, "cumul": True},
    ])
    membre = _membre(numero_ordre="EC/24.00001", nhv=70.0, formation_etat="atteint", heures_bilan={
        "Hd2": 50, "Hv2": 50, "Hr2": 40, "Hd3": 30, "Hv3": 30, "Hr3": 30, "Σ": 70, "__mode": 2})
    r = construire_releve(membre, exercice="2026", reglages=reglages, organisation="")
    assert dict(r.criteres)["Formation (NHV)"] == f"70 h retenues sur les 2 dernières années{exigence}"
    assert [a["minimum"] for a in r.formation_detail["annees"]] == minima
    assert r.formation_detail["total_min"] == total_min and r.formation_detail["note_retenues"] == note
    assert ("Minimum exigé" in html_releve(r)) is bool(exigence)


def test_le_motif_sans_bilan_ne_cite_pas_un_total_non_regle():
    motifs = _releve(_membre(numero_ordre="EC/24.00001", nhv=15.0)).motifs
    assert motifs[-1] == "Formation insuffisante : 15 h validées sur les 2 dernières années, pour au moins 20 h exigées chaque année."


def _reglages_releve(**donnees):
    return verdict_engine.TableauReglages.from_dict(donnees)


def test_l_annee_sous_le_minimum_annuel_est_signalee_dans_le_detail():
    r = _releve(_membre(nhv=95.0, heures_bilan={"Hv1": 45, "Hv2": 0, "Hv3": 50}))
    assert "  2024 : 45 h · 2025 : 0 h (moins de 20 h) · 2026 : 50 h\n" in r.corps
    assert "dont au moins 20 h chaque année" in r.corps


def test_un_membre_d_un_an_est_juge_sur_les_heures_de_son_annee_pas_sur_sigma():
    # Inscrit en 2025 : seule 2026 compte. Σ (95 h) couvre trois années et ne la décrit pas.
    membre = _membre(numero_ordre="EC/25.00604", nhv=95.0, formation_etat="insuffisant",
                     heures_bilan={"Hv1": 60, "Hv2": 35, "Hv3": 0})
    r = _releve(membre)
    assert "- Formation (NHV) : 0 h validées sur la dernière année (minimum requis : 20 h)\n" in r.corps
    # Les 95 h ne disparaissent pas sans un mot : le relevé dit pourquoi elles ne comptent pas.
    note = ("Votre inscription au Tableau date de 2025 : seules les heures de 2026 comptent pour vous. "
            "Les 95 h validées en 2024 et 2025 ne sont pas retenues.")
    assert f"  2026 : 0 h (moins de 20 h)\n  {note}\n" in r.corps
    assert note in html_releve(r) and f"_{note}_" in variables_whatsapp(r)["resume"]
    assert r.formation_detail["origine"] == "inscrit en 2025"
    assert r.formation_detail["ecartees"] == [
        {"annee": "2024", "heures": 60.0, "declarees": None, "retenues": None},
        {"annee": "2025", "heures": 35.0, "declarees": None, "retenues": None},
    ]
    assert r.formation_detail["total"] == 0 and r.avertissements == []
    assert r.motifs[-1].startswith("Formation insuffisante en 2026 : 0 h validées")


def test_le_motif_de_formation_nomme_l_annee_qui_peche():
    reglages = _reglages_releve(formation_paliers=[
        {"anciennete": 0, "colonnes": []},
        {"anciennete": 3, "colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": 20, "cumul": True},
    ])
    membre = _membre(nhv=130.0, heures_bilan={"Hv1": 60, "Hv2": 10, "Hv3": 60})
    motifs = construire_releve(membre, exercice="2026", reglages=reglages, organisation="").motifs
    assert motifs[-1] == "Formation insuffisante : 130 h validées de 2024 à 2026, sur 120 h requises, mais en 2025 (10 h validées), le minimum de 20 h par an n'est pas atteint."
    # Le total sous le minimum : la période en années.
    membre = _membre(nhv=100.0, heures_bilan={"Hv1": 30, "Hv2": 20, "Hv3": 50})
    motifs = construire_releve(membre, exercice="2026", reglages=reglages, organisation="").motifs
    assert motifs[-1] == "Formation insuffisante : 100 h validées de 2024 à 2026, sur 120 h requises (dont au moins 20 h chaque année), soit 20 h à compléter."
    # L'année faible et le total ensemble : le plancher annuel, puis ce qui reste à faire.
    membre = _membre(nhv=95.0, heures_bilan={"Hv1": 45, "Hv2": 0, "Hv3": 50})
    motifs = construire_releve(membre, exercice="2026", reglages=reglages, organisation="").motifs
    assert motifs[-1] == (
        "Formation insuffisante : 95 h validées de 2024 à 2026, sur 120 h requises, soit 25 h à compléter ; "
        "en 2025 (0 h validées), le minimum de 20 h par an n'est pas atteint."
    )


def test_le_motif_d_une_seule_annee_et_de_la_tranche_suivent_les_reglages():
    un_an = _membre(numero_ordre="EC/25.00010", nhv=15.0, heures_bilan={"Hv3": 15})
    motifs = _releve(un_an).motifs
    assert motifs[-1] == "Formation insuffisante en 2026 : 15 h validées, sous le minimum annuel de 20 h, soit 5 h à compléter."
    reglages = _reglages_releve(definitions_par_categorie={"EC Cabinet": {
        "formation_tranche_de": 40, "formation_tranche_a": 79, "formation_tranche_action": "non_inscrit"}})
    motifs = construire_releve(_membre(nhv=60.0), exercice="2026", reglages=reglages, organisation="").motifs
    assert "tranche de 40 à 79 h, que la Commission tient pour non en règle" in motifs[-1]


def test_les_motifs_d_assurance_et_de_chiffre_d_affaires_citent_les_dates_reglees():
    reglages = _reglages_releve(definitions_par_categorie={"EC Indépendant": {
        "assurance_fin_min": "2026-12-31", "ca_declaration_min": "2026-07-01"}})
    membre = _membre(categorie="EC Indépendant", cotisation_etat="payee", formation_etat="atteint", nhv=130.0,
                     assurance=False, chiffre_affaires=False)
    motifs = construire_releve(membre, exercice="2026", reglages=reglages, organisation="").motifs
    # L'assurance nomme l'année du Tableau en préparation, pas la date du réglage.
    assert motifs[0] == (
        "Assurance non valide : une attestation couvrant l'année 2027"
        " est à déclarer sur votre espace membre."
    )
    assert "31/12/2026" not in motifs[0]
    assert motifs[1] == (
        "Chiffre d'affaires 2025 non déclaré : il est à déclarer sur votre espace membre."
    )
    # Sans date réglée, même phrase : l'année vient de l'exercice.
    motifs = construire_releve(membre, exercice="2026", reglages=REGLAGES, organisation="").motifs
    assert "couvrant l'année 2027" in motifs[0]
    assert motifs[1] == "Chiffre d'affaires 2025 non déclaré : il est à déclarer sur votre espace membre."
    # Aucune attestation : on dit aussi laquelle transmettre.
    motifs = construire_releve({**membre, "assurance": None}, exercice="2026", reglages=REGLAGES, organisation="").motifs
    assert motifs[0] == (
        "Assurance : aucune attestation n'est enregistrée au dossier ; une attestation couvrant "
        "l'année 2027 est à déclarer sur votre espace membre."
    )


def test_un_membre_du_conseil_sans_fonction_est_nomme_comme_tel():
    r = construire_releve(_membre(), exercice="2026", reglages=REGLAGES, organisation="", conseil="Conseil Provincial")
    assert "Monsieur MUKENDI Patrick, Membre du Conseil Provincial – N° d'ordre : EC/18.00245" in r.corps
    assert r.qualite_conseil == "Membre du Conseil Provincial"
    assert "notre haute considération" in r.corps


UNITES = {"Conseil Provincial": 1, "Commission Tableau": 2, "BUREAU": 3}


def test_les_fiches_d_une_personne_sont_reunies_pour_la_reconnaitre():
    def fiche(unite, fonction, nom, matricule=None, email=None):
        return SimpleNamespace(
            service=SimpleNamespace(id=UNITES[unite], libelle=unite), function=SimpleNamespace(label=fonction), custom_title=None,
            full_name=nom, matricule=matricule, email=email, user_id=None,
        )
    fiches = [
        # La fiche du Conseil n'a ni matricule ni e-mail ; celle de la commission, si.
        fiche("Conseil Provincial", "Trésorier", "BENGA NSUNGI Jolie Rachel"),
        fiche("Commission Tableau", "Trésorier", "BENGA NSUNGI Jolie Rachel", matricule="EC/18.00036"),
        fiche("Conseil Provincial", "Membre du conseil", "KIPAMPE KINDUELO LUMBU Lyvie"),
        fiche("Conseil Provincial", "Assistant(e)", "Joyeux MUELA", email="muela@example.org"),
        fiche("Commission Tableau", "Président", "HORS CONSEIL Paul", matricule="EC/16.00001"),
        fiche("BUREAU", "Trésorier", "BENGA NSUNGI Jolie Rachel"),
    ]
    # Sans réglage, l'unité Conseil.
    assert releves_module.unite_du_releve(fiches) == 1
    personnes = releves_module._personnes(fiches)
    qualite = releves_module._qualite
    assert qualite(personnes, "EC/18.00036", [], "BENGA NSUNGI JOLIE Rachel", "F") == ("Trésorière", "Conseil Provincial")
    # Un post-nom en moins dans la base : le nom reste reconnu.
    assert qualite(personnes, "EC/16.00573", [], "KINDUELO LUMBU LYVIE", "F") == (None, "Conseil Provincial")
    # Ni l'assistant ni le président d'une commission hors Conseil ne siègent.
    assert qualite(personnes, "", ["muela@example.org"], "MUELA Joyeux", "M") == (None, None)
    assert qualite(personnes, "EC/16.00001", [], "HORS CONSEIL Paul", "M") == (None, None)

    # L'unité est réglable : le Bureau, et seuls ses membres sont nommés.
    assert releves_module.unite_du_releve(fiches, 3) == 3
    bureau = releves_module._personnes(fiches, 3)
    assert qualite(bureau, "EC/18.00036", [], "BENGA NSUNGI JOLIE Rachel", "F") == ("Trésorière", "BUREAU")
    assert qualite(bureau, "EC/16.00573", [], "KINDUELO LUMBU LYVIE", "F") == (None, None)
    # Une unité inconnue (supprimée) revient au Conseil.
    assert releves_module.unite_du_releve(fiches, 99) == 1


# ── Mise en règle par la commission ─────────────────────────────────────────


def _mis_en_regle(portee, criteres, motif, **extra):
    delai = extra.pop("delai", None)
    donnees = {"conclusion": "INSCRIT", "cotisation_etat": "payee", "formation_etat": "insuffisant", "nhv": 6.0}
    donnees.update(extra)
    return _membre(
        deliberation={
            "id": 7, "conclusion": "INSCRIT", "portee": portee, "criteres": criteres, "motif": motif,
            "reference_seance": "Séance du 20/11/2026", "delai_regularisation": delai,
        },
        **donnees,
    )


def _valeur(releve, debut):
    return next(valeur for label, valeur in releve.criteres if label.startswith(debut))


def test_mise_en_regle_justifiee_ne_laisse_pas_croire_a_un_droit_plein():
    releve = _releve(_mis_en_regle("justifiee", ["formation"], "Formation justifiée par des pièces probantes"))
    assert releve.en_regle
    assert releve.conclusion_libelle == "EN RÈGLE, par décision de la Commission Tableau"
    assert _valeur(releve, "Formation") == "justifiée auprès de la Commission Tableau"
    assert releve.formation_detail is None
    assert releve.motifs == ["Formation justifiée par des pièces probantes (Séance du 20/11/2026)."]
    assert releve.consigne == ""
    assert "Décision de la Commission Tableau :" in releve.corps
    assert any("Relisez-le avant d'envoyer" in a for a in releve.avertissements)
    assert "Décision de la Commission Tableau" in html_releve(releve)
    assert "*Décision de la Commission Tableau*" in variables_whatsapp(releve)["motifs"]


def test_derogation_liste_ce_qui_reste_a_remplir_avec_le_delai():
    releve = _releve(_mis_en_regle("derogation", ["formation"], "Cas de force majeure", delai=date(2027, 3, 31)))
    assert releve.conclusion_libelle == "EN RÈGLE, par dérogation de la Commission Tableau"
    # La valeur des fichiers reste affichée : la condition n'est pas remplie.
    assert _valeur(releve, "Formation") != "justifiée auprès de la Commission Tableau"
    assert releve.motifs[0] == "Cas de force majeure (Séance du 20/11/2026)."
    assert releve.motifs[1] == "Les conditions suivantes restent à remplir, avant le 31/03/2027 :"
    assert releve.motifs[2].startswith("Formation")
    assert "formation" in releve.consigne
    # La cotisation, en ordre, n'appelle aucune démarche.
    assert "preuve de paiement" not in releve.consigne


def test_un_critere_non_couvert_par_la_decision_reste_a_remplir():
    # La commission a justifié la cotisation, mais la formation n'est pas remplie non plus.
    releve = _releve(_mis_en_regle(
        "justifiee", ["cotisation"], "Cotisation régularisée après la date de situation", cotisation_etat="non_payee",
    ))
    assert _valeur(releve, "Cotisation") == "justifiée auprès de la Commission Tableau"
    assert releve.motifs[1] == "Les conditions suivantes restent à remplir :"
    assert [m for m in releve.motifs[2:] if m.startswith("Formation")]
    assert not [m for m in releve.motifs[2:] if m.startswith("Cotisation")]


def test_mise_en_regle_d_un_membre_qui_remplit_tout_reste_un_releve_ordinaire():
    releve = _releve(_mis_en_regle(
        "justifiee", ["cotisation"], "Erreur dans les données importées", formation_etat="atteint", nhv=130.0,
    ))
    assert releve.conclusion_libelle == "EN RÈGLE"
    assert releve.motifs == []
    assert releve.avertissements == []


def test_la_portee_de_la_mise_en_regle_est_controlee():
    from app.modules.tableau.deliberations import _valider_portee

    with pytest.raises(HTTPException):
        _valider_portee("INSCRIT", ["formation"], None, None)
    with pytest.raises(HTTPException):
        _valider_portee("INSCRIT", [], "justifiee", None)
    with pytest.raises(HTTPException):
        _valider_portee("INSCRIT", ["formation"], "justifiee", date(2099, 1, 1))
    with pytest.raises(HTTPException):
        _valider_portee("INSCRIT", [], "derogation", date(2020, 1, 1))
    assert _valider_portee("INSCRIT", [], "derogation", date(2099, 1, 1)) == ("derogation", date(2099, 1, 1))
    # Un retrait n'a pas de portée : elle est ignorée.
    assert _valider_portee("NON INSCRIT", ["formation"], "derogation", date(2099, 1, 1)) == (None, None)


def test_mise_en_regle_par_la_tranche_nhv_est_dite_au_membre():
    """La tranche « En règle » des réglages est une délibération de la commission :
    le relevé la cite, et la formation reste à compléter."""
    releve = _releve(_membre(
        conclusion="INSCRIT", cotisation_etat="payee", formation_etat="insuffisant", nhv=109.0,
        regle_deliberation={"type": "tranche", "critere": "formation",
                            "libelle": "NHV 109 h, sous les 120 h requises, dans la tranche 50 h à 119 h"},
    ))
    assert releve.conclusion_libelle == "EN RÈGLE, par décision de la Commission Tableau"
    assert releve.motifs[0] == (
        "Formation admise par délibération de la Commission Tableau : "
        "NHV 109 h, sous les 120 h requises, dans la tranche 50 h à 119 h."
    )
    assert releve.motifs[1] == "Les conditions suivantes restent à remplir :"
    assert any(m.startswith("Formation insuffisante") for m in releve.motifs[2:])


def test_exemption_d_age_des_reglages_est_dite_au_membre():
    releve = _releve(_membre(
        conclusion="INSCRIT", cotisation_etat="payee", formation_etat="insuffisant", nhv=10.0,
        regle_deliberation={"type": "age", "critere": "formation", "libelle": "Membre de plus de 70 ans (74) : exempté des 120h"},
    ))
    assert releve.conclusion_libelle == "EN RÈGLE, par décision de la Commission Tableau"
    assert _valeur(releve, "Formation") == "exemptée par la Commission Tableau"
    assert releve.motifs == ["Membre de plus de 70 ans (74) : exempté des 120h."]


def test_un_ancien_membre_n_a_pas_d_annee_ecartee():
    r = _releve(_membre(nhv=95.0, heures_bilan={"Hv1": 45, "Hv2": 0, "Hv3": 50}))
    assert r.formation_detail["ecartees"] == [] and r.formation_detail["note"] is None


_BILAN_TROIS_HEURES = {
    "Hd1": 60, "Hv1": 50, "Hr1": 50, "Hd2": 60, "Hv2": 40, "Hr2": 10, "Hd3": 15, "Hv3": 60, "Hr3": 60, "Σ": 120, "__mode": 2,
}


def _reglages_minimum_sur(sur):
    return _reglages_releve(formation_paliers=[
        {"anciennete": 0, "colonnes": []},
        {"anciennete": 1, "colonnes": ["Hv3"], "par_an_min": 20, "par_an_sur": sur},
        {"anciennete": 3, "colonnes": ["Hv1", "Hv2", "Hv3"], "par_an_min": 20, "par_an_sur": sur, "cumul": True},
    ])


@pytest.mark.parametrize("sur, conformes, motif", [
    ("validees", [True, True, True], None),
    ("declarees", [True, True, False], "en 2026 (15 h déclarées), le minimum de 20 h par an n'est pas atteint"),
    ("retenues", [True, False, True], "en 2025 (10 h retenues), le minimum de 20 h par an n'est pas atteint"),
])
def test_le_minimum_annuel_se_verifie_sur_les_heures_choisies(sur, conformes, motif):
    reglages = _reglages_minimum_sur(sur)
    dossier = {"categorie": "EC Cabinet", "numero_ordre": "EC/16.00001", "heures_forco": 120.0, "heures_bilan": _BILAN_TROIS_HEURES}
    etat = verdict_engine.etat_formation(dossier, 2026, reglages)
    assert etat == ("insuffisant" if motif else "atteint")
    r = construire_releve(
        _membre(numero_ordre="EC/16.00001", nhv=120.0, formation_etat=etat, heures_bilan=_BILAN_TROIS_HEURES),
        exercice="2026", reglages=reglages, organisation="",
    )
    detail = r.formation_detail
    assert [a["conforme"] for a in detail["annees"]] == conformes
    assert (detail["minimum_sur"], detail["total_sur"], detail["total"], detail["total_validees"]) == (sur, "retenues", 120, 150)
    if motif:
        assert motif in " ".join(r.motifs)
    if sur == "retenues":
        assert "Le minimum de chaque année et le total exigé se vérifient sur les heures retenues." in html_releve(r)


def test_une_seule_annee_se_juge_sur_les_heures_choisies():
    reglages = _reglages_minimum_sur("declarees")
    dossier = {"categorie": "EC Cabinet", "numero_ordre": "EC/25.00001", "heures_forco": 120.0, "heures_bilan": _BILAN_TROIS_HEURES}
    assert verdict_engine.etat_formation(dossier, 2026, reglages) == "insuffisant"
    r = construire_releve(
        _membre(numero_ordre="EC/25.00001", nhv=120.0, formation_etat="insuffisant", heures_bilan=_BILAN_TROIS_HEURES),
        exercice="2026", reglages=reglages, organisation="",
    )
    assert "15 h déclarées" in dict(r.criteres)["Formation (NHV)"]
    assert (r.formation_detail["total"], r.formation_detail["total_validees"]) == (15, 60)
    assert "Formation insuffisante en 2026 : 15 h déclarées" in " ".join(r.motifs)


def test_sans_les_heures_choisies_les_validees_comptent():
    bilan = {"Hv1": 40, "Hv2": 40, "Hv3": 40, "Σ": 120, "__mode": 1}
    dossier = {"categorie": "EC Cabinet", "numero_ordre": "EC/16.00001", "heures_forco": 120.0, "heures_bilan": bilan}
    for sur in ("declarees", "retenues"):
        reglages = _reglages_minimum_sur(sur)
        assert verdict_engine.heures_du_minimum(reglages.formation_paliers[-1], bilan) == "validees"
        assert verdict_engine.etat_formation(dossier, 2026, reglages) == "atteint"


def test_seul_un_choix_connu_autre_que_les_validees_s_enregistre():
    def lu(**ligne):
        return _reglages_releve(formation_retour={"colonnes": ["Hv3"], **ligne}).formation_retour.get("par_an_sur")
    assert lu(par_an_min=20, par_an_sur="retenues") == "retenues"
    assert lu(par_an_min=20, par_an_sur="validees") is None
    assert lu(par_an_min=20, par_an_sur="autre") is None
    assert lu(par_an_min=20, par_an_sur=["retenues"]) is None
    assert lu(par_an_sur="retenues") is None


def test_des_heures_retenues_au_dela_des_declarees_sont_dites_deliberees():
    def releve(**heures):
        bilan = {"Hd1": 35, "Hv1": 35, "Hr1": 35, "Hd2": 40, "Hv2": 40, "Hr2": 20, "Hd3": 47, "Hv3": 83, "Hr3": 83, "Σ": 138, "__mode": 2, **heures}
        return _releve(_membre(nhv=138.0, formation_etat="atteint", heures_bilan=bilan))

    debut = "Heures retenues par délibération de la Commission Tableau : "
    r = releve()
    # 2024 égale et 2025 réduite : seule 2026 est accordée au-delà de la déclaration.
    note = f"{debut}en 2026, 83 h retenues pour 47 h déclarées."
    assert r.formation_detail["note_deliberees"] == note
    assert note in r.corps and note in html_releve(r) and f"_{note}_" in variables_whatsapp(r)["resume"]
    assert releve(Hd1=0).formation_detail["note_deliberees"] == (
        f"{debut}en 2024, 35 h retenues pour 0 h déclarées ; en 2026, 83 h retenues pour 47 h déclarées."
    )
    # Heures déclarées absentes du fichier, ou bilan sans heures retenues : rien à affirmer.
    assert releve(Hd3=None).formation_detail["note_deliberees"] is None
    assert releve(__mode=1).formation_detail["note_deliberees"] is None
