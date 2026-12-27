# Module Bibliothèque d'ONEC Smart : spécification de développement

> **Pour l'agent (Codex, Claude Code) :** ce document est la référence du module. Placez-le dans `docs/bibliotheque/SPEC_MODULE_BIBLIOTHEQUE.md`. Développez **un lot à la fois** (partie 12), avec ses tests, puis arrêtez-vous et rendez compte. Si le code réel contredit ce document, le code réel l'emporte : signalez l'écart.

Code de référence : branche `master`, commit `23aeacf` du 27 décembre 2026.

## 0. Consignes à l'agent

1. Lisez d'abord `AGENTS.md`, `backend/app/modules/tableau/` et `frontend/src/contexts/AppContext.tsx`. Le module Tableau est le modèle à suivre.
2. Réutilisez l'existant : comptes, permissions, numérotation, courriels, exports, composants d'interface. N'ajoutez une dépendance que si la partie 9.4 le prévoit.
3. N'utilisez pas de double source de vérité. La disponibilité d'un exemplaire se **calcule**, elle ne se stocke pas (partie 4.2).
4. Toutes les règles de prêt sont vérifiées **côté serveur**. L'interface ne fait que les afficher.
5. Toute opération qui modifie des données écrit dans `biblio_journal`, dans la même transaction.
6. Ne modifiez pas les autres modules au-delà des points d'ajout de la partie 9.1.
7. Libellés, messages d'erreur et commentaires en français.
8. Ne lancez aucune migration ni commande sur la production. Ne committez aucune donnée réelle ni aucun secret.

## 1. Ce que fait le module

La bibliothèque du CPK prête des ouvrages professionnels à trois publics : experts-comptables, stagiaires et impétrants. Le module gère toute la vie d'un livre :

```
Acquisition -> Enregistrement -> Catalogage -> Étiquetage -> Mise en rayon
   -> Consultation / Prêt -> Retour -> (Réparation) -> Récolement -> Retrait
```

### 1.1 Vocabulaire

| Terme | Sens |
|---|---|
| Ouvrage | La description d'un livre : titre, auteurs, ISBN |
| Exemplaire | L'objet physique rangé sur l'étagère, avec son propre QR code |
| Lecteur | La personne qui emprunte |
| Cote | Le code imprimé au dos, qui donne la place sur l'étagère |
| Récolement | L'inventaire physique : comparer les rayons et la base |
| Dérogation | L'autorisation motivée de passer outre une règle |

### 1.2 Acteurs

| Acteur | Accès | Rôle |
|---|---|---|
| Lecteur | Pages publiques, sans compte | Chercher un livre, voir sa disponibilité, signaler sa visite |
| Gestionnaire | Compte ONEC Smart | Catalogue, prêts, retours, visites, étiquettes, récolement |
| Responsable | Compte ONEC Smart, lecture seule | Registres, rapports, exports |
| Administrateur | Compte ONEC Smart | Droits et réglages |

## 2. Catalogue

### 2.1 Cataloguer un livre

1. Le gestionnaire saisit ou scanne l'ISBN.
2. Le serveur normalise l'ISBN : tirets retirés, clé de contrôle vérifiée, ISBN-10 converti en ISBN-13.
3. Si l'ouvrage existe déjà dans l'organisation, l'écran propose **« Ajouter un exemplaire »** au lieu de créer un doublon.
4. Sinon, le serveur cherche la notice en ligne (partie 9.5) et préremplit la fiche. Rien n'est enregistré sans validation.
5. Sans ISBN ou sans résultat, la saisie est manuelle. Un avertissement s'affiche si un titre très proche existe déjà (`rapidfuzz` est déjà installé).
6. Le gestionnaire indique le nombre d'exemplaires et leur emplacement. Les codes d'inventaire sont attribués automatiquement.
7. L'étiquette est proposée à l'impression.

### 2.2 Domaines et cotes

Domaines créés au premier usage, modifiables dans les réglages :

| Code | Domaine | Repère Dewey |
|---|---|---|
| CPT | Comptabilité générale et normes (SYSCOHADA, IFRS) | 657 |
| ANA | Comptabilité analytique et contrôle de gestion | 657.4 ; 658.15 |
| AUD | Audit et commissariat aux comptes | 657.45 |
| FIS | Fiscalité et finances publiques | 336 |
| DRT | Droit des affaires, OHADA, textes de l'Ordre | 340 et suivants |
| GES | Gestion, finance et management | 658 |
| REV | Revues, mémoires, actes de congrès | Selon le sujet |

Cote proposée, modifiable : `DOMAINE` + trois premières lettres du premier auteur, sans accent, + année. Exemple : `AUD MBA 2021`.

### 2.3 Import Excel

Colonnes du modèle : `titre*`, `auteurs`, `editeur`, `annee`, `edition`, `isbn`, `langue`, `domaine*`, `format`, `nb_exemplaires`, `armoire`, `etagere`, `position`, `etat`, `date_acquisition`, `origine`, `prix`, `devise`, `pret_autorise`. L'astérisque marque une colonne obligatoire.

Deux étapes, jamais une seule :

1. **Aperçu** (`dry-run`) : chaque ligne est classée `NOUVEAU`, `EXEMPLAIRE_AJOUTE`, `DOUBLON` ou `ERREUR`, avec un motif lisible et le numéro de ligne.
2. **Confirmation** : tout ou rien, dans une seule transaction. Les lignes en erreur sont exclues seulement si l'utilisateur le confirme.

