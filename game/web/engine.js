/* 专项D「双槌节奏挑战」判定引擎 —— 纯逻辑，浏览器 / Node 都能跑。
 *
 * 和 Python 版 engine.py + charts.py 一一对应：同一张谱、同一套判定参数、同一套口径。
 *   浏览器：<script src="engine.js">  →  window.RhythmEngine
 *   Node  ：require('./engine.js')   →  无头自测（d_check_web.js）
 *
 * 判定口径：
 *   |Δt| ≤ 60 ms            → Perfect
 *   60 < |Δt| ≤ 120 ms      → Good
 *   手对了但 120 < |Δt| ≤ 200 → Miss「偏差过大」
 *   用另一只手              → Miss「错手」（时间再准也是 Miss）
 *   |Δt| > 120 ms 没敲      → Miss「漏击」
 *   什么都没对上            → 空击（只统计）
 *   Δt = 收到击打的时刻 −（谱面时刻 + 延迟补偿）
 */
(function (root) {
  'use strict';

  var PERFECT_MS = 60;
  var GOOD_MS = 120;
  var WRONG_MS = 200;
  var LATENCY_MS = 35;
  var HAND_NAME = { 1: 'L', 2: 'R' };

  /* ---------------- 谱面（和 charts.py 的 BARS_60 / BARS_90 一字不差） ---------------- */
  var BARS_60 = [
    '........',
    'L...R...',
    'L...R...',
    'L.R.L.R.',
    'L.R.L.R.',
    'LLLL....',
    'RRRR....',
    'L...R...',
    'P...P...',
    'L.R.P.R.',
    'P.....P.'
  ];
  var BARS_90 = [
    'L..R..L.',
    'L..R..L.',
    'L.R.L.R.',
    'L.R.L.R.',
    'LLL.....',
    'RRR.....',
    'P..P..P.',
    'L.R.P.R.',
    'LLLL....',
    'RRRR....',
    'L.R.L.R.',
    'P...P...'
  ];

  function buildChart(def) {
    var step = 60000 / def.bpm / 2;          // 一个八分格多少毫秒
    var notes = [];
    var idx = 0;
    for (var b = 0; b < def.bars.length; b++) {
      var row = def.bars[b].replace(/ /g, '');
      if (row.length !== 8) throw new Error('第 ' + (b + 1) + ' 小节长度不是 8：' + row);
      for (var k = 0; k < row.length; k++) {
        var ch = row[k];
        var t = (b * 8 + k) * step;
        if (ch === 'L' || ch === 'R') {
          notes.push({ idx: idx++, t: t, hand: ch === 'L' ? 1 : 2,
                       judged: false, result: '', reason: '', tHit: null, delta: null });
        } else if (ch === 'P') {
          notes.push({ idx: idx++, t: t, hand: 1,
                       judged: false, result: '', reason: '', tHit: null, delta: null });
          notes.push({ idx: idx++, t: t, hand: 2,
                       judged: false, result: '', reason: '', tHit: null, delta: null });
        } else if (ch !== '.') {
          throw new Error('不认识的记号 ' + ch);
        }
      }
    }
    var beat = 60000 / def.bpm;
    var last = notes.length ? notes[notes.length - 1].t : 0;
    return {
      tag: def.tag, name: def.name, bpm: def.bpm, bars: def.bars,
      beat: beat, notes: notes, total: last + 4 * beat
    };
  }

  var CHARTS = [
    buildChart({ tag: '60', name: '练习曲 · 60 BPM', bpm: 60, bars: BARS_60 }),
    buildChart({ tag: '90', name: '进阶曲 · 90 BPM', bpm: 90, bars: BARS_90 })
  ];

  /* 谱面体检：数出「齐敲 / 左右交替 / 单手连敲」各几处（同 charts.py features()） */
  function features(chart) {
    var beat = chart.beat;
    var groups = [];
    for (var i = 0; i < chart.notes.length; i++) {
      var n = chart.notes[i];
      if (groups.length && Math.abs(groups[groups.length - 1].t - n.t) < 1.0) {
        groups[groups.length - 1].hand = 0;        // 同一时刻两只手 → 齐敲
      } else {
        groups.push({ t: n.t, hand: n.hand });
      }
    }
    var both = groups.filter(function (g) { return g.hand === 0; }).length;
    var alt = 0;
    for (var j = 1; j < groups.length; j++) {
      var a = groups[j - 1], b = groups[j];
      if (a.hand !== 0 && b.hand !== 0 && a.hand !== b.hand && (b.t - a.t) <= 2 * beat) alt++;
    }
    var roll = 0, rollRuns = [], run = 0;
    for (var q = 0; q < groups.length; q++) {
      var g = groups[q];
      if (g.hand !== 0 && q > 0 && groups[q - 1].hand === g.hand &&
          (g.t - groups[q - 1].t) <= 0.6 * beat) {
        run++;
      } else {
        if (run >= 2) { roll++; rollRuns.push(run + 1); }
        run = 0;
      }
    }
    if (run >= 2) { roll++; rollRuns.push(run + 1); }
    var L = chart.notes.filter(function (n) { return n.hand === 1; }).length;
    return {
      notes: chart.notes.length, L: L, R: chart.notes.length - L,
      seconds: chart.total / 1000, both: both, alternate: alt,
      roll: roll, rollRuns: rollRuns, ok: both > 0 && alt > 0 && roll > 0
    };
  }

  /* ---------------- 判定引擎 ---------------- */
  function Engine(chart, latency) {
    this.chart = chart;
    this.latency = (latency === undefined || latency === null) ? LATENCY_MS : latency;
    this.perfectMs = PERFECT_MS;
    this.goodMs = GOOD_MS;
    this.wrongMs = WRONG_MS;
    this.events = [];
    this.nPerfect = 0; this.nGood = 0; this.nMiss = 0;
    this.nWrongHand = 0; this.nOffMiss = 0; this.nStray = 0;
    this.combo = 0; this.maxCombo = 0;
    this.started = false; this.t0 = 0;
  }

  Engine.prototype.start = function (t0) {
    for (var i = 0; i < this.chart.notes.length; i++) {
      var n = this.chart.notes[i];
      n.judged = false; n.result = ''; n.reason = ''; n.tHit = null; n.delta = null;
    }
    this.events = [];
    this.nPerfect = this.nGood = this.nMiss = 0;
    this.nWrongHand = this.nOffMiss = this.nStray = 0;
    this.combo = this.maxCombo = 0;
    this.started = true;
    this.t0 = t0;
  };

  Engine.prototype.due = function (n) { return this.t0 + n.t + this.latency; };
  Engine.prototype.displayTime = function (n) { return this.t0 + n.t; };
  Engine.prototype.elapsed = function (now) { return now - this.t0; };
  Engine.prototype.endTime = function () {
    return this.t0 + this.chart.total + this.latency + this.goodMs;
  };
  Engine.prototype.isOver = function (now) { return this.started && now > this.endTime(); };

  Engine.prototype._set = function (n, result, reason, tHit, delta) {
    n.judged = true; n.result = result; n.reason = reason; n.tHit = tHit; n.delta = delta;
    var ev = { idx: n.idx, hand: n.hand, result: result, reason: reason,
               tNote: n.t, tHit: tHit, delta: delta };
    this.events.push(ev);
    if (result === 'Perfect') { this.nPerfect++; this.combo++; }
    else if (result === 'Good') { this.nGood++; this.combo++; }
    else {
      this.nMiss++; this.combo = 0;
      if (reason === '错手') this.nWrongHand++;
      else if (reason === '偏差过大') this.nOffMiss++;
    }
    if (this.combo > this.maxCombo) this.maxCombo = this.combo;
    return ev;
  };

  Engine.prototype._nearest = function (stick, tHit, windowMs, sameHand) {
    var best = null, bestD = null;
    for (var i = 0; i < this.chart.notes.length; i++) {
      var n = this.chart.notes[i];
      if (n.judged) continue;
      if ((n.hand === stick) !== sameHand) continue;
      var d = tHit - this.due(n);
      if (Math.abs(d) <= windowMs && (bestD === null || Math.abs(d) < Math.abs(bestD))) {
        best = n; bestD = d;
      }
    }
    return [best, bestD];
  };

  Engine.prototype.hit = function (stick, tHit) {
    if (!this.started) return null;
    var r = this._nearest(stick, tHit, this.goodMs, true);
    if (r[0]) {
      return this._set(r[0], Math.abs(r[1]) <= this.perfectMs ? 'Perfect' : 'Good', '', tHit, r[1]);
    }
    // 手用对了但偏出 Good 窗口（120–200 ms）→「偏差过大」，不是「错手」
    r = this._nearest(stick, tHit, this.wrongMs, true);
    if (r[0]) return this._set(r[0], 'Miss', '偏差过大', tHit, r[1]);
    // 同一只手附近确实没有音符 → 才看是不是另一只手打的
    r = this._nearest(stick, tHit, this.wrongMs, false);
    if (r[0]) return this._set(r[0], 'Miss', '错手', tHit, r[1]);
    this.nStray++;
    return null;
  };

  Engine.prototype.update = function (now) {
    if (!this.started) return;
    for (var i = 0; i < this.chart.notes.length; i++) {
      var n = this.chart.notes[i];
      if (n.judged) continue;
      if (now - this.due(n) > this.goodMs) this._set(n, 'Miss', '漏击', null, null);
    }
  };

  Engine.prototype.stats = function () {
    var per = { 1: { notes: 0, perfect: 0, good: 0, miss: 0, wrong: 0 },
                2: { notes: 0, perfect: 0, good: 0, miss: 0, wrong: 0 } };
    for (var i = 0; i < this.chart.notes.length; i++) {
      var n = this.chart.notes[i], s = per[n.hand];
      s.notes++;
      if (n.result === 'Perfect') s.perfect++;
      else if (n.result === 'Good') s.good++;
      else if (n.result === 'Miss') { s.miss++; if (n.reason === '错手') s.wrong++; }
    }
    var total = 0, totalHit = 0;
    for (var h = 1; h <= 2; h++) {
      var q = per[h];
      q.hit = q.perfect + q.good;
      q.acc = q.notes ? (q.hit / q.notes * 100) : 100;
      total += q.notes; totalHit += q.hit;
    }
    var score = this.nPerfect * 100 + this.nGood * 50;
    var full = Math.max(1, this.chart.notes.length * 100);
    var ratio = score / full;
    var grade = ratio >= 0.95 ? 'S' : ratio >= 0.88 ? 'A' : ratio >= 0.75 ? 'B'
              : ratio >= 0.60 ? 'C' : 'D';
    return {
      hands: per, notes: total, hit: totalHit,
      acc: total ? (totalHit / total * 100) : 100,
      perfect: this.nPerfect, good: this.nGood, miss: this.nMiss,
      wrongHand: this.nWrongHand, offMiss: this.nOffMiss, stray: this.nStray,
      score: score, full: full, grade: grade, combo: this.maxCombo
    };
  };

  function signed(v) { var r = Math.round(v); return (r >= 0 ? '+' : '') + r; }

  /* 和 Python 版 log_lines() 同格式，d_stats.py 能直接读 */
  Engine.prototype.logLines = function (chartTag) {
    var out = [];
    out.push('# 专项D 判定日志  chart=' + (chartTag || this.chart.name) +
             '  bpm=' + Math.round(this.chart.bpm) + '  notes=' + this.chart.notes.length);
    out.push('# 判定参数  latency_comp=' + Math.round(this.latency) + 'ms  perfect<=' +
             Math.round(this.perfectMs) + 'ms  good<=' + Math.round(this.goodMs) +
             'ms  wrong_hand<=' + Math.round(this.wrongMs) + 'ms');
    for (var i = 0; i < this.events.length; i++) {
      var ev = this.events[i];
      var hitS, deltaS;
      if (ev.tHit === null) { hitS = '-'; deltaS = 'miss'; }
      else { hitS = '' + Math.round(ev.tHit); deltaS = signed(ev.delta); }
      out.push('JUDGE, ' + ev.idx + ', ' + HAND_NAME[ev.hand] + ', ' + ev.result + ', ' +
               (ev.reason || '-') + ', ' + Math.round(ev.tNote) + ', ' + hitS + ', ' + deltaS);
    }
    var st = this.stats();
    for (var h = 1; h <= 2; h++) {
      var s = st.hands[h];
      out.push('# ACC, ' + HAND_NAME[h] + ', ' + s.hit + '/' + s.notes + ', ' + s.acc.toFixed(1) + '%');
    }
    out.push('# SUMMARY, notes=' + st.notes + ', perfect=' + st.perfect + ', good=' + st.good +
             ', miss=' + st.miss + ', wrong_hand=' + st.wrongHand + ', off_miss=' + st.offMiss +
             ', stray=' + st.stray + ', score=' + st.score + '/' + st.full + ', grade=' + st.grade +
             ', combo=' + st.combo);
    return out;
  };

  /* 能用来演示/测试「错手」的单音：附近（默认 260ms 内）没有另一只手的音符。
     双手齐敲不能用——另一只手本来就有音符，用它敲是合法命中。 */
  function wrongHandPool(chart, windowMs) {
    windowMs = windowMs || 260;
    var pool = [];
    for (var i = 0; i < chart.notes.length; i++) {
      var n = chart.notes[i], ok = true;
      for (var j = 0; j < chart.notes.length; j++) {
        var m = chart.notes[j];
        if (m.hand !== n.hand && Math.abs(m.t - n.t) < windowMs) { ok = false; break; }
      }
      if (ok) pool.push(n);
    }
    return pool;
  }

  var api = {
    PERFECT_MS: PERFECT_MS, GOOD_MS: GOOD_MS, WRONG_MS: WRONG_MS, LATENCY_MS: LATENCY_MS,
    HAND_NAME: HAND_NAME, CHARTS: CHARTS, BARS_60: BARS_60, BARS_90: BARS_90,
    buildChart: buildChart, features: features, wrongHandPool: wrongHandPool, Engine: Engine
  };

  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.RhythmEngine = api;
})(typeof window !== 'undefined' ? window : globalThis);
