"""方案二：环回法测喇叭段纯延迟（分段估计补全内部口径盲区）。

两路同步采集
------------
- loopback 路：WASAPI loopback 抓 Realtek 扬声器渲染流（电信号/系统播放流），记 t_loop；
- mic 路：板载麦克风阵列，录喇叭实际声波，记 t_mic。
喇叭段纯延迟 = t_mic − t_loop（声卡输出/振膜/空气/麦 ADC 合计）。

口径边界
--------
- 这一段补的是"播放流 → 麦克风拾到"的喇叭段；不含板内 IMU 检测、BLE 空中传输；
- 与桥接内部日志段（t_play − t_rx）分段相加，可得"BLE 到达桥接 → 麦拾到"的分段估计；
- WASAPI loopback 抓的是渲染流，含软件混音缓冲；两路启动固定偏置用自检基线标定。

用法（anaconda python）
----------------------
    python b7_loopback.py probe                     # 双路电平/自检基线
    python b7_loopback.py record --sec 8           # 采集（本地播放自检序列）
    python b7_loopback.py analyze                   # 分析最新录音
"""
import argparse, glob, os, time, queue
import numpy as np
import sounddevice as sd
import soundfile as sf
import pyaudiowpatch as pyaudio

HERE = os.path.dirname(os.path.abspath(__file__))
SR_MIC = 44100
MIC_DEV = 1

WIN_MS = 10
THR_FLOOR = 0.015
THR_RATIO = 3.5
MIN_GAP_MS = 120.0
# 喇叭段合理区间（ms）：麦比环回晚，落在 [5, 100]
D_MIN, D_MAX = 5.0, 100.0


def detect(audio, sr, min_gap_ms=MIN_GAP_MS):
    win = max(1, int(WIN_MS / 1000 * sr))
    n = len(audio) // win
    if n == 0: return [], []
    rms = np.array([np.sqrt(np.mean(audio[k*win:(k+1)*win]**2)) for k in range(n)])
    floor = float(np.median(rms)); thr = max(floor*THR_RATIO, THR_FLOOR)
    idx, amp, last = [], [], -10**9
    for k in range(1, n):
        if rms[k] >= thr and rms[k] > rms[k-1]:
            i = k*win
            if (i-last)/sr*1000 >= min_gap_ms:
                idx.append(i); amp.append(float(rms[k])); last = i
    # 60ms 内多帧合并留峰
    kept_i, kept_a = [], []
    for i, a in zip(idx, amp):
        if kept_i and (i-kept_i[-1])/sr*1000 <= MIN_GAP_MS:
            if a > kept_a[-1]: kept_i[-1], kept_a[-1] = i, a
        else:
            kept_i.append(i); kept_a.append(a)
    return kept_i, kept_a


def loopback_device():
    p = pyaudio.PyAudio()
    lb = [d for d in p.get_loopback_device_info_generator() if "Realtek" in d['name']]
    if not lb: raise RuntimeError("找不到 Realtek loopback 设备")
    return p, lb[0]


def play_seq(sr=44100, sec=8.0, n=6, gap=1.2, onset=0.8, f0=60.0):
    """本地自检鼓音序列（近底鼓低频包络）。"""
    out = np.zeros(int(sr*sec))
    for k in range(n):
        c = int(onset + k*gap*sr)
        dur = int(0.25*sr)
        if c+dur > len(out): break
        t = np.arange(dur)/sr
        out[c:c+dur] += np.sin(2*np.pi*f0*t)*np.exp(-t*18)
    return out


