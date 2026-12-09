"""MCP get_projection (web/design/16-plain-language.md §5): what experts project for a place, built from the projection
detect_trend already carries. `plain` is the stats lane's (earthtrends/stats/plain.py); this adds the fields behind
it. Bad input is a ValueError with a plain message (mcp_server turns it into a ToolError). Ask gives the same answer's
lines for the year and emissions path a question names (asked, for_question)."""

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


# ---- Ask: what a question asks about the future and the past (design 16 §4) ----

PATHS_TEXT = "The experts' projections here cover four emissions paths: low, intermediate, high and very high."
MAX_ASKED = 4  # year and path pairs answered at once: all four paths, or two years on two paths
LAST_YEAR = 2300  # a later "year" is some other number
_Y = r"2[0-3]\d\d(?:s\b)?"
# A year after a time word ("by 2100"), two or more joined ("2050 and 2100") or a decade ("the 2090s"); never a bare
# number ("a 2100 square foot house", "2100 Broadway") or an amount ("to 2100 square feet").
_YEARS = re.compile(r"(\b(?:in|by|around|until|till|through|to|for|year|after|before|beyond|between)\s+(?:the\s+)?)?"
                    rf"(?<![\w.,$€£-])({_Y}(?:(?:\s*(?:,|and|or|to|with|vs\.?|[-–])\s*)+{_Y})*)"
                    r"(?![\w%°]|[.,]\d|\s*(?:sq\b|square|f(?:ee|oo)?t\b|dollars?|people|[cmk]?m\b|met(?:re|er)|mile))", re.I)
_IN_YEARS = re.compile(r"\b(?:in|next)\s+(\d{1,3})\s+years?\b", re.I)  # "in 50 years", "over the next 30 years"
_OF = r"[ -](?:(?:in|of)[ -])?(?:the[ -]|this[ -])?(?:21st[ -])?century\b"
_PERIODS = ((re.compile(rf"\b(?:end|later?){_OF}", re.I), 2100), (re.compile(rf"\bmid(?:dle)?{_OF}", re.I), 2050))

_LEVEL = r"(?:very[ -](?:high|low)|high(?:est)?|low(?:est)?|intermediate|medium|moderate)"
_LEVELS = rf"{_LEVEL}(?:-?(?:\s*,\s*(?:(?:and|or)\s+)?|\s+(?:and|or|to|versus|vs\.?)\s+){_LEVEL})*"
# "very high emissions", "a low or high emissions path"; "if emissions are (stay, turn out to be) very high"
_PATH = re.compile(rf"\b({_LEVELS})[ -]+(?:(?:carbon|co2|greenhouse[ -]gas)[ -]+)?(?:emissions?|path(?:way)?s?|scenarios?)\b"
                   r"|\bemissions?\s+(?:(?:are|is|were|be|been|being|stay|stayed|remain|keep|kept|get|go|going|become"
                   rf"|continue|turn|out|to|still|at|on|a|the|too|so)\s+){{0,6}}({_LEVELS})\b|\b((?:(?:worst|best)(?:[ -]| and | or ))+case)\b", re.I)
_SAME = {"highest": "very high", "worst": "very high", "lowest": "low", "best": "low", "medium": "intermediate",
         "moderate": "intermediate"}  # our highest and lowest path
_CODES = re.compile(r"\b(ssp|rcp)[\s-]?(\d(?:[\s.‐‑–-]?\d){0,2})\b", re.I)

# About the past: "How much has the sea risen?", "since 1990", "rising faster than predicted"; not "I have a house", nor
# "How much will it have risen by 2100?" (_WILL_HAVE; "Could you tell me how much ..." is only polite).
_PAST = re.compile(r"(?<!\bI )(?<!\bwe )(?<!\byou )(?<!\bthey )\b(?:has|have|had|did)\s+(?!(?:an?|to|you|we|I|my|our)\b)\w"
                   r"|\bsince (?:the )?(?:1[5-9]|20)\d\d|\bso far\b|\balready\b|\bago\b|\bin the past\b"
                   r"|\b(?:last|past) (?:[\w-]+ ){0,2}(?:years?|decades?|century)\b"
                   r"|\bthan (?:predicted|projected|expected|forecast)\b", re.I)
_WILL_HAVE = re.compile(r"\b(?:will|would|could|might)\b(?! you)[^,.;?!]*?\bhave\b", re.I)
# A follow-up that leans on the turn before it: "What about Jakarta?", "With high emissions?", "Say it simply."
_FOLLOW_UP = re.compile(r"\s*(?:ok(?:ay)?\b[,.]?\s*)?(?:and|so|but|then|with|under|if|what about|how about|what if"
                        r"|in (?:simple|plain|everyday)|what (?:does|do) (?:it|that|this)"
                        r"|(?:can you |please )?(?:explain|say|put)(?: (?:it|that|this))? (?:simply|in|like))\b", re.I)


def _past(text: str) -> bool:
    return bool(_PAST.search(_WILL_HAVE.sub(" ", text)))


def _years(text: str) -> list[int]:
    now, ys = date.today().year, {y for rx, y in _PERIODS if rx.search(text)}
    for time, run in _YEARS.findall(text):
        some = re.findall(r"\d{4}", run)
        if time or len(some) > 1 or run[-1] in "sS":
            ys |= set(map(int, some))
    for m in _IN_YEARS.finditer(text):  # "How much has it risen in 50 years?" looks back
        if not _past(re.split(r"[,.;?!]|\band\b", text[:m.start()])[-1]):
            ys.add(now + int(m[1]))
    return sorted(y for y in ys if now < y <= LAST_YEAR)


