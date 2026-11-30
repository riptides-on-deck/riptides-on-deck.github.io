# VABR Riptides · Pool Deck — maintainer notes

Static meet planner for VABR Riptides parents. Turns host HY-TEK Meet Manager PDFs (invite,
timeline/Session Report, psych sheet, heat sheets) into per-swimmer and team-wide plans.
Live at https://riptides.pooldeck.team (GitHub Pages custom domain; riptides-on-deck.github.io redirects there, public, no sign-in, `noindex` +
`robots.txt Disallow: /`). The coach owns it; Claude maintains it.

## Hard rules — never break
- **NEVER guess or estimate heats or lanes.** They come only from a real heat sheet
  (`update_heats.py` → `heats.json`). No PDF, no heat/lane on the page.
- **Every time of day is labeled an estimate ("est.").** Event start = host timeline.
  With a heat sheet in: heat time = event start + (heat − 1) × the event's average heat length
  (event duration from the timeline ÷ number of heats). See `heatTime()` in `app.js`.
- **Finals cutoff = seed of the last qualifier on the psych sheet.** Finals size comes from the
  timeline's Finals row entry count; 11-12 events are scored by single age (count ÷ 2 per age).
  A-final cutoff only when finals size ≥ 18 (`build_meet.py` `cutoff()` / `finals_rule()`).
- **The coach never hand-edits JSON.** Per-meet settings are generated from PDFs. Standing team
  preferences live in `team.json`, which Claude edits on request.
- **Plain HTML/JS/CSS + Python only. No build tools, frameworks or bundlers.** The coach wants to
  read and own all of it.
- Swimmer names/ages being public is fine (meet sheets are already public).

## Layout
- `index.html`, `app.js`, `app.css`, icons (`logo*.png`, `favicon.png`, `apple-touch-icon.png`), `robots.txt`.
- `team.json` — team code `VABR`, team/site name, `checkin_events_match` (regex: 400 IM,
  500/1000/1650 free = positive check-in), `checkin_note`, footer `notes`.
- `incoming/` — the ONLY place new PDFs go. Not tracked when empty (git has no empty dirs);
  `process.py` creates it.
- `meets/<meet-start-date>/` — `source/{invite,timeline,psych}.pdf`, `heat-sheets/*.pdf` + parsed
  `*.json`, generated `config.json`, `meet.json`, `heats.json`. `meets/index.json` = meet list.
- `scripts/process.py` — the one entry point. `hytek.py` (classify PDF by first-page CONTENT, not
  filename; meet dates from the header line, HY-TEK print stamp stripped), `meet_config.py`
  (invite + timeline + team.json → config.json: warm-ups, check-in deadlines, venue, fast-to-slow),
  `build_meet.py` (timeline + psych → meet.json), `parse_heatsheet.py` + `update_heats.py`
  (heat sheets → heats.json; only VABR entries kept; later uploads win per event).
- A meet shows on the site once it has a timeline AND psych sheet. No invite → warm-ups shown as
  "about 1 hour before" and a WARNING in the log.
- `app.js` picks the current/next meet by date, lists past meets at the bottom, and re-polls
  `heats.json` every 2 minutes.
- **Not every meet is prelims/finals.** Many are timed finals only. Anything finals-specific
  (the Team "Finals watch" tab, cutoffs, "if he qualifies") must appear only when the meet has
  `prelim_final` events. The coach calls morning sessions **"Prelims"**: a non-finals session
  containing Prelims rows is titled "<Day> Morning/Afternoon Prelims" (before noon / before 4 PM),
  finals sessions "<Day> Finals", and anything else "<Day> Morning/Afternoon/Evening Session".
- **Course comes from the psych sheet's event names** ("Yard" → SCY, "LC Meter" → LCM, "SC Meter" →
  SCM; `detect_course()`), stored in config.json and meet.json, never assumed. Bare "Meter", or mixed
  → course blank, no cut tags, WARNING.
- **Time standards:** `standards/index.json` + `<id>.csv` (`event,sex,age,course,time`), official PDFs
  in `standards/source/`. Cut tags compare a seed only with rows of the meet's course; never convert
  between courses. LCM/SCM event names use 400/800/1500 Free. Blank cells on a sheet = no row.
  USRY is SCY only.
- Swimmer identity key: `TEAM|last|first|age` (`swimmer_key()`); used to join psych, relays and heats.

## Pipeline (`.github/workflows/main.yml`)
On every push to main (and manual dispatch): Python 3.12, `pip install pdfplumber`,
`python scripts/process.py`, commit `meets` + `incoming` as **on-deck-bot**, push, deploy Pages.
**The remote moves after every upload — always `git pull --rebase` before pushing.**
Unrecognized PDFs → `incoming/unrecognized/` with a `WARNING` line in the Actions log.

## This machine (Krang — WSL2 Ubuntu, not Windows)
The coach's original instructions say `py` / `winget`; here use:
- **Python:** `~/.venvs/riptides/bin/python` (venv with pdfplumber; system python3 has no pip).
  Venv lives outside the repo on purpose.
