"""B7 端到端延迟外部实测：录音采集 + 起振峰配对分析（独立脚本，不参与发声主链路）。

两种测量模式
------------
dual（推荐，需双通道输入）：
    通道 0 = 触发/接触声道（槌上轻触开关/惯性开关，或贴槌的接触麦），记为 t0；
    通道 1 = 喇叭出声声道（贴喇叭/桌面麦），记为 t1。
    e2e = t1 − t0。两路同录，声卡/麦缓冲在相减中抵消。

touch（单声道接触声代理）：
    纯空气挥槌不发声，麦抓不到动作起点；故须敲在垫/桌面等硬质面上，留下接触声峰。
    同一声道内先出现短促接触峰 t0，随后出现鼓音峰 t1；脚本按时间窗把相邻峰配成对。
    注意：t0 是接触声代理，不等于肢体动作瞬间；接触声到麦的空气传播会计入 t0。

更准基准（不在本脚本内）：
    高速摄像 ≥120 fps（240 fps 一帧 ≈4.17 ms）逐帧对齐；或硬件回路——槌上惯性/轻触
    开关给硬线脉冲接示波器，同时采喇叭音频包络，波形前沿对齐。

用法
----
    # 注意：必须用本机正式 Python（D:\anaconda3\python.exe）跑录音；
    # 沙箱/runtime 进程的麦克风输入被隔离，会录到空端点（峰值近 0）。

    # 采集（双通道，15 秒自动停；--sec 0 为回车手动停）
    python b7_e2e.py record --mode dual --sec 15 --device 1
    # 单声道接触声代理
    python b7_e2e.py record --mode touch --sec 15

    # 分析（默认取最新 b7_e2e_*.wav）
    python b7_e2e.py analyze
    python b7_e2e.py analyze --wav b7_e2e_YYYYmmdd_HHMMSS.wav

输出（脚本同目录）：
    b7_e2e_YYYYmmdd_HHMMSS.wav   录音波形（双通道或单声道 44100）
    b7_e2e_YYYYmmdd_HHMMSS.meta  起点 epoch ms、采样率、设备、模式、声道、时长
"""
import argparse
import glob
import os
import time
from datetime import datetime

import numpy as np
import sounddevice as sd
import soundfile as sf

SR = 44100
HERE = os.path.dirname(os.path.abspath(__file__))

# 起振检测参数
WIN_MS = 10            # 帧长
THR_RATIO = 3.0       # 阈值 = 底噪中位 × 倍数
THR_FLOOR = 0.012     # 绝对阈值下限（远场轻接触声/小声鼓音适配）
MIN_GAP_DUAL_MS = 80.0   # dual 同声道两个起振峰最小间隔
MIN_GAP_TOUCH_MS = 20.0  # touch 接触峰/鼓音峰相邻，间隔需更短

# 端到端配对窗口（ms）：e2e 落在 [MIN, MAX] 内才记为有效对
E2E_MIN_MS = 15.0
E2E_MAX_MS = 250.0
LIMIT_MS = 60.0       # 任务书限值，取最大值判定


def detect_onsets(audio, sr, min_gap_ms=MIN_GAP_DUAL_MS):
    """返回起振采样索引列表（能量首次越阈的上升沿）。"""
    win = max(1, int(WIN_MS / 1000 * sr))
    n = len(audio) // win
    if n == 0:
        return []
    rms = np.array([np.sqrt(np.mean(audio[k * win:(k + 1) * win] ** 2))
                    for k in range(n)])
    floor = float(np.median(rms))
    thr = max(floor * THR_RATIO, THR_FLOOR)
    onsets = []
    onset_rms = []
    last = -10**9
    for k in range(1, n):
        if rms[k] >= thr and rms[k] > rms[k - 1]:
            idx = k * win
            if (idx - last) / sr * 1000 >= min_gap_ms:
                onsets.append(idx)
                onset_rms.append(float(rms[k]))
                last = idx
    return onsets, onset_rms


