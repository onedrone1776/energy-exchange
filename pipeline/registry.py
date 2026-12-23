"""Build the world data center registry from open sources.

    python -m pipeline.registry

Writes data/registry/datacenters.csv (one row per facility or project, each
with its source, source URL and licence) and data/registry/summary.json.

Sources, all free and public:

* OpenStreetMap, through the Overpass API. Licence: ODbL 1.0. Commercial use
  is allowed, but a database derived from OSM that is made public must also
  be offered under the ODbL, and OSM must be credited.
* Wikidata, through its SPARQL endpoint. Licence: CC0 (no conditions).
* Epoch AI, Frontier Data Centers hub. Licence: Creative Commons Attribution
  (credit Epoch AI). Addresses are placed on the map with OSM Nominatim,
  whose results are also ODbL.
* Data Landscapers, Africa data centres. Licence: CC BY 4.0. Facilities across
  Africa with a status and the source links behind each row.
* Data Center Atlas (kiankyars), sites worldwide with a dated source for each
  status. Licence: CC BY 4.0 for the compiled data; some locations come from
  OpenStreetMap (ODbL). Locations taken from Google Maps or closed directories
  are left out.
* Compute Atlas survey of the United States, as republished with corrections by
  SueDataCenters.org. Licence: CC BY 4.0. Only projects that are not operating
  yet, or were cancelled, are used: OpenStreetMap already covers operating US
  sites, and a second list of them would mostly add duplicates.
* data/registry/curated.csv: projects added by hand, each with a public
  source (news report, planning record or company statement). Used for
  cancelled and proposed projects that the open datasets do not record.

Country and region come from Natural Earth admin-0 boundaries (public domain).

Nothing here invents an operator, capacity or date: a field is blank when the
source leaves it blank.

The script needs network access to the hosts above, so it runs in GitHub
Actions (registry.yml); the sandbox it was written in cannot reach them.
"""
import csv
import io
import json
import math
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data" / "registry"
OUT_CSV = OUT_DIR / "datacenters.csv"
OUT_SUMMARY = OUT_DIR / "summary.json"
CURATED = OUT_DIR / "curated.csv"
GEOCODE_CACHE = OUT_DIR / "geocode_cache.json"

UA = {"User-Agent": "datacenter-registry-builder/1.0 (open data research; python-requests)"}

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
WIKIDATA_SPARQL = "https://query.wikidata.org/sparql"
EPOCH_SITES = "https://epoch.ai/data/data_centers/data_centers.csv"
EPOCH_TIMELINES = "https://epoch.ai/data/data_centers/data_center_timelines.csv"
EPOCH_PAGE = "https://epoch.ai/data/data-centers"
AFRICA_PAGE = "https://corpus.data-landscapers.io/datasets/data-centres/"
AFRICA_FALLBACK = AFRICA_PAGE + "data-centres-2026-12-20.csv"
DCATLAS_PAGE = "https://kiankyars.github.io/datacenter-atlas/"
DCATLAS_FILES = DCATLAS_PAGE + "downloads/latest/"
COMPUTE_PAGE = "https://suedatacenters.org/data-centers/data"
COMPUTE_CSV = "https://suedatacenters.org/data-centers.csv"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
NATURAL_EARTH = "https://naciscdn.org/naturalearth/50m/cultural/ne_50m_admin_0_countries.zip"

STATUSES = ["operating", "under_construction", "planned", "proposed", "cancelled", "decommissioned"]
STATUS_LABELS = {
    "operating": "Operating",
    "under_construction": "Under construction",
    "planned": "Planned",
    "proposed": "Proposed or feasibility",
    "cancelled": "Cancelled",
    "decommissioned": "Past (closed or demolished)",
}

LICENCES = {
    "osm": "ODbL 1.0 (OpenStreetMap contributors)",
    "wikidata": "CC0 1.0",
    "epoch": "CC BY (Epoch AI)",
    "africa": "CC BY 4.0 (Data Landscapers)",
    "dcatlas": "CC BY 4.0 (Data Center Atlas)",
    "compute": "CC BY 4.0 (Compute Atlas; SueDataCenters.org)",
}

OSM_LOCATION = "; location ODbL 1.0 (OpenStreetMap contributors)"

COLUMNS = [
    "id", "name", "operator", "status", "status_detail", "status_date",
    "lat", "lon", "location_precision", "country", "country_code", "region",
    "it_mw", "power_mw", "capacity_basis", "address",
    "source", "source_id", "source_url", "licence", "other_sources",
]

# ---------------------------------------------------------------- helpers


def clean(v):
    if v is None:
        return ""
    v = str(v).strip()
    return "" if v.lower() in ("nan", "none") else v


def num(v):
    try:
        f = float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def parse_date(v):
    """Leading year, year-month or full date in a string -> date, else None."""
    m = re.match(r"\s*\+?(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", clean(v))
    if not m:
        return None
    y, mo, d = int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1)
    try:
        return date(y, max(1, mo), max(1, d))
    except ValueError:
        return date(y, 1, 1)


def haversine_m(a_lat, a_lon, b_lat, b_lon):
    r = 6371000.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def norm_name(s):
    return re.sub(r"[^a-z0-9]+", "", clean(s).lower())


# ---------------------------------------------------------------- OpenStreetMap

DC = "^data[ _]?cent(er|re)$"
OSM_KEYS = [
    "telecom", "building", "construction", "construction:telecom", "construction:building",
    "proposed", "proposed:telecom", "proposed:building", "planned:telecom", "planned:building",
    "disused:telecom", "disused:building", "abandoned:telecom", "abandoned:building",
    "was:telecom", "was:building", "demolished:building", "demolished:telecom",
    "razed:building", "removed:telecom", "removed:building",
]
# Exact values use Overpass's tag index; a regex over "building" would scan the planet.
OVERPASS_QUERY = "[out:json][timeout:900][maxsize:1073741824];\n(\n" + "".join(
    f'  nwr["{k}"="{v}"];\n' for k in OSM_KEYS for v in ("data_center", "data_centre")
) + ");\nout center tags;"

