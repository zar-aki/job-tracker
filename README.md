# Job Tracker Bot

Suit une **liste d'entreprises** (URL de leur page carrières) et t'envoie sur
Telegram les nouvelles offres correspondant à ton profil. Pour chaque page, le
bot **identifie automatiquement l'API de l'ATS** qui la propulse (Greenhouse,
Lever, Workday…) et l'interroge directement : rapide, gratuit, fiable. L'IA
(`claude -p`) ne sert qu'aux pages dont aucune API n'est reconnue et à la recherche
de nouvelles entreprises, dans la limite de deux budgets par nuit.

## Architecture

Le projet est découpé en quatre modules métier, un socle commun et un
orchestrateur. Les modules ne s'importent pas entre eux : ils échangent des
objets du socle (`Job`, entreprise suivie, config) et seul `pipeline/` les enchaîne.

```
core/          socle : modèle Job, config.yaml, liste d'entreprises, offres déjà vues, appel claude -p
discovery/  1. trouver de nouvelles entreprises → suggestions {name, careers_url}
               (catalogue gratuit, recherche web par IA)
collect/    2. récupérer les offres d'une page carrières → liste de Job
               ats/ (détection d'API + connecteurs), tracker, repli navigateur (learn/), repli IA
               jobsites/ (LinkedIn et Indeed : alertes e-mail, connecteur Indeed)
match/      3. garder les offres adaptées au profil → Job retenus, avec score
telegram_bot/ 4. commandes (/add, /list, /discover…) et récapitulatif quotidien
pipeline/      orchestration : service (opérations unitaires), daily (run cron, --listen),
               widen (élargissement automatique)
benchmark/     banc d'essai ; tests/ : tests unitaires sans réseau
```

Dépendances autorisées : `core` ← tous ; `discovery`, `collect`, `match` ←
`pipeline` ; `telegram_bot` → `pipeline` (jamais directement `collect`). Seule exception :
`discovery` emprunte à `collect/ats/` la comparaison des noms et le contrôle des adresses.

## Installation

Il faut Linux, Python 3.10 ou plus récent et cron. `claude` (pour l'IA) et `node` (pour le
navigateur) sont facultatifs.

```bash
./setup.sh
```

Le script installe les dépendances (dans `.venv` si le système refuse `pip`), crée `.env` et programme
la nuit à 1h00. Remplis ensuite `.env`, puis copie `config.yaml` en `config.local.yaml` et modifie la
copie. Relance `./setup.sh` après une mise à jour ou si tu déplaces le dossier : il garde ton horaire et
ne crée jamais deux tâches.

## Fonctionnement

Chaque nuit (cron, 1h00 : voir `setup.sh`), dans cet ordre :

1. **Commandes Telegram** reçues depuis la dernière nuit (`/add`, `/remove`…).
2. **Entreprises gratuites** : toutes lues, en parallèle, par leur API déjà identifiée. Sans API
   connue, le bot la cherche sans IA (voir « Détection de l'API »).
3. **LinkedIn et Indeed**, si activés : alertes e-mail et connecteur Indeed.
4. **Entreprises payantes** (sans API) : l'IA cherche leur API, sinon lit leur page.
5. **Nouvelles entreprises** : le bot élargit la liste tout seul.
6. **Tri** des offres, sans IA : mots-clés, exclusions, lieu (`match/matcher.py`).
7. **Doublons** écartés, puis envoi de **toutes** les nouvelles offres sur Telegram, sans limite de
   nombre et en plusieurs messages s'il le faut : tes entreprises, puis LinkedIn / Indeed, puis
   celles du bot. Le message indique aussi les entreprises ajoutées ou retirées, les sources en
   échec et la dépense de chaque budget.

**En cas de problème.** L'accès à Telegram est vérifié avant de commencer : rien n'est lu ni dépensé si
le message ne peut pas partir. Une seule nuit à la fois : un second lancement s'arrête aussitôt. Une
entreprise qui échoue n'arrête pas les autres. Si la nuit entière s'interrompt, tu reçois
« ⚠️ Job Alert interrompu » avec la raison.

**Sauvegarde.** Après chaque nuit, les offres déjà envoyées et les listes d'entreprises sont copiées dans
`data/sauvegardes/` (7 jours gardés). Si un fichier disparaît ou s'abîme, il est remis en place au
lancement suivant et le message le signale : rien n'est renvoyé. Pour te protéger aussi d'une panne de
disque, indique un dossier existant sur un autre support avec `pipeline.backup_dir`. Pour repartir de
zéro volontairement, supprime le dossier `data/` en entier.

Seules les étapes 4 et 5 et le connecteur Indeed utilisent l'IA. Ordre détaillé des tentatives pour
une entreprise : [`docs/strategie_recuperation.html`](docs/strategie_recuperation.html).

### Entreprises gratuites

Toutes lues chaque nuit, sans limite de nombre : celles de ta liste et celles que le bot ajoute
lui-même, à commencer par un catalogue de 268 entreprises déjà lues sans IA par le banc d'essai.
Il les garde même sans offre pour toi ce soir : les surveiller ne coûte rien, et une offre peut
paraître demain. Une entreprise du catalogue qui n'a pas répondu est réessayée la nuit suivante, sauf
si son site refuse les robots. Si ses offres ne s'affichent que dans un navigateur (Renault,
Spotify…), le bot apprend une fois où les lire, gratuitement ; en cas d'échec, il réessaie une semaine
plus tard.