Règles : fichier `.xlsx` de 5 Mo et 5 000 lignes au plus ; rapprochement par ISBN-13, sinon par titre, premier auteur et année normalisés ; un même fichier importé deux fois ne crée pas de doublon. Un import peut être annulé tant qu'aucun de ses exemplaires n'a été prêté.

### 2.4 Livres électroniques

Un livre électronique est un ouvrage de format `ELECTRONIQUE`. Le module enregistre l'ordinateur où le lire, le logiciel requis et le nombre de licences. Il **ne stocke pas** le fichier protégé et ne permet pas de prêt. Un lien vers une bibliothèque en ligne peut être ajouté.

### 2.5 Retrait (désherbage)

Une liste d'aide propose les exemplaires jamais empruntés depuis N années (3 par défaut), en mauvais état ou dépassés par une édition plus récente. Le retrait exige un motif : `ABIME`, `OBSOLETE`, `DOUBLE`, `DON`, `PERTE_CONFIRMEE`. L'exemplaire garde tout son historique et n'est jamais supprimé.

## 3. Prêts, retours et réservations

### 3.1 Règles par défaut

La règle s'applique selon le **profil du lecteur** et le **type d'ouvrage**. La règle la plus précise l'emporte : profil + type, puis profil seul, puis règle générale.

| Profil | Prêts simultanés | Durée | Prolongations | Réservations |
|---|---|---|---|---|
| `EXPERT` | 3 | 14 jours | 1 | 2 |
| `STAGIAIRE` | 2 | 14 jours | 1 | 2 |
| `IMPETRANT` | 1 | 7 jours | 0 | 1 |

Types d'ouvrage : `STANDARD`, `REFERENCE` (consultation sur place), `REVUE`.

**Date de retour :** fin de journée, heure de Kinshasa (`Africa/Kinshasa`). Si le jour tombe pendant une fermeture, elle passe au jour d'ouverture suivant.

### 3.2 Prêter

Écran unique, pensé pour le lecteur de codes : lecteur, puis exemplaires à la suite, puis validation.

Le serveur évalue la demande et renvoie des **blocages** et des **avertissements**. Cette évaluation est une fonction pure et testée (`evaluer_pret`), appelée à l'aperçu **et** à la validation.

| Code | Situation | Effet |
|---|---|---|
| `EXEMPLAIRE_DEJA_PRETE` | Prêt en cours sur cet exemplaire | Blocage définitif. Si c'est le même lecteur, proposer la prolongation |
| `EXEMPLAIRE_RETIRE` | Exemplaire retiré | Blocage définitif |
| `EXEMPLAIRE_ELECTRONIQUE` | Livre électronique | Blocage définitif |
| `EXEMPLAIRE_PERDU` | Déclaré perdu mais présent au comptoir | Proposer « Marquer comme retrouvé », puis prêter |
| `LECTEUR_SUSPENDU` | Suspension manuelle active | Blocage, dérogation possible |
| `LECTEUR_EN_RETARD` | Au moins un livre en retard | Blocage, dérogation possible |
| `QUOTA_ATTEINT` | Nombre maximal de prêts atteint | Blocage, dérogation possible |
| `CONSULTATION_SUR_PLACE` | Type `REFERENCE` ou prêt non autorisé | Blocage, dérogation possible |
| `EXEMPLAIRE_EN_REPARATION` | En réparation | Blocage, dérogation possible |
| `RESERVE_AUTRE_LECTEUR` | Mis de côté pour quelqu'un d'autre | Blocage, dérogation possible |
| `FICHE_INCOMPLETE` | Ni e-mail ni téléphone | Avertissement, à compléter |
| `DEJA_EMPRUNTE` | Ce lecteur a déjà lu cet ouvrage | Avertissement simple |

Une dérogation exige la permission `bibliotheque.deroger` et un motif d'au moins 10 caractères. Elle est journalisée.

À la validation, le serveur :

1. verrouille les exemplaires (`SELECT ... FOR UPDATE`, triés par identifiant pour éviter les interblocages) ;
2. réévalue les règles ;
3. crée un prêt par exemplaire et un numéro de bon commun ;
4. note l'état à la sortie, clôt la réservation éventuelle du lecteur et écrit au journal ;
5. répond avec le bon à imprimer.

Un prêt refusé renvoie **409** avec la liste des codes. Une double validation ne crée pas deux prêts.

### 3.3 Rendre

Le gestionnaire scanne le livre. Le lecteur n'a pas à être identifié.

| Situation | Comportement |
|---|---|
| Prêt en cours | Clôture, saisie de l'état au retour, affichage du retard éventuel |
| État moins bon qu'à la sortie | Commentaire obligatoire, choix : disponible, réparation ou litige |
| Aucun prêt en cours | Message « Ce livre n'était pas prêté », contrôle de l'emplacement, `vu_le` mis à jour |
| Exemplaire perdu | Il redevient en service et le dossier de perte est clos |
| Ouvrage réservé | Alerte : mettre le livre de côté pour le lecteur suivant, qui est prévenu |
| Retour déposé un jour de fermeture | Date antérieure possible, jamais avant la sortie ni dans le futur, journalisée |

Après le retour, l'écran affiche l'emplacement où ranger le livre.

### 3.4 Prolonger