_DC_RE = re.compile(DC, re.I)


def osm_status(tags, today=None):
    """OSM tags -> (status, detail). Uses lifecycle prefixes and dates."""
    today = today or date.today()

    def has(prefixes):
        return any(_DC_RE.match(tags.get(f"{p}:{k}", "")) for p in prefixes for k in ("telecom", "building"))

    if has(["demolished", "razed", "removed"]):
        return "decommissioned", "demolished or removed (OSM lifecycle tag)"
    if has(["abandoned", "disused", "was"]):
        return "decommissioned", "disused or abandoned (OSM lifecycle tag)"
    end = parse_date(tags.get("end_date"))
    if end and end <= today:
        return "decommissioned", f"end_date {tags['end_date']}"
    if has(["construction"]) or _DC_RE.match(tags.get("construction", "")) or tags.get("building") == "construction":
        return "under_construction", "under construction (OSM)"
    if has(["proposed"]) or _DC_RE.match(tags.get("proposed", "")):
        return "proposed", "proposed (OSM)"
    if has(["planned"]):
        return "planned", "planned (OSM)"
    opening = parse_date(tags.get("opening_date") or tags.get("start_date"))
    if opening and opening > today:
        return "planned", f"opening date {opening.isoformat()}"
    return "operating", "mapped as a data center in OSM"


def osm_capacity(tags):
    """Only explicit tags, never a guess."""
    for k in ("data_center:it_power", "it_power", "power:capacity", "capacity:power"):
        v = tags.get(k, "")
        m = re.match(r"\s*([\d.]+)\s*(MW|kW|GW)?", v, re.I)
        if m:
            val = float(m.group(1)) * {"kw": 0.001, "gw": 1000}.get((m.group(2) or "MW").lower(), 1)
            return round(val, 3), f"OSM tag {k}"
    return None, ""


def osm_records(elements, today=None):
    out = []
    for e in elements:
        tags = e.get("tags", {})
        if "lat" in e:
            lat, lon = e["lat"], e["lon"]
        elif "center" in e:
            lat, lon = e["center"]["lat"], e["center"]["lon"]
        else:
            continue
        status, detail = osm_status(tags, today)
        it_mw, basis = osm_capacity(tags)
        status_date = tags.get("end_date") if status == "decommissioned" else tags.get("start_date") or tags.get("opening_date", "")
        addr = ", ".join(x for x in [
            " ".join(x for x in [tags.get("addr:housenumber", ""), tags.get("addr:street", "")] if x),
            tags.get("addr:city", ""), tags.get("addr:country", "")] if x)
        out.append({
            "name": tags.get("name") or tags.get("name:en") or "",
            "operator": tags.get("operator") or tags.get("owner") or "",
            "status": status, "status_detail": detail, "status_date": clean(status_date),
            "lat": lat, "lon": lon,
            "location_precision": "building" if e["type"] != "node" else "point",
            "it_mw": it_mw, "power_mw": None, "capacity_basis": basis, "address": addr,
            "source": "osm", "source_id": f"{e['type']}/{e['id']}",
            "source_url": f"https://www.openstreetmap.org/{e['type']}/{e['id']}",
            "licence": LICENCES["osm"],
            "_osm_type": e["type"],
        })
    return out


def dedupe_osm(recs):
    """A campus area and its buildings are often all tagged: keep one feature per
    name+operator within 300 m, preferring the larger (way/relation) feature."""
    order = {"relation": 0, "way": 1, "node": 2}
    recs = sorted(recs, key=lambda r: order.get(r["_osm_type"], 3))
    kept, cells = [], {}
    for r in recs:
        key = (norm_name(r["name"]), norm_name(r["operator"]), r["status"])
        cell = (round(r["lat"] * 100), round(r["lon"] * 100))
        dup = False
        if key[0] or key[1]:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for k in cells.get((cell[0] + dx, cell[1] + dy), []):
                        if (norm_name(k["name"]), norm_name(k["operator"]), k["status"]) == key and \
                                haversine_m(r["lat"], r["lon"], k["lat"], k["lon"]) < 300:
                            dup = True
                            break
        if not dup:
            kept.append(r)
            cells.setdefault(cell, []).append(r)
    return kept


def fetch_osm():
    last = None
    for url in OVERPASS_URLS:
        try:
            r = requests.post(url, data={"data": OVERPASS_QUERY}, headers=UA, timeout=1000)
            r.raise_for_status()
            return r.json().get("elements", [])
        except Exception as e:  # noqa: BLE001
            last = e
            print(f"Overpass {url} failed: {e}", file=sys.stderr)
    raise RuntimeError(f"all Overpass servers failed: {last}")


# ---------------------------------------------------------------- Wikidata

WIKIDATA_QUERY = """
SELECT ?item ?itemLabel ?coord ?operatorLabel ?ownerLabel ?inception ?opening ?dissolved ?closure ?useLabel WHERE {
  ?item wdt:P31/wdt:P279* wd:Q671224 ;
        wdt:P625 ?coord .
  OPTIONAL { ?item wdt:P137 ?operator . }
  OPTIONAL { ?item wdt:P127 ?owner . }
  OPTIONAL { ?item wdt:P571 ?inception . }
  OPTIONAL { ?item wdt:P1619 ?opening . }
  OPTIONAL { ?item wdt:P576 ?dissolved . }
  OPTIONAL { ?item wdt:P3999 ?closure . }
  OPTIONAL { ?item wdt:P5817 ?use . }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul,de,fr,es,nl". }
}
"""


