#!/usr/bin/env python3
"""双槌 BLE 体检工具：扫得到？连得上？notify 收得到？

游戏里出现「Could not start notify on 0014: Unreachable」时，先用这个脚本定位：
是槌本身的问题，还是游戏代码的问题。

用法：
    python ble_probe.py scan            # 列出附近所有 BLE 设备（含 AirDrum-x、RSSI）
    python ble_probe.py test            # 依次连两只槌，各听 6 秒，统计收包
    python ble_probe.py test --secs 10  # 听久一点
    python ble_probe.py test --stick 2  # 只测 2 号槌

判定：
    scan 里根本没有 AirDrum-2   → 板子没广播（固件/没上电/名字不对）
    connect 失败                → 被别的进程占着，或地址是 Windows 的旧缓存
    start_notify 失败           → 槌的 BLE 栈卡住（重新上电），或特征 UUID 不对
    notify 开了但敲不出包        → 固件没发 Note On，或敲击没触发
"""

import argparse
import asyncio
import sys
import time

from bleak import BleakClient, BleakScanner

CHR = "7772e5db-3868-4112-a1a9-f2669d106bf3"
STICK_NAMES = {1: ("AirDrum-1", "AirDrum"), 2: ("AirDrum-2",)}
STICK_LABEL = {1: "AirDrum-1", 2: "AirDrum-2"}


def parse_midi(data):
    """和 game.py 同一套解析。认两种固件：

      重测版 v10+（9 字节）：80 80 99 note vel + 4 字节板内命中时刻（小端）→ 按 9 字节步长对齐
      旧版（5 字节）      ：80 80 99 note vel → 扫 0x9x 三连
    9 字节包不按步长对齐的话，包尾时间戳可能被扫成一条假的 Note On。
    """
    out = []
    n = len(data)
    if n >= 9 and n % 9 == 0 and (data[0] & 0x80) and (data[1] & 0x80):
        i = 0
        while i + 9 <= n:
            st = data[i + 2]
            if 0x90 <= st <= 0x9F and (data[i + 4] & 0x7F) > 0:
                out.append((st, data[i + 3] & 0x7F, data[i + 4] & 0x7F))
            i += 9
        return out
    for i in range(n - 2):
        st = data[i]
        if 0x90 <= st <= 0x9F and data[i + 1] < 0x80 and data[i + 2] < 0x80 and data[i + 2] > 0:
            out.append((st, data[i + 1], data[i + 2]))
    return out


async def cmd_scan():
    print("扫描 6 秒…\n", flush=True)
    devs = await BleakScanner.discover(timeout=6.0, return_adv=True)
    rows = []
    for addr, (d, adv) in devs.items():
        name = getattr(adv, "local_name", None) or d.name or ""
        rows.append((adv.rssi, addr, name))
    rows.sort(key=lambda r: -r[0])

    print("%-20s %-6s %s" % ("地址", "RSSI", "名称"))
    print("-" * 56)
    for rssi, addr, name in rows:
        print("%-20s %-6d %s" % (addr, rssi, name))

    print("")
    hit = 0
    for stick in (1, 2):
        names = [r for r in rows if r[2] in STICK_NAMES[stick]]
        if names:
            hit += 1
            print("[OK]   %s 在广播：%s（RSSI %d）" % (
                STICK_LABEL[stick], names[0][1], names[0][0]))
        else:
            print("[缺]   没扫到 %s" % STICK_LABEL[stick])
    if hit == 0:
        print("\n两只都没扫到：先确认板子上电、串口打印「广播中」、广播名是 AirDrum-1/2")
    return hit


async def find_one(stick):
    devs = await BleakScanner.discover(timeout=6.0, return_adv=True)
    for _addr, (d, adv) in devs.items():
        name = getattr(adv, "local_name", None) or d.name or ""
        if name in STICK_NAMES[stick]:
            return d, name
    return None, None