def merge_peaks(idx, rms, sr, gap_ms=60.0):
    """gap_ms 内的一串起振峰（同一鼓声包络的多帧）只留能量最大的一个。"""
    if not idx:
        return []
    kept = []
    cluster = [0]
    for i in range(1, len(idx)):
        if (idx[i] - idx[cluster[-1]]) / sr * 1000 <= gap_ms:
            cluster.append(i)
        else:
            best = max(cluster, key=lambda c: rms[c])
            kept.append(idx[best])
            cluster = [i]
    best = max(cluster, key=lambda c: rms[c])
    kept.append(idx[best])
    return kept


# ---------------- 采集 ----------------

def record(args):
    channels = 2 if args.mode == "dual" else 1
    buf = []
    t0_ms = time.time() * 1000
    go_flag = os.path.join(HERE, "b7_go.flag")
    stop_flag = os.path.join(HERE, "b7_stop.flag")
    for f in (go_flag, stop_flag):
        if os.path.exists(f):
            os.remove(f)

    def cb(indata, n_frames, time_info, status):
        buf.append(indata.copy())

    print("[B7-E2E 录音] 模式=%s 声道=%d 设备=%d 采样率=%d"
          % (args.mode, channels, args.device, SR), flush=True)
    print("[B7-E2E 录音] 待命：等待触发信号 b7_go.flag …", flush=True)
    while not os.path.exists(go_flag):
        time.sleep(0.2)

    stream = sd.InputStream(samplerate=SR, channels=channels, device=args.device,
                           dtype="float32", callback=cb)
    stream.start()
    t0_ms = time.time() * 1000
    print("[B7-E2E 录音] 开始敲击！录制中（停止信号 b7_stop.flag / 录满 %.0f s）" % args.sec, flush=True)

    if args.sec > 0:
        deadline = time.time() + args.sec
        while time.time() < deadline:
            if os.path.exists(stop_flag):
                break
            time.sleep(0.2)
    else:
        while not os.path.exists(stop_flag):
            time.sleep(0.2)

    stream.stop()
    stream.close()
    audio = np.concatenate(buf, axis=0)
    if audio.ndim == 1:
        audio = audio[:, None]

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    wav = os.path.join(HERE, "b7_e2e_%s.wav" % stamp)
    meta = os.path.splitext(wav)[0] + ".meta"
    sf.write(wav, audio, SR)
    dur = len(audio) / SR
    with open(meta, "w", encoding="utf-8") as f:
        f.write("t0_ms=%d\n" % int(t0_ms))
        f.write("sr=%d\n" % SR)
        f.write("device=%d\n" % args.device)
        f.write("mode=%s\n" % args.mode)
        f.write("channels=%d\n" % channels)
        f.write("dur=%.3f\n" % dur)
    print("[B7-E2E 录音] 已存 %s（%.2f 秒，峰值 %.3f）"
          % (os.path.basename(wav), dur, float(np.max(np.abs(audio)))), flush=True)
    print("[META] %s" % os.path.basename(meta), flush=True)


# ---------------- 分析 ----------------

def load_meta(wav):
    meta = os.path.splitext(wav)[0] + ".meta"
    m = {"t0_ms": 0, "sr": SR, "mode": "touch", "channels": 1}
    if os.path.exists(meta):
        for line in open(meta, encoding="utf-8"):
            line = line.strip()
            if "=" in line:
                k, v = line.split("=", 1)
                if k == "t0_ms":
                    m["t0_ms"] = int(v)
                elif k == "sr":
                    m["sr"] = int(v)
                elif k == "mode":
                    m["mode"] = v
                elif k == "channels":
                    m["channels"] = int(v)
    return m


def analyze_dual(audio, sr):
    """双通道：ch0 触发 t0，ch1 出声 t1，贪心最近配对。返回延迟 ms 列表。"""
    ch0 = audio[:, 0] if audio.ndim > 1 else audio
    ch1 = audio[:, 1] if audio.ndim > 1 else audio
    i0, r0 = detect_onsets(ch0, sr, MIN_GAP_DUAL_MS)
    i1, r1 = detect_onsets(ch1, sr, MIN_GAP_DUAL_MS)
    t0_idx = merge_peaks(i0, r0, sr)
    t1_idx = merge_peaks(i1, r1, sr)
    t1_ms = [i / sr * 1000 for i in t1_idx]
    used = [False] * len(t1_ms)
    delays = []
    pairs = []
    for i in t0_idx:
        best, best_d = -1, E2E_MAX_MS
        for j, p in enumerate(t1_ms):
            if used[j]:
                continue
            d = p - i / sr * 1000
            if E2E_MIN_MS <= d <= best_d:
                best, best_d = j, d
        if best >= 0:
            used[best] = True
            delays.append(best_d)
            pairs.append((i / sr * 1000, t1_ms[best], best_d))
    return delays, pairs, len(t0_idx), len(t1_idx)


