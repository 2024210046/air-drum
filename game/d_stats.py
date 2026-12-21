#!/usr/bin/env python3
"""判定日志统计：看偏差分布，判断延迟补偿还要不要调。

用法：
    python d_stats.py                              # 自动挑同目录最新的 d_judge_*.txt
    python d_stats.py d_judge_60_20261220_233619_280.txt

看什么：
    · 结果分布：Perfect / Good / 错手 / 偏差过大 / 漏击
    · 命中音符（Perfect+Good）的偏差 Δt 中位数 —— 这就是整体偏早/偏晚多少
    · 建议延迟补偿 = 当前补偿 + 中位数（四舍五入）

注意：这里只统计「已经被判成命中」的音符的偏差。全是 Miss 的局没有参考意义。
"""

import glob
import os
import statistics
import sys


def newest_log():
    here = os.path.dirname(os.path.abspath(__file__))
    files = glob.glob(os.path.join(here, "d_judge_*.txt"))
    if not files:
        return None
    return max(files, key=os.path.getmtime)


def parse(path):
    head, rows, acc, summary = [], [], [], ""
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line.startswith("# 判定参数") or line.startswith("# 专项D"):
                head.append(line)
            elif line.startswith("# ACC"):
                acc.append(line)
            elif line.startswith("# SUMMARY"):
                summary = line
            elif line.startswith("JUDGE"):
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 8:
                    continue
                try:
                    delta = int(parts[7]) if parts[7] not in ("miss", "-") else None
                except ValueError:
                    delta = None
                rows.append({"idx": parts[1], "hand": parts[2], "result": parts[3],
                             "reason": parts[4], "t": parts[5], "hit": parts[6],
                             "delta": delta})
    return head, rows, acc, summary


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else newest_log()
    if not path or not os.path.exists(path):
        print("没找到 d_judge_*.txt，先在游戏里打一局")
        return 1

    head, rows, acc, summary = parse(path)
    print("日志：%s\n" % os.path.basename(path))
    for h in head:
        print(" ", h)
    print()

    if not rows:
        print("这份日志里没有 JUDGE 行")
        return 1

    res = [r["result"] for r in rows]
    n = len(rows)
    print("判定分布（共 %d 个音符）：" % n)
    for k in ("Perfect", "Good", "Miss"):
        print("  %-8s %3d  (%.1f%%)" % (k, res.count(k), res.count(k) * 100.0 / n))
    wrong = sum(1 for r in rows if r["result"] == "Miss" and r["reason"] == "错手")
    off = sum(1 for r in rows if r["result"] == "Miss" and r["reason"] == "偏差过大")
    leak = sum(1 for r in rows if r["result"] == "Miss" and r["reason"] == "漏击")
    print("  Miss 拆分：错手 %d / 偏差过大 %d / 漏击 %d" % (wrong, off, leak))
    for h in acc:
        print(" ", h)

    for hand in ("L", "R"):
        part = [r for r in rows if r["hand"] == hand]
        hit = [r for r in part if r["result"] in ("Perfect", "Good")]
        print("\n%s 手：%d 个音符，命中 %d（%.1f%%）" % (
            "左" if hand == "L" else "右", len(part), len(hit),
            len(hit) * 100.0 / max(1, len(part))))
        if hit:
            ds = [r["delta"] for r in hit if r["delta"] is not None]
            if ds:
                print("    偏差 Δt：中位 %+d ms   均值 %+.1f ms   范围 %+d ~ %+d ms" % (
                    statistics.median(ds), sum(ds) / len(ds), min(ds), max(ds)))

    ds = [r["delta"] for r in rows if r["result"] in ("Perfect", "Good") and r["delta"] is not None]
    if not ds:
        print("\n这局没有命中音符，没法给延迟补偿建议。")
        return 0

    med = statistics.median(ds)
    cur = None
    for h in head:
        if "latency_comp=" in h:
            try:
                cur = float(h.split("latency_comp=")[1].split("ms")[0])
            except Exception:
                cur = None
    print("\n全部命中音符 %d 个：偏差中位 %+d ms，均值 %+.1f ms" % (
        len(ds), med, sum(ds) / float(len(ds))))

    buckets = [(-999, -120), (-120, -60), (-60, -30), (-30, 0), (0, 30), (30, 60), (60, 120), (120, 999)]
    labels = ["<-120", "-120~-60", "-60~-30", "-30~0", "0~30", "30~60", "60~120", ">120"]
    print("\n偏差直方图（命中音符）：")
    for (lo, hi), lab in zip(buckets, labels):
        c = sum(1 for d in ds if lo <= d < hi)
        bar = "#" * int(round(c * 30.0 / max(1, len(ds))))
        print("  %9s  %2d  %s" % (lab + "ms", c, bar))

    if cur is not None:
        sug = int(round(cur + med))
        print("\n当前延迟补偿 %.0f ms，偏差中位 %+d ms → 建议下次用 --latency %d" % (cur, med, sug))
        if abs(med) <= 15:
            print("（中位数在 ±15 ms 内，说明当前补偿已经合适，不用调）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
