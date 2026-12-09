"""Ask after the scientist's review: the projection for the year and emissions path a question names, questions about the
past, the page's rates, each record's own page, and places whose records cover different years. The model is a scripted
fake that calls only detect_trend, as the live one did. The records are made up (tests/fixtures/rework); the projections
are the real AR6 and CMIP6 packs. Offline; every expected figure comes from the code, never typed here."""
import json
import re
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from evals import run
from earthtrends.agent import guidance, loop, projection_answer, providers, ratelimit, tools
from earthtrends.app import app
from earthtrends.stats import compute_trend
from earthtrends.stats import guidance as stats_guidance, meaning as stats_meaning, plain as stats_plain
from earthtrends.stats import projection as stats_projection, trend as stats_trend
from earthtrends.stats.plain import scenario_lines
from earthtrends.stats.projection import MODELS_NOTE, REGIONAL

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

    def load(results, *texts):
        """One step that calls detect_trend for every result, then the model's replies."""
        by = {tuple(args(r).values()): r for r in results}
        monkeypatch.setattr(tools, "detect_trend", lambda variable, lat, lon, **_: by[variable, lat, lon])
        Fake.script = [step(calls=[{"id": str(i), "name": "detect_trend", "arguments": args(r), "arguments_error": None}
                                   for i, r in enumerate(results)]), *map(step, texts)]
        Fake.starts, Fake.seen = [], []

    def go(question, results, *texts, **kw):
        load(results, *texts)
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


@pytest.mark.parametrize("question,r,path,year", REVIEW)
def test_the_answer_gives_the_year_and_path_asked_for(ask, question, r, path, year):
    want = lines(r, path, year)
    assert str(year) in want[0] and f"the {path} emissions path" in want[0]
    text = f"{r['meaning']['comparison']} [GUIDANCE]"
    typed = ask(question, [r], text)
    view = ask.fake.seen[0][0]  # the model reads the same lines, and that its projection is for this year and path
    assert view["plain"] == want and str(year) in view["projection"]["when"]
    assert view["projection"]["scenario"].startswith(f"{path} emissions (SSP")
    simple = ask(question + " Explain in simple words.", [r], "[GUIDANCE]")
    voice = ask(question + " Explain in simple words.", [r], "[GUIDANCE]", voice=True)
    for a in (typed, simple, voice):
        assert lead(a)[:len(want)] == [f"{r['meaning']['headline']} {want[0]}", *want[1:]]
        assert "2050" not in "\n".join(lead(a)) and not projection_answer._NONE.search(a)
        notes = a.count(MODELS_NOTE) + a.count(guidance.VOICE_NOTE)
        assert notes == (1 if r["variable"] == "air_temp" else 0)


def test_sandy_hook_is_the_reviewers_projection():
    row = next(s for s in SANDY_HOOK["projection"]["scenarios"] if s["id"] == "ssp585_medium")
    i = SANDY_HOOK["projection"]["years"].index(2100)
    assert [row[k][i] for k in ("p50", "p17", "p83")] == [1119, 909, 1430]


# ---- a sentence that denies what the opening gives goes; nothing else does ----

# the first three are what the live model wrote
DENIALS = ["We have no very high emissions projection.", "It has no figure for very high emissions or for the late century.",
           "The experts' projection we have is for 2050, not the end of this century.",
           "There isn't a projection for 2100 here.", "There aren’t any estimates on the very high path.",
           "Unfortunately a figure for 2100 is not available.", "The projection doesn't go to 2100.",
           "We don't have a number for the end of the century."]
LAND = "This is the sea measured against the land, so the land rising or sinking is part of it."


@pytest.mark.parametrize("denial", DENIALS)
def test_only_the_denying_sentence_is_removed(ask, denial):
    question, r, path, year = REVIEW[0]
    note = REGIONAL.replace("1° ", "")  # the local-sinking warning, as the model passes it on
    a = ask(question, [r], f"{LAND} {denial} {note}\n\n{denial} [GUIDANCE]")
    assert f"{LAND} {note}" in a and denial not in a and len(ask.fake.starts) == 1  # no retry, no other answer
    assert loop.FOUND_HEAD not in a and lines(r, path, year)[0] in a


REGIONAL_GAUGES = [trend("battery_sea_level", {"name": n, "lat": la, "lon": lo}, GAUGE + i) for n, la, lo, i in (
    ("New Canal Station", 30.0272, -90.1133, "8761927"), ("Tacoma", 47.2667, -122.4133, "9446484"),
    ("New Haven", 41.2833, -72.9083, "8465705"))]


