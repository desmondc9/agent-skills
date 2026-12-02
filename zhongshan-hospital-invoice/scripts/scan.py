# -*- coding: utf-8 -*-
"""从小程序「电子票据」列表顶部滚到底部，完整扫描所有票据，生成 inventory.json。

每条记录：票据号、金额、支付日期、「查看详情」按钮坐标、出现时的滚动步数。
只读操作：仅点击「展开全部」与滚动，绝不点击支付 / 退费 / 挂号 / 预约 / 查看详情。

前提：小程序已进入「电子票据」页，已选好就诊人，时间筛选已设为「近一年」。

用法：
    python scan.py --out <输出目录> [--since 2026-01-01]   # 扫描并写 <输出目录>/inventory.json
    python scan.py --out <输出目录> --show                  # 只打印已有 inventory.json
"""
import json
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cua

SCROLL_STEP = -3
MAX_STEPS = 140


def mp_center():
    rect = cua.find_mp_window() or (0, 0, 1536, 960)
    return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2


def click(x, y):
    cua.send("click", x=int(x), y=int(y))
    time.sleep(0.5)


def scroll(n=SCROLL_STEP, times=1):
    cx, cy = mp_center()
    for _ in range(times):
        cua.send("scroll", x=cx, y=cy, amount=n)
        time.sleep(0.18 if times > 1 else 0.35)


def to_top():
    scroll(30, times=8)
    time.sleep(0.5)


def signature(boxes):
    return tuple(sorted((b["text"], b["cy"] // 4) for b in boxes))


def parse_screen(boxes, step, mp_x0):
    """把一屏 OCR 结果解析成票据列表。

    同一张票的版式（自上而下）：金额 → 「查看详情」（同一行）→ 状态 → 支付时间 → 票据号码。
    即「查看详情」在「票据号码」上方约 90px，且位于小程序窗口右侧。
    OCR 常把「支付时间」与其右侧的时间值合并成一个框，形如「支付时间2026-11-2512:04」。
    """
    nums = []
    for b in boxes:
        for m in re.finditer(r"(?<!\d)(\d{10})(?!\d)", b["text"]):
            nums.append({"no": m.group(1), "cy": b["cy"]})
    details = [b for b in boxes if "查看详情" in b["text"] and b["cx"] > mp_x0 + 287]
    dates, times = [], []
    for b in boxes:
        for m in re.finditer(r"(20\d{2}-\d{2}-\d{2})(\d{2}:\d{2})?", b["text"]):
            dates.append((m.group(1), b["cy"]))
            if m.group(2):
                times.append((m.group(2), b["cy"]))
    amounts = []
    for b in boxes:
        for m in re.finditer(r"[¥￥]\s*([\d,]+\.\d{2})", b["text"]):
            amounts.append((float(m.group(1).replace(",", "")), b["cy"]))
    out = []
    for n in nums:
        cands = [d for d in details if (n["cy"] - 140) <= d["cy"] <= (n["cy"] - 20)]
        if not cands:
            continue
        d = min(cands, key=lambda z: abs(z["cy"] - (n["cy"] - 92)))
        dc = [x for x in dates if x[1] <= n["cy"] + 5]
        date = max(dc, key=lambda z: z[1])[0] if dc else ""
        tc = [x for x in times if (n["cy"] - 70) <= x[1] <= n["cy"]]
        tme = max(tc, key=lambda z: z[1])[0] if tc else ""
        ac2 = [x for x in amounts if x[1] <= d["cy"] + 10]
        amt = max(ac2, key=lambda z: z[1])[0] if ac2 else None
        out.append({"票据号": n["no"], "金额": amt, "日期": date, "时间": tme,
                    "详情x": d["cx"], "详情y": d["cy"], "step": step})
    return out


def show(inv_path, since):
    with open(inv_path, encoding="utf-8") as f:
        inv = json.load(f)["tickets"]
    for k, v in sorted(inv.items(), key=lambda z: z[1]["日期"], reverse=True):
        flag = "  <- 越界(早于 %s)" % since if v["日期"] and v["日期"] < since else ""
        print(f"  {k}  {v['日期']:>12}  ¥{v['金额'] or 0:>9.2f}  step={v['step']:>3}  详情({v['详情x']},{v['详情y']}){flag}")
    print(f"共 {len(inv)} 张")


def main():
    args = sys.argv[1:]
    if "--out" not in args:
        print(__doc__); return
    out_dir = args[args.index("--out") + 1]
    os.makedirs(out_dir, exist_ok=True)
    inv_path = os.path.join(out_dir, "inventory.json")
    since = args[args.index("--since") + 1] if "--since" in args else "0000-00-00"
    if "--show" in args:
        if os.path.exists(inv_path):
            show(inv_path, since)
        else:
            print("inventory.json 不存在")
        return

    rect = cua.find_mp_window(refresh=True)
    if rect is None:
        print("!! 未找到小程序窗口「%s」，请先打开小程序并进入电子票据页" % cua.MP_TITLE)
        return
    mp_x0 = rect[0]
    print("滚动回顶部...")
    to_top()
    top = [b["text"] for b in cua.ocr_mp() if "票据" in b["text"] or "近一年" in b["text"]]
    print("顶部确认：", top[:4])
    if not any("电子票据与纸质票据同等效力" in t for t in top):
        print("!! 当前页面似乎不是电子票据列表页，请先手动进入后再运行")

    tickets = {}
    prev_sig, same = None, 0
    start = time.time()
    step = 0
    for step in range(MAX_STEPS):
        boxes = cua.ocr_mp()
        if not boxes:
            scroll(); continue
        sig = signature(boxes)
        same = same + 1 if sig == prev_sig else 0
        prev_sig = sig
        # 展开当前屏可见的分组（一次只点一个，点完重扫）
        ex = [b for b in boxes if "展开全部" in b["text"]]
        if ex:
            click(ex[0]["cx"], ex[0]["cy"])
            boxes = cua.ocr_mp()
        found = parse_screen(boxes, step, mp_x0)
        for t in found:
            tickets.setdefault(t["票据号"], t)
        if step % 5 == 0 or found:
            print(f"step {step:>3}  本屏 {len(found)} 张  累计 {len(tickets)}  用时 {time.time()-start:.0f}s", flush=True)
        if same >= 2:
            print(f"step {step}: 连续相同帧，判定已到底部")
            break
        scroll()

    with open(inv_path, "w", encoding="utf-8") as f:
        json.dump({"scanned_steps": step, "tickets": tickets}, f, ensure_ascii=False, indent=1)
    print(f"\n== 扫描完成，共 {len(tickets)} 张票，用时 {time.time()-start:.0f}s → {inv_path} ==")
    show(inv_path, since)


if __name__ == "__main__":
    main()
