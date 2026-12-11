"""Heat sheet PHOTOS from the pool deck -> a checked heat-sheet file the pipeline merges like a PDF.

A photo has no text layer, so a person (Claude, in the coach's chat) reads ONLY the team's lines off
it into a small draft file. This script then checks every line against what the host already
published and prints a read-back for the coach. Nothing goes live until the coach says "post it".

  check <meet_dir> <draft.json>                        -- validate + print the read-back and its CODE
                                                          (exit 1 on any ERROR)
  add   <meet_dir> <draft.json> --code XXXX [photo ...] -- check again, then write
                                                          meets/<slug>/heat-sheets/photo-<stamp>.json

READ-BACK CODE (2026-12-03): `check` prints a 4-character code computed from the read-back text.
`add` refuses unless --code matches the CURRENT draft's read-back, so what gets published is exactly
what the coach confirmed. Change the draft -> new read-back -> new code -> read it back again.
(On 12-03 a stale draft went live for 5 minutes because `add` ran on the wrong file.)

Draft (written by Claude from the photo; only what the photo SHOWS -- never fill a gap):
  {"round": "prelims" | "finals",            # prelims also covers timed-final events
   "label": "Fri AM prelims, Deep End p.2",  # optional; shown in the site's "Heat sheets in" line
   "entries": [
     {"event": 12, "heat": 5, "lane": 4, "swimmer": "Oliver Queen"},
     {"event": 12, "heat": 4, "of": 7, "lane": 2, "swimmer": "Thatcher Kidd"},   # "of" only if printed
     {"event": 12, "heat": 6, "lane": 7, "swimmer": "Oliver Queen", "start": "8:58 AM"},  # printed "Starts at"
     {"event": 49, "heat": 2, "lane": 3, "relay": "A"},
     {"event": 12, "heat": 2, "lane": 4, "final": "A", "swimmer": "Oliver Queen", "prelim": "1:02.34"},  # finals sheet
                                                    # ("prelim" = the Prelims time the finals sheet prints; optional)
     {"event": 12, "alternate": 1, "swimmer": "Thatcher Kidd"},                    # finals alternates
     {"event": 16, "heat": 9, "lane": 3, "swimmer": "Nick Rau", "override": true}  # see below
   ]}

Checks (ERROR blocks the write):
  - the event exists and has that round (finals only for prelim/final events)
  - the swimmer is a team swimmer (one match only) ENTERED in that event on the psych sheet;
    a relay letter must be one of the team's relays in that event
  - lane 0-10; heat >= 1 and not above the session report's heat count for that round
    ("override": true lets ONE entry past the heat-count check when the coach confirms the photo
    really says so -- hosts sometimes add heats)
  - no two entries share an event+heat+lane, and no swimmer appears twice in an event
Notes (not errors): team swimmers entered in an event the photo covers but not on it ("still pending"
-- often just on the next page), and events a host PDF already covers (the PDF stays in charge).

How it merges (update_heats.py): photo sheets sort BEFORE every PDF, so a host PDF for the same event
wins for every heat it prints. Photos only ADD swimmers: a swimmer missing from a photo stays "after heat sheet", never
"not on sheet", and two photos of one event (page 1, page 2) combine.

The photos themselves stay OFF the public repo: copied to ~/riptides-photos/<slug>/ for the record.
"""
import json, re, sys, shutil, datetime, hashlib
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from update_heats import bucket_of
from pathlib import Path

PHOTO_STORE = Path.home() / "riptides-photos"


def norm(s):
    return re.sub(r"[^a-z ]", "", s.lower().replace(",", " ")).split()


def find_swimmer(meet, text):
    """'Oliver Queen', 'Queen, Oliver', 'Oliver Queen (13)' -> the one matching team swimmer, or an error."""
    m = re.search(r"\((\d+)\)", text)
    age = int(m.group(1)) if m else None
    words = set(norm(re.sub(r"\(.*?\)", "", text)))
    hits = [s for s in meet["swimmers"] if words and words <= set(norm(s["name"])) and (age is None or s["age"] == age)]
    if len(hits) == 1:
        return hits[0], None
    if not hits:
        return None, f"no team swimmer called '{text}'"
    return None, f"'{text}' matches {len(hits)} swimmers ({', '.join(h['name'] for h in hits)}) -- add the age"


def short(ev):
    return ev["name"].replace(" Yard", "").replace("Freestyle", "Free").replace("Backstroke", "Back") \
        .replace("Breaststroke", "Breast").replace("Butterfly", "Fly").replace("Individual Medley", "IM")