La nouvelle échéance part de l'ancienne échéance, pas du jour de la demande. Refus si le quota de prolongations est atteint, si l'ouvrage est réservé, si le prêt est en retard ou si le lecteur est suspendu. Dérogation possible.

### 3.5 Réserver

La réservation porte sur l'**ouvrage**, pas sur un exemplaire. Statuts : `EN_ATTENTE`, `DISPONIBLE`, `HONOREE`, `EXPIREE`, `ANNULEE`. File par ordre d'arrivée. Quand un exemplaire revient, la première réservation passe à `DISPONIBLE`, le lecteur est prévenu et dispose de 3 jours d'ouverture. Passé ce délai, elle expire et le suivant est servi. Une seule réservation active par lecteur et par ouvrage.

### 3.6 Retard, perte et litige

- **Rappels :** 2 jours avant l'échéance, puis 1, 7 et 15 jours après.
- **Pas d'amende.** Le lecteur en retard ne peut plus emprunter. Le blocage se lève seul au retour du livre.
- **Perte :** le gestionnaire ouvre un dossier. Il est réglé par remplacement à l'identique ou par remboursement au prix enregistré. Le paiement se fait à la caisse, dans la Trésorerie ; le module note seulement la référence du reçu.
- **« Je l'ai déjà rendu » :** le prêt passe en litige. Les rappels s'arrêtent, l'exemplaire est à rechercher en rayon, et le litige se clôt par « retrouvé » ou « perdu ».

### 3.7 Consultation sur place

Un scan rapide enregistre l'usage d'un livre lu dans la salle, sans nom obligatoire. Cela évite de croire inutile un ouvrage très consulté mais jamais prêté.

## 4. États

### 4.1 Prêt

`EN_COURS -> RENDU`, `EN_COURS -> LITIGE -> RENDU | PERDU`, `EN_COURS -> PERDU -> RENDU` (livre retrouvé).

« En retard » n'est pas un statut : il se calcule quand `EN_COURS` et `echeance < maintenant`.

### 4.2 Exemplaire

Statut stocké, relatif à l'objet : `EN_SERVICE`, `EN_REPARATION`, `PERDU`, `RETIRE`.

Disponibilité **calculée**, dans cet ordre : `RETIRE` / `PERDU` / `EN_REPARATION` selon le statut ; `PRETE` si un prêt est ouvert ; `RESERVE` si l'exemplaire est mis de côté ; `SUR_PLACE` si le prêt n'est pas autorisé ; sinon `DISPONIBLE`.

État physique : `NEUF`, `BON`, `USAGE`, `ABIME`.

## 5. Lecteurs et visites

### 5.1 Identification

- **Expert ou stagiaire :** recherche dans `experts_comptables` par numéro d'ordre ou par nom. Le profil est `STAGIAIRE` si `statut_professionnel = 'Stagiaire'`, sinon `EXPERT`. Une fiche `biblio_lecteurs` légère est créée au premier usage, avec `expert_id`. Nom et contact se lisent dans la fiche d'origine, ils ne sont pas recopiés.
- Les sociétés (`type_ec = 'SEC'`) n'empruntent pas : c'est une personne physique qui emprunte.
- **Impétrant :** fiche avec nom, e-mail et téléphone. L'e-mail est unique par organisation, sans tenir compte de la casse.
- **Impétrant devenu membre :** action « Rattacher à un expert ». L'historique suit la fiche.

### 5.2 Visites

1. Une affiche à l'entrée porte un QR code vers la page de visite.
2. Le visiteur saisit son numéro d'ordre ou son e-mail et choisit un motif : `LECTURE`, `EMPRUNT`, `RETOUR`, `ORDINATEUR`, `AUTRE`.
3. La page répond toujours « Merci, votre visite est enregistrée », que l'identifiant soit connu ou non. Elle n'affiche **jamais** de nom.
4. Le gestionnaire voit les visites du jour. Celles dont l'identifiant est inconnu sont « à vérifier ».
5. Une même personne n'est comptée qu'une fois par tranche de 2 heures.

Le gestionnaire peut aussi saisir une visite, y compris après une coupure, avec sa date réelle.

## 6. QR codes et étiquettes

- Le QR code contient seulement `{url_publique}/b/{jeton}`. Le `jeton` est aléatoire (10 caractères sans ambiguïté, sans `0`, `O`, `1`, `I`, `l`), unique et définitif. Il ne révèle ni l'identifiant ni le nombre de livres.
- `url_publique` se règle dans le module. **Ne la déduisez pas de `window.location`** : une étiquette imprimée depuis un poste local serait inutilisable.
- Étiquette : QR d'au moins 2 × 2 cm avec sa marge blanche, code d'inventaire, cote et sigle du CPK. Correction d'erreur `M`.
- Planches A4 réglables (colonnes, lignes, marges) avec choix de la première case libre, pour réutiliser une planche entamée.
- Formats de code acceptés par les champs de scan : adresse complète, jeton seul ou code d'inventaire (`BIB-00125`). Une seule fonction, `resoudre_code`, fait la traduction.

**Trois façons de scanner :**

