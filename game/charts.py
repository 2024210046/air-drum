"""专项 D 的两张谱面（60 BPM 慢谱 / 90 BPM 快谱）。

写谱用「八分音符网格」的小节字符串，一个小节 8 格：
    L = 左手音符    R = 右手音符
    P = 双手齐敲（同一时刻左右各一个）
    . = 空

这样谱面是可以直接读、直接改的：改字符就能改节奏，不用碰时间换算。

速度约束（来自交接说明 + 固件实测）：
    固件最小间隔 230 ms → 单手最快约 4.3 次/秒；
    90 BPM 的十六分是 167 ms，会丢击，所以两张谱都只用八分及以上。
    60 BPM：八分 = 500 ms，单手连敲 = 2.0 次/秒
    90 BPM：八分 = 333 ms，单手连敲 = 3.0 次/秒   ← 都留了余量

D-1 要求「至少 2 张不同 BPM 谱面，包含左右交替、双手齐敲、单手连敲」：
    features() 会把这三类节奏数出来，d_check.py 用来自证达标。
"""

from engine import Chart, Note

BAR = 8          # 每小节 8 个八分格


# ---------------- 60 BPM：练习曲（慢，先把节奏敲清楚） ----------------
BARS_60 = [
    "........",      # 起手留一小节，等鼓点
    "L...R...",      # 左右交替（每拍一下）
    "L...R...",
    "L.R.L.R.",      # 八分交替
    "L.R.L.R.",
    "LLLL....",      # 左手连敲 4 下（2.0 次/秒）
    "RRRR....",      # 右手连敲 4 下
    "L...R...",
    "P...P...",      # 双手齐敲
    "L.R.P.R.",      # 交替里夹齐敲
    "P.....P.",      # 收尾齐敲
]

# ---------------- 90 BPM：进阶曲（快，考验连敲与齐敲） ----------------
BARS_90 = [
    "L..R..L.",      # 一拍一下的交替
    "L..R..L.",
    "L.R.L.R.",      # 八分交替（3 次/秒两只手轮着来）
    "L.R.L.R.",
    "LLL.....",      # 左手连敲 3 下（3.0 次/秒）
    "RRR.....",
    "P..P..P.",      # 连续齐敲
    "L.R.P.R.",
    "LLLL....",      # 左手连敲 4 下
    "RRRR....",
    "L.R.L.R.",
    "P...P...",
]


def build(name, bpm, bars, tag=""):
    """把字符谱翻译成 Chart。"""
    step = 60000.0 / bpm / 2.0        # 一个八分格多少毫秒
    notes = []
    idx = 0
    for b, row in enumerate(bars):
        row = row.replace(" ", "")
        if len(row) != BAR:
            raise ValueError("第 %d 小节长度是 %d，应为 %d：%r" % (b + 1, len(row), BAR, row))
        for k, ch in enumerate(row):
            t = (b * BAR + k) * step
            if ch == "L":
                notes.append(Note(idx, t, 1))
                idx += 1
            elif ch == "R":
                notes.append(Note(idx, t, 2))
                idx += 1
            elif ch == "P":
                notes.append(Note(idx, t, 1))
                idx += 1
                notes.append(Note(idx, t, 2))
                idx += 1
            elif ch == ".":
                continue
            else:
                raise ValueError("不认识的记号 %r（第 %d 小节第 %d 格）" % (ch, b + 1, k + 1))
    return Chart(name, bpm, notes, tag)


CHART_60 = build("练习曲 60BPM", 60, BARS_60, "60")
CHART_90 = build("进阶曲 90BPM", 90, BARS_90, "90")

CHARTS = [CHART_60, CHART_90]
BY_TAG = {c.tag: c for c in CHARTS}


def features(chart):
    """数出「左右交替 / 双手齐敲 / 单手连敲」各有多少处，用于 D-1 自证。"""
    beat = chart.beat_ms
    groups = []                       # [(t, hand)] hand: 1/2, 0 = 双手
    for n in chart.notes:
        if groups and abs(groups[-1][0] - n.t) < 1.0:
            groups[-1] = (groups[-1][0], 0)
        else:
            groups.append((n.t, n.hand))

    both = sum(1 for _, h in groups if h == 0)

    alt = 0
    for (t1, h1), (t2, h2) in zip(groups, groups[1:]):
        if h1 in (1, 2) and h2 in (1, 2) and h1 != h2 and (t2 - t1) <= 2.0 * beat:
            alt += 1

    roll = 0
    roll_runs = []
    run = 0
    for i, (t, h) in enumerate(groups):
        if h in (1, 2) and i > 0 and groups[i - 1][1] == h and (t - groups[i - 1][0]) <= 0.6 * beat:
            run += 1
        else:
            if run >= 2:
                roll += 1
                roll_runs.append(run + 1)
            run = 0
    if run >= 2:
        roll += 1
        roll_runs.append(run + 1)

    return {
        "notes": len(chart.notes),
        "L": chart.count[1],
        "R": chart.count[2],
        "seconds": chart.total_ms / 1000.0,
        "both": both,
        "alternate": alt,
        "roll": roll,
        "roll_runs": roll_runs,
        "ok": both > 0 and alt > 0 and roll > 0,
    }


def wrong_hand_pool(chart, window_ms=260.0):
    """能用来演示/测试错手的音符：只出一只手，而且附近没有另一只手的音符。

    双手齐敲那一对不能用 —— 那时候另一只手本来就有活干，拿它去敲是合法命中。
    游戏里的「故意错手」演示、以及 d_check.py 的 D-2 自测，都按这个池子取音符。
    """
    rights = [n for n in chart.notes if n.hand == 2]
    lefts = [n for n in chart.notes if n.hand == 1]
    pool = []
    for n in chart.notes:
        others = rights if n.hand == 1 else lefts
        if any(abs(m.t - n.t) < window_ms for m in others):
            continue
        pool.append(n)
    return pool


if __name__ == "__main__":
    # 直接跑本文件 = 打印两张谱面的体检表
    for c in CHARTS:
        f = features(c)
        print(c)
        print("  时长 %.1f s   左手 %d 音符 / 右手 %d 音符" % (f["seconds"], f["L"], f["R"]))
        print("  齐敲 %d 处 / 交替 %d 处 / 连敲 %d 段 %s" % (
            f["both"], f["alternate"], f["roll"], f["roll_runs"]))
        print("  三类节奏齐全：%s" % ("是" if f["ok"] else "否"))