def analyze_touch(audio, sr):
    """单声道：相邻峰配成 (接触, 鼓音)，保留时间窗内的对。"""
    mono = audio[:, 0] if audio.ndim > 1 else audio
    i0, r0 = detect_onsets(mono, sr, MIN_GAP_TOUCH_MS)
    idx = merge_peaks(i0, r0, sr)
    ms = [i / sr * 1000 for i in idx]
    delays, pairs = [], []
    k = 0
    while k < len(ms):
        j = k + 1
        while j < len(ms) and not (E2E_MIN_MS <= ms[j] - ms[k] <= E2E_MAX_MS):
            j += 1
        if j < len(ms):
            d = ms[j] - ms[k]
            delays.append(d)
            pairs.append((ms[k], ms[j], d))
            k = j + 1
        else:
            k += 1
    return delays, pairs, len(ms), len(ms)


def analyze(args):
    wav = args.wav or sorted(glob.glob(os.path.join(HERE, "b7_e2e_*.wav")))[-1]
    m = load_meta(wav)
    audio, sr = sf.read(wav)
    if audio.ndim == 1:
        audio = audio[:, None]
    mode = m["mode"]

    if mode == "dual" and audio.shape[1] >= 2:
        delays, pairs, n0, n1 = analyze_dual(audio, sr)
        src = "双通道：ch0 触发 → ch1 出声"
    else:
        delays, pairs, n0, n1 = analyze_touch(audio, sr)
        src = "单声道接触声代理：接触峰 → 鼓音峰"

    print("录音：%s" % os.path.basename(wav))
    print("方式：%s" % src)
    print("起振峰：触发侧 %d，出声侧 %d；有效配对 %d" % (n0, n1, len(delays)))
    if not delays:
        print("无有效配对样本（检查接触声/鼓音是否都被检出，或调宽窗口 --min/--max）")
        return

    d = np.array(delays)
    d_sorted = np.sort(d)
    p95 = d_sorted[min(len(d_sorted) - 1, int(len(d_sorted) * 0.95))]
    print("\n端到端延迟（出声 − 触发，ms）：")
    print("  平均 %.1f  中位 %.1f  P95 %.1f  最小 %.1f  最大 %.1f"
          % (d.mean(), np.median(d), p95, d.min(), d.max()))
    print("  限值 %.0fms：%s（取最大 %.1fms）"
          % (LIMIT_MS, "达标" if d.max() <= LIMIT_MS else "未达标", d.max()))
    print("\n逐对明细（t0 ms, t1 ms, 延迟 ms）：")
    for t0, t1, dd in pairs:
        print("  %7.1f  %7.1f  %7.1f" % (t0, t1, dd))
    print("\n口径注记：")
    print("  · t0 为接触声/触发声道峰，非肢体动作瞬间；纯空气挥槌无声，必须留接触声或接硬线触发。")
    print("  · 同录两路的声卡/麦缓冲在相减中抵消；接触声到麦的空气传播仍会计入 t0。")
    print("  · 更准基准：高速摄像 ≥120 fps，或硬件回路硬线脉冲 + 喇叭包络示波器对齐。")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    pr = sub.add_parser("record", help="录音采集")
    pr.add_argument("--mode", choices=["dual", "touch"], default="touch")
    pr.add_argument("--sec", type=float, default=0, help="秒数，0=回车手动停")
    pr.add_argument("--prep", type=float, default=5, help="开录前准备秒数")
    pr.add_argument("--device", type=int, default=1)
    pr.set_defaults(func=record)

    pa = sub.add_parser("analyze", help="分析最新或指定 wav")
    pa.add_argument("--wav", default="")
    pa.set_defaults(func=analyze)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
