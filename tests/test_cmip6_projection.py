"""The CMIP6 expert projection for air temperature, hottest day and rain (earthtrends/stats/projection.py `cmip6`,
docs/CONTRACTS.md "CMIP6 expert projection (PR3)"), offline: the rework fixtures' synthetic series and the committed
Atlas file (earthtrends/data/cmip6_atlas.npz). "Today" is pinned to 2026-11-22, as in test_projection.py."""
import gzip
import json
from pathlib import Path

import pytest

from earthtrends.agent import tools
from earthtrends.data import cmip6 as atlas
from earthtrends.data import era5, ghcn
from earthtrends.stats import compute_trend, projection
from earthtrends.stats.guidance import DISCLAIMER, DISCLAIMER_PROJECTION

FX = Path(__file__).parent / "fixtures"
RW = FX / "rework"
KEYS = ["available", "kind", "source", "location", "baseline", "units", "change_kind", "windows", "default_scenario",
        "scenarios", "readouts", "caveat", "models_note", "baseline_record", "why"]
SPREAD = "range across climate models (10th–90th percentile)"
GRID = "A 1° grid cell is about 100 km wide, so hills or a coast nearby can make the change here differ."
RAW = ("These are the climate models' raw results. The IPCC's assessed warming, which also uses past observations, "
       "is a little lower for the world as a whole.")


def series(name: str, **place) -> dict:
    s = {k: v for k, v in json.loads((RW / f"{name}.json").read_text())["series"].items() if k != "anomaly"}
    return {**s, "place": {**s["place"], **place}} if place else s


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(projection, "utc_today", lambda: "2026-11-22")


def test_princeton_air_temperature():
    t = compute_trend(series("princeton_air_temp"))
    p = t["projection"]
    assert list(p) == KEYS and (p["available"], p["kind"], p["why"]) == (True, "cmip6_atlas", None)
    assert p["location"] == {"kind": "land cell", "lat": 40.5, "lon": -74.5, "km": 21, "land_pct": 100, "note": None}
    assert (p["units"], p["change_kind"], p["default_scenario"], p["caveat"]) == ("degC", "difference", "ssp245", GRID)
    assert p["models_note"] == RAW and p["baseline_record"] == {"id": "power", "name": "NASA POWER (MERRA-2)"}
    assert p["baseline"] == {"text": "the 1995–2014 average", "years": [1995, 2014]}
    assert p["windows"] == [{"start": 2021, "end": 2040, "mid": 2030}, {"start": 2041, "end": 2060, "mid": 2050},
                            {"start": 2081, "end": 2100, "mid": 2090}]
    assert [(s["id"], s["code"], s["name"]) for s in p["scenarios"]] == [
        ("ssp126", "SSP1-2.6", "low emissions"), ("ssp245", "SSP2-4.5", "intermediate emissions"),
        ("ssp370", "SSP3-7.0", "high emissions"), ("ssp585", "SSP5-8.5", "very high emissions")]
    s = p["scenarios"][1]
    # D4: the Atlas's change as published, never shifted to meet the observations
    raw = atlas.at("air_temp", 40.35, -74.66)["scenarios"]["ssp245"]
    assert {k: s[k] for k in ("p10", "p50", "p90", "models")} == {k: raw[k] for k in ("p10", "p50", "p90", "models")}
    assert (s["p50"][1], s["p10"][1], s["p90"][1], s["models"][1]) == (1.89, 1.2, 2.31, 34)
    assert (s["range_kind"], s["agree"], s["disagree"]) == (SPREAD, None, None)
    src = p["source"]
    assert (src["name"], src["version"], src["licence"], src["attribution"]) == (
        "IPCC AR6 Interactive Atlas, CMIP6 projections", "v2.0-final", "CC BY 4.0",
        "Contains modified Copernicus Climate Change Service information 2026.")
    got = atlas.at("air_temp", 40.35, -74.66)["source"]
    assert {k: src[k] for k in ("dataset_id", "record_url", "retrieved_from", "citation", "acknowledgement")} == {
        k: got[k] for k in ("dataset_id", "record_url", "retrieved_from", "citation", "acknowledgement")}
    r = p["readouts"]
    assert r["now"] == t["now"] and r["now"]["value"] == 0.239
    assert r["by_2050"] == {"scenario": "ssp245", "window": [2041, 2060], "p50": 1.89, "low": 1.2, "high": 2.31,
                            "range_kind": SPREAD, "text": "+1.9 °C (range across climate models +1.2 to +2.3 °C)",
                            "disagree": None}
    assert r["more_than_today"] is None  # one year's weather would decide it (owner, 2026-12-08)
    assert t["guidance"]["disclaimer"] == DISCLAIMER_PROJECTION


