"""MCP get_projection (web/design/16-plain-language.md §5): what experts project for a place, built from the projection
detect_trend already carries. `plain` is the stats lane's (earthtrends/stats/plain.py); this adds the fields behind
it. Bad input is a ValueError with a plain message (mcp_server turns it into a ToolError). Ask gives the same answer's
lines for the year and emissions path its model passes (for_ask)."""

import re
from datetime import date
from decimal import Decimal

from earthtrends.agent import tools
from earthtrends.stats.guidance import DISCLAIMER_PROJECTION, sig2
from earthtrends.stats.plain import BASE, NB, THING, range_text, scenario_lines, spoken
from earthtrends.stats.projection import more_than_today  # the readouts' own "more than today": sea level only
from earthtrends.stats.trend import PROJECTION

YEAR = 2050
SEA_YEARS = tuple(range(2020, 2151, 10))
CMIP6_YEARS = (2030, 2050, 2090)
SEA_YEARS_TEXT = "Sea-level projections are given for 2020 to 2150, every ten years."
CMIP6_YEARS_TEXT = ("Climate-model projections are given for 2030, 2050 and 2090, each the average of the twenty "
                    "years around it.")  # no brackets, and no number but its years: Ask says it too
NAMED = {"low": "ssp126", "intermediate": "ssp245", "high": "ssp370", "very high": "ssp585"}
PATHS = {  # AR6 WGI SPM Box SPM.1, in plain words
    "ssp126": "Low emissions (SSP1-2.6): the world's emissions fall to net zero around or after 2050.",
    "ssp245": "Intermediate emissions (SSP2-4.5): emissions stay around today's level until about 2050, then fall "
              "slowly.",
    "ssp370": "High emissions (SSP3-7.0): emissions roughly double from today's level by 2100.",
    "ssp585": "Very high emissions (SSP5-8.5): emissions roughly double from today's level by 2050."}
ONE_OF_FOUR = " It is one of four paths the IPCC uses; experts give no odds for which one happens."
LOW_CONFIDENCE = " Experts have low confidence in it: it adds ice-sheet loss that is hard to predict."
AFTER_2100 = "AR6 values after 2100 come from a different set of model runs."
WORDS = {"sea_level": ("higher", "lower"), "air_temp": ("warmer", "cooler"), "air_temp_max": ("hotter", "cooler"),
         "precip": ("more rain", "less rain")}
UNIT = {"sea_level": f"{NB}cm", "precip": "%"}  # else °C
SINCE = f"than the {BASE} average"
MODEL_KIND = ("range across climate models (10th–90th percentile): 8 in 10 models fall inside it; it shows how much "
              "they agree, not how likely it is")
MODELS_DISAGREE = "climate models disagree on wetter or drier here"  # the plain line's words (rain)
KEYS = ("available", "plain", "variable", "measure", "place", "when", "scenario", "typical", "likely_range",
        "model_range", "high_end", "today_level", "details", "disclaimer", "why")


def _d(v) -> Decimal:
    return Decimal(repr(float(v)))


def _about(variable: str, x, k: Decimal) -> str:
    """"about 36 cm higher than the 1995 to 2014 average" (x in the projection's units, k to display units)."""
    unit = UNIT.get(variable, NB + "°C")
    s = sig2(_d(x) * k, unit)
    if not s:
        return f"about the same as the {BASE} average"
    return f"about {abs(s):f}{unit} {WORDS[variable][s < 0]} {SINCE}"


def _span(variable: str, lo, hi, k: Decimal) -> str:
    """"between 27 and 46 cm higher than the 1995 to 2014 average", rounded as the plain lines round it."""
    return f"{range_text(variable, _d(lo) * k, _d(hi) * k, UNIT.get(variable, NB + '°C'))} {SINCE}"


def _none(variable: str, measure: str, place: dict, why: str) -> dict:
    return {**dict.fromkeys(KEYS), "available": False, "plain": [spoken(why)], "variable": variable, "measure": measure,
            "place": place, "why": why}


def _row(p: dict, scenario: str | None, sea: bool) -> dict:
    s = (scenario or "intermediate").strip().lower().removesuffix(" emissions")
    sid = (f"{NAMED[s]}_medium" if sea else NAMED[s]) if s in NAMED else s
    row = next((x for x in p["scenarios"] if x["id"] == sid), None)
    if row is None:
        raise ValueError(f"Unknown scenario {scenario!r}. Use low, intermediate, high or very high, or one of: "
                         f"{', '.join(x['id'] for x in p['scenarios'])}.")
    return row


