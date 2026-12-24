"""空气鼓 双槌桥接 + 验收日志（Windows）

功能：
  1) 同时连两只鼓槌（AirDrum-1 / AirDrum-2），按广播名区分槌编号
  2) 收到音符就用本机合成播放（力度决定音量）
  3) 每收到一个音符，立刻按任务书格式写一行验收日志：
        HIT, <槌编号>, <毫秒时间戳>, <velocity>, <音区/音色名>
     时间戳在接收端打（time.time()*1000），两槌共用同一个时钟 —— 满足 B7

用法：
    python 空气鼓桥接.py                       # 普通模式，日志写到 hits_时间.txt
    python 空气鼓桥接.py --session B2          # 验收模式：日志写到 hits_B2_时间.txt
    python 空气鼓桥接.py --no-log               # 只出声不记日志

日志：同目录 hits[_会话名]_YYYYmmdd_HHMMSS.txt，屏幕上同步打印。
"""

import asyncio
import math
import os
import queue
import random
import sys
import threading
import time
from array import array
from datetime import datetime

from bleak import BleakScanner, BleakClient

CHR = "7772e5db-3868-4112-a1a9-f2669d106bf3"
# 1 号槌同时认 "AirDrum-1"（我们的固件）和 "AirDrum"（原版 v9，无编号）
STICK_NAMES = {1: ("AirDrum-1", "AirDrum"), 2: ("AirDrum-2",)}
STICK_LABEL = {1: "AirDrum-1/AirDrum", 2: "AirDrum-2"}

SR = 44100
AUDIO_Q = queue.Queue(maxsize=256)
_audio_ready = {"ok": False}
_sounds = {}
LAT_LOG = None          # v3: B7 延迟记录器，main 里赋值

# 音区名（写进日志，也是屏幕上看到的名字）
NOTE_NAME = {
    36: "底鼓", 38: "军鼓", 49: "吊镲",
    41: "落地嗵", 45: "中嗵", 51: "开镲",
}


# ============ 声音合成（16bit 单声道） ============
def _env(i, n, rate):
    return math.exp(-(i / SR) * rate)


