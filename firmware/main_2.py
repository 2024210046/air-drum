# 空气鼓 v10 —— 双槌版（按《大作业任务书》基本要求 B1~B7 改写）
#
# 基于 v9（一根轴一个音），改动如下：
#   1) 新增 DRUM_ID：两块板烧同一份代码，只改 DRUM_ID=1 / 2，广播名 AirDrum-1 / AirDrum-2
#      → 接收端能区分是哪只槌（B1），音色也按槌分开，不会撞音
#   2) 触发改成"角速度峰值 + 加速度冲击"双判据 → 自然挥手/走动不触发（B3）
#   3) 力度区间按实测重标 150~850 度/秒 → 轻/中/重三档 velocity 单调（B4）
#   4) 去掉 send_note 里的 sleep(40) 阻塞，Note Off 改成主循环里定时发 → 滚奏不吞音（B5）
#   5) 验收日志不在这里打：由电脑端桥接收到音符时打时间戳写 HIT 行，
#      两份板子共用一个时钟（任务书要求"同一时钟"）→ B7
#
# 接线：MPU6050  VCC->3V3(针1或针2)  GND->GND(针22)  SCL->GPIO5(针5)  SDA->GPIO4(针4)
#   ！！VCC 只能接 3V3，不要接丝印 5V 的那个针！！
#
# 烧录：这是 2 号槌固件（DRUM_ID = 2），烧到 CH343 那块板（COM3）。
# 电脑端：python 空气鼓桥接.py

from machine import Pin, I2C, SoftI2C
import bluetooth
import neopixel
import math
import time

# ---------------- 参数区 ----------------
DRUM_ID = 2               # ★ 第一块板填 1，第二块板填 2（唯一需要改的地方）
DEVICE_NAME = "AirDrum-%d" % DRUM_ID

SDA_PIN = 4
SCL_PIN = 5
LED_PIN = 48
ADDR = 0x68
I2C_FREQ = 200000

GYRO_CONFIG = 0x10      # 0x1B：±1000 dps
LSB_PER_DPS = 32.8
ACC_CONFIG = 0x08       # 0x1C：±4 g
LSB_PER_G = 8192.0

HI_DPS = 460.0          # X/Y 轴角速度触发线（实测轻敲 200~350，170 以下的都是抖动）
HI_DPS_Z = 460.0        # Z 轴门限，与 X/Y 一致（扫描实测 409~590）
LO_DPS = 100.0          # 回落到这里才重新待触发（回滞，防一次挥动响两下）
A_TH = 1.75             # 合加速度门限（g）：挡住晃槌，轻敲由下面的高角速度豁免兜底
COOLDOWN_MS = 170       # 最小间隔 → 理论上限 5.9 次/秒（B5 要求 ≥4）；双响交给 BACKSWING 挡
ACC_EDGE = 0.0          # 冲击上升沿：相邻采样(5ms)合加速度增量门限（g），挥手是缓慢爬升，敲击是陡沿
A_HARD = 2.00           # 冲击已明显很大时不再看上升沿

# 回摆抑制：往下挥是"敲"，回来时方向几乎相反 → 不判击打
BACKSWING_MS = 380
BACKSWING_DOT = -0.7

# 滚奏（连击）放宽参数
ROLL_GAP_MS = 500.0      # 距上一击小于此间隔即提前进入连击模式，不再要求 700ms 内 3 击
ROLL_KILL_RATIO = 0.55   # v3 连击内只丢"反向且力度不到上一击 55%"的真回弹（v2 为 0.65）
ROLL_KILL_DOT = -0.75    # v3 方向余弦要几乎完全相反才判回弹（v2 为 -0.50）
REARM_TURN_DOT = -0.10   # 掉头重新上膛的方向余弦阈值（原 -0.30，v4 放宽到 -0.10）
REARM_TURN_MAG = 80.0    # 掉头上膛所需最低角速度(dps)（原 120，v4 放宽到 80）

VEL_DPS_MIN = 460.0     # 力度 0 对应的角速度
VEL_DPS_MAX = 1000.0     # 力度满对应的角速度
VEL_GAMMA = 1.00
VEL_FLOOR = 8           # 最小力度，避免合成器在 1~5 听不见

CONF_MIN = 1.35         # 主轴/次轴比值，低于则沿用上次的轴
GATE_RATIO = 2.00       # 主轴优势门槛：竖直 4.5~9，横扫 2~5，取 2.0 兼顾`r`nTAIL_MAX = 1.20         # 收尾塌陷阈值，1.20 等于关闭（空气鼓没有实体接触面，判据不适用）

