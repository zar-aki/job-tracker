# Apprentissage par navigateur — essai

Sites non gérés par la référence (`unsupported` + `api_empty`) : **83**.
Recette apprise et rejouée sans navigateur : **19** (23%), 3950 offres.

| Site | Pays | Taille | Avant | Offres | Lieu | Vrais liens | Pagination | API apprise |
|---|---|---|---|---:|---:|---:|---|---|
| Oracle | US | L | unsupported | 1000 | 100% | 100% | size+offset | `https://eeho.fa.us2.oraclecloud.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions` |
| Dell | US | L | unsupported | 666 | 100% | 100% | size+offset | `https://enterpriseplatform.dell.com/hcmRestApi/resources/latest/recruitingCEJobRequisitions` |
| Cloudflare | US | M | unsupported | 556 | 100% | 100% | connecteur | `greenhouse {'token': 'cloudflare'}` |
| Magna | CA | L | unsupported | 500 | 100% | 100% | offset | `https://wd3.myworkdaysite.com/wday/cxs/magna/Magna/jobs` |
| AECOM | US | L | unsupported | 250 | 0% | 0% | page | `https://aecom.jobs/api/v1/solr/search` |
| Calian | CA | M | unsupported | 230 | 0% | 0% | page | `https://careers.calian.com/app/themes/tbk-ba3e-theme/api/blogroll` |
| Lyft | US | M | unsupported | 153 | 100% | 100% | connecteur | `greenhouse {'token': 'lyft'}` |
| Scale AI | US | M | unsupported | 150 | 100% | 100% | connecteur | `greenhouse {'token': 'scaleai'}` |
| Twilio | US | M | unsupported | 107 | 100% | 100% | offset | `https://jobs.twilio.com/api/pcsx/search` |
| Instacart | US | M | unsupported | 72 | 100% | 100% | connecteur | `greenhouse {'token': 'instacart'}` |
| Engie | FR | L | api_empty | 65 | 0% | 0% | page | `https://jobs.engie.com/services/recruiting/v1/jobs` |
| Duolingo | US | M | unsupported | 61 | 100% | 100% | connecteur | `greenhouse {'token': 'duolingo'}` |
| AbCellera | CA | M | unsupported | 39 | 100% | 100% | connecteur | `greenhouse {'token': 'abcellera'}` |
| Ontario Power Generation | CA | L | api_empty | 32 | 0% | 100% | page | `https://jobs.opg.com/services/recruiting/v1/jobs` |
| Discord | US | M | unsupported | 24 | 100% | 100% | connecteur | `greenhouse {'token': 'discord'}` |
| Hydro-Quebec | CA | L | api_empty | 19 | 0% | 100% | page | `https://emploi.hydroquebec.com/services/recruiting/v1/jobs` |
| Terrestrial Energy | CA | S | unsupported | 13 | 100% | 100% | connecteur | `bamboohr {'token': 'terrestrialenergy'}` |
| Renault | FR | L | unsupported | 10 | 100% | 0% | offset | `https://www.renaultgroup.com/api/fetch/` |
| Walmart | US | L | unsupported | 3 | 100% | 0% | — | `https://careers.walmart.com/api/graphql` |

## Échecs : dernière étape du déroulé

