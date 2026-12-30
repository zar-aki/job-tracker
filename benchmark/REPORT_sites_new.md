# Banc d'essai — référence

## Résultat — 144 sites, 2026-12-30

| Résultat | Sites | Part |
|---|---:|---:|
| api | 86 | 60% |
| api_empty | 2 | 1% |
| api_error | 13 | 9% |
| unsupported | 18 | 12% |
| blocked | 13 | 9% |
| unreachable | 12 | 8% |

**Taux de succès : 86/132 = 65%** des sites joignables (offres récupérées par API, sans IA).
**Taux de détection : 101/132 = 77%** (API identifiée, même si la récupération a échoué ce jour-là — moins sensible aux limites de débit du réseau).

### Par pays et taille

| | Sites | api | Taux |
|---|---:|---:|---:|
| CA | 36 | 20 | 56% |
| FR | 46 | 28 | 61% |
| US | 62 | 38 | 61% |
| L | 89 | 48 | 54% |
| M | 37 | 26 | 70% |
| S | 18 | 12 | 67% |

### Qualité des sources (sites réussis)

| Palier | Sites |
|---|---:|
| A — API officielle d'un ATS | 78 |
| B — JSON du site (appris, embarqué, JSON-LD) | 4 |
| C — reconstruit (sitemap, liste HTML) | 4 |