def strings(x):
    return ([x] if isinstance(x, str) else [t for v in (x.values() if isinstance(x, dict) else x) for t in strings(v)]
            if isinstance(x, (dict, list, tuple)) else [])


def test_every_sentence_our_tools_write_survives():
    """New Orleans, Tacoma and New Haven have no AR6 gauge: their location_note says "has no projection at a tide gauge
    close enough, so ... local sinking may differ", and must reach the visitor."""
    fixed = [v for m in (stats_projection, stats_trend, stats_meaning, stats_guidance, projection_answer, stats_plain)
             for v in vars(m).values() if isinstance(v, (str, dict, tuple))]
    said = [t for t in strings(fixed) if " " in t and t[:1].isupper() and t.endswith(".")]
    assert {REGIONAL, stats_projection.NONE, stats_projection.NO_VALUE, stats_trend.WORLD_FLAT} <= set(said)
    for r in (*REGIONAL_GAUGES, SANDY_HOOK, BATTERY, DELHI, PRINCETON, trend("chennai_rain"), trend("seattle_air_temp_no_change")):
        assert r not in REGIONAL_GAUGES or r["projection"]["location"]["note"] == REGIONAL
        for years, paths in (([2100], []), ([2090], ["high"]), ([2050], ["low", "very high"]), ([], ["very high"])):
            q = guidance.for_question(r, years, paths, True)
            calls = [{"name": "detect_trend", "arguments": args(r), "result": q, "error": None}]
            for t in said + [x for x in strings(loop.model_view(q)) if " " in x]:
                assert loop.without_denials(t, calls) == t, (t, years, paths)


@pytest.mark.parametrize("sentence", [
    "The projection for 2100 is not a prediction.", "The 2100 projection does not include extra local sinking.",
    "This is the past trend, not a projection to 2100.", "There is no clear change in the figures up to 2100.",
    "The projection for very high emissions does not say how summers alone would change.",
    "There is no doubt the projection for 2100 depends on emissions.", "We have no projection for 2150.",
    "We have no low emissions projection."])
def test_a_true_sentence_about_the_asked_year_stays(sentence):
    r = guidance.for_question(BATTERY, [2100], ["very high"], False)
    assert not projection_answer.denies(sentence, r)


@pytest.mark.parametrize("r,years,paths", [(DELHI, [2070], []), (BATTERY, [2300], []), (BATTERY, [2100], ["rcp85"])])
def test_never_when_the_opening_gives_another_row_or_none(r, years, paths):
    q = guidance.for_question(r, years, paths, False)
    assert q["asked"]["note"] and not projection_answer.denies(f"We have no projection for {(years or [2050])[0]}.", q)
    empty = json.loads(json.dumps(PRINCETON))
    for k in ("p10", "p50", "p90"):
        next(s for s in empty["projection"]["scenarios"] if s["id"] == "ssp126")[k][2] = None
    assert not projection_answer.denies("There is no value for 2090.", guidance.for_question(empty, [2090], ["low"], False))


def test_one_result_without_a_projection_keeps_the_sentence(ask):
    a = ask("How will the sea in New York and the water in Punjab be in 2100?", [BATTERY, PUNJAB],
            "There is no projection for the water at the end of the century. [GUIDANCE]")
    assert "There is no projection for the water at the end of the century." in a


def test_a_future_question_with_no_lookup_is_asked_once_more(ask):
    question, r, path, year = REVIEW[0]
    ask.load([r], LAND + " [GUIDANCE]")
    reply = {"tool_calls": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "cost_usd": 0.0}}
    ask.fake.script.insert(0, {**reply, "text": "We have no projection that far ahead."})
    a = loop.ask(question, model="fake:m")["answer"]
    assert ask.fake.starts == [question, question + loop.FUTURE_LOOKUP] and ask.fake.script == []
    assert lines(r, path, year)[0] in a and "that far ahead" not in a
    ask.load([], "unused")
    which = {**reply, "text": "Which Springfield do you mean?"}
    ask.fake.script = [which, which]  # it really has nothing to look up: the second reply is the answer
    assert loop.ask("How hot will Springfield be in 2090?", model="fake:m")["answer"] == which["text"]
    ask.fake.script = [{**reply, "text": "It is the IPCC's highest path."}]  # what a word means: no lookup asked for
    assert loop.ask("What does SSP5-8.5 mean?", model="fake:m")["answer"] == "It is the IPCC's highest path."


