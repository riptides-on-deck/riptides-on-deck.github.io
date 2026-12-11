#!/usr/bin/env python3
"""Parse a HY-TEK Meet Manager heat sheet ("Meet Program") PDF into JSON.

Handles prelims / timed-finals sheets ("Heat 3 of 7 Finals"), finals sheets
("Heat 2 13-14 A - Final", plus Alternates), individual and relay events,
and events that continue across columns/pages.

Host variations (Christiansburg, 2026-12-03 — test PDFs of those pages: scripts/tests/):
- event headings "Event 3 ..." OR "#3 ...";
- 2 or 3 columns a page: columns come from the vertical rules HY-TEK draws between them,
  else from where the "Lane"/"Heat" lines start, else page halves;
- combined pairs "Event 1 / 2 Girls / Boys 13&O 1650 Free" with heats
  "Heat 4 (Heat 2 Boys 1650 Free) Starts at 06:35 PM": the swimmer goes to the event of that
  sex, in the COMBINED heat number (4) — what the deck announces — "of" = all combined heats;
- continued events with or without the round word: "Heat 2 (#8 Boys 11-12 500 Yard Freestyle)".

Usage: parse_heatsheet.py SHEET.pdf [--team VABR] [-o out.json]
"""
import argparse, json, re, sys
import pdfplumber

TEAM = r"[A-Za-z0-9$&'. ]{1,30}?(?:-[A-Z0-9]{1,4})?-[A-Z]{2}"  # "CA-Y-VA": a dash inside the club code (2026-12-10)
TIME = r"(?:NT|NS|DQ|SCR|\d{1,2}:\d{2}\.\d{2}|\d{1,2}\.\d{2})[A-Z]?"

# a standard tag printed after the seed ("1:04.33 YNAT" = holds the Y Nationals cut; Capital Classic 2026)
TAG = r"(?:\s+[A-Z]{2,6})?"
RE_EVENT = re.compile(r"^(?:Event\s+|#)(\d+)(?:\s*/\s*(\d+))?\s+(.+)$")
RE_PAIR_HEAT = re.compile(r"^Heat\s+(\d+)\s+\(Heat\s+(\d+)\s+(Girls|Boys|Women|Men)\b[^)]*\)", re.I)
RE_HEAT_OF = re.compile(r"^Heat\s+(\d+)\s+of\s+(\d+)\s+(Prelims|Finals|Timed Finals|Swim-off)\b", re.I)
RE_HEAT_CONT = re.compile(r"^Heat\s+(\d+)\s+(?:(Prelims|Finals|Timed Finals)\s+)?\(#(\d+)\s+([^)]+)\)", re.I)
RE_HEAT_FINAL = re.compile(r"^Heat\s+(\d+)\s+(?:(.+?)\s+)?([A-C])\s*-\s*Final\b(?!s)", re.I)
# single-age finals (11-12 scored by age): "Heat 1 11 Year Olds Finals Starts at 06:11 PM" (2026-12-04)
RE_HEAT_AGE = re.compile(r"^Heat\s+(\d+)\s+(\d+\s+Year\s+Olds?|.+?\s+Year\s+Olds?)\s+Finals?\b", re.I)
# one-heat finals (10&U, 2026-12-04 3:28 PM sheets): "Heat 1 Finals Starts at 06:00 PM"
RE_HEAT_ONE = re.compile(r"^Heat\s+(\d+)\s+Finals?\b(?!\s*\(|\s*-)", re.I)
RE_LEGS = re.compile(r"^[A-Za-z][^\d]*,[^\d]*\s\d{1,2}(\s*[A-Za-z][^\d]*,[^\d]*\s\d{1,2})*$")  # relay leg names
RE_ALT = re.compile(r"^Alternates\b\s*(.*)$", re.I)
RE_SWIMMER = re.compile(rf"^(\d{{1,2}})\s+(.+?)\s+(\d{{1,2}})\s*({TEAM})\s+({TIME})(?:\s+_+)?{TAG}$")
RE_RELAY = re.compile(rf"^(\d{{1,2}})\s+({TEAM})\s+([A-Z])\s+({TIME})(?:\s+_+)?{TAG}$")
# A name too long for its column is CLIPPED on the page, but the hidden letters stay in the text layer and land
# inside the age: "Huffman, Remingto 1n3 M VABR-VA 27.37" (page shows "Huffman, Reming… 13"), "Donahue,
# Catherine 1 E5 WNCY-NC" (Capital Classic 2026). Put the age back together and drop the stray letters; the
# cut-off first name is matched to the psych sheet in update_heats.check_entries (never guessed).
RE_CLIP = re.compile(rf"\s(\d)(?:[a-z]{{1,3}}|\s[A-Z])(\d)(?:\s[A-Z])?(?=\s+{TEAM}\s)")


