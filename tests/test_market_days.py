"""Offline tests for the daily Japan, Australia and New Zealand prices."""
from datetime import date

import pytest

from pipeline import history
from pipeline.providers import market_days as m

FX = history.Fx({"2025-01-01": {"EUR": 1.0, "USD": 1.0, "JPY": 150.0, "AUD": 1.5, "NZD": 2.0}})


class Files:
    """A session that serves the files given and answers 404 for the rest."""
    def __init__(self, files): self.files, self.asked = files, []
    def get(self, url, **kw):
        self.asked.append(url.rsplit("/", 1)[-1])
        body = self.files.get(self.asked[-1])

        class R:
            status_code, content = (404, b"") if body is None else (200, body.encode("cp932"))
            def raise_for_status(self): pass
        return R()


def jepx(day, price, count=48):
    return [f"{day},{h},{price},{price * 2}" for h in range(1, count + 1)]


def emi(day, price, count=48):
    head = "TradingDate,TradingPeriod,PointOfConnection,DollarsPerMegawattHour\n"
    return head + "".join(f"{day},{p},OTA2201,{price}\n{day},{p},ABY0111,1\n" for p in range(1, count + 1))


def test_jepx_reads_both_fiscal_years_and_tomorrow_but_not_part_days():
    head = ["年月日,時刻コード,エリアプライス東京(円/kWh),エリアプライス関西(円/kWh)"]
    s = Files({"spot_2025.csv": "\n".join(head + jepx("2026/03/31", 15)),
               "spot_2026.csv": "\n".join(head + jepx("2026/04/01", 30) + jepx("2026/04/02", 45) + jepx("2026/04/03", 9, 20))})
    got, errors = m.prices_jepx(s, date(2026, 3, 31), date(2026, 4, 2), FX)
    assert not errors
    assert got["Japan Tokyo"] == pytest.approx({"2026-03-31": 100, "2026-04-01": 200, "2026-04-02": 300})
    assert got["Japan Kansai"]["2026-04-01"] == pytest.approx(400)


def test_aemo_midnight_belongs_to_the_day_before():
    def stamp(i):  # the i-th 5-minute interval of 30 November, by its end
        return f"2026/11/30 {i // 12:02d}:{i % 12 * 5:02d}:00" if i < 288 else "2026/12/01 00:00:00"
    rows = [f"NSW1,{stamp(i)},7000,{60 if i < 288 else 348},TRADE" for i in range(1, 289)]
    s = Files({"PRICE_AND_DEMAND_202611_NSW1.csv": "REGION,SETTLEMENTDATE,TOTALDEMAND,RRP,PERIODTYPE\n" + "\n".join(rows)})
    got, errors = m.prices_aemo(s, date(2026, 11, 25), date(2026, 12, 1), FX)
    assert got["Australia NSW"] == pytest.approx({"2026-11-30": 61 / 1.5})
    assert got["Australia VIC"] == {}
    assert len(errors) == 1 and errors[0].startswith("VIC1 202611")   # December may not have started yet


def test_emi_prefers_final_prices_then_interim():
    s = Files({"20261224_FinalEnergyPrices.csv": emi("2026-12-24", 80), "20261224_FinalEnergyPrices_I.csv": emi("2026-12-24", 99),
               "20261225_FinalEnergyPrices_I.csv": emi("2026-12-25", 60), "20261226_FinalEnergyPrices_I.csv": emi("2026-12-26", 60, 12)})
    got, errors = m.prices_emi(s, date(2026, 12, 24), date(2026, 12, 27), FX)
    assert not errors and got == {"New Zealand": {"2026-12-24": 40, "2026-12-25": 30}}


def test_emi_uses_month_files_for_a_rebuild_and_keeps_clock_change_days():
    s = Files({"202609_FinalEnergyPrices.csv": emi("2026-09-27", 50, 46)})
    got, errors = m.prices_emi(s, date(2026, 9, 1), date(2026, 9, 30), FX)
    assert not errors and got == {"New Zealand": {"2026-09-27": 25}}
    assert s.asked == ["202609_FinalEnergyPrices.csv"]


def test_emi_fills_an_incomplete_month_from_daily_files():
    s = Files({"202512_FinalEnergyPrices_incomplete.csv": emi("2025-12-01", 50) + emi("2025-12-02", 70, 9).split("\n", 1)[1],
               "20251202_FinalEnergyPrices.csv": emi("2025-12-02", 80)})
    got, errors = m.prices_emi(s, date(2025, 12, 1), date(2025, 12, 31), FX)
    assert not errors and got == {"New Zealand": {"2025-12-01": 25, "2025-12-02": 40}}
    assert "20251201_FinalEnergyPrices.csv" not in s.asked


def test_every_new_series_is_described():
    for s in [*m.JEPX_SERIES.values(), *m.AEMO_SERIES.values(), m.EMI_SERIES]:
        assert {"name", "source", "url", "licence", "basis"} <= set(history.PRICE_SERIES[s])
        assert s in history.PRICE_ZONES.values()
