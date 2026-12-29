"""Pays : noms français et anglais ↔ code ISO, et pays cités par le lieu d'une offre."""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable, Optional

# Une ligne par pays : code, puis ses noms (sans accents ni ponctuation).
_COUNTRIES = {
    "europe": """
        FR france
        BE belgique, belgium
        CH suisse, switzerland
        LU luxembourg
        MC monaco
        DE allemagne, germany, deutschland
        AT autriche, austria
        ES espagne, spain, espana
        PT portugal
        IT italie, italy, italia
        NL pays bas, netherlands, the netherlands, holland
        IE irlande, ireland
        GB royaume uni, united kingdom, uk, u k, great britain, england, angleterre, scotland, wales, northern ireland
        DK danemark, denmark
        SE suede, sweden
        NO norvege, norway
        FI finlande, finland
        IS islande, iceland
        PL pologne, poland
        CZ tchequie, republique tcheque, czech republic, czechia
        SK slovaquie, slovakia
        HU hongrie, hungary
        RO roumanie, romania
        BG bulgarie, bulgaria
        GR grece, greece
        HR croatie, croatia
        SI slovenie, slovenia
        RS serbie, serbia
        BA bosnie, bosnia, bosnia and herzegovina
        MK macedoine, north macedonia
        AL albanie, albania
        ME montenegro
        MD moldavie, moldova
        EE estonie, estonia
        LV lettonie, latvia
        LT lituanie, lithuania
        UA ukraine
        BY bielorussie, belarus
        RU russie, russia
        MT malte, malta
        CY chypre, cyprus
        TR turquie, turkey, turkiye""",
    "north america": """
        US etats unis, united states, united states of america, usa, us, u s, u s a
        CA canada
        MX mexique, mexico""",
    "latin america": """
        MX mexique, mexico
        BR bresil, brazil, brasil
        AR argentine, argentina
        CL chili, chile
        CO colombie, colombia
        PE perou, peru
        UY uruguay
        PY paraguay
        BO bolivie, bolivia
        EC equateur, ecuador
        VE venezuela
        CR costa rica
        PA panama
        GT guatemala
        SV el salvador
        HN honduras
        NI nicaragua
        DO republique dominicaine, dominican republic
        PR porto rico, puerto rico""",
    "asia pacific": """
        JP japon, japan
        KR coree du sud, south korea, korea
        CN chine, china
        HK hong kong
        TW taiwan
        SG singapour, singapore
        IN inde, india
        PK pakistan
        BD bangladesh
        LK sri lanka
        NP nepal
        TH thailande, thailand
        VN vietnam, viet nam
        MY malaisie, malaysia
        ID indonesie, indonesia
        PH philippines
        KH cambodge, cambodia
        KZ kazakhstan
        UZ ouzbekistan, uzbekistan
        AU australie, australia
        NZ nouvelle zelande, new zealand""",
    "middle east": """
        AE emirats arabes unis, united arab emirates, uae
        SA arabie saoudite, saudi arabia
        QA qatar
        KW koweit, kuwait
        BH bahrein, bahrain
        OM oman
        IL israel
        JO jordanie, jordan
        LB liban, lebanon
        IQ irak, iraq""",
    "africa": """
        MA maroc, morocco
        DZ algerie, algeria
        TN tunisie, tunisia
        EG egypte, egypt
        SN senegal
        CI cote d ivoire, ivory coast
        CM cameroun, cameroon
        NG nigeria
        GH ghana
        KE kenya
        ET ethiopie, ethiopia
        RW rwanda
        UG ouganda, uganda
        TZ tanzanie, tanzania
        ZA afrique du sud, south africa
        MG madagascar
        MU maurice, mauritius""",
}

