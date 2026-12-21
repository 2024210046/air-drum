#!/usr/bin/env python3
"""专项 D 无硬件自测：不需要鼓槌、不需要 pygame，只用判定引擎跑模拟击打。

它证明三件事，答辩前先跑一遍，能提前发现判定的坑：
  1) D-1：两张谱面 BPM 不同，且各自都含「左右交替 / 双手齐敲 / 单手连敲」；
  2) D-2：故意用错手敲 10 次，10 次全部判 Miss，且这些音符不会被算成命中；
  3) 判定窗口边界正确：±60 ms 内 Perfect、60–120 ms 内 Good、超出记 Miss。

用法：
    python d_check.py
    python d_check.py --latency 45     # 换延迟补偿再验一遍

结束会写一份 d_selftest_<时间>.txt，里面有逐条判定明细，可直接截进报告附录。
"""

import argparse
import os
import random
import sys
from datetime import datetime

from engine import Engine, GOOD_MS, LATENCY_COMP_MS, PERFECT_MS, WRONG_HAND_MS, HAND_NAME
from charts import CHARTS, features, wrong_hand_pool

PASS = "通过"
FAIL = "未过"
ROWS = []


def record(tag, ok, msg):
    ROWS.append((tag, ok, msg))
    print("%-10s %s  %s" % (tag, PASS if ok else FAIL, msg), flush=True)
    return ok


def run_plan(chart, plan, latency, t0=0.0):
    """plan = [(绝对时刻, 槌编号), ...]，按时间顺序投递并推进判定。"""
    eng = Engine(chart, latency_ms=latency)
    eng.start(t0)
    for t, stick in sorted(plan, key=lambda x: x[0]):
        eng.update(t)
        eng.hit(stick, t)
    eng.update(t0 + chart.total_ms + 10000.0)
    return eng


# ---------------- D-1 ----------------
def check_d1():
    print("\n=== D-1 谱面 ===", flush=True)
    ok_all = True
    for c in CHARTS:
        f = features(c)
        print("%s：%.0f BPM，%.0f 秒，%d 音符（左 %d / 右 %d），"
              "齐敲 %d 处，交替 %d 处，连敲 %d 段 %s" % (
                  c.name, c.bpm, f["seconds"], f["notes"], f["L"], f["R"],
                  f["both"], f["alternate"], f["roll"], f["roll_runs"]), flush=True)
        ok_all &= record("D-1 节奏", f["ok"], "%s 三类节奏齐全" % c.name)
    ok_all &= record("D-1 BPM", CHARTS[0].bpm != CHARTS[1].bpm,
                     "两张谱面 BPM 不同（%.0f / %.0f）" % (CHARTS[0].bpm, CHARTS[1].bpm))
    ok_all &= record("D-1 张数", len(CHARTS) >= 2, "共 %d 张谱面" % len(CHARTS))
    return ok_all


# ---------------- 正常演奏 ----------------
def check_perfect(chart, latency):
    """每一次都卡在正点上 → 应该全 Perfect、左右手都 100%。"""
    plan = [(n.t + latency, n.hand) for n in chart.notes]
    eng = run_plan(chart, plan, latency)
    st = eng.stats()
    ok = (st["perfect"] == len(chart.notes) and st["miss"] == 0
          and abs(st["hands"][1]["acc"] - 100.0) < 1e-6
          and abs(st["hands"][2]["acc"] - 100.0) < 1e-6)
    return record("正点演奏", ok, "Perfect %d/%d，左手 %.1f%%，右手 %.1f%%" % (
        st["perfect"], len(chart.notes), st["hands"][1]["acc"], st["hands"][2]["acc"]))


def check_window(chart, latency):
    """窗口边界：+60 → Perfect，+61 → Good，+120 → Good，+121 → Miss（偏差过大），
    +250（超出 200 ms 错手窗口）→ 空击 + 之后自动漏击。"""
    def probe(offset):
        n = chart.notes[0]
        eng = Engine(chart, latency_ms=latency)
        eng.start(0.0)
        due = eng.due(n)
        eng.hit(n.hand, due + offset)
        eng.update(due + WRONG_HAND_MS + 50.0)
        return n.result, n.reason, eng.n_stray

    r60, _, s60 = probe(PERFECT_MS)
    r61, _, s61 = probe(PERFECT_MS + 1)
    r120, _, s120 = probe(GOOD_MS)
    r121, reason121, s121 = probe(GOOD_MS + 1)
    r250, reason250, s250 = probe(WRONG_HAND_MS + 50.0)

    ok = (r60 == "Perfect" and r61 == "Good" and r120 == "Good"
          and r121 == "Miss" and reason121 == "偏差过大" and s121 == 0
          and r250 == "Miss" and reason250 == "漏击" and s250 == 1)
    return record("判定窗口", ok,
                  "+60→%s  +61→%s  +120→%s  +121→%s/%s  +250→空击%d后%s/%s" % (
                      r60, r61, r120, r121, reason121, s250, r250, reason250))