def _paths(text: str) -> list[str]:
    """NAMED's names; a path we have no data for ("very low", "rcp85", "ssp119") stays as it is, outside NAMED."""
    codes = {sid: name for name, sid in NAMED.items()}
    out = [kind.lower() + re.sub(r"\D", "", digits) for kind, digits in _CODES.findall(text)]
    for m in _PATH.finditer(re.sub(r"\bhow (?:high|low)\b", " ", text, flags=re.I)):  # "How high ..." names no path
        out += [re.sub(r"[ -]+", " ", x.lower()) for x in re.findall(rf"{_LEVEL}|worst|best", m[0], re.I)]
    return list(dict.fromkeys(codes.get(x) or _SAME.get(x, x) for x in out))


def asked(question: str, history=()) -> tuple[list[int], list[str], bool]:
    """(future years, emissions paths, about the past) for a question; it can be about both. A follow-up takes what it
    doesn't name from the turn before it ("... in 2100?", then "And if emissions are very high?"), but one about the
    past takes no future, and one about the future no past."""
    years, paths, past = [], [], False
    for turn in [question, *(m["content"] for m in reversed(history) if m["role"] == "user")]:
        past = not (years or paths) and _past(turn)
        years, paths = years or _years(turn), paths or _paths(turn)
        if past or not _FOLLOW_UP.match(turn):
            break
    return years, paths, past


def _nearest(r: dict, y: int) -> int:
    """The year the data give that is nearest to `y` (CMIP6: the middle of the nearest 20-year window)."""
    if r["variable"] == "sea_level":
        return min(SEA_YEARS, key=lambda x: abs(x - y))
    return min(r["projection"]["windows"], key=lambda w: max(w["start"] - y, y - w["end"], 0))["mid"]


def for_question(r: dict, years: list[int], paths: list[str]) -> dict | None:
    """get_projection's lines for the years and paths a question names, at this detect_trend result's place and
    measurement; None when it names none, or there is no projection (the result's own plain lines say why). A year
    alone keeps the default path, a path alone keeps 2050. A year the data don't give takes the nearest one they do,
    and a path they don't have the default one; `note` then says what they cover. One year and path: all its lines;
    more: line 1 of each (the `first` lines of `plain`), the last MAX_ASKED of them, so the last year asked for is
    always there. `given`: the years and paths asked for, when every one has its value here (denies). The models' note
    is guidance.note's: `models_note` says whether a line here gives a future it belongs to."""
    p = r.get("projection") or {}
    if not p.get("available") or not (years or paths):
        return None
    sea, known = r["variable"] == "sea_level", [x for x in paths if x in NAMED]
    pairs = [(x, y) for y in dict.fromkeys(_nearest(r, y) for y in years or [YEAR]) for x in known or [None]]
    got = [from_result(r, x, y) for x, y in pairs[-MAX_ASKED:]]
    note = [SEA_YEARS_TEXT if sea else CMIP6_YEARS_TEXT] if set(years) - set(SEA_YEARS if sea else CMIP6_YEARS) else []
    note += [PATHS_TEXT] if len(known) < len(paths) else []
    lines = [[x for x in g["plain"] if x != p.get("models_note")] for g in got]
    return {"note": " ".join(note),
            "plain": lines[0] if len(got) == 1 else [x[0] for x in lines],
            "first": len(got),
            "after": AFTER_2100 if any(g["when"]["note"] for g in got) else "",
            "when": ", ".join(dict.fromkeys(g["when"]["text"] for g in got)),
            "scenario": ", ".join(dict.fromkeys(f"{g['scenario']['name']} ({g['scenario']['code']})" for g in got)),
            "disagree": any((g["model_range"] or {}).get("disagree") for g in got),
            "models_note": bool(p.get("models_note")) and any(g["typical"] for g in got),
            "given": None if note or not all(g["typical"] for g in got) else
            {"years": [y for y in years if y in {g["when"]["year"] for g in got}], "paths": known}}


# ---- a sentence of the model's that says we have no projection for what the opening gives ----

_THING = r"(?:projection|figure|estimate|value|number)s?\b|\bdata\b"
_GAP = r"(?:(?!(?:in|of|to|and|or|for|from|the|change)\b)[\w'’-]+\s+){0,5}?"  # "no very high emissions projection"
_NONE = re.compile(rf"\b(?:no|(?:have|has)(?:n['’]t| not)(?: got)?|there (?:is|are)(?:n['’]t| not))\s+{_GAP}(?:{_THING})"
                   rf"|(?:n['’]t|not)\s+(?:have|give|show|offer|provide)\s+{_GAP}(?:{_THING})"
                   rf"|(?:{_THING}).*?(?:(?:n['’]t|\bnot)\s+(?:yet\s+)?available|\bunavailable)\b", re.I)
# "The projection we have is for 2050, not the end of this century"; "the projection doesn't go to 2100"
_OTHER = re.compile(r"\bprojections?\b.*?(?:n['’]t|\bnot)\s+(?:(?:cover|reach|go|run|extend|for|to|until|up|as|far)\s+)*"
                    rf"((?:the\s+)?(?:end\b|later?\b|{_Y}|{_LEVEL}).*)", re.I)


def denies(sentence: str, r: dict) -> bool:
    """The sentence says we have no projection, and names a year, period or path whose value the opening gives for this
    result. Never one about a gauge (projection.location_note: "no projection at a tide gauge close enough, so ...")."""
    given = (r.get("asked") or {}).get("given")
    if not given or "gauge" in sentence.lower():
        return False
    other = _OTHER.search(sentence)
    about = sentence if _NONE.search(sentence) else other[1] if other else ""
    return (any(str(y) in about for y in given["years"]) or bool(set(_paths(about)) & set(given["paths"]))
            or bool({_nearest(r, y) for y in _years(about)} & set(given["years"])))