MIDI_CHANNEL = 9        # 通道 10 = 打击乐，状态字节 0x99
NOTE_OFF_MS = 60        # Note On 之后多久发 Note Off（不阻塞主循环）
# ----------------------------------------

# 两槌用不同音色（B1）。轴 → 音：X 沿槌身、Y 垂直挥动面、Z 平放朝上
NOTE_MAP = {
    1: {"X": (36, "底鼓"), "Y": (36, "底鼓"), "Z": (49, "吊镲")},
    2: {"X": (38, "军鼓"), "Y": (38, "军鼓"), "Z": (51, "开镲")},
}
MY_NOTES = NOTE_MAP.get(DRUM_ID, NOTE_MAP[1])
LED_IDLE = (0, 40, 0) if DRUM_ID == 1 else (0, 0, 40)   # 1 号绿、2 号蓝，一眼分清是哪只

MIDI_SERVICE_UUID = "03B80E5A-EDE8-4B33-A751-6CE34EC4C700"
MIDI_CHAR_UUID = "7772E5DB-3868-4112-A1A9-F2669D106BF3"

FLAG_READ = 0x0002
FLAG_WRITE_NO_RESPONSE = 0x0004
FLAG_WRITE = 0x0008
FLAG_NOTIFY = 0x0010

try:
    import binascii
except ImportError:
    import ubinascii as binascii


def s16(h, l):
    v = (h << 8) | l
    return v - 65536 if v > 32767 else v


# ---------- 1. 传感器 ----------
i2c = None
i2c_mode = "?"


def bus_recover():
    try:
        scl = Pin(SCL_PIN, Pin.OUT)
        scl.value(1)
        for _ in range(9):
            scl.value(0)
            time.sleep_us(60)
            scl.value(1)
            time.sleep_us(60)
        Pin(SCL_PIN, Pin.IN, Pin.PULL_UP)
    except Exception:
        pass


def _open_hw():
    return I2C(0, scl=Pin(SCL_PIN), sda=Pin(SDA_PIN), freq=I2C_FREQ)


def _open_soft():
    return SoftI2C(sda=Pin(SDA_PIN), scl=Pin(SCL_PIN), freq=100000)


def sensor_init(verbose=True):
    """硬件 I2C 优先，失败退软 I2C，各重试 5 轮。"""
    global i2c, i2c_mode
    last_err = None
    for attempt in range(1, 6):
        for name, opener in (("硬件I2C", _open_hw), ("软I2C", _open_soft)):
            dev = None
            try:
                bus_recover()
                time.sleep_ms(10)
                dev = opener()
                dev.writeto_mem(ADDR, 0x6B, b"\x00")             # 唤醒
                dev.writeto_mem(ADDR, 0x1B, bytes([GYRO_CONFIG]))  # 陀螺仪 ±1000dps
                dev.writeto_mem(ADDR, 0x1C, bytes([ACC_CONFIG]))   # 加速度 ±4g
                dev.writeto_mem(ADDR, 0x1A, b"\x03")               # DLPF 44Hz
                time.sleep_ms(120)
                i2c = dev
                i2c_mode = name
                return True
            except OSError as e:
                last_err = e
                if dev is not None:
                    try:
                        dev.deinit()
                    except Exception:
                        pass
                if verbose:
                    print("  第 %d 次（%s）失败：%s" % (attempt, name, e))
                time.sleep_ms(120)
    i2c = None
    i2c_mode = "失败"
    print("")
    print("!! 传感器初始化失败（%s）" % last_err)
    print("   1) VCC 接 3V3（不是丝印 5V 那个针）")
    print("   2) 脚序：VCC-GND-SCL(GPIO5)-SDA(GPIO4)")
    print("   3) 杜邦线虚接 —— 换线或重插")
    return False


def read_raw():
    """一次读加速度 6 字节 + 角速度 6 字节"""
    a = i2c.readfrom_mem(ADDR, 0x3B, 6)
    g = i2c.readfrom_mem(ADDR, 0x43, 6)
    return (s16(a[0], a[1]), s16(a[2], a[3]), s16(a[4], a[5]),
            s16(g[0], g[1]), s16(g[2], g[3]), s16(g[4], g[5]))


if not sensor_init():
    print("脚本中止。")
    raise SystemExit