def record(args):
    p, lb = loopback_device()
    sr_lb = int(lb['defaultSampleRate']); ch_lb = lb['maxInputChannels']
    print("[环回] %s sr=%d ch=%d" % (lb['name'], sr_lb, ch_lb), flush=True)

    # 麦缓冲
    mic_q = queue.Queue()
    def mic_cb(indata, nf, ti, status):
        mic_q.put(indata.copy())
    mic_stream = sd.InputStream(samplerate=SR_MIC, channels=4, device=MIC_DEV,
                               dtype="float32", callback=mic_cb)
    lb_stream = p.open(format=pyaudio.paFloat32, channels=ch_lb, rate=sr_lb,
                       input=True, input_device_index=lb['index'], frames_per_buffer=1024)
    mic_stream.start(); lb_stream.start_stream()
    time.sleep(0.6)  # 等两路流缓冲稳定，避开启动丢帧
    t0 = time.time()*1000
    print("[采集] 开始，录制 %.0fs …" % args.sec, flush=True)

    seq = play_seq(sec=args.sec)
    sd.play(seq, SR_MIC, device=4)

    lb_frames = []
    n_lb = int(sr_lb*args.sec)
    got = 0
    while got < n_lb:
        f = lb_stream.read(1024, exception_on_overflow=False)
        lb_frames.append(f)
        got += len(f)//(ch_lb*4)
    sd.wait(); sd.stop()
    mic_stream.stop(); lb_stream.stop_stream()
    mic_stream.close(); lb_stream.close()

    mic_buf = []
    while not mic_q.empty(): mic_buf.append(mic_q.get())
    mic = np.concatenate(mic_buf, axis=0) if mic_buf else np.zeros((0,4))
    # 麦取能量最大通道
    if mic.ndim > 1 and mic.shape[1] > 1:
        c = int(np.argmax([np.max(np.abs(mic[:,k])) for k in range(mic.shape[1])]))
        mic_x = mic[:, c]
    else:
        mic_x = mic.reshape(-1)
    raw = b"".join(lb_frames)
    lb_a = np.frombuffer(raw, dtype="float32").reshape(-1, ch_lb)
    lb_x = lb_a[:, 0]

    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = os.path.join(HERE, "b7_lb_%s" % stamp)
    sec = min(len(lb_x)/sr_lb, len(mic_x)/SR_MIC)
    lb_save = lb_x[:int(sr_lb*sec)]
    mic_save = mic_x[:int(SR_MIC*sec)]
    sf.write(base+"_lb.wav", lb_save, sr_lb)
    sf.write(base+"_mic.wav", mic_save, SR_MIC)
    meta = base+".meta"
    with open(meta, "w", encoding="utf-8") as f:
        f.write("t0_ms=%d\nlb_sr=%d\nmic_sr=%d\nlb_ch=%d\nsec=%.3f\n" % (t0, sr_lb, SR_MIC, ch_lb, sec))
    print("[采集] 存 b7_lb_%s（%.2fs）环回 peak=%.3f 麦 peak=%.3f" % (
        stamp, sec, float(np.max(np.abs(lb_save))), float(np.max(np.abs(mic_save)))), flush=True)
    p.terminate()


def analyze(args):
    if args.wav:
        base = args.wav
    else:
        base = sorted(glob.glob(os.path.join(HERE, "b7_lb_*_lb.wav")))[-1][:-7]
    lb_wav = base+"_lb.wav"; mic_wav = base+"_mic.wav"
    meta = base+".meta"
    m = {}
    if os.path.exists(meta):
        for line in open(meta, encoding="utf-8"):
            if "=" in line:
                k,v=line.strip().split("=",1); m[k]=v
    sr_lb=int(m.get("lb_sr",48000)); sr_mic=int(m.get("mic_sr",SR_MIC))
    lb_x,_=sf.read(lb_wav); mic_x,_=sf.read(mic_wav)
    il, al = detect(lb_x, sr_lb)
    im, am = detect(mic_x, sr_mic)
    t_lb = [i/sr_lb*1000 for i in il]
    t_mic = [i/sr_mic*1000 for i in im]
    used=[False]*len(t_mic); delays=[]; pairs=[]
    for tl in t_lb:
        best,bd=-1,D_MAX
        for j,tm in enumerate(t_mic):
            if used[j]: continue
            d=tm-tl
            if D_MIN<=d<=bd: best,bd=j,d
        if best>=0:
            used[best]=True; delays.append(bd); pairs.append((tl,t_mic[best],bd))
    print("录音:",os.path.basename(base))
    print("环回峰 %d，麦峰 %d，有效配对 %d" % (len(t_lb),len(t_mic),len(delays)))
    if delays:
        d=np.array(delays)
        print("喇叭段延迟（麦−环回）ms：平均 %.1f 中位 %.1f 最小 %.1f 最大 %.1f"%(
            d.mean(),np.median(d),d.min(),d.max()))
        for tl,tm,dd in pairs: print("  环回%7.1f  麦%7.1f  %7.1f"%(tl,tm,dd))
    else:
        print("无有效配对：检查环回/麦是否都出声，或调宽 D_MIN/D_MAX")


def main():
    ap=argparse.ArgumentParser()
    sub=ap.add_subparsers(dest="cmd",required=True)
    pr=sub.add_parser("record"); pr.add_argument("--sec",type=float,default=8.0); pr.set_defaults(func=record)
    pa=sub.add_parser("analyze"); pa.add_argument("--wav",default=""); pa.set_defaults(func=analyze)
    args=ap.parse_args(); args.func(args)


if __name__=="__main__":
    main()