**Très longues listes** (Safran : 4 393 offres). Le bot lit les 200 à 800 offres les plus récentes,
puis cherche chacun de tes mots-clés sur le site. Exception : CGI, dont seules les 50 dernières
offres sont accessibles aux robots.

### Entreprises payantes

Faire lire une page par l'IA se paie à chaque lecture, alors que trouver son API ne se paie qu'une
fois. Le bot cherche donc d'abord à les rendre gratuites :

- **Recherche de l'API** par l'IA (0,15 $ au plus). Rien trouvé : `collect.ai_locate_retries` nouvel
  essai (1), `collect.ai_locate_retry_days` jours plus tard (30), puis abandon. La recherche sans IA
  continue chaque nuit.
- **Lecture de la page** par l'IA en attendant (0,25 $ au plus), d'autant plus souvent que
  l'entreprise donne de nouvelles offres (`--only <nom>` force la lecture) :

  | Dernière nouvelle offre (ou ajout) | Lecture par l'IA |
  |---|---|
  | moins d'une semaine | chaque nuit |
  | 1 à 2 semaines | tous les 3 jours |
  | plus de 2 semaines | une fois par semaine |

### Nouvelles entreprises (`pipeline/widen.py`)

- **D'où elles viennent** : le catalogue, les employeurs vus dans les offres LinkedIn / Indeed (si ces
  sites sont activés), et une recherche web par l'IA, qui demande autant de noms que le budget permet
  d'en identifier (11 avec 2 $, 4 avec 1 $, aucun sous 0,45 $).
- **Lisible gratuitement** : ajoutée, sans condition.
- **Sinon**, l'IA cherche son API, puis à défaut lit sa page une première fois : l'entreprise n'est
  ajoutée que si elle a une offre pour toi, 5 par nuit au plus (`discovery.max_added_per_run`).
- **Retrait** : une entreprise payante ajoutée par le bot et sans aucune offre depuis 30 jours
  (`discovery.trial_days`) est retirée, et réessayée après 90 jours. Tant qu'elle donne des offres,
  elle reste, même si aucun accès gratuit n'est jamais trouvé.
- **Tes entreprises** ne sont jamais retirées. `/remove` écarte définitivement une entreprise du bot ;
  `/add` avec son adresse la garde définitivement.
- **Tri plus strict** pour les entreprises du bot : en plus du tri habituel (une de tes villes, ou
  télétravail), le titre doit correspondre et le lieu citer une de tes villes ou un de tes pays.

`discovery.auto: false` désactive tout l'élargissement.

### Budgets

Chaque nuit dispose de deux budgets IA séparés : ce qui reste de l'un ne passe pas à l'autre.

| Réglage | Par nuit | Paie, dans cet ordre |
|---|---|---|
| `pipeline.budget_collect_usd` | 2 $ | entreprises **suivies** : connecteur Indeed (environ un centime), recherche de leur API, lecture de leur page |
| `pipeline.budget_discovery_usd` | 2 $ | **nouvelles** entreprises : pages déjà en attente (moitié du budget au plus), recherche de leur API, première lecture, recherche web |

- 0 = aucune dépense, `null` = pas de limite. `--no-ai` : une nuit sans aucune IA.
- La **notation** des offres est gratuite, sauf pour les pages lues par l'IA, qui les note dans le
  même appel.
- Un appel interrompu (délai dépassé) est compté à son prix maximum, pour ne pas dépasser le budget.
- L'IA n'a accès qu'à la recherche web et à la lecture de pages (et au connecteur Indeed s'il est
  activé), jamais aux fichiers ni aux commandes de la machine.
- Ancien réglage `max_budget_usd_run` : encore accepté, et réparti à parts égales. Remplace-le par les
  deux ci-dessus dans ton `config.local.yaml`.

**Reprise.** Budget atteint : le travail restant est noté et reprend la nuit suivante avec un budget
neuf, le plus ancien d'abord, sans repayer ce qui est fait. Il en va de même si le bot est interrompu.
Si Telegram est en panne, les offres non envoyées repartent la nuit suivante. Vérifié sur 100 nuits
simulées (`tests/test_resume.py`).

### Doublons (`core/seen_jobs.py`)

Toutes les offres envoyées sont notées dans `data/jobs_seen.csv`. Une offre n'est pas renvoyée si son
lien y est déjà. Si le lien est nouveau mais que titre, entreprise et lieu sont identiques :

| L'offre déjà envoyée… | Conclusion | Le bot |
|---|---|---|
| vient de disparaître du site de l'entreprise | son lien a changé | ne renvoie pas |
| en a disparu depuis moins de 7 jours (`pipeline.repost_days`) | la même, remise en ligne | ne renvoie pas |
| en a disparu depuis 7 jours ou plus | nouveau poste | envoie |
| y est toujours, avec l'ancien lien | deux postes distincts | envoie |

