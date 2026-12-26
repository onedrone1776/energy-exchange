"""Offline tests for the data pipeline: no network, no keys."""
from datetime import datetime, timezone

import pandas as pd
import pytest

from pipeline import build, run
from pipeline.mix import entsoe_category, summarise
from pipeline.providers import Update, eia, ember, entsoe_eu, fx

ECB_XML = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
  <Cube><Cube time="2026-12-09"><Cube currency="USD" rate="1.0832"/><Cube currency="GBP" rate="0.8461"/></Cube></Cube>
</gesmes:Envelope>"""


def test_summarise_mix():
    renewable, carbon = summarise({"solar": 25, "wind": 25, "nuclear": 25, "gas": 25})
    assert renewable == 50.0
    # lifecycle factors: solar 48, wind 11, nuclear 12, gas 490
    assert carbon == round((48 + 11 + 12 + 490) * 25 / 100)


def test_summarise_empty_mix():
    assert summarise({"gas": 0, "coal": -5}) is None


def test_entsoe_category_skips_pumped_storage():
    assert entsoe_category("Hydro Pumped Storage") is None
    assert entsoe_category("Fossil Brown coal/Lignite") == "lignite"
    assert entsoe_category("Wind Offshore") == "wind"
    assert entsoe_category("Fossil Gas") == "gas"


def test_fx_parse():
    date, rates = fx.parse(ECB_XML)
    assert date == "2026-12-09"
    assert rates["USD"] == pytest.approx(1.0832)


def test_eia_mix_from_rows():
    rows = [
        {"period": "2026-12-10T01", "fueltype": "SUN", "value": "100"},
        {"period": "2026-12-10T02", "fueltype": "NG", "value": "300"},
        {"period": "2026-12-10T00", "fueltype": "XYZ", "value": "bad"},
    ]
    mix, latest = eia.mix_from_rows(rows)
    assert mix == {"solar": 100.0, "gas": 300.0}
    assert latest == "2026-12-10T02"


def test_entsoe_mix_from_multiindex_frame():
    cols = pd.MultiIndex.from_tuples([
        ("Solar", "Actual Aggregated"), ("Solar", "Actual Consumption"),
        ("Fossil Gas", "Actual Aggregated"), ("Hydro Pumped Storage", "Actual Aggregated"),
    ])
    df = pd.DataFrame([[10, 99, 30, 50], [20, 99, 30, 50]], columns=cols)
    assert entsoe_eu.mix_from_frame(df) == {"solar": 30.0, "gas": 60.0}


def test_entsoe_run_with_fake_client():
    idx = pd.date_range("2026-12-01", periods=3, freq="h", tz="UTC")

    class Fake:
        def query_day_ahead_prices(self, area, start, end):
            return pd.Series([80.0, 100.0, 120.0], index=idx)

        def query_generation(self, area, start, end):
            return pd.DataFrame({"Wind Onshore": [50, 50, 50], "Fossil Gas": [50, 50, 50]}, index=idx)

    updates, errors = entsoe_eu.run("k", 1.1, client=Fake(), now=pd.Timestamp("2026-12-10T12:30", tz="UTC"))
    assert not errors
    prices = [u for u in updates if u.field == "wholesale_usd_mwh"]
    assert prices and prices[0].value == pytest.approx(110.0)
    assert {u.label for u in updates} == {"live", "estimated"}


def test_ember_latest_by_country():
    rows = [
        {"entity_code": "BRA", "date": "2026-08-01", "emissions_intensity_gco2_per_kwh": 90},
        {"entity_code": "BRA", "date": "2026-09-01", "emissions_intensity_gco2_per_kwh": 95},
        {"entity_code": "ZAF", "date": "2026-09-01", "emissions_intensity_gco2_per_kwh": None},
    ]
    assert ember.latest_by_country(rows, ember.carbon_value) == {"BRA": ("2026-09-01", 95.0)}
    gen = [{"entity_code": "BRA", "date": "2026-09-01", "series": "Renewables", "share_of_generation_pct": 88.4},
           {"entity_code": "BRA", "date": "2026-09-01", "series": "Coal", "share_of_generation_pct": 2}]
    assert ember.latest_by_country(gen, ember.renewable_value) == {"BRA": ("2026-09-01", 88.4)}


BASE = "zone,zone_name,wholesale_usd_mwh,carbon_g_kwh,renewable_pct\nUS-VA,Virginia,55,330,12\nBR,Brazil,30,100,80\n"


def test_merge_applies_updates_and_keeps_last_good():
    base = build.read_rows(BASE)
    rows, applied = build.merge(base, [], [
        Update("US-VA", "carbon_g_kwh", 310, "EIA", "2026-12-10T02", "estimated"),
        Update("NOWHERE", "carbon_g_kwh", 1, "x", "", "live"),
    ], now=datetime(2026, 12, 10, 4, tzinfo=timezone.utc))  # fixed clock: the value is 2 h old, not stale
    assert applied == 1
    va = rows[0]
    assert va["carbon_g_kwh"] == "310" and va["carbon_g_kwh_label"] == "estimated"
    assert va["renewable_pct"] == va["renewable_pct_label"] == ""  # nothing fetched: blank, never invented
    # next run with no updates keeps the refreshed value
    again, _ = build.merge(base, build.read_rows(build.to_csv(rows, list(base[0]))), [])
    assert again[0]["carbon_g_kwh"] == "310" and again[0]["carbon_g_kwh_source"] == "EIA"


def test_redact_hides_keys(monkeypatch):
    monkeypatch.setenv("EIA_API_KEY", "SECRET123")
    msg = run.redact("404 for url https://api.eia.gov/v2/x?api_key=SECRET123&start=1 and token=abc")
    assert "SECRET123" not in msg and "abc" not in msg


from pipeline.providers import energy_charts


def test_energy_charts_mix_skips_load_and_shares():
    body = {"unix_seconds": [100, 200], "production_types": [
        {"name": "Wind onshore", "data": [50, 50]},
        {"name": "Fossil gas", "data": [50, None]},
        {"name": "Load", "data": [999, 999]},
        {"name": "Renewable share of generation", "data": [60, 60]},
        {"name": "Hydro pumped storage consumption", "data": [-20, -20]},
        {"name": "Cross border electricity trading", "data": [10, 10]},
    ]}
    mix, latest = energy_charts.mix_from_power(body)
    assert mix == {"wind": 100.0, "gas": 50.0}
    assert latest == 200


def test_energy_charts_price_licence_and_average():
    open_body = {"license_info": "CC BY 4.0 from Bundesnetzagentur | SMARD.de", "unix_seconds": [1, 2, 3], "price": [80, None, 100]}
    closed = {"license_info": "Restricted to private and internal use", "unix_seconds": [1], "price": [50]}
    assert energy_charts.price_open_licence(open_body)
    assert not energy_charts.price_open_licence(closed)
    assert energy_charts.average_price(open_body) == (90.0, 3)


def test_energy_charts_run_with_fake_session():
    class Resp:
        def __init__(self, body): self.body, self.status_code, self.headers = body, 200, {}
        def raise_for_status(self): pass
        def json(self): return self.body

    class Session:
        def get(self, url, params, timeout):
            if url.endswith("/price"):
                return Resp({"license_info": "CC BY 4.0", "unix_seconds": [1765400000], "price": [100.0]})
            return Resp({"unix_seconds": [1765400000], "production_types": [{"name": "Solar", "data": [10]}, {"name": "Fossil gas", "data": [10]}]})

    updates, errors = energy_charts.run(1.1, session=Session(), sleep=lambda s: None)
    de = {u.field: u for u in updates if u.zone == "DE"}
    assert de["wholesale_usd_mwh"].value == pytest.approx(110.0)
    assert de["renewable_pct"].value == 50.0 and de["carbon_g_kwh"].label == "estimated"
    assert "wholesale_usd_mwh" not in {u.field for u in updates if u.zone == "GB"}
    assert not errors


def test_tariff_follows_live_wholesale_price():
    base = build.read_rows("zone,wholesale_usd_mwh,tariff_usd_mwh,carbon_g_kwh,renewable_pct\n"
                           "DE,85,170,400,40\nUS-VA,55,85,330,12\n")
    rows, _ = build.merge(base, [], [Update("DE", "wholesale_usd_mwh", 263.4, "Energy-Charts day-ahead DE-LU (30 days)", "2026-12-11", "live")],
                          now=pd.Timestamp("2026-12-11T12:00Z").to_pydatetime())
    de, va = rows
    assert de["tariff_usd_mwh"] == "376.3" and de["tariff_usd_mwh_label"] == "estimated"
    assert float(de["tariff_usd_mwh"]) > float(de["wholesale_usd_mwh"])
    assert va["tariff_usd_mwh"] == va["tariff_usd_mwh_label"] == ""


def test_old_live_values_become_stale():
    base = build.read_rows(BASE)
    now = pd.Timestamp("2026-12-11T12:00Z").to_pydatetime()
    rows, _ = build.merge(base, [], [
        Update("US-VA", "carbon_g_kwh", 310, "EIA", "2026-12-09T02", "estimated"),
        Update("US-VA", "renewable_pct", 9, "EIA", "2026-12-11T02", "live"),
        Update("BR", "carbon_g_kwh", 100, "Ember (monthly)", "2026-09-01", "reported"),
    ], now=now)
    va, br = rows
    assert va["carbon_g_kwh_label"] == "stale"
    assert va["renewable_pct_label"] == "live"
    assert br["carbon_g_kwh_label"] == "reported"


def test_eia_storage_codes_left_out_of_mix():
    from pipeline.mix import eia_category
    assert eia_category("BAT") is None and eia_category("PS") is None
    assert eia_category("SNB") == "solar"
    assert eia_category("XYZ", "Battery storage") is None
    assert eia_category("XYZ", "Wind with integrated battery storage") == "wind"
    rows = [{"fueltype": "SUN", "value": 50, "period": "2026-12-10T01"},
            {"fueltype": "BAT", "value": 30, "period": "2026-12-10T01"},
            {"fueltype": "NG", "value": 50, "period": "2026-12-10T01"}]
    mix, _ = eia.mix_from_rows(rows)
    assert mix == {"solar": 50.0, "gas": 50.0}


class FakeEmber:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        monthly = "monthly" in url
        if "carbon-intensity" in url:
            data = [{"entity_code": "BRA", "date": "2026-09-01", "emissions_intensity_gco2_per_kwh": 95}] if monthly else \
                   [{"entity_code": "CHL", "date": "2024", "emissions_intensity_gco2_per_kwh": 280},
                    {"entity_code": "CHL", "date": "2025", "emissions_intensity_gco2_per_kwh": 250}]
        else:
            data = [{"entity_code": "BRA", "date": "2026-09-01", "series": "Renewables", "share_of_generation_pct": 88.4},
                    {"entity_code": "BRA", "date": "2026-09-01", "series": "Coal", "generation_twh": 1}] if monthly else \
                   [{"entity_code": "CHL", "date": "2025", "series": "Renewables", "share_of_generation_pct": 66.2},
                    {"entity_code": "CHL", "date": "2024", "series": "Coal", "generation_twh": 9},
                    {"entity_code": "CHL", "date": "2025", "series": "Coal", "generation_twh": 1},
                    {"entity_code": "CHL", "date": "2025", "series": "Wind", "generation_twh": 1}]

        class R:
            status_code = 200
            def raise_for_status(self): pass
            def json(self): return {"data": data}
        return R()


def test_ember_falls_back_to_yearly(monkeypatch):
    monkeypatch.setattr(ember, "EMBER_COUNTRY", {"BR": "BRA", "CL": "CHL"})
    s = FakeEmber()
    updates, errors = ember.run("k", "2026-06", "2022", session=s)
    assert not errors
    got = {(u.zone, u.field): (u.value, u.source, u.as_of) for u in updates}
    assert got[("BR", "carbon_g_kwh")] == (95, "Ember (monthly)", "2026-09-01")
    assert got[("CL", "carbon_g_kwh")] == (250, "Ember (yearly)", "2025")
    assert got[("CL", "renewable_pct")] == (66.2, "Ember (yearly)", "2025")
    assert got[("CL", "grid_water_l_kwh")] == (1.3, "Ember mix x Macknick 2012 (yearly)", "2025")
    yearly = [p for u, p in s.calls if "yearly" in u]
    assert yearly and yearly[0]["entity_code"] == "CHL"


from pipeline.providers import eia_retail, eurostat


def test_eia_retail_twelve_month_average():
    rows = [{"period": f"2026-{m:02d}", "stateid": "VA", "price": "8.0"} for m in range(1, 10)]
    rows += [{"period": f"2025-{m:02d}", "stateid": "VA", "price": "12.0"} for m in range(1, 13)]
    rows.append({"period": "2026-09", "stateid": "TX", "price": None})
    got = eia_retail.average_by_state(rows)
    # latest 12 months: 9 at 8.0 and 3 at 12.0 cents/kWh -> 9.0 cents = $90/MWh
    assert got == {"VA": ("2026-09", pytest.approx(90.0))}


# JSON-stat answer: geo x nrg_cons x time, with DE missing the top band
EUROSTAT_BODY = {
    "id": ["freq", "nrg_cons", "geo", "time"],
    "size": [1, 2, 2, 2],
    "dimension": {
        "freq": {"category": {"index": {"S": 0}}},
        "nrg_cons": {"category": {"index": {"MWH70000-149999": 0, "MWH_GE150000": 1}}},
        "geo": {"category": {"index": {"DE": 0, "FR": 1}}},
        "time": {"category": {"index": {"2025-S2": 0, "2026-S1": 1}}},
    },
    # flat index = ((nrg * 2) + geo) * 2 + time
    "value": {"0": 0.20, "1": 0.21, "2": 0.10, "3": 0.11, "6": 0.09, "7": None},
}


def test_eurostat_decode_and_band_choice():
    found = eurostat.latest_by_geo(eurostat.decode(EUROSTAT_BODY))
    assert found["DE"] == ("2026-S1", 0.21, "70-150 GWh band")
    assert found["FR"] == ("2025-S2", 0.09, "150 GWh+ band")


def test_eurostat_run_converts_to_usd(monkeypatch):
    monkeypatch.setattr(eurostat, "EUROSTAT_GEO", {"DE": "DE", "FR": "FR", "SE": "SE"})

    class S:
        def get(self, url, params=None, timeout=None):
            class R:
                def raise_for_status(self): pass
                def json(self): return EUROSTAT_BODY
            return R()
    updates, errors = eurostat.run(1.1, "2024-S1", session=S())
    got = {u.zone: u for u in updates}
    assert got["DE"].value == 231.0 and got["DE"].label == "reported" and got["DE"].as_of == "2026-S1"
    assert errors == ["SE: no price for SE"]


def test_reported_tariff_wins_over_derived():
    base = build.read_rows("zone,wholesale_usd_mwh,tariff_usd_mwh,carbon_g_kwh,renewable_pct\nDE,85,170,400,40\n")
    now = pd.Timestamp("2026-12-11T12:00Z").to_pydatetime()
    live = Update("DE", "wholesale_usd_mwh", 263.4, "Energy-Charts", "2026-12-11", "live")
    first, _ = build.merge(base, [], [live], now=now)
    assert first[0]["tariff_usd_mwh_label"] == "estimated"
    rows, _ = build.merge(base, build.read_rows(build.to_csv(first, list(base[0]))),
                          [live, Update("DE", "tariff_usd_mwh", 231.0, "Eurostat", "2026-S1", "reported")], now=now)
    assert rows[0]["tariff_usd_mwh"] == "231" and rows[0]["tariff_usd_mwh_label"] == "reported"
    # a later run without the Eurostat value keeps the reported tariff
    again, _ = build.merge(base, build.read_rows(build.to_csv(rows, list(base[0]))), [live], now=now)
    assert again[0]["tariff_usd_mwh_label"] == "reported"


from pipeline.providers import canada

IESO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema"><DocBody><DailyData><Day>2026-12-10</Day>
<HourlyData><Hour>1</Hour>
<FuelTotal><Fuel>NUCLEAR</Fuel><EnergyValue><OutputQuality>0</OutputQuality><Output>8000</Output></EnergyValue></FuelTotal>
<FuelTotal><Fuel>GAS</Fuel><EnergyValue><Output>1000</Output></EnergyValue></FuelTotal>
<FuelTotal><Fuel>HYDRO</Fuel><EnergyValue><Output>1000</Output></EnergyValue></FuelTotal>
</HourlyData>
<HourlyData><Hour>2</Hour><FuelTotal><Fuel>WIND</Fuel><EnergyValue><Output></Output></EnergyValue></FuelTotal></HourlyData>
</DailyData></DocBody></Document>"""


