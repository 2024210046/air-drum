# 「多槌协同」智能空气鼓 —— 双槌节奏挑战「左右开弓」

大作业代码仓库。ESP32-S3 + MPU6050 做两只空气鼓槌，BLE-MIDI 上报击打；
电脑端 Python 接两槌、合成出声、写验收日志；本组选题 **方向 D：双槌节奏挑战**。

```
firmware/      两只鼓槌的 MicroPython 固件（重测版 v10：COOLDOWN_MS=170；Note On 9 字节，带板内时间戳）
host/          基本要求：电脑端桥接（含 B7 延迟记录）+ 验收评分 analyze.py + B7 测量脚本 b7_e2e / b7_loopback
game/          方向 D：判定引擎、谱面、游戏、自测、统计（web/ = 网页版 HTML5 小游戏）
data/basic/legacy_20261214/  旧交接（12/14）的 HIT 日志 3 份
data/basic/retest_20261224/  重测（12/24）的 HIT 日志：B4_light / mid / heavy、B5v5、B6
data/d/        方向 D 的判定日志 d_judge_*.txt
docs/          任务书、分工表、B7_延迟结果_输出.md、验收结果汇总（md/docx）、screenshots/
```

---

## 1. 硬件与接线

两套相同的鼓槌：ESP32-S3 + MPU6050（每只槌一块板、一颗六轴）。

| MPU6050 | ESP32-S3 |
|---|---|
| VCC | 3V3（**不要接 5V 那根**，可能不带电） |
| GND | GND |
| SCL | GPIO5 |
| SDA | GPIO4 |

两个实测踩过的坑：

- 8 针模块别把 `XDA` / `XCL` 当 `SDA` / `SCL`：那是接磁力计的辅助 I²C，接上去灯亮、电平正常、就是扫不到 0x68。
- 必须接真正的 `SDA` / `SCL`，VCC 必须 3V3。

## 2. 环境

- Python 3.10+（开发用 3.12），电脑要有蓝牙。
- 依赖：

```bash
pip install -r requirements.txt        # bleak / pygame / numpy / mpremote
```

## 3. 固件烧录（B9 复现）

两块 ESP32-S3 先刷 MicroPython，再把固件拷进板内 `main.py`：

| 板子 | 烧的文件 | 广播名 | 板载灯 |
|---|---|---|---|
| 板 A（1 号槌） | `firmware/main.py` | `AirDrum-1` | 绿 |
| 板 B（2 号槌） | `firmware/main_2.py`（板内仍叫 `main.py`） | `AirDrum-2` | 蓝 |

```bash
mpremote connect COM6 fs cp firmware/main.py   :main.py     # 板 A
mpremote connect COM3 fs cp firmware/main_2.py :main.py     # 板 B
```

复位后串口应打印 `[AirDrum-1] 传感器 OK`、`广播中`，随后校准完成、LED 常亮。

- BLE 服务特征 UUID：`7772e5db-3868-4112-a1a9-f2669d106bf3`（BLE-MIDI，只处理 Note On，`status==0x99`）。
- 音色映射（`main.py` 顶部 `NOTE_MAP`）：

| 槌 | 竖直下敲 | 横扫 |
|---|---|---|
| 1 号槌 `AirDrum-1` | 36 底鼓 | 49 吊镲 |
| 2 号槌 `AirDrum-2` | 38 军鼓 | 51 开镲 |

- 固件关键参数（`firmware/main.py` 顶部，**重测版 v10**）：`HI_DPS=460`、`A_TH=1.75 g`、`GATE_RATIO=2.00`、
  `COOLDOWN_MS=170`（最小间隔 → 理论上限约 5.9 次/秒）、`BACKSWING_MS=380`；连击/回摆/上膛放宽：
  `ROLL_GAP_MS=500`、`ROLL_KILL_RATIO=0.55`、`ROLL_KILL_DOT=-0.75`、`REARM_TURN_DOT=-0.10`、`REARM_TURN_MAG=80`。