def dump_gatt(client):
    print("  当前 GATT 表：", flush=True)
    for s in client.services:
        print("    服务 %s" % s.uuid, flush=True)
        for c in s.characteristics:
            flag = "  ← MIDI 特征" if c.uuid.lower() == CHR.lower() else ""
            print("      %s  %s%s" % (c.uuid, c.properties, flag), flush=True)


async def test_one(stick, secs):
    print("\n=== 测 %s ===" % STICK_LABEL[stick], flush=True)
    dev, name = await find_one(stick)
    if dev is None:
        print("  没扫到 %s，跳过" % STICK_LABEL[stick], flush=True)
        return False

    print("  扫到：%s（%s）" % (name, dev.address), flush=True)
    hits = []

    def on_midi(_h, data):
        for _st, note, vel in parse_midi(bytes(data)):
            if vel:
                hits.append((time.perf_counter() * 1000.0, note, vel))

    client = BleakClient(dev, timeout=20.0)
    try:
        await client.connect()
    except Exception as e:
        print("  连接失败：%s" % e, flush=True)
        print("  → 先关掉所有占着蓝牙的程序（桥接/游戏/Python 窗口），再重新上电这只槌", flush=True)
        return False
    print("  已连接", flush=True)

    try:
        await client.start_notify(CHR, on_midi)
    except Exception as e:
        print("  start_notify 失败：%s" % e, flush=True)
        try:
            dump_gatt(client)
        except Exception as e2:
            print("  连 GATT 表都读不出来：%s" % e2, flush=True)
        print("  → 多半是这只槌的 BLE 栈卡住了：拔电池/复位重新上电，再跑一次", flush=True)
        try:
            await client.disconnect()
        except Exception:
            pass
        return False

    print("  notify 已开启，听 %d 秒，请敲这只槌…" % secs, flush=True)
    await asyncio.sleep(secs)
    try:
        await client.disconnect()
    except Exception:
        pass

    if not hits:
        print("  一个包都没收到 → 固件没发 Note On，或敲击没触发（回去看串口打印）", flush=True)
        return False

    gaps = [b[0] - a[0] for a, b in zip(hits, hits[1:])]
    gaps.sort()
    print("  收到 %d 个 Note On" % len(hits), flush=True)
    if gaps:
        print("  间隔 最小 %.0f ms / 中位 %.0f ms / 最大 %.0f ms" % (
            gaps[0], gaps[len(gaps) // 2], gaps[-1]), flush=True)
    vel = [h[2] for h in hits]
    print("  velocity %d–%d（均值 %.0f）" % (min(vel), max(vel), sum(vel) / len(vel)), flush=True)
    return True


async def cmd_test(secs, only):
    ok = {}
    for stick in ([only] if only else (1, 2)):
        ok[stick] = await test_one(stick, secs)
        await asyncio.sleep(1.0)

    print("\n=== 结论 ===", flush=True)
    for stick in sorted(ok):
        print("  %s：%s" % (STICK_LABEL[stick], "通" if ok[stick] else "不通"), flush=True)
    if ok and all(ok.values()) and len(ok) == 2:
        print("  两只都通 → 回游戏里跑 python game.py", flush=True)
        return 0
    print("  有不通的：先按上面的提示查（占用的进程 / 重新上电 / 固件广播名）", flush=True)
    return 1


def main():
    ap = argparse.ArgumentParser(description="双槌 BLE 体检")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("scan", help="列出附近 BLE 设备")
    t = sub.add_parser("test", help="依次测试两只槌的连接与收包")
    t.add_argument("--secs", type=int, default=6)
    t.add_argument("--stick", type=int, choices=(1, 2), default=None)
    args = ap.parse_args()

    if args.cmd == "scan":
        return 0 if asyncio.run(cmd_scan()) else 1
    if args.cmd == "test":
        return asyncio.run(cmd_test(args.secs, args.stick))

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
