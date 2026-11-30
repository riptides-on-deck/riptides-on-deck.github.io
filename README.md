# VABR Riptides · Pool Deck

Team meet planner for VABR Riptides swimmers and parents: each swimmer's events, warm-ups,
estimated swim times, finals cutoffs, and (once the host posts them) real heats and lanes.
Plain HTML/JS + a few Python scripts, hosted free on GitHub Pages. No sign-in.

**You never edit code or JSON.** Everything goes through one upload folder: `incoming/`.

## Using it

### Any meet PDF → `incoming/`

On your phone, open **github.com in the browser** (the GitHub app can't upload files):
repo → `incoming` folder → **Add file → Upload files** → pick the PDF(s) → **Commit changes**.

About a minute later the site is updated. Pages that are already open refresh their data within 2 minutes.

| You upload | What happens |
| --- | --- |
| Meet invite | Warm-ups, check-in deadlines, venue and fast-to-slow events are read from it |
| Timeline (HY-TEK "Session Report") | Session and event start times |
| Psych sheet | Every VABR swimmer's events, seeds and relays; finals cutoffs |
| Heat sheet (prelims, timed finals or finals) | Real heats and lanes; made finals / A–B final / alternate / didn't make it |
| A newer version of any of the above | Replaces the old one |

Each PDF is filed under its meet automatically by the meet's dates, so you can upload them in any
order and several at once. A meet appears on the site once it has a **timeline and psych sheet**.
Without the invite, warm-up times show as approximate until you upload it.

The site shows the current or next upcoming meet automatically and lists past meets at the bottom.

### Checking it worked

Repo → **Actions** tab. Green check = done. Open the run to see what it did
("psych added for meet 2026-12-03…"). Lines starting with **WARNING** mean something needs a look,
e.g. a PDF it didn't recognize (moved to `incoming/unrecognized/`) or a warm-up time it couldn't
find in the invite.

## Team settings

`team.json` holds the few things that are the same for every meet: team code and name, which events
use positive check-in (400 IM, 500 free and longer), and the standard notes at the bottom of the page.
Set once; ask Claude if any of it ever needs changing.

## One-time setup

1. Create a **public** GitHub repo (e.g. `vabr-on-deck`) and upload everything in this folder,
   including the `.github` folder.
2. Repo **Settings → Pages → Source: GitHub Actions**.
3. **Actions → VABR Riptides Pool Deck — update heat sheets and publish → Run workflow** (or upload anything).
   The site appears at `https://<username>.github.io/<repo>/`. This one is served at
   **https://riptides.pooldeck.team** (Settings → Pages → Custom domain).

Search engines are asked not to list the site (noindex), so it's reached by its link.

## How it works

```
incoming/              upload PDFs here
meets/<start-date>/    one folder per meet, created automatically
   source/             invite.pdf, timeline.pdf, psych.pdf
   heat-sheets/        every heat sheet uploaded + what was read from it
   config.json         written from the invite + timeline + team.json
   meet.json           written from the timeline + psych sheet
   heats.json          written from the heat sheets
meets/index.json       list of meets
scripts/process.py     the one script GitHub runs on every upload
```

- **Heats and lanes** come only from real heat sheets. Nothing is guessed.
- **Times of day** are estimates: an event's start time from the host timeline; once a heat sheet is in,
  your heat's time = event start + (heat − 1) × the event's average heat length.
- **Finals cutoff** = seed time of the last qualifier on the psych sheet (taken from the size of the
  finals session; 11-12 events by single age).

Run it on your own computer: `pip install pdfplumber`, `python scripts/process.py`,
`python -m http.server`, then open http://localhost:8000.
