"""专项 D「双槌节奏挑战」判定引擎 —— 纯逻辑，不依赖 pygame / 蓝牙。

判定口径（交接 README 建议值，可用构造参数覆盖）：

    |Δt| ≤ 60 ms          → Perfect
    60 < |Δt| ≤ 120 ms    → Good
    |Δt| > 120 ms 没敲      → Miss（漏击）
    用另一只手敲            → Miss（错手），且这个音符不会被当成命中

    Δt = 收到击打的时刻 −（谱面时刻 + 延迟补偿）

延迟补偿的意义：固件 + BLE + 接收端约有 30–45 ms 的系统性延迟，收到的时刻
总比真正落槌晚，不减掉这一段所有人都会整体偏“晚”。所以判定基准不是谱面时刻，
而是「谱面时刻 + 补偿值」；画面仍然按谱面时刻走线，视觉和鼓点对齐。

本文件不 import pygame、不碰蓝牙，所以 d_check.py 可以在没有硬件、没有图形
环境的电脑上把 D-1 / D-2 全部跑一遍。
"""

from dataclasses import dataclass

# ---------- 判定参数（默认值，改这里就等于改全局口径） ----------
PERFECT_MS = 60.0
GOOD_MS = 120.0
WRONG_HAND_MS = 200.0     # 错手识别窗口：故意错手不必卡到 Perfect 那么准
LATENCY_COMP_MS = 35.0

HAND_NAME = {1: "L", 2: "R"}
HAND_CN = {1: "左手", 2: "右手"}


@dataclass
class Note:
    idx: int
    t: float                 # 谱面时刻（相对开谱，毫秒）
    hand: int                # 1 = 左手槌，2 = 右手槌
    judged: bool = False
    result: str = ""         # "" | Perfect | Good | Miss
    reason: str = ""         # "" | 漏击 | 错手
    t_hit: float = None
    delta: float = None

    def reset(self):
        self.judged = False
        self.result = ""
        self.reason = ""
        self.t_hit = None
        self.delta = None


@dataclass
class Judgement:
    idx: int
    hand: int
    result: str
    reason: str
    t_note: float            # 谱面时刻
    t_hit: float             # 收到击打的时刻（None = 漏击）
    delta: float             # 补偿后的偏差，None = 漏击


class Chart:
    """一张谱面：一组带手的音符，按时间排好。"""

    def __init__(self, name, bpm, notes, tag=""):
        self.name = name
        self.bpm = bpm
        self.tag = tag
        self.notes = sorted(notes, key=lambda n: (n.t, n.hand))
        for i, n in enumerate(self.notes):
            n.idx = i
        self.beat_ms = 60000.0 / bpm
        last = self.notes[-1].t if self.notes else 0.0
        self.total_ms = last + 4.0 * self.beat_ms   # 末尾留两小节尾巴

    @property
    def count(self):
        return {1: sum(1 for n in self.notes if n.hand == 1),
                2: sum(1 for n in self.notes if n.hand == 2)}

    def __repr__(self):
        c = self.count
        return "<Chart %s %.0fBPM 共%d音符 L%d/R%d>" % (
            self.name, self.bpm, len(self.notes), c[1], c[2])