1. **Appareil photo du téléphone :** il ouvre `/b/{jeton}`. Un lecteur voit la fiche publique. Un gestionnaire connecté voit en plus « Prêter », « Rendre » et « Modifier ». C'est le mode de base, sans développement particulier.
2. **Lecteur USB :** il se comporte comme un clavier et termine par Entrée. Les champs de scan gardent le focus et se vident après chaque lecture.
3. **Caméra dans l'application (lot 5) :** `BarcodeDetector` si le navigateur le propose, sinon `jsqr` chargé à la demande. Cette API est absente ou désactivée sur iPhone et Firefox.

## 7. Récolement

1. Le gestionnaire ouvre une campagne sur toute la bibliothèque, une armoire ou un domaine. La liste **attendue** est figée à l'ouverture.
2. Il choisit l'armoire et l'étagère où il se trouve, puis scanne les livres à la suite. Chaque scan est enregistré aussitôt, donc une coupure ne fait rien perdre.
3. Le serveur classe chaque exemplaire :

| Résultat | Condition | Action proposée |
|---|---|---|
| `PRESENT` | Attendu et scanné au bon endroit | Aucune |
| `MAL_RANGE` | Scanné ailleurs que prévu | Déplacer, ou corriger l'emplacement |
| `PRETE_PRESENT` | Prêt ouvert, mais livre en rayon | Enregistrer le retour |
| `RETROUVE` | Déclaré perdu ou retiré, mais présent | Remettre en service |
| `HORS_PERIMETRE` | Présent, mais non attendu ici | Vérifier |
| `EN_PRET` | Attendu, non scanné, prêt ouvert | Aucune |
| `MANQUANT` | Attendu, non scanné, sans prêt | Rechercher, puis déclarer perdu |
| `CODE_INCONNU` | Code illisible ou absent de la base | Réétiqueter ou cataloguer |

4. Aucune correction n'est automatique : le gestionnaire décide ligne par ligne ou par lot.
5. À la clôture, la campagne devient non modifiable et un procès-verbal PDF est produit : totaux, écarts, décisions et signatures. Une seule campagne ouverte par périmètre.

## 8. Modèle de données

Conventions : noms en français, préfixe `biblio_`, `organisation_id INTEGER NOT NULL REFERENCES organisations(id) ON DELETE RESTRICT` indexé sur chaque table, dates en `TIMESTAMPTZ` UTC, `created_at` et `updated_at`. Identifiants `BIGINT`, sauf `experts_comptables.id` et `users.id` qui sont des `UUID`. Statuts en `VARCHAR` avec contrainte `CHECK`.

| Table | Colonnes principales |
|---|---|
| `biblio_reglages` | `organisation_id` unique, `url_publique`, `prochain_numero`, `jours_ouverture` (JSONB), `delai_reservation_jours`, `rappels` (JSONB), `conservation_mois`, `visites_publiques`, `annees_sans_pret` |
| `biblio_domaines` | `code`, `libelle`, `dewey`, `ordre`, `actif` ; unique (`organisation_id`, `code`) |
| `biblio_emplacements` | `armoire`, `etagere`, `position`, `description` ; unique sur les trois |
| `biblio_ouvrages` | `titre`, `sous_titre`, `auteurs` (JSONB, liste ordonnée), `editeur`, `annee`, `edition`, `isbn13`, `langue`, `domaine_id`, `type_ouvrage`, `format`, `mots_cles`, `resume`, `couverture_chemin`, `poste_lecture`, `logiciel`, `nb_licences`, `lien`, `source_notice`, `recherche` |
| `biblio_exemplaires` | `ouvrage_id`, `code_inventaire`, `jeton`, `cote`, `emplacement_id`, `statut`, `etat`, `pret_autorise`, `origine` (`ACHAT`, `DON`, `AUTRE`), `date_acquisition`, `prix`, `devise`, `requisition_id`, `import_id`, `vu_le`, `motif_retrait`, `retire_le` |
| `biblio_lecteurs` | `expert_id` (UUID, nullable), `profil`, `nom`, `email`, `telephone`, `suspendu_jusqu_au`, `motif_suspension`, `anonymise_le` |
| `biblio_regles_pret` | `profil` (nullable), `type_ouvrage` (nullable), `max_prets`, `duree_jours`, `max_prolongations`, `max_reservations` |
| `biblio_prets` | `numero_bon`, `exemplaire_id`, `lecteur_id`, `statut`, `sorti_le`, `echeance`, `rendu_le`, `etat_sortie`, `etat_retour`, `observations`, `nb_prolongations`, `derogation_motif`, `cree_par`, `rendu_par` |
| `biblio_reservations` | `ouvrage_id`, `lecteur_id`, `statut`, `exemplaire_id` (mis de côté), `disponible_le`, `expire_le` |
| `biblio_dossiers_perte` | `pret_id`, `mode_reglement` (`REMPLACEMENT`, `REMBOURSEMENT`), `montant`, `devise`, `reference_recu`, `clos_le` |
| `biblio_visites` | `lecteur_id` (nullable), `identifiant_saisi`, `motif`, `source` (`QR`, `GESTIONNAIRE`), `visite_le`, `a_verifier` |
| `biblio_consultations` | `exemplaire_id`, `lecteur_id` (nullable), `consulte_le` |
| `biblio_fermetures` | `du`, `au`, `motif` |
| `biblio_imports` | `nom_fichier`, `empreinte`, `statut`, `lignes` (JSONB), `cree_par`, `annule_le` |
| `biblio_recolements` | `libelle`, `perimetre` (JSONB), `statut`, `ouvert_le`, `clos_le`, `ouvert_par`, `clos_par` |
| `biblio_recolement_lignes` | `recolement_id`, `exemplaire_id` (nullable), `attendu`, `code_scanne`, `emplacement_scanne_id`, `resultat`, `decision`, `scanne_le` |
| `biblio_notifications` | `pret_id` ou `reservation_id`, `type`, `echeance_visee`, `statut`, `erreur`, `envoye_le` |
| `biblio_journal` | mêmes colonnes que `tableau_audit_logs` |

