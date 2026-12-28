# Récupérer les offres de LinkedIn et d'Indeed : tour d'horizon

État des lieux du 27 décembre 2026. Mise en route : README, « LinkedIn et Indeed ».

## En bref

| Voie | LinkedIn | Indeed | Coût | Décision |
|---|---|---|---|---|
| **Alertes e-mail** lues dans ta boîte | ✅ | ✅ | gratuit | **implémentée** |
| **Connecteur officiel pour Claude** | n'existe pas | ✅ | moins d'un centime par run | **implémentée** (à activer) |
| API officielle de recherche | aucune | retirée | — | impossible |
| Agrégateurs payants (JSearch, SerpApi…) | ✅ indirect | ✅ indirect | quota gratuit puis payant | non retenue, possible plus tard |
| Lecture directe des pages (scraping, JobSpy…) | interdite | bloquée | — | écartée |
| Page carrières de l'employeur | — | — | gratuit | déjà faite par le bot, meilleure source |

## Ce que chaque site autorise

**LinkedIn.** Son [`robots.txt`](https://www.linkedin.com/robots.txt) commence par « The use of
robots or other automated means to access LinkedIn without the express permission of LinkedIn is
strictly prohibited » et se termine par `User-agent: *` / `Disallow: /`. Les seules API d'offres
servent à **publier** ([Job Posting API](https://learn.microsoft.com/en-us/linkedin/talent/job-postings/api/overview)),
réservées à des partenaires et fermées aux nouveaux. Aucune API de recherche.

**Indeed.** Son [`robots.txt`](https://fr.indeed.com/robots.txt) ferme les fiches d'offre
(`/viewjob`, `/rc/`), les flux RSS et les API internes (`/graphql`). La page de résultats
(`/jobs?q=…`) n'y figure pas pour un robot ordinaire, mais elle répond **403 « Blocked »** au bot
(un essai, depuis un serveur cloud, avec son agent déclaré).
L'ancienne API publique de recherche n'est plus disponible (selon plusieurs guides tiers ; pas
d'annonce officielle retrouvée). En revanche Indeed publie un
[serveur MCP](https://docs.indeed.com/mcp), réservé au
[connecteur Claude](https://claude.com/marketplace/connectors/indeed).

## Voies retenues

### 1. Alertes e-mail (`collect/jobsites/email_alerts.py`)

Tu crées l'alerte sur le site, le site t'écrit, le bot lit le message. C'est la seule voie qui
couvre LinkedIn sans enfreindre ses règles, et elle profite du moteur de recherche du site
(filtres, lieu, ancienneté).

- Boîte ouverte en lecture seule, uniquement les expéditeurs d'alertes.
- Les liens de ces messages contiennent des **jetons personnels** (`otpToken`, `midToken`…) :
  l'adresse est reconstruite à partir de l'identifiant de l'offre. Exception : les annonces
  sponsorisées d'Indeed, sans identifiant, gardent leur lien d'origine.
- Les liens de suivi `cts.indeed.com` sont décodés sur place, sans être visités.
- **Limite** : aucun des deux sites ne documente le format de ses alertes. L'extraction a été
  testée sur des messages *synthétiques*, pas sur de vraies alertes. À vérifier au premier usage
  avec `python3 -m collect.jobsites.email_alerts alerte.eml`. Une alerte reçue mais illisible est
  signalée dans le récapitulatif, jamais passée sous silence.

### 2. Connecteur Indeed (`collect/jobsites/indeed_connector.py`)

Le bot appelle déjà `claude -p` ; il lui fait lancer l'outil `search_jobs` et lit la réponse
**brute** d'Indeed dans le flux d'événements. Le modèle ne recopie rien : pas d'offre inventée.

Constaté en interrogeant le vrai connecteur :

- 10 offres au plus par recherche, sans pagination ni filtre de date ; des offres de plusieurs
  mois remontent (d'où `max_age_days`) ;
- le lien `to.indeed.com/…` **change à chaque appel** pour la même offre. Sur deux recherches
  identiques successives, la déduplication par lien aurait signalé 6 « nouvelles » offres sur 6 ;
  par contenu (titre, entreprise, lieu), une seule, la seule réellement nouvelle ;
- une recherche en télétravail (`remote`) renvoie beaucoup de bruit, écarté par le filtre de mots-clés.

**Limite** : l'enchaînement complet a été testé avec le vrai `claude -p` et un serveur imitant
Indeed ; la connexion d'un compte Indeed reste à faire chez toi. Le connecteur est récent et peut changer.

## Voies écartées

- **Scraping** (pages « invité » de LinkedIn, API mobile d'Indeed, bibliothèques comme JobSpy) :
  techniquement possible, mais contraire aux règles des deux sites, exposé au blocage de ton IP ou
  de ton compte, et contraire au principe de ce projet (« les refus de robots ne sont jamais contournés »).
- **Agrégateurs** (JSearch, SerpApi sur Google for Jobs) : ils renvoient des offres publiées sur
  LinkedIn et Indeed, contre une clé d'API et un abonnement au-delà d'un petit quota. Intéressant si
  les alertes ne suffisent pas ; à ajouter comme troisième canal dans `collect/jobsites/`.
  Adzuna et l'API France Travail sont utiles aussi, mais n'indexent pas LinkedIn ni Indeed.

## Complémentarité avec les pages carrières

LinkedIn et Indeed servent à **ne rien rater** chez des employeurs que tu ne suis pas ; la page
carrières reste la meilleure source (liste complète, lien direct, description). À offre égale, le
bot garde donc le lien de la page carrières. Les employeurs repérés par une alerte sont d'ailleurs
essayés automatiquement comme nouvelles entreprises à suivre (README, « Nouvelles entreprises »).
