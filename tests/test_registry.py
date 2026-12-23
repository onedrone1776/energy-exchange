"""Offline tests for the world registry builder: no network."""
from datetime import date

from pipeline import registry as reg

TODAY = date(2026, 12, 12)


def test_osm_status_lifecycle():
    assert reg.osm_status({"telecom": "data_center"}, TODAY)[0] == "operating"
    assert reg.osm_status({"disused:telecom": "data_center"}, TODAY)[0] == "decommissioned"
    assert reg.osm_status({"demolished:building": "data_centre"}, TODAY)[0] == "decommissioned"
    assert reg.osm_status({"building": "construction", "construction": "data_center"}, TODAY)[0] == "under_construction"
    assert reg.osm_status({"proposed:telecom": "data_center"}, TODAY)[0] == "proposed"
    assert reg.osm_status({"planned:telecom": "data_center"}, TODAY)[0] == "planned"
    assert reg.osm_status({"telecom": "data_center", "end_date": "2019"}, TODAY)[0] == "decommissioned"
    assert reg.osm_status({"telecom": "data_center", "opening_date": "2028-03"}, TODAY)[0] == "planned"


def test_osm_capacity_only_from_tags():
    assert reg.osm_capacity({}) == (None, "")
    assert reg.osm_capacity({"data_center:it_power": "1500 kW"}) == (1.5, "OSM tag data_center:it_power")


def test_osm_records_and_dedupe():
    els = [
        {"type": "way", "id": 1, "center": {"lat": 50.0, "lon": 8.0}, "tags": {"telecom": "data_center", "name": "FRA1", "operator": "X"}},
        {"type": "node", "id": 2, "lat": 50.0005, "lon": 8.0005, "tags": {"telecom": "data_center", "name": "FRA1", "operator": "X"}},
        {"type": "node", "id": 3, "lat": 50.0005, "lon": 8.0005, "tags": {"telecom": "data_center", "name": "FRA2"}},
    ]
    recs = reg.dedupe_osm(reg.osm_records(els, TODAY))
    assert sorted(r["source_id"] for r in recs) == ["node/3", "way/1"]
    assert recs[0]["licence"].startswith("ODbL")


def test_wikidata_status():
    assert reg.wikidata_status("", "", "2015-01-01T00:00:00Z", "", TODAY)[0] == "decommissioned"
    assert reg.wikidata_status("under construction", "", "", "", TODAY)[0] == "under_construction"
    assert reg.wikidata_status("", "2029-01-01T00:00:00Z", "", "", TODAY)[0] == "planned"
    assert reg.wikidata_status("in use", "2010", "", "", TODAY)[0] == "operating"


def test_wikidata_records_join_operators():
    b = [
        {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "itemLabel": {"value": "DC One"},
         "coord": {"value": "Point(4.9 52.37)"}, "operatorLabel": {"value": "Op A"}},
        {"item": {"value": "http://www.wikidata.org/entity/Q1"}, "itemLabel": {"value": "DC One"},
         "coord": {"value": "Point(4.9 52.37)"}, "ownerLabel": {"value": "Owner B"}},
    ]
    recs = reg.wikidata_records(b, TODAY)
    assert len(recs) == 1 and recs[0]["operator"] == "Op A; Owner B"
    assert (recs[0]["lat"], recs[0]["lon"]) == (52.37, 4.9)


def test_epoch_status():
    rows = [
        {"Date": "2025-02-28", "Construction status": "Land clearing", "Power (MW)": "0"},
        {"Date": "2025-10-19", "Construction status": "First cluster online", "Power (MW)": "323"},
        {"Date": "2027-06-01", "Construction status": "Projected", "Power (MW)": "1200"},
    ]
    assert reg.epoch_status(rows, TODAY)[0] == "operating"
    assert reg.epoch_status(rows[:1], TODAY)[0] == "under_construction"
    assert reg.epoch_status(rows[2:], TODAY)[0] == "planned"
    assert reg.epoch_status([{"Date": "2025-01-01", "Construction status": "Project cancelled", "Power (MW)": "0"}], TODAY)[0] == "cancelled"


def test_epoch_records_skip_unplaced():
    sites = [{"Name": "A", "Owner": "O", "Address": "1 Main St, Town", "Country": "US", "Current power (MW)": "100"},
             {"Name": "B", "Owner": "O", "Address": "", "Country": ""}]
    recs = reg.epoch_records(sites, [], lambda a, c: (1.0, 2.0, "address") if a else None, TODAY)
    assert [r["name"] for r in recs] == ["A"] and recs[0]["power_mw"] == 100