def _gen_kick():
    n = int(SR * 0.40)
    a = array("h")
    ph1 = ph2 = 0.0
    lp1 = lp2 = 0.0
    for i in range(n):
        t = i / SR
        ph1 += 2.0 * math.pi * 58.0 / SR
        ph2 += 2.0 * math.pi * 45.0 / SR
        w = random.uniform(-1.0, 1.0)
        lp1 = 0.62 * lp1 + 0.38 * w
        lp2 = 0.92 * lp2 + 0.08 * w
        eb = _env(i, n, 9.0)
        s = (math.sin(ph1) * 0.92 + math.sin(ph2) * 0.55) * eb
        s += lp1 * 0.42 * _env(i, n, 24.0) + lp2 * 0.55 * eb
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_snare():
    n = int(SR * 0.22)
    a = array("h")
    ph = 0.0
    for i in range(n):
        t = i / SR
        ph += 2.0 * math.pi * 190.0 / SR
        w = random.uniform(-1.0, 1.0)
        body = math.sin(ph) * 0.45 * _env(i, n, 30.0)
        noise = w * 0.75 * _env(i, n, 22.0)
        s = body + noise
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_tom(freq, dur):
    n = int(SR * dur)
    a = array("h")
    ph = 0.0
    ph2 = 0.0
    for i in range(n):
        t = i / SR
        f = freq * (1.0 + 0.45 * math.exp(-t * 26.0))     # 起音略高，听感像鼓皮
        ph += 2.0 * math.pi * f / SR
        ph2 += 2.0 * math.pi * f * 1.52 / SR
        s = (math.sin(ph) * 0.95 + math.sin(ph2) * 0.28) * _env(i, n, 8.5)
        s += random.uniform(-1.0, 1.0) * 0.18 * _env(i, n, 40.0)
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_cymbal(dur=0.55, rate=7.0, ring=1.0):
    n = int(SR * dur)
    a = array("h")
    prev = 0.0
    for i in range(n):
        t = i / SR
        e = _env(i, n, rate)
        w = random.uniform(-1.0, 1.0)
        hp = w - prev
        prev = w
        r = (0.30 * math.sin(2 * math.pi * 2650.0 * t)
             + 0.22 * math.sin(2 * math.pi * 3480.0 * t + 1.1)
             + 0.16 * math.sin(2 * math.pi * 5260.0 * t + 2.3)) * ring
        s = (hp * 0.95 + r) * e
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_openhat(dur=0.75, rate=5.0):
    """开镲：以高频噪声为主体（二阶差分做高通），金属分音只留一点点做“亮”，
    尾巴 0.7 秒左右，听起来是“嚓——”，不是“叮”。"""
    n = int(SR * dur)
    a = array("h")
    prev = 0.0
    prev2 = 0.0
    ph1 = ph2 = ph3 = 0.0
    for i in range(n):
        t = i / SR
        e = _env(i, n, rate)
        w = random.uniform(-1.0, 1.0)
        hp = w - prev
        prev = w
        hp2 = hp - prev2
        prev2 = hp
        ph1 += 2 * math.pi * 3170.0 / SR
        ph2 += 2 * math.pi * 4480.0 / SR
        ph3 += 2 * math.pi * 6350.0 / SR
        metal = (math.sin(ph1) * 0.10 + math.sin(ph2) * 0.07 + math.sin(ph3) * 0.05)
        s = (hp2 * 0.50 + hp * 0.40 + metal) * e
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_ride(dur=0.90, rate=3.2):
    """叮叮镲：几个强金属分音 + 极短起音，和吊镲的白噪"哗"明显不同"""
    n = int(SR * dur)
    a = array("h")
    ph1 = ph2 = ph3 = ph4 = 0.0
    for i in range(n):
        t = i / SR
        e = _env(i, n, rate)
        ph1 += 2 * math.pi * 1180.0 / SR
        ph2 += 2 * math.pi * 1730.0 / SR
        ph3 += 2 * math.pi * 2640.0 / SR
        ph4 += 2 * math.pi * 3950.0 / SR
        s = (math.sin(ph1) * 0.52 + math.sin(ph2) * 0.30
             + math.sin(ph3) * 0.20 + math.sin(ph4) * 0.12) * e
        s += random.uniform(-1.0, 1.0) * 0.06 * _env(i, n, 55.0)
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _audio_worker():
    """pygame 必须在独立线程里初始化，否则主线程的 COM 会被改成 STA，bleak 会报错。"""
    try:
        import pygame
        pygame.mixer.pre_init(SR, -16, 1, 256)
        pygame.mixer.init(SR, -16, 1, 256)
        pygame.mixer.set_num_channels(16)
        _sounds[36] = pygame.mixer.Sound(buffer=_gen_kick())
        _sounds[38] = pygame.mixer.Sound(buffer=_gen_snare())
        _sounds[41] = pygame.mixer.Sound(buffer=_gen_tom(85.0, 0.34))
        _sounds[45] = pygame.mixer.Sound(buffer=_gen_tom(128.0, 0.28))
        _sounds[49] = pygame.mixer.Sound(buffer=_gen_cymbal(0.55, 7.0, 1.0))
        _sounds[51] = pygame.mixer.Sound(buffer=_gen_openhat(0.75, 5.0))
        _audio_ready["ok"] = True
        print("[AUDIO] 本地合成就绪（6 音色，16 通道）", flush=True)
    except Exception as e:
        print("[AUDIO] 初始化失败：", e, flush=True)
        return

    while True:
        stick, note, vel, t_mcu_pc, t_rx = AUDIO_Q.get()
        t_play = time.time() * 1000
        if LAT_LOG is not None and t_mcu_pc is not None:
            LAT_LOG.lat(stick, t_rx, t_play, t_play - t_mcu_pc, t_rx - t_mcu_pc)
        snd = _sounds.get(note)
        if snd is None:
            continue
        v = 0.12 + 0.88 * min(1.0, max(0.0, vel / 127.0)) ** 1.6
        if note in (49, 51):
            v *= 0.80
        ch = snd.play()
        if ch is not None:
            ch.set_volume(v)


# ============ 验收日志 ============
class HitLog:
    def __init__(self, path):
        self.f = open(path, "w", encoding="utf-8", buffering=1)
        self.n = 0
        self.path = path

    def hit(self, stick, vel, note):
        ts = int(time.time() * 1000)
        name = NOTE_NAME.get(note, "note%d" % note)
        line = "HIT, %d, %d, %d, %s" % (stick, ts, vel, name)
        self.f.write(line + "\n")
        self.n += 1
        print(line, flush=True)


class LatLog:
    """B7 端到端延迟记录（独立文件，不动 HIT 固定格式）"""
    def __init__(self, path):
        self.f = open(path, "w", encoding="utf-8", buffering=1)

    def lat(self, stick, t_rx, t_play, e2e, rx):
        self.f.write("LAT, %d, %d, %d, %.1f, %.1f\n" % (stick, t_rx, t_play, e2e, rx))