def check(meet_dir, draft):
    meet_dir = Path(meet_dir)
    meet = json.loads((meet_dir / "meet.json").read_text())
    rnd = draft.get("round")
    errors, notes, good = [], [], []
    if rnd not in ("prelims", "finals"):
        errors.append('"round" must be "prelims" or "finals"')
        return errors, notes, good, meet
    seen_spot, seen_sw = {}, set()
    for n, x in enumerate(draft.get("entries", []), 1):
        where = f"line {n} (Ev {x.get('event')})"
        ev = meet["events"].get(str(x.get("event")))
        if not ev:
            errors.append(f"{where}: event {x.get('event')} isn't in this meet"); continue
        row = ev["final"] if rnd == "finals" else ev["swim"]
        if rnd == "finals" and not row:
            errors.append(f"{where}: {short(ev)} has no finals (it's a timed final -- use a prelims draft)"); continue
        who, key = None, None
        if "relay" in x:
            if not ev["relay"]:
                errors.append(f"{where}: {short(ev)} isn't a relay"); continue
            letters = [r["relay"] for r in meet["relays"] if r["event"] == ev["event"]]
            if x["relay"] not in letters:
                errors.append(f"{where}: no '{x['relay']}' relay for the team in {short(ev)} (psych sheet has: "
                              f"{', '.join(letters) or 'none'})"); continue
            who, key = f"“{x['relay']}” relay", ("relay", x["relay"])
        else:
            sw, err = find_swimmer(meet, str(x.get("swimmer", "")))
            if err:
                errors.append(f"{where}: {err}"); continue
            if not any(e["event"] == ev["event"] for e in sw["entries"]):
                errors.append(f"{where}: {sw['name']} isn't entered in {short(ev)} on the psych sheet"); continue
            who, key = sw["name"], ("swimmer", sw["id"])
        if (ev["event"], key) in seen_sw:
            errors.append(f"{where}: {who} is listed twice in {short(ev)}"); continue
        seen_sw.add((ev["event"], key))
        if "prelim" in x and not re.fullmatch(r"(\d{1,2}:)?\d{1,2}\.\d{2}", str(x["prelim"])):
            errors.append(f"{where}: {who}: prelim time '{x['prelim']}' isn't a time like 1:02.34"); continue
        if "alternate" in x:
            if rnd != "finals":
                errors.append(f"{where}: alternates only appear on finals sheets"); continue
            good.append({**x, "_ev": ev, "_who": who, "_key": key}); continue
        heat, lane = x.get("heat"), x.get("lane")
        if not isinstance(heat, int) or heat < 1:
            errors.append(f"{where}: {who}: heat must be a whole number from 1"); continue
        if not isinstance(lane, int) or not 0 <= lane <= 10:
            errors.append(f"{where}: {who}: lane must be 0-10"); continue
        if heat > (row.get("heats") or 99) and not x.get("override"):
            errors.append(f"{where}: {who}: heat {heat}, but the session report has only {row['heats']} heats "
                          f"for {short(ev)} -- re-check the photo (if it really says {heat}, mark it override)")
            continue
        if "prelim" in x and not re.fullmatch(r"(\d{1,2}:)?\d{1,2}\.\d{2}", str(x["prelim"])):
            errors.append(f"{where}: {who}: prelim time '{x['prelim']}' isn't a time like 1:02.34"); continue
        spot = (ev["event"], heat, lane)
        if spot in seen_spot:
            errors.append(f"{where}: {who} and {seen_spot[spot]} are both in heat {heat} lane {lane}"); continue
        seen_spot[spot] = who
        good.append({**x, "_ev": ev, "_who": who, "_key": key})

    # notes: team swimmers in the covered events that the photo doesn't show; events a PDF already covers
    covered = sorted({g["_ev"]["event"] for g in good})
    pdf_events = set()
    for p in (meet_dir / "heat-sheets").glob("*.json") if (meet_dir / "heat-sheets").exists() else []:
        sh = json.loads(p.read_text())
        if sh.get("source") != "photo":  # only the SAME round counts (a prelims PDF doesn't cover finals, 12-05)
            pdf_events |= {e["event"] for e in sh.get("events", [])
                           if (bucket_of(sh, e) == "finals") == (rnd == "finals")}
    for num in covered:
        ev = meet["events"][str(num)]
        shown = {g["_key"] for g in good if g["_ev"]["event"] == num}
        if ev["relay"]:
            missing = [f"“{r['relay']}” relay" for r in meet["relays"] if r["event"] == num and ("relay", r["relay"]) not in shown]
        else:
            missing = [s["name"] for s in meet["swimmers"] if any(e["event"] == num for e in s["entries"]) and ("swimmer", s["id"]) not in shown]
        if missing and rnd == "prelims":
            notes.append(f"Ev {num}: not on this photo, still pending: {', '.join(missing)}")
        if num in pdf_events:
            notes.append(f"Ev {num}: a host PDF already covers this event -- the PDF stays in charge")
    return errors, notes, good, meet


