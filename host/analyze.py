"""验收日志自动评分（按《大作业任务书》三、统一测试协议）

日志格式（由 空气鼓桥接.py 写）：
    HIT, <槌编号>, <毫秒时间戳>, <velocity>, <音区名>

用法：
    python analyze.py b1 hits_B1.txt
    python analyze.py b2 hits_B2.txt --stick 1 --expect 20
    python analyze.py b3 hits_B3.txt
    python analyze.py b4 hits_b4_light.txt hits_b4_mid.txt hits_b4_heavy.txt
    python analyze.py b5 hits_B5.txt --stick 1
    python analyze.py b6 hits_B6.txt --pairs 10
    python analyze.py all 验收数据目录      # 目录里按 b2/b3/b4_light... 命名，一次全算
"""

import os
import sys
from collections import defaultdict


def load(path):
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line.startswith("HIT"):
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 5:
                continue
            rows.append({
                "stick": int(parts[1]),
                "ts": int(parts[2]),
                "vel": int(parts[3]),
                "name": parts[4],
            })
    rows.sort(key=lambda r: r["ts"])
    return rows


def by_stick(rows):
    d = defaultdict(list)
    for r in rows:
        d[r["stick"]].append(r)
    return d


# ---------------- B1 两槌可区分 ----------------
def b1(*paths):
    """两只槌都出现过，且音色集合不完全相同"""
    seen = defaultdict(set)
    cnt = defaultdict(int)
    for p in paths:
        for r in load(p):
            seen[r["stick"]].add(r["name"])
            cnt[r["stick"]] += 1
    if 1 not in seen or 2 not in seen:
        return "B1", False, "只出现了 %s 号槌（需要两槌都有记录）" % sorted(seen.keys())
    same = seen[1] == seen[2]
    mk = {1: "、".join(sorted(seen[1])), 2: "、".join(sorted(seen[2]))}
    msg = "1号[%s] %d击；2号[%s] %d击；%s" % (
        mk[1], cnt[1], mk[2], cnt[2],
        "音色相同，无法区分" if same else "音色不同，可区分")
    return "B1", (not same), msg


# ---------------- B2 检出率 ----------------
def b2(path, stick=1, expect=20, beat=1000):
    """按任务书三、统一测试协议：
    相邻两击 Δt：≈1000 为正常；2000 漏 1 击；3000 漏 2 击 → round(Δt/beat)-1 累加；
    Δt < 300 ms 记 1 次重复触发（同时计入 B3 的误触发）。
    检出率 = (应打 - 漏击) / 应打
    """
    rows = [r for r in load(path) if r["stick"] == stick]
    if len(rows) < 2:
        return "B2", False, "该槌只有 %d 行记录，不够算" % len(rows)

    miss = 0
    repeat = 0
    for a, b in zip(rows, rows[1:]):
        dt = b["ts"] - a["ts"]
        if dt < 300:
            repeat += 1
            continue
        k = int(round(dt / float(beat))) - 1
        if k > 0:
            miss += k

    # 日志行数本身不足时，缺的那些也要算漏（否则只敲 3 下也会显示 100%）
    if len(rows) < expect:
        miss = max(miss, expect - len(rows))

    rate = (expect - miss) / float(expect) * 100.0
    ok = rate >= 90.0
    msg = "检出率 %.1f%%（应打 %d，实到 %d，漏 %d，重复触发 %d）" % (
        rate, expect, len(rows), miss, repeat)
    return "B2", ok, msg


# ---------------- B3 误触发 ----------------
def count_repeat(path, stick=1, gap=300):
    """B2 日志里 Δt<300ms 的重复触发次数（按协议同时计入 B3 误触发）。"""
    rows = [r for r in load(path) if r["stick"] == stick]
    return sum(1 for a, b in zip(rows, rows[1:]) if b["ts"] - a["ts"] < gap)


def b3(path, repeat=0):
    rows = load(path)
    n = len(rows) + repeat
    note = "" if repeat == 0 else "（含 B2 重复触发 %d 次）" % repeat
    return "B3", n <= 3, "60 秒内 %d 行 HIT%s，合计 %d（上限 3）" % (len(rows), note, n)


# ---------------- B4 力度分级 ----------------
def b4(p_light, p_mid, p_heavy):
    if not (p_light and p_mid and p_heavy):
        return "B4", False, "缺轻/中/重某一档的日志文件"

    def mean(p):
        rows = load(p)
        return (sum(r["vel"] for r in rows) / len(rows) if rows else 0.0), len(rows)

    ml, nl = mean(p_light)
    mm, nm = mean(p_mid)
    mh, nh = mean(p_heavy)
    ok = ml < mm < mh and min(nl, nm, nh) > 0
    msg = "均值 轻=%.1f(%d击) 中=%.1f(%d击) 重=%.1f(%d击)" % (ml, nl, mm, nm, mh, nh)
    return "B4", ok, msg