# ============ MIDI 解析 ============
def parse_midi(data):
    """返回 [(status, note, velocity, t32), ...]；t32 为板内命中时刻 32 位 ms（无则 None）。

    包布局固定 9 字节：80 80 头 + 状态1 + note1 + vel1 + t32×4（小端）。
    按 9 字节步长对齐遍历，避免把包尾时间戳误当成第二条 MIDI 消息（伪响）。
    """
    out = []
    i = 0
    n = len(data)
    while i + 9 <= n:
        if not (data[i] & 0x80 and data[i + 1] & 0x80):
            break
        st = data[i + 2]
        if st < 0x80 or st >= 0xF0:
            break
        note = data[i + 3] & 0x7F
        vel = data[i + 4] & 0x7F
        t32 = (data[i + 5] | (data[i + 6] << 8) |
               (data[i + 7] << 16) | (data[i + 8] << 24))
        out.append((st, note, vel, t32))
        i += 9
    return out


# ============ 板内/PC 时钟对齐（B7 用） ============
class ClockAlign:
    """板内 32 位 ms 时刻对齐到 PC 时钟，offset 取中位数消除 BLE 抖动。"""
    def __init__(self):
        self.offsets = []

    def feed(self, t_mcu, t_rx):
        if t_mcu is None:
            return None
        self.offsets.append(t_rx - t_mcu)
        if len(self.offsets) > 32:
            self.offsets.pop(0)
        med = sorted(self.offsets)[len(self.offsets) // 2]
        return t_mcu + med


async def find_stick(stick):
    names = STICK_NAMES[stick]
    devs = await BleakScanner.discover(timeout=4.0, return_adv=True)
    for addr, (d, adv) in devs.items():
        local = None
        try:
            local = adv.local_name
        except Exception:
            pass
        for name in names:
            if local == name or d.name == name:
                return d
    return None


async def run_stick(stick, log, stop_flag):
    name = STICK_LABEL[stick]
    while not stop_flag["stop"]:
        dev = await find_stick(stick)
        if dev is None:
            print("[扫描] 没找到 %s，2 秒后重试…" % name, flush=True)
            await asyncio.sleep(2.0)
            continue

        lost = {"flag": False}
        align = ClockAlign()

        def on_midi(handle, data):
            t_rx = time.time() * 1000
            for st, note, vel, t32 in parse_midi(bytes(data)):
                if (st & 0xF0) != 0x90 or vel == 0:
                    continue                      # 只处理 Note On
                t_mcu_pc = align.feed(t32, t_rx)
                if log is not None:
                    log.hit(stick, vel, note)
                try:
                    AUDIO_Q.put_nowait((stick, note, vel, t_mcu_pc, t_rx))
                except Exception:
                    pass

        def on_disc(client):
            lost["flag"] = True
            print("[BLE] %s 断开，准备重连" % name, flush=True)

        client = BleakClient(dev.address, disconnected_callback=on_disc)
        try:
            await client.connect()
            await client.start_notify(CHR, on_midi)
            print("[BLE] %s 已连接（%s）" % (name, dev.address), flush=True)
            while not lost["flag"] and client.is_connected and not stop_flag["stop"]:
                await asyncio.sleep(0.3)
        except Exception as e:
            print("[BLE] %s 出错：%s" % (name, e), flush=True)
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
        if not stop_flag["stop"]:
            await asyncio.sleep(1.5)


async def main():
    if "--no-log" in sys.argv:
        log = None
        print("[日志] 已关闭（--no-log）", flush=True)
    else:
        tag = ""
        if "--session" in sys.argv:
            i = sys.argv.index("--session")
            if i + 1 < len(sys.argv):
                tag = "_" + "".join(c for c in sys.argv[i + 1] if c.isalnum() or c in "-_")
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        fn = "hits%s_%s.txt" % (tag, stamp)
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), fn)
        log = HitLog(path)
        print("[日志] 写入 %s" % path, flush=True)
        lat_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "latency%s_%s.txt" % (tag, stamp))
        global LAT_LOG
        LAT_LOG = LatLog(lat_path)
        print("[B7 延迟] 写入 %s" % lat_path, flush=True)

    threading.Thread(target=_audio_worker, daemon=True).start()
    time.sleep(1.0)

    stop_flag = {"stop": False}
    await asyncio.gather(run_stick(1, log, stop_flag), run_stick(2, log, stop_flag))


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[退出]", flush=True)