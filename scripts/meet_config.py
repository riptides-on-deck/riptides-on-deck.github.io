"""Write a meet's config.json automatically from the invite + host timeline + team.json.

Nothing here is meant to be edited by hand. If the invite can't be read for something
(e.g. a warm-up time), the site falls back to a clearly-labeled approximation and the
build log prints a WARNING.
"""
import json, re, datetime
from pathlib import Path
from hytek import first_text, DAYNAMES, printed_date, pdf_written_date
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
    elif m := re.search(r"^Location\s*:\s*(.+)\n(\d+ .+)\n(.+?, [A-Z]{2} \d{5})", t, re.M):
        # "Location: Triangle Aquatic Center" / "275 Convention Drive" / "Cary, NC 27511" (2026-12-10 packet)
        out["venue"], out["address"] = m.group(1).strip(), f"{m.group(2).strip()}, {m.group(3).strip()}"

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
    # "Athletes entered in the Thursday Distance Session will need to provide their own timers and counters."
    # Keep the whole bullet: it may name days, event numbers (#1, #115) or distances (500, 1000 ...).
    out["own_timer_rules"] = []
    for m in re.finditer(r"[^●]*?(?:provide|bring|supply)\s+(?:their\s+|your\s+)?own\s+(?:lap\s+)?(?:timers?|counters?)[^●]*", t, re.I | re.S):
        txt = " ".join(m.group(0).split())
        out["own_timer_rules"].append({
            "text": txt,
            "days": [d for d in DAYNAMES if re.search(d, txt, re.I)],
            "events": [int(x) for x in re.findall(r"#\s*(\d+)", txt)],
            "distances": [int(x) for x in re.findall(r"\b(500|800|1000|1500|1650)\b", txt)],
        })
    out["own_timers"] = bool(out["own_timer_rules"])

    full = first_text(path, pages=40)
    # "There will be a 13-14 protected Bonus Heat (D) ..." (Capital Classic 2026): after the open finals heats,
    # one more heat for the fastest 13-14s not already in them
    out["protected_ages"] = [13, 14] if re.search(r"13\s*-\s*14\s+protected", full, re.I) else None
    # "Athletes placing 1st- 8th ... qualify for the Championship Heat (A)" -> A-final size, only when stated
    m = re.search(r"1st\s*-\s*(\d+)(?:st|nd|rd|th)\b.{0,150}?Championship Heat\s*\(A\)", full, re.I | re.S)
    out["a_final_size"] = int(m.group(1)) if m else None

    # "CHECK-IN PROCEDURE ... 1650 yd. Freestyle----------by 8:45 a.m. Sunday" -> the meet's own positive
    # check-in events (replaces team.json's guess). A line marked "only if scratching" is a scratch deadline.
    out["checkin_events"] = None
    if m := re.search(r"CHECK-?\s*IN PROCEDURE(.*?)(?=^[A-Z][A-Z &/-]{8,}$)", full, re.S | re.M):
        out["checkin_events"], out["checkin_by"] = [], []
        for line in m.group(1).splitlines():
            lm = re.match(r"(.+?)-{3,}\s*by\s+" + TIME + r"\s*(\w+day)", line.strip(), re.I)
            if not lm or re.search(r"only if scratching", line, re.I):
                continue
            for dist, stroke in re.findall(r"(\d{2,4})\s*(?:yd\.?|yard)?\s*(Free|Back|Breast|Fly|Butterfly|IM)", lm.group(1), re.I):
                out["checkin_events"].append((dist, stroke.lower()))
            out["checkin_by"].append(f"{' '.join(lm.group(1).split())}: check in by "
                                     f"{fmt(to_min(lm.group(2), lm.group(3), lm.group(4)))} {lm.group(5).title()}")
    return out


DISTANCE = 800  # fallback when the invite asks for own timers without naming events/distances (coach, 2026-11-30)