**Garanties portées par la base, pas seulement par le code :**

```sql
-- Un seul prêt ouvert par exemplaire
CREATE UNIQUE INDEX uq_biblio_pret_ouvert ON biblio_prets (exemplaire_id)
  WHERE statut IN ('EN_COURS', 'LITIGE');
-- Une seule réservation active par lecteur et par ouvrage
CREATE UNIQUE INDEX uq_biblio_resa_active ON biblio_reservations (organisation_id, ouvrage_id, lecteur_id)
  WHERE statut IN ('EN_ATTENTE', 'DISPONIBLE');
CREATE UNIQUE INDEX uq_biblio_isbn ON biblio_ouvrages (organisation_id, isbn13) WHERE isbn13 IS NOT NULL;
CREATE UNIQUE INDEX uq_biblio_code ON biblio_exemplaires (organisation_id, code_inventaire);
CREATE UNIQUE INDEX uq_biblio_jeton ON biblio_exemplaires (jeton);
CREATE UNIQUE INDEX uq_biblio_lecteur_expert ON biblio_lecteurs (organisation_id, expert_id) WHERE expert_id IS NOT NULL;
CREATE UNIQUE INDEX uq_biblio_lecteur_email ON biblio_lecteurs (organisation_id, lower(email))
  WHERE expert_id IS NULL AND email IS NOT NULL;
-- Un rappel d'un type donné ne part qu'une fois par échéance
CREATE UNIQUE INDEX uq_biblio_rappel ON biblio_notifications (pret_id, type, echeance_visee) WHERE pret_id IS NOT NULL;
-- Cohérence des dates
ALTER TABLE biblio_prets ADD CONSTRAINT ck_biblio_pret_dates CHECK (rendu_le IS NULL OR rendu_le >= sorti_le);
```

`recherche` contient titre, auteurs, éditeur et mots-clés, en minuscules et sans accents. La recherche se fait dessus avec `ILIKE`. Une extension PostgreSQL n'est pas nécessaire pour quelques milliers de livres.

## 9. Intégration dans le code

### 9.1 Points d'ajout

| Fichier | À faire |
|---|---|
| `backend/app/modules/bibliotheque/` | `models.py`, `schemas.py`, `permissions.py`, `router.py`, `router_public.py`, `audit.py`, et `services/` : `catalogue`, `imports`, `lecteurs`, `prets`, `reservations`, `visites`, `recolement`, `etiquettes`, `notices`, `rapports`, `rappels` |
| `backend/app/core/permissions.py` | `"bibliotheque": "menu_bibliotheque"` dans `MODULE_PERMISSION_MAP` |
| `backend/app/services/modules_accueil.py` | `"bibliotheque"` à la fin de `MODULES_ORDRE_DEFAUT` |
| `backend/app/api/v1/router.py` | routeur de gestion avec `Depends(require_module("bibliotheque"))` ; routeur public **sans** cette dépendance |
| `backend/app/db/session.py` | **chaque** nouveau modèle dans `_tenant_loader_options` |
| `backend/alembic/env.py` | import des nouveaux modèles |
| `backend/app/services/document_sequences.py` | ajouter `"BIB"` au groupe `{"TRF", "ATT"}` |
| `backend/app/utils/scheduler.py` et son appel de démarrage | tâches de la partie 9.6 |
| `frontend/src/contexts/AppContext.tsx` | `AppId` `'BIBLIOTHEQUE'`, `APP_DEFINITIONS`, `MODULES_ORDRE_DEFAUT`, `PAGES_ENTREE`, `ROUTE_TO_APP` |
| `frontend/src/components/Layout.tsx` | `BIBLIOTHEQUE_NAV`, `NAV_BY_APP`, `MODULE_KEY` |
| `frontend/src/components/AppSwitcher.tsx` | icône `Library` de `lucide-react` |
| `frontend/src/App.tsx` | routes `ModuleRoute` et routes publiques |
| `frontend/src/data/permissionTree.ts` | module `bibliotheque` |
| `frontend/src/api/superAdmin.ts`, `pages/SuperAdmin/ProvinceSettingsEditor.tsx` | type, valeur par défaut et interrupteur |
| `frontend/src/api/bibliotheque.ts` | appels par `apiRequest` |

### 9.2 Pièges relevés dans le code