def test_merge_sources_keeps_priority_and_links():
    a = {"name": "Big Campus", "operator": "Acme", "lat": 40.0, "lon": -80.0, "source": "epoch", "source_url": "e", "address": ""}
    b = {"name": "Acme DC 1", "operator": "", "lat": 40.001, "lon": -80.001, "source": "osm", "source_url": "o", "address": ""}
    c = {"name": "Other", "operator": "Zed", "lat": 40.001, "lon": -80.001, "source": "osm", "source_url": "o2", "address": ""}
    kept = reg.merge_sources([b, a, c])
    assert len(kept) == 2
    assert kept[0]["source"] == "epoch" and kept[0]["_other"] == ["o"]


def test_curated_file_is_sourced():
    recs = reg.curated_records()
    assert recs and all(r["source_url"].startswith("https://") for r in recs)
    assert all(r["status"] in reg.STATUSES for r in recs)


def test_region_of():
    assert reg.region_of("Asia", "Western Asia") == "EMEA"
    assert reg.region_of("Asia", "Eastern Asia") == "Asia-Pacific"
    assert reg.region_of("Africa", "Northern Africa") == "Africa"
    assert reg.region_of("Seven seas (open ocean)", "Eastern Africa") == "Africa"
    assert reg.region_of("Seven seas (open ocean)", "Southern Asia") == "Asia-Pacific"


def test_address_queries_drop_plus_codes_and_repeated_country():
    q = reg.address_queries("PM7P+P3, St. Francisville, LA 70775, United States", "United States")
    assert q == ["St. Francisville, LA 70775", "LA 70775"]
    assert reg.address_queries("Sines, Portugal", "Portugal") == ["Sines"]
    assert reg.address_queries("HP79+MP 81300 Johor Bahru, Johor", "Malaysia")[0] == "81300 Johor Bahru, Johor"


def test_untag():
    assert reg.untag("Meta #confident") == "Meta"
    assert reg.untag("Mistral AI #likely") == "Mistral AI"


def test_geocoder_needs_country():
    g = reg.Geocoder({"france": "FR"}, path=reg.Path("/nonexistent/cache.json"))
    assert g("1 Rue X, Paris", "Atlantis") is None


def test_africa_records():
    base = {"facility_id": "KEN-001", "facility_name": "Example DC1", "country": "KEN", "country_name": "Kenya",
            "city": "Nairobi (Karen)", "operator_name": "Example", "operational_status": "Operational",
            "it_capacity_mw": "4.5", "gps_coordinates": "-1.3000, 36.7000", "last_verified": "2026-12-01",
            "source_urls": "https://a.example/x; https://b.example/y", "comments": ""}
    asked = []

    def geocode(town, country):
        asked.append((town, country))
        return -1.28, 36.82, "address"

    rows = [base, {**base, "gps_coordinates": "", "operational_status": "On hold"},
            {**base, "operational_status": "Unknown"}, {**base, "gps_coordinates": "", "city": "Not stated"}]
    a, b = reg.africa_records(rows, geocode)  # unknown status and unknown place are left out
    assert (a["lat"], a["lon"], a["status"], a["it_mw"]) == (-1.3, 36.7, "operating", 4.5)
    assert a["source_url"] == "https://a.example/x" and a["location_precision"] == "point"
    assert b["status"] == "proposed" and "on hold" in b["status_detail"] and b["location_precision"] == "town"
    assert asked == [("Nairobi", "KEN")]


def test_latest_africa_url():
    html = '<a href="data-centres-2026-12-20.csv">old</a> <a href="data-centres-2026-12-23.csv">new</a>'
    assert reg.latest_africa_url(html).endswith("/data-centres-2026-12-23.csv")
    assert reg.latest_africa_url("") == reg.AFRICA_FALLBACK


def test_dcatlas_site_takes_most_advanced_status():
    p = {"site_id": "s1", "name": "Phase 1", "country": "Chile", "latitude": "-33.4", "longitude": "-70.6",
         "last_observed_physical_status": "operational", "status_as_of": "2026-09-01",
         "geometry_use_scope": "campus_locator", "geometry_source_url": "https://www.openstreetmap.org/way/1",
         "status_source_url": "https://operator.example/news", "power_observations_json": ""}
    recs = reg.dcatlas_records([{**p, "last_observed_physical_status": "cancelled"}, p,
                                {**p, "site_id": "s2", "geometry_source_url": "https://www.google.com/maps/x"}],
                               [{"site_id": "s1", "name": "Campus"}])
    assert len(recs) == 1  # s2 was located from Google Maps
    r = recs[0]
    assert (r["name"], r["status"], r["source_url"]) == ("Campus", "operating", "https://operator.example/news")
    assert "ODbL" in r["licence"]