Une nuit où le site est en panne ne compte pas comme une disparition. Quand le bot ne voit pas la
liste complète des offres (LinkedIn, Indeed, page lue par l'IA, liste très longue), il ne peut
pas savoir si l'une a été retirée : l'offre identique n'est alors renvoyée qu'après 60 jours sans avoir
été vue. Dans le catalogue, 232 entreprises sur 247 donnent leur liste complète.

### Second tri (`match/screen.py`, facultatif)

Le premier tri porte sur le titre (`profile.exclude_keywords` exclut, `profile.keywords` exige)
et le lieu. Les offres retenues et jamais envoyées sont ensuite relues en entier :

1. **exclusion** : `match.exclude_phrases` écarte celles dont la description cite une condition
   rédhibitoire (nationalité, habilitation) ; `match.domain_keywords`, facultatif, exige un terme ;
2. **compatibilité** : `match.ai_review` fait noter l'offre par l'IA par rapport au profil, sans
   aucun outil, et affiche la raison sous l'offre.

Budget épuisé ou IA indisponible : les offres restantes sont gardées dans
`data/pending_reviews.json` et notées en premier au passage suivant. Une description illisible
est envoyée avec la mention « non évaluée ». Une offre n'est notée qu'une fois.

### Ressources

Les réglages par défaut visent une **petite machine** (1 Go de mémoire).

| Ressource | Limite |
|---|---|
| Crédits IA | deux budgets par nuit (ci-dessus) ; chaque appel a aussi son propre plafond ; un appel à la fois, 4 minutes au plus (`ai.timeout_seconds`) |
| Processeur, mémoire | 2 sites d'entreprises consultés à la fois (`pipeline.max_workers`), jusqu'à ce que toutes soient lues ; navigateur et IA l'un après l'autre, jamais en parallèle ; mémoire rendue au système avant de les lancer (`core/memory.py`) |
| Réseau | une seule requête à la fois par site, avec une pause de 0,3 s (2 s pour Workday) ; abandon après 40 s ; un essai de plus en cas d'erreur (`collect.network`) |
| Volume lu | nombre de pages et d'offres plafonné par source (`collect.max_jobs`) ; 60 fiches ouvertes au plus par sitemap |
| Disque | quelques fichiers dans `data/`, et leur copie des 7 derniers jours ; `logs/job_alert.log` n'est pas purgé automatiquement |

Le bot attend surtout la réponse des sites : moins d'une minute de calcul par nuit, pour 3 700 requêtes
et 700 Mo de pages (moins une fois compressées) sur le catalogue entier (247 entreprises), sans IA.

`pipeline.max_workers` arbitre entre mémoire et durée. Toutes les entreprises sont lues dans tous les cas :

| Sites à la fois | Mémoire au plus fort (catalogue entier) | Durée d'une nuit |
|---|---|---|
| 2 (défaut) | 400 Mo | 20 à 25 minutes (35 la première nuit) |
| 8 (2 Go de mémoire ou plus) | 410 à 560 Mo | 7 à 14 minutes (20 la première nuit) |

Le navigateur (facultatif, voir « Apprentissage par navigateur ») demande environ 450 Mo de plus pendant
30 à 120 secondes, une fois par page à apprendre. Si la machine a moins de 1 Go :
`collect.learning_enabled: false`.

## Ajouter des entreprises

**Via Telegram** (le plus simple) — seul `TELEGRAM_CHAT_ID` est autorisé :

| Commande | Effet |
|---|---|
| `/add <url> [nom]` | ajoute la page, détecte l'API, renvoie un aperçu immédiat (l'adresse peut aussi être directement celle de l'ATS : `https://x.wd5.myworkdayjobs.com/Site`, `boards.greenhouse.io/x`… — utile quand la page carrières n'est pas reconnue) |
| `/remove <n°\|nom\|url>` | retire une entreprise, qui ne sera plus reproposée |
| `/list` | liste numérotée avec état (✅ ok, ⚠️ erreur, ❓ non supportée) ; 🌱 : ajoutée par le bot, affichée seulement si elle a une offre pour toi |
| `/check <n°\|nom>` | offres pertinentes de cette entreprise maintenant ; aussi `/check linkedin`, `/check indeed` |
| `/discover` | propose de nouvelles entreprises (recherche web par IA, `discovery.max_budget_usd` au plus) ; chaque page proposée est vérifiée (API reconnue ?) et livrée avec sa commande `/add` prête à copier — cette commande n'ajoute rien elle-même |

Coller directement une ou plusieurs URLs équivaut à `/add`.

Les commandes sont traitées (a) au début du run quotidien, (b) en direct si tu
lances l'écoute en continu :

```bash
python3 job_alert_bot.py --listen
```

(à lancer sous `systemd`/`tmux`/`nohup` ; les deux modes peuvent tourner en
parallèle, la base est protégée par un verrou de fichier).

**Via `config.yaml`** : la section `companies:` ne sert qu'à *initialiser*
`data/companies.json` au premier run. Ensuite la vraie liste est ce fichier
(non versionné).

## LinkedIn et Indeed (`collect/jobsites/`)