def unclip(line):
    return RE_CLIP.sub(r" \1\2", line)


RE_EMPTY = re.compile(r"^(\d{1,2})(?:\s+_+)?$")
SKIP = re.compile(r"^(\d\)\s.+\d$|Lane\s|Name\s+Age\s+Team|.*\s-\s\d+/\d+/\d{4}( to \d+/\d+/\d{4})?$|HY-TEK|Meet Program|\d{1,2}:\d{2}\.\d{2}\s+\S+.*Standards$|[\d.:]+\s+.*Time Standards$)")


def body_top(page):
    """y just below the page header (the "Meet Program - ..." line), so header pieces never land in a column."""
    for w in page.extract_words():
        if w["text"] == "Program" and w["top"] < page.height / 4:
            return w["bottom"] + 1
    return 0


def column_edges(page, top):
    """x positions splitting the page into columns: vertical rules first, else empty gutters, else halves."""
    w, tall = page.width, (page.height - top) * 0.3
    # a rule may be drawn in pieces (one per event block, finals sheets 2026-12-04): add up the pieces per x
    length = {}
    for r in page.rects + page.lines:
        if abs(r["x1"] - r["x0"]) < 3 and r["bottom"] - r["top"] > 20 and 0.1 * w < r["x0"] < 0.9 * w:
            x = round((r["x0"] + r["x1"]) / 2)
            k = next((k for k in length if abs(k - x) <= 3), x)
            length[k] = length.get(k, 0) + r["bottom"] - max(r["top"], top)
    xs = sorted(x for x, n in length.items() if n > tall)
    rules = [x for i, x in enumerate(xs) if i == 0 or x - xs[i - 1] > 10]
    if rules:
        return rules
    # no rules: every column starts with "Lane Name ..." / "Heat ..." lines, so their left edges mark the columns
    starts = sorted(w["x0"] for w in page.extract_words() if w["top"] >= top and w["text"] in ("Heat", "Lane"))
    lefts = [x for i, x in enumerate(starts) if i == 0 or x - starts[i - 1] > 40]
    return [x - 4 for x in lefts[1:]] or [w / 2]


def column_lines(pdf):
    """Yield text lines in reading order: page by page, columns left to right."""
    for page in pdf.pages:
        top = body_top(page)
        edges = [0] + column_edges(page, top) + [page.width]
        for x0, x1 in zip(edges, edges[1:]):
            text = page.crop((x0, top, x1, page.height)).extract_text() or ""
            for line in text.splitlines():
                yield line.strip()


def header(pdf):
    lines = (pdf.pages[0].extract_text() or "").splitlines()
    clean = [re.sub(r"\s*HY-TEK's MEET MANAGER.*$", "", l).strip() for l in lines[:4]]
    host = clean[0] if clean else ""
    meet = next((l for l in clean[1:] if re.search(r"\d{4}", l) and "Meet Program" not in l), "")
    session = next((l.replace("Meet Program - ", "").strip() for l in clean if l.startswith("Meet Program")), "")
    m = re.search(r"^(.*?)\s*-\s*(\d+/\d+/\d{4})(?:\s+to\s+(\d+/\d+/\d{4}))?$", meet)
    return {"host": host, "meet": m.group(1) if m else meet,
            "start": m.group(2) if m else None, "end": m.group(3) if m else None,
            "session": session}


def _mins(t):
    m = re.match(r"(\d{1,2}):(\d{2})\s*([AP]M)", t or "", re.I)
    return (int(m.group(1)) % 12 + (12 if m.group(3).upper() == "PM" else 0)) * 60 + int(m.group(2)) if m else None


