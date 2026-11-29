"""Write a meet's config.json automatically from the invite + host timeline + team.json.

Nothing here is meant to be edited by hand. If the invite can't be read for something
(e.g. a warm-up time), the site falls back to a clearly-labeled approximation and the
build log prints a WARNING.
"""
import json, re, datetime
from pathlib import Path
from hytek import first_text, DAYNAMES
from build_meet import parse_timeline, parse_psych, detect_course, mins

TIME = r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?"


def fmt(m):
    h, mi = divmod(int(m), 60)
    return f"{h % 12 or 12}:{mi:02d} {'PM' if h >= 12 else 'AM'}"


def to_min(h, mi, ap):
    return (int(h) % 12 + (12 if ap.lower() == "p" else 0)) * 60 + int(mi or 0)


def section(text, name):
    """Text from 'NAME:' up to the next ALL-CAPS 'HEADER:' at line start."""
    m = re.search(rf"^{name}\s*:(.*?)(?=^[A-Z][A-Z /&\-]{{3,}}:)", text, re.S | re.M)
    return m.group(1) if m else ""


def read_invite(path):
    t = first_text(path, pages=6)
    out = {"warmups": [], "checkin": {}, "fast_to_slow": [], "own_timers": False}

    # location
    m = re.search(r"LOCATION\s*:\s*(.+)", t)
    if m:
        loc = re.sub(r"\.?\s*\(?\d{3}\)?[-. ]\d{3}[-. ]\d{4}.*$", "", m.group(1)).strip(" .")
        venue, _, addr = loc.partition(",")
        out["venue"], out["address"] = venue.strip(), addr.strip() or venue.strip()

    # warm-ups: one statement per bullet; sub-lines inherit the bullet's heading
    wu = section(t, r"WARM-?\s*UPS?")
    ctx = None
    for raw in wu.splitlines():
        line = raw.strip()
        if line in ("o", "", "●"):
            continue
        new_bullet = line.startswith("●")
        line = line.lstrip("●o ").strip()
        cat = "finals" if re.search(r"final", line, re.I) else "10u" if re.search(r"10\s*&\s*u|10\s*&\s*under|10u", line, re.I) \
            else "morning" if re.search(r"morning|\bam session", line, re.I) else None
        days = [d for d in DAYNAMES if re.search(d, line, re.I)]
        wm = re.search(rf"warm-?\s*ups?\s*:?\s*(?:start\s*)?(?:at\s*|a\s+)?(no earlier than|not before)?\s*(\d{{1,2}})(?::(\d{{2}}))?\s*(?:([ap])\.?\s*m\.?)?(?:\s*[-–]\s*{TIME})?", line, re.I)
        cm = re.search(rf"competition[^0-9]*?(\d{{1,2}})(?::(\d{{2}}))?\s*([ap])\.?\s*m", line, re.I)
        if new_bullet:
            ctx = None
        if not wm:
            if cat and not days:
                ctx = cat  # heading like "Morning sessions:" / "10&Under Preliminary Sessions:"
            continue
        ap = wm.group(4) or wm.group(7) or (cm.group(3) if cm else None)
        h = int(wm.group(2))
        if not ap:
            ap = "p" if (cat == "finals" or h < 7 or h == 12) else "a"
        entry = {"days": days, "cat": cat or ctx, "warmup": to_min(h, wm.group(3), ap),
                 "note": (wm.group(1) or "").lower() or None}
        if wm.group(5):
            entry["warmup_end"] = to_min(wm.group(5), wm.group(6), wm.group(7))
        if cm:
            entry["start"] = to_min(cm.group(1), cm.group(2), cm.group(3))
        out["warmups"].append(entry)

    # positive check-in deadlines ("Friday Events: By 6pm Thursday")
    for m in re.finditer(rf"(\w+day)\s+Events?\s*:\s*By\s*{TIME}\s*(?:on\s+)?(\w+day)?", t, re.I):
        day = m.group(1).title()
        when = fmt(to_min(m.group(2), m.group(3), m.group(4)))
        by_day = (m.group(5) or day).title()
        out["checkin"][day] = f"{day} events: check in by {when} {by_day}"

    for line in t.splitlines():
        if re.search(r"fast\s+to\s+slow", line, re.I):
            out["fast_to_slow"] += [int(x) for x in re.findall(r"#\s*(\d+)", line)]
    m = re.search(r"([^●.]*?)(provide|bring)\s+their\s+own\s+timers", t, re.I | re.S)
    out["own_timers"] = bool(m)
    out["own_timers_days"] = [d for d in DAYNAMES if m and re.search(d, m.group(1), re.I)]
    return out


