# 专项 D · 网页版「左右开弓」

纯前端的 HTML5 节奏小游戏：**不用装 Python / pygame**，Chrome / Edge 打开 `index.html` 就能玩。
两种输入：**Web Bluetooth 直接连两只 AirDrum 槌**，或键盘 `F` / `J`。

```
web/
├─ index.html          页面
├─ style.css           样式
├─ engine.js           谱面 + 判定引擎（与 Python 版 engine.py/charts.py 同口径，Node 也能跑）
├─ game.js             渲染(canvas) / 声音(WebAudio) / 输入(Web Bluetooth·键盘·自动) / 交互
├─ engine_check.js     纯逻辑自测（Node，可选）
└─ README_网页版.md    本文件
```

## 1. 怎么玩

用 **Chrome 或 Edge** 打开 `index.html`（双击即可，file:// 能跑）。

| 输入方式 | 操作 |
|---|---|
| **蓝牙槌** | 点「连接蓝牙槌」→ 浏览器弹出设备框 → 选 `AirDrum-1`（左手）或 `AirDrum-2`（右手）；再点一次连另一只 |
| **键盘** | `F` = 左手，`J` = 右手（不用蓝牙也能玩） |
| **自动演奏** | 勾上「自动演奏」看画面（录屏 / 演示） |

- `空格` 开始 / 重开 · `R` 重来 · `Esc` 返回选谱 · `1` `2` 切谱（选谱页）· `M` 节拍器
- 选谱页可调：**延迟补偿**（默认 35 ms）、**方块提前量**（默认 2200 ms）、节拍器开关
- 蓝牙槌按广播名分左右：以 `-2` 结尾 → 右手槌；其它 → 左手槌

> 没连蓝牙也能玩：键盘 F/J 或勾「自动演奏」。
> 若 file:// 下蓝牙选择框弹不出来，在 `web` 目录起一个本地服务器再开：
> `python -m http.server 8000` → 浏览器打开 `http://localhost:8000/`
> （Web Bluetooth 需要安全上下文，`localhost` 算安全上下文。）
> 还有：Windows 蓝牙设置里**不要**给 AirDrum-2 配对/连接，会占用连接（见 `../README_游戏.md` 第 9 节）。

## 2. 玩法与判定（与 Python 版完全一致）

- 左右两条轨道：左轨 = 左手槌（底鼓），右轨 = 右手槌（军鼓）；方块落到判定线时用对应那只槌敲。
- `Δt = 收到击打的时刻 −（谱面时刻 + 延迟补偿）`

| 判定 | 条件 |
|---|---|
| Perfect | \|Δt\| ≤ 60 ms |
| Good | 60 < \|Δt\| ≤ 120 ms |
| Miss（漏击） | 超过 120 ms 没敲 |
| Miss（错手） | 该左手时用了右手（或反之），时间再准也是 Miss |
| Miss（偏差过大） | 手对了但 120 < \|Δt\| ≤ 200 ms |
| 空击（只统计） | \|Δt\| > 200 ms 什么都没对上 |

- 算分：Perfect 100 / Good 50 / Miss 0；**左右手准确率 = (Perfect+Good) / 该手音符数**，结算页分别显示。
- 两张谱（和 Python 版一字不差）：
  - 练习曲 60 BPM：35 音符（L17/R18），47 s，齐敲 5 处 / 交替 14 处 / 单手段 2 段
  - 进阶曲 90 BPM：47 音符（L24/R23），33.3 s，齐敲 6 处 / 交替 17 处 / 单手段 4 段

## 3. 判定日志

结算页点「下载判定日志」→ `d_judge_web_<BPM>_<时间>.txt`，格式与 Python 版 `d_judge_*.txt` 相同
（`JUDGE, …` 逐条 + `# ACC, L/R, …` + `# SUMMARY, … wrong_hand=…, off_miss=…`）。
放到 `d_stats.py` 旁边：`python d_stats.py d_judge_web_60_xxx.txt` 就能统计偏差中位数 / 错手次数。

## 4. 演示用 URL 参数

| 地址 | 作用 |
|---|---|
| `index.html` | 正常进入选谱页 |
| `index.html?demo=1` | 自动演奏 60 BPM |
| `index.html?demo=1&chart=90` | 自动演奏 90 BPM |
| `index.html?demo=1&wrong=10` | 自动演奏，但前 10 个**单音**故意用错手 → 结算页 `错手 10`、`Miss 10` |

`wrong=` 只挑「附近 260 ms 内没有另一只手音符」的单音（和 Python 版 `wrong_hand_pool()` 同一规则）；
齐敲不能用——那时另一只手本来就有音符，用另一只手套上去是合法命中。

## 5. 怎么验证的

- `engine.js` 是纯逻辑（Node 可 require），`engine_check.js` 用 Node 跑 14 项：谱面计数、
  正点全 Perfect、窗口边界（60/61/120/121/250 ms）、齐敲早 125 ms → 偏差过大不算错手、
  错手 10 次全 Miss、全漏、日志格式 —— 全部通过。
- 用 Edge 无头模式（`--headless=new --screenshot --virtual-time-budget`）实际渲染并截图检查了
  选谱页、60 / 90 BPM 演奏中、结算页（含错手 10 演示）。截图见 `docs/screenshots/`。
- **没有**在真机蓝牙上跑过网页版：Web Bluetooth 的设备连接是标准写法（标准 BLE-MIDI 服务
  `03b80e5a-…`，固件特征 `7772e5db-…`），但如果浏览器弹不出设备，先用键盘 / Python 版顶一下。

## 6. 与 Python 版的关系

- 两套是同一个判定引擎的两份实现，口径、谱面、参数一致，日志可互相对。
- Python 版（`../game.py`）有 **bleak 已经实测通过** 的蓝牙链路 → 验收主证据还是用它的 10/21 日志。
- 网页版是「看起来不简陋」的展示版：彩色轨道、光晕、粒子、连击、评级。