class Engine:
    """判定引擎。生命周期：start(t) → 循环(hit/update) → is_over() → stats()。"""

    def __init__(self, chart, latency_ms=LATENCY_COMP_MS, perfect_ms=PERFECT_MS,
                 good_ms=GOOD_MS, wrong_ms=WRONG_HAND_MS):
        self.chart = chart
        self.latency = float(latency_ms)
        self.perfect_ms = float(perfect_ms)
        self.good_ms = float(good_ms)
        self.wrong_ms = float(wrong_ms)

        self.events = []          # 按发生顺序追加，渲染层自己记游标
        self.n_perfect = 0
        self.n_good = 0
        self.n_miss = 0
        self.n_wrong_hand = 0
        self.n_off_miss = 0       # 手对了但偏出 Good 窗口（120–200ms）→ Miss「偏差过大」
        self.n_stray = 0          # 没有对上任何音符的多余击打（不扣分，只统计）
        self.combo = 0
        self.max_combo = 0
        self.started = False
        self.t0 = 0.0

    # ---------------- 时间轴 ----------------
    def start(self, t_abs_ms):
        for n in self.chart.notes:
            n.reset()
        self.events.clear()
        self.n_perfect = self.n_good = self.n_miss = 0
        self.n_wrong_hand = self.n_stray = self.n_off_miss = 0
        self.combo = self.max_combo = 0
        self.started = True
        self.t0 = float(t_abs_ms)

    def due(self, note):
        """判定基准时刻：该音符“应该落槌”的绝对时刻（含延迟补偿）。"""
        return self.t0 + note.t + self.latency

    def display_time(self, note):
        """画面时刻：不含补偿，让方块在谱面时刻正好压到判定线。"""
        return self.t0 + note.t

    def elapsed(self, now):
        return now - self.t0

    def is_over(self, now):
        return self.started and now > self.end_time()

    def end_time(self):
        return self.t0 + self.chart.total_ms + self.latency + self.good_ms

    # ---------------- 判定 ----------------
    def _set(self, note, result, reason, t_hit, delta):
        note.judged = True
        note.result = result
        note.reason = reason
        note.t_hit = t_hit
        note.delta = delta
        ev = Judgement(note.idx, note.hand, result, reason, note.t, t_hit, delta)
        self.events.append(ev)

        if result == "Perfect":
            self.n_perfect += 1
            self.combo += 1
        elif result == "Good":
            self.n_good += 1
            self.combo += 1
        else:
            self.n_miss += 1
            self.combo = 0
            if reason == "错手":
                self.n_wrong_hand += 1
            elif reason == "偏差过大":
                self.n_off_miss += 1
        self.max_combo = max(self.max_combo, self.combo)
        return ev

    def _nearest(self, stick, t_hit, window, same_hand=True):
        best, best_d = None, None
        for n in self.chart.notes:
            if n.judged:
                continue
            if (n.hand == stick) != same_hand:
                continue
            d = t_hit - self.due(n)
            if abs(d) <= window and (best_d is None or abs(d) < abs(best_d)):
                best, best_d = n, d
        return best, best_d

    def hit(self, stick, t_hit, vel=100):
        """投递一次击打。返回 Judgement，或 None（多余击打 / 还没开始）。"""
        if not self.started:
            return None

        note, d = self._nearest(stick, t_hit, self.good_ms, same_hand=True)
        if note is not None:
            result = "Perfect" if abs(d) <= self.perfect_ms else "Good"
            return self._set(note, result, "", t_hit, d)

        # 手用对了，但偏出 Good 窗口（120–200 ms）——这是「没敲准」，不是「用错手」。
        # 没有这一条的话，齐敲时两只手一起早敲 125 ms，会被误判成两次「错手」，
        # 日志和验收数据都会变得很难解释。
        near, d_own = self._nearest(stick, t_hit, self.wrong_ms, same_hand=True)
        if near is not None:
            return self._set(near, "Miss", "偏差过大", t_hit, d_own)

        # 同一只手附近确实没有音符 → 看是不是拿着另一只手去打了别人的音符
        other, d2 = self._nearest(stick, t_hit, self.wrong_ms, same_hand=False)
        if other is not None:
            return self._set(other, "Miss", "错手", t_hit, d2)

        self.n_stray += 1
        return None

    def update(self, now):
        """推进时间轴，把超时未击的音符判成漏击。"""
        if not self.started:
            return
        for n in self.chart.notes:
            if n.judged:
                continue
            if now - self.due(n) > self.good_ms:
                self._set(n, "Miss", "漏击", None, None)

    # ---------------- 统计 ----------------
    def stats(self):
        per = {1: {"notes": 0, "perfect": 0, "good": 0, "miss": 0, "wrong": 0},
               2: {"notes": 0, "perfect": 0, "good": 0, "miss": 0, "wrong": 0}}
        for n in self.chart.notes:
            s = per[n.hand]
            s["notes"] += 1
            if n.result == "Perfect":
                s["perfect"] += 1
            elif n.result == "Good":
                s["good"] += 1
            elif n.result == "Miss":
                s["miss"] += 1
                if n.reason == "错手":
                    s["wrong"] += 1

        total = 0
        total_hit = 0
        for h in (1, 2):
            s = per[h]
            s["hit"] = s["perfect"] + s["good"]
            s["acc"] = (s["hit"] / float(s["notes"]) * 100.0) if s["notes"] else 100.0
            total += s["notes"]
            total_hit += s["hit"]

        score = self.n_perfect * 100 + self.n_good * 50
        full = max(1, len(self.chart.notes) * 100)
        ratio = score / float(full)
        if ratio >= 0.95:
            grade = "S"
        elif ratio >= 0.88:
            grade = "A"
        elif ratio >= 0.75:
            grade = "B"
        elif ratio >= 0.60:
            grade = "C"
        else:
            grade = "D"

        return {
            "hands": per,
            "notes": total,
            "hit": total_hit,
            "acc": (total_hit / float(total) * 100.0) if total else 100.0,
            "perfect": self.n_perfect,
            "good": self.n_good,
            "miss": self.n_miss,
            "wrong_hand": self.n_wrong_hand,
            "off_miss": self.n_off_miss,
            "stray": self.n_stray,
            "score": score,
            "full": full,
            "grade": grade,
            "combo": self.max_combo,
        }

    # ---------------- 日志 ----------------
    def log_lines(self, chart_tag=""):
        """按验收日志风格输出，方便直接截进实验报告附录。"""
        lines = []
        lines.append("# 专项D 判定日志  chart=%s  bpm=%.0f  notes=%d" % (
            chart_tag or self.chart.name, self.chart.bpm, len(self.chart.notes)))
        lines.append("# 判定参数  latency_comp=%.0fms  perfect<=%.0fms  good<=%.0fms  wrong_hand<=%.0fms" % (
            self.latency, self.perfect_ms, self.good_ms, self.wrong_ms))
        for ev in self.events:
            if ev.t_hit is None:
                hit_s, delta_s = "-", "miss"
            else:
                hit_s = "%d" % round(ev.t_hit)
                delta_s = "%+d" % round(ev.delta)
            lines.append("JUDGE, %d, %s, %s, %s, %d, %s, %s" % (
                ev.idx, HAND_NAME[ev.hand], ev.result,
                ev.reason or "-", round(ev.t_note), hit_s, delta_s))
        st = self.stats()
        for h in (1, 2):
            s = st["hands"][h]
            lines.append("# ACC, %s, %d/%d, %.1f%%" % (
                HAND_NAME[h], s["hit"], s["notes"], s["acc"]))
        lines.append("# SUMMARY, notes=%d, perfect=%d, good=%d, miss=%d, wrong_hand=%d, "
                     "off_miss=%d, stray=%d, score=%d/%d, grade=%s, combo=%d" % (
                         st["notes"], st["perfect"], st["good"], st["miss"],
                         st["wrong_hand"], st["off_miss"], st["stray"], st["score"], st["full"],
                         st["grade"], st["combo"]))
        return lines
