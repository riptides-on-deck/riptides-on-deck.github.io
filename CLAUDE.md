# VABR Riptides · Pool Deck — maintainer notes

Static meet planner for VABR Riptides parents. Turns host HY-TEK Meet Manager PDFs (invite,
timeline/Session Report, psych sheet, heat sheets) into per-swimmer and team-wide plans.
Live at https://riptides.pooldeck.team (GitHub Pages custom domain; riptides-on-deck.github.io redirects there, public, no sign-in, `noindex` +
`robots.txt Disallow: /`). The coach owns it; Claude maintains it.

## Hard rules — never break
- **NEVER guess or estimate heats or lanes.** They come only from a real heat sheet
  (`update_heats.py` → `heats.json`): a host PDF, or a deck PHOTO read and checked with
  `photo_heats.py` and confirmed by the coach (see Heat sheet photos). Nothing else, no heat/lane on the page.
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
- **Team → Schedule groups by time slot (2026-12-02):** sessions on the same day, same kind
  (prelims/finals) and overlapping times are ONE block ("Friday Morning Prelims · 11 & Over"), warm-up
  shown once (per pool only if the pools differ), then a plain "<Pool> Pool" sub-heading per pool
  (no ages there — the coach finds them redundant). One pool → no sub-headings. The block's age label
  comes from the host's event names (`band()`/`groupAges()` in app.js), never typed in. **Finals blocks list nobody — not even relays — until a finals heat sheet is in**;
  until then a tan box says finals info comes after prelims. Events within a pool are in swim order.
- **Every meet has its OWN rules — read each new meet's packet (invite) for them; never carry one meet's rules to
  another, and never change a finished meet's output.** Check: finals format (how many make finals, A-final size,
  protected/bonus heats such as Capital Classic's 13-14 D heat), positive check-in events and deadlines, timed-final
  and distance events. The reader turns a packet rule on ONLY when it finds it (`meet_config.read_invite`:
  `protected_ages`, `a_final_size`, the CHECK-IN PROCEDURE list); otherwise the defaults apply. A rule the reader
  doesn't know: tell the coach, add it gated on the packet text, and confirm older meets rebuild byte-identical.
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
Runs queue one at a time and build the NEWEST main (`ref: main`); if a push lands mid-build, the commit
step resets to origin/main and rebuilds instead of hand-merging generated files (2026-12-03). GitHub
cancels a queued run that a newer one supersedes — that's normal; the watcher ignores `cancelled`.
**Still: one push at a time — wait for each run to finish before the next push.**

