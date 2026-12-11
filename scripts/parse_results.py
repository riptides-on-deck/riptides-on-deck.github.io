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

SESSION RESULTS (2026-12-10, Capital Classic): a host may post results one session at a time. Every results PDF
for a meet is kept (meets/<slug>/results/*.pdf, plus the older single source/results.pdf) and they are MERGED in
print-stamp order: a newer PDF replaces only the event+round sections it prints, so Thursday's results stay when
Friday's arrive. A single PDF gives exactly what it always did.
Also: a cut tag after the time ("27.37 YNAT") is ignored, and a first name cut off by the host's column
("Huffman, Remingto 1n3 M") is put back together and matched to the ONE psych entrant in that event with the
same team, last name and age (as the heat-sheet reader does).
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
TAG = r"(?:\s+[A-Z]{2,6})?"  # "27.37 YNAT": cut tag after the time (2026-12-10)
RE_IND = re.compile(r"^(\*?\d+|---)\s+(.+?,.*?)\s+(\d{1,2})\s*(" + TEAM_RE + r")\s+(NS|SCR|DFS|DQ(?:\s+[JX]?[\d:.]+|\s+DQ)?|[JX]?[\d:]*\d\.\d\d)" + TAG + r"\s*$")
RE_REL = re.compile(r"^(\*?\d+|---)\s+(" + TEAM_RE + r")\s+([A-Z])\s+(NS|SCR|DFS|DQ(?:\s+[\d:.]+)?|[JX]?[\d:]*\d\.\d\d)" + TAG + r"\s*$")
RE_CLIP = re.compile(r"\s(\d)(?:[a-z]{1,3}|\s[A-Z])(\d)(?:\s[A-Z])?(?=\s*" + TEAM_RE + r"\s)")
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
    printed = set()  # (event, round) sections this PDF prints -- what it replaces when merged
    ev = name = rnd = final = None
    last_relay = None
    for lines in columns(path):
        for raw in lines:
            l = RE_CLIP.sub(r" \1\2", raw.strip())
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
            if ev is not None and rnd != "skip":
                printed.add((ev, rnd))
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
    return {"swims": swims, "relays": relays, "unread": unread, "printed_sections": sorted(printed)}


def results_pdfs(meet_dir):
    """Every results PDF for the meet, oldest print first (the single source/results.pdf of older meets too)."""
    from hytek import printed_at
    pdfs = [p for p in [meet_dir / "source" / "results.pdf"] if p.exists()] + sorted((meet_dir / "results").glob("*.pdf"))
    return sorted(pdfs, key=lambda p: printed_at(str(p)) or "")


def merged(meet_dir, team):
    """Parse every results PDF; a newer one replaces only the (event, round) sections it prints."""
    data = {"swims": [], "relays": [], "unread": 0}
    for pdf in results_pdfs(meet_dir):
        d = parse(pdf, team)
        sec = set(map(tuple, d["printed_sections"]))
        # a single-age final prints as "timed" (fixed up later): it replaces that event's finals too
        cover = sec | {(e, "finals") for e, r in sec if r == "timed"} | {(e, "timed") for e, r in sec if r == "finals"}
        data["swims"] = [s for s in data["swims"] if (s["event"], s["round"]) not in cover] + d["swims"]
        data["relays"] = [r for r in data["relays"] if (r["event"], r["round"]) not in cover] + d["relays"]
        data["unread"] += d["unread"]
    return data


def build(meet_dir, team):
    """meet_dir/source/results.pdf + meet.json -> meet_dir/results.json. Returns a log line (or None)."""
    meet_dir = Path(meet_dir)
    out = meet_dir / "results.json"
    pdfs = results_pdfs(meet_dir)
    if not pdfs:
        return None
    meet = json.loads((meet_dir / "meet.json").read_text())
    standards = build_meet.load_standards(meet_dir.parent.parent, meet["meet"].get("course"))
    sw_by = {s["id"]: s for s in meet["swimmers"]}
    data = merged(meet_dir, team)
    entrants = {}
    for sid, sw in sw_by.items():
        for e in sw["entries"]:
            entrants.setdefault(e["event"], []).append(sid)
    for s in data["swims"]:  # first name cut off by the host's column -> the ONE matching psych entrant
        if s["key"] not in sw_by:
            p = s["key"].split("|")
            hits = [k for k in entrants.get(s["event"], []) if len(p) == 4 and len(p[2]) >= 4 and
                    (q := k.split("|"))[0] == p[0] and q[1] == p[1] and q[3] == p[3] and q[2].startswith(p[2])]
            if len(hits) == 1:
                s["key"] = hits[0]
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
    data["printed"] = max((printed_at(str(p)) or "" for p in pdfs), default="") or None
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
