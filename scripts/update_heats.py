"""Heat sheets: file an uploaded sheet under its meet, and rebuild that meet's heats.json.

Only the team's own swimmers and relays are kept. Heats and lanes in heats.json
come only from real heat sheets; nothing is estimated here.
"""
import json, re, shutil, datetime, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_heatsheet import parse
from build_meet import swimmer_key
from hytek import printed_at

# Finals sheets print each finalist's PRELIM time (the time that seeds the final). heats.json carries it from
# this meet on (2026-12-11, coach); earlier meets are finished and must rebuild byte-identical, so they don't.
PRELIM_TIMES_FROM = "2026-12-10"


def bucket_of(sheet, event):
    sess = sheet.get("session", "")
    if re.search(r"final", sess, re.I) and not re.search(r"prelim", sess, re.I):
        return "finals"
    return "finals" if any(h.get("final") for h in event["heats"]) else "heats"


def merge(sheets, team, prelim=False):
    out = {"heats": {}, "finals": {}}
    for sh in sheets:
        for e in sh["events"]:
            b = bucket_of(sh, e)
            seeded = [h for h in e["heats"] if not h.get("unseeded")]
            if not seeded:
                continue  # deck-seeded ranked list: no heats yet
            slot = {"of": max((h.get("of") or 0) for h in seeded) or None, "entries": {}, "alternates": {},
                    "sheet": sh["label"]}
            for h in seeded:
                for x in h["entries"]:
                    if x["team"].split("-")[0] != team:
                        continue
                    key = f"{team}|{x['relay']}" if "relay" in x else swimmer_key(x["name"], x["age"], x["team"])
                    spot = {"heat": h["heat"], "lane": x["lane"]}
                    if h.get("start"):
                        spot["start"] = h["start"]  # host's printed "Starts at" time
                    if h.get("of") and not h.get("final"):
                        spot["of"] = h["of"]
                    if prelim and x.get("prelim"):
                        spot["prelim"] = x["prelim"]
                    if h.get("final"):
                        spot["final"] = h["final"]
                        spot["group"] = h.get("group")
                    elif "final" in h and h.get("group"):  # single-age final ("11 Year Olds"): no A/B letter
                        spot["group"] = h["group"]
                    slot["entries"][key] = spot
            for a in e.get("alternates", []):
                for x in a["entries"]:
                    if x["team"].split("-")[0] == team and "name" in x:
                        slot["alternates"][swimmer_key(x["name"], x["age"], x["team"])] = x["rank"]
                        if prelim and x.get("prelim"):
                            slot.setdefault("alternate_prelims", {})[swimmer_key(x["name"], x["age"], x["team"])] = x["prelim"]
            if sh.get("source") == "photo":
                # a photo shows only part of an event (photo_heats.py): it ADDS swimmers, and a second
                # photo of the same event combines with the first instead of replacing it
                slot["partial"] = True
                prev = out[b].get(str(e["event"]))
                if prev and prev.get("partial"):
                    prev["entries"].update(slot["entries"]); prev["alternates"].update(slot["alternates"])
                    if slot.get("alternate_prelims"):
                        prev.setdefault("alternate_prelims", {}).update(slot["alternate_prelims"])
                    prev["of"] = prev["of"] or slot["of"]
                    continue
            else:
                # A later PDF wins only for the heats it PRINTS: one heat can appear on two session sheets
                # ("Heat 2 of 2 Finals - Swimming with Finals" on the 12&U sheet AND on the 1650 sheet,
                # 2026-12-03), and the sheet showing just that heat must not erase the event's other heats.
                prev = out[b].get(str(e["event"]))
                covers = {h["heat"] for h in seeded}
                if prev:
                    kept = {k: v for k, v in prev["entries"].items()
                            if v.get("heat") not in covers and k not in slot["entries"]}
                    slot["entries"] = {**kept, **slot["entries"]}
                    if kept and prev.get("partial"):
                        slot["partial"] = True
            out[b][str(e["event"])] = slot  # later sheets win
    return out