def test_saying_so_is_fine_when_there_is_no_projection(ask):
    """Water storage has none: its line says why, whatever year is asked, and the model may say so too."""
    a = ask("How much water will Punjab have in 2100?", [PUNJAB], "We have no projection for it. [GUIDANCE]")
    assert PUNJAB["plain"][0] in lead(a)[0] and len(ask.fake.starts) == 1


def test_a_retry_tells_the_model_the_visitor_saw_nothing(ask):
    """The apology for "an earlier figure" answered the retry prompt ("Your first answer stated numbers ..."), and a
    flagged number cut out of its sentence leaves a broken one. Every retry now rules both out."""
    ask("Is sea level rising in New York?", [BATTERY], "It rose 987 mm.", "It has been rising.")
    assert loop.INVENTED_ASK.format(numbers="987") + loop.UNSEEN in ask.fake.starts[-1]
    assert "no apology" in loop.UNSEEN and "whole sentences" in loop.UNSEEN
    assert loop.UNSEEN in loop.RETRY and loop.UNSEEN in loop.NO_TOOL


# ---- years and paths the data don't have: what get_projection says, and the nearest there is ----

@pytest.mark.parametrize("r,when,year,note", [
    (DELHI, "in 2070", 2050, projection_answer.CMIP6_YEARS_TEXT),  # between the windows: 2060 is nearer than 2081
    (DELHI, "in 2075", 2090, projection_answer.CMIP6_YEARS_TEXT),
    (DELHI, "by the end of the century", 2090, projection_answer.CMIP6_YEARS_TEXT),
    (BATTERY, "in 2096", 2100, projection_answer.SEA_YEARS_TEXT),
    (BATTERY, "in 2300", 2150, projection_answer.SEA_YEARS_TEXT),
    (BATTERY, "with very low emissions", 2050, projection_answer.PATHS_TEXT),
    (BATTERY, "on SSP1-1.9 in 2100", 2100, projection_answer.PATHS_TEXT)])
def test_the_nearest_year_or_path_with_what_the_data_cover(ask, r, when, year, note):
    want = lines(r, "intermediate", year)
    a = ask(f"What will it be like there {when}?", [r], "[GUIDANCE]")
    assert lead(a)[:3] == [f"{r['meaning']['headline']} {note} {want[0]}", *want[1:]]
    assert (projection_answer.AFTER_2100 in a) is (year > 2100) and not projection_answer._NONE.search(a)


def test_several_years_and_paths_get_line_one_each(ask):
    a = ask("How high will the sea be in 2050 and 2100, with low or very high emissions?", [BATTERY], "[GUIDANCE]")
    want = [lines(BATTERY, p, y)[0] for y in (2050, 2100) for p in ("low", "very high")]
    assert lead(a) == [f"{BATTERY['meaning']['headline']} {want[0]}", *want[1:]]
    a = ask("Delhi or Princeton in 2100?", [DELHI, PRINCETON], "[GUIDANCE]")  # two places: the note once
    assert a.count(projection_answer.CMIP6_YEARS_TEXT) == 1 and a.count(MODELS_NOTE) == 1
    assert [x.endswith(lines(r, "intermediate", 2090)[0]) for x, r in zip(lead(a), (DELHI, PRINCETON))] == [True, True]


def test_no_models_note_when_the_asked_path_has_no_value(ask):
    r = json.loads(json.dumps(PRINCETON))
    low = next(s for s in r["projection"]["scenarios"] if s["id"] == "ssp126")
    for k in ("p10", "p50", "p90"):
        low[k][2] = None
    a = ask("How hot in Princeton in 2090 with low emissions?", [r], "[GUIDANCE]")
    assert lead(a) == [f"{r['meaning']['headline']} {lines(r, 'low', 2090)[0]}"] and "raw results" not in a


