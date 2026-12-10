#!/usr/bin/env python3
"""Mail watcher: publish meet PDFs that hosts email to the team inbox, and tell the coach.

Runs from a systemd timer every 5 minutes (every run during a meet window -- the day before a meet
through its last day -- otherwise at most every 15 minutes). Plain Python, no AI.

For each NEW message in the inbox (read-only: nothing is marked read, moved or deleted):
  * sender not on the allowlist      -> PDFs are NOT opened; one push "PDF from unknown sender";
                                        mail without a PDF is ignored (newsletters, Google, spam)
  * allowlisted, meet PDF            -> committed to incoming/ in the bot's OWN clone, pushed, the
                                        GitHub Actions run is awaited, then one push with the result
  * allowlisted, results with team   -> published like a heat sheet (results.json; 2026-12-06)
  * allowlisted, unknown             -> not published; push saying so (a copier SCAN -- pages, no text -- says
                                        "scanned picture, no text -- ask Claude to read it"; see photo_heats.py)
  * allowlisted, no PDF              -> push with sender, subject and the first lines (warm-up emails);
                                        tapping it opens the Claude app, where the coach says "post that"
Gates before a PDF publishes: allowlisted sender, recognised by CONTENT (hytek.classify), psych and
heat sheets must contain the team's swimmers, and the exact file must not already be on the site
(sha256). An updated sheet is different content, so it publishes; heat sheets are ordered by the
host's print stamp, so a resent OLDER sheet can't overwrite a newer one (update_heats.py).

Also (QA M9): any FAILED site run, or one that logged an ERROR, gets one push.
Every push also leaves a card in Home Assistant's notification bell (one per message, with the link) that stays
until cleared. Tapping the push opens the HA app; press-and-hold shows a button to the link (coach, 2026-12-05).

Settings: ~/.config/riptides/watcher.json (see WATCHER_EXAMPLE below); password in a separate file,
mode 600, never in this public repo. State: ~/.local/state/riptides-watcher/state.json.

Usage: mail_watch.py [--dry-run] [--force] [--list-senders] [--recent [N]] [--config PATH]
  --dry-run       say what would happen to every message in the inbox; publish/notify nothing
  --list-senders  count senders in the inbox (to build the allowlist)
  --force         ignore the 15-minute cadence outside meet windows
  --recent [N]    print the last N (default 3) emails from ALLOWLISTED senders: date, sender, subject,
                  attachments and full text -- what a Claude session reads for "post the warm-up from that
                  email". Read-only, changes no state.

TRAPS
  * IMAP is opened with select(readonly=True) and BODY.PEEK, so the coach's unread mail stays unread.
  * The first run with no state only records where the inbox is; it does NOT publish old mail.
  * The bot clone is the watcher's alone: it is hard-reset to origin/main before every publish.
    Never edit in it; edit in the normal clone.
"""
import argparse, datetime, email, email.policy, email.utils, hashlib, imaplib, json, os, re, shutil
import subprocess, sys, tempfile, time
from pathlib import Path

WATCHER_EXAMPLE = {
    "user": "riptidesondeck@gmail.com",
    "password_file": "~/.config/riptides/gmail-app-password",
    "allow": ["host@example.org", "@club-domain.org"],
    "repo": "~/riptides-mailbot",
    "gh_repo": "riptides-on-deck/riptides-on-deck.github.io",
    "notify": ["/usr/bin/python3", "/home/dwreker/homelab/scripts/ha-notify.py"],
    "site_url": "https://riptides.pooldeck.team",
    "claude_url": "https://claude.ai/code",
}
STATE = Path("~/.local/state/riptides-watcher/state.json").expanduser()
MAX_PDF = 25 * 1024 * 1024


