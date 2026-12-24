/* 专项D 网页版 —— 双槌节奏挑战「左右开弓」
 * 渲染（canvas）、声音（WebAudio 合成）、输入（Web Bluetooth / 键盘 / 自动演奏）
 * 判定与谱面在 engine.js（与 Python 版同口径）。
 */
(function () {
  'use strict';

  var E = window.RhythmEngine;
  var CHARTS = E.CHARTS, Engine = E.Engine, features = E.features, wrongHandPool = E.wrongHandPool;

  function $(id) { return document.getElementById(id); }
  var overlay = $('overlay');
  var canvas = $('stage');
  var ctx = canvas.getContext('2d');

  /* ================= 画布与几何 ================= */
  var W = 900, H = 640;
  var LANE_W = 168, LANE_GAP = 60;
  var LANE_L = (W - (LANE_W * 2 + LANE_GAP)) / 2;       // 252
  var LANE_R = LANE_L + LANE_W + LANE_GAP;              // 480
  var TOP_Y = 92, HIT_Y = 560;
  var NOTE_H = 26;
  var COUNTDOWN_MS = 3000;

  var C = {
    left: '#3fd3ff', right: '#ffb23e', green: '#5ef0a0', yellow: '#ffd257',
    red: '#ff5c7a', dim: '#8b98b8', violet: '#b79bff'
  };
  var FONT = '"Segoe UI","Microsoft YaHei",system-ui,sans-serif';

  function fitCanvas() {
    var dpr = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(W * dpr);
    canvas.height = Math.round(H * dpr);
    canvas.style.width = W + 'px';
    canvas.style.height = H + 'px';
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function rrect(x, y, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  }

  function laneCenter(hand) { return hand === 1 ? LANE_L + LANE_W / 2 : LANE_R + LANE_W / 2; }
  function laneColor(hand) { return hand === 1 ? C.left : C.right; }

  /* ================= 全局状态 ================= */
  var S = {
    state: 'ready',            // ready | playing | over
    chartIdx: 0,
    chart: CHARTS[0],
    engine: null,
    t0: 0,
    evSeen: 0,
    popups: [],
    particles: [],
    flash: { 1: -1e9, 2: -1e9 },
    simFed: null,
    demoWrong: 0,          // ?demo=1&wrong=10 → 自动演奏里故意错手前 N 个单音（录屏/验证用）
    demoWrongUsed: 0,
    wrongPool: null,
    countN: -1,
    lastBeat: -1,
    lastLogText: '',
    lastLogName: '',
    btMsg: '',
    settings: { latency: 35, approach: 2200, metronome: true, autoplay: false }
  };

  /* ================= 声音（WebAudio 本地合成） ================= */
  var AC = null, noiseBuf = null;

  function audioInit() {
    try {
      if (!AC) {
        var ACtx = window.AudioContext || window.webkitAudioContext;
        if (!ACtx) return;
        AC = new ACtx();
      }
      if (AC.state === 'suspended') AC.resume();
      if (!noiseBuf) {
        var len = Math.floor(AC.sampleRate * 0.6);
        noiseBuf = AC.createBuffer(1, len, AC.sampleRate);
        var d = noiseBuf.getChannelData(0);
        for (var i = 0; i < len; i++) d[i] = Math.random() * 2 - 1;
      }
    } catch (e) { console.warn('[audio]', e); }
  }

  function envGain(peak, attack, decay, t) {
    var g = AC.createGain();
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(peak, t + attack);
    g.gain.exponentialRampToValueAtTime(0.0001, t + attack + decay);
    return g;
  }

  function noiseBurst(t, dur, peak, filterType, freq, q) {
    if (!noiseBuf) return;
    var src = AC.createBufferSource(); src.buffer = noiseBuf;
    var f = AC.createBiquadFilter(); f.type = filterType || 'highpass'; f.frequency.value = freq || 1200;
    if (q) f.Q.value = q;
    var g = envGain(peak, 0.004, dur, t);
    src.connect(f); f.connect(g); g.connect(AC.destination);
    src.start(t, Math.random() * 0.3, dur + 0.05);
  }

  function playKick() {
    if (!AC) return;
    var t = AC.currentTime;
    var o = AC.createOscillator(), g = AC.createGain();
    o.type = 'sine';
    o.frequency.setValueAtTime(150, t);
    o.frequency.exponentialRampToValueAtTime(46, t + 0.16);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.9, t + 0.006);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.34);
    o.connect(g); g.connect(AC.destination);
    o.start(t); o.stop(t + 0.36);
    noiseBurst(t, 0.045, 0.22, 'lowpass', 1100, 0);
  }

  function playSnare() {
    if (!AC) return;
    var t = AC.currentTime;
    var o = AC.createOscillator(), g = AC.createGain();
    o.type = 'triangle';
    o.frequency.setValueAtTime(210, t);
    o.frequency.exponentialRampToValueAtTime(150, t + 0.08);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(0.32, t + 0.004);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.13);
    o.connect(g); g.connect(AC.destination);
    o.start(t); o.stop(t + 0.15);
    noiseBurst(t, 0.17, 0.5, 'bandpass', 1900, 0.8);
  }

  function playClick(accent) {
    if (!AC) return;
    var t = AC.currentTime;
    var o = AC.createOscillator(), g = AC.createGain();
    o.type = 'sine';
    o.frequency.setValueAtTime(accent ? 1320 : 880, t);
    g.gain.setValueAtTime(0.0001, t);
    g.gain.exponentialRampToValueAtTime(accent ? 0.16 : 0.09, t + 0.003);
    g.gain.exponentialRampToValueAtTime(0.0001, t + 0.05);
    o.connect(g); g.connect(AC.destination);
    o.start(t); o.stop(t + 0.06);
  }

  function playHit(hand) { if (hand === 1) playKick(); else playSnare(); }

  /* ================= 蓝牙（Web Bluetooth） ================= */
  var SERVICE_UUID = '03b80e5a-ede8-4b33-a751-6ce34ec4c700';   // BLE-MIDI 标准服务
  var CHAR_UUID = '7772e5db-3868-4112-a1a9-f2669d106bf3';      // 固件的 MIDI 特征
  var bt = {
    1: { status: '未连接', device: null, char: null, name: '' },
    2: { status: '未连接', device: null, char: null, name: '' }
  };

  function setBtStatus(stick, text) {
    bt[stick].status = text;
    updatePills();
  }

  function updatePills() {
    for (var h = 1; h <= 2; h++) {
      var el = h === 1 ? $('pillL') : $('pillR');
      if (!el) continue;
      el.innerHTML = (h === 1 ? '左手槌 ' : '右手槌 ') + '<em>' + bt[h].status + '</em>';
      el.classList.toggle('on', bt[h].status.indexOf('已连接') === 0);
      el.classList.toggle('off', /失败|断开/.test(bt[h].status));
    }
  }

  async function connectBluetooth() {
    if (!('bluetooth' in navigator)) {
      S.btMsg = '这个浏览器不支持 Web Bluetooth，请用 Chrome / Edge；键盘 F / J 可以直接玩';
      if (S.state === 'ready') renderReady();
      return;
    }
    try {
      var device = await navigator.bluetooth.requestDevice({
        filters: [{ namePrefix: 'AirDrum' }],
        optionalServices: [SERVICE_UUID]
      });
      var nm = device.name || '';
      var stick = /-2\s*$/.test(nm) ? 2 : 1;          // AirDrum-2 → 右手槌，其它 → 1 号槌
      bt[stick].device = device;
      bt[stick].name = nm;
      setBtStatus(stick, '连接中…');

      device.addEventListener('gattserverdisconnected', function () {
        bt[stick].char = null;
        setBtStatus(stick, '已断开');
        if (S.state === 'ready') renderReady();
      });

      var server = await device.gatt.connect();
      var svc = await server.getPrimaryService(SERVICE_UUID);
      var chr = await svc.getCharacteristic(CHAR_UUID);
      chr.addEventListener('characteristicvaluechanged', function (e) {
        onBleValue(stick, e.target.value);
      });
      await chr.startNotifications();
      bt[stick].char = chr;
      setBtStatus(stick, '已连接✓');
      S.btMsg = nm + ' 已连上（' + (stick === 1 ? '左手槌' : '右手槌') + '）';
    } catch (err) {
      S.btMsg = '连接失败：' + (err && err.message ? err.message : err);
      console.warn('[bluetooth]', err);
    }
    if (S.state === 'ready') renderReady();
  }

  function onBleValue(stick, dv) {
    var n = dv.byteLength;
    var b = new Uint8Array(n);
    for (var i = 0; i < n; i++) b[i] = dv.getUint8(i);
    // 重测版固件（v10+）的 Note On 是 9 字节：80 80 99 note vel + 4 字节板内时间戳（小端）
    // 必须按 9 字节步长解析，不然包尾时间戳里可能扫出假的 Note On。
    if (n >= 9 && n % 9 === 0 && (b[0] & 0x80) && (b[1] & 0x80)) {
      for (var j = 0; j + 9 <= n; j += 9) {
        var st = b[j + 2], vel = b[j + 4] & 0x7F;
        if (st >= 0x90 && st <= 0x9F && vel > 0) doHit(stick, performance.now(), vel);
      }
      return;
    }
    // 旧固件 5 字节包：直接扫 0x9x 三连
    for (var k = 0; k + 2 < n; k++) {
      if (b[k] >= 0x90 && b[k] <= 0x9F && b[k + 1] < 0x80 && b[k + 2] < 0x80 && b[k + 2] > 0) {
        doHit(stick, performance.now(), b[k + 2]);
      }
    }
  }

  /* ================= 判定事件 → 画面反馈 ================= */
  function addPopup(text, color, x, now, big) {
    S.popups.push({ text: text, color: color, x: x, born: now, big: !!big });
  }

  function burst(x, color, n) {
    for (var i = 0; i < n; i++) {
      var a = -Math.PI / 2 + (Math.random() - 0.5) * Math.PI * 1.6;
      var sp = 90 + Math.random() * 300;
      S.particles.push({
        x: x + (Math.random() - 0.5) * 60, y: HIT_Y,
        vx: Math.cos(a) * sp, vy: Math.sin(a) * sp,
        life: 0, ttl: 0.38 + Math.random() * 0.35,
        color: color, size: 1.6 + Math.random() * 3
      });
    }
  }

  function flushEvents(now) {
    var evs = S.engine.events;
    for (var i = S.evSeen; i < evs.length; i++) {
      var ev = evs[i];
      var x = laneCenter(ev.hand);
      if (ev.result === 'Perfect') {
        addPopup('PERFECT', C.green, x, now, true);
        burst(x, C.green, 16);
        S.flash[ev.hand] = now;
        playHit(ev.hand);
      } else if (ev.result === 'Good') {
        addPopup('GOOD', C.yellow, x, now, true);
        burst(x, C.yellow, 8);
        S.flash[ev.hand] = now;
        playHit(ev.hand);
      } else if (ev.reason === '错手') {
        addPopup('错手 Miss', C.red, x, now, true);
      } else if (ev.reason === '偏差过大') {
        addPopup('偏了 Miss', '#ff9f6b', x, now, true);
      } else {
        addPopup('Miss', '#ff6b84', x, now, false);
      }
    }
    S.evSeen = evs.length;
  }

  function doHit(stick, t, vel) {
    if (S.state !== 'playing' || !S.engine) return;
    var ev = S.engine.hit(stick, t);
    if (ev === null) {
      addPopup('空击', '#7f8aa6', laneCenter(stick), t, false);
      return;
    }
    flushEvents(performance.now());
  }

  /* ================= 自动演奏（无硬件演示） ================= */
  function feedSim(now) {
    var notes = S.chart.notes;
    for (var i = 0; i < notes.length; i++) {
      var n = notes[i];
      if (n.judged || S.simFed.has(n.idx)) continue;
      var due = S.engine.due(n);
      if (now < due) continue;
      S.simFed.add(n.idx);
      var stick = n.hand;
      if (S.demoWrongUsed < S.demoWrong && S.wrongPool && S.wrongPool.has(n.idx)) {
        stick = 3 - n.hand;             // 故意用另一只手 → 应该判「错手 Miss」
        S.demoWrongUsed++;
      }
      doHit(stick, due + (Math.random() * 2 - 1) * 12);
    }
  }

  /* ================= 计时反馈（倒计时 / 节拍器） ================= */
  function beatFeedback(now) {
    if (now < S.t0) {
      var n = Math.ceil((S.t0 - now) / 1000);
      if (n !== S.countN) {
        S.countN = n;
        if (S.settings.metronome) playClick(n === 1);
      }
    } else {
      var beat = S.chart.beat;
      var k = Math.floor((now - S.t0) / beat);
      if (k !== S.lastBeat && k >= 0 && k * beat < S.chart.total) {
        S.lastBeat = k;
        if (S.settings.metronome) playClick(k % 4 === 0);
      }
    }
  }

  /* ================= 状态切换 ================= */
  function startGame() {
    audioInit();
    S.chart = CHARTS[S.chartIdx];
    S.engine = new Engine(S.chart, S.settings.latency);
    var now = performance.now();
    S.t0 = now + COUNTDOWN_MS;
    S.engine.start(S.t0);
    S.state = 'playing';
    S.evSeen = 0;
    S.popups = [];
    S.particles = [];
    S.simFed = new Set();
    S.demoWrongUsed = 0;
    S.countN = -1;
    S.lastBeat = -1;
    S.flash = { 1: -1e9, 2: -1e9 };
    overlay.classList.add('hidden');
    overlay.innerHTML = '';
    updateChartMeta();
    updateHud();
  }

  function toReady() {
    S.state = 'ready';
    S.engine = null;
    S.popups = [];
    S.particles = [];
    renderReady();
    updateHud();
  }

  function stamp() {
    function two(n) { return n < 10 ? '0' + n : '' + n; }
    var d = new Date();
    return d.getFullYear() + two(d.getMonth() + 1) + two(d.getDate()) + '_' +
      two(d.getHours()) + two(d.getMinutes()) + two(d.getSeconds()) + '_' +
      ('00' + d.getMilliseconds()).slice(-3);
  }

  function finishRound() {
    S.state = 'over';
    var st = S.engine.stats();
    S.lastLogText = S.engine.logLines(S.chart.name).join('\n') + '\n';
    S.lastLogName = 'd_judge_web_' + S.chart.tag + '_' + stamp() + '.txt';
    renderResult(st);
    overlay.classList.remove('hidden');
    updateHud();
  }

  /* ================= 覆盖层 HTML ================= */
  function renderReady() {
    S.chart = CHARTS[S.chartIdx];
    var c = S.chart;
    var cards = CHARTS.map(function (ch, i) {
      var ft = features(ch);
      return '<button class="chartcard' + (i === S.chartIdx ? ' active' : '') +
        '" data-act="chart" data-i="' + i + '">' +
        '<b>' + ch.name + '</b>' +
        '<span>' + ch.bpm + ' BPM · ' + ch.notes.length + ' 音符 · ' +
        (ch.total / 1000).toFixed(1) + ' 秒</span>' +
        '<small>齐敲 ' + ft.both + ' 处 · 左右交替 ' + ft.alternate + ' 处 · 单手连敲 ' +
        ft.roll + ' 段</small></button>';
    }).join('');
    var btOk = ('bluetooth' in navigator);
    var hint = btOk ? (S.btMsg || '未连接也能玩：键盘 F = 左手 · J = 右手')
                    : '此浏览器不支持 Web Bluetooth（请用 Chrome / Edge）；键盘 F / J 可直接玩';
    overlay.innerHTML =
      '<div class="ready-panel">' +
        '<div class="kicker">专项 D · 双槌节奏挑战</div>' +
        '<h2 class="bigtitle">左右开弓</h2>' +
        '<p class="lead">方块落到判定线时，用对应那只槌敲下去。<br>' +
        '左轨 = 左手槌（底鼓）　右轨 = 右手槌（军鼓）　<span class="hl">用错手一律 Miss</span></p>' +
        '<div class="chart-cards">' + cards + '</div>' +
        '<div class="settings-row">' +
          '<label class="num">延迟补偿 <input id="inLatency" type="number" min="0" max="200" step="5" value="' + S.settings.latency + '"> ms</label>' +
          '<label class="num">方块提前 <input id="inApproach" type="number" min="800" max="4000" step="100" value="' + S.settings.approach + '"> ms</label>' +
          '<label class="check"><input id="inMetro" type="checkbox"' + (S.settings.metronome ? ' checked' : '') + '> 节拍器</label>' +
          '<label class="check"><input id="inAuto" type="checkbox"' + (S.settings.autoplay ? ' checked' : '') + '> 自动演奏</label>' +
        '</div>' +
        '<div class="device-row">' +
          '<button class="btn ghost" data-act="bt"' + (btOk ? '' : ' disabled') + '>连接蓝牙槌</button>' +
          '<span class="bt-hint">' + hint + '</span>' +
        '</div>' +
        '<div class="start-row">' +
          '<button class="btn primary" data-act="start">开始游戏 <kbd>空格</kbd></button>' +
          '<span class="tiny">Perfect ≤ 60 ms · Good ≤ 120 ms · 延迟补偿 ' + S.settings.latency + ' ms</span>' +
        '</div>' +
      '</div>';
  }

  function renderResult(st) {
    var h1 = st.hands[1], h2 = st.hands[2];
    var leak = st.miss - st.wrongHand - st.offMiss;
    overlay.innerHTML =
      '<div class="result-panel">' +
        '<div class="result-top">' +
          '<div class="grade-badge g-' + st.grade + '">' + st.grade + '</div>' +
          '<div>' +
            '<div class="kicker">演奏结束 · ' + S.chart.name + '</div>' +
            '<div class="result-score">总分 <b>' + st.score + '</b> / ' + st.full +
              '<span>最高连击 ' + st.combo + '</span></div>' +
          '</div>' +
        '</div>' +
        '<div class="resgrid">' +
          '<div class="reshand l"><span>左手准确率</span><br><b>' + h1.acc.toFixed(1) + '%</b>' +
            '<small>' + h1.hit + ' / ' + h1.notes + ' 命中 · Perfect ' + h1.perfect + ' · Good ' + h1.good + '</small>' +
            '<div class="hbar"><i style="width:' + h1.acc.toFixed(1) + '%"></i></div></div>' +
          '<div class="reshand r"><span>右手准确率</span><br><b>' + h2.acc.toFixed(1) + '%</b>' +
            '<small>' + h2.hit + ' / ' + h2.notes + ' 命中 · Perfect ' + h2.perfect + ' · Good ' + h2.good + '</small>' +
            '<div class="hbar"><i style="width:' + h2.acc.toFixed(1) + '%"></i></div></div>' +
        '</div>' +
        '<div class="resbreak">Perfect <b>' + st.perfect + '</b>　Good <b>' + st.good +
          '</b>　Miss <b>' + st.miss + '</b>（错手 <b class="warn">' + st.wrongHand +
          '</b> / 偏差过大 ' + st.offMiss + ' / 漏击 ' + leak + '）　空击 ' + st.stray + '</div>' +
        '<div class="resbtns">' +
          '<button class="btn primary" data-act="again">再来一次 <kbd>R</kbd></button>' +
          '<button class="btn ghost" data-act="ready">选谱 / 设置</button>' +
          '<button class="btn ghost" data-act="log">下载判定日志</button>' +
        '</div>' +
        '<div class="resfile">日志将保存为 ' + S.lastLogName + '</div>' +
      '</div>';
  }

  function downloadLog() {
    if (!S.lastLogText) return;
    var blob = new Blob([S.lastLogText], { type: 'text/plain;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = S.lastLogName;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 3000);
  }

  /* ================= HUD ================= */
  function updateChartMeta() {
    var c = S.chart;
    $('chartName').textContent = c.name;
    $('chartMeta').textContent = c.bpm + ' BPM · ' + c.notes.length + ' 音符 · ' +
      (c.total / 1000).toFixed(1) + ' 秒';
  }

  function updateHud() {
    var st = S.engine ? S.engine.stats() : null;
    $('score').textContent = st ? st.score : 0;
    $('combo').textContent = (S.engine && S.state !== 'ready') ? S.engine.combo : 0;
    for (var h = 1; h <= 2; h++) {
      var suf = h === 1 ? 'L' : 'R';
      if (st) {
        var hs = st.hands[h];
        $('acc' + suf).textContent = hs.acc.toFixed(1) + '%';
        $('bar' + suf).style.width = hs.acc.toFixed(1) + '%';
        $('cnt' + suf).textContent = hs.hit + ' / ' + hs.notes;
      } else {
        $('acc' + suf).textContent = '—';
        $('bar' + suf).style.width = '0%';
        $('cnt' + suf).textContent = '0 / 0';
      }
    }
    $('latNote').textContent = S.settings.latency;
  }

  /* ================= 绘制 ================= */
  function drawBackdrop() {
    var g = ctx.createRadialGradient(W / 2, H * 0.38, 20, W / 2, H * 0.5, 560);
    g.addColorStop(0, 'rgba(44,74,146,.30)');
    g.addColorStop(1, 'rgba(6,10,22,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
  }

  function drawLanes() {
    var cols = [[LANE_L, C.left, '左手槌 · 底鼓'], [LANE_R, C.right, '右手槌 · 军鼓']];
    for (var i = 0; i < 2; i++) {
      var x = cols[i][0], col = cols[i][1], label = cols[i][2];
      var g = ctx.createLinearGradient(0, TOP_Y - 30, 0, HIT_Y + 24);
      g.addColorStop(0, 'rgba(18,26,48,.18)');
      g.addColorStop(1, 'rgba(18,26,48,.85)');
      ctx.fillStyle = g;
      rrect(x, TOP_Y - 30, LANE_W, HIT_Y - TOP_Y + 56, 14);
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = 'rgba(120,150,220,.22)';
      ctx.stroke();

      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.font = '600 14px ' + FONT;
      ctx.fillStyle = col;
      ctx.globalAlpha = 0.9;
      ctx.fillText(label, x + LANE_W / 2, TOP_Y - 48);
      ctx.globalAlpha = 1;
    }
  }

  function drawProgress(now) {
    var x = LANE_L, w = LANE_R + LANE_W - LANE_L, y = 14, h = 6;
    ctx.fillStyle = 'rgba(255,255,255,.08)';
    rrect(x, y, w, h, 3); ctx.fill();
    if (S.state === 'ready' || !S.engine) return;
    var span = S.chart.total;
    var prog = Math.max(0, Math.min(1, (now - S.t0) / span));
    if (prog <= 0.001) return;
    var g = ctx.createLinearGradient(x, 0, x + w, 0);
    g.addColorStop(0, '#3fd3ff'); g.addColorStop(1, '#ffb23e');
    ctx.fillStyle = g;
    rrect(x, y, Math.max(8, w * prog), h, 3); ctx.fill();
  }

  function drawNotes(now) {
    if (!S.engine) return;
    var approach = S.settings.approach;
    var notes = S.chart.notes;
    for (var i = 0; i < notes.length; i++) {
      var n = notes[i];
      if (n.judged) continue;
      var dt = S.engine.displayTime(n) - now;
      if (dt > approach) continue;
      var y = HIT_Y - (dt / approach) * (HIT_Y - TOP_Y);
      if (y < TOP_Y - 46) continue;
      if (y > HIT_Y + 46) continue;
      var x = (n.hand === 1 ? LANE_L : LANE_R) + 12;
      var w = LANE_W - 24;
      var col = laneColor(n.hand);
      var past = dt < 0;

      ctx.save();
      ctx.shadowColor = col;
      ctx.shadowBlur = past ? 4 : 16;
      var g = ctx.createLinearGradient(x, 0, x + w, 0);
      if (past) { g.addColorStop(0, 'rgba(120,140,170,.55)'); g.addColorStop(1, 'rgba(120,140,170,.55)'); }
      else {
        g.addColorStop(0, col);
        g.addColorStop(1, n.hand === 1 ? '#8ee9ff' : '#ffd08a');
      }
      ctx.fillStyle = g;
      rrect(x, y - NOTE_H / 2, w, NOTE_H, NOTE_H / 2);
      ctx.fill();
      ctx.restore();

      ctx.fillStyle = 'rgba(6,12,26,.85)';
      ctx.font = '800 14px ' + FONT;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(n.hand === 1 ? 'L' : 'R', x + w / 2, y + 1);
    }
  }

  function drawHitLine(now) {
    ctx.save();
    ctx.shadowColor = 'rgba(170,205,255,.75)';
    ctx.shadowBlur = 16;
    ctx.fillStyle = 'rgba(235,242,255,.92)';
    rrect(LANE_L + 12, HIT_Y - 3, LANE_W - 24, 6, 3); ctx.fill();
    rrect(LANE_R + 12, HIT_Y - 3, LANE_W - 24, 6, 3); ctx.fill();
    ctx.restore();

    for (var hand = 1; hand <= 2; hand++) {
      var age = now - S.flash[hand];
      if (age < 0 || age > 240) continue;
      var k = 1 - age / 240;
      var x = hand === 1 ? LANE_L : LANE_R;
      ctx.save();
      ctx.shadowColor = laneColor(hand);
      ctx.shadowBlur = 12 + 30 * k;
      ctx.fillStyle = laneColor(hand);
      ctx.globalAlpha = 0.9 * k;
      rrect(x + 8, HIT_Y - 5, LANE_W - 16, 10, 5);
      ctx.fill();
      ctx.restore();
    }
  }

  function drawPopups(now) {
    for (var i = 0; i < S.popups.length; i++) {
      var p = S.popups[i];
      var age = now - p.born;
      if (age < 0 || age > 620) continue;
      var y = HIT_Y - 108 - Math.min(age, 300) * 0.085;
      ctx.save();
      ctx.globalAlpha = Math.max(0, 1 - age / 620);
      ctx.font = '800 ' + (p.big ? 28 : 21) + 'px ' + FONT;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.lineWidth = 5;
      ctx.strokeStyle = 'rgba(0,0,0,.7)';
      ctx.strokeText(p.text, p.x, y);
      ctx.fillStyle = p.color;
      ctx.fillText(p.text, p.x, y);
      ctx.restore();
    }
  }

  function drawParticles() {
    for (var i = 0; i < S.particles.length; i++) {
      var p = S.particles[i];
      var k = 1 - p.life / p.ttl;
      if (k <= 0) continue;
      ctx.globalAlpha = Math.max(0, k);
      ctx.fillStyle = p.color;
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.size * (0.4 + 0.6 * k), 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  function drawCombo() {
    if (S.state !== 'playing' || !S.engine) return;
    var combo = S.engine.combo;
    if (combo < 3) return;
    var cx = W / 2, cy = 176;
    ctx.save();
    ctx.fillStyle = 'rgba(8,11,22,.72)';
    rrect(cx - 48, cy - 36, 96, 74, 16); ctx.fill();
    ctx.strokeStyle = 'rgba(150,120,255,.55)';
    ctx.lineWidth = 1.5; ctx.stroke();
    ctx.fillStyle = C.violet;
    ctx.font = '800 36px ' + FONT;
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    ctx.fillText(String(combo), cx, cy - 3);
    ctx.font = '600 12px ' + FONT;
    ctx.fillStyle = 'rgba(183,155,255,.85)';
    ctx.fillText('COMBO', cx, cy + 24);
    ctx.restore();
  }

  function drawCountdown(now) {
    if (S.state !== 'playing') return;
    if (now < S.t0) {
      var rem = S.t0 - now;
      var n = Math.ceil(rem / 1000);
      var frac = 1 - ((rem - (n - 1) * 1000) / 1000);    // 0→1
      ctx.save();
      ctx.globalAlpha = 0.35 + 0.65 * (1 - frac * 0.6);
      ctx.fillStyle = '#eaf1ff';
      ctx.font = '900 132px ' + FONT;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.shadowColor = 'rgba(100,180,255,.8)'; ctx.shadowBlur = 30;
      ctx.fillText(String(n), W / 2, H / 2 - 10);
      ctx.restore();
      ctx.fillStyle = 'rgba(170,185,220,.85)';
      ctx.font = '500 18px ' + FONT;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText('准备……', W / 2, H / 2 + 92);
    } else if (now - S.t0 < 650) {
      var k = 1 - (now - S.t0) / 650;
      ctx.save();
      ctx.globalAlpha = k;
      ctx.fillStyle = C.green;
      ctx.font = '900 120px ' + FONT;
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.shadowColor = 'rgba(94,240,160,.7)'; ctx.shadowBlur = 26;
      ctx.fillText('GO!', W / 2, H / 2 - 10);
      ctx.restore();
    }
  }

  function draw(now) {
    ctx.clearRect(0, 0, W, H);
    drawBackdrop();
    drawLanes();
    drawProgress(now);
    if (S.state !== 'ready') {
      drawNotes(now);
      drawParticles();
      drawPopups(now);
      drawHitLine(now);
      drawCombo();
      drawCountdown(now);
    } else {
      drawHitLine(now);
    }
  }

  /* ================= 粒子物理 ================= */
  function stepParticles(dt) {
    for (var i = 0; i < S.particles.length; i++) {
      var p = S.particles[i];
      p.life += dt;
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      p.vy += 1400 * dt;
      p.vx *= (1 - 1.2 * dt);
    }
    S.particles = S.particles.filter(function (p) { return p.life < p.ttl; });
  }

  /* ================= 主循环 ================= */
  var prevT = 0;

  function tick(ts) {
    requestAnimationFrame(tick);
    var now = performance.now();
    var dt = prevT ? Math.min(0.05, (now - prevT) / 1000) : 0.016;
    prevT = now;

    if (S.state === 'playing') {
      if (S.settings.autoplay) feedSim(now);
      beatFeedback(now);
      S.engine.update(now);
      flushEvents(now);
      updateHud();
      if (S.engine.isOver(now)) finishRound();
    }
    stepParticles(dt);
    draw(now);
  }

  /* ================= 输入 ================= */
  window.addEventListener('keydown', function (e) {
    if (e.repeat) return;
    var tag = e.target && e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return;   // 在数字输入框里打字别触发快捷键
    var code = e.code;
    if (code === 'Space') {
      e.preventDefault();
      if (S.state === 'ready') startGame();
      else if (S.state === 'over') toReady();
      return;
    }
    if (code === 'KeyF') { if (S.state === 'playing') doHit(1, performance.now()); return; }
    if (code === 'KeyJ') { if (S.state === 'playing') doHit(2, performance.now()); return; }
    if (code === 'KeyR') { if (S.state === 'playing' || S.state === 'over') startGame(); return; }
    if (code === 'Escape') { if (S.state !== 'ready') toReady(); return; }
    if (S.state === 'ready') {
      if (code === 'Digit1') { S.chartIdx = 0; renderReady(); updateChartMeta(); }
      else if (code === 'Digit2') { S.chartIdx = 1; renderReady(); updateChartMeta(); }
      else if (code === 'KeyM') {
        S.settings.metronome = !S.settings.metronome;
        renderReady();
      }
    }
  });

  document.addEventListener('click', function (e) {
    var el = e.target.closest ? e.target.closest('[data-act]') : null;
    if (!el) return;
    if (el.blur) el.blur();          // 别让按钮留着焦点，否则按空格会再触发一次点击
    var act = el.getAttribute('data-act');
    if (act === 'start' || act === 'again') startGame();
    else if (act === 'ready') toReady();
    else if (act === 'log') downloadLog();
    else if (act === 'bt') connectBluetooth();
    else if (act === 'chart') {
      S.chartIdx = parseInt(el.getAttribute('data-i'), 10) || 0;
      S.chart = CHARTS[S.chartIdx];
      renderReady();
      updateChartMeta();
    }
  });

  document.addEventListener('input', function (e) {
    var t = e.target;
    if (!t || !t.id) return;
    if (t.id === 'inLatency') {
      var v = parseFloat(t.value);
      S.settings.latency = isNaN(v) ? 35 : Math.max(0, Math.min(200, v));
    } else if (t.id === 'inApproach') {
      var a = parseFloat(t.value);
      S.settings.approach = isNaN(a) ? 2200 : Math.max(800, Math.min(4000, a));
    } else if (t.id === 'inMetro') {
      S.settings.metronome = t.checked;
    } else if (t.id === 'inAuto') {
      S.settings.autoplay = t.checked;
    }
    updateHud();
  });

  /* ================= 启动 ================= */
  function init() {
    fitCanvas();
    window.addEventListener('resize', fitCanvas);
    updatePills();
    updateChartMeta();
    renderReady();
    updateHud();

    var qs = new URLSearchParams(location.search);
    if (qs.has('demo')) {            // ?demo=1[&chart=90][&wrong=10] —— 无硬件自动演奏（截图 / 演示用）
      S.settings.autoplay = true;
      if (qs.get('chart') === '90') S.chartIdx = 1;
      var w = parseInt(qs.get('wrong') || '0', 10);
      if (w > 0) {
        S.demoWrong = w;
        S.wrongPool = new Set(wrongHandPool(CHARTS[S.chartIdx]).map(function (n) { return n.idx; }));
      }
      startGame();
    }
    requestAnimationFrame(tick);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();

  window.__rhythm = { S: S, startGame: startGame, toReady: toReady, doHit: doHit };
})();