def wikidata_status(use_label, opening, dissolved, closure, today=None):
    today = today or date.today()
    u = clean(use_label).lower()
    end = parse_date(dissolved) or parse_date(closure)
    if end and end <= today:
        return "decommissioned", f"closed {end.isoformat()} (Wikidata)", end.isoformat()
    for words, status in [
        (("demolish", "closed", "abandon", "disused", "out of service", "decommission", "former"), "decommissioned"),
        (("cancel",), "cancelled"),
        (("under construction", "construction"), "under_construction"),
        (("proposed",), "proposed"),
        (("planned", "projected"), "planned"),
    ]:
        if any(w in u for w in words):
            return status, f"state of use: {u} (Wikidata)", ""
    start = parse_date(opening)
    if start and start > today:
        return "planned", f"opening {start.isoformat()} (Wikidata)", start.isoformat()
    return "operating", "data center item in Wikidata", ""


_POINT = re.compile(r"Point\(\s*([-\d.eE]+)\s+([-\d.eE]+)\s*\)")


def wikidata_records(bindings, today=None):
    by_item = {}
    for b in bindings:
        g = lambda k: b.get(k, {}).get("value", "")  # noqa: E731
        m = _POINT.search(g("coord"))
        if not m:
            continue
        qid = g("item").rsplit("/", 1)[-1]
        label = g("itemLabel")
        rec = by_item.setdefault(qid, {
            "name": "" if re.fullmatch(r"Q\d+", label) else label,
            "lon": float(m.group(1)), "lat": float(m.group(2)),
            "operators": set(), "opening": "", "dissolved": "", "closure": "", "use": "", "inception": "",
        })
        for k, field in (("operatorLabel", "operators"), ("ownerLabel", "operators")):
            v = g(k)
            if v and not re.fullmatch(r"Q\d+", v):
                rec[field].add(v)
        for k, field in (("opening", "opening"), ("dissolved", "dissolved"), ("closure", "closure"),
                         ("useLabel", "use"), ("inception", "inception")):
            if g(k) and not rec[field]:
                rec[field] = g(k)
    out = []
    for qid, r in by_item.items():
        status, detail, sdate = wikidata_status(r["use"], r["opening"] or r["inception"], r["dissolved"], r["closure"], today)
        if not sdate and status == "operating":
            d = parse_date(r["opening"] or r["inception"])
            sdate = d.isoformat() if d else ""
        out.append({
            "name": r["name"], "operator": "; ".join(sorted(r["operators"])),
            "status": status, "status_detail": detail, "status_date": sdate,
            "lat": r["lat"], "lon": r["lon"], "location_precision": "point",
            "it_mw": None, "power_mw": None, "capacity_basis": "", "address": "",
            "source": "wikidata", "source_id": qid,
            "source_url": f"https://www.wikidata.org/wiki/{qid}", "licence": LICENCES["wikidata"],
        })
    return out


def fetch_wikidata():
    r = requests.get(WIKIDATA_SPARQL, params={"query": WIKIDATA_QUERY, "format": "json"},
                     headers={**UA, "Accept": "application/sparql-results+json"}, timeout=300)
    r.raise_for_status()
    return r.json()["results"]["bindings"]


# ---------------------------------------------------------------- Epoch AI


def epoch_status(timeline_rows, today=None):
    """timeline rows for one data center: dicts with Date, Construction status,
    Power (MW), IT power (MW). Observed rows are those dated today or earlier;
    later rows are Epoch's projections."""
    today = today or date.today()
    rows = sorted((r for r in timeline_rows if parse_date(r.get("Date"))), key=lambda r: parse_date(r["Date"]))
    observed = [r for r in rows if parse_date(r["Date"]) <= today]
    text = " ".join(clean(r.get("Construction status")) for r in rows).lower()
    if re.search(r"\bcancel(l)?ed\b|\babandoned\b|\bscrapped\b", text):
        return "cancelled", "Epoch AI notes the project as cancelled or abandoned", rows[-1]["Date"] if rows else ""
    if observed:
        last = observed[-1]
        if (num(last.get("Power (MW)")) or 0) > 0 or (num(last.get("IT power (MW)")) or 0) > 0:
            return "operating", "operational capacity observed by Epoch AI (may still be expanding)", last["Date"]
        return "under_construction", clean(last.get("Construction status"))[:200] or "construction observed by Epoch AI", last["Date"]
    if rows:
        return "planned", "only projected milestones in Epoch AI timeline", rows[0]["Date"]
    return "planned", "listed by Epoch AI, no timeline", ""


def untag(v):
    """Epoch marks some values with a confidence tag, e.g. 'Meta #confident'."""
    return re.sub(r"\s*#\w+", "", clean(v)).strip()


def epoch_records(sites, timelines, geocode, today=None):
    by_dc = {}
    for t in timelines:
        by_dc.setdefault(clean(t.get("Data center")), []).append(t)
    out = []
    for s in sites:
        name = clean(s.get("Name"))
        if not name:
            continue
        status, detail, sdate = epoch_status(by_dc.get(name, []), today)
        addr = untag(s.get("Address"))
        country = untag(s.get("Country"))
        lat = num(s.get("Latitude")) if "Latitude" in s else None
        lon = num(s.get("Longitude")) if "Longitude" in s else None
        precision = "point"
        if lat is None or lon is None:
            hit = geocode(addr, country)
            if not hit:
                print(f"Epoch: could not place {name!r} ({addr}, {country})", file=sys.stderr)
                continue
            lat, lon, precision = hit
        power = num(s.get("Current power (MW)"))
        out.append({
            "name": name, "operator": untag(s.get("Owner")),
            "status": status, "status_detail": detail, "status_date": clean(sdate),
            "lat": lat, "lon": lon, "location_precision": precision,
            "it_mw": None, "power_mw": round(power, 1) if power else None,
            "capacity_basis": "Epoch AI current power estimate (facility MW)" if power else "",
            "address": ", ".join(x for x in [addr, country] if x),
            "source": "epoch", "source_id": name,
            "source_url": EPOCH_PAGE, "licence": LICENCES["epoch"],
        })
    return out


