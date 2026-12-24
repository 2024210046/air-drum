#!/usr/bin/env python3
"""专项 D：双槌节奏挑战「左右开弓」

屏幕上左右两条轨道，方块按谱面节奏落到判定线：
    左轨道 = 左手槌（AirDrum-1，底鼓 36）
    右轨道 = 右手槌（AirDrum-2，军鼓 38）
按准了给 Perfect / Good，超时就 Miss，用错手一律 Miss，结束时分别给左右手准确率。

用法：
    python game.py                      # 连两只槌，默认 60 BPM 练习曲
    python game.py --chart 90           # 直接开 90 BPM 进阶曲
    python game.py --latency 45         # 改延迟补偿（默认 35 ms，按实测调）
    python game.py --no-ble             # 不连蓝牙，用键盘 F / J 当两只槌
    python game.py --sim                # 无硬件自动演奏，用来看画面、截屏、录空镜
    python game.py --sim --sim-wrong 10 # 自动演奏，但前 10 个音符故意用错手

键盘：空格 开始 / 重开      F 左手      J 右手      1 2 切谱面
      M 节拍器开关          Q 退出

判定日志：同目录 d_judge_<谱面>_<时间>.txt，格式见 engine.py 的 log_lines()。

依赖：pygame（渲染 + 合成出声）、bleak（蓝牙）。没装的话：
    pip install pygame bleak
"""

import argparse
import math
import os
import queue
import random
import sys
import threading
import time
from array import array
from datetime import datetime

try:
    import pygame
except ImportError:
    print("缺 pygame。先执行：pip install pygame bleak")
    raise SystemExit(1)

from engine import Engine, HAND_NAME, LATENCY_COMP_MS, PERFECT_MS, GOOD_MS, WRONG_HAND_MS
from charts import CHARTS, BY_TAG, features, wrong_hand_pool

# ---------------- 画面参数 ----------------
W, H = 1000, 680
LANE_W = 170
LANE_GAP = 30
LANE_L = (W - (LANE_W * 2 + LANE_GAP)) // 2          # 左轨道左边界
LANE_R = LANE_L + LANE_W + LANE_GAP                  # 右轨道左边界
HIT_Y = 566
TOP_Y = 96
APPROACH_MS = 2200.0            # 方块从顶走到判定线用多久（--approach 可调）
NOTE_H = 18

BG = (16, 18, 26)
LANE_BG = (26, 30, 42)
LANE_EDGE = (48, 54, 72)
WHITE = (238, 240, 246)
DIM = (140, 148, 168)
CYAN = (60, 200, 255)           # 左手
ORANGE = (255, 158, 60)         # 右手
GREEN = (120, 230, 140)
YELLOW = (255, 214, 92)
RED = (240, 96, 96)
PURPLE = (190, 140, 255)

SR = 44100


# ---------------- 本地合成音色（和 空气鼓桥接.py 同一套听感） ----------------
def _env(i, rate):
    return math.exp(-(i / float(SR)) * rate)


def _gen_kick():
    n = int(SR * 0.36)
    a = array("h")
    ph1 = ph2 = 0.0
    lp1 = lp2 = 0.0
    for i in range(n):
        ph1 += 2.0 * math.pi * 58.0 / SR
        ph2 += 2.0 * math.pi * 45.0 / SR
        w = random.uniform(-1.0, 1.0)
        lp1 = 0.62 * lp1 + 0.38 * w
        lp2 = 0.92 * lp2 + 0.08 * w
        eb = _env(i, 9.0)
        s = (math.sin(ph1) * 0.92 + math.sin(ph2) * 0.55) * eb
        s += lp1 * 0.42 * _env(i, 24.0) + lp2 * 0.55 * eb
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_snare():
    n = int(SR * 0.22)
    a = array("h")
    ph = 0.0
    for i in range(n):
        ph += 2.0 * math.pi * 190.0 / SR
        w = random.uniform(-1.0, 1.0)
        s = math.sin(ph) * 0.45 * _env(i, 30.0) + w * 0.75 * _env(i, 22.0)
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


def _gen_click():
    n = int(SR * 0.035)
    a = array("h")
    prev = 0.0
    for i in range(n):
        w = random.uniform(-1.0, 1.0)
        hp = w - prev
        prev = w
        s = hp * 0.5 * _env(i, 90.0)
        a.append(int(max(-1.0, min(1.0, s)) * 32767))
    return a.tobytes()