En plus des entreprises suivies, le bot peut relever les offres de LinkedIn et d'Indeed, tous
employeurs confondus. C'est **facultatif et désactivé par défaut** ; active l'un, l'autre ou les
deux dans `config.local.yaml` :

```yaml
collect:
  jobsites:
    linkedin: true
    indeed: false
```

Un site désactivé n'est pas consulté du tout : ses alertes ne sont pas lues, même si l'autre site
est actif. Un site activé sans rien de configuré est signalé dans le récapitulatif.

| Je veux | `jobsites` | À configurer |
|---|---|---|
| LinkedIn seul | `linkedin: true` | alertes e-mail |
| Indeed seul | `indeed: true` | alertes e-mail, connecteur Indeed, ou les deux |
| Les deux | `linkedin: true`, `indeed: true` | alertes e-mail (couvrent les deux) ; connecteur Indeed en plus si tu veux |

Les deux sites refusent les robots : leurs pages ne sont **jamais** lues
(une adresse LinkedIn ou Indeed envoyée à `/add` est refusée avec une explication). Deux canaux,
indépendants ; tour d'horizon et raisons des choix : [`docs/linkedin_indeed.md`](docs/linkedin_indeed.md).

### Alertes e-mail — LinkedIn et Indeed, gratuit

1. Crée tes alertes (mots-clés, lieu, fréquence quotidienne) sur LinkedIn et sur Indeed.
2. Dans Gmail : active la validation en deux étapes, puis crée un
   [mot de passe d'application](https://myaccount.google.com/apppasswords). Il donne accès à toute
   la boîte : le bot l'ouvre en lecture seule et ne télécharge que les alertes, mais une boîte
   dédiée, vers laquelle un filtre transfère les alertes, est plus prudente.
3. Renseigne `MAIL_USER` et `MAIL_APP_PASSWORD` dans `.env`. Autre messagerie :
   `collect.email_alerts.imap_host`.
4. Vérifie :

```bash
python3 job_alert_bot.py --dry-run --only linkedin
```

Le format de ces messages n'est pas documenté et peut changer : une alerte reçue mais illisible
est signalée dans le récapitulatif. Pour examiner un message (Gmail → ⋮ → « Télécharger le message ») :

```bash
python3 -m collect.jobsites.email_alerts alerte.eml
```

Si tes alertes viennent d'un autre expéditeur, les logs l'indiquent : ajoute-le à
`collect.email_alerts.senders`.

### Connecteur Indeed — recherche directe, moins d'un centime par run

Connecteur officiel d'Indeed pour Claude, appelé par `claude -p`. À connecter une fois, sur la
machine qui lance le bot :

```bash
claude mcp add --transport http --scope user indeed https://mcp.indeed.com/claude/mcp
```

```bash
claude mcp login indeed
```

Puis `collect.indeed_connector.enabled: true` dans `config.local.yaml` (avec `jobsites.indeed: true`). Le bot cherche tes
mots-clés dans tes villes (et en télétravail si `remote_ok`), au plus `max_searches` recherches
par run ; au-delà, elles tournent d'un jour à l'autre. Avec plusieurs pays, précise `locations`.

### Règles communes

- **Zone** : le lieu choisi dans l'alerte ou la recherche fait foi (« Puteaux » n'est pas écarté
  pour « Paris ») ; `trust_location: false` réapplique le filtre `location.cities`.
- **Doublons** : le lien Indeed change à chaque recherche et la même offre arrive par plusieurs
  sources ; elle est donc reconnue par son contenu (voir « Doublons »). À offre égale, le lien de la
  page carrières l'emporte.

## Détection de l'API (`collect/ats/`)

`ats.detect(url, nom)` essaie, du plus fiable au plus générique :

0. adresse périmée (404) : on repart de l'accueil du site ; redirection
   `<meta refresh>` suivie ; un défi anti-robot (Incapsula, AWS WAF) est traité
   comme un refus (403), jamais contourné ;
1. **Motif d'URL** connu (`boards.greenhouse.io/x`, `x.wd3.myworkdayjobs.com/…`) ;
   les ATS marqués « à vérifier » (Workday, Avature, .jobs, ancien lien
   SuccessFactors…) sont interrogés avant d'être retenus — s'ils ne répondent
   pas, la détection passe au candidat suivant ;
2. **la page** : URL finale après redirection, liens / iframes / scripts d'un
   ATS connu (le plus fréquent l'emporte), contenu propre à un ATS
   (SuccessFactors, Teamtailor sur domaine personnalisé) ;
3. **jusqu'à 3 liens « voir les offres »** du même site (texte « View all jobs »,
   « Voir les offres »… chemin `/careers/search`, `/positions`… ou sous-domaine
   `careers.` / `jobs.`), hors fiches d'offre individuelles, même analyse ;