def read_csv_url(url):
    r = requests.get(url, headers=UA, timeout=120)
    r.raise_for_status()
    return list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))


ALIASES = {"united states": "US", "usa": "US", "uk": "GB", "south korea": "KR", "russia": "RU",
           "taiwan": "TW", "vietnam": "VN", "czech republic": "CZ", "uae": "AE", "hong kong": "HK"}


def address_queries(address, country):
    """Nominatim queries to try for one address, most precise first. Plus codes
    and a repeated country name make Nominatim return nothing, so drop them."""
    parts = [p.strip() for p in re.split(r",", address) if p.strip()]
    parts = [p for p in parts if not re.fullmatch(r"[A-Z0-9]{4}\+[A-Z0-9]{2,3}", p.split(" ")[0])
             or len(p.split(" ")) > 1]
    parts = [re.sub(r"^[A-Z0-9]{4}\+[A-Z0-9]{2,3}\s+", "", p) for p in parts]
    c = clean(country).lower()
    parts = [p for p in parts if p.lower() not in (c, "usa", "us", "united states")]
    out = []
    for i in range(len(parts)):
        q = ", ".join(parts[i:])
        if q and q not in out and not re.fullmatch(r"[\d\s-]+", q):
            out.append(q)
    return out


class Geocoder:
    """OSM Nominatim, at most one request a second, cached between runs. Each
    search is limited to the record's stated country, so a vague address cannot
    land in another country."""

    def __init__(self, iso2_by_name, path=GEOCODE_CACHE):
        self.path = path
        self.iso2 = iso2_by_name
        self.cache = json.loads(path.read_text()) if path.exists() else {}
        self.last = 0.0

    def _query(self, q, cc):
        key = f"{q}|{cc}"
        if key in self.cache:
            return self.cache[key]
        wait = 1.1 - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
        params = {"q": q, "format": "jsonv2", "limit": 1}
        if cc:
            params["countrycodes"] = cc.lower()
        try:
            r = requests.get(NOMINATIM, params=params, headers=UA, timeout=60)
            r.raise_for_status()
            js = r.json()
        except Exception as e:  # noqa: BLE001
            print(f"Nominatim failed for {q!r}: {e}", file=sys.stderr)
            return None
        hit = [float(js[0]["lat"]), float(js[0]["lon"])] if js else None
        self.cache[key] = hit
        return hit

    def __call__(self, address, country):
        cc = self.iso2.get(clean(country).lower()) or ALIASES.get(clean(country).lower(), "")
        if not cc:
            print(f"Geocoder: no country code for {country!r}, skipping", file=sys.stderr)
            return None
        for i, q in enumerate(address_queries(address, country)):
            hit = self._query(q, cc)
            if hit:
                return hit[0], hit[1], "address" if i == 0 else "town"
        return None

    def save(self):
        self.path.write_text(json.dumps(self.cache, indent=1, sort_keys=True) + "\n")


# ---------------------------------------------------------------- Data Landscapers (Africa)

AFRICA_STATUS = {
    "operational": ("operating", "operational"),
    "under construction": ("under_construction", "under construction"),
    "planned": ("planned", "planned"),
    "on hold": ("proposed", "on hold: paused by its sponsors"),
    "decommissioned": ("decommissioned", "decommissioned"),
}


def first_url(v):
    """First web link in a list separated by semicolons, pipes or spaces."""
    m = re.search(r"https?://[^\s;|]+", clean(v))
    return m.group(0).rstrip(",") if m else ""


def parse_latlon(v):
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*[,; ]\s*(-?\d+(?:\.\d+)?)", clean(v))
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    return (lat, lon) if abs(lat) <= 90 and abs(lon) <= 180 else None


def africa_town(city):
    """'Johannesburg (Alberton)' -> 'Johannesburg'; blank when the source gives no place."""
    town = re.split(r"[(;]", clean(city))[0].strip()
    return "" if town.lower().startswith(("not ", "unknown")) else town


def africa_records(rows, geocode, in_country=lambda lat, lon, iso3: True):
    """in_country guards against coordinate slips in the source, such as a missing
    or extra minus sign that puts a Luanda facility in the Atlantic."""
    out = []
    for r in rows:
        status = AFRICA_STATUS.get(clean(r.get("operational_status")).lower())
        if not status:  # "Unknown": the source could not establish a status
            continue
        city, iso3 = clean(r.get("city")), clean(r.get("country"))
        at = parse_latlon(r.get("gps_coordinates"))
        if at and not in_country(*at, iso3):
            at = next((p for p in ((at[0], -at[1]), (-at[0], at[1])) if in_country(*p, iso3)), None)
            print(f"Africa: {r.get('facility_name')!r} lies outside {iso3}, " + ("sign corrected" if at else "using its town"), file=sys.stderr)
        if at:
            lat, lon = at
            precision = "town" if "approx" in clean(r.get("comments")).lower() else "point"
        else:
            hit = geocode(africa_town(city), iso3) if africa_town(city) else None
            if not hit:
                print(f"Africa: could not place {r.get('facility_name')!r} ({city}, {iso3})", file=sys.stderr)
                continue
            lat, lon, precision = hit[0], hit[1], "town"
        it_mw = num(r.get("it_capacity_mw"))
        year = re.match(r"\d{4}", clean(r.get("year_operational")))
        checked = clean(r.get("last_verified")) or clean(r.get("last_updated"))
        out.append({
            "name": clean(r.get("facility_name")), "operator": clean(r.get("operator_name")),
            "status": status[0], "status_detail": f"{status[1]} (Data Landscapers, checked {checked})",
            "status_date": year.group(0) if year and status[0] != "decommissioned" else "",
            "lat": lat, "lon": lon, "location_precision": precision,
            "it_mw": it_mw or None, "power_mw": None,
            "capacity_basis": "IT capacity (Data Landscapers)" if it_mw else "",
            "address": ", ".join(x for x in [city, clean(r.get("country_name"))] if x),
            "source": "africa", "source_id": clean(r.get("facility_id")),
            "source_url": first_url(r.get("source_urls")) or AFRICA_PAGE, "licence": LICENCES["africa"],
        })
    return out


