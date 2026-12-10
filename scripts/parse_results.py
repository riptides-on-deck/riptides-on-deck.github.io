"""Meet RESULTS (HY-TEK "Results" PDF) -> meets/<slug>/results.json, team swims only (added 2026-12-06).

Reads the host's full-meet results column by column (they print two columns per page) and keeps only
the team's lines:
  individual: place (or "---"), name, age, team, time   -- or NS / DQ <time> / J<time> / X<time>
  relay:      place, team, letter, time (or DQ), then the four legs "1) Last, First M 10 2) ..."
Sections: "A - Final" / "B - Final" / "C - Final" -> finals; "Preliminaries" -> prelims; a plain
"Finals Time" heading with neither -> a timed final. "... (Event N ...)" lines continue an event on the
next column. Swim-off and split events ("50 out of 100 free") are skipped: not swims on the plan. Places are as the
host prints them (an 11-12 event scored by single age prints places within each age).

For every swim it also works out, from meet.json (the psych sheet):
  seed       the swimmer's seed in that event
  drop       time - seed in seconds (negative = faster than seed); none for DQ/NS or an NT seed
  cuts_met   labels of the time standards the result meets
  new_cuts   standards the RESULT meets that the SEED did not ("new cut earned")
Unofficial: the host's results win. Nothing here is guessed -- a line we can't read is skipped and
counted in "unread".
"""
import json, re, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_meet
from build_meet import secs, swimmer_key

TEAM_RE = r"[A-Za-z0-9][A-Za-z0-9 .&']*?(?:-[A-Z0-9]{1,4})?-[A-Z]{2}"  # "CA-Y-VA"
RE_EVENT = re.compile(r"^Event\s+(\d+)\s+(.+)$")
RE_CONT = re.compile(r"^(A - Final|B - Final|C - Final|Preliminaries|Finals)\s*\.\.\.\s*\(Event\s+(\d+)\s+(.+)\)\s*$")
RE_SECTION = re.compile(r"^(A|B|C) - Final\b|^Preliminaries\b")
RE_IND = re.compile(r"^(\*?\d+|---)\s+(.+?,.*?)\s+(\d{1,2})\s*(" + TEAM_RE + r")\s+(NS|SCR|DFS|DQ(?:\s+[JX]?[\d:.]+|\s+DQ)?|[JX]?[\d:]*\d\.\d\d)\s*$")
RE_REL = re.compile(r"^(\*?\d+|---)\s+(" + TEAM_RE + r")\s+([A-Z])\s+(NS|SCR|DFS|DQ(?:\s+[\d:.]+)?|[JX]?[\d:]*\d\.\d\d)\s*$")
RE_LEG = re.compile(r"(\d)\)\s+(.+?,.+?)\s+(\d{1,2})(?=\s+\d\)|\s*$)")


def columns(path):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            w = page.width
            for box in ((0, 0, w / 2, page.height), (w / 2, 0, w, page.height)):
                yield (page.crop(box).extract_text() or "").splitlines()


def status_time(tail):
    """'59.71' -> (None, '59.71'); 'DQ 1:10.43' -> ('DQ', None); 'NS' -> ('NS', None); 'J28.05' -> (None, '28.05')"""
    if tail.startswith(("NS", "SCR", "DFS")):
        return tail.split()[0], None
    if tail.startswith("DQ"):
        return "DQ", None
    return None, tail.lstrip("JX")