| Site | Raison |
|---|---|
| Netflix | page https://jobs.netflix.com/ : 7 réponse(s) JSON capturée(s) |
| Microsoft | page https://careers.microsoft.com/ : 8 réponse(s) JSON capturée(s) |
| Google | page https://careers.google.com/jobs/dist/legal/EEOC_KnowYourRights_10_20.pdf : 0 réponse(s) JSON capturée(s) (page.goto: Download is starting) |
| Apple | page https://jobs.apple.com/en-us/search : 1 réponse(s) JSON capturée(s) |
| Amazon | pas de recette sur cette page ; essai des liens ['https://atoz.amazon/en-us/jobs'] |
| Meta | pas de recette sur cette page ; essai des liens ['https://www.metacareers.com/teams/technology/research-and-data/'] |
| SpaceX | candidat GET https://content.spacex.com/cms-assets/job_posts_new.json →  : rejeu différent (0 offres) |
| Lockheed Martin | page https://www.lockheedmartin.com/en-au/stelarlab-research-development-operations-centre.html : 9 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exce |
| Constellation Energy | page https://www.constellationenergy.com/search-results.html : 5 réponse(s) JSON capturée(s) |
| Southern Company | page https://southerncompany.jobs/ : 2 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exceeded.) |
| Fluor | page https://www.fluor.com/careers : 6 réponse(s) JSON capturée(s) |
| Jacobs | page https://www.jacobs.com/policies/equal-opportunity-disability-accessibility-statement : 5 réponse(s) JSON capturée(s) |
| Honeywell | page https://careers.honeywell.com/ : 0 réponse(s) JSON capturée(s) |
| IBM | pas de recette sur cette page ; essai des liens ['https://www.ibm.com/careers/search?field_keyword_18%5B0%5D=Entry%20Level'] |
| Salesforce | page https://careers.salesforce.com/ : 0 réponse(s) JSON capturée(s) |
| JPMorgan Chase | pas de recette sur cette page ; essai des liens ['https://www.jpmorganchase.com/about/diversity-opportunity-and-inclusion'] |
| Ford | page https://corporate.ford.com/careers.html : 0 réponse(s) JSON capturée(s) |
| Northrop Grumman | page https://www.northropgrumman.com/corporate-responsibility/reaffirmation-of-equal-employment-opportunity-and-affirmative-action-policies : 17 réponse(s) JSON |
| Chevron | page https://careers.chevron.com/search-jobs&p=2 : 7 réponse(s) JSON capturée(s) |
| Databricks | pas de recette sur cette page ; essai des liens ['https://www.databricks.com/company/careers/engineering/sr-manager-engineering---search-7959180002'] |
| Datadog | page https://careers.datadoghq.com/all-jobs : 2 réponse(s) JSON capturée(s) |
| Robinhood | la page appelle une API déjà connue : greenhouse {'token': 'sherwoodmedia'} |
| Anduril | page https://www.anduril.com/careers/ : 2 réponse(s) JSON capturée(s) |
| Rivian | page https://careers.rivian.com/ : 0 réponse(s) JSON capturée(s) |
| BWX Technologies | page https://investors.bwxt.com/financials/quarterly-results : 0 réponse(s) JSON capturée(s) |
| Holtec | candidat GET https://workforcenow.adp.com/mascsr/default/careercenter/public/events/staffing/v1/job-req → jobRequisitions : rejeu différent (0 offres) |
| Retool | page https://retool.com/careers : 7 réponse(s) JSON capturée(s) |
| Modal | page https://modal.com/careers : 4 réponse(s) JSON capturée(s) |
| Shopify | pas de recette sur cette page ; essai des liens ['https://www.shopify.com/au/careers/machine-learning-engineer-search_6cc98ef4-1dfc-49e7-b6a8-2efc876ee335?count |
| CN Rail | page https://www.cn.ca/en/careers/ : 0 réponse(s) JSON capturée(s) |
| Bombardier | page https://bombardier.com/en/careers : 2 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exceeded.) |
| Stantec | page https://www.stantec.com/en/careers : 0 réponse(s) JSON capturée(s) |
| Nutrien | page https://www.nutrien.com/careers : 13 réponse(s) JSON capturée(s) |
| Enbridge | page https://www.enbridge.com/work-with-enbridge/careers : 2 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exceeded.) |
| Loblaw | pas de recette sur cette page ; essai des liens ['https://careers.loblaw.ca/jobs/page/2'] |
| CGI | pas de recette sur cette page ; essai des liens ['https://www.cgi.com/en/webcast/fourth-quarter-results'] |
| Black & McDonald | page https://blackandmcdonald.com/us/careers/career-opportunities/ : 0 réponse(s) JSON capturée(s) |
| Kinaxis | page https://www.kinaxis.com/en/how-safely-apply-open-positions : 3 réponse(s) JSON capturée(s) |
| Xanadu | pas de recette sur cette page ; essai des liens ['https://xanadu.ai/press/fcat-releases-new-research-with-xanadu-to-advance-practical-quantum-methods-for-data-a |
| General Fusion | pas de recette sur cette page ; essai des liens ['https://generalfusion.com/our-fusion-technology/20-years-of-results/'] |
| Nuclear Promise X | page https://www.npxinnovation.ca/careers : 19 réponse(s) JSON capturée(s) |
| Sanctuary AI | page https://www.sanctuary.ai/careers : 0 réponse(s) JSON capturée(s) |
| Vidyard | page https://www.vidyard.com/case-studies/video-drives-new-abm-opportunities/ : 3 réponse(s) JSON capturée(s) |
| Orano | pas de recette sur cette page ; essai des liens ['https://www.orano.group/jobs/fr', 'https://www.orano.group/jobs/fr/vous-etes'] |
| CEA | pas de recette sur cette page ; essai des liens ['https://www.emploi.cea.fr/offre-de-emploi/liste-toutes-offres.aspx?all=1&mode=list'] |
| TotalEnergies | pas de recette sur cette page ; essai des liens ['https://careers.totalenergies.com/en/find-out-about-our-jobs/find-your-own-path'] |
| Capgemini | pas de recette sur cette page ; essai des liens ['https://www.capgemini.com/fr-fr/carrieres/rejoignez-nous/nos-offres-demploi/'] |
| L'Oreal | pas de recette sur cette page ; essai des liens ['https://careers.loreal.com/fr/saved-jobs'] |
| LVMH | page https://www.lvmh.com/en/join-us : 0 réponse(s) JSON capturée(s) |
| Sanofi | pas de recette sur cette page ; essai des liens ['https://jobs.sanofi.com/de/jobsuche', 'https://jobs.sanofi.com/en/search_jobs'] |
| Schneider Electric | page https://www.se.com/fr/fr/about-us/careers/ : 78 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exceeded.) |
| Veolia | pas de recette sur cette page ; essai des liens ['https://jobs.veolia.com/es/saved-jobs'] |
| AXA | pas de recette sur cette page ; essai des liens ['https://recrutement.axa.fr/recherche-d%27offres'] |
| Air France | pas de recette sur cette page ; essai des liens ['https://recrutement.airfrance.com/offre-de-emploi/liste-toutes-offres.aspx?page=2&LCID=1036'] |
| Naval Group | page https://www.naval-group.com/fr/carrieres : 0 réponse(s) JSON capturée(s) |
| Technip Energies | page https://www.ten.com/careers : 6 réponse(s) JSON capturée(s) |
| Ubisoft | page https://www.ubisoft.com/en-us/company/careers/our-jobs/art : 13 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exceeded.) |
| Danone | page https://notifications.careers.danone.com/notifications/jobs?page=1 : 0 réponse(s) JSON capturée(s) |
| Andra | page https://www.andra.fr/recrutement : 1 réponse(s) JSON capturée(s) |
| ITER Organization | page https://www.iter.org/jobs : 0 réponse(s) JSON capturée(s) (page.goto: Timeout 45000ms exceeded.) |
| OVHcloud | page https://careers.ovhcloud.com/search/?createNewAlert=false&q=&locationsearch=&optionsFacetsDD_title=&optionsFacetsDD_customfield1=&optionsFacetsDD_city=&opt |
| Agicap | page https://agicap.com/fr/carrieres/ : 26 réponse(s) JSON capturée(s) |
| 360Learning | page https://careers.360learning.com/ : 6 réponse(s) JSON capturée(s) |
| Swile | page https://www.swile.co/careers : 1 réponse(s) JSON capturée(s) |