def latest_africa_url(page_html):
    """Each edition is a new dated file: take the newest one linked on the page."""
    found = re.findall(r"data-centres-(\d{4}-\d{2}-\d{2})\.csv", page_html)
    return f"{AFRICA_PAGE}data-centres-{max(found)}.csv" if found else AFRICA_FALLBACK


def fetch_africa():
    r = requests.get(AFRICA_PAGE, headers=UA, timeout=120)
    return read_csv_url(latest_africa_url(r.text if r.ok else ""))


# ---------------------------------------------------------------- Data Center Atlas

# Atlas status -> registry status, most advanced first. A site takes the status
# of its most advanced project, so a cancelled expansion does not mark a working
# campus as cancelled.
DCATLAS_STATUS = {
    "operational": "operating", "partially_operational": "operating", "expansion": "operating",
    "completed": "under_construction", "commissioning": "under_construction", "mep_electrical": "under_construction",
    "shell": "under_construction", "foundations": "under_construction", "civil_works": "under_construction",
    "under_construction": "under_construction", "clearing": "under_construction", "site_preparation": "under_construction",
    "permitted": "planned", "site_control": "planned", "permitting": "proposed", "announced": "proposed",
    "proposed": "proposed", "candidate": "proposed", "lead": "proposed", "paused": "proposed",
    "cancelled": "cancelled", "repurposed": "decommissioned", "decommissioned": "decommissioned", "demolished": "decommissioned",
}
_DCATLAS_RANK = {s: i for i, s in enumerate(DCATLAS_STATUS)}
# Coordinates copied from services whose terms do not allow reuse are not used.
CLOSED_LOCATION_HOSTS = ("google.", "goo.gl", "peeringdb.com", "datacentermap.com", "baxtel.com")


def dcatlas_capacity(project):
    """(it_mw, power_mw, basis) from figures the atlas marks as reported, else blanks."""
    try:
        obs = json.loads(clean(project.get("power_observations_json")) or "[]")
    except ValueError:
        return None, None, ""
    built = DCATLAS_STATUS[clean(project["last_observed_physical_status"])] == "operating"
    stages = ("operational", "energized", "installed") if built else ("planned", "design", "contracted")
    for metric, label in (("critical_it_mw", "IT"), ("gross_facility_mw", "facility")):
        got = [o for o in obs if o.get("metric") == metric and o.get("method") == "reported"
               and o.get("stage") in stages and num(o.get("base"))]
        if got:
            o = max(got, key=lambda x: clean(x.get("as_of_date")))
            mw = round(num(o["base"]), 2)
            basis = f"reported {o['stage']} {label} capacity (Data Center Atlas)"
            return (mw, None, basis) if label == "IT" else (None, mw, basis)
    return None, None, ""


def dcatlas_records(projects, sites=()):
    names = {clean(s.get("site_id")): clean(s.get("name")) for s in sites}
    by_site = {}
    for p in projects:
        if clean(p.get("last_observed_physical_status")) in DCATLAS_STATUS:
            by_site.setdefault(clean(p.get("site_id")), []).append(p)
    out, closed = [], 0
    for site_id, ps in by_site.items():
        p = min(ps, key=lambda x: _DCATLAS_RANK[clean(x["last_observed_physical_status"])])
        lat, lon = num(p.get("latitude")), num(p.get("longitude"))
        host = re.sub(r"^https?://([^/]+).*", r"\1", clean(p.get("geometry_source_url"))).lower()
        if any(h in host for h in CLOSED_LOCATION_HOSTS):
            closed += 1
            continue
        if lat is None or lon is None:
            continue
        raw, scope = clean(p["last_observed_physical_status"]), clean(p.get("geometry_use_scope"))
        if scope in ("official_boundary", "campus_locator", "project_locator", "reviewed_site_locator"):
            precision = "point"
        else:
            precision = "region" if scope in ("admin1_context", "admin2_context") else "town"
        # A figure for one phase is not the capacity of a site with several.
        it_mw, power_mw, basis = dcatlas_capacity(p) if len(ps) == 1 else (None, None, "")
        out.append({
            "name": names.get(site_id) or clean(p.get("name")),
            "operator": clean(p.get("operator")) or clean(p.get("owner")),
            "status": DCATLAS_STATUS[raw],
            "status_detail": f"{raw.replace('_', ' ')} (Data Center Atlas)", "status_date": clean(p.get("status_as_of")),
            "lat": lat, "lon": lon, "location_precision": precision,
            "it_mw": it_mw, "power_mw": power_mw, "capacity_basis": basis, "address": clean(p.get("country")),
            "source": "dcatlas", "source_id": site_id,
            "source_url": first_url(p.get("status_source_url")) or f"{DCATLAS_PAGE}sites/{site_id}/",
            "licence": LICENCES["dcatlas"] + (OSM_LOCATION if "openstreetmap" in host else ""),
        })
    if closed:
        print(f"Data Center Atlas: skipped {closed} sites located from Google Maps or a closed directory", file=sys.stderr)
    return out