class Audio:
    """mixer 初始化失败也要能玩（静音降级），答辩现场不至于直接崩。"""

    def __init__(self):
        self.ok = False
        self.snd = {}
        try:
            pygame.mixer.pre_init(SR, -16, 1, 256)
            pygame.mixer.init(SR, -16, 1, 256)
            pygame.mixer.set_num_channels(16)
            self.snd = {
                36: pygame.mixer.Sound(buffer=_gen_kick()),
                38: pygame.mixer.Sound(buffer=_gen_snare()),
                99: pygame.mixer.Sound(buffer=_gen_click()),
            }
            self.ok = True
        except Exception as e:
            print("[AUDIO] 初始化失败，静音运行：%s" % e)

    def play(self, note, vel=100, gain=1.0):
        if not self.ok:
            return
        s = self.snd.get(note)
        if s is None:
            return
        ch = s.play()
        if ch is not None:
            v = 0.10 + 0.90 * min(1.0, max(0.0, vel / 127.0)) ** 1.5
            ch.set_volume(min(1.0, v * gain))


# ---------------- 蓝牙：两只槌 → 击打队列 ----------------
CHR = "7772e5db-3868-4112-a1a9-f2669d106bf3"
STICK_NAMES = {1: ("AirDrum-1", "AirDrum"), 2: ("AirDrum-2",)}


def parse_midi(data):
    """只捞 Note On（0x9n）。

    两种固件的包格式都要认：
      重测版（v10+，9 字节）：80 80 99 note vel + 4 字节板内命中时刻（小端）
      旧版   （5 字节）     ：80 80 99 note vel
    9 字节包必须按 9 字节步长对齐——不然包尾那 4 个时间戳字节里可能凑出
    「0x9X + 两个 <0x80」的假 Note On（概率约几个百分点），凭空多一次击打。
    其余长度（旧 5 字节包 / Note Off）仍用三连扫描。
    """
    out = []
    n = len(data)
    if n >= 9 and n % 9 == 0 and (data[0] & 0x80) and (data[1] & 0x80):
        i = 0
        while i + 9 <= n:
            st = data[i + 2]
            if 0x90 <= st <= 0x9F:
                note = data[i + 3] & 0x7F
                vel = data[i + 4] & 0x7F
                if vel > 0:
                    out.append((st, note, vel))
            i += 9
        return out
    for i in range(n - 2):
        st = data[i]
        if 0x90 <= st <= 0x9F and data[i + 1] < 0x80 and data[i + 2] < 0x80 and data[i + 2] > 0:
            out.append((st, data[i + 1], data[i + 2]))
    return out


