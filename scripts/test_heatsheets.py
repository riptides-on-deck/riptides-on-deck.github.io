#!/usr/bin/env python3
"""Check the heat-sheet reader against test sheets whose team lines are KNOWN.

  python scripts/test_heatsheets.py      -> "OK" or the differences (exit 1)

The test PDFs in scripts/tests/ copy real layouts (2026-12-03, Christiansburg): the 12&U Thursday sheet
(3 columns, "#N" headings, an event continued on page 2 without its round word, a heat "Swimming with
Finals"), the 1650 sheet (combined "Event 1 / 2 Girls / Boys" heats), and a classic "Event N" prelims +
finals sheet (A-final, alternates, relay). Each is printed with and without the column rules. The
expected lines for u12/d1650 are the ones the coach confirmed on deck. Run this after ANY reader change.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_heatsheet import parse

THU = ["Ev3 Haddon, Ryhana R H1/3 L2 @05:30 PM", "Ev6 Haddon, Oliver T H3/3 L9 @06:09 PM",
       "Ev7 Haddon, Ryhana R H1/3 L5 @06:13 PM", "Ev10 Haddon, Oliver T H1/2 L6 @07:11 PM"]
EXPECT = {
    "u12": THU,
    "d1650": ["Ev2 Cooper, Nolan R H4/4 L2 @06:35 PM"],
    "classic-prelims": ["Ev12 Allen, Parker H3/5 L4 @08:12 AM", "Ev16 Carpentier, Augustus H1/4 L2 @08:40 AM",
                        "Ev16 Allen, Parker H2/4 L4 @08:44 AM", "Ev49 relay A H1/2 L3 @10:30 AM"],
    "classic-finals": ["Ev16 Allen, Parker H1 A-final L5 @05:40 PM", "Ev16 Carpentier, Augustus alternate #1"],
}

# Real host finals sheets (2026-12-04, Christiansburg): 3 columns drawn in pieces, "14VABR-VA" with no space,
# "Heat 1 B - Final" with no group, single-age "Heat 1 11 Year Olds Finals", relay legs two to a line.
REAL = {'meets/2026-12-03/heat-sheets/post_prelims_11_and_over_boys_finals_friday-85b103f5.pdf': ['Ev12 Kidd, Thatcher B H1 B-final L2 @06:00 PM', 'Ev12 Allen, Parker G H1 B-final L3 @06:00 PM', 'Ev12 Queen, Oliver J H2 A-final L1 @06:02 PM', 'Ev16 Allen, Parker G H1 B-final L8 @06:18 PM', 'Ev18 Sawyer, Tucker L H3 A-final L1 @06:28 PM', 'Ev24 Queen, Oliver J H2 A-final L6 @06:53 PM', 'Ev54 relay A H3/4 L6 @07:53 PM'],
    'meets/2026-12-03/heat-sheets/post_prelims_11_and_over_girls_finals_friday-74b5e412.pdf': ['Ev11 Queen, Mallory A H2 A-final L7 @06:02 PM', 'Ev23 Queen, Mallory A H2 A-final L4 @06:55 PM', 'Ev25 Miller, Riley M H3 A-final L1 @07:01 PM', 'Ev29 Miller, Riley M H2 A-final L9 @07:28 PM', 'Ev35 Honaker, Shae E H1/None L5 @06:11 PM', 'Ev35 Schnetzler, Blake B alternate #2', 'Ev39 Honaker, Shae E H1/None L4 @06:31 PM', 'Ev43 Honaker, Shae E H1/None L4 @07:03 PM', 'Ev53 relay A H3/5 L6 @07:57 PM']}


def team_lines(path, team="VABR"):
    d, out = parse(str(path)), []
    for e in d["events"]:
        for h in e["heats"]:
            for x in h["entries"]:
                if x["team"].split("-")[0] == team:
                    who = x.get("name") or f"relay {x['relay']}"
                    where = f"H{h['heat']} {h['final']}-final" if h.get("final") else f"H{h['heat']}/{h['of']}"
                    out.append(f"Ev{e['event']} {who} {where} L{x['lane']} @{h.get('start')}")
        for a in e["alternates"]:
            out += [f"Ev{e['event']} {x['name']} alternate #{x['rank']}" for x in a["entries"]
                    if x["team"].split("-")[0] == team]
    return out


bad = 0
for name, want in EXPECT.items():
    for variant in ("", "-norules"):
        got = team_lines(Path(__file__).parent / "tests" / f"{name}{variant}.pdf")
        if got != want:
            bad += 1
            print(f"FAIL {name}{variant}.pdf\n  want {want}\n  got  {got}")
root = Path(__file__).resolve().parent.parent
for path, want in REAL.items():
    got = team_lines(root / path)
    if got != want:
        bad += 1
        print(f"FAIL {path}\n  want {want}\n  got  {got}")
print("OK" if not bad else f"{bad} test sheet(s) FAILED")
sys.exit(1 if bad else 0)