def test_ieso_mix():
    mix, latest = canada.ieso_mix(IESO_XML)
    assert mix == {"nuclear": 8000.0, "gas": 1000.0, "hydro": 1000.0}
    assert latest == "2026-12-10T00"
    renewable, carbon = summarise(mix)
    assert renewable == 10.0 and carbon == round((8000 * 12 + 1000 * 490 + 1000 * 24) / 10000)


def test_hq_mix_skips_unpublished_hours():
    body = {"details": [
        {"date": "2026-12-11T00:30:00", "valeurs": {"total": 100, "hydraulique": 90, "eolien": 10, "solaire": 0}},
        {"date": "2026-12-11T13:30:00", "valeurs": {"total": 0.0}},
    ]}
    mix, latest = canada.hq_mix(body)
    assert mix == {"hydro": 90.0, "wind": 10.0} and latest == "2026-12-11T00:30"


from pipeline.providers import eia_wholesale


def test_ice_hub_names():
    assert eia_wholesale.hub_key("PJM WH Real Time Peak") == "PJM West"
    assert eia_wholesale.hub_key("Mid C Peak") == "Mid-C"
    assert eia_wholesale.hub_key("NP15 EZ Gen DA LMP Peak") == "NP-15"
    assert eia_wholesale.hub_key("SP-15 Peak") == "SP-15"
    assert eia_wholesale.hub_key("ERCOT North 345KV Peak") == "ERCOT North"
    assert eia_wholesale.hub_key("Something else") is None