- 重测版固件的 Note On 包是 **9 字节**：`80 80 99 note vel` + 4 字节板内命中时刻（小端）；旧版是 5 字节。
  `game/game.py`、`game/ble_probe.py`、`game/web/game.js` 已按 9 字节步长适配（两种固件都能用）——
  不按步长走，包尾时间戳可能凑出「0x9X + 两个 <0x80」的假 Note On（实测随机 2000 包误报 3.6%）。

> ⚠️ 蓝牙提醒：不要在 Windows 蓝牙设置里给 `AirDrum-2` 配对/连接（系统会占着连接，
> 游戏写 CCCD 时报 `Unreachable`）。连不上先跑 `python game/ble_probe.py test`。

## 4. 基本要求：桥接 + 验收评分

```bash
cd host
python 空气鼓桥接.py --session b2        # 连两槌 + 合成出声 + 写 hits_b2_<时间>.txt
python analyze.py b2 hits_b2_xxx.txt --stick 1 --expect 20
python analyze.py b5 hits_b5_xxx.txt --stick 1
python analyze.py b6 hits_b6_xxx.txt --pairs 10
python analyze.py all 验收数据目录        # 目录内按 b1/b2/b3/b4_light/... 命名，一次全算
```

- 每收到一个 Note On 就写一行，接收端打时间戳，两槌同一时钟：

```
HIT, <槌编号>, <毫秒时间戳>, <velocity>, <音区/音色名>
```

- `analyze.py` 的 B2–B6 判定口径按任务书「三、统一测试协议」：B2 检出率、B3 误触发行数、
  B4 三档 velocity 均值递增、B5 滚奏速度 `(N-1)/(t末-t首)`、B6 ≤50 ms 配对 ≥8/10。
- 各验收场景的操作方法见任务书与 `README_交接.md`（不进仓库）。
- 日志分两处：`data/basic/legacy_20261214/`（旧交接 3 份）与 `data/basic/retest_20261224/`（重测 5 份：B4 轻/中/重、B5v5、B6）。
- **B7 延迟**：`host/b7_e2e.py`（`record` / `analyze`，dual 双通道或 touch 接触声代理）、`host/b7_loopback.py`（环回法，未取得可信样本）；
  桥接会另写 `LAT, stick, t_rx, t_play, e2e, rx` 延迟日志（不动 HIT 固定格式）。结果与口径见 `docs/B7_延迟结果_输出.md`。

## 5. 方向 D：双槌节奏挑战「左右开弓」

```bash
cd game
python d_check.py                      # 无硬件自测，16 项应全过
python game.py                         # 接两只槌，默认 60 BPM
python game.py --chart 90              # 90 BPM 谱
python game.py --no-ble                # 键盘 F / J 代替两只槌
python game.py --sim                   # 自动演奏（无硬件看画面）
python d_stats.py                      # 打完一局：偏差分布 / 中位数 / 建议延迟补偿
```

键盘：`空格` 开始 / 重开，`F` 左手，`J` 右手，`1` `2` 切谱面，`M` 节拍器，`Q` 退出。

### 5.1 规则

- 屏幕左右两条轨道：左轨 = 左手槌（1 号槌，底鼓），右轨 = 右手槌（2 号槌，军鼓）。
- 到点判定：`Δt = 收到击打的时刻 − (谱面时刻 + 延迟补偿)`，垂直下敲才计入（横扫的 note 49/51 忽略）。

| 判定 | 条件 |
|---|---|
| Perfect | \|Δt\| ≤ 60 ms |
| Good | 60 < \|Δt\| ≤ 120 ms |
| Miss（漏击） | 超过 120 ms 没敲 |
| Miss（错手） | 该左手时用了右手（或反之），**时间再准也是 Miss** |
| Miss（偏差过大） | 手对了但 120 < \|Δt\| ≤ 200 ms |
| 空击（只统计） | \|Δt\| > 200 ms 什么都没对上 |

