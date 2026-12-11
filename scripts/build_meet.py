#!/usr/bin/env python3
"""Build a team's meet data from the host's HY-TEK PDFs.

Inputs  (meets/<slug>/):  config.json (hand-edited from the invite),
                          source/timeline.pdf (Session Report), source/psych.pdf (Psych Sheet)
Output: meets/<slug>/meet.json

No heats or lanes are guessed here. Heats and lanes only come from real heat
sheets (see update_heats.py). Event start times come from the host's timeline
and are shown on the site as estimates.

Usage: build_meet.py meets/2026-swim-tri-winter-champs
"""
import json, re, sys, datetime
from pathlib import Path
import pdfplumber

TEAM = r"[A-Za-z0-9$&'. ]{1,30}?(?:-[A-Z0-9]{1,4})?-(?:[A-Z]{2}|\s?\d{1,2})"  # "CA-Y-VA": a dash inside the club code (2026-12-10)
TIME = r"NT|NS|(?:\d{1,2}:\d{2}\.\d{2}|\d{1,2}\.\d{2})[LSY]?"


def mins(t):
    """'05:30 PM' -> minutes after midnight."""
    m = re.match(r"(\d{1,2}):(\d{2})\s*([AP]M)", t.strip(), re.I)
    h, mi, ap = int(m.group(1)), int(m.group(2)), m.group(3).upper()
    return (h % 12 + (12 if ap == "PM" else 0)) * 60 + mi


def secs(t):
    """Swim time -> seconds (None for NT)."""
    if not t or not re.match(r"[\d:.]+$", t):
        return None
    p = t.split(":")
    return float(p[0]) * 60 + float(p[1]) if len(p) == 2 else float(p[0])


# ---------------------------------------------------------------- timeline
RE_SESSION = re.compile(r"Session:\s*(\d+)([A-Z]?)\s+(.+?)\s*$")  # "2B" = a second pool running beside session 2
RE_DAY = re.compile(r"Day of Meet:\s*(\d+)\s+Starts at\s+(\d{1,2}:\d{2}\s*[AP]M)", re.I)
RE_ROW = re.compile(r"^(Prelims|Finals-S|Finals-\d|Finals|Semis)\s+(\d+)\s+(.+?)\s+(\d+)\s+(\d+)\s+u?\s*(\d{1,2}:\d{2}\s*[AP]M)")
RE_BREAK = re.compile(r"Break:\s*(\d+)\s*Min", re.I)
RE_FINISH = re.compile(r"Finish Time\s+(\d{1,2}:\d{2}\s*[AP]M)")


def parse_timeline(path):
    sessions, cur = [], None
    with pdfplumber.open(path) as pdf:
        lines = [l.strip() for p in pdf.pages for l in (p.extract_text() or "").splitlines()]
    for l in lines:
        if m := RE_SESSION.search(l):
            name = m.group(3)
            pool = "Deep End" if re.search(r"deep", name, re.I) else "Shallow End" if re.search(r"shallow", name, re.I) else ""
            if not pool and (pm := re.search(r"-\s*(\w+)\s+Pool\s*$", name)):  # "Friday Prelims - Girls Pool"
                pool = pm.group(1)
            # ids stay numbers (team-warmups keys, sort order): "2B" -> 202, "2C" -> 302; the host's label is kept
            sid = int(m.group(1)) + (100 * (ord(m.group(2)) - 64) if m.group(2) else 0)
            cur = {"id": sid, "host_id": m.group(1) + m.group(2), "name": name, "pool": pool, "rows": [], "pending_break": 0}
            sessions.append(cur)
        elif cur and (m := RE_DAY.search(l)):
            cur["day"], cur["start"] = int(m.group(1)), mins(m.group(2))
        elif cur and (m := RE_ROW.match(l)):
            cur["rows"].append({"round": m.group(1), "event": int(m.group(2)), "name": m.group(3).strip(),
                                "entries": int(m.group(4)), "heats": int(m.group(5)), "start": mins(m.group(6)),
                                "break_before": cur.pop("pending_break", 0)})
            cur["pending_break"] = 0
        elif cur and (m := RE_BREAK.search(l)):
            cur["pending_break"] = int(m.group(1))
        elif cur and (m := RE_FINISH.search(l)):
            cur["finish"] = mins(m.group(1))
    for s in sessions:
        s.pop("pending_break", None)
        rows = s["rows"]
        for i, r in enumerate(rows):  # how long this event runs, for spreading heats later
            end = rows[i + 1]["start"] - rows[i + 1]["break_before"] if i + 1 < len(rows) else s.get("finish", r["start"])
            r["duration"] = max(end - r["start"], 0)
    return sessions


