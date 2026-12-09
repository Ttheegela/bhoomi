"""The tool's own guidance: the model writes MARKER, the code puts each result's guidance strings there word for word
(the fact, then where to look next, the future links and the disclaimer once). The model
never composes them. A result without a guidance fact adds nothing. The experts' projection reaches the answer in the
plain lines that lead it (lead), not here."""
import re
from decimal import Decimal

from earthtrends.agent import projection_answer, resources, tools
from earthtrends.stats.guidance import DISCLAIMER_PROJECTION, sig2
from earthtrends.stats.plain import BASE, NB
from earthtrends.stats.projection import MODELS_NOTE

MARKER = "[GUIDANCE]"
_MARK = re.compile(r"[ \t]*\**\[\s*guidance\s*\]\**", re.I)  # tolerant, like the official-resources marker


def _s(x) -> str:
    return x.strip() if isinstance(x, str) else ""


def _end(s: str) -> str:
    return s if s[-1:] in ".!?" else s + "."


DISAGREE = "Models disagree on wetter or drier."  # the page's words for by_2050.disagree (rain)
SOURCES_LINE = "All our data sources, with licences: bhoomi.earth/sources"  # design 17 §8: the loop adds it last


# ---- what the question asks of a result: the loop puts it on the result as `asked` ----

TOTAL = {"mm": ("0.1", f"{NB}cm"), "degC": ("1", f"{NB}°C"), "%": ("1", f"% of the {BASE} average"),
         "cm": ("1", f"{NB}cm of water")}  # fit.units -> (factor, unit shown), as the page shows fit.change


def total(r: dict) -> str:
    """How much it changed over the whole record: "From 1920 to 2025 the trend adds up to a rise of about 32 cm." From
    `fit.change` (the fitted line, not the last month), with the server's rounding. "" unless the change is clear and
    the records here agree."""
    f = r.get("fit") or {}
    v = f.get("change")
    if (f.get("units") not in TOTAL or not isinstance(v, (int, float)) or (r.get("disagree") or {}).get("any")
            or r.get("verdict") != ("rising" if v > 0 else "falling")):
        return ""
    k, unit = TOTAL[f["units"]]
    return (f"From {f['start'][:4]} to {f['end'][:4]} the trend adds up to a {'rise' if v > 0 else 'fall'} of about "
            f"{sig2(abs(Decimal(repr(float(v)))) * Decimal(k), unit):f}{unit}.")


def for_question(r: dict, years: list[int], paths: list[str], past: bool) -> dict:
    """The result with `asked`, what lead() and the model's view use in place of the default lines: the projection for
    the years and paths the question names (projection_answer.for_question), or, for a question about the past, the
    total change. Any other question: the result unchanged."""
    a = {"past": total(r)} if past else projection_answer.for_question(r, years, paths)
    return {**r, "asked": a} if a else r


def for_voice(r: dict) -> dict:
    """The result for an answer read aloud: its source without record_url, so every link is the short home address (a
    POWER or Open-Meteo record address is hundreds of characters), and a gauge's name without brackets or a second
    spelling ("Mumbai / Bombay (Apollo Bandar)" is "Mumbai"). The projection's own link, a DOI, stays."""
    src, place = r.get("source") or {}, r.get("place") or {}
    name = re.split(r"\s*[(/]", _s(place.get("name")))[0] or place.get("name")
    return {**r, "source": {k: v for k, v in src.items() if k != "record_url"}, "place": {**place, "name": name}}


def _asked(r: dict) -> dict:
    return r.get("asked") or {}


def _lines(r: dict) -> list[str]:
    return [_s(x) for x in _asked(r).get("plain") or r.get("plain") or [] if _s(x)]


def plain(r: dict) -> list[str]:
    """Every line lead() can write for this result after the past clause: the model reads them as `plain`, and the
    number and period checks take them from there."""
    return [x for x in (_asked(r).get("past"), _asked(r).get("note")) if x] + _lines(r)


