// にほんごクイズ：ルーム対戦サーバー
// Cloudflare Workers + Durable Object（1部屋 = 1オブジェクト、WebSocketで全員に配信）
import { makeQs, LIMIT, MAXP, AV, LVS, points } from "./public/qdata.js";

const CODE = /^\d{5}$/;
const REVEAL_MS = 6000;   // 答え合わせ画面を見せる時間

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    if (url.pathname === "/ws") {
      if (req.headers.get("Upgrade") !== "websocket") return new Response("Expected WebSocket", { status: 426 });
      const code = url.searchParams.get("room") || "";
      if (!CODE.test(code)) return new Response("bad room", { status: 400 });
      return env.ROOM.get(env.ROOM.idFromName(code)).fetch(req);
    }
    if (url.pathname === "/api/solo" || url.pathname === "/api/rank") {
      return env.BOARD.get(env.BOARD.idFromName("global")).fetch(req);
    }
    return env.ASSETS.fetch(req);
  },
};

const cleanName = s => String(s || "").replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, "").replace(/\s+/g, " ").trim().slice(0, 16);

export class Room {
  constructor(state, env) {
    this.state = state;
    this.reset();
  }
  reset() {
    clearTimeout(this.timer);
    this.players = new Map();   // pid -> {id,name,av,score,streak,ws}
    this.owner = null;
    this.lv = "g8";
    this.phase = "lobby";       // lobby | q | rev | end
    this.qs = [];
    this.qi = -1;
    this.answers = new Map();
    this.claimed = false;
    this.timer = null;
  }
  online() { return [...this.players.values()].filter(p => p.ws); }
  send(ws, m) { try { ws.send(JSON.stringify(m)); } catch (e) {} }
  all(m) { const s = JSON.stringify(m); for (const p of this.online()) { try { p.ws.send(s); } catch (e) {} } }

  async fetch(req) {
    const code = new URL(req.url).searchParams.get("room");
    const [client, server] = Object.values(new WebSocketPair());
    server.accept();
    let pid = null;
    server.addEventListener("message", e => {
      let m; try { m = JSON.parse(e.data); } catch (_) { return; }
      if (!m || typeof m !== "object") return;
      if (m.t === "join") { const r = this.join(server, m, code); if (r) pid = r; return; }
      if (pid && this.players.get(pid)?.ws === server) this.onMsg(pid, m);
    });
    const gone = () => { if (pid) this.leave(pid, server); };
    server.addEventListener("close", gone);
    server.addEventListener("error", gone);
    return new Response(null, { status: 101, webSocket: client });
  }

  join(ws, m, code) {
    const pid = typeof m.pid === "string" && /^[a-z0-9]{8,40}$/i.test(m.pid) ? m.pid : null;
    const name = cleanName(m.name);
    const av = AV.includes(m.av) ? m.av : AV[0];
    if (!pid || !name) { this.send(ws, { t: "err", e: "bad" }); return null; }
    const on = this.online().length;
    if (m.create) {
      if (on > 0) { this.send(ws, { t: "err", e: "taken" }); return null; }
      this.reset();
      this.claimed = true;
    } else if (!this.claimed || (on === 0 && !this.players.has(pid))) {
      // 誰もいない部屋には入れない（作った人が全員抜けた部屋も含む）
      this.send(ws, { t: "err", e: "notfound" }); return null;
    }
    let p = this.players.get(pid);
    if (p) {
      if (p.ws && p.ws !== ws) { try { p.ws.close(1000, "replaced"); } catch (e) {} }
      p.ws = ws; p.name = name; p.av = av;
    } else {
      if (on >= MAXP) { this.send(ws, { t: "err", e: "full" }); return null; }
      p = { id: pid, pub: crypto.randomUUID().slice(0, 8), name, av, score: 0, streak: 0, ws };
      this.players.set(pid, p);
    }
    if (!this.owner || !this.players.get(this.owner)?.ws) this.owner = pid;
    this.send(ws, { t: "hello", you: p.pub, code });
    this.lobby();
    if (this.phase === "q") this.sendQ(p);
    if (this.phase === "end") this.sendEnd(p);
    return pid;
  }