print("[%s] 传感器 OK（%s）" % (DEVICE_NAME, i2c_mode))

# ---------- 2. 彩灯 ----------
np = neopixel.NeoPixel(Pin(LED_PIN), 1)
np[0] = (0, 0, 0)
np.write()
_led_off = 0


def led(r, g, b):
    np[0] = (r, g, b)
    np.write()


def led_poll(now):
    global _led_off
    if _led_off and time.ticks_diff(now, _led_off) >= 0:
        led(*LED_IDLE)
        _led_off = 0


# ---------- 3. 蓝牙 MIDI ----------
_uuid_hex = binascii.unhexlify(MIDI_SERVICE_UUID.replace("-", ""))
uuid_le = bytes([_uuid_hex[i] for i in range(15, -1, -1)])
_nm = DEVICE_NAME.encode()
# 传统广播包只有 31 字节：名字放广播包，128 位 UUID 放扫描响应，
# 否则 "AirDrum-1"+UUID 会到 32 字节，gap_advertise 抛 OSError -18
adv = b"\x02\x01\x06" + bytes([len(_nm) + 1, 0x09]) + _nm
resp = bytes([0x11, 0x07]) + uuid_le

ble = bluetooth.BLE()
ble.active(True)
ble.config(gap_name=DEVICE_NAME)
service = (
    bluetooth.UUID(MIDI_SERVICE_UUID),
    ((bluetooth.UUID(MIDI_CHAR_UUID), FLAG_READ | FLAG_WRITE_NO_RESPONSE | FLAG_WRITE | FLAG_NOTIFY),),
)
handles = ble.gatts_register_services((service,))
midi_handle = handles[0][0]

state = {"conn": 0, "adv": False, "stop_adv": False, "start_adv": False,
         "conn_t": 0, "disc_t": 0}


def irq(event, data):
    t = time.ticks_ms()
    if event == 1:
        state["conn"] = data[0]
        state["conn_t"] = t
        state["stop_adv"] = True
        print("[%d ms] >>> 已连接 handle=%d" % (t, data[0]))
    elif event == 2:
        state["conn"] = 0
        state["start_adv"] = True
        state["disc_t"] = t
        print("[%d ms] >>> 已断开" % t)


ble.irq(irq)

try:
    _mac = ble.config("mac")
    if isinstance(_mac, (tuple, list)) and len(_mac) == 2:
        _mac = _mac[1]
    print("[%s] BLE 地址 = %s" % (DEVICE_NAME, ":".join("%02X" % b for b in _mac)))
except Exception as e:
    print("读蓝牙地址失败:", e)

ble.gap_advertise(100_000, adv_data=adv, resp_data=resp)
state["adv"] = True
print("[%s] 广播中（%s），敲一下试试" % (DEVICE_NAME, DEVICE_NAME))

_pending_off = []


def send_note_on(note, velocity):
    if state["conn"] == 0:
        return False
    msg = b"\x80\x80" + bytes([0x90 | (MIDI_CHANNEL & 0x0F), note & 0x7F, velocity & 0x7F])
    # v3: 包尾 4 字节板内命中时刻（32 位 ms，小端），供桥接对齐后算 B7
    msg += (hit_tick & 0xFFFFFFFF).to_bytes(4, "little")
    try:
        ble.gatts_notify(state["conn"], midi_handle, msg)
        _pending_off.append((time.ticks_add(time.ticks_ms(), NOTE_OFF_MS), note))
        return True
    except Exception as e:
        print("发送失败:", e)
        return False


def flush_note_off(now):
    while _pending_off and time.ticks_diff(now, _pending_off[0][0]) >= 0:
        _, note = _pending_off.pop(0)
        if state["conn"] == 0:
            continue
        try:
            ble.gatts_notify(state["conn"], midi_handle,
                             b"\x80\x80" + bytes([0x80 | (MIDI_CHANNEL & 0x0F), note & 0x7F, 0]))
        except Exception:
            pass


# ---------- 4. 零漂校准 ----------
bx = by = bz = 0.0


