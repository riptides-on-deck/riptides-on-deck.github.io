"""ONE-TIME (2026-12-14, coach): Capital Classic 2026 results -> meets/2026-12-10/results.json.

The host never posted HY-TEK results; the coach pulled the meet's live-results export ("Smart Heat Sheet ·
unofficial results", printed Dec 14 10:53 AM), kept as meets/2026-12-10/source/live-results-smart-heat-sheet.pdf.
That layout is unique to this meet, so it is NOT wired into the pipeline: this script was run once by hand and
results.json committed. The pipeline leaves results.json alone while the meet has no HY-TEK results PDF; if the host
ever posts official results, the normal reader takes over and replaces it.

It builds parse_results-shaped swims/relays for the team (time trials 5xx and swim-offs 307S/308S skipped; a
finals no-show takes its A/B/C/D letter from the heat sheet), then runs the site's own parse_results.build() for
seed, drop, cuts and new cuts. Re-run (only if the export is corrected):
  ~/.venvs/riptides/bin/python scripts/oneoff_capital_classic_results.py .
"""
import json, re, sys
from pathlib import Path
REPO = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(REPO / "scripts"))
import parse_results
from build_meet import swimmer_key
TEAM = "VABR"; MEET = REPO / "meets/2026-12-10"
import logging; logging.disable(logging.WARNING)  # pdfplumber font warnings on this export
meet = json.loads((MEET / "meet.json").read_text())
T = r"(?:\d{1,2}:)?\d{1,2}\.\d{2}[LSY]?|NT"
FIN = r"(?:\d{1,2}:)?\d{1,2}\.\d{2}|DQ|NS|DNF|SCR|DFS"
RE_EV = re.compile(r"^#(\d+S?)\s+(.+?)\s+(Prelims|Finals|Timed Final)$")
RE_IND = re.compile(rf"^(\d+|–)\s+(.+?,\s*.+?)\s+(?:SCR\s+|2ND ALT · 13-14\s+|\d(?:ST|ND|RD|TH) ALT[^\d]*)?({T})(?:\s+({FIN}))?\s*$")
RE_REL = re.compile(rf"^(\d+|–)\s+([A-Z][A-Z-]{{1,6}})\s+([A-Z])\s+({T})(?:\s+({FIN}))?\s*$")
RE_INFO = re.compile(r"^(\d{1,2}) · ([A-Z][A-Z-]+)\b")
PDF = MEET / "source" / "live-results-smart-heat-sheet.pdf"
lines = [l.strip() for col in parse_results.columns(str(PDF)) for l in col]
roster = meet["swimmers"]
def leg(initial_last):
    m = re.match(r"([A-Z])\.\s+(.+)$", initial_last.strip())
    if not m: return None
    hits = [s for s in roster if s["name"].split()[0][0] == m.group(1) and s["name"].split(" ", 1)[1].lower() == m.group(2).lower()]
    return {"name": hits[0]["name"], "age": hits[0]["age"]} if len(hits) == 1 else {"name": initial_last.strip(), "age": None}
swims, relays, places, unread = [], [], {}, 0
ev = rnd = grp = None
for i, l in enumerate(lines):
    if (m := RE_EV.match(l.replace(" (cont.)", ""))):
        new = (m.group(1), m.group(3))
        if "(cont.)" not in l or new != (ev, rnd): grp = None
        ev, rnd = new; continue
    if re.match(r"^([A-D]) FINAL\b", l): grp = l[0]; continue
    if ev is None or not ev.isdigit() or ev.startswith("5"): continue  # swim-offs (307S) and time trials (5xx)
    r = {"Prelims": "prelims", "Finals": "finals", "Timed Final": "timed"}[rnd]
    nxt = lines[i + 1] if i + 1 < len(lines) else ""
    if (m := RE_REL.match(l)):
        places.setdefault((ev, r), []).append(m.group(1))
        if m.group(2) != TEAM: continue
        info = []
        for x in lines[i + 1:i + 5]:
            if RE_REL.match(x) or RE_IND.match(x) or x.startswith(("#", "Smart Heat", "===")) or x.isupper(): break
            info.append(x)
        txt = " ".join(info)
        txt = re.sub(r"^VABR\s*·\s*(\d+ pts?\s*·\s*)?", "", txt)
        txt = re.sub(r"\s*[−+]\d+\.\d\d", " ", txt)
        names = [leg(x) for x in re.split(r"\s*·\s*", re.sub(r"\s+", " ", txt)) if re.match(r"[A-Z]\.\s", x.strip())]
        fin = m.group(5)
        relays.append({"event": int(ev), "event_name": meet["events"][ev]["name"], "round": r, "final": None,
                       "relay": m.group(3), "place": int(m.group(1)) if m.group(1).isdigit() else None,
                       "time": fin if fin and fin[0].isdigit() else None,
                       "status": fin if fin and not fin[0].isdigit() else ("NS" if not fin else None),
                       "legs": [n for n in names if n]})
        continue
    if (m := RE_IND.match(l)) and (mi := RE_INFO.match(nxt)):
        places.setdefault((ev, r), []).append(m.group(1))
        if mi.group(2) != TEAM: continue
        fin = m.group(4)
        nm = re.sub(r"\s+(SCR|2ND ALT.*)$", "", m.group(2))
        swims.append({"event": int(ev), "event_name": meet["events"][ev]["name"], "round": r,
                      "final": grp if r == "finals" else None, "place": int(m.group(1)) if m.group(1).isdigit() else None,
                      "tie": False, "time": fin if fin and fin[0].isdigit() else None,
                      "status": fin if fin and not fin[0].isdigit() else ("NS" if not fin else None),
                      "key": swimmer_key(nm, int(mi.group(1)), TEAM + "-VA")})
    elif TEAM in l and not RE_INFO.match(l):
        pass
heats = json.loads((MEET / "heats.json").read_text())
for s in swims:  # a no-show in a final is listed after the last group label: take its letter from the heat sheet
    if s["round"] == "finals" and s["place"] is None:
        s["final"] = heats["finals"].get(str(s["event"]), {}).get("entries", {}).get(s["key"], {}).get("final")
for s in swims + relays:
    s_places = places.get((str(s["event"]), s["round"]), [])
    if "tie" in s: s["tie"] = s["place"] is not None and s_places.count(str(s["place"])) > 1
data = {"swims": swims, "relays": relays, "unread": 0}
parse_results.results_pdfs = lambda d: [PDF]
parse_results.merged = lambda d, t: data
import hytek; hytek.printed_at = lambda p: "2026-12-14T10:53"
print(parse_results.build(MEET, TEAM))
out = MEET / "results.json"; d = json.loads(out.read_text())
d["note"] = "Unofficial — from the meet's live results (printed Dec 14); the host's official results win."
d["source"] = "one-time conversion of the Smart Heat Sheet results export (not a HY-TEK PDF)"
out.write_text(json.dumps(d, indent=1))