**Sources satisfaisantes : 80/86** (A, ou B avec le lieu d'au moins la moitié des offres) ; lieu renseigné en moyenne sur 88% des offres.

### API reconnues

| ATS | Sites | Offres |
|---|---:|---:|
| successfactors | 14 | 2366 |
| greenhouse | 13 | 1845 |
| ashby | 11 | 567 |
| lever | 5 | 136 |
| radancy | 4 | 5338 |
| phenom | 4 | 3652 |
| learned | 3 | 28 |
| smartrecruiters | 3 | 240 |
| eightfold | 3 | 2483 |
| sitemap | 3 | 322 |
| workday | 3 | 60 |
| avature | 3 | 730 |
| oraclecx | 3 | 1955 |
| rippling | 2 | 776 |
| workable | 2 | 85 |
| cornerstone | 2 | 607 |
| teamtailor | 2 | 21 |
| ibm | 1 | 808 |
| jobvite | 1 | 5 |
| paradox | 1 | 71 |
| talentsoft | 1 | 360 |
| htmllist | 1 | 120 |
| embedded | 1 | 113 |

### Connecteurs manquants (indices dans les pages non reconnues)

| ATS repéré | Pages |
|---|---:|
| dayforce | 2 |
| avature | 1 |
| successfactors | 1 |
| talentsoft-cegid | 1 |
| *(aucun indice : site maison ou rendu JavaScript)* | 13 |

### Détail par site

| Site | Pays | Taille | Résultat | ATS | Offres | Note |
|---|---|---|---|---|---:|---|
| ARC Clean Technology | CA | S | api | learned | 5 |  |
| Agnico Eagle | CA | L | api | phenom | 94 |  |
| BC Hydro | CA | L | api | sitemap | 5 |  |
| Benevity | CA | M | api | ashby | 25 |  |
| Canadian Natural Resources | CA | L | api | oraclecx | 54 |  |
| Celestica | CA | L | api | successfactors | 500 |  |
| Couche-Tard | CA | L | api | phenom | 3000 |  |
| Coveo | CA | M | api | greenhouse | 49 |  |
| Dialogue | CA | M | api | rippling | 37 |  |
| Dollarama | CA | L | api | successfactors | 29 |  |
| Faire | CA | M | api | greenhouse | 69 |  |
| Great-West Lifeco | CA | L | api | successfactors | 62 |  |
| Intact | CA | L | api | paradox | 71 |  |
| Klue | CA | S | api | ashby | 7 |  |
| National Bank of Canada | CA | L | api | avature | 317 |  |
| Nuvei | CA | M | api | workable | 53 |  |
| Ontario Tech University | CA | M | api | cornerstone | 4 |  |
| Teck Resources | CA | L | api | successfactors | 63 |  |
| Toronto Hydro | CA | M | api | successfactors | 16 |  |
| Wattpad | CA | M | api | lever | 17 |  |
| Arkema | FR | L | api | successfactors | 233 |  |
| Atos | FR | L | api | successfactors | 263 |  |
| Botify | FR | S | api | teamtailor | 12 |  |
| Brevo | FR | M | api | lever | 12 |  |
| Doctrine | FR | S | api | lever | 50 |  |
| Dust | FR | S | api | ashby | 29 |  |
| Free | FR | L | api | sitemap | 266 |  |
| H Company | FR | S | api | ashby | 29 |  |
| Ivalua | FR | M | api | greenhouse | 28 |  |
| Jimmy Energy | FR | S | api | learned | 18 |  |
| Kering | FR | L | api | eightfold | 1000 |  |
| La Poste | FR | L | api | successfactors | 300 |  |
| Legrand | FR | L | api | oraclecx | 441 |  |
| Lydia | FR | M | api | teamtailor | 9 |  |
| Newcleo | FR | M | api | successfactors | 18 |  |
| Nexans | FR | L | api | successfactors | 23 |  |
| Onet Technologies | FR | M | api | talentsoft | 360 |  |
| Pernod Ricard | FR | L | api | workday | 20 |  |
| Poolside | FR | S | api | ashby | 3 |  |
| Quandela | FR | S | api | workable | 32 |  |
| SFR | FR | L | api | htmllist | 120 |  |
| Sorare | FR | S | api | ashby | 2 |  |
| Suez | FR | L | api | cornerstone | 603 |  |
| Valeo | FR | L | api | workday | 20 |  |
| Verkor | FR | M | api | lever | 43 |  |
| Vestiaire Collective | FR | M | api | lever | 14 |  |
| Vinted | FR | M | api | embedded | 113 |  |
| Worldline | FR | L | api | successfactors | 134 |  |
| Affirm | US | M | api | greenhouse | 202 |  |
| Block | US | L | api | greenhouse | 174 |  |
| Booz Allen Hamilton | US | L | api | workday | 20 |  |
| Canva | US | L | api | smartrecruiters | 30 |  |
| Confluent | US | L | api | ibm | 808 |  |
| Deloitte US | US | L | api | avature | 400 |  |
| Delta Air Lines | US | L | api | avature | 13 |  |
| Dominion Energy | US | L | api | successfactors | 72 |  |
| Elastic | US | L | api | greenhouse | 316 |  |
| ElevenLabs | US | M | api | ashby | 66 |  |
| Entergy | US | L | api | successfactors | 309 |  |
| Etsy | US | M | api | sitemap | 51 |  |
| Glean | US | M | api | greenhouse | 111 | greenhouse, lever |
| Harvey | US | S | api | ashby | 329 |  |
| HubSpot | US | L | api | greenhouse | 33 |  |
| Intuit | US | L | api | radancy | 159 |  |
| L3Harris | US | L | api | radancy | 2000 |  |
| Lawrence Livermore National Laboratory | US | L | api | smartrecruiters | 209 |  |
| Leidos | US | L | api | radancy | 2000 |  |
| Mayo Clinic | US | L | api | oraclecx | 1460 |  |
| Miro | US | M | api | greenhouse | 10 |  |
| MongoDB | US | L | api | greenhouse | 441 |  |
| NextEra Energy | US | L | api | successfactors | 344 |  |
| Nuscale Power | US | M | api | jobvite | 5 |  |
| Okta | US | L | api | greenhouse | 314 |  |
| Palo Alto Networks | US | L | api | radancy | 1179 |  |
| PayPal | US | L | api | eightfold | 483 |  |
| Procter & Gamble | US | L | api | phenom | 217 |  |
| Rippling | US | M | api | rippling | 739 |  |
| Runway | US | S | api | ashby | 22 |  |
| ServiceNow | US | L | api | smartrecruiters | 1 |  |
| Snyk | US | M | api | ashby | 38 |  |
| SoFi | US | L | api | greenhouse | 70 |  |
| Spotify | US | L | api | learned | 5 |  |
| Squarespace | US | M | api | greenhouse | 28 |  |
| Starbucks | US | L | api | eightfold | 1000 |  |
| UPS | US | L | api | phenom | 341 |  |
| Webflow | US | M | api | ashby | 17 |  |
| Assystem | FR | M | api_empty | smartrecruiters |  |  |
| Hexana | FR | S | api_empty | teamtailor |  |  |
| Cenovus | CA | L | api_error | workday |  | HTTP 429 |
| Hydro Ottawa | CA | M | api_error | workday |  | HTTP 429 |
| Saputo | CA | L | api_error | workday |  | HTTP 429 |
| Eiffage | FR | L | api_error | workday |  | HTTP 429 |
| Accenture | US | L | api_error | workday |  | HTTP 429 |
| Atlassian | US | L | api_error | icims |  | réseau: ProxyError |
| CrowdStrike | US | L | api_error | workday |  | HTTP 429 |
| FedEx | US | L | api_error | workday |  | HTTP 429 |
| Grammarly | US | M | api_error | greenhouse |  | HTTP 404 |
| Home Depot | US | L | api_error | workday |  | HTTP 429 |
| Moderna | US | L | api_error | workday |  | HTTP 429 |
| Target | US | L | api_error | workday |  | HTTP 429 |
| Workday | US | L | api_error | workday |  | HTTP 429 |
| CPKC | CA | L | unsupported |  |  |  |
| Ceridian Dayforce | CA | L | unsupported |  |  | dayforce |
| Emera | CA | L | unsupported |  |  |  |
| Fortis | CA | L | unsupported |  |  |  |
| Metro | CA | L | unsupported |  |  | successfactors |
| Moltex Energy Canada | CA | S | unsupported |  |  |  |
| WestJet | CA | L | unsupported |  |  | dayforce |
| Calogena | FR | S | unsupported |  |  |  |
| Credit Agricole | FR | L | unsupported |  |  | talentsoft-cegid |
| Publicis | FR | L | unsupported |  |  |  |
| Stellantis | FR | L | unsupported |  |  |  |
| Costco | US | L | unsupported |  |  |  |
| Cursor | US | S | unsupported |  |  |  |
| Deel | US | M | unsupported |  |  |  |
| General Dynamics | US | L | unsupported |  |  |  |
| Los Alamos National Laboratory | US | L | unsupported |  |  |  |
| Pacific Northwest National Laboratory | US | L | unsupported |  |  |  |
| Sandia National Laboratories | US | L | unsupported |  |  | avature |
| Barrick | CA | L | blocked |  |  | HTTP 403 |
| FreshBooks | CA | M | blocked |  |  | HTTP 403 |
| Porter Airlines | CA | M | blocked |  |  | HTTP 403 |
| Power Corporation | CA | L | blocked |  |  | HTTP 403 |
| Bouygues | FR | L | blocked |  |  | HTTP 403 |
| Bpifrance | FR | L | blocked |  |  | HTTP 403 |
| Edvance | FR | M | blocked |  |  | HTTP 403 |
| Forvia | FR | L | blocked |  |  | HTTP 403 |
| Hermes | FR | L | blocked |  |  | HTTP 403 |
| Coca-Cola | US | L | blocked |  |  | HTTP 429 |
| HashiCorp | US | M | blocked |  |  | HTTP 429 |
| Tennessee Valley Authority | US | L | blocked |  |  | HTTP 403 |
| Zoom | US | L | blocked |  |  | HTTP 403 |
| Atomic Energy of Canada | CA | M | unreachable |  |  | réseau: ProxyError |
| Imperial Oil | CA | L | unreachable |  |  | réseau: ProxyError |
| Ankorstore | FR | M | unreachable |  |  | HTTP 404 |
| Bouygues Telecom | FR | L | unreachable |  |  | réseau: ProxyError |
| Leboncoin | FR | M | unreachable |  |  | réseau: ProxyError |
| Naarea | FR | S | unreachable |  |  | réseau: ProxyError |
| Renault Ampere | FR | L | unreachable |  |  | HTTP 503 |
| Ynsect | FR | S | unreachable |  |  | réseau: ConnectionError |
| Exelon | US | L | unreachable |  |  | réseau: ConnectionError |
| Medtronic | US | L | unreachable |  |  | réseau: SSLError |
| PepsiCo | US | L | unreachable |  |  | réseau: ConnectionError |
| Uber | US | L | unreachable |  |  | HTTP 406 |