def get_projection(variable: str, lat: float, lon: float, scenario: str | None = None, year: int | None = None,
                   source: str | None = None) -> dict:
    names = {v["id"]: v["name"].split(" (")[0] for v in tools.list_variables()}
    if variable not in names:
        raise ValueError(f"Unknown variable {variable!r}. Choose one of: {', '.join(names)}.")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"Latitude must be between -90 and 90 and longitude between -180 and 180, got {lat} and "
                         f"{lon}.")
    if variable == "water_storage":  # no expert projection: nothing to fetch
        return _none(variable, names[variable], {"name": None, "lat": lat, "lon": lon}, PROJECTION[variable])
    sea = variable == "sea_level"
    year = YEAR if year is None else year
    if year not in (SEA_YEARS if sea else CMIP6_YEARS):
        raise ValueError(SEA_YEARS_TEXT if sea else CMIP6_YEARS_TEXT)
    # compare=False: the other records go unused here
    return from_result(tools.detect_trend(variable, lat, lon, source=source, compare=False), scenario, year)


def from_result(r: dict, scenario: str | None, year: int) -> dict:
    """get_projection's answer, from a detect_trend result. `year` is one the data give (SEA_YEARS, CMIP6_YEARS)."""
    variable, p = r["variable"], r["projection"]
    measure = next(v["name"].split(" (")[0] for v in tools.list_variables() if v["id"] == variable)
    sea = variable == "sea_level"
    if not p.get("available"):
        return _none(variable, measure, r["place"], p["why"])
    row = _row(p, scenario, sea)
    if sea:
        i, qs, k = p["years"].index(year), ("p05", "p17", "p50", "p83", "p95"), Decimal("0.1")  # mm shown in cm
        when = {"year": year, "start": None, "end": None, "text": f"by {year}",
                "note": AFTER_2100 if year > 2100 else None}
    else:
        i, qs, k = CMIP6_YEARS.index(year), ("p10", "p50", "p90"), Decimal(1)
        win = p["windows"][i]
        when = {"year": year, "start": win["start"], "end": win["end"],
                "text": f"around {year} (the {win['start']} to {win['end']} average)", "note": None}
    at = {x: row[x][i] for x in qs}
    typical = likely = spread = high = None
    if None not in at.values():  # a row with no value at this year has only its one plain line
        if sea:
            typical = {"value": at["p50"], "units": p["units"], "text": _about(variable, at["p50"], k),
                       "kind": "the experts' middle estimate (50th percentile)",
                       # plain line 3's "still rising about 8.6 mm a year": the row's own rate at this year
                       "rate_mm_per_year": row["rate"]["p50"][i]}
            if row["confidence"] == "medium":
                likely = {"low": at["p17"], "high": at["p83"], "units": p["units"],
                          "text": _span(variable, at["p17"], at["p83"], k),
                          "kind": "likely range: about a 2 in 3 chance, medium confidence"}
            high = {"value": at["p95"], "units": p["units"],
                    "text": f"The high end the experts give for {year} on this path is {_about(variable, at['p95'], k)} "
                            f"(their 95th percentile). {p['caveat']}",
                    "kind": "95th percentile"}
        else:
            models = row["models"][i]
            typical = {"value": at["p50"], "units": p["units"], "text": _about(variable, at["p50"], k),
                       "kind": f"the middle of {models} climate models (50th percentile)"}
            spread = {"low": at["p10"], "high": at["p90"], "units": p["units"],
                      "text": _span(variable, at["p10"], at["p90"], k), "kind": MODEL_KIND, "models": models,
                      "agree": None if row["agree"] is None else row["agree"][i],
                      "disagree": None if row["disagree"] is None else row["disagree"][i]}
            if spread["disagree"]:  # rain: the middle value's sign is not agreed on, so its text gives no amount
                typical["text"] = f"{MODELS_DISAGREE}: 8 in 10 of them put {THING[variable]} {spread['text'].replace(' rain', '')}"
            high ={"value": at["p90"], "units": p["units"],
                    "text": f"The {'wetter' if variable == 'precip' else 'high'} end of the climate models' range for "
                            f"around {year} on this path is {_about(variable, at['p90'], k)}; 9 in 10 models are at or "
                            f"below it.",
                    "kind": "90th percentile across models"}
    src, now = r["source"], r.get("now")
    return {
        "available": True,
        # the climate models' note (CMIP6 temperature and hottest day) after the lines, so a reader who is given only
        # `plain` still hears it; not when this row has no value to give
        "plain": scenario_lines(variable, p, row, year) + ([p["models_note"]] if p.get("models_note") and typical
                                                           else []),
        "variable": variable,
        "measure": measure,
        "place": r["place"],
        "when": when,
        "scenario": {"id": row["id"], "code": row["code"], "name": row["name"], "confidence": row.get("confidence"),
                     "plain": PATHS[row["id"][:6]] + ONE_OF_FOUR
                     + (LOW_CONFIDENCE if row["id"].endswith("_low") else "")},
        "typical": typical,
        "likely_range": likely,
        "model_range": spread,
        "high_end": high,
        "today_level": None if now is None else {
            "value": now["value"], "units": now["units"], "text": now["text"], "label": now["label"],
            "compared_with": p["baseline"]["text"], "vs_typical": (more_than_today(variable, at["p50"], now) or {}).get("text"),
            "approximate": True},
        "details": {
            "baseline": {"text": p["baseline"]["text"], "years": p["baseline"]["years"],
                         "record": {x: src.get(x) for x in ("id", "name")}},
            "quantiles": at,
            "all_scenarios": [{"id": x["id"], "code": x["code"], "name": x["name"], "confidence": x.get("confidence"),
                               **{y: x[y][i] for y in qs}, **({} if sea else {"models": x["models"][i]})}
                              for x in p["scenarios"]],
            "parts": p.get("drivers"),  # sea level: 2050 on the default scenario, whichever is asked
            "location": p["location"],
            "caveat": p["caveat"],
            "models_note": p.get("models_note"),
            "check": p.get("check"),
            "source": p["source"],
            "observed_source": {x: src.get(x) for x in ("id", "name", "url", "record_url")}},
        "disclaimer": DISCLAIMER_PROJECTION,
        "why": None,
    }