def test_delhi_hottest_day():
    t = compute_trend(series("delhi_hottest_day"))
    p = t["projection"]
    s = next(s for s in p["scenarios"] if s["id"] == "ssp245")
    assert (s["p50"][1], s["models"][1], s["agree"]) == (1.26, 27, None)
    assert (p["units"], p["change_kind"], p["caveat"], p["models_note"]) == ("degC", "difference", GRID, RAW)
    r = p["readouts"]
    assert r["by_2050"]["text"] == "+1.3 °C (range across climate models +0.5 to +1.8 °C)"
    assert r["now"] == t["now"] and r["now"] is not None
    assert r["more_than_today"] is None  # one year's hottest days swing more than the change (PR3 QA)
    cool = {**t["now"], "value": -1.6}  # the QA case: a cool year read "about 2.9 °C more than today"
    assert projection.cmip6(series("delhi_hottest_day"), t["baseline"], cool)["readouts"]["more_than_today"] is None
    assert t["guidance"]["disclaimer"] == DISCLAIMER_PROJECTION


def test_chennai_rain_models_disagree_on_wetter_or_drier():
    t = compute_trend(series("chennai_rain"))
    p = t["projection"]
    assert (p["units"], p["change_kind"], p["models_note"]) == ("%", "percent", None)  # the note is about warming
    assert p["baseline_record"] == {"id": "power", "name": "NASA POWER (MERRA-2)"}
    assert p["caveat"] == ("Climate models disagree more about rain than about temperature, and a 1° grid cell is "
                           "about 100 km wide, so hills or a coast nearby can make the change here differ.")
    s = next(s for s in p["scenarios"] if s["id"] == "ssp245")
    assert (s["p50"][1], s["models"][1]) == (10.8, 32)
    assert s["agree"] == [0.66, 0.75, 0.91] and s["disagree"] == [True, True, False]  # 21, 24, 29 of 32 wetter
    r = p["readouts"]
    assert r["now"] == t["now"] and r["more_than_today"] is None  # one year's rain swings more than the change
    assert r["by_2050"]["text"] == "+11% (range across climate models −3 to +24%)" and r["by_2050"]["disagree"] is True


def test_no_1995_2014_average_means_no_projection():
    t = compute_trend(series("riverside_no_baseline"))
    assert t["baseline"]["projection_axis"] is False
    assert t["projection"] == {**dict.fromkeys(KEYS), "available": False,
                               "why": "This record has no 1995–2014 average to start the projection from, so we "
                                      "don't show one."}
    assert list(t["projection"]) == KEYS and t["guidance"]["disclaimer"] == DISCLAIMER


def test_rain_with_a_1995_2014_normal_of_zero_gets_no_percent_projection():
    s = series("chennai_rain")
    s["values"] = [0.0 if "1995" <= t[:4] <= "2014" else v for t, v in zip(s["times"], s["values"])]
    t = compute_trend(s)
    assert (t["baseline"]["projection_axis"], t["baseline"]["value"], t["headline_rate"]) == (True, 0.0, None)
    assert t["projection"] == {**dict.fromkeys(KEYS), "available": False,
                               "why": "This record has no 1995–2014 average to start the projection from, so we "
                                      "don't show one."}
    assert t["guidance"]["disclaimer"] == DISCLAIMER
    base = {**t["baseline"], "value": None}  # missing, not zero: the same
    assert projection.cmip6(s, base, None)["available"] is False


def test_a_cell_the_models_have_no_value_for():
    t = compute_trend(series("chennai_rain", lat=22.5, lon=24.5))  # the eastern Sahara: too dry for a rain change
    assert atlas.at("precip", 22.5, 24.5) is None
    assert t["projection"] == {**dict.fromkeys(KEYS), "available": False,
                               "why": "The climate models have no value for this place."}
    assert t["guidance"]["disclaimer"] == DISCLAIMER


def test_mostly_ocean_and_nearest_land_cells_say_so():
    p = compute_trend(series("princeton_air_temp", lat=0.0, lon=-140.0))["projection"]
    assert p["location"]["kind"] == "regional estimate (mostly ocean cell)" and p["location"]["land_pct"] == 0
    assert p["location"]["note"] == "The models' grid cell here is mostly ocean, which warms less than land."
    p = compute_trend(series("princeton_air_temp", lat=19.2, lon=71.9))["projection"]  # just off Mumbai
    assert (p["location"]["kind"], p["location"]["km"]) == ("nearest land cell", 71)
    assert p["location"]["note"] == "The place's own grid cell is mostly ocean, so this uses the nearest land cell."