def ble_worker(hits, status, stop):
    """独立线程跑 asyncio：BLE 和 pygame 的 COM 初始化别抢同一个线程。

    两道保险，都是被「槌2 start_notify: Unreachable」逼出来的：
    1) 开局只扫一轮，把两只槌的地址记下来，之后按地址直连、不再反复扫描 ——
       Windows 上边扫边连，很容易把另一只槌的 CCCD 写超时（就是 Unreachable）；
    2) 扫描/连接用一把锁串起来，两只槌不会同时 setup。
    """
    import asyncio
    from bleak import BleakScanner, BleakClient

    found = {}                       # stick -> BLEDevice
    lock = asyncio.Lock()
    last_scan = {"t": -1e9}

    def now_ms():
        return time.perf_counter() * 1000.0     # 接收端时刻（两槌同一时钟）

    async def discover():
        async with lock:
            if len(found) >= 2:
                return
            if time.perf_counter() - last_scan["t"] < 3.0:
                return
            last_scan["t"] = time.perf_counter()
            devs = await BleakScanner.discover(timeout=6.0, return_adv=True)
            for _addr, (d, adv) in devs.items():
                name = getattr(adv, "local_name", None) or d.name or ""
                for stick in (1, 2):
                    if name in STICK_NAMES[stick] and stick not in found:
                        found[stick] = d
                        print("[BLE] 发现 %s（%s）" % (name, d.address), flush=True)
            miss = [s for s in (1, 2) if s not in found]
            if miss:
                print("[BLE] 这轮没扫到：%s" % "、".join("AirDrum-%d" % s for s in miss), flush=True)

    async def run_stick(stick):
        fails = 0
        while not stop["stop"]:
            if stick not in found:
                status[stick] = "扫描中"
                try:
                    await discover()
                except Exception as e:
                    print("[BLE] 扫描出错：%s" % e, flush=True)
                if stick not in found:
                    status[stick] = "未找到"
                    await asyncio.sleep(2.0)
                    continue

            dev = found[stick]
            lost = {"f": False}

            def on_midi(_h, data):
                for _st, _note, vel in parse_midi(bytes(data)):
                    if vel:
                        hits.put((stick, now_ms(), vel))

            def on_disc(_c):
                lost["f"] = True

            client = BleakClient(dev, disconnected_callback=on_disc, timeout=20.0)
            connected = False
            try:
                await client.connect()
                await client.start_notify(CHR, on_midi)
                connected = True
                fails = 0
                status[stick] = "已连接"
                print("[BLE] AirDrum-%d 已连接（%s）" % (stick, dev.address), flush=True)
                while client.is_connected and not lost["f"] and not stop["stop"]:
                    await asyncio.sleep(0.3)
            except Exception as e:
                fails += 1
                status[stick] = "重连中"
                wait = min(5.0, 1.0 * fails)
                reason = str(e) or e.__class__.__name__
                print("[BLE] 槌%d 第 %d 次失败：%s（%.1f 秒后重试）" % (
                    stick, fails, reason, wait), flush=True)
                if "Unreachable" in reason or "notify" in reason.lower():
                    print("      先确认这只槌没被别的程序连着，或者拔电池重新上电；"
                          "也可以跑 python ble_probe.py test --stick %d" % stick, flush=True)
                found.pop(stick, None)         # 地址可能已失效，下一轮重扫
                last_scan["t"] = -1e9          # 允许下一轮立刻重扫
                await asyncio.sleep(wait)
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    pass

            if connected and not stop["stop"]:
                status[stick] = "断开"
                print("[BLE] 槌%d 断开，准备重连" % stick, flush=True)
                found.pop(stick, None)
                await asyncio.sleep(1.0)

    async def amain():
        await asyncio.gather(run_stick(1), run_stick(2))

    try:
        asyncio.run(amain())
    except Exception as e:
        print("[BLE] 线程退出：%s" % e, flush=True)


# ---------------- 字体 ----------------
# 注意：这里故意不用 pygame.font.match_font() / SysFont()。
# pygame 2.6.x 在某些 Windows 上枚举系统字体时会踩到注册表里一条非字符串项，
# 在 initsysfonts_win32() → splitext() 里抛 TypeError，直接把游戏打死。
# 所以改成按文件路径直接加载（微软雅黑 → 等线 → 黑体 → 宋体），整条链都 try 住。
FONT_FILES = {
    False: ("msyh.ttc", "deng.ttf", "simhei.ttf", "msyh.ttf", "simsun.ttc"),
    True: ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "simsun.ttc"),
}
_FONT_CACHE = {}


def _font_file(bold):
    folder = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for name in FONT_FILES[bool(bold)]:
        p = os.path.join(folder, name)
        if os.path.exists(p):
            return p
    return None


def font(size, bold=False):
    key = (size, bool(bold))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]

    f = None
    path = _font_file(bold)
    if path:
        try:
            f = pygame.font.Font(path, size)
        except Exception as e:
            print("[字体] 加载 %s 失败：%s" % (path, e), flush=True)
            f = None
    if f is None:
        # 最后兜底：pygame 自带字体，不会崩，但中文可能显示成方块
        print("[字体] 没找到中文字体，改用 pygame 默认字体", flush=True)
        f = pygame.font.Font(None, size)

    _FONT_CACHE[key] = f
    return f


def text(surf, s, size, color, pos, anchor="topleft", bold=False):
    img = font(size, bold).render(s, True, color)
    r = img.get_rect(**{anchor: pos})
    surf.blit(img, r)
    return r


# ---------------- 主程序 ----------------
READY, PLAY, OVER = "ready", "play", "over"