# ---------------------------------------------------------------- psych sheet
RE_EV = re.compile(r"^(?:\S*#|Event\s+)?(\d+)\s+(?:\.\.\.\s*\()?((?:Girls|Boys|Mixed|Women|Men)\b.+?(?:Yard|Meter).+?)\)?$")
RE_IND = re.compile(rf"^(\d+)\s+(.+?)\s+(\d{{1,2}})\s+({TEAM})\s+({TIME})$")
RE_REL = re.compile(rf"^(\d+)\s+({TEAM})\s+([A-Z])\s+({TIME})$")
RE_LEG = re.compile(r"([A-Z][A-Za-z'\-. ]*?, [A-Za-z'\-. ()]+?)\s*(\d{1,2})(?=\s|[A-Z]|$)")


def column_edges(pdf):
    """Column boundaries from where "Event" headings start across the whole sheet (2026-12-09: the Capital
    Classic prints TWO columns, Speedo printed three). Falls back to thirds."""
    w = pdf.pages[0].width
    xs = sorted({round(x["x0"]) for p in pdf.pages for x in p.extract_words() if x["text"] == "Event"})
    starts = []
    for x in xs:
        if not starts or x - starts[-1] > 100:
            starts.append(x)
    if len(starts) < 2:
        return [i * w / 3 for i in range(4)]
    return [0] + [x - 6 for x in starts[1:]] + [w]


def parse_psych(path):
    events, ev, last_relay = {}, None, None
    with pdfplumber.open(path) as pdf:
        meet_line = (pdf.pages[0].extract_text() or "").splitlines()[1]
        edges = column_edges(pdf)
        for page in pdf.pages:
            for x0, x1 in zip(edges, edges[1:]):
                text = page.crop((x0, 0, x1, page.height)).extract_text(x_tolerance=1.5) or ""
                for l in text.splitlines():
                    l = re.sub(r"\s+#\s*$", "", l.strip())  # '#' bleeding in from the next column's header
                    if m := RE_EV.match(l):
                        num = int(m.group(1))
                        ev = events.setdefault(num, {"event": num, "name": m.group(2).strip(), "relay": "Relay" in l,
                                                     "entries": []})
                        last_relay = None
                    elif ev is None:
                        continue
                    elif not ev["relay"] and (m := RE_IND.match(l)):
                        ev["entries"].append({"rank": int(m.group(1)), "name": m.group(2), "age": int(m.group(3)),
                                              "team": m.group(4), "seed": m.group(5)})
                    elif ev["relay"] and (m := RE_REL.match(l)):
                        last_relay = {"rank": int(m.group(1)), "team": m.group(2), "relay": m.group(3),
                                      "seed": m.group(4), "legs": []}
                        ev["entries"].append(last_relay)
                    elif ev["relay"] and last_relay is not None and (legs := RE_LEG.findall(l)):
                        last_relay["legs"] += [{"name": n.strip(), "age": int(a)} for n, a in legs]
    meet = re.sub(r"\s*-\s*-?\s*\d{1,2}/\d{1,2}/\d{4}.*$", "", meet_line).strip()
    return meet, events


# ---------------------------------------------------------------- helpers
def split_name(full):
    """'Cooper, Nolan R' -> ('Cooper', 'Nolan')."""
    last, _, rest = full.partition(",")
    first = rest.strip()
    first = re.sub(r"\s+[A-Z]$", "", first)  # drop middle initial
    return last.strip(), first


def swimmer_key(name, age, team):
    last, first = split_name(name)
    first = re.sub(r"\s*\(.*?\)", "", first).split(" ")[0]
    return f"{team.split('-')[0]}|{last.lower()}|{first.lower()}|{age}"


