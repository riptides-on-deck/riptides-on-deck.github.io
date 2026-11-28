"""Heat sheets: file an uploaded sheet under its meet, and rebuild that meet's heats.json.

Only the team's own swimmers and relays are kept. Heats and lanes in heats.json
come only from real heat sheets; nothing is estimated here.
"""
import json, re, shutil, datetime, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_heatsheet import parse
from build_meet import swimmer_key


def bucket_of(sheet, event):
    sess = sheet.get("session", "")
    if re.search(r"final", sess, re.I) and not re.search(r"prelim", sess, re.I):
        return "finals"
    return "finals" if any(h.get("final") for h in event["heats"]) else "heats"


def merge(sheets, team):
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
                    if h.get("of") and not h.get("final"):
                        spot["of"] = h["of"]
                    if h.get("final"):
                        spot["final"] = h["final"]
                        spot["group"] = h.get("group")
                    slot["entries"][key] = spot
            for a in e.get("alternates", []):
                for x in a["entries"]:
                    if x["team"].split("-")[0] == team and "name" in x:
                        slot["alternates"][swimmer_key(x["name"], x["age"], x["team"])] = x["rank"]
            out[b][str(e["event"])] = slot  # later sheets win
    return out


def file_sheet(pdf, meet_dir):
    """Parse one heat sheet PDF and store it (and its parsed JSON) under meet_dir/heat-sheets/."""
    store = Path(meet_dir) / "heat-sheets"
    store.mkdir(parents=True, exist_ok=True)
    data = parse(str(pdf))
    data["file"] = Path(pdf).name
    data["uploaded"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    data["label"] = data.get("session") or Path(pdf).stem
    dest = store / Path(pdf).name
    shutil.move(str(pdf), dest)
    dest.with_suffix(".json").write_text(json.dumps(data, indent=1))
    n = sum(len(h["entries"]) for e in data["events"] for h in e["heats"])
    msg = f"heat sheet {dest.name}: {data['label']} — {len(data['events'])} events, {n} entries"
    if data["_unparsed"]:
        msg += f"\nWARNING {dest.name}: {len(data['_unparsed'])} lines not understood, e.g. {data['_unparsed'][:3]}"
    return msg


def rebuild(meet_dir, team):
    store = Path(meet_dir) / "heat-sheets"
    sheets = [json.loads(p.read_text()) for p in store.glob("*.json")] if store.exists() else []
    out = Path(meet_dir) / "heats.json"
    if not sheets:
        if out.exists():
            out.unlink()
        return 0
    sheets.sort(key=lambda s: (s.get("uploaded", ""), s.get("file", "")))
    merged = merge(sheets, team)
    merged["updated"] = max(s["uploaded"] for s in sheets)
    merged["sheets"] = [{"file": s["file"], "label": s["label"], "uploaded": s["uploaded"]} for s in sheets]
    out.write_text(json.dumps(merged, indent=1))
    return len(sheets)