def readback(draft, good):
    lines, by = [], {}
    for g in good:
        by.setdefault(g["_ev"]["event"], []).append(g)
    for num in sorted(by):
        ev = by[num][0]["_ev"]
        parts = []
        for g in sorted(by[num], key=lambda g: (g.get("heat") or 99, g.get("lane") or 0, g.get("alternate") or 0)):
            if "alternate" in g:
                parts.append(f"{g['_who']} Alt #{g['alternate']}{(' prelim ' + g['prelim']) if g.get('prelim') else ''}")
            else:
                parts.append(f"{g['_who']} H{g['heat']}{('/' + str(g['of'])) if g.get('of') else ''} L{g['lane']}"
                             f"{(' @' + g['start']) if g.get('start') else ''}"
                             f"{(' ' + g['final'] + ' final') if g.get('final') else ''}"
                             f"{(' prelim ' + g['prelim']) if g.get('prelim') else ''}{' (override)' if g.get('override') else ''}")
        lines.append(f"Ev {num} {short(ev)}: " + " · ".join(parts))
    return f"{draft['round'].upper()} from photo{(' — ' + draft['label']) if draft.get('label') else ''}\n" + "\n".join(lines)


def to_sheet(draft, good, team, stamp):
    """The same shape parse_heatsheet.py produces, so update_heats.merge needs nothing special."""
    events = {}
    for g in good:
        ev = g["_ev"]
        e = events.setdefault(ev["event"], {"event": ev["event"], "name": ev["name"], "relay": ev["relay"],
                                            "heats": [], "alternates": []})
        if "relay" in g:
            entry = {"lane": g["lane"], "team": team, "relay": g["relay"]}
        else:
            sw = next(s for s in g["_meet"]["swimmers"] if s["id"] == g["_key"][1])
            entry = {"team": team, "name": sw["sort"], "age": sw["age"]}
        if "alternate" in g:
            if not e["alternates"]:
                e["alternates"].append({"alternates": True, "group": None, "entries": []})
            e["alternates"][0]["entries"].append({**entry, "rank": g["alternate"],
                                                  **({"prelim": g["prelim"]} if g.get("prelim") else {})})
            continue
        entry["lane"] = g["lane"]
        if g.get("prelim"):
            entry["prelim"] = g["prelim"]
        h = next((h for h in e["heats"] if h["heat"] == g["heat"] and h.get("final") == g.get("final")), None)
        if not h:
            h = {"heat": g["heat"], "of": g.get("of"), "round": "Finals" if draft["round"] == "finals" else "Prelims",
                 "entries": []}
            if g.get("final"):
                h.update({"final": g["final"], "group": None})
            e["heats"].append(h)
        h["of"] = h["of"] or g.get("of")
        if g.get("start"):
            h["start"] = g["start"]
        h["entries"].append(entry)
    now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    return {"source": "photo", "session": "Photo · Finals" if draft["round"] == "finals" else "Photo · Prelims",
            "label": "Photo" + (f": {draft['label']}" if draft.get("label") else ""), "printed": None,
            "uploaded": now, "file": f"photo-{stamp}.json", "events": list(events.values()), "_unparsed": []}


def code_of(text):
    return hashlib.sha256(text.encode()).hexdigest()[:4].upper()


def main():
    args = sys.argv[1:]
    code = None
    if "--code" in args:
        i = args.index("--code"); code = args[i + 1].upper() if i + 1 < len(args) else ""; del args[i:i + 2]
    if len(args) < 3 or args[0] not in ("check", "add"):
        print(__doc__); sys.exit(2)
    cmd, meet_dir, draft_path, photos = args[0], Path(args[1]), Path(args[2]), args[3:]
    draft = json.loads(draft_path.read_text())
    errors, notes, good, meet = check(meet_dir, draft)
    rb = readback(draft, good) if good else "(nothing usable)"
    print(rb)
    for n in notes:
        print("NOTE  " + n)
    for e in errors:
        print("ERROR " + e)
    if errors:
        sys.exit(1)
    print(f"READ-BACK CODE {code_of(rb)}")
    if cmd == "check":
        return
    if code != code_of(rb):
        print(f"REFUSED: --code {code or '(none)'} doesn't match this draft's read-back ({code_of(rb)}). "
              "Read THIS read-back to the coach and get \"post it\" for it first.")
        sys.exit(1)
    team = json.loads((meet_dir.parent.parent / "team.json").read_text())["team"]
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    for g in good:
        g["_meet"] = meet
    sheet = to_sheet(draft, good, team, stamp)
    store = meet_dir / "heat-sheets"
    store.mkdir(parents=True, exist_ok=True)
    (store / sheet["file"]).write_text(json.dumps(sheet, indent=1))
    keep = PHOTO_STORE / meet_dir.name
    for i, p in enumerate(photos, 1):
        keep.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, keep / f"photo-{stamp}-{i}{Path(p).suffix.lower()}")
    print(f"wrote {store / sheet['file']}" + (f"; {len(photos)} photo(s) kept in {keep}" if photos else ""))


if __name__ == "__main__":
    main()