def test_dcatlas_capacity_uses_reported_figures_for_the_right_stage():
    obs = '[{"metric":"critical_it_mw","method":"reported","stage":"planned","base":80.0,"as_of_date":"2026-07-20"}]'
    p = {"power_observations_json": obs, "last_observed_physical_status": "under_construction"}
    assert reg.dcatlas_capacity(p)[0] == 80
    assert reg.dcatlas_capacity({**p, "last_observed_physical_status": "operational"}) == (None, None, "")


def test_compute_records_skip_operating_crypto_and_rumours():
    r = {"id": "x", "name": "X", "operator": "Y", "facility_type": "data_center", "status": "cancelled",
         "source_confidence": "reported", "latitude": "40", "longitude": "-80", "coordinate_precision": "approximate",
         "capacity_mw_planned": "900", "city": "Town", "state": "VA", "profile_url": ""}
    recs = reg.compute_records([r, {**r, "status": "operational"}, {**r, "facility_type": "crypto_mining"},
                                {**r, "source_confidence": "rumored"}])
    assert len(recs) == 1
    assert (recs[0]["status"], recs[0]["power_mw"], recs[0]["source_url"]) == ("cancelled", 900, reg.COMPUTE_PAGE)


def rec(name, operator="", status="operating", source="osm", lat=40.0, lon=-80.0, precision="point", address=""):
    return {"name": name, "operator": operator, "status": status, "source": source, "lat": lat, "lon": lon,
            "location_precision": precision, "address": address, "source_url": source + name, "licence": reg.LICENCES.get(source, "")}


def test_merge_keeps_neighbouring_facilities_apart():
    def n(*recs):
        return len(reg.merge_sources(list(recs)))

    assert n(rec("Iron Mountain VA-9", "Iron Mountain", source="dcatlas"), rec("Iron Mountain VA-3", "Iron Mountain")) == 2
    assert n(rec("Telehouse London", "Telehouse", source="dcatlas"), rec("Global Switch London", "Global Switch")) == 2
    assert n(rec("Equinix AM8, Amsterdam", "Equinix, Inc.", source="dcatlas"), rec("Equinix Amsterdam AM8", "Equinix")) == 1
    assert n(rec("AWS Campus", "AWS", source="compute"), rec("", "Amazon Web Services")) == 1


def test_merge_never_joins_unbuilt_and_built():
    a = rec("Acme Expansion", "Acme", status="cancelled", source="compute")
    assert len(reg.merge_sources([a, rec("Acme One", "Acme")])) == 2


def test_town_level_merge_takes_the_better_location():
    a = rec("Raxio Kampala", "Raxio", source="africa", lat=0.31, lon=32.58, precision="town", address="Kampala, Uganda")
    b = rec("Raxio", "Raxio", lat=0.36, lon=32.65, precision="building")
    kept = reg.merge_sources([a, b])
    assert len(kept) == 1 and kept[0]["source"] == "africa"
    assert (kept[0]["lat"], kept[0]["location_precision"]) == (0.36, "building") and "ODbL" in kept[0]["licence"]


def test_carry_over_restores_location_when_a_source_fails():
    new = {**rec("A", source="africa", lat=0.31, lon=32.58, precision="town"), "id": "AF-1", "other_sources": ""}
    old = {**new, "lat": 0.36, "lon": 32.65, "location_precision": "building", "other_sources": "https://osm.example/1"}
    out = reg.carry_over([new], [old])[0]
    assert (out["lat"], out["other_sources"]) == (0.36, "https://osm.example/1")


def test_africa_coordinate_sign_slip_is_corrected():
    row = {"facility_id": "AGO-1", "facility_name": "Luanda DC", "country": "AGO", "country_name": "Angola", "city": "Luanda",
           "operational_status": "Operational", "gps_coordinates": "-8.8937, -13.2784"}
    in_angola = lambda lat, lon, iso3: -18 < lat < -4 and 11 < lon < 24  # noqa: E731
    r = reg.africa_records([row], None, in_angola)[0]
    assert (r["lat"], r["lon"]) == (-8.8937, 13.2784)