def parse(path, team):
    """-> {"swims": [...], "relays": [...], "unread": n}; team lines only."""
    swims, relays, unread = [], [], 0
    ev = name = rnd = final = None
    last_relay = None
    for lines in columns(path):
        for raw in lines:
            l = raw.strip()
            m = RE_CONT.match(l)
            if m:
                ev, name = int(m.group(2)), m.group(3)
                sec = m.group(1)
                rnd, final = ("prelims", None) if sec == "Preliminaries" else ("finals", sec[0] if "-" in sec else None)
                if sec == "Finals":
                    rnd = "timed"
                continue
            m = RE_EVENT.match(l)
            if m:
                ev, name = int(m.group(1)), m.group(2).strip()
                rnd, final = ("skip", None) if re.search(r"swim-?off|\bsplit\b|out of", name, re.I) else ("timed", None)
                last_relay = None
                continue
            m = RE_SECTION.match(l)
            if m and rnd != "skip":
                rnd, final = ("prelims", None) if l.startswith("Prelim") else ("finals", m.group(1))
                continue
            if last_relay is not None and l[:2] in ("1)", "3)"):
                last_relay["legs"] += [{"name": f"{n.split(',')[1].strip().split(' ')[0]} {n.split(',')[0].strip()}",
                                        "age": int(a)} for _, n, a in RE_LEG.findall(l)]
                continue
            if RE_IND.match(l) or RE_REL.match(l):
                last_relay = None  # a DQ reason line may sit between a relay and its legs -- keep waiting
            if ev is None or rnd == "skip" or team not in l:
                continue
            m = RE_IND.match(l)
            if m and m.group(4).split("-")[0] == team:
                place, nm, age, tm, tail = m.groups()
                st, t = status_time(tail)
                swims.append({"event": ev, "event_name": name, "round": rnd, "final": final,
                              "place": int(place.lstrip("*")) if place != "---" else None, "tie": place.startswith("*"),
                              "time": t, "status": st, "key": swimmer_key(nm, int(age), tm)})
                continue
            m = RE_REL.match(l)
            if m and m.group(2).split("-")[0] == team:
                place, tm, letter, tail = m.groups()
                st, t = status_time(tail)
                last_relay = {"event": ev, "event_name": name, "round": rnd, "final": final, "relay": letter,
                              "place": int(place.lstrip("*")) if place != "---" else None,
                              "time": t, "status": st, "legs": []}
                relays.append(last_relay)
                continue
            unread += 1
    return {"swims": swims, "relays": relays, "unread": unread}


def build(meet_dir, team):
    """meet_dir/source/results.pdf + meet.json -> meet_dir/results.json. Returns a log line (or None)."""
    meet_dir = Path(meet_dir)
    pdf = meet_dir / "source" / "results.pdf"
    out = meet_dir / "results.json"
    if not pdf.exists():
        return None
    meet = json.loads((meet_dir / "meet.json").read_text())
    standards = build_meet.load_standards(meet_dir.parent.parent, meet["meet"].get("course"))
    sw_by = {s["id"]: s for s in meet["swimmers"]}
    data = parse(pdf, team)
    # single-age finals ("Event 35 Girls 11 Year Olds ...") print no "A - Final" heading: a "timed" swim in an
    # event that also has a prelims swim is that event's final
    pre = {(s["key"], s["event"]) for s in data["swims"] if s["round"] == "prelims"}
    for s in data["swims"]:
        if s["round"] == "timed" and (s["key"], s["event"]) in pre:
            s["round"] = "finals"
    missing = []
    for s in data["swims"]:
        sw = sw_by.get(s["key"])
        en = next((e for e in (sw or {}).get("entries", []) if e["event"] == s["event"]), None)
        if not en:
            missing.append(f"{s['key']} ev {s['event']}")
            continue
        s["seed"] = en["seed"]
        a, b = secs(s["time"]), secs(en["seed"])
        s["drop"] = round(a - b, 2) if a is not None and b is not None else None
        if a is not None:
            ev_name = meet["events"][str(s["event"])]["name"]
            cuts = build_meet.cuts_for(standards, ev_name, sw["age"], s["time"])
            seed_met = {c["label"] for c in en.get("cuts", []) if c["met"]}
            s["cuts_met"] = [c["label"] for c in cuts if c["met"]]
            s["new_cuts"] = [{"label": c["label"], "name": c["name"], "cut": c["cut"], "provisional": c["provisional"]}
                             for c in cuts if c["met"] and c["label"] not in seed_met]
    data["swims"] = [s for s in data["swims"] if "seed" in s]
    from hytek import printed_at
    data["printed"] = printed_at(str(pdf))
    data["note"] = "Unofficial — from the host's results PDF; the host's results win."
    out.write_text(json.dumps(data, indent=1))
    msg = (f"results {meet_dir.name}: {len(data['swims'])} {team} swim results, {len(data['relays'])} relays, "
           f"{len({(s['key'], s['event'], c['label']) for s in data['swims'] for c in s.get('new_cuts', [])})} new cuts")
    if missing:
        msg += f"\nWARNING results {meet_dir.name}: {len(missing)} {team} result lines not matched to a psych-sheet " \
               f"entry and left off: {', '.join(missing[:6])}"
    return msg


if __name__ == "__main__":
    print(json.dumps(parse(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "VABR"), indent=1)[:4000])