def finals_rule(ev_name, finalists, heats=1, protected_ages=None, a_final_size=None):
    """How many from this swimmer's age band make it back. 11-12 events are scored by single age.
    Meet-specific, ONLY when the meet's packet says so (config.json; Capital Classic 2026):
      protected_ages [13, 14]: the LAST finals heat of a 13 & Over event is protected for those ages -- the
        open places are the other heats, then the fastest 13-14s not already in.
      a_final_size: the packet's A-final size ("placing 1st- 8th ... Championship Heat (A)")."""
    if re.search(r"\b11-12\b", ev_name):
        return {"per_age": True, "count": finalists // 2}
    rule = {"per_age": False, "count": finalists}
    if a_final_size:
        rule["a_final"] = a_final_size
    if protected_ages and heats >= 2 and re.search(r"\b13 & Over\b", ev_name, re.I):
        per_heat = finalists // heats
        rule.update(count=finalists - per_heat, protected={"ages": protected_ages, "count": per_heat})
    return rule


# ---------------------------------------------------------------- time standards (cuts)
def course_of(name):
    """Course named in one HY-TEK event name: 'Yard' -> SCY, 'LC Meter' -> LCM, 'SC Meter' -> SCM."""
    if re.search(r"\bYards?\b", name, re.I):
        return "SCY"
    if m := re.search(r"\b(LC|SC)\s+Meters?\b", name, re.I):
        return m.group(1).upper() + "M"
    return None  # bare 'Meter' can't tell 25 m from 50 m; don't guess


def detect_course(psych):
    """The meet's course if every individual event agrees, else None (-> no cut tags, WARNING)."""
    found = {course_of(e["name"]) for e in psych.values() if not e["relay"]}
    return found.pop() if len(found) == 1 else None


def load_standards(root, course):
    """standards/index.json + one CSV per standard (event,sex,age,course,time). Only rows for this
    meet's course are kept, and a standard with none is dropped. Times are never converted between
    courses. Unknown course -> no standards."""
    import csv
    d = Path(root) / "standards"
    if not course or not (d / "index.json").exists():
        return []
    out = []
    for m in json.loads((d / "index.json").read_text())["standards"]:
        rows = {(r["event"], r["sex"], r["age"]): r["time"]
                for r in csv.DictReader(open(d / f"{m['id']}.csv")) if r["course"] == course}
        if rows:
            out.append({**m, "rows": rows})
    return out


STROKE = {"freestyle": "Free", "backstroke": "Back", "breaststroke": "Breast", "butterfly": "Fly",
          "im": "IM", "individual medley": "IM"}


def event_key(name):
    """'Boys 13-14 100 Breaststroke' / 'Girls 11-12 200 LC Meter IM' -> ('100 Breast', 'M') etc.;
    None for relays / unknown."""
    if re.search(r"relay", name, re.I):
        return None
    m = re.search(r"(\d+)\s+(?:Yards?\s+|(?:[LS]C\s+)?Meters?\s+)?(Freestyle|Backstroke|Breaststroke|Butterfly|Individual Medley|IM)\b", name, re.I)
    sx = "F" if re.search(r"\b(Girls|Women)\b", name, re.I) else "M" if re.search(r"\b(Boys|Men)\b", name, re.I) else None
    if not m or not sx:
        return None
    return f"{m.group(1)} {STROKE[m.group(2).lower()]}", sx


def bands_for(age):
    b = []
    if age <= 10: b.append("10U")
    if 11 <= age <= 12: b.append("11-12")
    if age <= 12: b.append("12U")
    if 13 <= age <= 14: b.append("13-14")
    if age >= 15: b.append("15O")
    return b


def cuts_for(standards, ev_name, age, seed):
    k = event_key(ev_name)
    s = secs(seed)
    if not k or s is None:
        return []
    ev, sx = k
    out = []
    for st in standards:
        t = next((st["rows"][(ev, sx, b)] for b in bands_for(age) if (ev, sx, b) in st["rows"]), None)
        if t is None and (ev, sx, "Open") in st["rows"] and age >= st.get("open_age_from", 0):
            t = st["rows"][(ev, sx, "Open")]
        if t is None:
            continue
        c = secs(t)
        out.append({"label": st["label"], "name": st["name"], "cut": t, "met": s <= c, "gap": round(s - c, 2),
                    "provisional": bool(st.get("provisional"))})
    out.sort(key=lambda x: -secs(x["cut"]))  # easiest cut first
    return out


# ---------------------------------------------------------------- build
def build(meet_dir):
    meet_dir = Path(meet_dir)
    cfg = json.loads((meet_dir / "config.json").read_text())
    team = cfg["team"]
    sessions = parse_timeline(meet_dir / "source" / "timeline.pdf")
    meet_name, psych = parse_psych(meet_dir / "source" / "psych.pdf")
    course = cfg.get("course") or detect_course(psych)
    standards = load_standards(meet_dir.parent.parent, course)

    # apply start-time overrides from the invite (shift the whole session)
    for s in sessions:
        sc = cfg["sessions"].get(str(s["id"]), {})
        s["start_timeline"] = s["start"]
        if sc.get("start_override"):
            shift = mins(sc["start_override"]) - s["start"]
            s["start"] += shift
            for r in s["rows"]:
                r["start"] += shift
            if "finish" in s:
                s["finish"] += shift
        s.update({k: v for k, v in sc.items() if k != "start_override"})

    # every appearance of every event across sessions
    appear = {}
    for s in sessions:
        for r in s["rows"]:
            appear.setdefault(r["event"], []).append({**r, "session": s["id"], "day": s["day"], "pool": s["pool"]})

    events = {}
    for num, apps in sorted(appear.items()):
        rounds = {a["round"]: a for a in apps}
        e = {"event": num, "name": apps[0]["name"], "relay": "Relay" in apps[0]["name"]}
        if "Prelims" in rounds:
            e["type"] = "prelim_final"
            e["swim"] = rounds["Prelims"]
            e["final"] = rounds.get("Finals")
        elif "Finals-S" in rounds:
            e["type"] = "timed_final_top_heat_at_night"
            e["swim"] = rounds["Finals-S"]
            # the night heats: "Finals-1" = top heat (Speedo 2026), "Finals-2" = top 2 heats (Capital Classic 2026)
            e["final"] = next((rounds[k] for k in sorted(rounds) if re.fullmatch(r"Finals-\d", k)), None)
        else:
            e["type"] = "timed_final"
            e["swim"] = apps[0]
            e["final"] = None
        e["fast_to_slow"] = num in cfg.get("fast_to_slow_events", [])
        e["own_timer"] = num in cfg.get("own_timer_events", [])
        if num in psych:
            e["field"] = len(psych[num]["entries"])
        if e["final"]:
            e["finals_rule"] = finals_rule(e["name"], e["final"]["entries"], e["final"]["heats"],
                                           None if e["relay"] else cfg.get("protected_ages"),  # relays: no age heat
                                           cfg.get("a_final_size"))
        events[num] = e

    # finals cutoffs from the psych sheet (seed of the last qualifier, by age band where it applies)
    def cutoff(num, age=None, count=None):
        ent = [x for x in psych[num]["entries"] if x["seed"] not in ("NT", "NS")]
        rule = events[num].get("finals_rule")
        if not rule:
            return None
        if rule["per_age"] and age is not None:
            ent = [x for x in ent if x["age"] == age]
        n = count or rule["count"]
        return ent[n - 1]["seed"] if len(ent) >= n else None

    def place_in_band(num, x):
        rule = events[num].get("finals_rule")
        pool = psych[num]["entries"]
        if rule and rule["per_age"]:
            pool = [y for y in pool if y.get("age") == x["age"]]
        return pool.index(x) + 1, len(pool)

    for num, e in events.items():
        if e.get("finals_rule") and num in psych:
            r = e["finals_rule"]
            if r["per_age"]:
                ages = sorted({x["age"] for x in psych[num]["entries"]})
                e["cutoffs"] = {str(a): {"finals": cutoff(num, a), "a_final": None} for a in ages}
            else:
                # A final: the packet's size when it states one, else half the finalists (finals of 18+)
                a = cutoff(num, count=r["a_final"]) if r.get("a_final") and r["count"] > r["a_final"] else \
                    cutoff(num, count=r["count"] // 2) if r["count"] >= 18 else None
                e["cutoffs"] = {"all": {"finals": cutoff(num), "a_final": a}}
                if p := r.get("protected"):  # slowest seed that still makes the protected heat
                    ent = [x for x in psych[num]["entries"] if x["seed"] not in ("NT", "NS")]
                    rest = [x for x in ent[r["count"]:] if x["age"] in p["ages"]]
                    e["cutoffs"]["protected"] = {"finals": rest[p["count"] - 1]["seed"] if len(rest) >= p["count"] else None,
                                                 "a_final": a}

    # team swimmers
    swimmers = {}
    for num, pe in sorted(psych.items()):
        if num not in events:
            continue
        for x in pe["entries"]:
            if x["team"].split("-")[0] != team:
                continue
            if pe["relay"]:
                continue
            k = swimmer_key(x["name"], x["age"], x["team"])
            last, first = split_name(x["name"])
            sw = swimmers.setdefault(k, {"id": k, "name": f"{first} {last}", "sort": f"{last}, {first}",
                                         "age": x["age"], "entries": [], "relays": []})
            band_place, band_n = place_in_band(num, x)
            p = (events[num].get("finals_rule") or {}).get("protected")
            prot = None  # place among the protected ages seeded OUTSIDE the open finals places
            if p and x["age"] in p["ages"] and band_place > events[num]["finals_rule"]["count"]:
                prot = 1 + sum(1 for y in pe["entries"][events[num]["finals_rule"]["count"]:pe["entries"].index(x)]
                               if y["age"] in p["ages"])
            sw["entries"].append({"event": num, "seed": x["seed"], "rank": x["rank"], "of": len(pe["entries"]),
                                  "band_rank": band_place, "band_of": band_n, **({"protected_rank": prot} if prot else {}),
                                  "dist": int(event_key(events[num]["name"])[0].split()[0]) if event_key(events[num]["name"]) else None,
                                  "cuts": cuts_for(standards, events[num]["name"], x["age"], x["seed"])})

    relays = []
    for num, pe in sorted(psych.items()):
        if not pe["relay"] or num not in events:
            continue
        for x in pe["entries"]:
            if x["team"].split("-")[0] != team:
                continue
            r = {"event": num, "relay": x["relay"], "seed": x["seed"], "rank": x["rank"], "of": len(pe["entries"]),
                 "legs": [{"name": " ".join(reversed(split_name(l["name"]))), "age": l["age"],
                           "id": swimmer_key(l["name"], l["age"], x["team"])} for l in x["legs"]]}
            relays.append(r)
            for leg in r["legs"]:
                if leg["id"] in swimmers:
                    swimmers[leg["id"]]["relays"].append({"event": num, "relay": x["relay"]})

    out = {
        "generated": datetime.datetime.now().isoformat(timespec="minutes"),
        "meet": {**{k: cfg.get(k) for k in ("slug", "title", "dates", "start", "end", "venue", "address", "team",
                                            "team_name", "days", "checkin", "notes", "has_invite")}, "course": course},
        "checkin_events_match": cfg.get("checkin_events_match"),
        "checkin_note": cfg.get("checkin_note"),
        "host_meet_name": meet_name,
        "sessions": [{k: s.get(k) for k in ("id", "name", "pool", "day", "start", "start_timeline", "finish",
                                             "warmup", "warmup_end", "warmup_note", "note", "rows")} for s in sessions],
        "events": {str(k): v for k, v in events.items()},
        "swimmers": sorted(swimmers.values(), key=lambda s: s["sort"]),
        "relays": relays,
        "standards": [{k: st.get(k) for k in ("label", "name", "note", "provisional")} for st in standards],
    }
    path = meet_dir / "meet.json"
    if path.exists():  # keep the old timestamp when nothing else changed (avoids empty commits)
        old = json.loads(path.read_text())
        if {**old, "generated": None} == {**out, "generated": None}:
            out["generated"] = old["generated"]
    path.write_text(json.dumps(out, indent=1))
    return out


if __name__ == "__main__":
    o = build(sys.argv[1])
    print(f"{len(o['swimmers'])} {o['meet']['team']} swimmers, {sum(len(s['entries']) for s in o['swimmers'])} swims, "
          f"{len(o['relays'])} relays, {len(o['events'])} events, {len(o['sessions'])} sessions")