# Villes et régions souvent citées sans leur pays.
_PLACES = {
    "FR": """ile de france, paris, la defense, nanterre, lyon, marseille, aix en provence, toulouse, bordeaux, nantes,
        rennes, lille, strasbourg, montpellier, grenoble, nice, sophia antipolis, toulon, rouen, nancy, orleans,
        clermont ferrand, brest, dijon, angers, reims, saint etienne, niort, la rochelle, annecy""",
    "CA": """alberta, british columbia, manitoba, new brunswick, newfoundland, nova scotia, ontario, quebec,
        saskatchewan, prince edward island, toronto, montreal, vancouver, ottawa, gatineau, calgary, edmonton, winnipeg,
        halifax, kitchener, waterloo, mississauga, markham, brampton, burnaby, regina, saskatoon""",
    "US": """alabama, alaska, arizona, arkansas, california, colorado, connecticut, delaware, florida, hawaii, idaho,
        illinois, indiana, iowa, kansas, kentucky, louisiana, maine, maryland, massachusetts, michigan, minnesota,
        mississippi, missouri, montana, nebraska, nevada, new hampshire, new jersey, new mexico, new york, north carolina,
        north dakota, ohio, oklahoma, oregon, pennsylvania, rhode island, south carolina, south dakota, tennessee, texas,
        utah, vermont, virginia, washington, west virginia, wisconsin, wyoming, san francisco, bay area, sf, nyc,
        los angeles, san diego, san jose, palo alto, mountain view, menlo park, santa clara, sunnyvale, cupertino,
        san mateo, redwood city, foster city, oakland, irvine, sacramento, seattle, bellevue, redmond, portland, denver,
        boulder, phoenix, salt lake city, las vegas, austin, dallas, houston, san antonio, chicago, detroit, minneapolis,
        st louis, kansas city, nashville, atlanta, miami, tampa, orlando, charlotte, raleigh, durham, arlington, mclean,
        reston, baltimore, philadelphia, pittsburgh, boston, brooklyn, new orleans""",
    "GB": "london, londres, manchester, edinburgh, glasgow, bristol, leeds, belfast, cardiff",
    "IE": "dublin, cork, galway",
    "DE": "berlin, munich, munchen, hamburg, frankfurt, cologne, koln, stuttgart, dusseldorf, leipzig",
    "CH": "zurich, geneve, geneva, lausanne, bale, basel, bern",
    "BE": "bruxelles, brussels, antwerp, anvers, gent",
    "NL": "amsterdam, rotterdam, eindhoven, utrecht, the hague",
    "ES": "madrid, barcelona, barcelone, valencia, malaga, sevilla, bilbao",
    "PT": "lisbon, lisbonne, lisboa, porto",
    "IT": "milan, milano, rome, roma, turin, torino, bologna",
    "AT": "vienna, wien",
    "DK": "copenhagen, copenhague, kobenhavn, aarhus",
    "SE": "stockholm, gothenburg, goteborg, malmo",
    "NO": "oslo, bergen, trondheim",
    "FI": "helsinki, espoo, tampere",
    "PL": "warsaw, varsovie, warszawa, krakow, cracow, cracovie, wroclaw, gdansk, poznan, lodz, katowice",
    "CZ": "prague, praha, brno",
    "HU": "budapest",
    "RO": "bucharest, bucarest, bucuresti, cluj, cluj napoca, iasi",
    "BG": "sofia",
    "GR": "athens, athenes",
    "RS": "belgrade",
    "EE": "tallinn",
    "LT": "vilnius",
    "LV": "riga",
    "UA": "kyiv, kiev, lviv",
    "TR": "istanbul, ankara",
    "IL": "tel aviv, jerusalem, haifa, herzliya",
    "AE": "dubai, abu dhabi",
    "SA": "riyadh, riyad, jeddah",
    "QA": "doha",
    "EG": "cairo, le caire",
    "MA": "casablanca, rabat",
    "NG": "lagos",
    "KE": "nairobi",
    "ZA": "cape town, johannesburg",
    "IN": """bangalore, bengaluru, karnataka, hyderabad, telangana, pune, mumbai, maharashtra, delhi, new delhi,
        gurgaon, gurugram, noida, chennai, kolkata""",
    "JP": "tokyo, osaka",
    "KR": "seoul",
    "CN": "beijing, pekin, shanghai, shenzhen, guangzhou, hangzhou",
    "TW": "taipei",
    "TH": "bangkok",
    "VN": "hanoi, ho chi minh, ho chi minh city",
    "MY": "kuala lumpur",
    "ID": "jakarta",
    "PH": "manila, makati, cebu",
    "AU": "sydney, melbourne, brisbane, perth, adelaide, canberra, new south wales, queensland",
    "NZ": "auckland, wellington, christchurch",
    "BR": "sao paulo, rio de janeiro, belo horizonte",
    "AR": "buenos aires",
    "CL": "santiago",
    "CO": "bogota, medellin",
    "PE": "lima",
    "MX": "mexico city, guadalajara, monterrey",
}

_STATES = """AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH
    OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC""".split()
_PROVINCES = "AB BC MB NB NL NS NT NU ON PE QC SK YT".split()
_ISO3 = {"USA": "US", "CAN": "CA", "FRA": "FR", "GBR": "GB", "DEU": "DE", "ESP": "ES", "ITA": "IT", "NLD": "NL",
         "BEL": "BE", "CHE": "CH", "IRL": "IE", "PRT": "PT", "POL": "PL", "ROU": "RO", "IND": "IN", "JPN": "JP",
         "AUS": "AU", "SGP": "SG", "MEX": "MX", "BRA": "BR", "ISR": "IL"}

WORLD = "*"


def _norm(name: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", name.casefold()) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", plain).strip()


def _names(text: str) -> list[str]:
    return [_norm(n) for n in text.split(",")]


COUNTRY_CODES: dict[str, str] = {}                 # « belgique » → BE
_groups: dict[str, frozenset] = {}                 # « europe » → tous ses codes
for _group, _table in _COUNTRIES.items():
    _rows = [line.split(None, 1) for line in _table.strip().splitlines()]
    _groups[_group] = frozenset(code for code, _ in _rows)
    COUNTRY_CODES |= {n: code for code, text in _rows for n in _names(text)}