1. **Cloisonnement.** Une table absente de `_tenant_loader_options` laisse voir les données des autres organisations. Filtrez aussi explicitement par `organisation_id`, et couvrez ce point par un test.
2. **`experts_comptables` n'a pas de `organisation_id`** : c'est un référentiel commun. N'ajoutez pas de filtre inexistant, et ne modifiez jamais une fiche expert depuis ce module.
3. **Activation.** Si le module manque dans `modules_config`, le serveur l'autorise mais l'interface le masque. La migration doit ajouter `{"bibliotheque": {"enabled": false}}` aux organisations déjà configurées, sur le modèle de `ACTIVER_MODULE` dans `20260915_tableau_module.py`. L'activation se fait ensuite dans l'écran Super Admin.
4. **Numérotation.** Sans l'ajout de `"BIB"` au groupe cité, `generate_document_number` produit `BIB-CENTRAL-2027-00001` au lieu de `BIB-2027-00001`.
5. **Migrations.** Identifiant de moins de 32 caractères. Au commit de référence, la tête unique est `20261227_cloture_reliquat` : revérifiez avec `alembic heads` avant de créer la vôtre. En local, passez par `make migrate`, pas par le conteneur `backend`.
6. **Caméra bloquée.** `frontend/nginx.conf` envoie `Permissions-Policy: camera=()`. Pour le lot 5, passez à `camera=(self)`, et signalez que la même règle est à vérifier dans CloudFront en production.
7. **Routes publiques.** Placez-les avant `<Route path="/">`, comme `/login`. Dans `ROUTE_TO_APP`, `/bibliotheque` désigne le module ; les pages publiques utilisent donc `/b/` et `/biblio/`.
8. **Organisation sans utilisateur.** Une requête publique n'a pas de contexte d'organisation. Déduisez-la du `jeton` ou du `slug`, vérifiez que le module est activé, appelez `set_current_tenant_id`, puis remettez la valeur précédente dans un `finally`.
9. **Couvertures.** `public-uploads` n'accepte que les images de marque. Servez les couvertures par une route publique du module, à partir de l'identifiant, sans jamais accepter de chemin fourni par le client.

### 9.3 Permissions

| Code | Libellé | Sensible |
|---|---|---|
| `menu_bibliotheque` | Accès au module | |
| `bibliotheque.view` | Consulter le catalogue, les registres et les rapports | |
| `bibliotheque.catalogue` | Créer et modifier ouvrages, exemplaires et étiquettes | |
| `bibliotheque.import` | Importer un fichier Excel | Oui |
| `bibliotheque.prets` | Prêter, rendre, prolonger, réserver | |
| `bibliotheque.deroger` | Passer outre une règle, avec motif | Oui |
| `bibliotheque.lecteurs` | Gérer les lecteurs et les visites | |
| `bibliotheque.recolement` | Mener un récolement | |
| `bibliotheque.retirer` | Retirer un exemplaire | Oui |
| `bibliotheque.export` | Exporter en PDF et en Excel | |
| `bibliotheque.settings` | Régler le module | Oui |
| `bibliotheque.view_audit_logs` | Consulter le journal | |

La migration crée ces codes sans les attribuer. L'administrateur les coche dans Paramètres → Permissions.

### 9.4 Dépendances

Aucune côté serveur. Côté interface, `jsqr` seulement au lot 5, chargé à la demande. `qrcode`, `jspdf`, `xlsx`, `openpyxl`, `reportlab`, `Pillow`, `httpx` et `rapidfuzz` sont déjà présents.

### 9.5 Notices en ligne

1. BnF, service SRU : `https://catalogue.bnf.fr/api/SRU?version=1.2&operation=searchRetrieve&query=bib.isbn adj "{isbn}"`, format Dublin Core.
2. Sinon Open Library : `https://openlibrary.org/isbn/{isbn}.json`. Couverture : `https://covers.openlibrary.org/b/isbn/{isbn}-M.jpg?default=false`.

**Avant d'écrire l'analyseur, appelez réellement les deux services** avec quelques ISBN et enregistrez les réponses comme données de test : la BnF a changé d'outil de catalogage en juin 2026. Délai maximal de 5 secondes, résultat mis en cache dans Redis, identification de l'application dans `User-Agent`. L'accès aux couvertures par ISBN est limité à 100 requêtes par adresse IP toutes les 5 minutes : pas d'appel en masse. Une panne de ces services ne doit jamais empêcher la saisie. Les hôtes autorisés sont fixés dans le code, et le XML est analysé sans entités externes.

Couvertures : JPEG, PNG ou WebP, type vérifié sur le contenu, réencodées avec Pillow en 400 px de large et 100 Ko au plus.

### 9.6 Tâches planifiées

| Tâche | Fréquence | Rôle |
|---|---|---|
| `biblio_rappels` | Chaque jour à 8 h, Kinshasa | Rappels d'échéance et de retard |
| `biblio_reservations` | Chaque jour à 7 h 30 | Expirer les réservations, servir le suivant |
| `biblio_conservation` | Le 1er du mois | Anonymiser (partie 11) |

Suivez les tâches existantes de `scheduler.py` (`max_instances=1`, `coalesce=True`, marge de retard). Plusieurs processus peuvent les exécuter en même temps : insérez d'abord la ligne `biblio_notifications` avec `ON CONFLICT DO NOTHING`, et n'envoyez que si l'insertion a réussi. Un échec d'envoi est noté et retenté le lendemain. Envoi par une nouvelle fonction de `mailer.py`, exécutée avec `send_in_thread`.

## 10. API et écrans

### 10.1 API de gestion, préfixe `/api/v1/bibliotheque`

