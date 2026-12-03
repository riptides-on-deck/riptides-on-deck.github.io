#!/usr/bin/env python3
"""Parse a HY-TEK Meet Manager heat sheet ("Meet Program") PDF into JSON.

Handles prelims / timed-finals sheets ("Heat 3 of 7 Finals"), finals sheets
("Heat 2 13-14 A - Final", plus Alternates), individual and relay events,
and events that continue across columns/pages.

Usage: parse_heatsheet.py SHEET.pdf [--team VABR] [-o out.json]
"""
import argparse, json, re, sys
import pdfplumber

TEAM = r"[A-Za-z0-9$&'. ]{1,30}?-[A-Z]{2}"
TIME = r"(?:NT|NS|DQ|SCR|\d{1,2}:\d{2}\.\d{2}|\d{1,2}\.\d{2})[A-Z]?"

RE_EVENT = re.compile(r"^Event\s+(\d+)\s+(.+)$")
RE_HEAT_OF = re.compile(r"^Heat\s+(\d+)\s+of\s+(\d+)\s+(Prelims|Finals|Timed Finals|Swim-off)\b", re.I)
RE_HEAT_CONT = re.compile(r"^Heat\s+(\d+)\s+(Prelims|Finals|Timed Finals)\s+\(#(\d+)\s+(.+)\)$", re.I)
RE_HEAT_FINAL = re.compile(r"^Heat\s+(\d+)\s+(.+?)\s+([A-C])\s*-\s*Final$", re.I)
RE_ALT = re.compile(r"^Alternates\b\s*(.*)$", re.I)
RE_SWIMMER = re.compile(rf"^(\d{{1,2}})\s+(.+?)\s+(\d{{1,2}})\s+({TEAM})\s+({TIME})(?:\s+_+)?$")
RE_RELAY = re.compile(rf"^(\d{{1,2}})\s+({TEAM})\s+([A-Z])\s+({TIME})(?:\s+_+)?$")
RE_EMPTY = re.compile(r"^(\d{1,2})\s+_+$")
SKIP = re.compile(r"^(Lane\s|Name\s+Age\s+Team|.*\s-\s\d+/\d+/\d{4}( to \d+/\d+/\d{4})?$|HY-TEK|Meet Program|\d{1,2}:\d{2}\.\d{2}\s+\S+.*Standards$|[\d.:]+\s+.*Time Standards$)")


def column_lines(pdf):
    """Yield text lines in reading order: page by page, left column then right."""
    for page in pdf.pages:
        w = page.width
        for i in range(2):
            text = page.crop((i * w / 2, 0, (i + 1) * w / 2, page.height)).extract_text() or ""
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


def parse(path):
    pdf = pdfplumber.open(path)
    out = header(pdf)
    events, ev, heat = {}, None, None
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
        if m := RE_EVENT.match(line):
            ev, heat = get_event(int(m.group(1)), m.group(2).strip()), None
        elif m := RE_HEAT_CONT.match(line):
            ev = get_event(int(m.group(3)), m.group(4).strip())
            heat = next((h for h in ev["heats"] if h["heat"] == int(m.group(1))), None)
            if heat is None:
                heat = {"heat": int(m.group(1)), "of": None, "round": m.group(2).title(), "entries": [], **starts(line)}
                ev["heats"].append(heat)
        elif m := RE_HEAT_OF.match(line):
            heat = {"heat": int(m.group(1)), "of": int(m.group(2)), "round": m.group(3).title(), "entries": [], **starts(line)}
            ev["heats"].append(heat)
        elif m := RE_HEAT_FINAL.match(line):
            heat = {"heat": int(m.group(1)), "of": None, "round": "Finals",
                    "group": m.group(2).strip(), "final": m.group(3).upper(), "entries": [], **starts(line)}
            ev["heats"].append(heat)
        elif m := RE_ALT.match(line):
            heat = {"alternates": True, "group": m.group(1).strip(), "entries": []}
            ev["alternates"].append(heat)
        elif (m := RE_SWIMMER.match(line)) or (m2 := RE_RELAY.match(line)):
            if heat is None:  # ranked list, not yet seeded into heats (deck-seeded event)
                heat = {"heat": None, "of": None, "round": "Unseeded", "unseeded": True, "entries": []}
                ev["heats"].append(heat)
            if not m:
                heat["entries"].append({"lane": int(m2.group(1)), "team": m2.group(2), "relay": m2.group(3),
                                        "seed": m2.group(4)})
                continue
            heat["entries"].append({"lane": int(m.group(1)), "name": m.group(2), "age": int(m.group(3)),
                                    "team": m.group(4), "seed": m.group(5)})
        elif RE_EMPTY.match(line) or SKIP.match(line):
            continue
        else:
            unparsed.append(line)

    # fill in "of" for continuation heats and rename alternates' lane -> rank
    for e in events.values():
        n = max((h["of"] or 0 for h in e["heats"]), default=0) or len(e["heats"])
        for h in e["heats"]:
            h["of"] = h["of"] or (n if "final" not in h and not h.get("unseeded") else None)
        for a in e["alternates"] + [h for h in e["heats"] if h.get("unseeded")]:
            for x in a["entries"]:
                x["rank"] = x.pop("lane")
        for h in e["heats"] + e["alternates"]:  # finals sheets list prelim times, not seeds
            if h.get("final") or (h.get("alternates")):
                for x in h["entries"]:
                    x["prelim"] = x.pop("seed")
        for h in e["heats"]:
            if h.get("unseeded"): h["of"] = None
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