def check_off_window(chart, latency):
    """手对了但没敲准 → 必须是 Miss「偏差过大」，不能算成「错手」。

    复现的是 12/20 那局日志里的真实情况：齐敲那一对整体早敲 125 ms，
    被旧规则判成了 2 次错手。"""
    # 找一对齐敲（同一时刻左右各一个）
    pair = None
    for a, b in zip(chart.notes, chart.notes[1:]):
        if abs(a.t - b.t) < 1.0 and a.hand != b.hand:
            pair = (a, b)
            break
    if pair is None:
        return record("偏差过大", False, "%s 没有齐敲可测" % chart.name)

    a, b = pair
    eng = Engine(chart, latency_ms=latency)
    eng.start(0.0)
    for n in (a, b):
        eng.update(eng.due(n) - 125.0)
        eng.hit(n.hand, eng.due(n) - 125.0)          # 两只手都用对了，只是早了 125 ms
    eng.update(chart.total_ms + 10000.0)

    both_off = all(n.result == "Miss" and n.reason == "偏差过大" for n in (a, b))
    ok = both_off and eng.n_wrong_hand == 0
    return record("偏差过大", ok,
                  "齐敲早 125ms → %s/%s，错手计数 %d（应为 0）" % (
                      a.result + "/" + a.reason, b.result + "/" + b.reason,
                      eng.n_wrong_hand))


# ---------------- D-2 错手 ----------------
def _wrong_hand_pool(chart):
    """能用来测错手的音符：只出一只手，而且附近没有另一只手的音符。

    双手齐敲那一对不能选 —— 那时候另一只手本来就有活干，拿它去敲是合法命中，
    不算错手。这条限制正好也说明了演示时该挑哪种段落（左手单音处）。
    """
    pool = [n for n in wrong_hand_pool(chart) if n.hand == 1]
    return pool


def check_wrong_hand(chart, latency, times=10, seed=7):
    """挑 10 个只出左手的音符，用右手在正点上敲：必须全部 Miss，且不能算成命中。"""
    rng = random.Random(seed)
    pool = _wrong_hand_pool(chart)
    if len(pool) < times:
        return record("D-2 错手", False,
                      "可用左手单音只有 %d 个，不够 %d 次" % (len(pool), times)), None, []
    rng.shuffle(pool)
    picked = sorted(pool[:times], key=lambda n: n.t)

    eng = Engine(chart, latency_ms=latency)
    eng.start(0.0)
    detail = []
    for n in picked:
        due = eng.due(n) + rng.uniform(-80.0, 80.0)     # 故意错手，时间还敲得挺准
        eng.update(due)
        ev = eng.hit(3 - n.hand, due)
        detail.append((n.idx, ev))

    eng.update(chart.total_ms + 10000.0)

    n_miss = sum(1 for n in picked if n.result == "Miss" and n.reason == "错手")
    n_credit = sum(1 for n in picked if n.result in ("Perfect", "Good"))
    ok = (n_miss == times and n_credit == 0 and eng.n_wrong_hand == times)

    if not ok:
        for idx, ev in detail:
            print("   音符%d → %s" % (idx, ev), flush=True)

    return record("D-2 错手", ok,
                  "故意错手 %d 次 → 判 Miss %d 次，被误算命中 %d 次，错手计数 %d" % (
                      times, n_miss, n_credit, eng.n_wrong_hand)), eng, picked


def check_wrong_hand_log(eng, chart, picked):
    """错手那几次的逐条判定，写进日志留证。"""
    lines = ["# 错手测试明细（D-2）：故意用另一只手敲，全部判 Miss",
             "# 音符, 应出手, 实际出手, 判定, 偏差ms"]
    by_idx = {n.idx: n for n in chart.notes}
    for n in picked:
        lines.append("# %d, %s, %s, %s, %s" % (
            n.idx, HAND_NAME[n.hand], HAND_NAME[3 - n.hand],
            n.result + ("/" + n.reason if n.reason else ""),
            "%+d" % round(n.delta) if n.delta is not None else "-"))
    return lines