def calibrate(tries=3):
    global bx, by, bz
    for attempt in range(1, tries + 1):
        print("校准（第 %d 次）：模块放稳别动，1.5 秒 …" % attempt)
        bx = by = bz = 0.0
        samples = 0
        fails = 0
        zeros = 0
        while samples < 15:
            try:
                ax, ay, az, gx, gy, gz = read_raw()
            except OSError as e:
                fails += 1
                if fails > 30:
                    print("  连续读不到数据，放弃本次")
                    break
                time.sleep_ms(30)
                continue
            if gx == 0 and gy == 0 and gz == 0:
                zeros += 1
            bx += gx
            by += gy
            bz += gz
            samples += 1
            time.sleep_ms(100)
        if samples == 0:
            continue
        bx /= samples
        by /= samples
        bz /= samples
        if zeros >= samples - 2:
            print("  警告：几乎全是 0，查 VCC 是否在 3V3、模块是否上电")
            continue
        print("零漂 = (%.0f, %.0f, %.0f) LSB" % (bx, by, bz))
        return True
    print("校准失败")
    return False


if not calibrate():
    led(40, 0, 0)
    print("脚本中止：先解决传感器问题")
    raise SystemExit
led(*LED_IDLE)


# ---------- 5. 判定 ----------
def trig_gate(vx, vy, vz):
    ax, ay, az = abs(vx), abs(vy), abs(vz)
    if az >= ax and az >= ay:
        top, second, thr = az, (ax if ax > ay else ay), HI_DPS_Z
    elif ax >= ay:
        top, second, thr = ax, (ay if ay > az else az), HI_DPS
    else:
        top, second, thr = ay, (ax if ax > az else az), HI_DPS
    return thr, (top / second if second > 0.001 else 99.0)


def pick_axis(vx, vy, vz):
    ax, ay, az = abs(vx), abs(vy), abs(vz)
    if ax >= ay and ax >= az:
        key, top, second = "X", ax, (ay if ay > az else az)
    elif ay >= az:
        key, top, second = "Y", ay, (ax if ax > az else az)
    else:
        key, top, second = "Z", az, (ax if ax > ay else ay)
    return key, (top / second if second > 0.001 else 99.0)


armed = True
hits = 0
last_hit = time.ticks_ms()
last_hit2 = 0
last_mag = 100.0
last_axis = None
last_unit = None
hit_tick = 0          # v3: 命中判定瞬间的板内 ms 时刻，随 BLE 包发给桥接算 B7
i2c_ok = True
err_since = 0
err_count = 0

print("就绪。角速度 %.0f°/s + 冲击 %.2fg + 上升沿 %.2fg 才触发" % (HI_DPS, A_TH, ACC_EDGE))

prev_amag = 0.0
edge1 = 0.0
edge2 = 0.0