@pytest.mark.parametrize("name, note", [
    ("chennai_rain", "The models' grid cell here is mostly ocean, so the change over land nearby can differ."),
    ("princeton_air_temp", "The models' grid cell here is mostly ocean, which warms less than land."),
    ("delhi_hottest_day", "The models' grid cell here is mostly ocean, which warms less than land."),
])
def test_male_ocean_cell_note_fits_the_measurement(name, note):
    """Malé (4.17, 73.5) sits in a mostly-ocean cell with no land around it: "warms less than land" is about
    temperature, so rain says instead that the change over land nearby can differ."""
    p = compute_trend(series(name, lat=4.17, lon=73.5))["projection"]
    assert (p["available"], p["location"]["kind"], p["location"]["land_pct"]) == (
        True, "regional estimate (mostly ocean cell)", 0)
    assert p["location"]["note"] == note


@pytest.mark.parametrize("p50, low, high, units, text", [
    (-0.04, -0.39, 1.05, "degC", "−0.04 °C (range across climate models −0.4 to +1.1 °C)"),
    (0, -0.02, 0.03, "degC", "0 °C (range across climate models −0.02 to +0.03 °C)"),  # °C never finer than 0.01
    (-1.26, -2.5, -0.46, "degC", "−1.3 °C (range across climate models −2.5 to −0.5 °C)"),
    (0.4, -0.2, 12.0, "%", "+0.4% (range across climate models −0.2 to +12.0%)"),  # no end reads 0
    (-5.25, -10.5, 1.0, "%", "−5.3% (range across climate models −11 to +1%)"),  # half away from zero
])
def test_spread_text_rounds_like_headline_rate(p50, low, high, units, text):
    assert projection.spread_text(p50, low, high, units) == text


@pytest.mark.parametrize("name", ["princeton_air_temp", "delhi_hottest_day", "chennai_rain"])
def test_no_more_than_today_from_the_climate_models(name):
    """Owner, 2026-12-08: it took one 12-month average from a 20-year one (London read "about 0.030 °C more than today").
    None whatever the latest year was, and no text of the projection says it; `now` itself stays. Sea level keeps it
    (tests/test_projection.py)."""
    s = series(name, lat=51.51, lon=-0.13)  # London's cell
    t = compute_trend(s)
    p50 = t["projection"]["readouts"]["by_2050"]["p50"]
    for v in (p50 - 0.03, p50, p50 + 2, -1.6):
        p = projection.cmip6(s, t["baseline"], {**t["now"], "value": v})
        assert p["readouts"]["more_than_today"] is None and p["readouts"]["now"]["value"] == v
        assert "than today" not in json.dumps(p) and projection.more_than_today(s["variable"], p50, t["now"]) is None


def test_a_window_keeps_the_whole_records_now_and_projection(monkeypatch):
    whole_series = series("chennai_rain")

    def get_series(variable, lat, lon, start=None, end=None, source=None):
        keep = [k for k, t in enumerate(whole_series["times"]) if end is None or t[:4] <= end]
        return {**whole_series, "times": [whole_series["times"][k] for k in keep],
                "values": [whole_series["values"][k] for k in keep], "flags": [whole_series["flags"][k] for k in keep]}
    monkeypatch.setattr(tools.data, "get_series", get_series)
    whole = tools.detect_trend("precip", 13.08, 80.27)
    part = tools.detect_trend("precip", 13.08, 80.27, end="2010")
    assert part["period"]["end"] == "2010-12" and whole["period"]["end"] == "2025-12"
    assert part["now"] == whole["now"] == part["projection"]["readouts"]["now"] and part["now"]["end"] == "2025-12"
    assert part["projection"] == whole["projection"] and part["projection"]["available"] is True


@pytest.mark.parametrize("source, name", [("era5", "ERA5 reanalysis via Open-Meteo archive"),
                                          ("ghcn", "NOAA NCEI GHCN-Daily")])
def test_baseline_record_is_the_requests_own_record(monkeypatch, source, name):
    """Delhi's hottest day from ERA5 and from the Safdarjung station (offline fixtures): the projection names the
    record whose 1995-2014 mean it starts from, whichever source the request used, never a fixed dataset."""
    gz = lambda f: json.loads(gzip.decompress((FX / f).read_bytes()))  # noqa: E731
    monkeypatch.setattr(era5, "fetch", lambda p, la, lo: gz("era5_daily_tmax_delhi.json.gz"))
    monkeypatch.setattr(ghcn, "search", lambda la, lo, types: ghcn.parse_search(json.loads(
        (FX / "ghcn_search_delhi.json").read_text())))
    monkeypatch.setattr(ghcn, "fetch", lambda sid, types: gz("ghcn_daily_tmax_safdarjung.json.gz"))
    t = tools.detect_trend("air_temp_max", 28.58, 77.21, source=source)
    p = t["projection"]
    assert p["available"] is True and t["source"]["id"] == source
    assert p["baseline_record"] == {"id": source, "name": name} == {k: t["source"][k] for k in ("id", "name")}
    assert p["models_note"] == RAW