| Méthode et chemin | Permission |
|---|---|
| `GET /stats` | `view` |
| `GET /ouvrages`, `GET /ouvrages/{id}` | `view` |
| `POST /ouvrages`, `PATCH /ouvrages/{id}`, `POST /ouvrages/{id}/couverture` | `catalogue` |
| `POST /ouvrages/{id}/exemplaires`, `PATCH /exemplaires/{id}` | `catalogue` |
| `POST /exemplaires/{id}/retrait` | `retirer` |
| `GET /notices/{isbn}` | `catalogue` |
| `POST /etiquettes` (PDF) | `catalogue` |
| `GET /imports/modele`, `POST /imports/apercu`, `POST /imports/{id}/confirmer`, `POST /imports/{id}/annuler` | `import` |
| `GET /scan/{code}` | `view` |
| `GET /lecteurs`, `GET /lecteurs/{id}` | `view` |
| `POST /lecteurs`, `PATCH /lecteurs/{id}`, `POST /lecteurs/{id}/rattacher`, `POST /lecteurs/{id}/suspension` | `lecteurs` |
| `GET /prets`, `GET /prets/{id}` | `view` |
| `POST /prets/evaluer`, `POST /prets`, `POST /retours`, `POST /prets/{id}/prolonger`, `POST /prets/{id}/litige`, `POST /prets/{id}/perte` | `prets` |
| `GET /bons/{numero}` (PDF) | `prets` |
| `GET /reservations`, `POST /reservations`, `POST /reservations/{id}/annuler` | `prets` |
| `GET /visites`, `POST /visites`, `PATCH /visites/{id}` ; `POST /consultations` | `lecteurs` |
| `GET /recolements`, `POST /recolements`, `POST /recolements/{id}/scans`, `POST /recolements/{id}/decisions`, `POST /recolements/{id}/cloture` | `recolement` |
| `GET /rapports/{type}?format=pdf\|xlsx` | `export` |
| `GET /reglages` | `view` |
| `PUT /reglages`, règles, domaines, emplacements et fermetures | `settings` |
| `GET /journal` | `view_audit_logs` |

Listes : `limit` (50 par défaut, 200 au plus) et `offset`, réponse `{items, total}`. Codes : 404 introuvable ou autre organisation, 409 règle métier, 422 saisie invalide. Corps d'une erreur métier : `{"detail": {"code": "...", "message": "...", "blocages": [...]}}`.

### 10.2 API publique, préfixe `/api/v1/public/bibliotheque`

| Méthode et chemin | Limite par IP |
|---|---|
| `GET /b/{jeton}` | 60 par minute |
| `GET /{slug}/ouvrages?q=` | 30 par minute |
| `GET /{slug}/ouvrages/{id}` | 60 par minute |
| `GET /{slug}/couvertures/{ouvrage_id}` | 120 par minute |
| `POST /{slug}/visites` | 10 par minute |

Utilisez `limiter` de `app/core/limiter.py`. La salle partage sans doute une seule adresse IP : gardez ces limites réglables.

Schéma de réponse publique **distinct**, limité à : titre, auteurs, éditeur, année, domaine, résumé, couverture, cote, emplacement, disponibilité. Jamais de lecteur, d'échéance, de prix, d'observation ni de code interne.

### 10.3 Écrans

| Route | Contenu |
|---|---|
| `/bibliotheque` | Livres sortis, retards, réservations à servir, visites du jour, accès rapide « Prêter / Rendre » |
| `/bibliotheque/comptoir` | Écran de travail : un champ de scan toujours actif, onglets Prêter et Rendre |
| `/bibliotheque/catalogue`, `/catalogue/:id` | Recherche, filtres, fiche, exemplaires, historique |
| `/bibliotheque/lecteurs`, `/lecteurs/:id` | Prêts en cours, historique, suspension |
| `/bibliotheque/prets` | Registre, filtre « en retard » |
| `/bibliotheque/reservations`, `/visites`, `/recolement` | Files et campagnes |
| `/bibliotheque/imports`, `/etiquettes`, `/rapports` | Outils |
| `/bibliotheque/reglages`, `/journal` | Administration |
| `/b/:jeton` | Fiche publique d'un livre scanné |
| `/biblio/:slug` | Catalogue public |
| `/biblio/:slug/visite` | Enregistrement d'une visite |

**Exigences d'usage :**

- Prêter un livre à un lecteur connu : deux scans et une validation, sans souris.
- Succès et erreur se distinguent par la couleur, une icône **et** un son, avec les sons déjà utilisés par l'application.
- Le code tapé à la main marche partout où le scan marche.
- Pages publiques et comptoir utilisables sur un écran de 360 px, et rapides sur une connexion lente : une page par fichier chargé à la demande, comme les autres modules.
- Chaque liste prévoit ses états : chargement, vide, erreur.
- Découpez en composants. Ne reproduisez pas une page unique de plusieurs milliers de lignes.

### 10.4 Documents et rapports

- **Bon de sortie-retour :** numéro, lecteur, livres, états, échéance, règles principales, deux signatures. En-tête et logo de l'organisation (`PrintSettings`).
- **Rapports PDF et Excel :** inventaire, registre des prêts, retards, visites, activité.
- **Indicateurs :** prêts et visites par mois ; lecteurs actifs (au moins un prêt sur la période) ; taux de rotation (prêts ÷ exemplaires empruntables) ; part du fonds sortie au moins une fois ; part des retours en retard ; les 20 ouvrages les plus demandés ; ouvrages jamais utilisés.
- Excel : neutralisez les cellules commençant par `=`, `+`, `-` ou `@`.

## 11. Données personnelles et sécurité