# ---------------- B5 滚奏速度 ----------------
def b5(path, stick=1, window_ms=None):
    """按任务书：速度 = (N-1)/(t末-t首)×1000。
    加 --window 时改用窗口内最密一段（只作参考，判定仍按官方口径）。"""
    rows = [r for r in load(path) if r["stick"] == stick]
    if len(rows) < 3:
        return "B5", False, "该槌只有 %d 行记录" % len(rows)

    if window_ms:
        best = 0.0
        info = ""
        j = 0
        for i in range(len(rows)):
            while j < len(rows) and rows[j]["ts"] - rows[i]["ts"] <= window_ms:
                j += 1
            n = j - i
            if n >= 2:
                span = (rows[j - 1]["ts"] - rows[i]["ts"]) / 1000.0
                if span > 0 and (n - 1) / span > best:
                    best = (n - 1) / span
                    info = "%d 击 / %.2f 秒" % (n, span)
        return "B5", best >= 4.0, "参考：窗口内最快 %.2f 次/秒（%s）" % (best, info or "数据太少")

    span = (rows[-1]["ts"] - rows[0]["ts"]) / 1000.0
    if span <= 0:
        return "B5", False, "时间戳异常"
    speed = (len(rows) - 1) / span
    return "B5", speed >= 4.0, "%.2f 次/秒（%d 击 / %.2f 秒）" % (speed, len(rows), span)


# ---------------- B6 双槌同时 ----------------
def b6(path, pairs=10, window=50):
    rows = load(path)
    used = [False] * len(rows)
    got = 0
    detail = []
    for i in range(len(rows)):
        if used[i]:
            continue
        for j in range(i + 1, len(rows)):
            if used[j]:
                continue
            if rows[j]["ts"] - rows[i]["ts"] > window:
                break
            if rows[j]["stick"] != rows[i]["stick"]:
                used[i] = used[j] = True
                got += 1
                detail.append("%d/%d → Δ=%dms" % (rows[i]["stick"], rows[j]["stick"],
                                                  rows[j]["ts"] - rows[i]["ts"]))
                break
    need = int(round(pairs * 0.8))
    msg = "配对 %d/%d（需要 ≥%d）" % (got, pairs, need)
    if detail:
        msg += "；已配时差 " + ", ".join(detail)
    return "B6", got >= need, msg


# ---------------- B7 端到端延迟 ----------------
def load_lat(path):
    rows = []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line.startswith("LAT"):
            continue
        p = [x.strip() for x in line.split(",")]
        # LAT, stick, t_rx, t_play, e2e, rx
        rows.append({"stick": int(p[1]), "t_rx": float(p[2]),
                     "t_play": float(p[3]), "e2e": float(p[4]), "rx": float(p[5])})
    return rows


def b7(path, stick=None, limit=60):
    rows = load_lat(path)
    if stick:
        rows = [r for r in rows if r["stick"] == stick]
    if not rows:
        return "B7", False, "无延迟记录"
    e2e = [r["e2e"] for r in rows]
    avg = sum(e2e) / len(e2e)
    mx = max(e2e)
    ok = mx <= limit
    return "B7", ok, "端到端 平均 %.1fms 最大 %.1fms（限值 %dms，%d 次）" % (avg, mx, limit, len(rows))


# ---------------- 综合 ----------------
def print_row(tag, ok, msg):
    print("%-4s %-4s %s" % (tag, "通过" if ok else "未过", msg))


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return

    cmd = args[0].lower()

    def opt(name, default=None, cast=int):
        if name in args:
            return cast(args[args.index(name) + 1])
        return default

    if cmd == "b1":
        print_row(*b1(*args[1:]))
    elif cmd == "b2":
        print_row(*b2(args[1], opt("--stick", 1), opt("--expect", 20), opt("--beat", 1000)))
    elif cmd == "b3":
        print_row(*b3(args[1]))
    elif cmd == "b4":
        print_row(*b4(args[1], args[2], args[3]))
    elif cmd == "b5":
        print_row(*b5(args[1], opt("--stick", 1), opt("--window", None)))
    elif cmd == "b6":
        print_row(*b6(args[1], opt("--pairs", 10)))
    elif cmd == "b7":
        print_row(*b7(args[1], opt("--stick", None, cast=int)))
    elif cmd == "all":
        d = args[1]
        files = {f.lower(): os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".txt")}

        def pick(prefix):
            best = None
            for k, v in files.items():
                if prefix in k and "hits_" in k:
                    if best is None or os.path.getmtime(v) > os.path.getmtime(best):
                        best = v
            return best

        results = []
        print("=== 空气鼓验收汇总（%s） ===" % d)

        b2p = pick("b2")
        repeat = 0
        if b2p:
            results.append(b2(b2p, opt("--stick", 1), opt("--expect", 20)))
            repeat = count_repeat(b2p, opt("--stick", 1))
        b3p = pick("b3")
        if b3p:
            results.append(b3(b3p, repeat))
        if pick("b4_light"):
            results.append(b4(pick("b4_light"), pick("b4_mid"), pick("b4_heavy")))
        b5p = pick("b5")
        if b5p:
            results.append(b5(b5p, opt("--stick", 1)))
        b6p = pick("b6")
        if b6p:
            results.append(b6(b6p, opt("--pairs", 10)))
        b1p = b6p or b2p
        if b1p:
            results.append(b1(b1p))

        if not results:
            print("目录里没找到 b1/b2/b3/b4/b5/b6 命名的日志")
            return

        for tag, ok, msg in sorted(results):
            print_row(tag, ok, msg)

        passed = sum(1 for _, ok, _ in results if ok)
        print("")
        print("合计通过 %d / %d 项" % (passed, len(results)))
        lack = [x for x in ("b2", "b3", "b4_light", "b5", "b6") if pick(x) is None]
        if lack:
            print("缺数据：%s" % "、".join(lack))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()