"""Ask after the scientist's review: the projection for the future year and emissions path the model passes to detect_trend,
questions about the past, the page's rates, each record's own page, and places whose records cover different years. The
model is a scripted fake that calls only detect_trend, with the arguments a test gives it. The records are made up
(tests/fixtures/rework); the projections are the real AR6 and CMIP6 packs. Offline; every expected figure comes from the
code, never typed here."""
import inspect
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evals import run
from earthtrends import mcp_server
from earthtrends.agent import guidance, loop, projection_answer, prompts, providers, ratelimit, tools
from earthtrends.app import app
from earthtrends.stats import compute_trend
from earthtrends.stats.plain import scenario_lines
from earthtrends.stats.projection import MODELS_NOTE

RW = Path(__file__).parent / "fixtures" / "rework"


def trend(name, place=None, record_url=None, start=None):
    """compute_trend on a fixture's series, moved to another place or gauge, or cut to start later."""
    s = {k: v for k, v in json.loads((RW / f"{name}.json").read_text())["series"].items() if k != "anomaly"}
    if start:
        i = next(j for j, t in enumerate(s["times"]) if t >= start)
        s |= {k: s[k][i:] for k in ("times", "values", "flags") if isinstance(s.get(k), list)}
    s["place"] = place or s["place"]
    s["source"] = {**s["source"], "record_url": record_url or s["source"]["record_url"]}
    return compute_trend(s)


GAUGE = "https://tidesandcurrents.noaa.gov/stationhome.html?id="
BATTERY = trend("battery_sea_level")
SANDY_HOOK = trend("battery_sea_level", {"name": "Sandy Hook", "lat": 40.4669, "lon": -74.0094}, GAUGE + "8531680")
DELHI = trend("princeton_air_temp", {"name": "Delhi", "lat": 28.61, "lon": 77.21})
PRINCETON, PUNJAB = trend("princeton_air_temp"), trend("grace_water_storage")


def args(r):
    return {"variable": r["variable"], "lat": r["place"]["lat"], "lon": r["place"]["lon"]}


def wants(year=None, path=None, about=None):
    """Ask's own detect_trend arguments, as the model passes them: only the ones it has."""
    return {k: v for k, v in (("future_year", year), ("emissions", path), ("about", about)) if v is not None}