# ---------------------------------------------------------------- small helpers
def log(*a):
    print(datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def run(cmd, cwd=None, check=True, timeout=120):
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode:
        raise RuntimeError(f"{' '.join(cmd)} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def load_json(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def save_state(st):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1))
    tmp.replace(STATE)


class Notifier:
    def __init__(self, cfg, dry):
        self.cmd, self.dry = cfg["notify"], dry

    def __call__(self, title, message, url=None):
        log("NOTIFY", title, "|", message.replace("\n", " / "), "|", url or "")
        if self.dry:
            return
        # Push AND a card in HA's notification bell (coach, 2026-12-05: tapping the push opens the link and the
        # text is gone). Each message gets its own card id so a new one never replaces an unread one; the card
        # carries the link too. Cards stay until the coach clears them.
        card_id = "riptides_" + datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")
        card = f"{datetime.datetime.now():%a %-I:%M %p} — {message}" + (f"\n\n[Open]({url})" if url else "")
        # Tapping the push opens the HA app ("/"), where the bell shows the card; press-and-hold gives a button to
        # the link itself (coach, 2026-12-05).
        cmd = self.cmd + [title, card, card_id, "--url", "/"] + (["--button", "Open site" if "pooldeck" in url else "Open Claude", url] if url else [])
        try:  # a notification failure must never stop the watcher
            subprocess.run(cmd, timeout=90, env={**os.environ, "HA_NOTIFY_RETRIES": "3", "HA_NOTIFY_WAIT": "10"})
        except Exception as e:
            log("notify failed:", e)


# ---------------------------------------------------------------- mail
def connect(cfg):
    pw = Path(cfg["password_file"]).expanduser().read_text().replace(" ", "").strip()
    m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
    m.login(cfg["user"], pw)
    typ, data = m.select("INBOX", readonly=True)
    if typ != "OK":
        raise RuntimeError(f"select INBOX: {data}")
    typ, st = m.status("INBOX", "(UIDVALIDITY)")
    uidvalidity = int(re.search(rb"UIDVALIDITY (\d+)", st[0]).group(1))
    return m, uidvalidity


def uids_after(m, last):
    typ, data = m.uid("search", None, f"UID {last + 1}:*")
    return sorted(u for u in (int(x) for x in data[0].split()) if u > last)


def fetch(m, uid):
    typ, data = m.uid("fetch", str(uid), "(BODY.PEEK[])")
    raw = next(d[1] for d in data if isinstance(d, tuple))
    return email.message_from_bytes(raw, policy=email.policy.default)


def sender_of(msg):
    return email.utils.parseaddr(str(msg.get("From", "")))[1].lower()


def forwarded_by(msg):
    """The account that AUTO-FORWARDED this mail into the inbox, or None (2026-12-04).

    A Gmail forwarding rule keeps the original From (the host's address), so a sheet the coach's own account
    forwarded looked like a stranger's. Gmail records the real sender in the envelope: the topmost
    Authentication-Results, written by Gmail when it delivered to OUR inbox, says
    spf=pass ... smtp.mailfrom="drcooper345+caf_=riptidesondeck=gmail.com@gmail.com". SPF must pass, so a
    stranger can't claim a trusted envelope; headers added further down by the sender are never read."""
    res = msg.get_all("Authentication-Results") or []
    if not res or not str(res[0]).strip().startswith("mx.google.com"):
        return None
    m = re.search(r'spf=pass\b[^;]*?smtp\.mailfrom="?([^";\s]+)', str(res[0]))
    if not m:
        return None
    local, _, domain = m.group(1).lower().rpartition("@")
    return f"{local.split('+')[0]}@{domain}"


def allowed(addr, allow):
    allow = [a.lower() for a in allow]
    return addr in allow or ("@" + addr.split("@")[-1]) in allow


def pdfs_of(msg):
    out = []
    for part in msg.walk():
        name = part.get_filename() or ""
        if part.get_content_type() == "application/pdf" or name.lower().endswith(".pdf"):
            data = part.get_payload(decode=True) or b""
            if data[:5] == b"%PDF-" and len(data) <= MAX_PDF:
                out.append((name or "attachment.pdf", data))
    return out


def preview(msg, n=220):
    body = msg.get_body(preferencelist=("plain", "html"))
    text = body.get_content() if body else ""
    if body and body.get_content_type() == "text/html":
        text = re.sub(r"<[^>]+>", " ", text)
    text = re.split(r"\n\s*(?:On .{5,80}wrote:|-{3,}\s*Forwarded message)", text)[0]
    text = " ".join(text.split())
    return text[:n] + ("…" if len(text) > n else "")


def substantive(text):
    """Real words beyond 'see attached' / 'thanks' -- e.g. a warm-up assignment riding along with a PDF."""
    t = re.sub(r"(?i)\b(please\s+)?(see|find)\s+(the\s+)?attached\b|\battached\b|\bthanks?( you)?\b|\bregards\b", " ", text)
    return len(re.findall(r"[A-Za-z0-9]+", t)) >= 6


def safe_name(name, digest):
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem).strip("_")[:60] or "attachment"
    return f"{base}-{digest[:8]}.pdf"


# ---------------------------------------------------------------- the site repo
def repo_sync(repo):
    run(["git", "fetch", "-q", "origin"], cwd=repo, timeout=180)
    run(["git", "reset", "-q", "--hard", "origin/main"], cwd=repo)
    run(["git", "clean", "-qfd", "incoming"], cwd=repo)


def known_hashes(repo):
    hs = set()
    for p in list(Path(repo, "meets").rglob("*.pdf")) + list(Path(repo, "incoming").rglob("*.pdf")):
        hs.add(hashlib.sha256(p.read_bytes()).hexdigest())
    return hs


def examine(repo, team, path):
    """-> dict(kind, start, end, name, team_entries, printed) using the site's own parsers."""
    sys.path.insert(0, str(Path(repo, "scripts")))
    import hytek, parse_heatsheet, build_meet
    kind, start, end, name = hytek.classify(path)
    info = {"kind": kind, "start": start and start.isoformat(), "end": end and end.isoformat(),
            "name": name, "team_entries": None, "printed": hytek.printed_at(path)}
    if kind == "unknown":  # a copier scan has pages but no text layer (Saturday/Sunday prelims, 12-05)
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            info["scan"] = bool(pdf.pages) and not any((pg.extract_text() or "").strip() for pg in pdf.pages)
    if kind == "heatsheet":
        info["team_entries"] = len(parse_heatsheet.team_view(parse_heatsheet.parse(path), team))
    elif kind == "results":  # team swims + relays on the host's results (published like a heat sheet, 2026-12-06)
        import parse_results
        r = parse_results.parse(path, team)
        info["team_entries"] = len(r["swims"]) + len(r["relays"])
    elif kind == "psych":
        _, evs = build_meet.parse_psych(path)
        info["team_entries"] = sum(1 for e in evs.values() for x in e["entries"] if x["team"].split("-")[0] == team)
    return info


def meet_window(repo):
    """True from the day before a ready meet through its last day."""
    today = datetime.date.today()
    for m in load_json(Path(repo, "meets", "index.json"), {}).get("meets", []):
        if m.get("ready") and m.get("start") and m.get("end"):
            if datetime.date.fromisoformat(m["start"]) - datetime.timedelta(days=1) <= today <= datetime.date.fromisoformat(m["end"]):
                return True
    return False


def wait_for_run(cfg, sha, minutes=10):
    """The site run that published `sha`. A queued run that GitHub cancels because a newer push queued
    behind it is NOT a failure: every run builds the newest main, so follow the newest run instead."""
    deadline = time.time() + minutes * 60
    follow = False
    while time.time() < deadline:
        args = ["-b", "main", "-L", "1"] if follow else ["--commit", sha]
        out = run(["gh", "run", "list", "-R", cfg["gh_repo"], *args, "--json",
                   "databaseId,status,conclusion"], check=False)
        runs = json.loads(out or "[]")
        if runs and runs[0]["status"] == "completed":
            if runs[0]["conclusion"] != "cancelled":
                return runs[0]
            follow = True
            continue
        time.sleep(20)
    return None


def run_log_lines(cfg, run_id):
    out = run(["gh", "run", "view", str(run_id), "-R", cfg["gh_repo"], "--log"], check=False, timeout=180)
    lines = [re.sub(r"^.*?\dZ ", "", l) for l in out.splitlines()]
    return [l for l in lines if re.match(r"(ERROR|WARNING|meet \d|heat sheet |\w+ (added|replaced) for meet)", l)]


def summarize(repo, team, published, lines):
    """One push body from what the site run actually produced."""
    idx = {m["slug"]: m for m in load_json(Path(repo, "meets", "index.json"), {}).get("meets", [])}
    parts = []
    for fname, info in published:
        meet = idx.get(info["start"] or "", {})
        title = meet.get("title") or info["name"] or "meet"
        if info["kind"] == "heatsheet":
            js = Path(repo, "meets", info["start"] or "", "heat-sheets", Path(fname).with_suffix(".json").name)
            data = load_json(js, None)
            if data:
                rows = [x for e in data["events"] for h in e["heats"] for x in h["entries"]
                        if x["team"].split("-")[0] == team]
                evs = {e["event"] for e in data["events"] for h in e["heats"] for x in h["entries"]
                       if x["team"].split("-")[0] == team}
                alts = sum(1 for e in data["events"] for a in e.get("alternates", []) for x in a["entries"]
                           if x["team"].split("-")[0] == team)
                parts.append(f"Heat sheet · {title} · {data.get('label')}: {len(evs)} events, {len(rows)} "
                             f"{team} entries{f', {alts} alternates' if alts else ''}.")
                continue
        if info["kind"] == "results":
            data = load_json(Path(repo, "meets", info["start"] or "", "results.json"), None)
            if data:
                ncuts = len({(s["key"], s["event"], c["label"]) for s in data["swims"] for c in s.get("new_cuts", [])})
                parts.append(f"Results · {title}: {len(data['swims'])} {team} swim results, {len(data['relays'])} relays, "
                             f"{ncuts} new cuts. Each swimmer's page now opens on their meet recap.")
                continue
        parts.append(f"{info['kind'].capitalize()} · {title}" + (" — meet now on the site" if meet.get("ready") else
                                                              f" — waiting for {', '.join(meet.get('waiting_for', []))}" if meet else ""))
    warn = [l for l in lines if l.startswith(("ERROR", "WARNING"))]
    if warn:
        parts.append("Check: " + " / ".join(w[:120] for w in warn[:2]))
    return "\n".join(parts)


def publish(cfg, team, items, sender, subject, notify, dry):
    """items: [(stored_name, data, info)] -> commit to incoming/, push, await the site run, notify."""
    repo = Path(cfg["repo"]).expanduser()
    if dry:
        for n, _, info in items:
            log(f"DRY would publish {n} ({info['kind']}, {info['name']}, {info['team_entries']} {team} entries)")
        return
    repo_sync(repo)
    for n, data, _ in items:
        Path(repo, "incoming").mkdir(exist_ok=True)
        Path(repo, "incoming", n).write_bytes(data)
        run(["git", "add", f"incoming/{n}"], cwd=repo)
    kinds = ", ".join(sorted({i["kind"] for _, _, i in items}))
    run(["git", "commit", "-q", "-m", f"Mail watcher: {kinds} from {sender} ({subject[:60]})"], cwd=repo)
    for attempt in range(3):
        try:
            run(["git", "pull", "-q", "--rebase"], cwd=repo, timeout=180)
            run(["git", "push", "-q"], cwd=repo, timeout=180)
            break
        except RuntimeError:
            if attempt == 2:
                raise
            time.sleep(15)
    sha = run(["git", "rev-parse", "HEAD"], cwd=repo).strip()
    r = wait_for_run(cfg, sha)
    if not r or r["conclusion"] != "success":
        notify("Pool Deck: publish FAILED", f"{kinds} from {sender} didn't go live "
               f"({'still running after 10 min' if not r else r['conclusion']}). Open Riptides Pool Deck: 'fix the last publish'.",
               cfg["claude_url"])
        return
    lines = run_log_lines(cfg, r["databaseId"])
    run(["git", "pull", "-q", "--rebase"], cwd=repo, timeout=180)
    stored = [(n, i) for n, _, i in items]
    notify(f"Pool Deck: {kinds} published", summarize(repo, team, stored, lines) + " Live now.", cfg["site_url"])


# ---------------------------------------------------------------- one message
def handle(cfg, team, msg, notify, hashes, dry):
    sender, subject = sender_of(msg), str(msg.get("Subject", "(no subject)"))
    pdfs = pdfs_of(msg)
    fwd = forwarded_by(msg)
    if not allowed(sender, cfg["allow"]) and fwd and fwd != sender and allowed(fwd, cfg["allow"]):
        log(f"uid from {sender}, auto-forwarded by trusted {fwd}: treated as {fwd}")
        sender = f"{fwd} (forwarding {sender})"  # a trusted account's forwarding rule brought it in
    elif not allowed(sender, cfg["allow"]):
        if pdfs:  # never parse a stranger's PDF; just say it arrived
            notify("Pool Deck: PDF from unknown sender",
                   f"{sender}: {', '.join(n for n, _ in pdfs)[:150]} — NOT published. To trust this sender, "
                   f"open Riptides Pool Deck and say 'add {sender} and publish it'.", cfg["claude_url"])
        else:
            log(f"skip (not allowlisted, no PDF): {sender} · {subject}")
        return
    pv = preview(msg)
    if not pdfs or substantive(pv):
        # text-only mail, or a PDF email whose message says something (warm-ups often ride along with a
        # heat sheet): the text gets its own push, which opens Claude to act on it (2026-11-30)
        notify(f"Pool Deck: email from {sender}", f"{subject} — {pv}", cfg["claude_url"])
    if not pdfs:
        return
    repo = Path(cfg["repo"]).expanduser()
    to_publish, held = [], []
    with tempfile.TemporaryDirectory(prefix="riptides-mail-") as tmp:
        for name, data in pdfs:
            digest = hashlib.sha256(data).hexdigest()
            stored = safe_name(name, digest)
            if digest in hashes:
                held.append(f"{name}: already on the site")
                continue
            path = Path(tmp, stored)
            path.write_bytes(data)
            try:
                info = examine(repo, team, str(path))
            except Exception as e:
                held.append(f"{name}: unreadable PDF ({type(e).__name__})")
                continue
            if info["kind"] == "warmups":
                held.append(f"{name}: warm-up lane assignments — ask Claude to post them")
            elif info["kind"] == "unknown":
                held.append(f"{name}: " + ("scanned picture, no text — ask Claude to read it" if info.get("scan") else "not a meet document"))
            elif info["kind"] in ("psych", "heatsheet", "results") and not info["team_entries"]:
                held.append(f"{name}: {info['kind']} with no {team} swimmers — not published")
            else:
                to_publish.append((stored, data, info))
            hashes.add(digest)
    if held:
        notify("Pool Deck: PDF not published" if not to_publish else "Pool Deck: some PDFs held back",
               f"From {sender} ({subject[:60]}): " + "; ".join(held), cfg["claude_url"])
    if to_publish:
        publish(cfg, team, to_publish, sender, subject, notify, dry)


# ---------------------------------------------------------------- site-run failures (QA M9)
def check_site_runs(cfg, st, notify, dry):
    out = run(["gh", "run", "list", "-R", cfg["gh_repo"], "-L", "10", "--json",
               "databaseId,status,conclusion,displayTitle"], check=False)
    seen = set(st.get("runs_seen", []))
    first = not seen
    for r in json.loads(out or "[]"):
        if r["status"] != "completed" or r["databaseId"] in seen:
            continue
        seen.add(r["databaseId"])
        if first:
            continue  # first run: just remember what's there
        if r["conclusion"] == "cancelled":
            continue  # superseded by a newer queued run, which builds the newest main and is checked itself
        if r["conclusion"] != "success":
            notify("Pool Deck: site update FAILED", f"'{r['displayTitle'][:80]}' — the site did not update. "
                   "Open Riptides Pool Deck: 'why did the last run fail?'", cfg["claude_url"])
        else:
            errs = [l for l in run_log_lines(cfg, r["databaseId"]) if l.startswith("ERROR")]
            if errs:
                notify("Pool Deck: update finished with an ERROR", errs[0][:200], cfg["claude_url"])
    st["runs_seen"] = sorted(seen)[-50:]


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="~/.config/riptides/watcher.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--list-senders", action="store_true")
    ap.add_argument("--recent", nargs="?", type=int, const=3, default=None)
    a = ap.parse_args()
    cfg = {**WATCHER_EXAMPLE, **load_json(Path(a.config).expanduser(), {})}
    repo = Path(cfg["repo"]).expanduser()
    team = load_json(repo / "team.json", {}).get("team", "VABR")
    st = load_json(STATE, {})
    notify = Notifier(cfg, a.dry_run)
    now = time.time()

    if a.recent:
        m, _ = connect(cfg)
        try:
            shown = 0
            for uid in reversed(uids_after(m, 0)[-60:]):
                msg = fetch(m, uid)
                if not allowed(sender_of(msg), cfg["allow"]):
                    continue
                body = msg.get_body(preferencelist=("plain", "html"))
                text = body.get_content() if body else ""
                if body and body.get_content_type() == "text/html":
                    text = re.sub(r"<[^>]+>", " ", text)
                print(f"=== uid {uid} · {msg.get('Date')} · {sender_of(msg)} · {msg.get('Subject')}")
                print(f"attachments: {', '.join(n for n, _ in pdfs_of(msg)) or 'none'}")
                print(text.strip()[:3000], "\n")
                shown += 1
                if shown >= a.recent:
                    break
        finally:
            m.logout()
        return 0
    if not (a.force or a.dry_run or a.list_senders or meet_window(repo)) and now - st.get("last_check", 0) < 14 * 60:
        return 0
    if not (a.dry_run or a.list_senders):
        check_site_runs(cfg, st, notify, a.dry_run)

    try:
        m, uidvalidity = connect(cfg)
    except (imaplib.IMAP4.error, OSError) as e:
        log("mail login/connect failed:", e)
        # Gmail sometimes just times out once (2026-12-02 07:11, 2026-12-03 12:01; next pass fine), so a
        # network error alerts only on the 2nd failed pass in a row. A REJECTED login (IMAP4.error, e.g. a
        # revoked app password) alerts at once.
        st["mail_fails"] = st.get("mail_fails", 0) + 1
        login_rejected = isinstance(e, imaplib.IMAP4.error)
        if not a.dry_run and not st.get("mail_alerted") and (login_rejected or st["mail_fails"] >= 2):
            hint = ("Gmail rejected the login: if the app password was revoked, make a new one "
                    "(myaccount.google.com/apppasswords)." if login_rejected else
                    f"{st['mail_fails']} checks in a row failed to reach Gmail; it keeps retrying every 5 minutes.")
            notify("Pool Deck: can't read the team inbox", f"{type(e).__name__}: {str(e)[:120]}. {hint}", cfg["claude_url"])
            st["mail_alerted"] = True
        save_state(st)
        return 1
    st["mail_alerted"] = False
    st["mail_fails"] = 0
    try:
        if a.list_senders:
            from collections import Counter
            c = Counter()
            for uid in uids_after(m, 0)[-500:]:
                typ, data = m.uid("fetch", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM)])")
                raw = next(d[1] for d in data if isinstance(d, tuple))
                c[email.utils.parseaddr(email.message_from_bytes(raw).get("From", ""))[1].lower()] += 1
            for addr, n in c.most_common():
                print(f"{n:4d}  {addr}{'  (allowed)' if allowed(addr, cfg['allow']) else ''}")
            return 0
        if a.dry_run:
            hashes = known_hashes(repo)
            for uid in uids_after(m, 0)[-60:]:
                msg = fetch(m, uid)
                log(f"--- uid {uid} · {msg.get('Date')} · {sender_of(msg)} · {msg.get('Subject')}")
                handle(cfg, team, msg, notify, hashes, dry=True)
            return 0
        if st.get("uidvalidity") != uidvalidity:  # first run (or Gmail reset UIDs): start from NOW
            ids = uids_after(m, 0)
            st.update({"uidvalidity": uidvalidity, "last_uid": ids[-1] if ids else 0})
            log(f"baseline set at uid {st['last_uid']}; older mail is not processed")
        else:
            new = uids_after(m, st["last_uid"])
            hashes = known_hashes(repo) if new else set()
            for uid in new:
                msg = fetch(m, uid)
                log(f"uid {uid}: {sender_of(msg)} · {msg.get('Subject')}")
                try:
                    handle(cfg, team, msg, notify, hashes, dry=False)
                except Exception as e:
                    log(f"uid {uid} failed: {type(e).__name__}: {e}")
                    notify("Pool Deck: watcher error", f"{sender_of(msg)} · {str(msg.get('Subject'))[:60]}: "
                           f"{type(e).__name__}: {str(e)[:120]}", cfg["claude_url"])
                st["last_uid"] = uid  # one message at a time: a crash never replays a published PDF
                save_state(st)
    finally:
        try:
            m.logout()
        except Exception:
            pass
    st["last_check"] = now
    save_state(st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