# ---------------------------------------------------------------- Compute Atlas (United States)

COMPUTE_STATUS = {
    "proposed": ("proposed", "proposed"),
    "permitted": ("planned", "permitted"),
    "under_construction": ("under_construction", "under construction"),
    "cancelled": ("cancelled", "cancelled, withdrawn or rejected"),
}


def compute_records(rows):
    out = []
    for r in rows:
        status = COMPUTE_STATUS.get(clean(r.get("status")))
        lat, lon = num(r.get("latitude")), num(r.get("longitude"))
        if not status or lat is None or lon is None or clean(r.get("facility_type")) != "data_center" \
                or clean(r.get("source_confidence")) == "rumored":
            continue
        mw, reception, announced = num(r.get("capacity_mw_planned")), clean(r.get("community_reception")), clean(r.get("announced_date"))
        detail = [status[1]] + ([f"announced {announced}"] if announced else []) + ([f"local reception: {reception}"] if reception else [])
        out.append({
            "name": clean(r.get("name")), "operator": clean(r.get("operator")),
            # The file dates the last edit of a record, not its change of status, so status_date stays blank.
            "status": status[0], "status_detail": "; ".join(detail) + " (Compute Atlas)", "status_date": "",
            "lat": lat, "lon": lon,
            "location_precision": "point" if clean(r.get("coordinate_precision")) in ("exact", "address") else "town",
            "it_mw": None, "power_mw": mw or None,
            "capacity_basis": "planned capacity, basis not stated (Compute Atlas)" if mw else "",
            "address": ", ".join(x for x in [clean(r.get("city")), clean(r.get("state")), "United States"] if x),
            "source": "compute", "source_id": clean(r.get("id")),
            "source_url": first_url(r.get("profile_url")) or COMPUTE_PAGE, "licence": LICENCES["compute"],
        })
    return out


# ---------------------------------------------------------------- curated


def curated_records(path=CURATED):
    if not path.exists():
        return []
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if not clean(r.get("source_url")):
                raise ValueError(f"curated record {r.get('name')!r} has no source_url")
            if r["status"] not in STATUSES:
                raise ValueError(f"curated record {r.get('name')!r} has unknown status {r['status']!r}")
            out.append({
                "name": clean(r["name"]), "operator": clean(r.get("operator")),
                "status": r["status"], "status_detail": clean(r.get("status_detail")),
                "status_date": clean(r.get("status_date")),
                "lat": float(r["lat"]), "lon": float(r["lon"]),
                "location_precision": clean(r.get("location_precision")) or "town",
                "it_mw": num(r.get("it_mw")), "power_mw": num(r.get("power_mw")),
                "capacity_basis": clean(r.get("capacity_basis")), "address": clean(r.get("address")),
                "source": "curated", "source_id": clean(r.get("id")),
                "source_url": clean(r["source_url"]), "licence": "Facts from cited public source",
            })
    return out


# ---------------------------------------------------------------- merge and place


PRIORITY = {"curated": 0, "epoch": 1, "africa": 2, "compute": 3, "dcatlas": 4, "wikidata": 5, "osm": 6}

GENERIC_WORDS = set("""data center centre centers centres campus campuses the and for datacenter datacentre datacenters
datacentres dc llc inc ltd limited project proposed planned phase building site park hyperscale facility technology tech
digital cloud group company corporation corp holdings national international global services service web solutions systems
network networks telecom communications industrial business development city new north south east west northern southern
road street avenue drive unit partners infrastructure america africa europe asia expansion""".split())
# Written differently in different sources, or made only of generic words.
ALIAS_WORDS = [(r"\bdigital realty\b", "digitalrealty"), (r"\b(amazon web services|aws)\b", "amazon"), (r"\bfacebook\b", "meta"),
               (r"\bafrica data cent(re|er)s\b", "africadatacentres"), (r"\bdata ?4\b", "datafour")]
EXACT_PRECISION = ("building", "point", "address")
NOT_BUILT = ("planned", "proposed", "cancelled")


def distinctive(text):
    """(words that identify a company or project, site codes such as jnb1 or dc2)"""
    text = clean(text).lower()
    for pattern, word in ALIAS_WORDS:
        text = re.sub(pattern, word, text)
    words = set(re.findall(r"\w{2,}", text))
    codes = {w for w in words if re.fullmatch(r"[^\W\d_]{1,5}\d{1,3}", w)}
    codes |= {a + n for a, n in re.findall(r"\b([a-z]{2,4})[ -](\d{1,2})\b", text)}
    return {w for w in words if len(w) > 2 and not re.search(r"\d", w)} - GENERIC_WORDS, codes


def same_project(a, b, exact=True):
    """Do two nearby records describe one facility? Site codes must not contradict
    each other, the operators must match when both are named, and a shared place
    name is not enough. Records placed only at town level need two shared words, or
    the same status and one name contained in the other."""
    (na, ca), (nb, cb) = distinctive(a["name"]), distinctive(b["name"])
    if ca and cb and not ca & cb:
        return False
    oa, ob = distinctive(a["operator"])[0], distinctive(b["operator"])[0]
    if oa and ob and not (oa & ob or oa & nb or ob & na):
        return False
    wa, wb = na | oa, nb | ob
    places = set(re.findall(r"\w{3,}", (a["address"] + " " + b["address"]).lower()))
    wa, wb = wa - places, wb - places
    shared = wa & wb
    if exact:
        return bool(shared)
    if a["status"] != b["status"] and len(shared) < 2:  # a new campus near the same company's existing one
        return False
    return bool(shared) and (len(shared) >= 2 or wa <= wb or wb <= wa)


