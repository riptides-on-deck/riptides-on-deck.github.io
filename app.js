/* VABR Riptides · Pool Deck — meet planner.
   Data: meets/index.json -> meets/<slug>/meet.json (built from host PDFs)
                           -> meets/<slug>/heats.json (optional; real heat sheets, added during the meet)
                           -> meets/<slug>/team-warmups.json (optional; Riptides' own warm-up assignment per
                              session, from a host email or the coach's call. Claude writes it on request; the
                              pipeline never regenerates it. Replaces the invite's pool-open time where present.
                              Optional "days": {"<day>": {"shirt": "..."}} shows the day's shirt in every session
                              header that day; a session's "note" shows in its header too.)
                           -> meets/<slug>/relay-changes.json (optional; the coach's relay lineups, which replace
                              the psych sheet's: {"relays": {"<event>": {"<letter>": ["First Last", ...]}}}, names
                              spelled as on the psych sheet. Claude writes it on request; never regenerated.)
                           -> meets/<slug>/results.json (optional; the host's results PDF, team swims only, with
                              drop vs seed and new cuts -- scripts/parse_results.py. Shown on each swim and in the
                              swimmer's Results tab, which opens by default once the meet is over.)
   Rule: heats and lanes are shown ONLY when they come from a real heat sheet.
         Times of day are always labeled as estimates. */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { } }
  };

  let M = null, H = null, TW = null, RC = null, PSYCH = null, R = null;  // meet data, heat-sheet data, team warm-up assignments
  const state = { mode: "swimmer", swimmer: "", day: null, teamTab: "schedule" };

  // ---------- formatting ----------
  const fmt = m => { if (m == null) return "—"; m = Math.round(m); let h = Math.floor(m / 60), mi = m % 60; const ap = h >= 12 ? "PM" : "AM"; h = h % 12 || 12; return `${h}:${String(mi).padStart(2, "0")} ${ap}`; };
  const secs = t => { if (!t || !/^[\d:.]+$/.test(t)) return null; const p = t.split(":"); return p.length === 2 ? +p[0] * 60 + +p[1] : +p[0]; };
  const gapTxt = g => (g > 0 ? "+" : "−") + Math.abs(g).toFixed(2) + " s";
  const ord = n => n + (["th", "st", "nd", "rd"][(n % 100 - 20) % 10] || ["th", "st", "nd", "rd"][n % 100] || "th");
  const shortEv = n => n.replace(/ Yard| Meter/, "").replace("Freestyle", "Free").replace("Backstroke", "Back")
    .replace("Breaststroke", "Breast").replace("Butterfly", "Fly").replace("Individual Medley", "IM").replace(" & Over", "&O").replace(" & Under", "&U");
  const dayCfg = d => M.meet.days[String(d)];
  const session = id => M.sessions.find(s => s.id === id);
  const teamWu = sid => TW?.sessions?.[String(sid)] || null;  // {warmup, on_deck, lanes, pool, source, note}
  const teamDay = day => TW?.days?.[String(day)] || null;     // {shirt}
  const twDetail = (w, samePool) => [w.lanes ? `lanes ${w.lanes}` : "", w.pool && w.pool !== samePool ? `${w.pool} pool` : ""].filter(Boolean).join(" · ");
  const ev = n => M.events[String(n)];
  const needsCheckin = e => !M.checkin_events_match || new RegExp(M.checkin_events_match, "i").test(e.name);
  const RELAY_NOTE = "Relay lineup is from psych sheet; relay entries may change";
  const COACH_NOTE = "Relay lineup from the coach";
  // Coach's relay lineups (relay-changes.json) replace the psych sheet's legs, and each swimmer's relay list
  // follows. Always rebuilt from the untouched psych data, so a changed or removed file is applied cleanly.
  function applyRelayChanges() {
    if (!PSYCH) PSYCH = JSON.parse(JSON.stringify({ relays: M.relays, swimmers: M.swimmers.map(s => s.relays) }));
    M.relays = JSON.parse(JSON.stringify(PSYCH.relays));
    M.swimmers.forEach((s, i) => { s.relays = JSON.parse(JSON.stringify(PSYCH.swimmers[i])); });
    const byName = new Map(M.swimmers.map(s => [s.name.toLowerCase(), s]));
    for (const [evn, letters] of Object.entries((RC && RC.relays) || {})) {
      for (const [letter, names] of Object.entries(letters)) {
        const rel = M.relays.find(r => r.event === +evn && r.relay === letter);
        const sws = names.map(n => byName.get(n.toLowerCase()));
        if (!rel || sws.some(x => !x)) { console.warn("relay-changes: can't apply", evn, letter, names); continue; }
        for (const s of M.swimmers) s.relays = s.relays.filter(r => !(r.event === +evn && r.relay === letter));
        for (const s of sws) s.relays.push({ event: +evn, relay: letter });
        rel.legs = sws.map(s => ({ name: s.name, age: s.age, id: s.id }));
        rel.coach = true;
      }
    }
  }
  const checkinFor = it => (it.kind === "swim" && needsCheckin(it.e)) ? (M.meet.checkin[String(it.row.day)] || "") : "";

  // ---------- heat-sheet lookups (real data only) ----------
  const hsHeats = (num) => H?.heats?.[num] || null;     // prelim / timed-final heat sheets
  const hsFinals = (num) => H?.finals?.[num] || null;   // finals heat sheets
  // `either`: the event has only ONE swim (timed final), so a sheet filed under the other bucket still
  // counts -- the pipeline buckets by the sheet's title, and hosts title timed-final sessions "Finals".
  function realSpot(num, key, bucket, either = false) {
    const look = b => {
      const src = b === "finals" ? hsFinals(num) : hsHeats(num);
      if (!src) return null;
      const e = src.entries?.[key];
      if (e) return { loaded: true, ...e };
      const alt = src.alternates?.[key];
      if (alt) return { loaded: true, alternate: alt, prelim: src.alternate_prelims?.[key] };
      if (src.partial) return null;  // from a deck photo: not on it yet is NOT "not on sheet"
      return { loaded: true, missing: true };
    };
    const first = look(bucket);
    if (!either || (first && !first.missing)) return first || (either ? look(bucket === "finals" ? "heats" : "finals") : null) || { loaded: false };
    const other = look(bucket === "finals" ? "heats" : "finals");
    return (other && !other.missing) ? other : first || other || { loaded: false };
  }
  // heat start estimate: event start + (heat-1) × average heat length from the host's timeline
  function heatTime(row, heat, of, start) {
    if (start && minsOf(start) != null) return minsOf(start);  // host's printed "Starts at" time wins
    const n = of || row.heats || 1;
    return row.start + (heat - 1) * (row.duration / Math.max(n, 1));
  }

  // ---------- build one swimmer's plan ----------
  function swimmerItems(sw) {
    const items = [];
    for (const en of sw.entries) {
      const e = ev(en.event); if (!e) continue;
      let row = e.swim, atNight = false;
      if (e.type === "timed_final_top_heat_at_night" && e.final && en.rank <= e.final.entries) { row = e.final; atNight = true; }
      const spot = realSpot(en.event, sw.id, atNight ? "finals" : "heats", e.type === "timed_final");
      const it = { kind: "swim", en, e, row, session: row.session, day: row.day, definite: true, atNight, spot };
      it.t = spot.heat ? heatTime(row, spot.heat, spot.of, spot.start) : row.start;
      it.real = !!spot.heat;
      items.push(it);

      if (e.type === "prelim_final" && e.final) {
        const fs = realSpot(en.event, sw.id, "finals");
        const rule = e.finals_rule;
        // protected 13-14 heat: a 13-14 seeded outside the open places is measured against that heat's cutoff
        const prot = rule.protected && rule.protected.ages.includes(sw.age) && e.cutoffs?.protected;
        const cut = (prot ? e.cutoffs.protected : e.cutoffs?.[rule.per_age ? String(sw.age) : "all"]) || {};
        const s = secs(en.seed), c = secs(cut.finals);
        const seededIn = s != null && (en.band_rank <= rule.count || (en.protected_rank || 99) <= (rule.protected?.count || 0));
        const fi = { kind: "final", en, e, row: e.final, session: e.final.session, day: e.final.day,
          spot: fs, cut, seededIn, gap: (s != null && c != null) ? s - c : null, rule };
        fi.definite = fs.loaded && !!fs.heat;
        fi.out = fs.loaded && !fs.heat;
        fi.t = fs.heat ? heatTime(e.final, fs.heat, null, fs.start) : e.final.start;
        fi.real = !!fs.heat;
        it.finalInfo = fi;
        items.push(fi);
      }
    }
    for (const r of sw.relays) {
      const rel = M.relays.find(x => x.event === r.event && x.relay === r.relay);
      const it = rel && relayItem(rel); if (it) items.push(it);
    }
    return items;
  }
  function relayItem(rel) {
    const e = ev(rel.event); if (!e) return null;
    const key = `${M.meet.team}|${rel.relay}`;
    const bucket = /final/i.test(session(e.swim.session).name) ? "finals" : "heats";
    const spot = realSpot(rel.event, key, bucket, e.type === "timed_final");
    // timed final with its top heat(s) at night (timeline "Finals-S" + "Finals-1/-2"): the last e.final.heats heats
    // on the sheet swim in the evening session; before a heat sheet, the top e.final.entries seeds do. The morning
    // sheet's printed "Starts at" for those heats is not when they swim, so it's ignored (Capital Classic, 12-11).
    let row = e.swim, heat = spot.heat, start = spot.start, of = spot.of;
    if (e.type === "timed_final_top_heat_at_night" && e.final) {
      const firstNight = (spot.of || 0) - (e.final.heats || 1) + 1;
      const night = spot.heat ? spot.of && spot.heat >= firstNight : rel.rank <= e.final.entries;
      if (night) { row = e.final; start = null; if (spot.heat) { heat = spot.heat - firstNight + 1; of = e.final.heats; } }
    }
    return { kind: "relay", rel, e, row, session: row.session, day: row.day, definite: true, spot, atNight: row !== e.swim,
      t: spot.heat ? heatTime(row, heat, of, start) : row.start, real: !!spot.heat };
  }
  // some psych sheets list a relay with no swimmers (Capital Classic 2026: "VABR-VA A 1:49.68"): it belongs to
  // nobody's plan, so the Team tab adds it on its own, shown as "VABR A relay" like the heat sheet

  // ---------- results (host results PDF -> results.json) ----------
  const resOf = (key, num) => (R?.swims || []).filter(s => s.key === key && s.event === num);
  const relayRes = (num, letter) => (R?.relays || []).find(r => r.event === num && r.relay === letter);
  const bestOf = rs => rs.filter(r => r.time).sort((a, b) => secs(a.time) - secs(b.time))[0];
  const roundName = r => r.round === "finals" ? (r.final ? `${r.final} final` : "Final") : r.round === "prelims" ? "Prelims" : "Result";
  const STATUS = { DQ: "DQ", NS: "Did not swim", SCR: "Scratched", DFS: "Scratched" };
  function resLine(r, showDrop = true) {
    if (!r) return "";
    if (r.status) return `<div class="d res">${roundName(r)}: <b>${STATUS[r.status] || esc(r.status)}</b></div>`;
    const drop = !showDrop || r.drop == null ? "" : ` · <b class="${r.drop < 0 ? "gap-in" : r.drop > 0 ? "gap-out" : ""}">${r.drop < 0 ? "−" : r.drop > 0 ? "+" : "±"}${Math.abs(r.drop).toFixed(2)} s vs seed</b>`;
    return `<div class="d res">${roundName(r)}: <b class="rt">${esc(r.time)}</b>${r.place ? ` · ${ord(r.place)}${r.tie ? " (tie)" : ""}` : ""}${drop}</div>`;
  }
  // new-cut badges go on the event's BEST swim only (prelims and finals can both beat a cut)
  const newCutPills = (r, all) => r && r === bestOf(all) ? (r.new_cuts || []).map(c => `<span class="pill newcut" title="${esc(c.name)} · cut ${esc(c.cut)}">★ New ${esc(c.label)}${c.provisional ? "*" : ""} cut</span>`).join(" ") : "";

  // ---------- render helpers ----------
  function timeCell(it) {
    if (it.real) return `<div class="t real">~${fmt(it.t)}<small>your heat · est.</small></div>`;
    return `<div class="t">~${fmt(it.t)}<small>event start · est.</small></div>`;
  }
  function spotTags(it) {
    const s = it.spot || {};
    if (s.heat) return `<span class="pill live">Heat ${s.heat}${s.of ? " of " + s.of : ""} · Lane ${s.lane}</span>${s.final ? ` <span class="pill in">${s.final} final</span>` : ""}`;
    if (s.alternate) return `<span class="pill alt">Alternate #${s.alternate}</span>`;
    if (s.loaded && s.missing) return `<span class="pill out">Not on the heat sheet</span>`;
    return `<span class="pill">Heat &amp; lane after heat sheet</span>`;
  }
  // time-standard chips: cuts already made (✓) + the next one up, with the gap and, for 200+, per-50 pace
  function cutChips(en, e) {
    const cuts = en.cuts || [];
    if (!cuts.length) return "";
    const made = cuts.filter(c => c.met), next = cuts.filter(c => !c.met).sort((a, b) => a.gap - b.gap)[0];
    const dist = en.dist || 0;
    const pace = (t) => { const v = secs(t); return v && dist >= 200 ? (v / (dist / 50)).toFixed(1) : null; };
    let h = made.map(c => `<span class="pill cut" title="${esc(c.name)} · ${esc(c.cut)}${c.provisional ? " (provisional)" : ""}">✓ ${esc(c.label)}${c.provisional ? "*" : ""}</span>`).join(" ");
    if (next) {
      const p = pace(next.cut), mine = pace(en.seed);
      h += ` <span class="pill goal" title="${esc(next.name)} · cut ${esc(next.cut)}${next.provisional ? " (provisional)" : ""}">${esc(next.label)}${next.provisional ? "*" : ""} ${esc(next.cut)} · ${next.gap.toFixed(2)} s to go${p ? ` · ${p}/50 (now ${mine})` : ""}</span>`;
    }
    return h;
  }
  const isFinalSess = s => /final/i.test(s.name);
  function sessionTitle(s) {
    const d = dayCfg(s.day), isFinal = isFinalSess(s);
    const isPrelim = !isFinal && s.rows.some(r => r.round === "Prelims");  // non-prelim/final meets keep morning/afternoon/evening
    const part = s.start < 720 ? "Morning" : s.start < 960 ? "Afternoon" : "Evening";
    return isFinal ? `${d.label} Finals` : `${d.label} ${part} ${isPrelim ? "Prelims" : "Session"}`;
  }
  // the Riptides' own warm-up line (pool named only when it differs from `pool`)
  const twLine = (tw, pool) => tw ? `<div><b>Riptides warm-up ${esc(tw.warmup)}</b>${tw.on_deck ? ` · on deck by ${esc(tw.on_deck)}` : ""}${twDetail(tw, pool) ? " · " + esc(twDetail(tw, pool)) : ""}</div>` : "";
  const twNote = tw => tw?.note ? `<div>${esc(tw.note.trim().replace(/[.\s]+$/, ""))}.</div>` : "";
  const shirtLine = day => teamDay(day)?.shirt ? `<div><b>Shirt:</b> ${esc(teamDay(day).shirt)}</div>` : "";
  const invWu = s => s.warmup ? `Warm-ups ${s.warmup_note ? esc(s.warmup_note) + " " : ""}${esc(s.warmup)}` : "";
  function sessionHeader(sid, maybeOnly) {
    const s = session(sid), tw = teamWu(sid);
    const title = sessionTitle(s) + (isFinalSess(s) && maybeOnly ? " — if they qualify" : "");
    const wu = tw ? "" : invWu(s);
    // the Riptides' own warm-up, the day's shirt and any session note sit in the header itself
    const team = twLine(tw, s.pool) + shirtLine(s.day) + twNote(tw);
    return `<header><h2>${esc(title)}</h2><div class="meta">${esc(s.pool ? s.pool + " pool" : "")}${wu ? " · " + wu : ""} · Starts ~${fmt(s.start)}</div>${team ? `<div class="team-wu">${team}</div>` : ""}</header>`;
  }

  // ---------- age groups, worked out from the host's event names (no per-meet settings) ----------
  // "Girls 11-12 200 IM" -> {sex: "G", lo: 11, hi: 12}; "Boys 10 & Under ..." -> lo 0; "... 15 & Over" -> hi 99
  function band(name) {
    const m = /^(Girls|Women|Boys|Men|Mixed)?\s*(?:(\d+)\s*&\s*(Under|Over)|(\d+)\s*-\s*(\d+)|Open)\s/i.exec(name);
    if (!m) return null;
    const sex = !m[1] || /mixed/i.test(m[1]) ? "BG" : /girls|women/i.test(m[1]) ? "G" : "B";
    if (m[2]) return /under/i.test(m[3]) ? { sex, lo: 0, hi: +m[2] } : { sex, lo: +m[2], hi: 99 };
    if (m[4]) return { sex, lo: +m[4], hi: +m[5] };
    return { sex, lo: 0, hi: 99 };
  }
  const rangeText = (lo, hi) => lo === 0 && hi === 99 ? "" : lo === 0 ? `${hi} & Under` : hi === 99 ? `${lo} & Over` : lo === hi ? `${lo}` : `${lo}-${hi}`;
  function groupAges(sessions) {   // whole group: "11 & Over", "10 & Under", or "" when every age swims
    const bs = sessions.flatMap(s => s.rows.map(r => band(r.name))).filter(Boolean);
    return bs.length ? rangeText(Math.min(...bs.map(b => b.lo)), Math.max(...bs.map(b => b.hi))) : "";
  }
  // sessions that run at the same time on the same day (one per pool) and are the same kind
  function sessionGroups(sids) {
    const ss = sids.map(session).sort((a, b) => a.start - b.start || a.id - b.id), out = [];
    for (const s of ss) {
      const g = out.find(g => g.day === s.day && g.final === isFinalSess(s) && s.start < g.end && (s.finish ?? s.start + 1) > g.start);
      if (g) { g.sessions.push(s); g.end = Math.max(g.end, s.finish ?? s.start + 1); }
      else out.push({ day: s.day, final: isFinalSess(s), start: s.start, end: s.finish ?? s.start + 1, sessions: [s] });
    }
    return out;
  }
  function swimRes(it, sw) {
    const all = resOf(sw.id, it.e.event), r = all.find(x => x.round !== "finals");
    if (!r) return "";
    const nc = newCutPills(r, all);
    return resLine(r) + (nc ? `<div class="tags">${nc}</div>` : "");
  }
  function finalRes(fi, sw) {
    const all = resOf(sw.id, fi.e.event), r = all.find(x => x.round === "finals");
    if (!r) return "";
    const nc = newCutPills(r, all);
    return resLine(r) + (nc ? `<div class="tags">${nc}</div>` : "");
  }
  function relayResLine(it) {
    const r = relayRes(it.e.event, it.rel.relay);
    if (!r) return "";
    const swam = r.legs.length ? `<div class="d">Swam: ${r.legs.map(l => esc(l.name)).join(", ")}</div>` : "";
    return resLine({ ...r, drop: null }) + swam;
  }
  function swimRow(it, sw) {
    const { en, e } = it;
    if (it.kind === "relay") {
      const legs = it.rel.legs.map(l => esc(l.name)).join(", ");
      return `<div class="row">${timeCell(it)}<div><h3>Ev ${e.event} · ${esc(shortEv(e.name))}</h3>
        <div class="d">${it.rel.legs.length ? `${esc(M.meet.team)} “${esc(it.rel.relay)}” relay` : `${esc(M.meet.team)} ${esc(it.rel.relay)} relay`} · seed <b>${esc(it.rel.seed)}</b> (${ord(it.rel.rank)} of ${it.rel.of})</div>
        ${it.rel.legs.length ? `<div class="d">${legs}</div>` : ""}${it.rel.legs.length ? `<div class="relay-note">${it.rel.coach ? COACH_NOTE : RELAY_NOTE}</div>` : ""}<div class="tags">${spotTags(it)}</div>${relayResLine(it)}</div></div>`;
    }
    if (it.kind === "final") {
      const fi = it, c = fi.cut;
      let status;
      const isProt = !!(fi.rule.protected && fi.rule.protected.ages.includes(sw.age));
      if (fi.spot.heat) status = `<span class="pill in">Made finals${fi.spot.prelim ? ` with a ${esc(fi.spot.prelim)}` : ""}</span> ${spotTags(fi)}`;
      else if (fi.spot.alternate) status = `<span class="pill alt">Alternate #${fi.spot.alternate}${fi.spot.prelim ? ` with a ${esc(fi.spot.prelim)}` : ""}</span>`;
      else if (fi.out) status = `<span class="pill out">Did not make finals</span>`;
      else if (fi.seededIn) status = en.band_rank <= fi.rule.count ? `<span class="pill in">Seeded in (${ord(en.band_rank)})</span>`
        : `<span class="pill in">Seeded into the 13-14 heat (${ord(en.protected_rank)} 13-14 after the top ${fi.rule.count})</span>`;
      else status = `<span class="pill est">Needs top ${fi.rule.count}${fi.rule.per_age ? " for age " + sw.age : ""}${isProt ? `, or a top-${fi.rule.protected.count} 13-14 after that` : ""}</span>`;
      const gap = fi.gap == null ? "" : ` · <b class="${fi.gap <= 0 ? "gap-in" : "gap-out"}">${fi.gap <= 0 ? "inside cutoff by " + Math.abs(fi.gap).toFixed(2) + " s" : "needs " + Math.abs(fi.gap).toFixed(2) + " s faster"}</b>`;
      const cutLine = fi.spot.loaded ? "" : `<div class="d">Finals cutoff`;
      const cutWhat = isProt ? "13-14 heat" : `${ord(fi.rule.count)} seed`;
      return `<div class="row ${fi.definite ? "" : "maybe soft"}">${timeCell(fi)}<div><h3>Ev ${e.event} · ${esc(shortEv(e.name))}</h3>
        ${cutLine ? cutLine + ` (${cutWhat}): <b>${esc(c.finals || "—")}</b>${c.a_final ? ` · A final: ${esc(c.a_final)}` : ""}${gap}</div>` : ""}
        <div class="tags">${status}</div>${finalRes(fi, sw)}</div></div>`;
    }
    const note = it.atNight ? `<div class="d">Seeded in the top ${e.final.entries}: swims this in the evening session (meet format, based on seed).</div>` :
      e.type === "timed_final_top_heat_at_night" ? `<div class="d">Timed final. Top ${e.final.entries} seeds swim it at night.</div>` :
      e.fast_to_slow ? `<div class="d">Swum fast to slow.${e.own_timer ? " Bring a timer and lap counter." : ""}</div>` :
      e.own_timer ? `<div class="d">Bring a timer and lap counter (meet info).</div>` :
      e.type === "timed_final" ? `<div class="d">Timed final (no evening swim).</div>` : "";
    const ci = checkinFor(it);
    return `<div class="row">${timeCell(it)}<div><h3>Ev ${e.event} · ${esc(shortEv(e.name))}</h3>
      <div class="d">Seed <b>${esc(en.seed)}</b> · seeded ${ord(en.rank)} of ${en.of}</div>${note}${swimRes(it, sw)}
      <div class="tags">${spotTags(it)}${ci ? ` <span class="pill" title="${esc(ci)}">Coach check-in if required</span>` : ""}</div>
      ${en.cuts && en.cuts.length ? `<div class="tags cuts">${cutChips(en, e)}</div>` : ""}</div></div>`;
  }

  // ---------- swimmer view ----------
  function renderSwimmer() {
    const sw = M.swimmers.find(s => s.id === state.swimmer);
    if (!sw) { $("#days").innerHTML = ""; $("#next-up").innerHTML = ""; $("#view").innerHTML = `<div class="empty">Pick a swimmer to see their events, warm-ups and estimated swim times.</div>`; return; }
    const items = swimmerItems(sw);
    const days = [...new Set(items.map(i => i.day))].sort();
    if (state.day === "results" && !R) state.day = null;
    // once the meet is over and results are in, a swimmer opens on their Results recap
    if (!days.includes(+state.day) && !["arm", "results"].includes(state.day)) state.day = R && todayISO() > M.meet.end ? "results" : pickDay(days);
    renderDayTabs(days, items.filter(i => i.definite).map(i => i.day), true);
    renderNextUp(items);

    if (state.day === "arm") return renderArm(sw, items);
    if (state.day === "results") return renderResults(sw);
    const d = +state.day, dayItems = items.filter(i => i.day === d);
    const bySess = new Map();
    for (const it of dayItems) { if (!bySess.has(it.session)) bySess.set(it.session, []); bySess.get(it.session).push(it); }
    const order = [...bySess.keys()].sort((a, b) => Math.min(...bySess.get(a).map(i => i.t)) - Math.min(...bySess.get(b).map(i => i.t)));
    let html = "";  // no check-in banner for parents: coaches do positive check-in
    for (const sid of order) {
      const list = bySess.get(sid).sort((a, b) => a.t - b.t);
      const maybeOnly = list.every(i => !i.definite);
      const isFinal = /final/i.test(session(sid).name);
      html += `<section class="block ${isFinal ? "final" : ""}">${sessionHeader(sid, maybeOnly)}${list.map(i => swimRow(i, sw)).join("")}
        ${isFinal && list.some(i => i.kind === "final" && !i.spot.loaded) ? `<div class="callout">Finals depend on prelim results. Times shown are when each finals event is expected to start.</div>` : ""}</section>`;
    }
    $("#view").innerHTML = html;
  }

  function renderArm(sw, items) {
    const rows = items.filter(i => i.kind !== "final" || i.definite).sort((a, b) => a.day - b.day || a.t - b.t);
    const any = rows.some(r => r.spot?.heat);
    const row = r => `<tr><td class="big">${r.e.event}</td><td class="big">${r.spot?.heat ?? "—"}</td><td class="big">${r.spot?.lane ?? "—"}</td><td>${esc(shortEv(r.e.name))}${r.kind === "final" ? ` <span class="pill in">Final${r.spot?.final ? " " + esc(r.spot.final) : ""}</span>` : ""}</td></tr>`;
    // one card per session ("Friday Morning Prelims", "Friday Finals"): finals reuse the prelim event
    // number, so they get their own card below the day's prelims -- and only once there's a swim in it
    const cards = [];
    for (const r of rows) {
      const title = sessionTitle(session(r.session));
      let c = cards.find(c => c.day === r.day && c.title === title);
      if (!c) cards.push(c = { day: r.day, title, start: session(r.session).start, rows: [] });
      c.rows.push(r);
    }
    cards.sort((a, b) => a.day - b.day || a.start - b.start);
    $("#view").innerHTML = `<div class="arm-title"><h2>Arm marks · ${esc(sw.name)}</h2><small>Event / heat / lane</small></div>
      ${cards.map(c => `<section class="block"><header><h2>${esc(c.title)}</h2></header>
        <table class="arm"><colgroup><col class="n"><col class="n"><col class="n"><col></colgroup>
        <tr><th>Event</th><th>Heat</th><th>Lane</th><th></th></tr>${c.rows.map(row).join("")}</table></section>`).join("")}
      ${any ? "" : `<div class="callout arm-note">Heats and lanes fill in when the host posts heat sheets.</div>`}`;
  }

  // ---------- swimmer's meet recap (Results tab) ----------
  function renderResults(sw) {
    const evs = [...new Set((R.swims || []).filter(r => r.key === sw.id).map(r => r.event))].sort((a, b) => a - b);
    const rels = (R.relays || []).filter(r => r.legs.some(l => l.name === sw.name));
    const bests = evs.map(n => ({ n, all: resOf(sw.id, n) })).map(x => ({ ...x, best: bestOf(x.all) }));
    const swum = bests.filter(x => x.best), faster = swum.filter(x => x.best.drop != null && x.best.drop < 0);
    const finals = bests.filter(x => x.all.some(r => r.round === "finals"));
    const cuts = swum.flatMap(x => (x.best.new_cuts || []).map(c => ({ c, x })));
    const stat = (n, label) => `<div class="stat"><b>${n}</b><span>${label}</span></div>`;
    let html = `<div class="arm-title"><h2>Meet recap · ${esc(sw.name)}</h2><small>Unofficial</small></div>
      <section class="block recap"><div class="stats">${stat(swum.length, swum.length === 1 ? "swim" : "swims")}${stat(faster.length, "faster than seed")}${finals.length ? stat(finals.length, finals.length === 1 ? "final" : "finals") : ""}${stat(cuts.length, cuts.length === 1 ? "new cut" : "new cuts")}</div>
      ${cuts.length ? `<ul class="newcuts">${cuts.map(({ c, x }) => `<li><span class="pill newcut">★ New ${esc(c.label)}${c.provisional ? "*" : ""} cut</span> ${esc(shortEv(ev(x.n).name))} · <b>${esc(x.best.time)}</b> <small>(cut ${esc(c.cut)})</small></li>`).join("")}</ul>` : ""}</section>`;
    html += `<section class="block">${bests.map(({ n, all, best }) => {
      const e = ev(n), en = sw.entries.find(x => x.event === n);
      const rows = [...all].sort((a, b) => (a.round === "finals") - (b.round === "finals"));
      return `<div class="row"><div class="t"><b class="rt">${best ? esc(best.time) : "—"}</b><small>${best && best.round !== "timed" ? roundName(best) : ""}</small></div><div><h3>Ev ${n} · ${esc(shortEv(e.name))}</h3>
        ${rows.map(r => resLine(r, false)).join("")}
        <div class="d">Seed <b>${esc(en?.seed || "NT")}</b>${best && best.drop != null ? ` · <b class="${best.drop < 0 ? "gap-in" : best.drop > 0 ? "gap-out" : ""}">${best.drop < 0 ? "−" : best.drop > 0 ? "+" : "±"}${Math.abs(best.drop).toFixed(2)} s</b>` : ""}</div>
        ${best ? `<div class="tags">${newCutPills(best, all)}${(best.cuts_met || []).filter(l => !(best.new_cuts || []).some(c => c.label === l)).map(l => ` <span class="pill cut">✓ ${esc(l)}</span>`).join("")}</div>` : ""}</div></div>`;
    }).join("")}
      ${rels.map(r => `<div class="row"><div class="t"><b class="rt">${r.time ? esc(r.time) : "—"}</b><small>relay</small></div><div><h3>Ev ${r.event} · ${esc(shortEv(ev(r.event)?.name || r.event_name))}</h3>
        ${resLine({ ...r, drop: null })}<div class="d">“${esc(r.relay)}” relay: ${r.legs.map(l => esc(l.name)).join(", ")}</div></div></div>`).join("")}</section>
      <div class="callout arm-note">${esc(R.note || "Unofficial — the host's results win.")}</div>`;
    $("#view").innerHTML = html;
  }

  // ---------- team view ----------
  function teamItems() {
    const all = [];
    for (const sw of M.swimmers) for (const it of swimmerItems(sw)) { it.sw = sw; all.push(it); }
    for (const rel of M.relays) if (!rel.legs.length) { const it = relayItem(rel); if (it) all.push(it); }
    return all;
  }
  function renderTeam() {
    const all = teamItems();
    // relays are shared: keep one per relay
    const seen = new Set(); const items = all.filter(i => { if (i.kind !== "relay") return true; const k = i.e.event + i.rel.relay; if (seen.has(k)) return false; seen.add(k); return true; });
    const days = [...new Set(items.map(i => i.day))].sort();
    if (!days.includes(+state.day)) state.day = pickDay(days);
    renderDayTabs(days, days, false);
    $("#next-up").innerHTML = "";
    const d = +state.day, di = items.filter(i => i.day === d);
    // Finals watch only for meets that have prelims/finals; timed-finals meets don't get the tab
    const hasFinals = Object.values(M.events).some(e => e.type === "prelim_final" && e.final);
    const tabs = [["schedule", "Schedule"], ...(hasFinals ? [["finals", "Finals watch"]] : []), ["relays", "Relays"], ...(items.some(i => i.kind === "swim" && needsCheckin(i.e)) ? [["checkin", "Possible check-ins"]] : [])];
    if (!tabs.some(([k]) => k === state.teamTab)) state.teamTab = "schedule";
    let html = `<div class="sub-tabs">${tabs.map(([k, l]) => `<button data-tt="${k}" class="${state.teamTab === k ? "on" : ""}">${l}</button>`).join("")}</div>`;

    if (state.teamTab === "schedule") {
      // which sessions the team swims in today; finals sessions count as soon as anyone has a prelim swim
      const sessOf = new Map();
      for (const it of di) { if (!sessOf.has(it.session)) sessOf.set(it.session, []); sessOf.get(it.session).push(it); }
      const groups = sessionGroups([...sessOf.keys()]);
      if (!groups.length) html += `<div class="empty">No ${esc(M.meet.team)} swims this day.</div>`;
      const evList = list => {
        const byEv = new Map();
        for (const it of list) { const k = it.e.event; if (!byEv.has(k)) byEv.set(k, []); byEv.get(k).push(it); }
        return [...byEv.entries()].sort((a, b) => a[1][0].row.start - b[1][0].row.start || a[0] - b[0]).map(([num, l]) => {  // swim order (= event order unless the host moved an event)
          const e = ev(num), row = l[0].row;
          return `<div class="team-ev"><div class="h"><b>Ev ${num} · ${esc(shortEv(e.name))}</b><span>~${fmt(row.start)} est.</span></div><ul>${
            l.sort((a, b) => (a.spot?.heat || 99) - (b.spot?.heat || 99) || (a.en?.rank || a.rel?.rank) - (b.en?.rank || b.rel?.rank)).map(i => {
              const spot = i.spot?.heat ? `H${i.spot.heat} L${i.spot.lane}${i.spot.final ? " · " + i.spot.final : ""}` : i.spot?.alternate ? `Alt #${i.spot.alternate}` : i.spot?.missing ? "not on sheet" : "";
              if (i.kind === "relay") return `<li><span>${i.rel.legs.length ? `“${esc(i.rel.relay)}” relay — ` + i.rel.legs.map(l => esc(l.name.split(" ")[0])).join(", ") + `<small class="relay-note">${i.rel.coach ? COACH_NOTE : RELAY_NOTE}</small>` : `${esc(M.meet.team)} ${esc(i.rel.relay)} relay`}</span><span class="r">${esc(i.rel.seed)} · ${ord(i.rel.rank)}${spot ? " · " + spot : ""}</span></li>`;
              if (i.kind === "final") return `<li><span>${esc(i.sw.name)} (${i.sw.age})</span><span class="r">${i.spot?.prelim ? esc(i.spot.prelim) : `prelim seed ${ord(i.en.band_rank)}`}${spot ? " · " + spot : ""}</span></li>`;
              return `<li><span>${esc(i.sw.name)} (${i.sw.age})</span><span class="r">${esc(i.en.seed)} · ${ord(i.en.rank)}/${i.en.of}${spot ? " · " + spot : ""}</span></li>`;
            }).join("")}</ul></div>`;
        }).join("");
      };
      for (const g of groups) {
        const ss = g.sessions, multi = ss.length > 1, s0 = ss[0];
        const ages = groupAges(ss);
        // finals: nobody is listed until the host's finals heat sheet is in (relays too -- lineups change)
        const posted = !g.final || ss.some(s => sessOf.get(s.id).some(i => i.spot?.loaded));
        const shown = s => sessOf.get(s.id).filter(i => !g.final || (i.spot?.loaded && (i.kind !== "final" || i.spot.heat || i.spot.alternate)));
        // warm-ups: once for the block when every pool has the same, otherwise under each pool
        const tws = ss.map(s => teamWu(s.id)), key = w => w ? JSON.stringify({ ...w, source: 0 }) : "";
        const sameWu = tws.every(w => key(w) === key(tws[0]));
        const sameStart = ss.every(s => s.start === s0.start);
        const head = `${sameWu ? twLine(tws[0], multi ? null : s0.pool) : ""}${shirtLine(g.day)}${sameWu ? twNote(tws[0]) : ""}`;
        const inv = !tws[0] && sameWu ? invWu(s0) : "";
        const meta = [esc(multi ? ss.map(s => s.pool).filter(Boolean).join(" & ") + " pools" : (s0.pool ? s0.pool + " pool" : "")),
          inv, sameStart ? `Starts ~${fmt(s0.start)}` : ""].filter(Boolean).join(" · ");  // inv is already escaped
        html += `<section class="block ${g.final ? "final" : ""}"><header><h2>${esc(sessionTitle(s0))}${ages ? ` · ${esc(ages)}` : ""}</h2><div class="meta">${meta}</div>${head ? `<div class="team-wu">${head}</div>` : ""}</header>`;
        if (!posted) html += `<div class="callout">Finals information will be posted after the prelim sessions have concluded.</div>`;
        else if (!multi) html += evList(shown(s0));
        else for (const s of ss) {
          const l = shown(s); if (!l.length) continue;
          const tw = teamWu(s.id);
          const sub = [!sameWu ? (tw ? `Riptides warm-up ${esc(tw.warmup)}${tw.on_deck ? ` · on deck by ${esc(tw.on_deck)}` : ""}${twDetail(tw, s.pool) ? " · " + esc(twDetail(tw, s.pool)) : ""}` : invWu(s)) : "", !sameStart ? `Starts ~${fmt(s.start)}` : ""].filter(Boolean).join(" · ");
          html += `<div class="pool-h"><b>${esc(s.pool || "Pool")} Pool</b>${sub ? `<small>${sub}</small>` : ""}</div>${evList(l)}`;
        }
        html += `</section>`;
      }
    }

    if (state.teamTab === "finals") {
      const fin = di.filter(i => i.kind === "final");
      const made = fin.filter(i => i.spot.heat), alts = fin.filter(i => i.spot.alternate);
      const pending = fin.filter(i => !i.spot.loaded);
      const seeded = pending.filter(i => i.seededIn).sort((a, b) => a.e.event - b.e.event);
      const bubble = pending.filter(i => !i.seededIn && i.gap != null && i.gap > 0 && i.gap <= Math.max(1.0, secs(i.cut.finals) * 0.03)).sort((a, b) => a.gap - b.gap);
      const list = (title, arr, fn) => arr.length ? `<section class="block final"><header><h2>${title}</h2><div class="meta">${arr.length}</div></header><div class="team-ev"><ul>${arr.map(fn).join("")}</ul></div></section>` : "";
      html += list("Made finals", made, i => `<li><span>${esc(i.sw.name)} — Ev ${i.e.event} ${esc(shortEv(i.e.name))}</span><span class="r">H${i.spot.heat} L${i.spot.lane}${i.spot.final ? " · " + i.spot.final : ""} · ~${fmt(i.t)}</span></li>`);
      html += list("Alternates", alts, i => `<li><span>${esc(i.sw.name)} — Ev ${i.e.event}</span><span class="r">Alt #${i.spot.alternate}</span></li>`);
      html += list("Seeded inside the finals cutoff", seeded, i => `<li><span>${esc(i.sw.name)} — Ev ${i.e.event} ${esc(shortEv(i.e.name))}</span><span class="r">${esc(i.en.seed)} · ${i.en.band_rank <= i.rule.count ? `${ord(i.en.band_rank)} of ${i.rule.count}` : `13-14 heat (${ord(i.en.protected_rank)})`}</span></li>`);
      html += list("Within reach (≤3% off the cutoff)", bubble, i => `<li><span>${esc(i.sw.name)} — Ev ${i.e.event} ${esc(shortEv(i.e.name))}</span><span class="r">${esc(i.en.seed)} · needs ${i.gap.toFixed(2)} s faster</span></li>`);
      if (!fin.length) html += `<div class="empty">No prelim/final events for ${esc(M.meet.team)} this day.</div>`;
    }

    if (state.teamTab === "relays") {
      const rs = di.filter(i => i.kind === "relay").sort((a, b) => a.t - b.t);
      html += rs.length ? `<section class="block">${rs.map(i => swimRow(i)).join("")}</section>` : `<div class="empty">No relays this day.</div>`;
    }

    if (state.teamTab === "checkin") {
      const by = new Map();
      for (const i of di) { if (i.kind !== "swim" || !needsCheckin(i.e)) continue; if (!by.has(i.sw.id)) by.set(i.sw.id, { sw: i.sw, evs: [] }); by.get(i.sw.id).evs.push(i.e.event); }
      const rows = [...by.values()].sort((a, b) => a.sw.sort.localeCompare(b.sw.sort));
      if (!rows.length) html += `<div class="empty">No ${esc(M.meet.team)} swims need positive check-in this day.</div>`;
      else html += `<div class="status">${esc(M.meet.checkin[String(d)] || "")} · ${rows.length} swimmers${M.checkin_note ? " · " + esc(M.checkin_note) : ""}</div>
        <section class="block"><table class="arm"><tr><th>Swimmer</th><th>Age</th><th>Events</th></tr>
        ${rows.map(r => `<tr><td>${esc(r.sw.sort)}</td><td>${r.sw.age}</td><td>${r.evs.sort((a, b) => a - b).join(", ")}</td></tr>`).join("")}</table></section>`;
    }
    $("#view").innerHTML = html;
    $("#view").querySelectorAll("[data-tt]").forEach(b => b.onclick = () => { state.teamTab = b.dataset.tt; save(); render(); });
  }

  // ---------- shared chrome ----------
  function todayISO() { const n = new Date(); return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, "0")}-${String(n.getDate()).padStart(2, "0")}`; }
  function pickDay(days) { const t = todayISO(); const td = days.find(d => dayCfg(d).date === t); return td ?? days[0]; }
  function renderDayTabs(days, dotDays, withArm) {
    const t = todayISO();
    $("#days").innerHTML = days.map(d => { const c = dayCfg(d); return `<button data-day="${d}" class="${+state.day === d ? "on" : ""}"><b>${esc(c.label)}${dotDays.includes(d) ? '<i class="dot"></i>' : ""}</b><span>${c.date === t ? "Today" : esc(new Date(c.date + "T12:00").toLocaleDateString(undefined, { month: "short", day: "numeric" }))}</span></button>`; }).join("")
      + (withArm ? `<button data-day="arm" class="${state.day === "arm" ? "on" : ""}"><b>Arm marks</b><span>Ev / Ht / Ln</span></button>` : "")
      + (withArm && R ? `<button data-day="results" class="${state.day === "results" ? "on" : ""}"><b>Results</b><span>Meet recap</span></button>` : "");
    $("#days").querySelectorAll("button").forEach(b => b.onclick = () => { state.day = ["arm", "results"].includes(b.dataset.day) ? b.dataset.day : +b.dataset.day; save(); render(); });
  }
  function renderNextUp(items) {
    const now = new Date(), t = todayISO(), nowM = now.getHours() * 60 + now.getMinutes();
    const pts = [];
    for (const i of items.filter(i => i.definite)) {
      const s = session(i.session), date = dayCfg(i.day).date;
      const tw = teamWu(i.session);
      if (tw) pts.push({ date, m: minsOf(tw.on_deck || tw.warmup), day: i.day,
        label: (tw.on_deck ? `On deck · Riptides warm-up ${tw.warmup}` : "Riptides warm-up") + (twDetail(tw) ? ` · ${twDetail(tw)}` : "") });
      else if (s.warmup) pts.push({ date, m: minsOf(s.warmup), label: `Warm-ups${s.warmup_note ? " (" + s.warmup_note + ")" : ""}`, day: i.day });
      pts.push({ date, m: i.t, label: `Ev ${i.e.event} ${shortEv(i.e.name)}${i.real ? "" : " (event start, est.)"}`, day: i.day });
    }
    const up = pts.filter(p => p.date > t || (p.date === t && p.m >= nowM - 5)).sort((a, b) => a.date.localeCompare(b.date) || a.m - b.m)[0];
    if (!up) { $("#next-up").innerHTML = ""; return; }
    const days = Math.round((new Date(up.date + "T00:00") - new Date(t + "T00:00")) / 864e5);
    const when = days === 0 ? (up.m - nowM > 0 ? `in ${Math.floor((up.m - nowM) / 60) ? Math.floor((up.m - nowM) / 60) + " h " : ""}${(up.m - nowM) % 60} min` : "now") : days === 1 ? "tomorrow" : `in ${days} days`;
    $("#next-up").innerHTML = `<div class="next"><small>Next up · ${esc(when)}</small><b>${esc(dayCfg(up.day).label)} ${fmt(up.m)}</b> — ${esc(up.label)}</div>`;
  }
  let renderNotes = () => { };
  function minsOf(s) { const m = /(\d{1,2}):(\d{2})\s*([AP]M)/i.exec(s); if (!m) return null; return (+m[1] % 12 + (m[3].toUpperCase() === "PM" ? 12 : 0)) * 60 + +m[2]; }

  function renderStatus() {
    const sheets = H?.sheets || [];
    // the tag sits in the top banner after the pool link; the list of sheets lives under Good to know (coach, 2026-12-04)
    $("#status-tag").innerHTML = sheets.length
      ? `· Updated ${esc(new Date(H.updated).toLocaleString(undefined, { weekday: "short", hour: "numeric", minute: "2-digit" }))}`
      : `· Estimated times`;
    $("#sheets-info").innerHTML = sheets.length
      ? `<b>Heat sheets in:</b> ${[...new Set(sheets.map(s => s.label))].map(esc).join(" · ")}`
      : `Heats and lanes appear when the host posts heat sheets.`;
    if (R) $("#sheets-info").innerHTML += `<br><b>Results in</b> (host's results, unofficial).`;
  }
  function render() {
    document.querySelectorAll(".mode button").forEach(b => b.classList.toggle("on", b.dataset.mode === state.mode));
    $("#swimmer-pick").style.display = state.mode === "swimmer" ? "" : "none";
    renderStatus();
    state.mode === "swimmer" ? renderSwimmer() : renderTeam();
  }
  function save() {
    const h = state.mode === "team" ? `team&day=${state.day}` : `swimmer=${encodeURIComponent(state.swimmer)}&day=${state.day}`;
    history.replaceState(null, "", "#" + h);
    if (state.swimmer) store.set("vabr-swimmer", state.swimmer);
  }
  function readHash() {
    const p = new URLSearchParams(location.hash.slice(1));
    if (p.has("team")) state.mode = "team";
    if (p.get("swimmer")) state.swimmer = p.get("swimmer");
    if (p.get("day")) state.day = ["arm", "results"].includes(p.get("day")) ? p.get("day") : +p.get("day");
  }

  async function getJSON(url) { const r = await fetch(url + (url.includes("?") ? "&" : "?") + "v=" + Date.now(), { cache: "no-store" }); if (!r.ok) throw new Error(r.status); return r.json(); }

  async function init() {
    const idx = await getJSON("meets/index.json");
    const ready = (idx.meets || []).filter(m => m.ready).sort((a, b) => a.start.localeCompare(b.start));
    if (!ready.length) throw new Error("no meets yet");
    const today = todayISO();
    const asked = new URLSearchParams(location.search).get("meet");
    const slug = (ready.find(m => m.slug === asked) || ready.find(m => m.end >= today) || ready[ready.length - 1]).slug;
    const others = ready.filter(m => m.slug !== slug);
    $("#other-meets").innerHTML = others.length ? `<h3>Other meets</h3><ul>${others.slice().reverse().map(m => `<li><a href="?meet=${encodeURIComponent(m.slug)}">${esc(m.title)}</a> · ${esc(m.dates)}</li>`).join("")}</ul>` : "";
    M = await getJSON(`meets/${slug}/meet.json`);
    try { H = await getJSON(`meets/${slug}/heats.json`); } catch { H = null; }
    try { TW = await getJSON(`meets/${slug}/team-warmups.json`); } catch { TW = null; }
    try { RC = await getJSON(`meets/${slug}/relay-changes.json`); } catch { RC = null; }
    try { R = await getJSON(`meets/${slug}/results.json`); } catch { R = null; }
    applyRelayChanges();
    const m = M.meet;
    document.title = `VABR Riptides · Pool Deck · ${m.title}`;
    $("#meet-title").textContent = m.title;
    $("#meet-sub").innerHTML = `${esc(m.dates)}${m.course ? " · " + esc(m.course) : ""}${m.venue ? ` · <a href="https://maps.google.com/?q=${encodeURIComponent(m.venue + ", " + m.address)}" target="_blank" rel="noopener">${esc(m.venue)}</a>` : ""} <span id="status-tag"></span>`;
    const stdNote = (M.standards || []).length ? [`Cut tags compare each seed time with: ${M.standards.map(x => `${x.label} = ${x.name}${x.provisional ? "*" : ""}`).join("; ")}.${M.standards.some(x => x.provisional) ? " *" + M.standards.filter(x => x.provisional).map(x => x.note).join(" ") : ""}`] : [];
    renderNotes = () => { $("#notes").innerHTML = [...(m.notes || []), ...stdNote].map(n => `<li>${esc(n)}</li>`).join("") + (m.has_invite ? "" : `<li>Waiting for the meet invite: warm-up times are approximate (1 hour before each session).</li>`); };
    renderNotes();
    $("#build-info").textContent = `Built from the host's timeline and psych sheet (${M.host_meet_name}) on ${new Date(M.generated).toLocaleDateString()}. Unofficial — the host's heat sheets and announcements win.`;
    const sel = $("#swimmer");
    sel.innerHTML += M.swimmers.map(s => `<option value="${esc(s.id)}">${esc(s.sort)} — ${s.age}</option>`).join("");
    state.swimmer = store.get("vabr-swimmer") || "";
    readHash();
    if (!M.swimmers.some(s => s.id === state.swimmer)) state.swimmer = "";
    sel.value = state.swimmer;
    sel.onchange = () => { state.swimmer = sel.value; state.day = null; save(); render(); };
    document.querySelectorAll(".mode button").forEach(b => b.onclick = () => { state.mode = b.dataset.mode; state.day = null; save(); render(); });
    render();
    const poll = async () => {
      try { const n = await getJSON(`meets/${slug}/heats.json`); if (JSON.stringify(n) !== JSON.stringify(H)) { H = n; render(); } } catch { }
      try { const n = await getJSON(`meets/${slug}/team-warmups.json`); if (JSON.stringify(n) !== JSON.stringify(TW)) { TW = n; renderNotes(); render(); } } catch { }
      let n = null; try { n = await getJSON(`meets/${slug}/relay-changes.json`); } catch { }
      if (JSON.stringify(n) !== JSON.stringify(RC)) { RC = n; applyRelayChanges(); render(); }
      let r = null; try { r = await getJSON(`meets/${slug}/results.json`); } catch { }
      if (JSON.stringify(r) !== JSON.stringify(R)) { R = r; render(); }
    };
    setInterval(() => { if (!document.hidden) poll(); }, 120000);      // no network while the page is hidden
    setInterval(() => { if (!document.hidden) render(); }, 60000);     // Next up / "Today" follow the clock (no network)
    document.addEventListener("visibilitychange", () => { if (!document.hidden) { render(); poll(); } });
  }
  init().catch(err => { $("#view").innerHTML = `<div class="empty">Couldn't load meet data (${esc(err.message)}).</div>`; });
})();