while True:
    now = time.ticks_ms()

    if state["stop_adv"]:
        state["stop_adv"] = False
        if state["adv"]:
            state["adv"] = False
            try:
                ble.gap_advertise(None)
            except Exception:
                pass

    if state["start_adv"] and time.ticks_diff(now, state["disc_t"]) >= 1200:
        state["start_adv"] = False
        if not state["adv"] and state["conn"] == 0:
            state["adv"] = True
            try:
                ble.gap_advertise(100_000, adv_data=adv, resp_data=resp)
            except Exception:
                pass
            print("[%d ms] 重新广播" % now)

    flush_note_off(now)
    led_poll(now)

    try:
        axr, ayr, azr, gxr, gyr, gzr = read_raw()
        if not i2c_ok:
            i2c_ok = True
            led(*LED_IDLE)
            print("[%d ms] 传感器恢复（掉线 %d 次）" % (now, err_count))
            err_count = 0
    except OSError as e:
        if i2c_ok:
            i2c_ok = False
            err_since = now
            err_count = 0
            led(60, 0, 0)
        err_count += 1
        if time.ticks_diff(now, err_since) > 400 and err_count >= 3:
            print("[%d ms] !! 传感器掉线（%s），重新初始化 …" % (now, e))
            try:
                bus_recover()
                sensor_init()
            except OSError:
                pass
            err_since = now
            err_count = 0
        time.sleep_ms(5)
        continue

    dx = (gxr - bx) / LSB_PER_DPS
    dy = (gyr - by) / LSB_PER_DPS
    dz = (gzr - bz) / LSB_PER_DPS
    mag = math.sqrt(dx * dx + dy * dy + dz * dz)
    amag = math.sqrt(axr * axr + ayr * ayr + azr * azr) / LSB_PER_G

    damag = amag - prev_amag
    prev_amag = amag
    edge = damag
    if edge1 > edge:
        edge = edge1
    if edge2 > edge:
        edge = edge2
    edge2 = edge1
    edge1 = damag

    # 三判据：角速度够快 + 有冲击 + 冲击是陡沿（挥手是缓慢加速，敲击是突变）
    _thr, _rat = trig_gate(dx, dy, dz)
    impact = (amag > A_TH) and (ACC_EDGE <= 0.0 or edge > ACC_EDGE or amag > A_HARD)
    # 高角速度豁免：空气鼓没有实体接触面，轻敲冲击加速度只有 0.7~1.4g，
    # 但角速度能到 540+ 且主轴很干净（>=3 倍），这类放行；晃动角速度到不了 520
    if (not impact) and mag > 510.0 and _rat >= 3.0 and amag > 0.9:
        impact = True
    if armed and mag > _thr and _rat >= GATE_RATIO and impact and time.ticks_diff(now, last_hit) > COOLDOWN_MS:
        armed = False
        ux, uy, uz = dx / mag, dy / mag, dz / mag

        # 滚奏检测：距上一击 < ROLL_GAP_MS 即视为连击，提前进入 roll_mode，
        # 连击前两击不再按严格单次规则判定，避免被回摆抑制误杀
        roll_mode = (last_hit > 0 and time.ticks_diff(now, last_hit) < ROLL_GAP_MS)

        # 回摆抑制：
        #   正常敲击 —— 380ms 内的反向就是弹回，丢掉
        #   滚奏中   —— 只丢"反向且明显比上一击弱"的（主动击打两向力度接近，被动回摆更弱）
        if last_unit is not None:
            dot = ux * last_unit[0] + uy * last_unit[1] + uz * last_unit[2]
            if roll_mode:
                kill = dot < ROLL_KILL_DOT and mag < ROLL_KILL_RATIO * last_mag
            else:
                kill = dot < BACKSWING_DOT and time.ticks_diff(now, last_hit) < BACKSWING_MS
            if kill:
                last_hit = now
                print("（回摆 %.0f°s，忽略）" % mag)
                if mag < LO_DPS:
                    armed = True
                time.sleep_ms(5)
                continue

        hits += 1
        hit_tick = now
        last_hit2 = last_hit
        last_hit = now
        last_unit = (ux, uy, uz)

        key, ratio = pick_axis(dx, dy, dz)
        if ratio < CONF_MIN and last_axis is not None:
            axis, tag = last_axis, "  (轴不明确，沿用上次)"
        else:
            axis, tag = key, ""
        last_axis = axis

        note, name = MY_NOTES[axis]

        # 触发点是"刚过线"的那一采样，不是挥动的峰值，所以再跟 12ms 找峰值定力度（v4 缩短阻塞）
        peak = mag
        t_pk = time.ticks_add(now, 12)
        while time.ticks_diff(t_pk, time.ticks_ms()) > 0:
            try:
                axr2, ayr2, azr2, gx2, gy2, gz2 = read_raw()
            except OSError:
                break
            px = (gx2 - bx) / LSB_PER_DPS
            py = (gy2 - by) / LSB_PER_DPS
            pz = (gz2 - bz) / LSB_PER_DPS
            pm = math.sqrt(px * px + py * py + pz * pz)
            if pm > peak:
                peak = pm
                ux, uy, uz = px / pm, py / pm, pz / pm
                key, ratio = pick_axis(px, py, pz)
            time.sleep_ms(2)
        mag = peak
        last_mag = mag

        vel = VEL_FLOOR + (127 - VEL_FLOOR) * (mag - VEL_DPS_MIN) / (VEL_DPS_MAX - VEL_DPS_MIN)
        if vel < VEL_FLOOR:
            vel = VEL_FLOOR
        elif vel > 127:
            vel = 127
        vel = int(vel)

        ok = send_note_on(note, vel)
        led(0, 0, 60) if DRUM_ID == 1 else led(60, 0, 0)
        _led_off = time.ticks_add(now, 300)
        print("第 %d 击  %d°s  %.2fg  轴%s(%.2f)  %s%d  力度%d  %s%s"
              % (hits, int(mag), amag, axis, ratio, name, note, vel,
                 "已发送" if ok else "未连接", tag))

    if not armed:
        if mag < LO_DPS:
            armed = True
        elif last_unit is not None and mag > REARM_TURN_MAG and time.ticks_diff(now, last_hit) > COOLDOWN_MS:
            # 滚奏时槌子停不下来，靠"方向掉头"重新上膛
            ru = dx / mag * last_unit[0] + dy / mag * last_unit[1] + dz / mag * last_unit[2]
            if ru < REARM_TURN_DOT:
                armed = True

    time.sleep_ms(5)