class Game:
    def __init__(self, args):
        self.args = args
        self.chart_idx = 0
        for i, c in enumerate(CHARTS):
            if args.chart in (c.tag, c.name, str(i + 1)):
                self.chart_idx = i
        self.latency = args.latency
        self.approach = float(getattr(args, "approach", APPROACH_MS))
        self.metronome = not args.no_metronome
        self.autoplay = args.sim
        self.sim_wrong = max(0, args.sim_wrong)
        self.sim_jitter = args.sim_jitter

        self.hits = queue.Queue()
        self.ble_status = {1: "未连接", 2: "未连接"}
        self.stop = {"stop": False}
        if not args.no_ble and not args.sim:
            threading.Thread(target=ble_worker,
                             args=(self.hits, self.ble_status, self.stop),
                             daemon=True).start()

        self.screen = pygame.display.set_mode((W, H))
        pygame.display.set_caption("专项D 双槌节奏挑战 · 左右开弓")
        self.clock = pygame.time.Clock()
        self.audio = Audio()

        self.state = READY
        self.engine = None
        self.t0 = 0.0
        self.next_beat = 0
        self.popups = []          # [(文字, 颜色, x, 出现时刻)]
        self.sim_fed = set()
        self.sim_wrong_used = 0
        self.last_log = None

    # ---- 谱面/引擎 ----
    @property
    def chart(self):
        return CHARTS[self.chart_idx]

    def new_engine(self):
        return Engine(self.chart, latency_ms=self.latency,
                      perfect_ms=PERFECT_MS, good_ms=GOOD_MS, wrong_ms=WRONG_HAND_MS)

    def start(self):
        now = time.perf_counter() * 1000.0
        beat = self.chart.beat_ms
        self.t0 = now + 4.0 * beat + 600.0          # 4 拍预备
        self.engine = self.new_engine()
        self.engine.start(self.t0)
        self.state = PLAY
        self.popups = []
        self.sim_fed = set()
        self.sim_wrong_used = 0
        self.sim_pool = set(n.idx for n in wrong_hand_pool(self.chart))
        self.next_beat = -4
        print("[开始] %s  延迟补偿 %.0f ms" % (self.chart.name, self.latency), flush=True)

    # ---- 输入 ----
    def do_hit(self, stick, t_ms, vel=100):
        ev = self.engine.hit(stick, t_ms, vel)
        if ev is None:
            self.popups.append(("空击", DIM, self.lane_x(stick), t_ms))
            return
        if ev.result == "Perfect":
            self.popups.append(("Perfect", GREEN, self.lane_x(stick), t_ms))
            self.audio.play(36 if stick == 1 else 38, vel)
        elif ev.result == "Good":
            self.popups.append(("Good", YELLOW, self.lane_x(stick), t_ms))
            self.audio.play(36 if stick == 1 else 38, vel)
        else:
            if ev.reason == "错手":
                self.popups.append(("错手 Miss", RED, self.lane_x(ev.hand), t_ms))
            elif ev.reason == "偏差过大":
                self.popups.append(("偏了 Miss", RED, self.lane_x(ev.hand), t_ms))
            else:
                self.popups.append(("Miss", RED, self.lane_x(ev.hand), t_ms))

    def lane_x(self, stick):
        return LANE_L + LANE_W // 2 if stick == 1 else LANE_R + LANE_W // 2

    # ---- 自动演奏（无硬件演示用） ----
    def feed_sim(self, now):
        beat = self.chart.beat_ms
        for n in self.chart.notes:
            if n.idx in self.sim_fed or n.judged:
                continue
            due = self.engine.due(n)
            if now < due:
                continue
            self.sim_fed.add(n.idx)
            stick = n.hand
            if self.sim_wrong_used < self.sim_wrong and n.idx in self.sim_pool:
                stick = 3 - stick                     # 故意用另一只手（只在单手段落）
                self.sim_wrong_used += 1
            jitter = random.gauss(0.0, self.sim_jitter) if self.sim_jitter else 0.0
            self.do_hit(stick, due + jitter)

    # ---- 每帧 ----
    def update(self, now):
        while True:
            try:
                stick, t_ms, vel = self.hits.get_nowait()
            except queue.Empty:
                break
            if self.state == PLAY:
                self.do_hit(stick, t_ms, vel)

        if self.state != PLAY:
            return

        if self.autoplay:
            self.feed_sim(now)

        beat = self.chart.beat_ms
        if self.metronome:
            while self.t0 + self.next_beat * beat <= now:
                if self.next_beat >= -4:
                    self.audio.play(99, 60, gain=0.5 if self.next_beat % 4 else 0.9)
                self.next_beat += 1
        else:
            self.next_beat = int(math.floor((now - self.t0) / beat)) + 1

        self.engine.update(now)

        if self.engine.is_over(now):
            self.finish()

    def finish(self):
        self.state = OVER
        st = self.engine.stats()
        path = self.write_log(st)
        print("\n===== %s 结束 =====" % self.chart.name, flush=True)
        for h in (1, 2):
            s = st["hands"][h]
            print("%s准确率 %.1f%%（%d/%d）" % (
                "左手" if h == 1 else "右手", s["acc"], s["hit"], s["notes"]), flush=True)
        print("总分 %d / %d   评级 %s   最高连击 %d" % (
            st["score"], st["full"], st["grade"], st["combo"]), flush=True)
        print("Perfect %d  Good %d  Miss %d（错手 %d / 偏差过大 %d / 漏击 %d）  多余击打 %d" % (
            st["perfect"], st["good"], st["miss"], st["wrong_hand"], st["off_miss"],
            st["miss"] - st["wrong_hand"] - st["off_miss"], st["stray"]), flush=True)
        if path:
            print("判定日志：%s" % path, flush=True)

    def write_log(self, st):
        try:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
            name = "d_judge_%s_%s.txt" % (self.chart.tag, ts)
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)), name)
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(self.engine.log_lines(self.chart.name)) + "\n")
            self.last_log = path
            return path
        except Exception as e:
            print("[日志] 写入失败：%s" % e, flush=True)
            return None

    # ---- 绘制 ----
    def draw(self, now):
        s = self.screen
        s.fill(BG)
        self.draw_tracks()
        if self.state == READY:
            self.draw_ready()
        elif self.state == OVER:
            self.draw_result()          # 结算页只盖一层遮罩，别再叠 HUD，否则会透出来
        else:
            self.draw_notes(now)
            self.draw_popups(now)
            self.draw_hud(now)
            if now < self.t0:
                self.draw_countdown(now)
        pygame.display.flip()

    def draw_tracks(self):
        s = self.screen
        for x in (LANE_L, LANE_R):
            pygame.draw.rect(s, LANE_BG, (x, TOP_Y - 40, LANE_W, HIT_Y - TOP_Y + 60))
            pygame.draw.rect(s, LANE_EDGE, (x, TOP_Y - 40, LANE_W, HIT_Y - TOP_Y + 60), 2)
        pygame.draw.line(s, (150, 160, 190), (LANE_L, HIT_Y), (LANE_R + LANE_W, HIT_Y), 4)
        pygame.draw.rect(s, (232, 238, 250), (LANE_L + 6, HIT_Y - 3, LANE_W - 12, 6))
        pygame.draw.rect(s, (232, 238, 250), (LANE_R + 6, HIT_Y - 3, LANE_W - 12, 6))
        text(s, "左手槌 · 底鼓", 15, CYAN, (LANE_L + LANE_W // 2, 42), "center")
        text(s, "右手槌 · 军鼓", 15, ORANGE, (LANE_R + LANE_W // 2, 42), "center")

    def draw_notes(self, now):
        s = self.screen
        for n in self.chart.notes:
            if n.judged:
                continue
            t = self.engine.display_time(n)
            dt = t - now
            if dt > self.approach:
                continue
            y = HIT_Y - dt / self.approach * (HIT_Y - TOP_Y)
            if y < TOP_Y - 40:
                continue
            x = LANE_L if n.hand == 1 else LANE_R
            color = CYAN if n.hand == 1 else ORANGE
            if dt < 0:
                color = tuple(max(0, c - 60) for c in color)
            pygame.draw.rect(s, color, (x + 8, y - NOTE_H // 2, LANE_W - 16, NOTE_H), border_radius=5)

    def draw_popups(self, now):
        s = self.screen
        keep = []
        for txt, color, x, t0 in self.popups:
            age = now - t0
            if age > 520:
                continue
            keep.append((txt, color, x, t0))
            y = HIT_Y - 104 - min(age, 260) * 0.08
            # 先描一层黑影再上色：音符正好从判定文字底下过，不加影子看不清
            for dx, dy, c in ((2, 2, (0, 0, 0)), (0, 0, color)):
                img = font(24, True).render(txt, True, c)
                s.blit(img, img.get_rect(center=(x + dx, y + dy)))
        self.popups = keep

    def draw_hud(self, now):
        s = self.screen
        st = self.engine.stats()
        text(s, self.chart.name, 22, WHITE, (28, 20))
        text(s, "%.0f BPM" % self.chart.bpm, 16, DIM, (28, 48))

        # 进度条（放在最上面一条，别压住轨道标签）
        span = self.chart.total_ms
        prog = max(0.0, min(1.0, (now - self.t0) / span))
        bar_w = LANE_R + LANE_W - LANE_L
        pygame.draw.rect(s, (36, 40, 54), (LANE_L, 12, bar_w, 6), border_radius=3)
        pygame.draw.rect(s, (90, 130, 200),
                         (LANE_L, 12, int(bar_w * prog), 6), border_radius=3)

        # 分数 / 连击
        text(s, "%d" % st["score"], 34, WHITE, (W - 28, 18), "topright", bold=True)
        text(s, "SCORE", 14, DIM, (W - 28, 56), "topright")
        if st["combo"] >= 3:
            pygame.draw.rect(s, (12, 15, 24), (W // 2 - 52, 244, 104, 88), border_radius=12)
            pygame.draw.rect(s, (70, 60, 110), (W // 2 - 52, 244, 104, 88), 2, border_radius=12)
            text(s, "%d" % st["combo"], 44, PURPLE, (W // 2, 288), "center", bold=True)
            text(s, "COMBO", 13, PURPLE, (W // 2, 316), "center")

        # 左右手准确率
        for h, x in ((1, LANE_L), (2, LANE_R)):
            hs = st["hands"][h]
            color = CYAN if h == 1 else ORANGE
            text(s, "%s %.1f%%" % ("左手" if h == 1 else "右手", hs["acc"]), 18, color,
                 (x, HIT_Y + 18))
            text(s, "%d/%d" % (hs["hit"], hs["notes"]), 15, DIM, (x, HIT_Y + 42))

        # 装备状态
        line = "槌1:%s  槌2:%s" % (self.ble_status[1], self.ble_status[2])
        if self.args.no_ble or self.autoplay:
            line = "模拟输入：F=左手 J=右手" if not self.autoplay else "自动演奏中"
        text(s, line, 14, DIM, (W - 28, H - 24), "bottomright")
        text(s, "节拍器 %s（M 切换）" % ("开" if self.metronome else "关"), 14, DIM, (28, H - 24))

    def draw_countdown(self, now):
        left = self.t0 - now
        beat = self.chart.beat_ms
        n = int(math.ceil(left / beat))
        if 1 <= n <= 5:
            text(self.screen, str(n), 120, WHITE, (W // 2, H // 2 - 30), "center", bold=True)
            text(self.screen, "准备……", 24, DIM, (W // 2, H // 2 + 60), "center")

    def draw_ready(self):
        s = self.screen
        f = features(self.chart)
        text(s, "双槌节奏挑战 · 左右开弓", 40, WHITE, (W // 2, 170), "center", bold=True)
        text(s, self.chart.name, 26, CYAN, (W // 2, 232), "center")
        text(s, "%.0f BPM ｜ %d 个音符 ｜ 左手 %d / 右手 %d ｜ %.0f 秒" % (
            self.chart.bpm, f["notes"], f["L"], f["R"], f["seconds"]),
             18, DIM, (W // 2, 268), "center")
        text(s, "齐敲 %d 处 ｜ 左右交替 %d 处 ｜ 单手连敲 %d 段" % (
            f["both"], f["alternate"], f["roll"]), 18, DIM, (W // 2, 296), "center")

        text(s, "左轨道 = 左手槌，右轨道 = 右手槌；用错手一律 Miss", 20, WHITE, (W // 2, 360), "center")
        text(s, "Perfect ≤ %.0f ms ｜ Good ≤ %.0f ms ｜ 延迟补偿 %.0f ms" % (
            PERFECT_MS, GOOD_MS, self.latency), 17, DIM, (W // 2, 392), "center")
        text(s, "按空格开始   ·   1 / 2 切谱面   ·   Q 退出", 20, YELLOW, (W // 2, 452), "center")
        if self.args.no_ble or self.autoplay:
            text(s, "本次为键盘/自动输入，未使用蓝牙槌", 15, DIM, (W // 2, 486), "center")
        else:
            bad = [h for h in (1, 2) if self.ble_status[h] != "已连接"]
            if bad:
                detail = "  ".join("槌%d:%s" % (h, self.ble_status[h]) for h in (1, 2))
                text(s, "！ %s 还没连上（%s）" % ("、".join("槌%d" % h for h in bad), detail),
                     16, RED, (W // 2, 520), "center")
                text(s, "连不上先跑：python ble_probe.py test", 14, DIM, (W // 2, 546), "center")
            else:
                text(s, "两槌已连接，可以开始", 16, GREEN, (W // 2, 520), "center")

    def draw_result(self):
        s = self.screen
        st = self.engine.stats()
        overlay = pygame.Surface((W, H), pygame.SRCALPHA)
        overlay.fill((6, 8, 14, 214))
        s.blit(overlay, (0, 0))
        text(s, "演奏结束", 34, WHITE, (W // 2, 108), "center", bold=True)
        text(s, "评级 %s" % st["grade"], 64, YELLOW, (W // 2, 168), "center", bold=True)

        y = 258
        for h in (1, 2):
            hs = st["hands"][h]
            color = CYAN if h == 1 else ORANGE
            text(s, "%s准确率" % ("左手" if h == 1 else "右手"), 22, color, (W // 2 - 210, y), "topleft")
            text(s, "%.1f%%" % hs["acc"], 34, color, (W // 2 + 150, y - 6), "topright", bold=True)
            text(s, "%d/%d 命中（Perfect %d  Good %d  Miss %d，其中错手 %d）" % (
                hs["hit"], hs["notes"], hs["perfect"], hs["good"], hs["miss"], hs["wrong"]),
                 15, DIM, (W // 2 - 210, y + 34), "topleft")
            y += 84

        text(s, "总分 %d / %d      最高连击 %d" % (st["score"], st["full"], st["combo"]),
             22, WHITE, (W // 2, y + 6), "center")
        text(s, "Perfect %d   Good %d   Miss %d（错手 %d / 偏差过大 %d / 漏击 %d）   多余击打 %d" % (
            st["perfect"], st["good"], st["miss"], st["wrong_hand"], st["off_miss"],
            st["miss"] - st["wrong_hand"] - st["off_miss"], st["stray"]),
             15, DIM, (W // 2, y + 42), "center")
        text(s, "空格 返回选谱   ·   1 / 2 直接换谱   ·   Q 退出", 18, YELLOW,
             (W // 2, H - 74), "center")

    # ---- 主循环 ----
    def run(self):
        running = True
        while running:
            now = time.perf_counter() * 1000.0
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    running = False
                elif e.type == pygame.KEYDOWN:
                    k = e.key
                    if k in (pygame.K_ESCAPE, pygame.K_q):
                        running = False
                    elif k == pygame.K_SPACE:
                        if self.state == READY:
                            self.start()
                        elif self.state == OVER:
                            self.state = READY
                        else:
                            self.start()
                    elif k == pygame.K_r and self.state != OVER:
                        self.start()
                    elif k in (pygame.K_1, pygame.K_2):
                        if self.state == OVER:
                            self.state = READY
                        if self.state == READY:
                            self.chart_idx = 0 if k == pygame.K_1 else min(1, len(CHARTS) - 1)
                    elif k == pygame.K_m:
                        self.metronome = not self.metronome
                    elif k == pygame.K_f and self.state == PLAY:
                        self.do_hit(1, now, 110)
                    elif k == pygame.K_j and self.state == PLAY:
                        self.do_hit(2, now, 110)

            self.update(now)
            self.draw(now)
            self.clock.tick(60)

        self.stop["stop"] = True
        pygame.quit()


def main():
    ap = argparse.ArgumentParser(description="专项D 双槌节奏挑战")
    ap.add_argument("--chart", default="60", help="60 / 90 / 谱面名 / 序号（默认 60）")
    ap.add_argument("--latency", type=float, default=LATENCY_COMP_MS,
                    help="延迟补偿毫秒（默认 %.0f）" % LATENCY_COMP_MS)
    ap.add_argument("--no-ble", action="store_true", help="不连蓝牙，用 F / J 键盘")
    ap.add_argument("--sim", action="store_true", help="自动演奏（无硬件演示）")
    ap.add_argument("--sim-jitter", type=float, default=18.0, help="自动演奏的时间抖动 ms")
    ap.add_argument("--sim-wrong", type=int, default=0, help="自动演奏里故意错手的次数")
    ap.add_argument("--approach", type=float, default=APPROACH_MS,
                    help="方块提前多少毫秒出现（默认 %.0f）" % APPROACH_MS)
    ap.add_argument("--no-metronome", action="store_true", help="关掉节拍器")
    args = ap.parse_args()

    pygame.init()
    Game(args).run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n[退出]", flush=True)