# ---- Ask: the future year and emissions path its model read in the question (design 16 §4) ----

PATHS_TEXT = "The experts' projections here cover four emissions paths: low, intermediate, high and very high."


def _nearest(r: dict, y: int) -> int:
    """The year the data give that is nearest to `y` (CMIP6: the middle of the nearest 20-year window)."""
    if r["variable"] == "sea_level":
        return min(SEA_YEARS, key=lambda x: abs(x - y))
    return min(r["projection"]["windows"], key=lambda w: max(w["start"] - y, y - w["end"], 0))["mid"]


def _path(emissions) -> tuple[str, bool]:
    """(NAMED's name for an `emissions` argument, True), or (the nearest one, False) for a path we don't have: by a
    code's last two digits, its forcing ("RCP8.5", "SSP1-1.9"), else by the word ("very low", "highest")."""
    s = re.sub(r"[\W_]+|emissions?|path(?:way)?|scenario", "", str(emissions).lower())
    if name := next((n for n, sid in NAMED.items() if s == n.replace(" ", "") or s.startswith(sid)), None):
        return name, True
    if m := re.search(r"[0-9]{2}$", s):
        return min(NAMED, key=lambda n: abs(int(NAMED[n][-2:]) - int(m[0]))), False
    return "low" if "low" in s else "very high" if "high" in s else "intermediate", False


def for_ask(r: dict, year, emissions) -> dict | None:
    """get_projection's lines for the `future_year` and `emissions` Ask's model passed, at this detect_trend result's
    place and measurement; None when it passed neither, or there is no projection (the result's own plain lines say
    why). A year alone keeps the default path, a path alone keeps 2050. A year that isn't after this one ("since 1990")
    counts as none. One the data don't have is never swapped silently: `note` says what they cover, and line 1 names the
    nearest there is. The models' note is guidance.note's: `models_note` says whether these lines give a future it
    belongs to."""
    p = r.get("projection") or {}
    try:
        want = int(year or 0)
        if want <= date.today().year:
            year, want = None, YEAR
    except (TypeError, ValueError, OverflowError):  # not a year at all: the note, then 2050
        want = None
    if not p.get("available") or not (year or emissions):
        return None
    years, covered = (SEA_YEARS, SEA_YEARS_TEXT) if r["variable"] == "sea_level" else (CMIP6_YEARS, CMIP6_YEARS_TEXT)
    path, known = _path(emissions or "intermediate")
    g = from_result(r, path, _nearest(r, YEAR if want is None else want))
    return {"note": [covered] * (want not in years) + [PATHS_TEXT] * (not known),
            "plain": [x for x in g["plain"] if x != p.get("models_note")],
            "after": g["when"]["note"],
            "when": g["when"]["text"],
            "scenario": f"{g['scenario']['name']} ({g['scenario']['code']})",
            "disagree": bool((g["model_range"] or {}).get("disagree")),
            "models_note": bool(p.get("models_note") and g["typical"])}