优先级：先看正确的手（120 ms 内 → Perfect/Good；200 ms 内 → Miss 偏差过大），
正确的手附近没有音符才看另一只手（→ Miss 错手），再没有才算空击。
默认延迟补偿 35 ms（`--latency`）；方块提前 2200 ms 出现（`--approach`）。

- 算分：Perfect 100 / Good 50 / Miss 0。
- **左右手准确率** = （Perfect + Good）/ 该手音符数，结算页分别输出。
- 结束写 `d_judge_*.txt`：每个音符一行 `JUDGE, <idx>, <L/R>, <结果>, <原因>, <谱面时刻>, <击打时刻>, <Δt>`，
  末尾 `# ACC, L/R, 命中/总数, 准确率` 与 `# SUMMARY ... wrong_hand / off_miss / stray ...`。

### 5.2 两张谱面（D-1）

`game/charts.py` 用「一小节 8 格」的字符谱描述：`L` 左手、`R` 右手、`P` 双手齐敲、`.` 空。

| 谱面 | BPM | 时长 | 音符 | 左/右 | 齐敲 | 左右交替 | 单手连敲段 |
|---|---|---|---|---|---|---|---|
| 练习曲 60 BPM | 60 | 47 s | 35 | 17 / 18 | 5 处 | 14 处 | 2 段 [4, 4] |
| 进阶曲 90 BPM | 90 | 33.3 s | 47 | 24 / 23 | 6 处 | 17 处 | 4 段 [3, 3, 4, 4] |

- 60 BPM：八分 = 500 ms，单手连敲 2.0 次/秒；90 BPM：八分 = 333 ms，单手连敲 3.0 次/秒。
- **不写十六分**：90 BPM 十六分 167 ms，仍小于重测版固件的最小间隔 170 ms，会丢击（重测 B5 用八分 333 ms 的连敲）。
- `python game/charts.py` 打印体检表（三类节奏计数），`python game/d_check.py` 自证 D-1。

### 5.3 D-2 验收数据（错手 10 次全 Miss + 左右手准确率）

主证据：`data/d/d_judge_60_20261221_131305_091.txt`（60 BPM，延迟补偿 35 ms）。

```
# ACC, L, 4/17, 23.5%
# ACC, R, 5/18, 27.8%
# SUMMARY, notes=35, perfect=6, good=3, miss=26, wrong_hand=17, off_miss=1, stray=18, score=750/3500, grade=D
```

- 故意用错手敲 **17 次**（左手位用右手槌 10 次 + 右手位用左手槌 7 次），**17/17 全部判 Miss**。
- 同一局 Miss 拆分：错手 17 / 偏差过大 1 / 漏击 8；结束页同时输出左右手准确率 23.5% 与 27.8%。
- 要求是「故意错手 10 次全部 Miss」，实做 17 次（只多不少）。

### 5.4 数据索引（`data/d/`）

| 日志 | 内容 |
|---|---|
| `d_judge_60_20261221_131305_091.txt` | **D-2 主证据**：17 次错手全 Miss + 左右手准确率（延迟补偿 35 ms） |
| `d_judge_90_20261221_125953_124.txt` | 90 BPM 谱面实打（D-1）；延迟补偿 0 ms（标定局） |
| `d_judge_60_20261221_130352_080.txt` | 60 BPM，延迟补偿 0 ms 标定局 |
| `d_judge_60_20261221_130458_108.txt` | 60 BPM，延迟补偿 0 ms 标定局 |
| `d_judge_60_20261221_125854_004.txt` | 60 BPM，延迟补偿 0 ms 标定局 |
| `d_judge_60_20261220_233619_280.txt` | 60 BPM，延迟补偿 35 ms（旧判定规则） |
| `d_judge_60_20261220_233517_005.txt` | 60 BPM，延迟补偿 35 ms（旧判定规则） |
| `d_judge_60_20261214_15*.txt`（3 份） | 12/14 联调期（`--sim`/键盘/接槌初期） |

### 5.5 已知设计与改动（写报告「问题与改进」用）