**Heat sheet PDFs (reader hardened 2026-12-03):** `parse_heatsheet.py` handles "Event N"/"#N" headings,
2–3 columns (from HY-TEK's column rules, else where "Lane"/"Heat" lines start), combined
"Event 1 / 2 Girls / Boys" heats (swimmer gets the COMBINED heat number, "of" = all combined heats —
coach's call), continued events, and the host's "Starts at". A later sheet replaces only the heats it
PRINTS (one heat can be on two session sheets). **Safety net:** a team line whose swimmer/relay isn't
entered in that event on the psych sheet is dropped and logged `ERROR` (→ watcher push).
**After ANY reader change run `~/.venvs/riptides/bin/python scripts/test_heatsheets.py` — must print OK.**
A new host layout that fails it: add a test sheet to `scripts/tests/` from the real page, then fix.

## Maintainer machine notes
Machine-specific notes (the host it runs on, push auth, local preview, the phone Remote Control
server) are deliberately NOT in this public repo. On the maintainer's machine they load from the
git-ignored `CLAUDE.local.md`. This repo is public and the site used to publish this file (fixed 2026-11-30).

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
  `{"days": {"2": {"shirt": "Aqua Green shirt"}}, "sessions": {"3": {"warmup": "5:45 AM", "on_deck":
  "5:30 AM", "lanes": "3–5", "pool": "Deep End", "source": "host email" | "coach", "note": "optional
  extra sentence"}}}` — times as `h:mm AM/PM`; `days` (keys = meet day numbers), `on_deck`, `lanes`,
  `pool`, `note` optional. `source` is kept for the record but not shown anywhere.
- Where it shows: the Next up box (at the on-deck time if given) and the light-blue session header
  (warm-up line, then "Shirt:" for every session that day, then the session's note). **Nothing about
  warm-ups or shirts goes in "Good to know"** — the coach asked for it short (2026-12-02). Real
  assigned times: no "est." label.
- **The host's own warm-up lane sheet** (often a link in the email) gives lanes. Check shared lanes by
  looking at the RENDERED page (stacked team names in one cell), not by text positions.
- **"Post the warm-up from that email":** read it with
  `~/.venvs/riptides/bin/python scripts/mail_watch.py --recent` (last 3 allowlisted emails, full text,
  read-only) — don't dig through the watcher's internals.
- **Map the coach's words to session ids and READ IT BACK before pushing** ("Sat AM Prelims, Deep End
  (session 8): warm-up 5:45, on deck 5:30, lanes 3–5, from coach — push?"). Many meets have ONE session
  at a time; some run two at once (e.g. boys Deep End / girls Shallow End). Check `meet.json`: only
  when more than one session matches the day/time the coach named, ask which (or set both) — never
  guess, and never ask about pools when there's only one match. `pool` in the entry is optional.
- A change replaces the entry; "cancel that" deletes it (the invite time comes back). app.js re-polls
  the file every 2 minutes, so open pages update without a reload.

## Relay lineup changes (`meets/<slug>/relay-changes.json`, added 2026-12-05)
The coach's relay lineups replace the psych sheet's: `{"relays": {"<event>": {"<letter>": ["First Last", ...]}},
"source": "coach"}` — names spelled EXACTLY as on the psych sheet (ask/confirm when the coach's spelling differs), in
the coach's order. app.js swaps the legs, moves the relay onto the new swimmers' plans and off the old ones, and labels
it "Relay lineup from the coach"; re-polled every 2 minutes. A name it can't match leaves that relay unchanged
(console warning) — so check the rendered page. **Tell the coach who is swapped out and wait for OK before pushing.**
Pipeline never touches the file.

## Results (`scripts/parse_results.py`, added 2026-12-06)
The host's full-meet results PDF -> `meets/<slug>/source/results.pdf` -> `results.json` (team swims + relays only:
round, A/B/C final, place, time or DQ/NS, drop vs the psych seed, cuts met, NEW cuts = met by the result but not
the seed). Read column by column; swim-offs and split events ("50 out of 100 free") skipped; a team line that
doesn't match a psych entry is left off with a WARNING. A resent OLDER print never replaces a newer one. The mail
watcher publishes results with team swimmers like heat sheets. app.js: result line on every swim, gold "★ New X cut"
on the event's best swim, and a swimmer **Results** tab (meet recap) that opens by default once the meet is over.
Unofficial — the host's results win. Team-wide recap tab: not built yet (coach's idea #3).
**Session results (2026-12-10):** every results PDF is kept in `meets/<slug>/results/` (older meets: the single
`source/results.pdf`) and merged by HY-TEK print stamp — a newer PDF replaces only the event+round sections it
prints, so one session's results never wipe another's. Byte-identical re-sends are ignored.
**Capital Classic 2026 results are a ONE-OFF (2026-12-14):** the host posted no HY-TEK results; the coach pulled the
live-results "Smart Heat Sheet" export (`meets/2026-12-10/source/live-results-smart-heat-sheet.pdf`), converted once
by `scripts/oneoff_capital_classic_results.py` and committed as results.json. Not wired into the pipeline (the coach
is sure no other meet uses that format); the pipeline leaves results.json alone until a HY-TEK results PDF arrives.

## Heat sheet photos from the deck (`scripts/photo_heats.py`, added 2026-12-02)
The coach sends phone photos of heat sheets in THIS chat. A photo has no text layer, so Claude reads it.
**Host PDF first:** if the host has posted the heat sheet PDF (event page), use that instead.
1. **Zoom before reading** (crop + enlarge with PIL); read ONLY the team's lines: event, heat (and "of N"
   if printed), lane, swimmer or relay letter, final letter / alternate rank on finals sheets. Anything
   not clearly legible: leave it out and say so — never fill a gap.
2. Write a draft JSON in the scratchpad (shape in the script's docstring) and run
   `~/.venvs/riptides/bin/python scripts/photo_heats.py check meets/<slug> <draft>`. Fix misreads; an
   ERROR is never pushed. `"override": true` only after the coach confirms the photo really shows it.
3. **Read back the check output to the coach and wait for "post it".** `check` prints a READ-BACK CODE;
   `add` needs `--code <it>` and refuses if the draft changed since that read-back (12-03: a stale draft
   went live). After `add`, compare the written file with the confirmed read-back before committing.
4. `photo_heats.py add meets/<slug> <draft> --code XXXX <photo files>` writes `heat-sheets/photo-<stamp>.json`;
   commit just that file, `git pull --rebase`, push, watch the run.
- Merge rules (`update_heats.py`): photos sort before every PDF, so a host PDF wins for every heat it prints;
  photos only ADD swimmers (`partial`), so someone missing from a photo stays "after heat sheet", and
  two photos of one event combine. The photos themselves stay OFF the public repo (`~/riptides-photos/`).

## Mail watcher (`scripts/mail_watch.py`, added 2026-11-30)
Reads the team inbox READ-ONLY on a timer and auto-publishes meet PDFs; the docstring has the full rules.
- **Publishes only:** allowlisted sender + recognised by content + (psych/heat sheet) contains team swimmers
  + not byte-identical to a PDF already on the site. Results/unknown PDFs and strangers' PDFs are never
  published; the coach gets a push instead. Mail without a PDF from an allowlisted sender -> push with a
  preview (warm-up emails), and so does the TEXT of a PDF email when it says more than "see attached";
  the coach then asks a Claude session to post it (see Team warm-ups).
- **Auto-forwarded mail counts as the forwarder's** (2026-12-04): a Gmail forwarding rule keeps the host's From,
  so `forwarded_by()` reads the envelope sender from Gmail's topmost Authentication-Results (spf=pass) and
  trusts the mail if THAT account is allowlisted. The coach's drcooper345 account auto-forwards to the inbox.
- It commits from its OWN clone (hard-reset to origin/main each time) — never edit there.
- **Heat sheets are ordered by the host's HY-TEK print stamp** (`hytek.printed_at`), so a resent older
  sheet can't overwrite a newer one; same-named sheets get `-2`, `-3` instead of replacing each other.
- Also pushes once for any FAILED site run or one that logged `ERROR` (process.py marks problems that way).
- **"add <sender> and publish it"** from the coach = add the address to the watcher's `allow` list and copy
  that email's PDF into `incoming/` the normal way.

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