@pytest.mark.parametrize("question,want", [
    ("How high could the sea be in 2100 if emissions are very high?", ([2100], ["very high"], False)),
    ("How high will the sea be with low emissions?", ([], ["low"], False)),
    # B: a number is a year only after a time word, joined to another, or as a decade
    ("I'm building a 2400 square foot house in Lower Manhattan. Is sea level rising there?", ([], [], False)),
    ("I live at 2100 Broadway. Is the sea rising?", ([], [], False)), ("I have 2500 dollars for it", ([], [], False)),
    ("I'm extending my house to 2100 square feet", ([], [], False)), ("How high in 2500?", ([], [], False)),
    ("Compare 2050 and 2100", ([2050, 2100], [], False)), ("between 2050 and 2100", ([2050, 2100], [], False)),
    ("What is the projection for 2100?", ([2100], [], False)), ("in the year 2090", ([2090], [], False)),
    ("around 2050, or until 2100", ([2050, 2100], [], False)), ("How hot in the 2090s?", ([2090], [], False)),
    ("How high will the sea be in 50 years?", ([date.today().year + 50], [], False)),
    ("Will it flood over the next 30 years?", ([date.today().year + 30], [], False)),
    ("How much has the sea risen in 50 years?", ([], [], True)),
    # C: both, polite forms, and "faster than predicted"
    ("Could you tell me how much the sea has risen in New York?", ([], [], True)),
    ("Can you say how much hotter Delhi has got?", ([], [], True)), ("Would you say it has warmed?", ([], [], True)),
    ("Is the sea rising faster than predicted?", ([], [], True)), ("Has it risen faster than predicted?", ([], [], True)),
    ("How much will the sea have risen by 2100?", ([2100], [], False)),
    ("How much has it risen, and how high will it be in 50 years?", ([date.today().year + 50], [], True)),
    # D: other names for our paths, and codes we don't have
    ("with the highest emissions", ([], ["very high"], False)), ("What is the worst case?", ([], ["very high"], False)),
    ("best and worst case, 2050 with 2100", ([2050, 2100], ["low", "very high"], False)),
    ("a worst-case scenario for 2100", ([2100], ["very high"], False)), ("the lowest emissions path", ([], ["low"], False)),
    ("on RCP8.5 in 2100", ([2100], ["rcp85"], False)), ("RCP 4.5 or SSP5", ([], ["rcp45", "ssp5"], False)),
    ("And on SSP5-8.5?", ([], ["very high"], False)), ("ssp370 in the 2090s", ([2090], ["high"], False)),
    ("Compare low- and high-emissions paths late this century", ([2100], ["low", "high"], False)),
    ("if emissions turn out to be moderate", ([], ["intermediate"], False)),
    ("How high emissions are in Delhi", ([], [], False)), ("Will it rise 2100 mm?", ([], [], False)),
    ("How high will the tide be if emissions are not high?", ([], [], False)),
    ("How much has the sea risen in New York?", ([], [], True)), ("Did it get hotter in Delhi?", ([], [], True)),
    ("Is it warmer than 50 years ago?", ([], [], True)), ("Has it risen since the end of the 19th century?", ([], [], True)),
    ("Has it been getting hotter? Will summers be worse when I'm older?", ([], [], True)),
    ("I have a house in Miami. Is the sea rising?", ([], [], False)),
    ("How much has the sea risen, and how high will it be in 2100?", ([2100], [], True))])
def test_what_a_question_asks(question, want):
    assert projection_answer.asked(question) == want


@pytest.mark.parametrize("question,want", [
    ("And if emissions are very high?", ([2100], ["very high"], False)), ("ok what about Jakarta?", ([2100], [], False)),
    ("Explain in simple words.", ([2100], [], False)), ("And in 2050?", ([2050], [], False)),
    ("And how much has it risen so far?", ([], [], True)), ("What about the last 50 years?", ([], [], True)),
    ("So what if it's the worst case?", ([2100], ["very high"], False)), ("But in Miami?", ([2100], [], False)),
    ("Then with low emissions?", ([2100], ["low"], False)), ("With very high emissions?", ([2100], ["very high"], False)),
    ("Under SSP3-7.0?", ([2100], ["high"], False)), ("If emissions stay low?", ([2100], ["low"], False)),
    ("Is it getting hotter in Delhi with high emissions?", ([], ["high"], False))])  # on its own: nothing carried over
def test_a_follow_up_keeps_the_year_before_it(question, want):
    history = [{"role": "user", "content": "How high will the sea be in New York in 2100?"},
               {"role": "assistant", "content": "By 2090 ..."}]
    assert projection_answer.asked(question, history) == want


def test_a_future_follow_up_takes_no_past():
    history = [{"role": "user", "content": "How much has the sea risen in Miami?"}, {"role": "assistant", "content": "..."}]
    assert projection_answer.asked("What about Seattle?", history) == ([], [], True)
    assert projection_answer.asked("And in 2100?", history) == ([2100], [], False)