  leave(pid, ws) {
    const p = this.players.get(pid);
    if (!p || p.ws !== ws) return;
    p.ws = null;
    // ゲーム前なら名簿から消す。ゲーム中は点数を残して再接続を待つ
    if (this.phase === "lobby") this.players.delete(pid);
    if (this.owner === pid) this.owner = this.online()[0]?.id || null;
    if (!this.online().length) { clearTimeout(this.timer); this.phase = "lobby"; this.players.clear(); return; }
    this.lobby();
    if (this.phase === "q") this.checkAll();
  }

  onMsg(pid, m) {
    const isOwner = pid === this.owner;
    if (m.t === "lv" && isOwner && this.phase === "lobby" && LVS.some(l => l.id === m.lv)) { this.lv = m.lv; this.lobby(); }
    else if (m.t === "start" && isOwner && (this.phase === "lobby" || this.phase === "end")) this.begin();
    else if (m.t === "tolobby" && isOwner && this.phase === "end") { this.phase = "lobby"; for (const [id, p] of this.players) if (!p.ws) this.players.delete(id); this.lobby(); }
    else if (m.t === "ans" && this.phase === "q" && m.qi === this.qi && !this.answers.has(pid) && Number.isInteger(m.i) && m.i >= 0 && m.i < 4) {
      this.answers.set(pid, { i: m.i, at: Date.now() });
      this.all({ t: "cnt", n: this.answers.size, of: this.online().length });
      this.checkAll();
    }
  }

  // 部屋の様子（名簿・ホスト・レベル・状態）を全員に送る
  lobby() {
    this.all({
      t: "lobby", phase: this.phase, owner: this.players.get(this.owner)?.pub || null, lv: this.lv, max: MAXP,
      players: this.online().map(p => ({ id: p.pub, name: p.name, av: p.av })),
    });
  }

  begin() {
    for (const [id, p] of this.players) { if (!p.ws) this.players.delete(id); else { p.score = 0; p.streak = 0; } }
    this.qs = makeQs(this.lv);
    this.qi = -1;
    this.next();
  }

  next() {
    clearTimeout(this.timer);
    this.qi++;
    if (this.qi >= this.qs.length) return this.finish();
    this.phase = "q";
    this.answers = new Map();
    this.qStart = Date.now();
    this.lobby();
    for (const p of this.online()) this.sendQ(p);
    this.timer = setTimeout(() => this.reveal(), LIMIT * 1000 + 500);
  }

  sendQ(p) {
    this.send(p.ws, {
      t: "q", qi: this.qi, n: this.qs.length, q: this.qs[this.qi].q,
      left: Math.max(0, LIMIT * 1000 - (Date.now() - this.qStart)), done: this.answers.has(p.id),
    });
  }

  checkAll() {
    const on = this.online();
    if (on.length && on.every(p => this.answers.has(p.id))) { clearTimeout(this.timer); this.timer = setTimeout(() => this.reveal(), 400); }
  }

  ranking() {
    return [...this.players.values()].sort((a, b) => b.score - a.score);
  }
  top5(rows) { return rows.slice(0, 5).map(p => ({ id: p.pub, name: p.name, av: p.av, score: p.score })); }

  reveal() {
    if (this.phase !== "q") return;
    clearTimeout(this.timer);
    this.phase = "rev";
    const cur = this.qs[this.qi], counts = [0, 0, 0, 0], res = new Map();
    for (const p of this.players.values()) {
      const a = this.answers.get(p.id);
      if (a) counts[a.i]++;
      const ok = !!a && a.i === cur.a;
      let gain = 0;
      if (ok) { p.streak++; gain = points((a.at - this.qStart) / 1000, p.streak); p.score += gain; }
      else p.streak = 0;
      res.set(p.id, { ok, gain, answered: !!a });
    }
    const rows = this.ranking(), top = this.top5(rows), last = this.qi >= this.qs.length - 1;
    rows.forEach((p, i) => {
      if (!p.ws) return;
      this.send(p.ws, { t: "rev", qi: this.qi, n: this.qs.length, a: cur.a, counts, ...res.get(p.id), streak: p.streak, score: p.score, rank: i + 1, total: rows.length, top5: top, ja: cur.ja, mean: cur.mean, last });
    });
    this.timer = setTimeout(() => this.next(), REVEAL_MS);
  }

  finish() {
    this.phase = "end";
    this.lobby();
    for (const p of this.online()) this.sendEnd(p);
  }
  sendEnd(p) {
    const rows = this.ranking();
    this.send(p.ws, { t: "end", top5: this.top5(rows), rank: rows.indexOf(p) + 1, total: rows.length, score: p.score });
  }
}