def session_cat(s):
    if re.search(r"final", s["name"], re.I):
        return "finals"
    if re.search(r"10\s*&?\s*u(nder)?\b|10u", s["name"], re.I):
        return "10u"
    return "morning" if s["start"] < 12 * 60 else None


def match_warmup(s, day_label, entries):
    cat = session_cat(s)
    cands = [e for e in entries if day_label in e["days"]] or [e for e in entries if not e["days"]]
    for want in ([cat] if cat else []) + [None]:
        for e in cands:
            if e["cat"] == want:
                return e
    if cat is None:
        for e in cands:
            if e["cat"] == "morning" and s["start"] < 12 * 60:
                return e
    return None


def generate(meet_dir, team, start, end, meet_name):
    meet_dir = Path(meet_dir)
    src = meet_dir / "source"
    sessions = parse_timeline(src / "timeline.pdf")
    inv = read_invite(src / "invite.pdf") if (src / "invite.pdf").exists() else None
    warnings = []
    if not inv:
        warnings.append("no invite yet: warm-up times are approximate (1 hour before each session)")

    days, d = {}, start
    i = 1
    while d <= end:
        days[str(i)] = {"date": d.isoformat(), "label": DAYNAMES[d.weekday()], "short": DAYNAMES[d.weekday()][:3]}
        d += datetime.timedelta(days=1); i += 1

    sess_cfg = {}
    for s in sessions:
        label = days.get(str(s.get("day")), {}).get("label", "")
        e = match_warmup(s, label, inv["warmups"]) if inv else None
        c = {}
        if e:
            c["warmup"] = fmt(e["warmup"])
            if e.get("note"):
                c["warmup_note"] = e["note"]
            if e.get("warmup_end"):
                c["warmup_end"] = fmt(e["warmup_end"])
                if e.get("start") and s["start"] < e["warmup_end"]:
                    c["start_override"] = fmt(e["start"])  # timeline start overlaps warm-ups: trust the invite
        else:
            c["warmup"] = fmt(s["start"] - 60)
            c["warmup_note"] = "about"
            if inv:
                warnings.append(f"session {s['id']} ({s['name']}): no warm-up time found in the invite")
        if inv and inv["own_timers"] and (not inv["own_timers_days"] or label in inv["own_timers_days"]) and any(re.search(r"\b(1000|1650|1500|800)\b", r["name"]) for r in s["rows"]):
            c["note"] = "Distance session: bring your own timer and lap counter."
        sess_cfg[str(s["id"])] = c

    checkin = {}
    if inv:
        for k, v in days.items():
            if v["label"] in inv["checkin"]:
                checkin[k] = inv["checkin"][v["label"]]

    title = re.sub(r"^\d+(st|nd|rd|th)\s+Annual\s+", "", meet_name).strip() or "Swim Meet"
    if start.month == end.month:
        dates = f"{start.strftime('%b')} {start.day}–{end.day}, {end.year}" if start != end else f"{start.strftime('%b')} {start.day}, {start.year}"
    else:
        dates = f"{start.strftime('%b')} {start.day} – {end.strftime('%b')} {end.day}, {end.year}"
    cfg = {
        "_generated": "Written automatically from the invite and timeline. Don't edit; re-upload PDFs instead.",
        "slug": meet_dir.name, "title": title, "dates": dates, "start": start.isoformat(), "end": end.isoformat(),
        "course": detect_course(parse_psych(meet_dir / "source" / "psych.pdf")[1]),  # SCY/LCM/SCM or None
        "venue": (inv or {}).get("venue", ""), "address": (inv or {}).get("address", ""),
        "team": team["team"], "team_name": team["team_name"], "days": days, "sessions": sess_cfg,
        "checkin": checkin,
        "checkin_events_match": team.get("checkin_events_match"), "checkin_note": team.get("checkin_note"),
        "fast_to_slow_events": sorted(set((inv or {}).get("fast_to_slow", []))),
        "notes": team.get("notes", []),
        "has_invite": bool(inv),
    }
    (meet_dir / "config.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    return cfg, warnings