def merge_sources(recs, radius_m=500, town_radius_m=15000):
    """Records from different sources are one facility when they lie within radius_m
    and pass same_project, or, if either is placed only at town level,
    lie within town_radius_m and pass its stricter test. The highest-priority record is
    kept and the others are listed in other_sources. Records of the same source are
    never merged here, and a project that was not built is never merged into a
    facility that was: they can share a campus."""
    recs = sorted(recs, key=lambda r: PRIORITY[r["source"]])
    kept, cells = [], {}

    def exact(r):
        return r.get("location_precision", "point") in EXACT_PRECISION

    def matches(r, k):
        if k["source"] == r["source"] or r["source"] in k.get("_merged", set()):
            return False
        if (r.get("status") in NOT_BUILT) != (k.get("status") in NOT_BUILT):
            return False
        if "cancelled" in (r.get("status"), k.get("status")) and r.get("status") != k.get("status"):
            return False
        d = haversine_m(r["lat"], r["lon"], k["lat"], k["lon"])
        if d <= radius_m and exact(r) and exact(k):
            return same_project(r, k) or not (r["name"] or r["operator"])
        return d <= town_radius_m and not (exact(r) and exact(k)) and same_project(r, k, exact=False)

    for r in recs:
        # Cells are 0.2 degrees; a degree of longitude shrinks towards the poles, so look further there.
        cy, cx = round(r["lat"] * 5), round(r["lon"] * 5)
        reach = 1 + int(0.7 / max(0.1, math.cos(math.radians(r["lat"]))))
        near = [k for dy in (-1, 0, 1) for dx in range(-reach, reach + 1) for k in cells.get((cy + dy, cx + dx), [])]
        near = [k for k in near if matches(r, k)]
        match = min(near, key=lambda k: haversine_m(r["lat"], r["lon"], k["lat"], k["lon"])) if near else None
        if match:
            match.setdefault("_merged", set()).add(r["source"])
            match["_other"] = match.get("_other", []) + [r["source_url"]]
            for f in ("operator", "name", "address"):
                if not match[f] and r[f]:
                    match[f] = r[f]
            if exact(r) and not exact(match):
                match["lat"], match["lon"], match["location_precision"] = r["lat"], r["lon"], r["location_precision"]
                if "ODbL" in r.get("licence", "") and "ODbL" not in match["licence"]:
                    match["licence"] += OSM_LOCATION
            continue
        kept.append(r)
        cells.setdefault((cy, cx), []).append(r)
    return kept


REGION_BY_CONTINENT = {
    "Africa": "Africa", "Europe": "EMEA", "South America": "South America",
    "North America": "North America", "Oceania": "Asia-Pacific", "Asia": "Asia-Pacific",
}


def region_of(continent, subregion):
    if subregion == "Western Asia":
        return "EMEA"
    if continent.startswith("Seven seas"):  # island states such as Mauritius and the Maldives
        return "Africa" if "Africa" in subregion else "Asia-Pacific"
    return REGION_BY_CONTINENT.get(continent, "Other")


def load_countries():
    import geopandas as gpd

    return gpd.read_file(NATURAL_EARTH)[["ADMIN", "NAME", "NAME_LONG", "ISO_A2_EH", "ISO_A3_EH", "CONTINENT", "SUBREGION", "geometry"]]


def country_check(countries, slack_deg=0.3):
    """in_country(lat, lon, iso3), generous enough for coastlines and borders."""
    from shapely.geometry import Point

    shapes = {clean(c["ISO_A3_EH"]): c["geometry"] for _, c in countries.iterrows()}
    return lambda lat, lon, iso3: iso3 not in shapes or shapes[iso3].distance(Point(lon, lat)) <= slack_deg


def iso2_by_name(countries):
    out = {}
    for _, c in countries.iterrows():
        code = clean(c["ISO_A2_EH"])
        if code and code != "-99":
            for k in ("ADMIN", "NAME", "NAME_LONG", "ISO_A3_EH"):
                out[clean(c[k]).lower()] = code
    return out


def place(recs, countries):
    """Add country, ISO code and region from Natural Earth admin-0 polygons."""
    import geopandas as gpd

    countries = countries[["ADMIN", "ISO_A2_EH", "CONTINENT", "SUBREGION", "geometry"]]
    pts = gpd.GeoDataFrame({"i": range(len(recs))},
                           geometry=gpd.points_from_xy([r["lon"] for r in recs], [r["lat"] for r in recs]),
                           crs="EPSG:4326").to_crs(countries.crs)
    joined = gpd.sjoin(pts, countries, how="left", predicate="within").drop_duplicates("i")
    missing = joined[joined["ADMIN"].isna()]
    if len(missing):
        # Points on the coast or just offshore: take the nearest country.
        near = gpd.sjoin_nearest(pts.loc[missing.index].to_crs(3857), countries.to_crs(3857), how="left",
                                 max_distance=100000).drop_duplicates("i")
        joined.loc[near.index, ["ADMIN", "ISO_A2_EH", "CONTINENT", "SUBREGION"]] = near[["ADMIN", "ISO_A2_EH", "CONTINENT", "SUBREGION"]]
    for _, row in joined.iterrows():
        r = recs[row["i"]]
        r["country"] = clean(row["ADMIN"])
        r["country_code"] = "" if clean(row["ISO_A2_EH"]) in ("-99", "") else clean(row["ISO_A2_EH"])
        r["region"] = region_of(clean(row["CONTINENT"]), clean(row["SUBREGION"])) if r["country"] else "Other"
    return recs