- **延迟补偿**：实测端到端延迟并不低（B7：整链路 93–124 ms），判定基准取「谱面时刻 + 35 ms」只是经验起点；
  用 `d_stats.py` 看偏差中位数再改 `--latency`（先 `--latency 0` 敲一轮取中位数）。
- **错手 vs 偏差过大**：手用对了但偏出 120 ms（120–200 ms）判「偏差过大」Miss，不算错手；
  否则齐敲两只手一起早敲 125 ms 会被冤枉成两次错手（12/20 日志里真实出现过）。
- **错手只在单手段落做**：齐敲的一对两只手都有音符，用另一只手是合法命中，不算错手。
- **扫描/连接串行 + 只扫一轮**：两只槌同时 scan+connect 在 Windows 上会把对方 CCCD 写超时。
- **Windows 配对占用**：系统蓝牙里挂着 `AirDrum-2` 会 `start_notify: Unreachable`，删掉配对即可（实测）。
- **pygame 2.6.1 字体崩溃**：`font.match_font()` 在部分 Windows 上踩注册表非字符串项抛 TypeError，
  已改为按字体文件路径直接加载。
- **滚奏速度上限**：重测版固件 `COOLDOWN_MS=170`，理论上限约 5.9 次/秒（重测 B5 实测 4.27 次/秒）。

## 6. 分工

见 `docs/分工表.md`。

## 7. 网页版（`game/web/`）

用 Chrome / Edge 打开 `game/web/index.html` 就是一个 HTML5 小游戏（不用装 Python / pygame）：
**Web Bluetooth 直连两只 AirDrum 槌**（点「连接蓝牙槌」→ 选设备；再点一次连另一只），
也可以用键盘 `F` / `J` 或勾「自动演奏」。

- 判定口径、两张谱面与 Python 版完全一致（`game/web/engine.js` 是 `engine.py` 的 JS 移植，
  Node 自测 17 项全过：`node game/web/engine_check.js`）。
- 结算页「下载判定日志」→ `d_judge_web_<BPM>_<时间>.txt`，格式同 Python 版，`d_stats.py` 能直接读。
- 演示 URL 参数：`?demo=1`（自动演奏 60）、`?demo=1&chart=90`、`?demo=1&wrong=10`
  （自动演奏但前 10 个单音故意错手 → 结算页 `错手 10 / Miss 10`）。
- 截图：`docs/screenshots/`（选谱页 / 60 BPM / 90 BPM / 结算页 / 错手 10 结算页）。
- 说明：Web Bluetooth 链路尚未在真机上验证；**验收主证据仍是 Python 版真机日志**。
  网页版是更好看的展示版，细节见 `game/web/README_网页版.md`。

## 8. 验收结果汇总（旧交接 12/14 → 重测 12/24）

见 `docs/验收结果汇总_旧交接与重测.md`（同内容的 .docx 在 `docs/`）。

- B1–B4、B6、B8、B9：通过（B4/B6 采用 12/24 重测值：23.7/42.0/61.8、10/10）
- B5：临界通过 —— 4.27 次/秒（65 击 / 15.00 s，新固件 COOLDOWN_MS=170），余量 6.8%
- **B7：未达标** —— 外部视频整链路 93–124 ms（7/7 超 60；中位 100 ms，最小 93 ms），
  要求 ≤60 ms；内部段到入队 44.2–55.8 ms（不含混音/喇叭，偏乐观）；本机麦粗估 68.0 ms（不采信）
- 方向 D：D-1（60 / 90 BPM 两张谱，三类节奏齐全）、D-2（错手 17 次全 Miss，左手 23.5% / 右手 27.8%）通过

**仓库已切换到重测版**：`firmware/`（v10，COOLDOWN 170）、`host/` 桥接 + analyze + b7 脚本、`requirements.txt`、`docs/B7_延迟结果_输出.md`、
`data/basic/retest_20261224/`；旧版日志保留在 `data/basic/legacy_20261214/`。