// ===== 個人ランキング（一人用の記録）。1つのDurable Objectに全員分をSQLiteで保存 =====
// 全期間：players テーブル / 今週：weekly テーブル（月曜0時・カンボジア時間で切り替わる）
const json = (o, st = 200) => new Response(JSON.stringify(o), { status: st, headers: { "content-type": "application/json", "cache-control": "no-store" } });
const dayNo = t => Math.floor((t + 7 * 3600e3) / 86400e3);      // カンボジア時間（UTC+7）の日付番号
const weekNo = t => Math.floor((dayNo(t) + 3) / 7);              // 月曜はじまりの週番号
const cleanCls = s => String(s || "").toUpperCase().replace(/[^A-Z0-9-]/g, "").slice(0, 8);
// 種類ごとの「値」の計算式と、使えるテーブル
const KINDS = {
  plays:   { v: "plays", week: true },
  correct: { v: "correct", week: true },
  best_g8: { v: "best_g8", week: true }, best_g9: { v: "best_g9", week: true }, best_g11: { v: "best_g11", week: true },
  overcome:{ v: "overcome", week: true },
  acc:     { v: "ROUND(correct * 100.0 / (plays * 10), 1)", where: "plays >= 10", week: false },
  streak:  { v: "streak", where: "last_day >= :yday", week: false },
};

export class Board {
  constructor(state, env) {
    this.sql = state.storage.sql;
    this.sql.exec(`CREATE TABLE IF NOT EXISTS players (
      pid TEXT PRIMARY KEY, name TEXT, av TEXT,
      plays INTEGER DEFAULT 0, correct INTEGER DEFAULT 0,
      best_g8 INTEGER DEFAULT 0, best_g9 INTEGER DEFAULT 0, best_g11 INTEGER DEFAULT 0,
      streak INTEGER DEFAULT 0, last_day INTEGER DEFAULT 0, last_at INTEGER DEFAULT 0)`);
    for (const c of ["cls TEXT DEFAULT ''", "overcome INTEGER DEFAULT 0"]) { try { this.sql.exec(`ALTER TABLE players ADD COLUMN ${c}`); } catch (e) {} }
    this.sql.exec(`CREATE TABLE IF NOT EXISTS weekly (
      pid TEXT, wk INTEGER, name TEXT, av TEXT, cls TEXT DEFAULT '',
      plays INTEGER DEFAULT 0, correct INTEGER DEFAULT 0, overcome INTEGER DEFAULT 0,
      best_g8 INTEGER DEFAULT 0, best_g9 INTEGER DEFAULT 0, best_g11 INTEGER DEFAULT 0,
      PRIMARY KEY (pid, wk))`);
  }
  one(q, ...a) { return [...this.sql.exec(q, ...a)][0]; }
  all(q, ...a) { return [...this.sql.exec(q, ...a)]; }

  async fetch(req) {
    const url = new URL(req.url);
    if (url.pathname === "/api/solo" && req.method === "POST") return this.submit(req);
    if (url.pathname === "/api/rank") return this.rank(url);
    return json({ e: "notfound" }, 404);
  }