@pytest.fixture
def ask(monkeypatch):
    class Fake:
        script, starts, seen = [], [], []

        def __init__(self, model):
            pass

        def start(self, system, question, tools, history=()):
            Fake.starts.append(question)

        def step(self):
            return Fake.script.pop(0)

        def add_tool_results(self, results):
            Fake.seen.append([x["content"] for x in results])

    def step(text=None, calls=()):
        return {"text": text, "tool_calls": list(calls),
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost_usd": 0.0}}

    def load(results, *texts, extra=None):
        """One step that calls detect_trend for every result, then the model's replies. `extra`: Ask's own arguments,
        for every call, or a list with one per call. The shared tool takes none of them: it would raise."""
        by = {tuple(args(r).values()): r for r in results}
        monkeypatch.setattr(tools, "detect_trend", lambda variable, lat, lon, start=None, end=None, source=None:
                            by[variable, lat, lon])
        more = extra if isinstance(extra, list) else [extra or {}] * len(results)
        Fake.script = [step(calls=[{"id": str(i), "name": "detect_trend", "arguments": args(r) | x, "arguments_error": None}
                                   for i, (r, x) in enumerate(zip(results, more, strict=True))]), *map(step, texts)]
        Fake.starts, Fake.seen = [], []

    def go(question, results, *texts, extra=None, **kw):
        load(results, *texts, extra=extra)
        out = loop.ask(question, model="fake:m", **kw)
        assert Fake.script == []  # every reply was read
        # what the visitor reads passes the loop's and the scorer's own number, period and link checks
        assert loop.invented_numbers(out["answer"], loop.model_results(out["tool_calls"])) == []
        checks = run.check({"id": "x", "question": question, "expect_tool": "detect_trend"}, out)
        assert checks["numbers"] and checks["links"] and checks["source_named"] and checks.get("wording", True), checks
        return out["answer"]
    monkeypatch.setitem(providers.PROVIDERS, "fake", Fake)
    go.fake, go.load = Fake, load
    return go


def lines(r, path, year):
    """The stats lane's own lines for a path and year, not read through get_projection."""
    sid = projection_answer.NAMED[path] + ("_medium" if r["variable"] == "sea_level" else "")
    return scenario_lines(r["variable"], r["projection"], next(s for s in r["projection"]["scenarios"] if s["id"] == sid), year)


def lead(answer):
    return answer.split("\n\n")[0].splitlines()


# ---- the reviewer's three questions: the year and path asked for, when the model calls only detect_trend ----

REVIEW = [("How high could the sea be in 2100 if emissions are very high?", SANDY_HOOK, "very high", 2100),
          ("How high will the sea be in New York in 2100?", BATTERY, "intermediate", 2100),
          ("How hot could Delhi get by 2090 if emissions are high?", DELHI, "high", 2090)]


def opening(r, want):
    return [f"{r['meaning']['headline']} {want[0]}", *want[1:]]


@pytest.mark.parametrize("question,r,path,year", REVIEW)
def test_the_answer_gives_the_year_and_path_the_model_passes(ask, question, r, path, year):
    want, extra = lines(r, path, year), wants(year, None if path == "intermediate" else path, "future")
    assert str(year) in want[0] and f"the {path} emissions path" in want[0]
    typed = ask(question, [r], f"{r['meaning']['comparison']} [GUIDANCE]", extra=extra)
    view = ask.fake.seen[0][0]  # the model reads the same lines, their year and path, and that code writes them
    assert view["plain"] == want and str(year) in view["projection"]["when"]
    assert view["projection"]["scenario"].startswith(f"{path} emissions (SSP")
    assert view["projection"]["written"] == guidance.WRITTEN
    simple = ask(question + " Explain in simple words.", [r], "[GUIDANCE]", extra=extra)
    voice = ask(question + " Explain in simple words.", [r], "[GUIDANCE]", extra=extra, voice=True)
    for a in (typed, simple, voice):
        assert lead(a)[:len(want)] == opening(r, want) and "2050" not in "\n".join(lead(a))
        assert a.count(MODELS_NOTE) + a.count(guidance.VOICE_NOTE) == (1 if r["variable"] == "air_temp" else 0)


def test_sandy_hook_is_the_reviewers_projection():
    row = next(s for s in SANDY_HOOK["projection"]["scenarios"] if s["id"] == "ssp585_medium")
    i = SANDY_HOOK["projection"]["years"].index(2100)
    assert [row[k][i] for k in ("p50", "p17", "p83")] == [1119, 909, 1430]


@pytest.mark.parametrize("question", [REVIEW[0][0], "Was this the hottest summer in 50 years in Delhi?",
                                      "I'm building a school for 2200 students by the sea. Is it rising?"])
def test_code_reads_no_year_or_path_in_the_question(ask, question):
    """With no arguments: 2050, the default path and today's order, whatever the words; no restart."""
    for r in (BATTERY, DELHI):
        assert r["plain"] == lines(r, "intermediate", 2050)
        for extra in (None, wants(about="future"), {"future_year": None, "emissions": "", "about": None}):
            assert lead(ask(question, [r], "[GUIDANCE]", extra=extra))[:3] == opening(r, r["plain"])
            assert ask.fake.starts == [question]


def test_a_follow_up_with_no_lookup_is_no_restart(ask):
    ask.load([], "unused")
    ask.fake.script = [{"text": "Warmer water takes up more room.", "tool_calls": [],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost_usd": 0.0}}]
    history = [{"role": "user", "content": REVIEW[1][0]}, {"role": "assistant", "content": "By 2100 ..."}]
    a = loop.ask("But why is the sea rising?", model="fake:m", history=history)["answer"]
    assert a == "Warmer water takes up more room." and ask.fake.starts == ["But why is the sea rising?"]


def test_simple_words_after_a_question_about_2100_stay_on_2100(ask):
    """A reply with no lookup is asked again once, told to keep the earlier year and path."""
    question, r, path, year = REVIEW[0]
    ask.load([r], "[GUIDANCE]", extra=wants(year, path))
    ask.fake.script.insert(0, {"text": "It means higher tides.", "tool_calls": [],
                               "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost_usd": 0.0}})
    history = [{"role": "user", "content": question}, {"role": "assistant", "content": "By 2100 ..."}]
    a = loop.ask("What does that mean? Explain in simple words.", model="fake:m", history=history)["answer"]
    assert ask.fake.starts[1].endswith("Keep the earlier question's future_year and emissions unless this one names others.")
    assert ask.fake.script == [] and lead(a) == opening(r, lines(r, path, year))


@pytest.mark.parametrize("year", [1990, 2010, 2020, -5, 0, "1990", date.today().year])
def test_a_year_that_is_not_in_the_future_counts_as_none(ask, year):
    """"Since 1990" passed as future_year never gives "By 2020, experts project ..."."""
    for r in (BATTERY, DELHI):
        assert guidance.for_ask(r, wants(year)) == r  # as with no argument: 2050, no note
        assert lead(ask("q", [r], "[GUIDANCE]", extra=wants(year, "high")))[:3] == opening(r, lines(r, "high", 2050))
    assert lead(ask("q", [BATTERY] * 2, "[GUIDANCE]", extra=[wants(year), wants(2100)])) == opening(
        BATTERY, lines(BATTERY, "intermediate", 2100))  # nor does it add a 2050 line beside a year asked for


def test_next_year_is_a_future_one():
    assert guidance.for_ask(BATTERY, wants(date.today().year + 1))["asked"]["when"].startswith("by 20")


def test_2050_is_passed_when_the_question_names_it(ask):
    """A call without a year adds no line beside one for 2100, so the schema asks for 2050 by name."""
    assert "Pass 2050 too when the question names it." in loop.TOOLS[1]["parameters"]["properties"]["future_year"]["description"]
    a = ask("How high in 2050 and 2100?", [BATTERY] * 2, "[GUIDANCE]", extra=[wants(2050), wants(2100)])
    assert lead(a) == opening(BATTERY, [lines(BATTERY, "intermediate", y)[0] for y in (2050, 2100)])


def test_a_path_alone_keeps_2050(ask):
    assert lead(ask("And in the worst case?", [BATTERY], "[GUIDANCE]", extra=wants(path="very high"))) == opening(
        BATTERY, lines(BATTERY, "very high", 2050))


def test_the_model_s_own_sentences_stay(ask):
    """Deleting a false denial could delete a true warning: code removes no sentence about the projection."""
    warning = "There is no projection at a tide gauge close enough, so local sinking may differ."
    assert warning in ask(REVIEW[0][0], [SANDY_HOOK], f"{warning} [GUIDANCE]", extra=wants(2100, "very high"))


def test_the_three_arguments_are_asks_alone(ask):
    own = loop.TOOLS[1]["parameters"]["properties"]
    assert set(own) - set(loop.TREND_ARGS) == {"future_year", "emissions", "about"}
    assert own["emissions"]["enum"] == list(projection_answer.NAMED)
    assert not set(wants(1, 1, 1)) & set(inspect.signature(tools.detect_trend).parameters)
    assert not set(wants(1, 1, 1)) & set(inspect.signature(mcp_server.detect_trend).parameters)
    for k in wants(1, 1, 1):  # a call written out as text is still caught, whichever argument comes first
        assert loop.TOOL_NAME.search(f"detect_trend({k}=2100")


def test_the_model_knows_today_s_date():
    assert prompts.system_prompt([]).endswith(f"Today's date is {date.today().isoformat()}.")


def test_a_retry_keeps_the_lines_asked_for(ask):
    question, r, path, year = REVIEW[0]
    a = ask(question, [r], "It could rise 987 mm.", "It has been rising. [GUIDANCE]", extra=wants(year, path, "both"))
    assert lead(a) == [f"{r['meaning']['headline']} {guidance.total(r)}", *lines(r, path, year)]
    assert "987" not in a and json.dumps(guidance.for_ask(r, wants(year, path))["asked"]["when"]) in ask.fake.starts[-1]


@pytest.mark.parametrize("r,year", [(BATTERY, 2200), (DELHI, 2070), (BATTERY, 1987)])
def test_an_argument_gives_the_number_check_nothing(ask, r, year):
    """The year the model passed is in no result, so a figure made from it is caught, and the retry's text is used."""
    a = ask("q", [r], f"It could rise {year} mm.", "It has been rising. [GUIDANCE]", extra=wants(year))
    assert loop.INVENTED_ASK.format(numbers=year) in ask.fake.starts[-1] and str(year) not in lead(a)[0]
    assert float(year) not in loop._pool([loop.model_view(guidance.for_ask(r, wants(year)))], [])


def test_saying_so_is_fine_when_there_is_no_projection(ask):
    """Water storage has none: its line says why, whatever year is asked, and the model may say so too."""
    a = ask("How much water will Punjab have in 2100?", [PUNJAB], "We have no projection for it. [GUIDANCE]",
            extra=wants(2100, "high", "future"))
    assert PUNJAB["plain"][0] in lead(a)[0] and len(ask.fake.starts) == 1


def test_a_retry_tells_the_model_the_visitor_saw_nothing(ask):
    """The apology for "an earlier figure" answered the retry prompt ("Your first answer stated numbers ..."), and a
    flagged number cut out of its sentence leaves a broken one. Every retry now rules both out."""
    ask("Is sea level rising in New York?", [BATTERY], "It rose 987 mm.", "It has been rising.")
    assert loop.INVENTED_ASK.format(numbers="987") + loop.UNSEEN in ask.fake.starts[-1]
    assert "no apology" in loop.UNSEEN and "whole sentences" in loop.UNSEEN
    assert loop.UNSEEN in loop.RETRY and loop.UNSEEN in loop.NO_TOOL


# ---- years and paths the data don't have: what get_projection says, and the nearest there is ----

YEARS = {"sea_level": projection_answer.SEA_YEARS_TEXT, "air_temp": projection_answer.CMIP6_YEARS_TEXT}


@pytest.mark.parametrize("r,asked_for,year", [
    (DELHI, 2070, 2050), (DELHI, 2075, 2090), (DELHI, 2100, 2090),  # 2070: 2060 is nearer than 2081
    (BATTERY, 2096, 2100), (BATTERY, 2300, 2150), (BATTERY, 10**30, 2150), (BATTERY, "2300", 2150),
    (DELHI, "the 2090s", 2050), (BATTERY, [2100], 2050), (BATTERY, float("inf"), 2050)])  # no year: what there is, 2050
def test_a_year_the_data_lack_says_what_they_cover_then_the_nearest(ask, r, asked_for, year):
    want = lines(r, "intermediate", year)
    a = ask("What will it be like there?", [r], "[GUIDANCE]", extra=wants(asked_for))
    assert lead(a)[:3] == opening(r, [f"{YEARS[r['variable']]} {want[0]}", *want[1:]])
    assert str(year) in want[0] and (projection_answer.AFTER_2100 in a) is (year > 2100)


@pytest.mark.parametrize("said,path", [
    ("very low", "low"), ("SSP1-1.9", "low"), ("RCP4.5", "intermediate"), ("rcp60", "high"), ("RCP8.5", "very high"),
    ("extremely high", "very high"), ("SSP5", "intermediate"), ("business as usual", "intermediate"), (7, "intermediate")])
def test_a_path_we_do_not_have_says_which_there_are_then_the_nearest(ask, said, path):
    want = lines(BATTERY, path, 2100)
    a = ask("How high will the sea be in 2100?", [BATTERY], "[GUIDANCE]", extra=wants(2100, said))
    assert lead(a) == opening(BATTERY, [f"{projection_answer.PATHS_TEXT} {want[0]}", *want[1:]])
    assert f"on the {path} emissions path" in want[0]


@pytest.mark.parametrize("said", ["very high", "Very High emissions", "very_high", "SSP5-8.5", "ssp585", "ssp585_medium"])
def test_our_own_paths_however_they_are_written(ask, said):
    for r in (BATTERY, DELHI):
        a = ask("q", [r], "[GUIDANCE]", extra=wants(path=said))
        assert lead(a)[0] == opening(r, lines(r, "very high", 2050))[0]


def test_several_years_and_paths_are_one_call_each(ask):
    pairs = [(y, p) for y in (2050, 2100) for p in ("low", "very high")]
    q = "How high will the sea be in 2050 and 2100, with low or very high emissions?"
    a = ask(q, [BATTERY] * 4, "[GUIDANCE]", extra=[wants(*x) for x in pairs])
    want = [lines(BATTERY, p, y)[0] for y, p in pairs]
    assert lead(a) == opening(BATTERY, want)
    assert lead(ask(q, [BATTERY] * 3, "[GUIDANCE]", extra=[{}, wants(2100), wants(2100)])) == opening(
        BATTERY, lines(BATTERY, "intermediate", 2100))  # the same one twice, and a call that names none: one answer
    a = ask(q, [SANDY_HOOK, BATTERY, BATTERY], "[GUIDANCE]", extra=[wants(2100), wants(2050), wants(2100)])
    each = [lines(SANDY_HOOK, "intermediate", 2100)[:1], [lines(BATTERY, "intermediate", y)[0] for y in (2050, 2100)]]
    assert lead(a) == [f"{r['place']['name']}, sea level: {r['meaning']['headline']} {' '.join(x)}"
                       for r, x in zip((SANDY_HOOK, BATTERY), each)]


def test_two_sources_at_one_point_give_one_future_the_default_source_s():
    psmsl = {**SANDY_HOOK, "source": loop.SOURCES["psmsl"]}  # another gauge's projection, asked for first
    calls = [{"name": "detect_trend", "arguments": args(BATTERY), "result": guidance.for_ask(r, wants(2100)), "error": None}
             for r in (psmsl, BATTERY)]
    assert guidance.lead(calls).splitlines() == opening(BATTERY, lines(BATTERY, "intermediate", 2100))


def test_several_places_each_get_the_year_asked_for(ask):
    a = ask("Delhi or Princeton in 2100?", [DELHI, PRINCETON], "[GUIDANCE]", extra=wants(2100, "high"))
    assert a.count(projection_answer.CMIP6_YEARS_TEXT) == 1 and a.count(MODELS_NOTE) == 1  # two places: each note once
    assert [x.endswith(lines(r, "high", 2090)[0]) for x, r in zip(lead(a), (DELHI, PRINCETON))] == [True, True]


def test_no_models_note_when_the_asked_path_has_no_value(ask):
    r = json.loads(json.dumps(PRINCETON))
    low = next(s for s in r["projection"]["scenarios"] if s["id"] == "ssp126")
    for k in ("p10", "p50", "p90"):
        low[k][2] = None
    a = ask("How hot in Princeton in 2090 with low emissions?", [r], "[GUIDANCE]", extra=wants(2090, "low"))
    assert lead(a) == [f"{r['meaning']['headline']} {lines(r, 'low', 2090)[0]}"] and "raw results" not in a


BOTH = "How much has the sea risen, and how high will it be in 2100?"


def test_a_question_about_both_gives_the_total_then_the_year_asked_for(ask):
    want = [f"{BATTERY['meaning']['headline']} {guidance.total(BATTERY)}", *lines(BATTERY, "intermediate", 2100)]
    both = wants(2100, about="both")
    for a in (ask(BOTH, [BATTERY], "[GUIDANCE]", extra=both),
              ask(f"{BOTH} Explain in simple words.", [BATTERY], "[GUIDANCE]", extra=both),
              ask(f"{BOTH} Explain in simple words.", [BATTERY], "[GUIDANCE]", extra=both, voice=True)):
        assert lead(a) == want
    two = lead(ask(BOTH, [SANDY_HOOK, BATTERY], "[GUIDANCE]", extra=both))  # two places: the same order in each one's line
    assert two[1] == f"The Battery, sea level: {' '.join(want[:2])}"


def test_what_values_after_2100_come_from_is_said_once(ask):
    a = ask("How high will the sea be at Sandy Hook and New York in 2150?", [SANDY_HOOK, BATTERY], "[GUIDANCE]",
            extra=wants(2150))
    assert a.count(projection_answer.AFTER_2100) == 1 and lead(a)[2] == projection_answer.AFTER_2100


def test_the_coverage_notes_give_the_number_check_only_their_years():
    """"every 10 years" and "the 20 years around it" let a made-up 10 cm or 20 cm through."""
    assert loop._pool([projection_answer.SEA_YEARS_TEXT, projection_answer.PATHS_TEXT], []) == [2020, 2150]
    assert loop._pool(projection_answer.CMIP6_YEARS_TEXT, []) == [2030, 2050, 2090]


# ---- get_projection's texts (owner's decisions and the scientist's review, 2026-12) ----

def test_more_than_today_is_for_sea_level_only(ask, monkeypatch):
    """Air temperature's took one 12-month average from a 20-year one: one year's weather decided it."""
    for r, said in ((BATTERY, True), (DELHI, False), (trend("chennai_rain"), False), (trend("delhi_hottest_day"), False)):
        monkeypatch.setattr(tools, "detect_trend", lambda *a, **k: r)
        g = projection_answer.get_projection(**args(r))
        assert g["today_level"]["text"] == r["now"]["text"]  # the measured level itself stays
        assert bool(g["today_level"]["vs_typical"]) is said and ("than today" in json.dumps(g)
                                                                 or f"than in {r['now']['end'][:4]}" in json.dumps(g)) is said
    for extra in (None, wants(2090, "high")):
        assert "today" not in ask("How hot could Delhi get?", [DELHI], "[GUIDANCE]", extra=extra)
        assert "today" not in json.dumps(ask.fake.seen[0][0])


def test_typical_text_rounds_as_the_plain_line_does(monkeypatch):
    """Both pass sig2 the unit: a whole unit at 100 or more, never finer than 0.01 °C or 0.1%."""
    for r, path, year, size in ((SANDY_HOOK, "very high", 2100, "112 cm"), (tiny(PRINCETON, 0.041), "low", 2030, "0.04 °C"),
                                (tiny(trend("chennai_rain"), 0.34), "low", 2030, "0.3%")):
        monkeypatch.setattr(tools, "detect_trend", lambda *a, **k: r)
        g = projection_answer.get_projection(**args(r), scenario=path, year=year)
        assert g["typical"]["text"].startswith(f"about {size} ") and f"about {size} " in g["plain"][0]


def tiny(r, v):
    """`r` with a middle value of `v` in 2021-2040 on the low path, its models agreeing on the direction."""
    r = json.loads(json.dumps(r))
    row = next(s for s in r["projection"]["scenarios"] if s["id"] == "ssp126")
    row["p50"][0] = v
    if row["disagree"]:
        row["disagree"][0] = False
    return r


def test_rain_the_models_disagree_on_gets_no_middle_amount_in_words(ask, monkeypatch):
    r = trend("chennai_rain")
    row = next(s for s in r["projection"]["scenarios"] if s["id"] == "ssp245")
    assert row["disagree"][1] is True
    monkeypatch.setattr(tools, "detect_trend", lambda *a, **k: r)
    g = projection_answer.get_projection(**args(r))
    assert g["typical"]["value"] == row["p50"][1]  # the number stays, its text says what is known
    put = g["plain"][0].split("8 in 10 of them ")[1].split(", on ")[0]  # the plain line's own words
    assert put.startswith("put a year's rain between ") and projection_answer.MODELS_DISAGREE in g["plain"][0]
    assert g["typical"]["text"] == (f"climate models disagree on wetter or drier here: 8 in 10 of them {put} than the 1995 "
                                    "to 2014 average")
    row["disagree"][1] = False  # agreed: the amount
    assert projection_answer.get_projection(**args(r))["typical"]["text"].startswith("about ")
    row["disagree"][1] = True
    a = ask("How much rain will Chennai get in 2050?", [r], "[GUIDANCE]", extra=wants(2050))
    assert lead(a)[0].endswith(lines(r, "intermediate", 2050)[0]) and ask.fake.seen[0][0]["projection"]["disagree"]


# ---- a question about the past leads with the past, in the page's units ----

def test_a_question_about_the_past_leads_with_the_past_and_the_total(ask):
    h, total = BATTERY["headline_rate"], guidance.total(BATTERY)
    cm = BATTERY["fit"]["change"] / 10
    assert total == f"From 1920 to 2025 the trend adds up to a rise of about {cm:.0f} cm."
    text = f"The rate is {h['text']} (95% range {h['range_text']}), January 1920 to August 2025. [GUIDANCE]"
    a = ask("How much has the sea risen in New York?", [BATTERY], text, extra=wants(about="past"))
    assert lead(a) == [f"{BATTERY['meaning']['headline']} {total}", *BATTERY["plain"]]  # the future follows
    assert len(ask.fake.starts) == 1 and text.split(" [")[0] in a
    # the model never reads the raw slope, so it can't write "30.51 mm per decade (95% range 28.35 to 32.66)"
    view = ask.fake.seen[0][0]
    assert view["headline_rate"] == {"text": h["text"], "range_text": h["range_text"]} and not set(loop.RAW_RATE) & set(view)
    raw = f"The rate is {loop.fmt(BATTERY['slope_per_decade'])} mm per decade."
    assert loop.invented_numbers(raw, [view]) == [loop.fmt(BATTERY["slope_per_decade"])]
    assert total not in ask("Is sea level rising in New York?", [BATTERY], "[GUIDANCE]")  # only when asked


def test_the_total_is_only_for_a_clear_change_the_records_agree_on(ask):
    assert guidance.total(trend("seattle_air_temp_no_change")) == ""
    assert "a fall of about" in guidance.total(PUNJAB) and "cm of water." in guidance.total(PUNJAB)
    apart = json.loads((RW / "delhi_hottest_day.json").read_text())["trend"]  # with its records block
    assert apart["disagree"]["any"] and guidance.total(apart) == ""
    a = ask("How much hotter has the hottest day got in Delhi?", [apart], "[GUIDANCE]", extra=wants(about="past"))
    assert lead(a)[0] == guidance.RECORDS_DISAGREE and lead(a)[1].startswith(apart["disagree"]["say"])
    assert lead(a)[2:] == apart["plain"]  # what the records show, then the future


def test_code_s_own_figures_are_the_page_s(ask):
    psmsl = {**BATTERY, "source": {**loop.SOURCES["psmsl"], "record_url": "https://psmsl.org/data/obtaining/stations/12.php"}}
    h = BATTERY["headline_rate"]
    for said in (loop.agree_sentence(psmsl, BATTERY), loop.found_answer([
            {"name": "detect_trend", "arguments": args(BATTERY), "result": BATTERY, "error": None}])):
        assert f"{h['text']} (95% range {h['range_text']})" in said and "per decade" not in said


def test_a_falling_rate_may_drop_its_sign_after_a_direction_word():
    view = loop.model_view(PUNJAB)
    rate = PUNJAB["headline_rate"]["text"]
    assert rate.startswith("−") and loop.invented_numbers(f"It falls by {rate[1:]}.", [view]) == []
    flat = {**view, "verdict": "no_clear_change", "plain": [], "guidance": None, "meaning": None}
    assert loop.invented_numbers(f"It changes by {rate[1:]}.", [flat])


# ---- each record's own page ----

def test_source_links_open_the_record(ask):
    home = BATTERY["source"]["url"]
    link = f"Source: NOAA CO-OPS tide gauges, {BATTERY['source']['record_url']}."
    a = ask("Is sea level rising in New York?", [BATTERY], "It has been rising. [GUIDANCE]")
    assert link in a and f"{home}." not in a and ask.fake.seen[0][0]["source"]["url"] == BATTERY["source"]["record_url"]
    for code_only in (ask("Is sea level rising in New York?", [BATTERY], ""),
                      ask("Is sea level rising in New York? In simple words.", [BATTERY], "")):
        assert link in code_only
    a = ask("Is the sea rising at Sandy Hook or New York?", [SANDY_HOOK, BATTERY], "Both are rising. [GUIDANCE]")
    for r in (SANDY_HOOK, BATTERY):  # one source, two records: two pages, each with its place
        assert f"Source: NOAA CO-OPS tide gauges at {r['place']['name']}, {r['source']['record_url']}." in a


MUMBAI = trend("mumbai_sea_level_no_world", {"name": "Mumbai / Bombay (Apollo Bandar)", "lat": 18.9167, "lon": 72.8333})


@pytest.mark.parametrize("question,results,extra,said", [
    ("How hot could Delhi get by 2070? Explain in simple words.", [DELHI], wants(2070), projection_answer.CMIP6_YEARS_TEXT),
    ("How high could the sea be in Mumbai and New York in 2300 with very low emissions?", [MUMBAI, BATTERY],
     wants(2300, "very low"), "The sea level records cover different years, Mumbai 1878 to 2010 and The Battery 1920 to 2025, so their rates "
     "can't be compared fairly.")])
def test_a_voice_answer_reads_well_aloud(ask, monkeypatch, question, results, extra, said):
    """Through /api/ask: with the voice header, short home addresses and code's lines with no symbol or bracket; without
    it, each record's own page."""
    monkeypatch.setenv("AGENT_MODEL", "fake:m")
    answers = []
    for headers in ({"X-Bhoomi-Voice": "1"}, {}):
        ratelimit.reset()
        ask.load(results, "[GUIDANCE]", extra=extra)
        r = TestClient(app).post("/api/ask", json={"question": question}, headers=headers)
        assert r.status_code == 200 and ask.fake.script == []
        answers.append(r.json()["answer"])
    voice, typed = answers
    for r in results:
        s, future = r["source"], r["projection"]["source"]["record_url"]
        assert f"{s['url']}." in voice and s["record_url"] not in voice and s["record_url"] in typed
        assert future in voice and future in typed
    assert said in voice and not re.search(r"[()\[\]/&+<>–—−]|http", "\n".join(lead(voice)))


def test_both_projections_are_linked_though_they_share_a_host(ask):
    """AR6 (zenodo) and CMIP6 (Copernicus) are both on doi.org: the one the model leaves out is added."""
    ar6, cmip6 = (r["projection"]["source"]["record_url"] for r in (BATTERY, PRINCETON))
    assert ar6 != cmip6 and loop._host(ar6) == loop._host(cmip6)
    for written in (ar6, cmip6, cmip6.replace("https://", "http://") + "/", ar6.removeprefix("https://")):
        a = ask("How are the sea in New York and the heat in Princeton changing?", [BATTERY, PRINCETON],
                f"Both are rising. The futures come from the IPCC ({written}). [GUIDANCE]")
        assert [len(loop._address(u).findall(a)) for u in (ar6, cmip6)] == [1, 1], written


@pytest.mark.parametrize("written,same", [
    (GAUGE + "8518750", True), (GAUGE.replace("https", "http") + "8518750.", True), ((GAUGE + "8518750").upper(), True),
    (GAUGE + "85187501", False), (GAUGE + "8531680", False), ("https://tidesandcurrents.noaa.gov/", False)])
def test_a_record_is_linked_only_by_its_own_address(written, same):
    assert loop._linked(f"Source: NOAA, {written} and more", GAUGE + "8518750") is same
    assert loop._linked("See https://psmsl.org", "https://psmsl.org/")
    assert not loop._linked("See https://psmsl.org/data/obtaining/stations/12.php", "https://psmsl.org/")


def test_an_address_gives_the_number_check_nothing():
    """"doi.org/10.24381/..." let a made-up 10.2 or 10.24 through, and a gauge's id any number that rounds to it."""
    view = loop.model_view(PRINCETON)
    url, record = view["projection"]["url"], view["source"]["url"]
    assert "10.24381" in url and not {10.24381, 10.5281} & set(loop._pool([view], []))
    for made_up in ("10.2", "10.24", "10.24381"):
        assert loop.invented_numbers(f"It rose {made_up} °C.", [view]) == [made_up]
    for said in (url, record, url.removeprefix("https://"), f"{url}/", f"({record})."):
        assert loop.invented_numbers(f"Source: {said}", [view]) == []  # nor does the answer state one by giving it
    assert loop.invented_numbers(f"{url} 10.24 °C", [view]) == ["10.24"]
    assert loop.invented_numbers("See https://example.org/sea/2077.", [view]) == ["2077"]  # no tool gave this address


def test_the_agreeing_source_gets_its_record_page():
    page = "https://psmsl.org/data/obtaining/stations/12.php"
    psmsl = {**BATTERY, "source": {**loop.SOURCES["psmsl"], "record_url": page}}
    calls = [{"name": "detect_trend", "arguments": {**args(BATTERY), "source": s}, "result": r, "error": None}
             for s, r in (("coops", BATTERY), ("psmsl", psmsl))]
    out = loop.compose("It has been rising. [AGREEING SOURCES]", calls)
    assert f"Its data: {page}." in out and BATTERY["source"]["record_url"] in out


# ---- places whose records cover different years ----

def test_places_with_records_over_different_years_say_so(ask):
    miami = trend("battery_sea_level", {"name": "Virginia Key", "lat": 25.73, "lon": -80.16}, GAUGE + "8723214", "1994")
    said = ("The sea level records cover different years, Virginia Key 1994 to 2025 and The Battery 1920 to 2025, so their "
            "rates can't be compared fairly.")
    a = ask("Is the sea rising faster in Miami or New York?", [miami, BATTERY], "Both are rising. [GUIDANCE]")
    assert lead(a)[-1] == said and a.count(said) == 1
    near = trend("battery_sea_level", {"name": "Sandy Hook", "lat": 40.47, "lon": -74.01}, GAUGE + "8531680", "1932")
    for pair in ([SANDY_HOOK, BATTERY], [near, BATTERY], [BATTERY]):  # the same or nearly the same years, or one place
        assert "different years" not in ask("Is the sea rising faster there?", pair, "It is rising. [GUIDANCE]")


def test_one_point_with_two_sources_is_one_place():
    """PSMSL names The Battery "New York (The Battery)"; a source whose verdict differs is picked too."""
    psmsl = trend("battery_sea_level", {"name": "New York (The Battery)", "lat": 40.7, "lon": -74.0133}, start="1994")
    psmsl = {**psmsl, "verdict": "no_clear_change", "source": {**loop.SOURCES["psmsl"]}}
    calls = [{"name": "detect_trend", "arguments": args(BATTERY), "result": r, "error": None} for r in (BATTERY, psmsl)]
    assert len(guidance.picked(calls)) == 2 and guidance.different_years(calls) == ""