def test_ice_run_with_fake_file():
    import io
    rows = []
    for d in range(1, 41):
        day = pd.Timestamp("2026-11-01") + pd.Timedelta(days=d)
        rows.append({"Price hub": "PJM WH Real Time Peak", "Trade date": day, "Wtd avg price $/MWh": 100 if d > 10 else 1000})
        rows.append({"Price hub": "Mid C Peak", "Trade date": day, "Wtd avg price $/MWh": 50})
    buf = io.BytesIO()
    pd.DataFrame(rows).to_excel(buf, index=False)

    class S:
        def get(self, url, timeout=None):
            class R:
                status_code = 200 if "2026" in url else 404
                content = buf.getvalue()
                def raise_for_status(self): pass
            return R()
    updates, errors = eia_wholesale.run(session=S(), now=pd.Timestamp("2026-12-11T12:00Z").to_pydatetime())
    got = {u.zone: u for u in updates}
    assert got["US-VA"].value == 100.0 and got["US-VA"].as_of == "2026-12-11"
    assert got["US-OR"].value == 50.0 and "peak" in got["US-OR"].source
    assert any("US-AZ" in e for e in errors)
    assert not {"US-CA", "US-TX"} & set(got)   # priced from CAISO and ERCOT


def test_aqueduct_write_sites_keeps_other_columns():
    from pipeline.aqueduct import write_sites
    text = "site_id,site,lat,lon\r\nS01,A,1,2\r\nS02,B,3,4\r\n"
    out = write_sites(text, {"S02": (4.2, "Extremely High (>80%)")})
    assert out == ("site_id,site,lat,lon,water_stress,water_stress_label\r\n"
                   "S01,A,1,2,,\r\nS02,B,3,4,4.2,Extremely High (>80%)\r\n")