  async submit(req) {
    let b; try { b = await req.json(); } catch (e) { return json({ e: "bad" }, 400); }
    const pid = typeof b.pid === "string" && /^[a-z0-9]{8,40}$/i.test(b.pid) ? b.pid : null;
    const name = cleanName(b.name), av = AV.includes(b.av) ? b.av : AV[0], cls = cleanCls(b.cls);
    const lv = LVS.some(l => l.id === b.lv) ? b.lv : null;
    const correct = Number.isInteger(b.correct) ? b.correct : -1, score = Number.isInteger(b.score) ? b.score : -1;
    const over = Number.isInteger(b.overcome) ? b.overcome : 0;
    // ありえない記録は受け付けない（10問・1問最大1500点）
    if (!pid || !name || !lv || correct < 0 || correct > 10 || score < 0 || score > correct * 1500 || over < 0 || over > correct) return json({ e: "bad" }, 400);
    const now = Date.now(), today = dayNo(now), wk = weekNo(now), col = "best_" + lv;
    const row = this.one("SELECT * FROM players WHERE pid = ?", pid);
    if (row && now - row.last_at < 8000) return json({ e: "fast" }, 429);
    const streak = !row ? 1 : row.last_day === today ? row.streak : row.last_day === today - 1 ? row.streak + 1 : 1;
    if (!row) this.sql.exec(`INSERT INTO players (pid,name,av,cls,plays,correct,overcome,${col},streak,last_day,last_at) VALUES (?,?,?,?,1,?,?,?,?,?,?)`, pid, name, av, cls, correct, over, score, streak, today, now);
    else this.sql.exec(`UPDATE players SET name=?, av=?, cls=?, plays=plays+1, correct=correct+?, overcome=overcome+?, ${col}=MAX(${col}, ?), streak=?, last_day=?, last_at=? WHERE pid=?`, name, av, cls, correct, over, score, streak, today, now, pid);
    this.sql.exec(`INSERT INTO weekly (pid,wk,name,av,cls,plays,correct,overcome,${col}) VALUES (?,?,?,?,?,1,?,?,?)
      ON CONFLICT(pid,wk) DO UPDATE SET name=excluded.name, av=excluded.av, cls=excluded.cls, plays=plays+1, correct=correct+excluded.correct, overcome=overcome+excluded.overcome, ${col}=MAX(${col}, excluded.${col})`,
      pid, wk, name, av, cls, correct, over, score);
    const me = this.one("SELECT plays FROM players WHERE pid = ?", pid);
    return json({ ok: true, plays: me.plays });
  }

  rank(url) {
    const type = url.searchParams.get("type") || "plays", pid = url.searchParams.get("pid") || "";
    const now = Date.now(), wk = weekNo(now), yday = dayNo(now) - 1;
    let week = url.searchParams.get("period") === "week";
    if (type === "class") {
      const tbl = week ? "weekly" : "players", w = week ? `AND wk = ${wk}` : "";
      const top = this.all(`SELECT cls, SUM(correct) AS v, COUNT(*) AS n FROM ${tbl} WHERE cls <> '' ${w} GROUP BY cls HAVING v > 0 ORDER BY v DESC LIMIT 20`);
      const mine = this.one("SELECT cls FROM players WHERE pid = ?", pid);
      const myCls = mine && mine.cls || "";
      let me = null;
      if (myCls) {
        const mv = this.one(`SELECT SUM(correct) AS v, COUNT(*) AS n FROM ${tbl} WHERE cls = ? ${w}`, myCls);
        if (mv && mv.v > 0) {
          const above = this.one(`SELECT COUNT(*) AS n FROM (SELECT cls, SUM(correct) AS v FROM ${tbl} WHERE cls <> '' ${w} GROUP BY cls) WHERE v > ?`, mv.v).n;
          me = { rank: above + 1, v: mv.v, name: myCls };
        }
      }
      const total = this.one(`SELECT COUNT(*) AS n FROM (SELECT cls FROM ${tbl} WHERE cls <> '' ${w} GROUP BY cls HAVING SUM(correct) > 0)`).n;
      return json({ type, week, top: top.map(r => ({ name: r.cls, n: r.n, v: r.v, me: r.cls === myCls })), me, total });
    }
    const K = KINDS[type]; if (!K) return json({ e: "bad" }, 400);
    if (!K.week) week = false;
    const tbl = week ? "weekly" : "players";
    const conds = [`(${K.v}) > 0`]; if (week) conds.push(`wk = ${wk}`); if (K.where) conds.push(K.where.replace(":yday", String(yday)));
    const where = conds.join(" AND ");
    const top = this.all(`SELECT pid, name, av, (${K.v}) AS v FROM ${tbl} WHERE ${where} ORDER BY v DESC, plays DESC LIMIT 20`)
      .map(r => ({ name: r.name, av: r.av, v: r.v, me: r.pid === pid }));
    const mr = this.one(`SELECT (${K.v}) AS v FROM ${tbl} WHERE pid = ? AND ${where}`, pid);
    const me = mr ? { rank: this.one(`SELECT COUNT(*) AS n FROM ${tbl} WHERE ${where} AND (${K.v}) > ?`, mr.v).n + 1, v: mr.v } : null;
    const total = this.one(`SELECT COUNT(*) AS n FROM ${tbl} WHERE ${where}`).n;
    return json({ type, week, top, me, total });
  }
}