# ---------------- 混合误差 ----------------
def check_mixed(chart, latency):
    """模拟一次真实演奏：多数准、少量慢、少数漏，检查左右手统计是否自洽。"""
    rng = random.Random(11)
    plan = []
    skipped = 0
    for n in chart.notes:
        r = rng.random()
        due = n.t + latency
        if r < 0.08:
            skipped += 1
            continue                      # 漏击
        if r < 0.35:
            plan.append((due + rng.uniform(65.0, 118.0), n.hand))
        elif r < 0.45:
            plan.append((due - rng.uniform(65.0, 118.0), n.hand))
        else:
            plan.append((due + rng.uniform(-55.0, 55.0), n.hand))

    eng = run_plan(chart, plan, latency)
    st = eng.stats()
    total = st["perfect"] + st["good"] + st["miss"]
    ok = (total == len(chart.notes)
          and st["notes"] == len(chart.notes)
          and st["miss"] >= skipped
          and 0.0 < st["hands"][1]["acc"] <= 100.0
          and 0.0 < st["hands"][2]["acc"] <= 100.0)
    return record("混合演奏", ok,
                  "左手 %.1f%%（%d/%d） 右手 %.1f%%（%d/%d） 总分 %d" % (
                      st["hands"][1]["acc"], st["hands"][1]["hit"], st["hands"][1]["notes"],
                      st["hands"][2]["acc"], st["hands"][2]["hit"], st["hands"][2]["notes"],
                      st["score"])), eng


def check_all_miss(chart, latency):
    """一下都不敲 → 全部漏击，准确率 0%。"""
    eng = Engine(chart, latency_ms=latency)
    eng.start(0.0)
    eng.update(chart.total_ms + 10000.0)
    st = eng.stats()
    ok = st["miss"] == len(chart.notes) and st["acc"] == 0.0
    return record("全漏击", ok, "Miss %d/%d，准确率 %.1f%%" % (
        st["miss"], len(chart.notes), st["acc"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--latency", type=float, default=LATENCY_COMP_MS)
    args = ap.parse_args()

    print("专项D 无硬件自测    判定参数：延迟补偿 %.0f ms，Perfect ≤%.0f ms，"
          "Good ≤%.0f ms，错手窗口 ≤%.0f ms" % (
              args.latency, PERFECT_MS, GOOD_MS, WRONG_HAND_MS), flush=True)

    logs = []
    logs.append("# 专项D 无硬件自测  %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    logs.append("# 延迟补偿 %.0f ms / Perfect ≤%.0f ms / Good ≤%.0f ms / 错手窗口 ≤%.0f ms" % (
        args.latency, PERFECT_MS, GOOD_MS, WRONG_HAND_MS))
    logs.append("")

    ok = True
    ok &= check_d1()

    eng_wrong = None
    picked = []
    for chart in CHARTS:
        print("\n--- %s ---" % chart.name, flush=True)
        ok &= check_perfect(chart, args.latency)
        ok &= check_window(chart, args.latency)
        ok &= check_off_window(chart, args.latency)
        r, eng, pk = check_wrong_hand(chart, args.latency)
        ok &= r
        if chart is CHARTS[0]:
            eng_wrong, picked = eng, pk
        ok &= check_mixed(chart, args.latency)[0]
        ok &= check_all_miss(chart, args.latency)

    if eng_wrong is not None:
        logs.append("")
        logs.extend(check_wrong_hand_log(eng_wrong, CHARTS[0], picked))

    logs.append("")
    logs.append("# 自测结论：%s" % ("全部通过" if ok else "有未通过项"))
    for tag, good, msg in ROWS:
        logs.append("# %-10s %s  %s" % (tag, "PASS" if good else "FAIL", msg))

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "d_selftest_%s.txt" % datetime.now().strftime("%Y%m%d_%H%M%S"))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(logs) + "\n")
        print("\n自测日志：%s" % path, flush=True)
    except Exception as e:
        print("\n[日志] 写入失败：%s" % e, flush=True)

    total = len(ROWS)
    passed = sum(1 for _, g, _ in ROWS if g)
    print("\n合计通过 %d / %d 项" % (passed, total), flush=True)
    print("【%s】专项D 自测%s" % ("PASS" if ok else "FAIL",
                                 "全部通过，可以去接硬件了" if ok else "有失败项，先修"), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