def fill_starts(seq):
    """A heat that begins at the top of a new column/page is printed WITHOUT its "Starts at" time
    ("Heat 2 A - Final (#24 ...)", 2026-12-04). Its time lies between the printed heats on either side in
    swim order, so use the midpoint, and mark it ("start_between") — the site labels every time "est."."""
    for i, h in enumerate(seq):
        if h.get("start") or h.get("unseeded"):
            continue
        prev = next((x for x in reversed(seq[:i]) if x.get("start") and not x.get("start_between")), None)
        nxt = next((x for x in seq[i + 1:] if x.get("start") and not x.get("start_between")), None)
        a, b = _mins(prev and prev["start"]), _mins(nxt and nxt["start"])
        if a is None or b is None or not 0 <= b - a <= 30:
            continue
        mid = (a + b) // 2
        h["start"] = f"{(mid // 60 - 1) % 12 + 1:02d}:{mid % 60:02d} {'PM' if mid >= 720 else 'AM'}"
        h["start_between"] = [prev["start"], nxt["start"]]


def parse(path):
    pdf = pdfplumber.open(path)
    out = header(pdf)
    events, ev, heat = {}, None, None
    seq = []  # heats in the order their header lines appear = swim order, for filling missing start times
    pair = None  # {"girls": event, "boys": event} under a combined "Event 1 / 2 Girls / Boys" heading
    unparsed = []
    header_lines = 3  # skip page-header fragments at the top of each column

    def get_event(num, name):
        if num not in events:
            events[num] = {"event": num, "name": name, "relay": "Relay" in name, "heats": [], "alternates": []}
        return events[num]

    def starts(line):  # the host's printed "Starts at 06:35 PM" on a heat line (2026-12-03)
        st = re.search(r"Starts at\s+(\d{1,2}:\d{2}\s*[AP]M)", line, re.I)
        return {"start": st.group(1).upper()} if st else {}

    for line in column_lines(pdf):
        if not line:
            continue
        line = unclip(line)
        if line.startswith("Heat") and (c := re.search(r"\(#(\d+)", line)) and int(c.group(1)) in events:
            ev = events[int(c.group(1))]
        if m := RE_EVENT.match(line):
            heat, pair = None, None
            name = m.group(3).strip()
            if m.group(2):  # combined pair: "Girls / Boys 13&O 1650 Free" -> two events
                pm = re.match(r"^(\w+)\s*/\s*(\w+)\s+(.+)$", name)
                if not pm:
                    unparsed.append(line); ev = None; continue
                a = get_event(int(m.group(1)), f"{pm.group(1)} {pm.group(3)}")
                b = get_event(int(m.group(2)), f"{pm.group(2)} {pm.group(3)}")
                pair, ev = {pm.group(1).lower(): a, pm.group(2).lower(): b}, None
                a["paired"] = b["paired"] = [a["event"], b["event"]]
            else:
                ev = get_event(int(m.group(1)), name)
        elif pair and (m := RE_PAIR_HEAT.match(line)):
            ev = pair.get(m.group(3).lower())
            if ev is None:
                unparsed.append(line); heat = None; continue
            n = int(m.group(1))
            heat = next((h for h in ev["heats"] if h["heat"] == n), None)
            if heat is None:
                heat = {"heat": n, "of": None, "round": "Finals", "sex_heat": int(m.group(2)), "entries": [], **starts(line)}
                ev["heats"].append(heat); seq.append(heat)
        elif m := RE_HEAT_CONT.match(line):
            ev = get_event(int(m.group(3)), m.group(4).strip())
            heat = next((h for h in ev["heats"] if h["heat"] == int(m.group(1))), None)
            if heat is None:
                heat = {"heat": int(m.group(1)), "of": None, "round": (m.group(2) or "Finals").title(), "entries": [],
                        **starts(line)}
                ev["heats"].append(heat); seq.append(heat)
            elif starts(line) and not heat.get("start"):
                heat.update(starts(line))
        elif (m := RE_HEAT_OF.match(line)) and ev is None:
            unparsed.append(line); heat = None
        elif m := RE_HEAT_OF.match(line):
            heat = {"heat": int(m.group(1)), "of": int(m.group(2)), "round": m.group(3).title(), "entries": [], **starts(line)}
            ev["heats"].append(heat); seq.append(heat)
        elif (m := RE_HEAT_FINAL.match(line)) and ev is None:
            unparsed.append(line); heat = None
        elif m := RE_HEAT_FINAL.match(line):
            heat = {"heat": int(m.group(1)), "of": None, "round": "Finals",
                    "group": (m.group(2) or "").strip() or None, "final": m.group(3).upper(), "entries": [], **starts(line)}
            ev["heats"].append(heat); seq.append(heat)
        elif (m := RE_HEAT_AGE.match(line)) and ev is not None:
            heat = {"heat": int(m.group(1)), "of": None, "round": "Finals", "group": m.group(2).strip(), "final": None,
                    "entries": [], **starts(line)}
            ev["heats"].append(heat); seq.append(heat)
        elif (m := RE_HEAT_ONE.match(line)) and ev is not None:
            heat = {"heat": int(m.group(1)), "of": None, "round": "Finals", "group": None, "final": None,
                    "entries": [], **starts(line)}
            ev["heats"].append(heat); seq.append(heat)
        elif RE_ALT.match(line) and ev is None:
            unparsed.append(line); heat = None
        elif m := RE_ALT.match(line):
            heat = {"alternates": True, "group": m.group(1).strip(), "entries": []}
            ev["alternates"].append(heat)
        elif (m := RE_SWIMMER.match(line)) or (m2 := RE_RELAY.match(line)):
            if ev is None:  # swimmer line with no event heading above it: report, never guess
                unparsed.append(line); continue
            if heat is None:  # ranked list, not yet seeded into heats (deck-seeded event)
                heat = {"heat": None, "of": None, "round": "Unseeded", "unseeded": True, "entries": []}
                ev["heats"].append(heat); seq.append(heat)
            if not m:
                heat["entries"].append({"lane": int(m2.group(1)), "team": m2.group(2), "relay": m2.group(3),
                                        "seed": m2.group(4)})
                continue
            heat["entries"].append({"lane": int(m.group(1)), "name": m.group(2), "age": int(m.group(3)),
                                    "team": m.group(4), "seed": m.group(5)})
        elif RE_EMPTY.match(line) or SKIP.match(line) or RE_LEGS.match(line):
            continue
        else:
            unparsed.append(line)

    # fill in "of" for continuation heats and rename alternates' lane -> rank
    for e in events.values():
        n = max((h["of"] or 0 for h in e["heats"]), default=0) or len(e["heats"])
        if e.get("paired"):  # combined heats are numbered across both events
            n = max((h["heat"] for p in e["paired"] for h in events[p]["heats"]), default=0)
        for h in e["heats"]:
            h["of"] = h["of"] or (n if "final" not in h and not h.get("unseeded") else None)
        for a in e["alternates"] + [h for h in e["heats"] if h.get("unseeded")]:
            for x in a["entries"]:
                x["rank"] = x.pop("lane")
        for h in e["heats"] + e["alternates"]:  # finals sheets list prelim times, not seeds
            if "final" in h or (h.get("alternates")):
                for x in h["entries"]:
                    x["prelim"] = x.pop("seed")
        for h in e["heats"]:
            if h.get("unseeded"): h["of"] = None
    fill_starts(seq)
    out["events"] = sorted(events.values(), key=lambda e: e["event"])
    # page-header fragments (meet name cut at the column edge) are expected noise
    out["_unparsed"] = [u for u in unparsed if not any(u in s for s in (out["host"], out["meet"], out["session"]))]
    return out


def team_view(data, team):
    rows = []
    for e in data["events"]:
        for h in e["heats"]:
            for x in h["entries"]:
                if x["team"].split("-")[0] == team:
                    rows.append({"event": e["event"], "name": e["name"], "heat": h["heat"], "of": h["of"],
                                 "final": h.get("final"), "group": h.get("group"), **x})
        for a in e["alternates"]:
            for x in a["entries"]:
                if x["team"].split("-")[0] == team:
                    rows.append({"event": e["event"], "name": e["name"], "alternate": True, **x})
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("pdf")
    ap.add_argument("--team")
    ap.add_argument("-o", "--out")
    a = ap.parse_args()
    data = parse(a.pdf)
    if a.team:
        data["team"] = a.team
        data["team_entries"] = team_view(data, a.team)
    js = json.dumps(data, indent=1)
    open(a.out, "w").write(js) if a.out else print(js)