# "we have no very high emissions projection", "It has no figure for the late century", "The projection we have is for
# 2050, not the end of this century"
_DENIES = re.compile(r"\b(?:no|(?:n['’]t|not) (?:have|give|show|cover|include))\s+(?:[\w'’-]+\s+){0,5}?"
                     r"(?:projection|figure|estimate)s?\b"
                     r"|\bprojections?\b[^.!?\n]{0,60}(?:,\s*not\b|\bonly\b)[^.!?\n]{0,40}\b(?:century|2\d{3})", re.I)


def denies(text: str, calls: list[dict]) -> bool:
    """The text says we have no projection for what was asked, while the opening gives it for every result."""
    return bool(calls) and all(_asked(c["result"]).get("when") for c in calls) and bool(_DENIES.search(text))


def projection_view(p, asked: dict | None = None):
    """A result's `projection` as the model reads it (the number check pools it): the dataset's name and address, the
    scenario and period the plain lines are for (the question's, else the default), the baseline, the range's name,
    and the notes the model passes on with the caveats (location_note, check). No projected number: the plain lines
    carry those, and code writes models_note (note). Not available: its why."""
    if not isinstance(p, dict):
        return p
    if not p.get("available"):
        return {"available": False, "why": p.get("why")}
    ro = p.get("readouts") or {}
    b = ro.get("by_2050") or {}
    sc = next((s for s in p.get("scenarios") or [] if s.get("id") == b.get("scenario")), {})
    w = b.get("window")
    out = {"available": True, "kind": p.get("kind"), "source": (p.get("source") or {}).get("name"),
           "url": (p.get("source") or {}).get("record_url"),
           "scenario": f"{sc['name']} ({sc['code']})" if sc.get("name") and sc.get("code") else None,
           "when": f"{w[0]}–{w[1]}" if isinstance(w, list) and len(w) == 2 else "2050",  # sea level's by_2050 is 2050
           "baseline": (p.get("baseline") or {}).get("text"), "range_kind": b.get("range_kind"),
           "disagree": DISAGREE if b.get("disagree") else None,
           "location_note": (p.get("location") or {}).get("note"), "check": (p.get("check") or {}).get("text"),
           "baseline_record": (p.get("baseline_record") or {}).get("name")}
    if asked and asked.get("when"):
        out |= {"scenario": asked["scenario"], "when": asked["when"], "disagree": DISAGREE if asked["disagree"] else None}
    return {k: v for k, v in out.items() if v is not None}


VOICE_NOTE = MODELS_NOTE.replace(". The ", "; the ")  # one spoken sentence


def note(calls: list[dict], voice: bool = False) -> str:
    """The climate models' note (CMIP6 air temperature and hottest day), written by code once per answer, when the
    plain lines (lead) give a future from a projection that carries models_note; else "", so never without those
    lines. Voice: as one sentence (VOICE_NOTE)."""
    ps = [(rs[0].get("projection") or {}, _asked(rs[0])) for rs in _shown(calls)]
    if not any(p.get("available") and p.get("models_note") and a.get("models_note", True) for p, a in ps):
        return ""
    return VOICE_NOTE if voice else MODELS_NOTE


_NOTE = "|".join(re.escape(n).replace("'", "['’]") for n in (MODELS_NOTE, VOICE_NOTE))  # straight or curly


def without_note(text: str) -> str:
    """The text without any copy of the note (either form), so code's own shows once. A line that is only the note
    (after a list mark, if any) goes with its line break and one blank line after it; elsewhere the note goes with
    the space after it."""
    text = re.sub(rf"(?m)^[ \t]*(?:(?:[-*•]|\d+[.)])[ \t]+)?(?:{_NOTE})[ \t]*(?:\n(?:[ \t]*\n)?|\Z)", "", text)
    return re.sub(rf"(?:{_NOTE})[ \t]*", "", text)


def _key(c: dict):
    a = c.get("arguments") or {}
    try:
        return round(float(a["lat"]), 2) + 0.0, round(float(a["lon"]), 2) + 0.0, a.get("variable")
    except (KeyError, TypeError, ValueError):
        return None, None, a.get("variable")