BOTH = "How much has the sea risen, and how high will it be in 2100?"


def test_a_question_about_both_gives_the_total_then_the_year_asked_for(ask):
    want = [f"{BATTERY['meaning']['headline']} {guidance.total(BATTERY)}", *lines(BATTERY, "intermediate", 2100)]
    for a in (ask(BOTH, [BATTERY], "[GUIDANCE]"), ask(f"{BOTH} Explain in simple words.", [BATTERY], "[GUIDANCE]"),
              ask(f"{BOTH} Explain in simple words.", [BATTERY], "[GUIDANCE]", voice=True)):
        assert lead(a) == want
    two = lead(ask(BOTH, [SANDY_HOOK, BATTERY], "[GUIDANCE]"))  # two places: the same order in each one's line
    assert two[1] == f"The Battery, sea level: {' '.join(want[:2])}"


def test_a_2400_square_foot_house_is_no_year(ask):
    a = ask("I'm building a 2400 square foot house in Lower Manhattan. Is sea level rising there?", [BATTERY], "[GUIDANCE]")
    assert lead(a) == [f"{BATTERY['meaning']['headline']} {BATTERY['plain'][0]}", *BATTERY["plain"][1:]]


def test_a_path_we_do_not_have_is_never_silently_the_middle_one(ask):
    a = ask("How high will the sea be in 2100 on RCP8.5?", [BATTERY], "[GUIDANCE]")
    assert lead(a)[0] == (f"{BATTERY['meaning']['headline']} {projection_answer.PATHS_TEXT} "
                          f"{lines(BATTERY, 'intermediate', 2100)[0]}")


def test_the_last_year_is_kept_when_too_many_are_asked_for(ask):
    a = ask("How high will the sea be in 2050 and 2100 on the low, intermediate, high and very high paths?", [BATTERY], "[GUIDANCE]")
    assert len(lead(a)) == projection_answer.MAX_ASKED and all("By 2100" in x for x in lead(a))


def test_what_values_after_2100_come_from_is_said_once(ask):
    a = ask("How high will the sea be at Sandy Hook and New York in 2150?", [SANDY_HOOK, BATTERY], "[GUIDANCE]")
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
    for q in ("How hot could Delhi get?", "How hot could Delhi get by 2090 if emissions are high?"):
        assert "today" not in ask(q, [DELHI], "[GUIDANCE]") and "today" not in json.dumps(ask.fake.seen[0][0])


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
    a = ask("How much rain will Chennai get in 2050?", [r], "[GUIDANCE]")
    assert lead(a)[0].endswith(lines(r, "intermediate", 2050)[0]) and ask.fake.seen[0][0]["projection"]["disagree"]


# ---- a question about the past leads with the past, in the page's units ----

def test_a_question_about_the_past_leads_with_the_past_and_the_total(ask):
    h, total = BATTERY["headline_rate"], guidance.total(BATTERY)
    cm = BATTERY["fit"]["change"] / 10
    assert total == f"From 1920 to 2025 the trend adds up to a rise of about {cm:.0f} cm."
    text = f"The rate is {h['text']} (95% range {h['range_text']}), January 1920 to August 2025. [GUIDANCE]"
    a = ask("How much has the sea risen in New York?", [BATTERY], text)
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
    a = ask("Has the hottest day got hotter in Delhi?", [apart], "[GUIDANCE]")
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


@pytest.mark.parametrize("question,results,said", [
    ("How hot could Delhi get by 2070? Explain in simple words.", [DELHI], projection_answer.CMIP6_YEARS_TEXT),
    ("How high could the sea be in Mumbai and New York in 2300 with very low emissions?", [MUMBAI, BATTERY],
     "The sea level records cover different years, Mumbai 1878 to 2010 and The Battery 1920 to 2025, so their rates "
     "can't be compared fairly.")])
def test_a_voice_answer_reads_well_aloud(ask, monkeypatch, question, results, said):
    """Through /api/ask: with the voice header, short home addresses and code's lines with no symbol or bracket; without
    it, each record's own page."""
    monkeypatch.setenv("AGENT_MODEL", "fake:m")
    answers = []
    for headers in ({"X-Bhoomi-Voice": "1"}, {}):
        ratelimit.reset()
        ask.load(results, "[GUIDANCE]")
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