# Nom de lieu → pays possibles.
_CITED: dict[str, frozenset] = {
    **{n: frozenset({code}) for code, text in _PLACES.items() for n in _names(text)},
    **{n: frozenset({code}) for n, code in COUNTRY_CODES.items()},
    "georgia": frozenset({"US", "GE"}), "georgie": frozenset({"US", "GE"}),
    **{n: codes for names, codes in (
        ("europe, european union, union europeenne, eu, ue, eea, eee, cet", _groups["europe"]),
        ("emea", _groups["europe"] | _groups["middle east"] | _groups["africa"]),
        ("middle east, moyen orient", _groups["middle east"]), ("mena", _groups["middle east"] | _groups["africa"]),
        ("africa, afrique", _groups["africa"]),
        ("dach", frozenset({"DE", "AT", "CH"})), ("benelux", frozenset({"BE", "NL", "LU"})),
        ("nordics", frozenset({"DK", "SE", "NO", "FI", "IS"})),
        ("north america, amerique du nord, namer", _groups["north america"]),
        ("latin america, south america, amerique latine, amerique du sud, latam", _groups["latin america"]),
        ("america, americas, amer, amerique, ameriques", _groups["north america"] | _groups["latin america"]),
        ("asia, asie, apac, asia pacific, asie pacifique, apj", _groups["asia pacific"]),
        ("global, globally, worldwide, monde, monde entier", frozenset({WORLD})),
    ) for n in _names(names)},
}
_LONGEST = max(len(n.split()) for n in _CITED)

# Abréviation → pays possibles : CA est la Californie ou le Canada, DE le Delaware ou l'Allemagne.
_ABBREVIATIONS: dict[str, set] = {**{code: {code} for g in _groups.values() for code in g},
                                  **{iso3: {code} for iso3, code in _ISO3.items()}, "UK": {"GB"}}
for _codes, _country in ((_STATES, "US"), (_PROVINCES, "CA")):
    for _code in _codes:
        _ABBREVIATIONS[_code] = _ABBREVIATIONS.get(_code, set()) | {_country}

_PARTS = re.compile(r"[,;|/()&:•\n]|\s[-–—]\s|\s(?:and|or|et|ou)\s", re.I)
_NOT_A_PLACE = re.compile(r"\b(?:remote|t[ée]l[ée]travail|home|hybrid|only|employee|friendly|based)\b", re.I)


def country_code(name: str) -> Optional[str]:
    name = name.strip()
    if re.fullmatch(r"[A-Z]{2}", name):
        return "GB" if name == "UK" else name
    return COUNTRY_CODES.get(_norm(name))


def country_names(name: str) -> list[str]:
    """Écritures connues d'un pays : « États-Unis » → etats unis, united states, usa, us…
    Les codes à deux lettres n'en font pas partie (« CA » est aussi la Californie)."""
    code = country_code(name)
    names = [n for n, c in COUNTRY_CODES.items() if c == code] if code else []
    return names or [_norm(name)]


def _abbreviations(location: str) -> list[set]:
    """« Remote - TX », « US-Remote », « Plano TX 75024 » : abréviations seules ou en fin de
    morceau. Pas celles qui sont des mots d'un lieu en majuscules (« VAL DE MARNE »)."""
    found = []
    for part in _PARTS.split(location):
        part = _NOT_A_PLACE.sub(" ", part).strip(" -–—.*")
        last = re.search(r"(?:^|\s)([A-Z]{2,3})(?:\s\d{5})?$", part)
        if last and last.group(1) in _ABBREVIATIONS and (part != part.upper() or part.split()[0] == last.group(1)):
            found.append(_ABBREVIATIONS[last.group(1)])
    return found


def cited_countries(location: str) -> set[str]:
    """Pays cités par un lieu, directement ou par une ville, un État, une région du monde :
    « Remote - EMEA » → FR, DE… ; « San Francisco, CA » → US ; « Remote » → aucun."""
    words, found, i = _norm(location).split(), [], 0
    while i < len(words):
        for n in range(_LONGEST, 0, -1):               # « new mexico » avant « mexico »
            codes = _CITED.get(" ".join(words[i:i + n]))
            if codes:
                found.append(codes)
                break
        i += n
    found += _abbreviations(location)
    sure = {next(iter(codes)) for codes in found if len(codes) == 1}
    # un nom ambigu désigne le pays déjà cité, s'il y en a un : « San Francisco, CA » n'est pas au Canada
    return sure.union(*(codes for codes in found if not codes & sure))


def elsewhere(location: str, countries: Iterable[str]) -> bool:
    """Le lieu est-il à coup sûr hors de ces pays ? Dans le doute (« Remote », ville
    inconnue, pays mal compris), non."""
    wanted = [{country_code(c)} if country_code(c) else cited_countries(c) for c in countries]
    if not wanted or not all(wanted):
        return False
    cited = cited_countries(location)
    return bool(cited) and WORLD not in cited and not cited & set().union(*wanted)