def picked(calls: list[dict]) -> list[tuple[tuple, dict]]:
    """The results whose fact is shown: per place (the call's point) and measurement, the first source in catalog
    order that has one, plus any other source there whose verdict differs (never pick one of two that disagree)."""
    cat = {v["id"]: v for v in tools.list_variables()}
    groups: dict = {}
    for c in calls:
        r = c.get("result")
        if isinstance(r, dict) and isinstance(r.get("guidance"), dict) and _s(r["guidance"].get("fact")):
            groups.setdefault(_key(c), []).append(r)
    out = []
    for key, rs in groups.items():
        var = key[2]
        order = (cat.get(var) or {}).get("sources", [])
        rs.sort(key=lambda r: order.index(r["source"]["id"]) if (r.get("source") or {}).get("id") in order else 99)
        seen = set()
        for r in rs:
            if (verdict := r.get("verdict")) not in seen:
                seen.add(verdict)
                out.append((key, r))
    return out


def block(calls: list[dict], simple: bool = False) -> str:
    """The guidance text for this turn's results; "" when none has a fact. `simple` (a request for simple words,
    design 16 §4): without the facts (they carry the 95% range and the world ratio). No projection line: the plain
    lines, first in the answer, carry the projection (design 16 §4.3)."""
    rs = picked(calls)
    if not rs:
        return ""
    names = {v["id"]: v["name"].split(" (")[0] for v in tools.list_variables()}
    places = len({k[:2] for k, _ in rs}) > 1
    per = {}  # place and measurement -> how many entries: the source is named only when two there differ
    for k, _ in rs:
        per[k] = per.get(k, 0) + 1
    parts, disclaimers, look, links = [], [], {}, {}
    for k, r in rs:
        g = r["guidance"]
        what = names.get(r.get("variable"), str(r.get("variable") or ""))
        place = _s((r.get("place") or {}).get("name"))
        label = f"{place}, {what[:1].lower()}{what[1:]}" if places and place else what
        if per[k] > 1:
            label += f" ({_s((r.get('source') or {}).get('name')).split(',')[0]})"
        if not simple:
            parts.append(f"{label}: {_end(_s(g['fact']))}")
        for x in g.get("look_next") or []:
            if isinstance(x, dict) and _s(x.get("label")):
                url = _s(x.get("url"))
                look.setdefault(_s(x["label"]), f" ({url})" if url.startswith("https://") else "")
        disclaimers.append(_s(g.get("disclaimer")))
        f = g.get("future_link") or {}
        if isinstance(f, dict) and _s(f.get("url")).startswith("https://"):
            links.setdefault(f["url"].strip(), _s(f.get("label")) or "Future map")
    # once: the projection wording if any result carries it, so a mixed answer never hides the IPCC part
    disclaimer = DISCLAIMER_PROJECTION if DISCLAIMER_PROJECTION in disclaimers else next(filter(None, disclaimers), "")
    tail = ([f"Where to look next: {'; '.join(lab + url for lab, url in look.items())}."] if look else [])
    tail += [f"{lab} ({url})." for url, lab in links.items()]
    return " ".join(parts + tail + ([_end(disclaimer)] if disclaimer else []))


RECORDS_DISAGREE = "Our records here disagree about the past."  # design 16 §4: the past clause when verdicts differ
MAX_LEAD = 3  # places and measurements that get a line, with two or more


def _shown(calls: list[dict]) -> list[list[dict]]:
    """The picked results lead() writes lines for: per place and measurement with plain lines, at most MAX_LEAD; the
    first of each gives them."""
    groups: dict = {}
    for k, r in picked(calls):
        groups.setdefault(k, []).append(r)
    return [rs for rs in groups.values() if [x for x in rs[0].get("plain") or [] if _s(x)]][:MAX_LEAD]


SHARED_YEARS = 0.8  # records compared sharing under this part of the longest one's years cover "different years"


def different_years(calls: list[dict]) -> str:
    """One sentence per measurement looked up at two or more places whose records cover clearly different years
    (Miami 1994 to 2026, Seattle 1899 to 2026): a rate over other years is no fair comparison. Else ""."""
    by: dict = {}
    for (_, _, var), r in picked(calls):
        p = r.get("period") or {}
        if _s(p.get("start")) and _s(p.get("end")):
            by.setdefault(var, {}).setdefault(_s((r.get("place") or {}).get("name")),
                                              (int(p["start"][:4]), int(p["end"][:4])))
    names = {v["id"]: v["name"].split(" (")[0].lower() for v in tools.list_variables()}
    out = []
    for var, at in by.items():
        shared = min(e for _, e in at.values()) - max(s for s, _ in at.values())
        if shared < SHARED_YEARS * max(e - s for s, e in at.values()):
            *most, last = (f"{place} {s} to {e}" for place, (s, e) in at.items())
            out.append(f"The {names.get(var, var)} records cover different years, {', '.join(most)} and {last}, so their "
                       "rates can't be compared fairly.")
    return " ".join(out)