def file_sheet(pdf, meet_dir):
    """Parse one heat sheet PDF and store it (and its parsed JSON) under meet_dir/heat-sheets/."""
    store = Path(meet_dir) / "heat-sheets"
    store.mkdir(parents=True, exist_ok=True)
    data = parse(str(pdf))
    data["printed"] = printed_at(str(pdf))  # host's print time: the ordering key (QA M2)
    data["uploaded"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    data["label"] = data.get("session") or Path(pdf).stem
    dest = store / Path(pdf).name
    if dest.exists() and dest.read_bytes() != Path(pdf).read_bytes():
        # hosts reuse names ("Meet Program.pdf") for different sessions: never let Saturday's sheet
        # replace Friday's just because the filename matches (QA, 2026-11-30)
        n = 2
        while (store / f"{Path(pdf).stem}-{n}{Path(pdf).suffix}").exists():
            n += 1
        dest = store / f"{Path(pdf).stem}-{n}{Path(pdf).suffix}"
    shutil.move(str(pdf), dest)
    data["file"] = dest.name
    dest.with_suffix(".json").write_text(json.dumps(data, indent=1))
    n = sum(len(h["entries"]) for e in data["events"] for h in e["heats"])
    msg = f"heat sheet {dest.name}: {data['label']} — {len(data['events'])} events, {n} entries"
    if data["_unparsed"]:
        msg += f"\nWARNING {dest.name}: {len(data['_unparsed'])} lines not understood, e.g. {data['_unparsed'][:3]}"
    return msg


def check_entries(merged, meet_dir):
    """Safety net (2026-12-03): every team swimmer/relay on a heat sheet must be ENTERED in that event on the
    psych sheet (meet.json). Anything else means the sheet was misread — dropped, never shown, and reported
    as ERROR (which pushes an alert to the maintainer). Returns the ERROR lines."""
    mj = Path(meet_dir) / "meet.json"
    if not mj.exists():
        return []
    meet = json.loads(mj.read_text())
    entered = {(s["id"], x["event"]) for s in meet["swimmers"] for x in s["entries"]}
    relays = {(r["event"], r["relay"]) for r in meet["relays"]}
    errors = []
    by_event = {}
    for sid, ev in entered:
        by_event.setdefault(ev, []).append(sid)

    def unclipped(key, ev):
        """A first name cut off by the host's column ("VABR|huffman|remingto|13") -> the ONE psych entrant in
        that event with the same team, last name and age whose first name starts with it; else None."""
        p = key.split("|")
        if len(p) != 4 or len(p[2]) < 4:
            return None
        hits = [s for s in by_event.get(ev, []) if (q := s.split("|")) and len(q) == 4 and q[0] == p[0]
                and q[1] == p[1] and q[3] == p[3] and q[2].startswith(p[2]) and q[2] != p[2]]
        return hits[0] if len(hits) == 1 else None

    for b in ("heats", "finals"):
        for ev, slot in merged[b].items():
            for key in list(slot["entries"]):
                if (key.count("|") == 3 and (key, int(ev)) not in entered and (full := unclipped(key, int(ev)))
                        and full not in slot["entries"]):
                    slot["entries"][full] = slot["entries"].pop(key)
                    continue
                letter = key.split("|")[1] if key.count("|") == 1 else None
                ok = (int(ev), letter) in relays if letter else (key, int(ev)) in entered
                if not ok:
                    errors.append(f"ERROR heat sheet {slot['sheet']}: event {ev} lists {key} "
                                  f"(heat {slot['entries'][key].get('heat')}, lane {slot['entries'][key].get('lane')}), "
                                  "who isn't entered in that event on the psych sheet — left OFF the site; check the sheet")
                    del slot["entries"][key]
            for key in list(slot["alternates"]):
                if (key, int(ev)) not in entered:
                    errors.append(f"ERROR heat sheet {slot['sheet']}: event {ev} lists alternate {key}, "
                                  "who isn't entered in that event on the psych sheet — left OFF the site")
                    del slot["alternates"][key]
    return errors


def rebuild(meet_dir, team, log=None):
    store = Path(meet_dir) / "heat-sheets"
    sheets = [json.loads(p.read_text()) for p in store.glob("*.json")] if store.exists() else []
    out = Path(meet_dir) / "heats.json"
    if not sheets:
        if out.exists():
            out.unlink()
        return 0
    # Later sheets win per event. Order by the HOST'S print time, so a resent older sheet never overwrites
    # a newer one; sheets without a stamp fall back to upload time (QA M2, 2026-11-30).
    # Deck PHOTOS (photo_heats.py) sort before every PDF, so a host PDF for the same event always wins.
    sheets.sort(key=lambda s: (s.get("source") != "photo", s.get("printed") or s.get("uploaded", "")[:16],
                               s.get("uploaded", ""), s.get("file", "")))
    merged = merge(sheets, team, prelim=Path(meet_dir).name >= PRELIM_TIMES_FROM)
    errors = check_entries(merged, meet_dir)
    if log is not None:
        log += errors
    else:
        print("\n".join(errors), file=sys.stderr) if errors else None
    merged["updated"] = max(s["uploaded"] for s in sheets)
    merged["sheets"] = [{"file": s["file"], "label": s["label"], "uploaded": s["uploaded"], "printed": s.get("printed")}
                        for s in sheets]
    out.write_text(json.dumps(merged, indent=1))
    return len(sheets)