ID_PREFIX = {"osm": "OSM", "wikidata": "WD", "epoch": "EP", "curated": "CU", "africa": "AF", "dcatlas": "DA", "compute": "CA"}


def record_id(r):
    sid = re.sub(r"[^A-Za-z0-9]+", "-", r["source_id"]).strip("-")[:100 if r["source"] == "compute" else 40]
    return f"{ID_PREFIX[r['source']]}-{sid}"


def finalise(recs):
    for r in recs:
        r["other_sources"] = " ".join(r.pop("_other", []))
        r.pop("_merged", None)
        r.pop("_osm_type", None)
        r["lat"] = round(float(r["lat"]), 5)
        r["lon"] = round(float(r["lon"]), 5)
    recs.sort(key=lambda r: (r.get("region", ""), r.get("country", ""), r["name"].lower(), r["source_id"]))
    for r in recs:
        r["id"] = record_id(r)
    return recs


SOURCE_LINKS = {"osm": "openstreetmap.org/", "wikidata": "wikidata.org/", "epoch": "epoch.ai/",
                "compute": "suedatacenters.org/"}


def mark_merged(recs, previous_rows, failed):
    """A failed source is replaced by its rows from the last build, which lack the
    rows already merged into other records. Mark those records as taken, or each
    failure would make them absorb one more neighbouring facility."""
    prev = {r["id"]: r["other_sources"] for r in previous_rows}
    for r in recs:
        links = prev.get(record_id(r), "")
        taken = {s for s in failed if (SOURCE_LINKS.get(s) or "\0") in links}
        if taken:
            r["_merged"] = r.get("_merged", set()) | taken
    return recs


def carry_over(recs, previous_rows):
    """After a failed source, a record merged with that source in the last build
    would lose its better location and its link: take both from the last build."""
    prev = {r["id"]: r for r in previous_rows}
    for r in recs:
        old = prev.get(r["id"])
        if not old or not old["other_sources"]:
            continue
        r["other_sources"] = " ".join(dict.fromkeys(r["other_sources"].split() + old["other_sources"].split()))
        if r["location_precision"] not in EXACT_PRECISION and old["location_precision"] in EXACT_PRECISION \
                and haversine_m(r["lat"], r["lon"], float(old["lat"]), float(old["lon"])) <= 15000:
            for f in ("lat", "lon", "location_precision", "licence"):
                r[f] = old[f]
    return recs


def write(recs, report):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        for r in recs:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in COLUMNS})
    summary = {
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "records": len(recs),
        "by_status": {s: sum(r["status"] == s for r in recs) for s in STATUSES},
        "by_source": {s: sum(r["source"] == s for r in recs) for s in PRIORITY},
        "by_region": {},
        "with_capacity": sum(bool(r.get("it_mw") or r.get("power_mw")) for r in recs),
        "with_operator": sum(bool(r["operator"]) for r in recs),
        "sources": report,
        "status_labels": STATUS_LABELS,
    }
    for r in recs:
        summary["by_region"][r.get("region", "Other")] = summary["by_region"].get(r.get("region", "Other"), 0) + 1
    OUT_SUMMARY.write_text(json.dumps(summary, indent=1) + "\n")
    return summary


def main():
    report, recs = {}, []
    previous = {}
    if OUT_CSV.exists():
        with open(OUT_CSV, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                previous.setdefault(r["source"], []).append(r)

    def keep_previous(src):
        rows = previous.get(src, [])
        for r in rows:
            r["it_mw"], r["power_mw"] = num(r["it_mw"]), num(r["power_mw"])
            r["lat"], r["lon"] = float(r["lat"]), float(r["lon"])
            r["_other"] = r["other_sources"].split() if r["other_sources"] else []
        return rows

    steps = [
        ("osm", lambda: dedupe_osm(osm_records(fetch_osm()))),
        ("wikidata", lambda: wikidata_records(fetch_wikidata())),
    ]
    countries = load_countries()
    geocoder = Geocoder(iso2_by_name(countries))

    def epoch():
        try:
            return epoch_records(read_csv_url(EPOCH_SITES), read_csv_url(EPOCH_TIMELINES), geocoder)
        finally:
            geocoder.save()

    def africa():
        try:
            return africa_records(fetch_africa(), geocoder, country_check(countries))
        finally:
            geocoder.save()

    def dcatlas():
        return dcatlas_records(read_csv_url(DCATLAS_FILES + "projects.csv"), read_csv_url(DCATLAS_FILES + "sites.csv"))

    steps += [("epoch", epoch), ("africa", africa), ("compute", lambda: compute_records(read_csv_url(COMPUTE_CSV))),
              ("dcatlas", dcatlas), ("curated", curated_records)]
    for src, fn in steps:
        try:
            got = fn()
            report[src] = {"ok": True, "records": len(got)}
        except Exception as e:  # noqa: BLE001
            got = keep_previous(src)
            report[src] = {"ok": False, "error": str(e)[:300], "records_kept_from_last_run": len(got)}
            print(f"{src} failed: {e}", file=sys.stderr)
        print(f"{src}: {len(got)} records")
        recs += got
    if not recs:
        print("no records from any source", file=sys.stderr)
        return 1
    failed = [s for s, v in report.items() if not v["ok"]]
    last_build = [r for rows in previous.values() for r in rows]
    recs = merge_sources(mark_merged(recs, last_build, failed))
    recs = place(recs, countries)
    recs = finalise(recs)
    if failed:
        recs = carry_over(recs, last_build)
    summary = write(recs, report)
    print(json.dumps({k: summary[k] for k in ("records", "by_status", "by_source", "by_region")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