def test_failed_source_does_not_absorb_a_second_neighbour():
    a = {**rec("Acme Campus", "Acme", source="compute", status="under_construction"), "source_id": "acme"}
    b = {**rec("Acme Two", "Acme"), "source_id": "way/2"}
    last = [{"id": reg.record_id(a), "other_sources": "https://www.openstreetmap.org/way/1"}]
    assert len(reg.merge_sources([dict(a), dict(b)])) == 1
    assert len(reg.merge_sources(reg.mark_merged([dict(a), dict(b)], last, ["osm"]))) == 2


def osm(name, sid, lat=40.0, lon=-80.0, operator="", status="operating"):
    return {**rec(name, operator, status, lat=lat, lon=lon), "source_id": sid}


def test_dedupe_osm_point_inside_its_building():
    kept = reg.dedupe_osm([osm("EdgeConneX AMS03", "node/1", operator="EdgeConneX"), osm("", "way/2", lat=40.0004)])
    assert len(kept) == 1 and kept[0]["source_id"] == "way/2" and kept[0]["name"] == "EdgeConneX AMS03"


def test_dedupe_osm_keeps_separate_buildings():
    def n(*recs):
        return len(reg.dedupe_osm(list(recs)))

    assert n(osm("", "way/1"), osm("", "way/2", lat=40.00011)) == 2  # unnamed halls in a row, 12 m apart
    assert n(osm("STT (BKK1)", "way/1"), osm("STT (BKK2)", "way/2", lat=40.0009)) == 2
    assert n(osm("Acme One", "way/1"), osm("Acme Two", "way/2", lat=40.0009)) == 2


def test_campus_takes_its_buildings_but_not_the_neighbours():
    campus = rec("Equinix Paris Campus (PA2, PA3)", "Equinix", source="dcatlas")
    buildings = [rec("Equinix PA2", "Equinix", lat=40.001), rec("Equinix PA3", "Equinix", lat=40.002)]
    others = [rec("Equinix PA6", "Equinix", lat=40.002), rec("Paris Telecom House", "Orange", lat=40.001)]
    kept = reg.merge_sources([campus] + buildings + others)
    assert sorted(r["name"] for r in kept) == ["Equinix PA6", "Equinix Paris Campus (PA2, PA3)", "Paris Telecom House"]


def test_same_code_merges_and_moves_status_forward():
    planned = rec("Equinix DA12 Dallas", "Equinix", status="planned", source="dcatlas")
    kept = reg.merge_sources([planned, rec("Equinix DA12", "Equinix", status="under_construction", lat=40.001)])
    assert len(kept) == 1 and kept[0]["status"] == "under_construction" and reg.STATUS_FROM in kept[0]["status_detail"]
    # "operating" is only the default in OSM, so it does not move a planned project forward
    planned = rec("NTT Chicago CH4", "NTT", status="planned", source="compute")
    assert reg.merge_sources([planned, rec("NTT Chicago CH4", "NTT")])[0]["status"] == "planned"


def test_dedupe_same_source_needs_every_word_and_number():
    def n(*recs):
        return len(reg.dedupe_same_source(list(recs)))

    aws = rec("AWS Wilmington Campus", "Amazon Web Services", "proposed", "compute")
    assert n(aws, rec("Amazon Web Services Wilmington Campus", "Amazon Web Services", "proposed", "compute")) == 1
    assert n(rec("Rowan Bauxite II", "Rowan", "planned", "compute"), rec("Rowan Bauxite III", "Rowan", "planned", "compute")) == 2


def test_reviewed_duplicates(tmp_path):
    a, b = osm("하남IDC", "way/1"), osm("Hanam", "way/2")
    path = tmp_path / "duplicates.csv"
    path.write_text("keep_id,duplicate_id,reason\nOSM-way-1,OSM-way-2,same\nOSM-way-1,OSM-way-9,gone\n", encoding="utf-8")
    kept = reg.apply_reviewed([a, b], path)
    assert [r["name"] for r in kept] == ["하남IDC"] and kept[0]["_other"] == [b["source_url"]]


def test_duplicates_file_is_consistent():
    with open(reg.DUPLICATES, newline="", encoding="utf-8") as f:
        rows = list(reg.csv.DictReader(f))
    dropped = [r["duplicate_id"] for r in rows]
    assert len(dropped) == len(set(dropped)) and not set(dropped) & {r["keep_id"] for r in rows}
    assert all(r["reason"] for r in rows)
