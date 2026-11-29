#!/usr/bin/env python3
"""The one script the site runs. Drop ANY meet PDF in incoming/ and run this (GitHub does it for you).

For each PDF in incoming/ it works out what it is and which meet it belongs to (by the meet's dates):
  invite / timeline (Session Report) / psych sheet  -> meets/<start-date>/source/
  heat sheet (prelims, timed finals or finals)       -> meets/<start-date>/heat-sheets/
  anything else                                      -> incoming/unrecognized/  (with a WARNING)
Then, for every meet that has a timeline and psych sheet, it rewrites config.json (from the invite),
meet.json (from the timeline + psych sheet) and heats.json (from the heat sheets), and the meet list.

Usage: python scripts/process.py [--root .]
"""
import argparse, json, re, shutil, sys, datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from hytek import classify
import meet_config, build_meet, update_heats


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    a = ap.parse_args()
    root = Path(a.root).resolve()
    team = json.loads((root / "team.json").read_text())
    meets = root / "meets"
    meets.mkdir(exist_ok=True)
    incoming = root / "incoming"
    incoming.mkdir(exist_ok=True)
    log = []

    pdfs = sorted(p for p in incoming.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    # meet-defining files first, so an invite uploaded alongside them lands in the right meet
    order = {"psych": 0, "timeline": 1, "invite": 2, "heatsheet": 3}
    found = []
    for p in pdfs:
        try:
            found.append((p, *classify(p)))
        except Exception as e:  # unreadable PDF
            found.append((p, "unknown", None, None, f"error: {e}"))
    found.sort(key=lambda x: order.get(x[1], 9))

    for p, kind, start, end, name in found:
        if kind in ("unknown", "results") or (kind != "invite" and not start):
            dest = incoming / "unrecognized"
            dest.mkdir(exist_ok=True)
            shutil.move(str(p), dest / p.name)
            log.append(f"WARNING {p.name}: not a meet PDF I can use ({kind}); moved to incoming/unrecognized/")
            continue
        if kind == "invite" and not start:
            latest = sorted(d for d in meets.iterdir() if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name))
            if not latest:
                log.append(f"WARNING {p.name}: couldn't read the invite's dates and there's no meet yet; left in incoming/")
                continue
            start = datetime.date.fromisoformat(latest[-1].name[:10])
            log.append(f"WARNING {p.name}: couldn't read the invite's dates; filed with the latest meet ({latest[-1].name})")
        meet_dir = meets / start.isoformat()
        (meet_dir / "source").mkdir(parents=True, exist_ok=True)
        if kind == "heatsheet":
            log.append(update_heats.file_sheet(p, meet_dir))
        else:
            dest = meet_dir / "source" / f"{kind}.pdf"
            replaced = dest.exists()
            shutil.move(str(p), dest)
            log.append(f"{kind} {'replaced' if replaced else 'added'} for meet {meet_dir.name} ({p.name})")

    index = []
    for meet_dir in sorted(d for d in meets.iterdir() if d.is_dir() and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name)):
        src = meet_dir / "source"
        have = {k: (src / f"{k}.pdf").exists() for k in ("invite", "timeline", "psych")}
        entry = {"slug": meet_dir.name}
        if not (have["timeline"] and have["psych"]):
            entry["ready"] = False
            entry["waiting_for"] = [k for k in ("timeline", "psych") if not have[k]]
            log.append(f"meet {meet_dir.name}: waiting for {', '.join(entry['waiting_for'])}")
            index.append(entry)
            continue
        _, start, end, name = classify(src / "psych.pdf")
        cfg, warnings = meet_config.generate(meet_dir, team, start, end, name)
        log += [f"WARNING meet {meet_dir.name}: {w}" for w in warnings]
        out = build_meet.build(meet_dir)
        if not out["meet"]["course"]:
            log.append(f"WARNING meet {meet_dir.name}: couldn't tell yards from meters on the psych sheet; "
                       "course left blank and no cut tags shown")
        n_sheets = update_heats.rebuild(meet_dir, team["team"])
        log.append(f"meet {meet_dir.name} ({cfg['title']}): {len(out['swimmers'])} {team['team']} swimmers, "
                   f"{sum(len(s['entries']) for s in out['swimmers'])} swims, {len(out['relays'])} relays, "
                   f"{n_sheets} heat sheets{'' if have['invite'] else ' — no invite yet'}")
        entry.update({"ready": True, "title": cfg["title"], "dates": cfg["dates"], "start": cfg["start"],
                      "end": cfg["end"], "venue": cfg["venue"]})
        index.append(entry)

    (meets / "index.json").write_text(json.dumps({"site_name": team.get("site_name"), "meets": index}, indent=1))
    print("\n".join(log) or "nothing to do")


if __name__ == "__main__":
    main()