def own_timer_events(sessions, days_by_num, inv):
    """Event numbers whose swimmers must bring their own timer/lap counter -- only what the invite says.
    Per rule: named event numbers win; else named distances; else distance events (800+) -- each limited to
    the days the rule names. No rule in the invite -> nothing."""
    out = set()
    for rule in (inv or {}).get("own_timer_rules", []):
        for s in sessions:
            if rule["days"] and days_by_num.get(str(s.get("day")), {}).get("label") not in rule["days"]:
                continue
            for r in s["rows"]:
                dist = re.search(r"\b(\d{2,4})\s+(?:Yard|[LS]C\s+Meter|Meter)?\s*(?:Free|Freestyle|IM|Individual|Back|Breast|Fly|Butter)", r["name"], re.I)
                d = int(dist.group(1)) if dist else 0
                if rule["events"]:
                    hit = r["event"] in rule["events"]
                elif rule["distances"]:
                    hit = d in rule["distances"]
                else:
                    hit = d >= DISTANCE
                if hit:
                    out.add(r["event"])
    return sorted(out)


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
    # Which is newer? A session report printed AFTER the invite was written reflects later schedule
    # changes, so its start times win over the invite's (2026-12 Winter Champs: invite of Oct 9 said
    # Thursday starts 5:45; the Nov 30 session report and the host's warm-up sheet say 5:30).
    tl_date = printed_date(src / "timeline.pdf")
    inv_date = pdf_written_date(src / "invite.pdf") if inv else None
    timeline_newer = bool(tl_date and inv_date and tl_date > inv_date)
    if not inv:
        warnings.append("no invite yet: warm-up times are approximate (1 hour before each session)")

    days, d = {}, start
    i = 1
    while d <= end:
        days[str(i)] = {"date": d.isoformat(), "label": DAYNAMES[d.weekday()], "short": DAYNAMES[d.weekday()][:3]}
        d += datetime.timedelta(days=1); i += 1

    timer_events = own_timer_events(sessions, days, inv)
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
                    if timeline_newer:  # the host moved things after the invite: keep the timeline's start
                        print(f"session {s['id']}: invite says start {fmt(e['start'])}, but the timeline "
                              f"(printed {tl_date}) is newer than the invite ({inv_date}): using {fmt(s['start'])}")
                    else:  # timeline start overlaps the invite's warm-ups: trust the invite
                        c["start_override"] = fmt(e["start"])
        else:
            c["warmup"] = fmt(s["start"] - 60)
            c["warmup_note"] = "about"
            if inv:
                warnings.append(f"session {s['id']} ({s['name']}): no warm-up time found in the invite")
        if any(r["event"] in timer_events for r in s["rows"]):
            c["note"] = "Distance events: bring your own timer and lap counter."
        sess_cfg[str(s["id"])] = c

    checkin = {}
    if inv:
        for k, v in days.items():
            if v["label"] in inv["checkin"]:
                checkin[k] = inv["checkin"][v["label"]]
    checkin_match = team.get("checkin_events_match")
    if inv and inv.get("checkin_events") is not None:  # the packet lists its check-in events: use exactly those
        STROKE = {"free": "Free(style)?", "back": "Back(stroke)?", "breast": "Breast(stroke)?", "fly": "(Fly|Butterfly)",
                  "butterfly": "(Fly|Butterfly)", "im": "(IM|Individual Medley)"}
        alts = [rf"{d} ((Yard|[LS]C Meter) )?{STROKE[s]}" for d, s in inv["checkin_events"]]
        checkin_match = rf"\b({'|'.join(alts)})$" if alts else r"(?!)"
        checkin = {k: " · ".join(inv["checkin_by"]) for k in days} if inv["checkin_by"] else {}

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
        "checkin_events_match": checkin_match,
        "checkin_note": "From the meet packet. Coaches handle check-in; nothing for parents to do."
                        if inv and inv.get("checkin_events") is not None else team.get("checkin_note"),
        # meet-specific finals rules: keys exist only when THIS meet's packet states them (2026-12-10)
        **({"protected_ages": inv["protected_ages"]} if (inv or {}).get("protected_ages") else {}),
        **({"a_final_size": inv["a_final_size"]} if (inv or {}).get("a_final_size") else {}),
        "fast_to_slow_events": sorted(set((inv or {}).get("fast_to_slow", []))),
        "own_timer_events": timer_events,
        "notes": team.get("notes", []),
        "has_invite": bool(inv),
    }
    (meet_dir / "config.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False))
    return cfg, warnings
