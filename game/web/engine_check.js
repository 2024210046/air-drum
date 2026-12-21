/* Node 无头自测：验证网页版 engine.js 与 Python 版同口径。
 * 用法（可选，需要 Node）：  node engine_check.js
 */
'use strict';
const E = require('./engine.js');
const { CHARTS, Engine, features, wrongHandPool, PERFECT_MS, GOOD_MS, WRONG_MS } = E;

let pass = 0, fail = 0;
function rec(name, ok, msg) {
  console.log((ok ? '  通过 ' : '  未过 ') + name + '  ' + (msg || ''));
  ok ? pass++ : fail++;
}

/* ---- 1. 谱面 ---- */
for (const c of CHARTS) {
  const f = features(c);
  rec('谱面 ' + c.tag, f.ok, `${f.notes} 音符 L${f.L}/R${f.R} 齐敲${f.both} 交替${f.alternate} 连敲${f.roll} ${JSON.stringify(f.rollRuns)}`);
}
const f60 = features(CHARTS[0]), f90 = features(CHARTS[1]);
rec('60 数值', f60.notes === 35 && f60.L === 17 && f60.R === 18 && f60.both === 5 && f60.alternate === 14 && f60.roll === 2);
rec('90 数值', f90.notes === 47 && f90.L === 24 && f90.R === 23 && f90.both === 6 && f90.alternate === 17 && f90.roll === 4);
rec('BPM 不同', CHARTS[0].bpm !== CHARTS[1].bpm);
rec('错手池 60', wrongHandPool(CHARTS[0]).length === 25, '可用单音 ' + wrongHandPool(CHARTS[0]).length + ' 个');
rec('错手池 90', wrongHandPool(CHARTS[1]).length === 35, '可用单音 ' + wrongHandPool(CHARTS[1]).length + ' 个');

/* ---- 2. 全部正点 → 全 Perfect ---- */
for (const c of CHARTS) {
  const e = new Engine(c, 35);
  e.start(0);
  for (const n of c.notes) { e.update(n.t + 35); e.hit(n.hand, n.t + 35); }
  e.update(c.total + 10000);
  const s = e.stats();
  rec('正点 ' + c.tag, s.perfect === c.notes.length && s.miss === 0,
      `P${s.perfect}/${c.notes.length} 左${s.hands[1].acc.toFixed(1)}% 右${s.hands[2].acc.toFixed(1)}%`);
}

/* ---- 3. 窗口边界 ---- */
{
  const c = CHARTS[0];
  function probe(off) {
    const n = c.notes[0];
    const e = new Engine(c, 35); e.start(0);
    const due = e.due(n);
    e.hit(n.hand, due + off);
    e.update(due + WRONG_MS + 50);
    return { r: n.result, why: n.reason, stray: e.nStray };
  }
  const a = probe(PERFECT_MS), b = probe(PERFECT_MS + 1), d = probe(GOOD_MS),
        f = probe(GOOD_MS + 1), g = probe(WRONG_MS + 50);
  rec('窗口边界', a.r === 'Perfect' && b.r === 'Good' && d.r === 'Good' &&
      f.r === 'Miss' && f.why === '偏差过大' && f.stray === 0 &&
      g.r === 'Miss' && g.why === '漏击' && g.stray === 1,
      `+60 ${a.r} / +61 ${b.r} / +120 ${d.r} / +121 ${f.r}·${f.why} / +250 空击${g.stray}后${g.r}·${g.why}`);
}

/* ---- 4. 齐敲早 125ms → 偏差过大，不算错手 ---- */
for (const c of CHARTS) {
  let pair = null;
  for (let i = 0; i < c.notes.length - 1; i++) {
    if (Math.abs(c.notes[i].t - c.notes[i + 1].t) < 1 && c.notes[i].hand !== c.notes[i + 1].hand) { pair = [c.notes[i], c.notes[i + 1]]; break; }
  }
  const e = new Engine(c, 35); e.start(0);
  for (const n of pair) { e.update(e.due(n) - 125); e.hit(n.hand, e.due(n) - 125); }
  e.update(c.total + 10000);
  rec('齐敲早 125 ' + c.tag, pair.every(n => n.result === 'Miss' && n.reason === '偏差过大') && e.nWrongHand === 0,
      pair.map(n => n.result + '/' + n.reason).join(' ') + ' 错手=' + e.nWrongHand);
}

/* ---- 5. 错手 10 次全 Miss（和 Python d_check 同样的池子规则） ---- */
for (const c of CHARTS) {
  const pool = wrongHandPool(c).filter(n => n.hand === 1);
  let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
  const picked = pool.slice().sort(() => rnd() - 0.5).slice(0, 10).sort((a, b) => a.t - b.t);
  const e = new Engine(c, 35); e.start(0);
  for (const n of picked) {
    const t = e.due(n) + (rnd() * 160 - 80);
    e.update(t); e.hit(3 - n.hand, t);
  }
  e.update(c.total + 10000);
  const miss = picked.filter(n => n.result === 'Miss' && n.reason === '错手').length;
  rec('错手 10 次 ' + c.tag, miss === 10 && e.nWrongHand === 10 && picked.every(n => n.result === 'Miss'),
      `判 Miss ${miss}/10，错手计数 ${e.nWrongHand}`);
}

/* ---- 6. 全部漏掉 ---- */
{
  const c = CHARTS[0]; const e = new Engine(c, 35); e.start(0);
  e.update(c.total + 10000);
  const s = e.stats();
  rec('全漏', s.miss === c.notes.length && s.acc === 0, `miss ${s.miss}/${c.notes.length}`);
}

/* ---- 7. 日志格式 ---- */
{
  const c = CHARTS[0]; const e = new Engine(c, 35); e.start(0);
  for (const n of c.notes) { e.update(n.t + 35); e.hit(n.hand, n.t + 35); }
  e.update(c.total + 10000);
  const lines = e.logLines(c.name);
  rec('日志 SUMMARY', /perfect=35.*wrong_hand=0.*off_miss=0/.test(lines[lines.length - 1]),
      lines[lines.length - 1].slice(0, 120));
  rec('日志 JUDGE 行数', lines.filter(l => l.startsWith('JUDGE,')).length === c.notes.length);
}

console.log(`\n合计 ${pass} 通过 / ${fail} 失败`);
process.exit(fail ? 1 : 0);