def lead(calls: list[dict]) -> str:
    """The lines an answer that looked something up starts with (design 16 §4), written by code and outside the word
    count. Per place and measurement in picked() order: line 1 is the past clause (the shared meaning.headline, or
    RECORDS_DISAGREE when the picked verdicts differ or the records there disagree, so it never depends on which
    record is main), then plain[0]; then plain's other lines; then what each record shows with the first reason when
    the records disagree, and thin_note or single_note. The plain lines are those of the year and path the question
    names, if any, after a note when the data don't have them. A question about the past: the past clause and the
    total change, the records lines, and only then the plain lines. Two or more places or measurements: line 1 of each
    (and its records lines), at most MAX_LEAD, each after "{Place}, {measurement}: ", then different_years. "" when no
    result has plain lines."""
    groups = _shown(calls)
    names = {v["id"]: v["name"].split(" (")[0] for v in tools.list_variables()}
    out, noted, many = [], set(), len(groups) > 1
    for rs in groups:
        r, a = rs[0], _asked(rs[0])
        apart = len(rs) > 1 or any((x.get("disagree") or {}).get("any") for x in rs)
        past = RECORDS_DISAGREE if apart else _s((r.get("meaning") or {}).get("headline"))
        what = names.get(r.get("variable"), _s(r.get("variable")))
        place = _s((r.get("place") or {}).get("name"))
        head = (f"{place}, {what[:1].lower()}{what[1:]}: " if place else f"{what}: ") if many else ""
        d = r.get("disagree") or {}
        why = next((_s(x.get("text")) for x in d.get("reasons") or [] if isinstance(x, dict) and _s(x.get("text"))), "")
        said = [" ".join(filter(None, (_s(d.get("say")), why)))] if d.get("any") else []
        said = [x for x in (*said, _s(r.get("thin_note")), _s(r.get("single_note"))) if x]
        first, lines = [past and _end(past), "" if apart else a.get("past")], _lines(r)
        if "past" in a and not many:
            out += [" ".join(filter(None, first)), *said, *lines]
            continue
        n = a.get("first", 1) if many else 1
        if a.get("note") not in noted:  # once, however many places it is about
            first.append(a.get("note"))
            noted.add(a.get("note"))
        out += [head + " ".join(filter(None, first + lines[:n])), *([] if many else lines[n:]), *said]
    return "\n".join(filter(None, [*out, different_years(calls)]))


def strip(text: str) -> str:
    """The text without any marker: what the word limit counts."""
    return _MARK.sub("", text)


def fill(text: str, calls: list[dict], simple: bool = False, lead_in: str = "") -> str:
    """The first marker becomes the guidance (a space before it unless it starts a line); other markers go. No marker:
    the guidance goes in front of the official-resources marker if there is one, else at the end as its own
    paragraph. No guidance: markers removed, text otherwise unchanged. `lead_in` (the models' note in typed chat)
    goes right in front of the guidance, in the same place, even when there is no guidance."""
    add = " ".join(filter(None, (lead_in, block(calls, simple))))
    if not _MARK.search(text):
        if not add:
            return text
        m = resources._MARK.search(text)
        if m:
            head = text[:m.start()].rstrip()
            return head + ("\n\n" if head else "") + add + " " + text[m.start():].lstrip()
        return text.rstrip() + "\n\n" + add
    out, last = [], 0
    for m in _MARK.finditer(text):
        out.append(text[last:m.start()])
        if add:
            out.append(add if m.start() == 0 or text[m.start() - 1] == "\n" else " " + add)
            add = ""
        last = m.end()
    return ("".join(out) + text[last:]).rstrip()
