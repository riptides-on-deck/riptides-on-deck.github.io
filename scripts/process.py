#!/usr/bin/env python3
"""The one script the site runs. Drop ANY meet PDF in incoming/ and run this (GitHub does it for you).

For each PDF in incoming/ it works out what it is and which meet it belongs to (by the meet's dates):
  invite / timeline (Session Report) / psych sheet  -> meets/<start-date>/source/
  heat sheet (prelims, timed finals or finals)       -> meets/<start-date>/heat-sheets/
  results (host's full-meet results)                 -> meets/<start-date>/source/results.pdf -> results.json
  anything else                                      -> incoming/unrecognized/  (with a WARNING)
Then, for every meet that has a timeline and psych sheet, it rewrites config.json (from the invite),
meet.json (from the timeline + psych sheet), heats.json (from the heat sheets), results.json (from the
results), and the meet list.

Usage: python scripts/process.py [--root .]
"""
import argparse, json, re, shutil, sys, datetime, traceback
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from hytek import classify
import meet_config, build_meet, update_heats, parse_results, hytek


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
        if kind in ("unknown", "warmups") or (kind != "invite" and not start):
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
        if kind == "results":
            # the host's results (2026-12-06); since 2026-12-10 every results PDF is KEPT in meets/<slug>/results/
            # and parse_results merges them by print stamp (a session's results never wipe an earlier session's)
            if not (meet_dir / "source" / "psych.pdf").exists():
                (incoming / "unrecognized").mkdir(exist_ok=True)
                shutil.move(str(p), incoming / "unrecognized" / p.name)
                log.append(f"WARNING {p.name}: results for a meet that isn't on the site ({start}); moved to incoming/unrecognized/")
                continue
            rdir = meet_dir / "results"
            rdir.mkdir(exist_ok=True)
            body = p.read_bytes()
            known = [meet_dir / "source" / "results.pdf", *rdir.glob("*.pdf")]
            if any(k.exists() and k.read_bytes() == body for k in known):
                p.unlink()
                log.append(f"results {p.name}: already on the site for {meet_dir.name}; ignored")
                continue
            stem = re.sub(r"[^a-z0-9]+", "-", p.stem.lower()).strip("-") or "results"
            dest, n = rdir / f"{stem}.pdf", 2
            while dest.exists():
                dest, n = rdir / f"{stem}-{n}.pdf", n + 1
            shutil.move(str(p), dest)
            log.append(f"results added for meet {meet_dir.name} ({p.name} -> results/{dest.name})")
            continue
        if kind == "heatsheet":
            try:
                log.append(update_heats.file_sheet(p, meet_dir))
            except Exception as e:  # one bad sheet must never block every later upload (C2, 2026-11-30)
                quarantine(p, incoming, meet_dir / "heat-sheets")
                log.append(f"ERROR {p.name}: heat sheet could not be read ({type(e).__name__}: {e}); "
                           f"moved to incoming/unrecognized/, nothing else affected")
        else:
            dest = meet_dir / "source" / f"{kind}.pdf"
            replaced = dest.exists()
            shutil.move(str(p), dest)
            log.append(f"{kind} {'replaced' if replaced else 'added'} for meet {meet_dir.name} ({p.name})")

    old_index = {}
    try:
        old_index = {m["slug"]: m for m in json.loads((meets / "index.json").read_text())["meets"]}
    except Exception:
        pass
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
        try:
            _, start, end, name = classify(src / "psych.pdf")
            cfg, warnings = meet_config.generate(meet_dir, team, start, end, name)
            log += [f"WARNING meet {meet_dir.name}: {w}" for w in warnings]
            out = build_meet.build(meet_dir)
            if not out["meet"]["course"]:
                log.append(f"WARNING meet {meet_dir.name}: couldn't tell yards from meters on the psych sheet; "
                           "course left blank and no cut tags shown")
            n_sheets = update_heats.rebuild(meet_dir, team["team"], log)
            res = parse_results.build(meet_dir, team["team"])
            if res:
                log += res.split("\n")
        except Exception as e:
            # keep serving this meet's last good files; other meets still rebuild (C2)
            log.append(f"ERROR meet {meet_dir.name}: rebuild failed ({type(e).__name__}: {e}); "
                       f"the site keeps this meet's previous data\n{traceback.format_exc(limit=3)}")
            index.append(old_index.get(meet_dir.name, {**entry, "ready": False}))
            continue
        log.append(f"meet {meet_dir.name} ({cfg['title']}): {len(out['swimmers'])} {team['team']} swimmers, "
                   f"{sum(len(s['entries']) for s in out['swimmers'])} swims, {len(out['relays'])} relays, "
                   f"{n_sheets} heat sheets{'' if have['invite'] else ' — no invite yet'}")
        entry.update({"ready": True, "title": cfg["title"], "dates": cfg["dates"], "start": cfg["start"],
                      "end": cfg["end"], "venue": cfg["venue"]})
        index.append(entry)

    (meets / "index.json").write_text(json.dumps({"site_name": team.get("site_name"), "meets": index}, indent=1))
    print("\n".join(log) or "nothing to do")
    # exit 0 even after an ERROR so the rest of the site still publishes; ERROR lines are what alerting looks for


def quarantine(pdf, incoming, parsed_dir):
    """Move an unreadable PDF to incoming/unrecognized/ and drop any half-written parse of it."""
    dest = incoming / "unrecognized"
    dest.mkdir(exist_ok=True)
    for stray in (parsed_dir / pdf.name, (parsed_dir / pdf.name).with_suffix(".json")):
        if stray.exists():
            if stray.suffix.lower() == ".pdf":
                shutil.move(str(stray), dest / pdf.name)
            else:
                stray.unlink()
    if pdf.exists():
        shutil.move(str(pdf), dest / pdf.name)


if __name__ == "__main__":
    main()
