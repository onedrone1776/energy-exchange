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