def test_half_year_bounds():
    assert energy_charts.half_year_bounds("2026-S1") == ("2026-01-01T00:00Z", "2026-07-01T00:00Z")
    assert energy_charts.half_year_bounds("2025-S2") == ("2025-07-01T00:00Z", "2026-01-01T00:00Z")
    assert energy_charts.half_year_bounds("2026") is None


def test_same_period_prices_with_fake_session():
    class S:
        def __init__(self):
            self.params = []

        def get(self, url, params=None, timeout=None):
            self.params.append(params)

            class R:
                status_code = 200
                def raise_for_status(self): pass
                def json(self): return {"unix_seconds": [1, 2], "price": [100.0, 140.0], "license_info": "CC BY 4.0"}
            return R()
    s = S()
    updates, errors = energy_charts.same_period_prices({"DE": "2026-S1", "GB": "2026-S1"}, 1.1, session=s, sleep=lambda _: None)
    assert not errors and len(updates) == 1  # GB has no price zone on Energy-Charts
    u = updates[0]
    assert u.field == "wholesale_same_period_usd_mwh" and u.value == 132.0 and u.as_of == "2026-S1"
    assert s.params[0]["bzn"] == "DE-LU" and s.params[0]["start"] == "2026-01-01T00:00Z"


def test_merge_survives_a_zone_table_without_a_newer_column():
    base = [{"zone": "DE", "wholesale_usd_mwh": "90", "tariff_usd_mwh": "160"}]
    prev = [{"zone": "DE", "wholesale_same_period_usd_mwh_label": "reported"}]
    rows, _ = build.merge(base, prev, [])
    assert rows[0]["wholesale_same_period_usd_mwh_label"] == ""


def test_published_zone_table_has_each_zone_once():
    zones = [r["zone"] for r in build.read_rows(run.ZONES.read_text())]
    baseline = [r["zone"] for r in build.read_rows(run.BASELINE.read_text())]
    assert len(zones) == len(set(zones))
    # a zone just added to the baseline is published by the next data run
    assert zones == baseline[:len(zones)]


def test_tracked_field_without_baseline_column_is_written():
    base = build.read_rows("zone,wholesale_usd_mwh,tariff_usd_mwh,carbon_g_kwh,renewable_pct\nDE,85,170,400,40\n")
    cols = list(base[0])
    # an older file with the label column but not the value column
    old = build.read_rows("zone,wholesale_same_period_usd_mwh_label\nDE,reported\n")
    rows, _ = build.merge(base, old, [Update("DE", "wholesale_same_period_usd_mwh", 106.8, "Energy-Charts", "2026-S1", "reported")])
    text = build.to_csv(rows, cols)
    assert "wholesale_same_period_usd_mwh," in text.splitlines()[0] + ","
    again = build.read_rows(text)
    assert again[0]["wholesale_same_period_usd_mwh"] == "106.8"