- Un historique de lecture est une donnée personnelle, régie en RDC par le Code du numérique (ordonnance-loi n° 23/010 du 13 mars 2023). N'enregistrez que l'identité, le contact, les prêts et les visites.
- **Conservation :** 12 mois après le retour ou la visite, réglable. Ensuite, le lien vers le lecteur est remplacé par une fiche anonyme de même profil, et `identifiant_saisi` est effacé. Les statistiques restent justes. Ne touchez pas aux prêts ouverts, litiges et dossiers de perte non clos.
- Le journal ne recopie ni e-mail, ni téléphone, ni texte libre. Reprenez le principe de `CLES_SENSIBLES`.
- Mention sur la page de visite : usage des données, durée de conservation, contact pour rectification.
- Chaque route vérifie sa permission. Masquer un bouton ne suffit pas.

## 12. Lots de développement

Chaque lot crée les tables dont il a besoin, dans sa propre migration. Il se termine par : tests verts, `npm run build` sans erreur, migration testée dans les deux sens, court compte rendu. **N'enchaînez pas sur le lot suivant sans accord.**

### Lot 1 : socle et catalogue
Première migration (toutes les permissions, activation, tables du lot), modèles, points d'ajout, réglages, domaines, emplacements, ouvrages, exemplaires, recherche, retrait, page publique `/b/:jeton` et catalogue public.
- [ ] Le module apparaît seulement s'il est activé et si l'utilisateur en a le droit.
- [ ] Une organisation ne voit rien des données d'une autre, en liste comme par identifiant.
- [ ] Trois exemplaires d'un même ouvrage reçoivent trois codes et trois jetons différents, même créés en parallèle.
- [ ] Un ISBN invalide est refusé, et un ISBN-10 est converti.
- [ ] La réponse publique ne contient que les champs autorisés (test sur la liste exacte des clés).

### Lot 2 : import et étiquettes
Modèle Excel, aperçu, confirmation, annulation, planches QR.
- [ ] L'aperçu n'écrit ni ouvrage ni exemplaire.
- [ ] Le même fichier importé deux fois ne crée aucun doublon.
- [ ] Une erreur en cours de confirmation n'enregistre rien.
- [ ] Une étiquette imprimée est lue par un iPhone et un Android.

### Lot 3 : lecteurs, prêts et retours
Lecteurs, règles, `evaluer_pret`, comptoir, bon PDF, prolongation, litige, perte, visites.
- [ ] Chaque code de la partie 3.2 a son test.
- [ ] Deux prêts simultanés du même exemplaire : un seul réussit, l'autre reçoit 409.
- [ ] Une échéance tombant pendant une fermeture est repoussée.
- [ ] Une dérogation sans permission ou sans motif est refusée.
- [ ] Le retour d'un livre non prêté ne provoque pas d'erreur.
- [ ] La page de visite répond de la même façon à un identifiant connu ou inconnu.

### Lot 4 : rapports, réservations et rappels
Rapports, tableau de bord, réservations, tâches planifiées, conservation.
- [ ] Deux exécutions simultanées des rappels n'envoient qu'un message.
- [ ] Une réservation expirée sert le lecteur suivant.
- [ ] Une prolongation est refusée si l'ouvrage est réservé.
- [ ] L'anonymisation garde les totaux et épargne les dossiers ouverts.

### Lot 5 : récolement et confort
Récolement, procès-verbal, notices en ligne, caméra intégrée, aide au retrait.
- [ ] Les huit résultats de la partie 7 sont testés.
- [ ] Une campagne close ne peut plus être modifiée.
- [ ] Le catalogage reste possible quand les deux services en ligne sont en panne.

**Commandes de vérification :**

```bash
make migrate && make migrate-status
docker compose --profile test run --rm backend-tests pytest tests/test_bibliotheque_*.py -q
docker compose --profile test run --rm backend-tests pytest tests/test_modules_accueil.py tests/test_tableau_module.py -q
cd frontend && npm run build
```

## 13. Hors périmètre

Application mobile, amendes automatiques, prêt entre bibliothèques, format MARC, stockage de livres électroniques protégés, compte personnel pour les lecteurs, paiement en ligne.

## 14. Valeurs par défaut choisies

Ces valeurs sont réglables. Elles n'empêchent pas de commencer : 14 jours pour experts et stagiaires, 7 pour impétrants ; 3, 2 et 1 livres ; aucune amende ; conservation 12 mois ; réservation gardée 3 jours ; situation au Tableau **non** vérifiée au moment du prêt.

## 15. Sources

- Koha, logiciel libre de gestion de bibliothèque : règles de prêt, contrôles à la sortie et au retour, réservations, litiges, inventaire, avis de retard. https://koha-community.org/manual/ et https://wiki.koha-community.org/wiki/Inventory
- Circuit du document : Moselle (https://moselia.moselle.fr) et Médiathèque des Deux-Sèvres (https://mediatheque-pro.deux-sevres.fr)
- ISO 2789 et ISO 11620 : statistiques et indicateurs de bibliothèque
- BnF, service SRU : https://www.bnf.fr/fr/service-sru-catalogue-general-de-la-bnf
- Open Library : https://openlibrary.org/developers/api et https://openlibrary.org/dev/docs/api/covers
- Barcode Detection API : https://developer.mozilla.org/docs/Web/API/Barcode_Detection_API et https://caniuse.com/mdn-api_barcodedetector
- Cotes en comptabilité et gestion : Bibliothèque de l'Université de Genève