- **Repo:** `~/riptides-on-deck` (not inside `~/homelab`, not in OneDrive).
- **Git identity is repo-local:** `riptides-on-deck <riptides-on-deck@users.noreply.github.com>`.
- **Push auth = the coach's personal account `drcooper345`, added as a collaborator on this repo**
  (the coach's choice, 2026-11-28, for simplicity over a token). It uses the global `gh` login,
  with nothing repo-specific. Commits are still authored as riptides-on-deck; GitHub records drcooper345
  as the pusher. A 403 on push means the collaborator access was removed. The gh token got the
  `workflow` scope 2026-11-30 (needed to push `.github/workflows/`); if such a push is rejected again,
  `gh auth refresh -h github.com -s workflow` run in the background prints a device code for the coach.
- Check runs with `gh run list -R riptides-on-deck/riptides-on-deck.github.io` /
  `gh run view <id> --log -R ...`.
- **Local preview:** `~/.venvs/riptides/bin/python -m http.server 8000` in the repo. Krang is
  headless and WSL inbound ports are firewalled, so the coach views it from Grog via an SSH tunnel:
  `ssh -L 8000:localhost:8000 krang`, then http://localhost:8000. Do NOT add Windows firewall rules
  for this.

## Custom domain (set up 2026-11-30)
- `pooldeck.team` registered at **Porkbun** (renews 2027-11-30), DNS on
  Porkbun. Records: CNAME `riptides` → `riptides-on-deck.github.io`; TXT
  `_github-pages-challenge-riptides-on-deck` (GitHub domain verification). Porkbun's default parking
  records (ALIAS `@` and wildcard `*` → pixie.porkbun.com) were deleted — the wildcard would catch
  any new subdomain.
- Pages is workflow-built, so **the custom domain lives in repo Settings → Pages, not a CNAME
  file.** Only the `riptides-on-deck` account can change it: the `PUT /pages` API returns 404 for the
  drcooper345 collaborator.
- **Never type the bare `pooldeck.team` in the repo's Custom domain box** — it made github.io
  redirect to a parked page and took the site down (2026-11-30). The domain is verified at the
  account level (github.com/settings/pages, "Verified domains"), which is a different page.
- Other teams could later get `<team>.pooldeck.team` via their own CNAME.

## Team warm-ups (`meets/<slug>/team-warmups.json`, added 2026-11-30)
The invite only gives pool-open times. The Riptides' own slot comes later, from a host email
("Warmups for Riptides start at 5:45 in lanes 3, 4, 5, on deck by 5:30") or the coach's own call.
- Claude writes this file on request; the pipeline never generates or touches it, so it survives
  every heat-sheet run. Shape (keys = session ids from `meet.json` `sessions[].id`):
  `{"sessions": {"3": {"warmup": "5:45 AM", "on_deck": "5:30 AM", "lanes": "3–5", "pool": "Deep End",
  "source": "host email" | "coach", "note": "optional extra sentence"}}}` — times as `h:mm AM/PM`;
  `on_deck`, `lanes`, `pool`, `note` optional.
- Where it shows: the Next up box (at the on-deck time if given) and the session header, replacing the
  invite's pool-open time. **Where it came from (host email / coach) goes ONLY in "Good to know"** —
  the coach does not want it in the Next up box. Real assigned times: no "est." label.
- **Map the coach's words to session ids and READ IT BACK before pushing** ("Sat AM Prelims, Deep End
  (session 8): warm-up 5:45, on deck 5:30, lanes 3–5, from coach — push?"). Many meets have ONE session
  at a time; some run two at once (e.g. boys Deep End / girls Shallow End). Check `meet.json`: only
  when more than one session matches the day/time the coach named, ask which (or set both) — never
  guess, and never ask about pools when there's only one match. `pool` in the entry is optional.
- A change replaces the entry; "cancel that" deletes it (the invite time comes back). app.js re-polls
  the file every 2 minutes, so open pages update without a reload.

## Phone access: "Riptides Pool Deck" Remote Control server
`claude-riptides-rc.service` (unit source in the homelab repo, `systemd/`) runs
`claude remote-control --name 'Riptides Pool Deck'` in this folder inside tmux socket
`claude-riptides-rc` (`tmux -L claude-riptides-rc attach`, Ctrl-b d to leave). The coach opens it from
the Claude phone app. `.claude/settings.local.json` (gitignored, Krang only) pre-allows the site
scripts, git/gh for this repo, edits under `meets/`, and reading phone uploads; anything else (app.js,
CSS, team.json) still prompts. **The coach's "push"/"yes" in chat is the approval to publish.**

## Workflows
**New PDF** (coach gives a path; Windows paths are under `/mnt/c/...`):
1. Copy it into `incoming/`, run `~/.venvs/riptides/bin/python scripts/process.py`, and report what
   it found: kind, meet, swimmer/swim/relay counts, heat sheet events/entries, any WARNING. For
   finals sheets, how many VABR swimmers made finals or are alternates (read `heats.json`).
2. Revert the local output: `git checkout -- meets && git clean -fd meets incoming`.
3. Re-copy the PDF into `incoming/`, `git add incoming/<file>.pdf`, commit just the PDF,
   `git pull --rebase`, push.
4. Watch the Actions run with `gh run watch`/`gh run view`, then confirm the bot commit landed.
GitHub Actions does the real processing, so the server and repo stay the single source of truth.

**Text/design change (the common case — keep it simple):** edit, show the coach the diff, commit
with a clear message, and **push when the coach says so.** Local preview is optional; offer it only
for bigger layout changes. Don't add process the coach didn't ask for.

## Known quirks
- `build_meet.py`'s docstring still says config.json is "hand-edited". It isn't any more:
  `meet_config.py` generates it.
- `meet.json` keeps its old `generated` timestamp when nothing else changed, so re-runs make no
  empty commits.