4. **ATS sans domaine visible** (Stripe, Airbnb affichent Greenhouse sous leur
   propre domaine) : le nom de l'entreprise est essayé comme identifiant sur
   Greenhouse, Lever (US/EU), Ashby, SmartRecruiters, Recruitee, Teamtailor,
   Personio, BambooHR et Workable, puis `{nom}.eightfold.ai`, puis les suffixes
   usuels (`andurilindustries`, `doordashusa` sur Greenhouse ; `ubisoft2` sur
   SmartRecruiters). La réponse n'est retenue que si ses offres apparaissent sur
   les pages lues, ou si l'employeur du tableau est bien cette entreprise
   (`collect/ats/identity.py` : domaine des offres, site web publié, nom identique —
   les homonymes comme Vinci ≠ getvinci.ai sont écartés ; tableaux abandonnés
   — dernière offre de plus d'un an — ignorés). Si la page carrières refuse les
   robots, seule cette étape est tentée (le site n'est pas réinterrogé), puis
   le **sous-domaine carrières officiel** (`jobs.{domaine}`, `careers.{domaine}`,
   souvent hébergé par l'ATS : jobs.vinci.com, careers.3m.com) — retenu
   seulement s'il désigne explicitement un ATS, abandonné s'il refuse aussi ;
   **sonde Workday** : le nom est essayé comme tenant sur les serveurs Workday
   (`{nom}.wd{N}.myworkdayjobs.com/robots.txt`, public, qui liste les sites
   carrières ; un tenant inexistant répond 422). Retenu si la raison sociale des
   offres (« 609 Salesforce Taiwan Ltd. ») est bien l'entreprise — un homonyme
   est écarté. Un défi anti-robot (429) n'est pas réessayé ;
5. **générique, sur les pages lues** : JSON-LD `JobPosting` (≥ 2 offres sur une
   page suivie), puis **liste d'offres dans le JSON embarqué** (`__NEXT_DATA__`,
   `window.__INITIAL_STATE__`, `<script type="application/json">`…) — un
   tableau d'objets avec un titre ET un attribut d'offre (lieu, département,
   date…), ce qui écarte les menus ;
6. **générique : sitemap du site** (`robots.txt` → `sitemap.xml`) : une offre par
   fiche listée, titre déduit de l'adresse ; les fiches dont le titre contient un
   mot recherché sont ouvertes pour obtenir le vrai titre et le lieu (JSON-LD) ;
7. **générique : liste HTML** — un groupe d'au moins 5 liens vers des fiches
   d'offres de même préfixe dont les intitulés ressemblent à des postes
   (offres de la page seulement) ;
8. sous-domaine carrières officiel (comme ci-dessus), puis **apprentissage
   par navigateur** (voir ci-dessous) ;
9. sinon → recherche IA ponctuelle de l'API (adresse proposée par l'IA, puis
   étapes 1-8 dessus ; mémorisée même si l'API est momentanément limitée), puis repli IA.

Limites des connecteurs génériques : le JSON embarqué ne contient parfois que
la première page de résultats (Disney, Orange : 10 offres) ; le sitemap ne donne
pas le lieu des offres non enrichies (gardées si `keep_unknown_location: true`).

### Apprentissage par navigateur (`collect/ats/learned.py`, `collect/learn/capture.js`)

Pour les ATS sans connecteur (Oracle, Eightfold, SuccessFactors en JavaScript…),
au lieu d'écrire un connecteur par fournisseur :

1. **Observation (une fois)** : la page est ouverte dans Chromium sans interface
   (Playwright). On enregistre les réponses JSON qu'elle charge elle-même et
   les liens affichés. Si la page n'en contient pas, les liens « offres » de la
   page sont essayés (Oracle : accueil → `/jobs`).
2. **Analyse** : dans ces réponses, on cherche le tableau d'objets qui ressemble
   à des offres (un titre + un attribut d'offre ; offres « emballées » déballées),
   puis on en déduit les champs titre / lieu / date / identifiant et le **modèle
   d'URL de fiche** à partir des liens de la page (`…/job/{urlTitle}/{id}-fr_FR`).
3. **Vérification** : la requête est rejouée avec `requests` (sans navigateur ni
   cookies) ; la recette n'est gardée que si elle redonne les mêmes offres.
4. **Pagination** : paramètre `offset` / `page` / `start` trouvé dans l'URL ou le
   corps ; à défaut, taille de page agrandie (`limit=100`) et `offset` inséré à
   côté, gardé seulement si la page suivante apporte de nouvelles offres.
5. **Mémorisation** : la recette devient l'« ATS » de l'entreprise
   (`{"type": "learned", "params": {...}}`) ; les runs suivants la rejouent
   directement. Si elle casse, la détection — et l'apprentissage — sont refaits.

Elle intervient aussi quand un connecteur générique détecté renvoie 0 offre
(SuccessFactors en JavaScript : OPG, Hydro-Québec). Réglage :
`collect.learning_enabled`. Nécessite `node` et le paquet `playwright`
(`cd collect/learn && npm install playwright && npx playwright install chromium`). Le navigateur ne
lit que des pages publiques : un site qui refuse les robots (403) est écarté
avant d'arriver ici. Essai sur le banc : `python3 -m benchmark.learn_trial`
(rapport `benchmark/LEARN_REPORT.md`).

Le résultat est mis en cache dans `companies.json` (`ats`). Un échec
*structurel* de l'API en cache (404…) déclenche une re-détection immédiate ; un
échec *transitoire* (timeout, 5xx, 429) garde le cache.

| ATS | Interface utilisée |
|---|---|
| Greenhouse | `boards-api.greenhouse.io/v1/boards/{t}/jobs` |
| Lever (US/EU) | `api.lever.co/v0/postings/{t}` |
| Ashby | `api.ashbyhq.com/posting-api/job-board/{t}` |
| Workable | `apply.workable.com/api/v3/accounts/{t}/jobs` (paginé) |
| SmartRecruiters | `api.smartrecruiters.com/v1/companies/{t}/postings` (paginé) |
| Recruitee | `{t}.recruitee.com/api/offers/` |
| BambooHR | `{t}.bamboohr.com/careers/list` |
| Personio | `{t}.jobs.personio.{de,com}/xml` |
| Teamtailor | `{t}.teamtailor.com/jobs.rss` ou `{domaine perso}/jobs.rss` |
| Phenom | `POST {domaine}/widgets` (refineSearch, 100 offres/page ; `refNum` lu dans la page) |
| iCIMS | `{t}.icims.com/jobs/search?pr=N&in_iframe=1` (HTML) ; Jibe : `{domaine}/api/jobs` — *testés sur réponses simulées seulement* |
| Workday | `…/wday/cxs/{tenant}/{site}/jobs` (recherche par mot-clé) |
| SuccessFactors (RMK) | `{site}/search/?q=…&startrow=N` (HTML serveur, tuiles) ; sinon `POST {site}/services/recruiting/v1/jobs` (jeton CSRF de la page) ; ancien lien `careerNN.sapsf.com/careers?company=` résolu vers le site RMK |
| Eightfold | `{t}.eightfold.ai/api/pcsx/search` ou `/api/apply/v2/jobs` |
| Oracle Recruiting Cloud | `{hôte}.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions` |
| Radancy (TalentBrew) | `{site}/search-jobs/results?CurrentPage=N` |
| Avature | `{site}/SearchJobs/[{mot-clé}]?jobOffset=N` (HTML) |
| Talentsoft | `{site}/offre-de-emploi/liste-toutes-offres.aspx?page=N[&keywords=…]` (HTML) |
| DirectEmployers (.jobs) | `{x}.jobs/api/v1/solr/search?page=N` |
| Gem | `api.gem.com/job_board/v0/{t}/job_posts/` |
| HiBob | `{t}.careers.hibob.com/api/job-ad` (en-tête `companyidentifier`) |
| Kula | `careers.kula.ai/api/internal/ats_job_posts?accountName={t}` |
| Njoyn | `{x}.njoyn.com/corp/xweb/xweb.asp?CLID=N&page=joblisting` (HTML, 50 dernières offres) |
| Cornerstone OnDemand | `{corp}.csod.com/ux/ats/careersite/{id}` → POST `{cloud}rec-job-search/external/jobs` (jeton invité fourni par la page publique) |
| Rippling Recruiting | `ats.rippling.com/{x}` ou widget `data-job-board-id` → `api.rippling.com/platform/api/ats/v1/board/{x}/jobs` |
| Jobvite | `jobs.jobvite.com/{x}/jobs?p=N` (tableau HTML) |
| Breezy HR | `{x}.breezy.hr/json` |
| ADP Workforce Now | `workforcenow.adp.com/…/staffing/v1/job-requisitions?cid=…` |
| Paradox (sites carrières) | `{site}/jobs/page/N[?keyword=…]` (HTML serveur) |
| Amazon, Apple, Google, IBM | API / pages de recherche publiques propres |
| Pages web | JSON-LD `JobPosting` |
| Pages web | JSON embarqué (Next.js, état initial…) |
| Sitemap | `sitemap.xml` + fiches JSON-LD |
| Pages web | liste HTML de liens vers des fiches d'offres |

**Ajouter un ATS** : créer `collect/ats/monats.py` avec une classe `@register` dérivée
de `Provider` (`url_patterns` + `fetch()`), l'ajouter à `_load_providers()`
dans `collect/ats/registry.py`, et un test dans `tests/test_ats.py`.

## Banc d'essai (`benchmark/`)

`benchmark/sites.csv` liste ~240 pages carrières réelles (USA, Canada, France ;
grands groupes, ETI, startups ; tous secteurs avec un accent nucléaire/énergie).
Il sert à mesurer si une modification de la détection ou d'un connecteur
améliore ou dégrade le bot :

```bash
python3 -m benchmark.run                  # passe complète (~15-20 min), comparée à la référence
python3 -m benchmark.run --no-learn       # sans l'apprentissage par navigateur
python3 -m benchmark.run --only FR        # un pays
python3 -m benchmark.run --match kinec    # quelques sites
python3 -m benchmark.run --save-baseline  # la passe courante devient la référence
python3 -m benchmark.run --set sites_new  # 2e jeu (144 entreprises jamais vues pendant le réglage)
```

Chaque site reçoit un résultat : `api` (succès : offres récupérées sans IA),
`api_empty`, `api_error`, `unsupported` (aucune API reconnue), `blocked`
(anti-bot), `unreachable`. Le rapport donne le taux de succès, la répartition
par pays/taille/ATS, et surtout **les connecteurs manquants** : les ATS connus
mais non gérés dont la signature apparaît dans les pages non reconnues.

- `benchmark/baseline.json` + `benchmark/REPORT.md` : référence versionnée.
- `benchmark/sites_new.csv` : jeu d'élargissement (63 US, 40 CA, 46 FR → 144 après nettoyage), mesuré à part
  (`baseline_sites_new.json`, `REPORT_sites_new.md`) pour ne pas mélanger avec la référence. Premier passage : 73/130 = 56 % ; après Cornerstone, Rippling, Jobvite et la pagination HTML : 81/130 = 62 %
  — c'est le vrai taux « hors échantillon », le jeu principal ayant servi à régler les détecteurs.
  Dernière référence : **187/236 = 79 %** des sites avec offres récupérées sans
  IA (93 au départ). Les 34 sites « blocked » refusent les robots et ne sont
  jamais contournés ; Workday (Cloudflare) lance par moments un défi à toute
  l'IP du serveur de test — 8 des 12 tenants ont répondu lors de cette passe.
- Méthode : modifier le code → `python3 -m benchmark.run` → lire « Améliorations /
  Régressions » → si le gain est réel, `--save-baseline` et commit.
- Le réseau varie (anti-bot, limites de débit, IP du serveur) : un site isolé
  qui bascule n'est pas un verdict ; `blocked` dépend de la machine qui lance le banc.
- Ajouter un site : une ligne `nom,pays,taille(L/M/S),url` dans `sites.csv`.

## Configuration (`config.yaml`)

`config.yaml` est un **exemple neutre**. Ta configuration personnelle (profil, zone,
entreprises) va dans **`config.local.yaml`**, jamais versionné, lu à sa place s'il
existe : `cp config.yaml config.local.yaml`, puis modifie la copie.

Un seul fichier, une section par module. Toutes les valeurs par défaut sont dans
`core/config.py` (`DEFAULTS`) : `config.yaml` ne contient que ce que tu changes.
Au démarrage, le fichier est vérifié — une clé mal orthographiée ou une valeur du
mauvais type arrête le programme avec un message (`réglage inconnu match.strictnes`).
L'ancien format (`settings:` à plat) est encore lu et converti, avec un avertissement.

| Section | Module | Réglages |
|---|---|---|
| `profile`, `location` | match, discovery, repli IA | mots-clés, exclusions, niveau, pays, villes, `remote_ok` |
| `companies` | — | liste de départ (copiée dans `data/companies.json` au 1er run) |
| `discovery` | 1. découverte | `auto`, `tries_per_run`, `max_added_per_run`, `trial_days`, `retry_days` (élargissement automatique) ; `max_new` (`/discover`), `max_budget_usd`, `angles` (angle de recherche du jour, en rotation) |
| `collect` | 2. récupération | `learning_enabled`, `ai_locate_enabled`, `ai_locate_budget_usd`, `ai_locate_retry_days`, `ai_locate_retries`, `ai_fallback_enabled`, `ai_fallback_budget_usd` ; `network` (délai, essais, pause entre requêtes, `slow_domains`) ; `learning.capture_timeout_seconds` ; `max_jobs` (plafond d'offres par ATS, ex. `{workday: 200}`) |
| `collect.jobsites` | LinkedIn et Indeed | `linkedin`, `indeed` : `true` pour activer le site (défaut : `false`) |
| `collect.email_alerts` | LinkedIn et Indeed | `imap_host`, `imap_port`, `folder`, `lookback_days`, `max_messages`, `trust_location`, `senders` (expéditeurs lus, par site) |
| `collect.indeed_connector` | Indeed | `enabled`, `country`, `locations`, `max_searches`, `max_age_days`, `trust_location`, `budget_usd` |
| `match` | 3. adéquation | `strictness`, `keep_unknown_location` |
| `pipeline` | orchestration, notification | `max_workers` (sites consultés à la fois), `repost_days` (doublons), `backup_dir` (sauvegarde), `budget_collect_usd` et `budget_discovery_usd` (budgets IA de la nuit, ou du jour avec `--listen`) |
| `ai` | appel `claude -p` | `claude_bin`, `timeout_seconds`, `model` / `fallback_model` (alias `haiku` / `sonnet` : dernière version de chaque gamme ; le modèle réel et le coût du run sont affichés dans Telegram), `effort` (`low`, `medium`, `high`) |
| `.env` | Telegram, alertes e-mail | `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`, `MAIL_USER`, `MAIL_APP_PASSWORD` (secrets, non versionnés) |

- Accents et majuscules sont ignorés : « Montréal » trouve « Montreal, QC ». Un mot exclu vaut pour
  tous les mots qui commencent ainsi : « intern » écarterait « International », écris « internship ».
- `experience_level` et `languages` ne servent qu'aux pages lues par l'IA.
- **Télétravail** (`location.remote_ok`) : `true` prend les offres 100 % télétravail ouvertes à l'un de
  tes pays, `false` n'en prend aucune, LinkedIn et Indeed compris. Un poste hybride n'est pas concerné :
  il doit être dans une de tes villes. Pour la France :

  | Lieu de l'offre en télétravail | Gardée ? |
  |---|---|
  | « Remote - France », « Remote - EMEA », « Global » | oui |
  | « Remote » tout court, ville inconnue du bot | oui, dans le doute |
  | « Remote - US », « San Francisco », « Americas » | non |

  Pour accepter le télétravail d'un autre pays, ajoute-le à `location.countries`. Sans pays
  configuré, tout télétravail est accepté.
- `match.strictness` (0–1) : score = meilleur mot-clé, en fraction de ses mots
  trouvés dans le **titre** (« cloud security engineer » vs « Cloud Security
  Project Manager » = 0,67) ; à défaut 0,6 × cette fraction dans la description.
  1 = phrase exacte, 0,6 (défaut) ≈ 2 mots sur 3, 0 = tout passe. À 0,6, une offre dont seule la
  description cite un mot-clé passe aussi ; 0,65 ne garde que les titres.
- `collect.ai_locate_enabled` / `ai_locate_budget_usd` (0,15 $) / `ai_locate_retry_days`
  (30) / `ai_locate_retries` (1) : recherche IA de l'API — quelques centimes
  (Pfizer : 0,08 $), deux fois au plus par entreprise, au lieu d'une lecture payée à chaque fois.
- `collect.ai_fallback_enabled: false` : les pages non reconnues sont seulement
  signalées ; `--no-ai` désactive toute IA pour un run (recherche, repli et connecteur Indeed).
- Restent dans le code, documentés près de leur usage : les seuils internes des
  connecteurs (pages maximum, nombre de liens d'une liste HTML…) — les changer
  demande de repasser le banc d'essai. Le banc applique ses propres réglages
  `collect` (Workday plafonné à 20 offres, pause de 3 s) par le même mécanisme.

## Déploiement automatique (`.github/workflows/deploy.yml`)

À chaque fusion dans `main`, GitHub lance les tests puis, s'ils passent, se connecte au serveur
avec une clé SSH limitée au script de déploiement (hors du dépôt). Secrets à définir dans
*Settings → Secrets and variables → Actions* : `DEPLOY_SSH_KEY` (clé privée), `DEPLOY_HOST`
(adresse du serveur), `DEPLOY_HOST_KEY` (`ssh-ed25519 AAAA…`, clé publique du serveur).

## Debug

```bash
python3 job_alert_bot.py --dry-run                 # aucune écriture, affiche le message
python3 job_alert_bot.py --dry-run --only "Acme"   # une entreprise (nom, n° ou URL)
python3 job_alert_bot.py --dry-run --only indeed   # un site d'emploi : linkedin, indeed
python3 job_alert_bot.py --no-ai                   # une nuit complète, sans aucune dépense
python3 -m unittest discover -s . -t .             # tests (sans réseau)
```

## Fichiers

| Fichier | Rôle |
|---|---|
| `job_alert_bot.py` | Point d'entrée (cron) → `pipeline/daily.py` |
| `pipeline/daily.py` | Déroulement de la nuit, mode `--listen` |
| `pipeline/service.py` | Contrôler / ajouter une entreprise, rythme de lecture, découverte vérifiée |
| `pipeline/widen.py` | Nouvelles entreprises (élargissement automatique) |
| `core/models.py`, `core/config.py` | Modèle `Job` partagé, configuration et valeurs par défaut |
| `core/claude_query.py`, `core/memory.py` | Appel `claude -p`, budgets ; mémoire du processus |
| `core/company_store.py` | Entreprises suivies (`data/companies.json`, verrou de fichier) |
| `core/leads_store.py` | Entreprises écartées ou en attente (`data/leads.json`) |
| `match/screen.py`, `collect/details.py` | Second tri : description complète, domaine, note de l'IA |
| `core/seen_jobs.py` | Offres déjà envoyées, doublons (`data/jobs_seen.csv`) |
| `core/backup.py` | Sauvegarde de chaque nuit, remise en place d'un fichier perdu |
| `core/countries.py` | Pays cités par le lieu d'une offre |
| `discovery/catalog.py` | Catalogue gratuit, tiré du banc d'essai |
| `discovery/ai_search.py` | Recherche web de nouvelles entreprises, par l'IA |
| `collect/ats/` | Détection d'API et connecteurs ATS |
| `collect/tracker.py`, `collect/quality.py` | API en cache, redétection, gestion des erreurs ; qualité d'une source |
| `collect/ai_locate.py` | Recherche de l'API par l'IA (essais comptés) |
| `collect/ai_fallback.py` | Lecture d'une page par l'IA |
| `collect/ats/learned.py`, `collect/learn/capture.js` | Apprentissage de recettes d'API par navigateur |
| `collect/jobsites/email_alerts.py` | LinkedIn et Indeed : alertes e-mail (IMAP) |
| `collect/jobsites/indeed_connector.py` | Indeed : connecteur officiel, via `claude -p` |
| `match/matcher.py` | Tri : mots-clés, exclusions, lieu |
| `telegram_bot/commands.py`, `telegram_bot/notify.py` | Commandes, envoi, récapitulatif |
| `tests/` | Tests sans réseau ; `test_resume.py` simule des mois de nuits |
| `benchmark/` | Banc d'essai : sites réels, script, référence |
| `setup.sh` | Installation et cron, relançable sans risque |
