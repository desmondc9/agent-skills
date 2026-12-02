# -*- coding: utf-8 -*-
"""自动遍历小程序「电子票据」列表，逐张「查看详情 → 复制链接 → 下载归档 → 返回列表」。

依赖 scan.py 先生成的 inventory.json 作为权威清单；每次处理一张票后列表会重置到顶部并
折叠所有分组，因此每张票都要重新滚动定位（脚本内部自动完成）。

安全边界：只点击「展开全部」「查看详情」「复制链接」「返回」，
          绝不点击支付 / 退费 / 挂号 / 预约 / 邮箱发送 / 「下载电子票据PDF」。

用法：
    python harvest.py --out <输出目录> --patient <姓名> [--limit N] [--since 2026-01-01]
    python harvest.py --out <输出目录> --patient <姓名> --status

状态文件 harvest_state.json 记录已处理 / 失败的票据号，可分批续跑。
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
import scan
import fetch

BACK_OFFSET = (20, 42)      # 小程序窗口左上角「返回」箭头相对窗口原点的偏移
MAX_STEPS = 60


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def click(x, y):
    cua.send("click", x=int(x), y=int(y))
    time.sleep(0.5)


def is_list(boxes):
    return any("电子票据与纸质票据同等效力" in b["text"] for b in boxes)


def is_detail(boxes):
    return any("复制链接" in b["text"] for b in boxes)


def back_to_list():
    rect = cua.find_mp_window(refresh=True)
    if rect is None:
        return False
    bx, by = rect[0] + BACK_OFFSET[0], rect[1] + BACK_OFFSET[1]
    for _ in range(3):
        click(bx, by)
        time.sleep(1.0)
        if is_list(cua.ocr_mp()):
            return True
    return False


def find_pending(done, failed, since):
    """从列表顶部滚动，返回第一张可见的待下载票（scan.parse_screen 结构）。"""
    rect = cua.find_mp_window(refresh=True) or (0, 0, 1536, 960)
    prev_sig, same = None, 0
    for step in range(MAX_STEPS):
        boxes = cua.ocr_mp()
        if not is_list(boxes):
            print("   (非列表页，尝试返回)")
            if not back_to_list():
                return None
            scan.to_top()
            boxes = cua.ocr_mp()
        sig = scan.signature(boxes)
        same = same + 1 if sig == prev_sig else 0
        prev_sig = sig
        # 展开当前屏可见的分组（最多 2 个）
        for _ in range(2):
            ex = [b for b in boxes if "展开全部" in b["text"]]
            if not ex:
                break
            click(ex[0]["cx"], ex[0]["cy"])
            boxes = cua.ocr_mp()
        items = scan.parse_screen(boxes, step, rect[0])
        pending = [t for t in items
                   if t["票据号"] not in done and t["票据号"] not in failed
                   and (not since or not t["日期"] or t["日期"] >= since)]
        if pending:
            return pending[0]
        if same >= 2:
            return None
        scan.scroll()
    return None


def status(out_dir, since):
    inv = load_json(os.path.join(out_dir, "inventory.json"), {}).get("tickets", {})
    led = set(load_json(os.path.join(out_dir, "invoices.json"), {}).keys())
    st = load_json(os.path.join(out_dir, "harvest_state.json"), {"done": [], "failed": {}})
    inscope = {k: v for k, v in inv.items() if not since or not v["日期"] or v["日期"] >= since}
    todo = [k for k in inscope if k not in led]
    print(f"清单 {len(inscope)} 张 / 已归档 {len(led & set(inscope))} / 待下载 {len(todo)}")
    if st.get("failed"):
        print(f"失败记录 {len(st['failed'])}: {st['failed']}")
    return todo


def harvest(out_dir, patient, limit, since, download_dir):
    st_path = os.path.join(out_dir, "harvest_state.json")
    st = load_json(st_path, {"done": [], "failed": {}, "count": 0})
    done = set(st.get("done", [])) | set(load_json(os.path.join(out_dir, "invoices.json"), {}).keys())
    failed = st.get("failed", {})
    processed = 0
    start = time.time()
    print(f"起始：已归档/已处理 {len(done)} 张，本次上限 {limit or '不限'}")

    while limit is None or processed < limit:
        print(f"\n--- 第 {processed+1} 张 ({time.time()-start:.0f}s) ---", flush=True)
        if not is_list(cua.ocr_mp()):
            if not back_to_list():
                print("无法回到列表，中止"); break
        scan.to_top()
        target = find_pending(done, failed, since)
        if target is None:
            print("没有更多待下载票据，结束。")
            break
        num, dx, dy = target["票据号"], target["详情x"], target["详情y"]
        print(f"  目标 {num}  {target['日期']}  ¥{target['金额']}  详情({dx},{dy})", flush=True)

        click(dx, dy)
        time.sleep(1.1)
        if not is_detail(cua.ocr_mp()):
            print(f"  !! {num} 未进入详情页（可能已退费/按钮灰色），标记跳过")
            failed[num] = "未进入详情页"
            done.add(num)
            st["done"], st["failed"] = sorted(done), failed
            save_json(st_path, st)
            if not back_to_list():
                break
            continue

        # 点击「复制链接」（详情页上按 OCR 定位，不依赖固定坐标）
        det = [b for b in cua.ocr_mp() if "复制链接" in b["text"]]
        if not det:
            print(f"  !! {num} 详情页未找到「复制链接」按钮")
            failed[num] = "详情页无复制链接"
            done.add(num)
            st["done"], st["failed"] = sorted(done), failed
            save_json(st_path, st)
            if not back_to_list():
                break
            continue
        click(det[0]["cx"], det[0]["cy"])
        time.sleep(0.5)
        link = ""
        for _ in range(3):
            link = (cua.send("clipboard_get").get("text") or "").strip()
            if "fspj/qr" in link or "fspj/toPreview" in link:
                break
            time.sleep(0.4)
        print(f"  链接 {link[:90]}...", flush=True)
        if "fspj/" not in link:
            print(f"  !! {num} 未取得有效链接")
            failed[num] = "复制链接失败"
        else:
            try:
                before = set(load_json(os.path.join(out_dir, "invoices.json"), {}).keys())
                res = fetch.fetch_one(link, out_dir, patient, download_dir)
                print("  " + res.replace("\n", "\n  "), flush=True)
                after = set(load_json(os.path.join(out_dir, "invoices.json"), {}).keys())
                added = after - before
                if added:
                    print(f"  ++ 新增归档 {sorted(added)}", flush=True)
                    if num not in added:
                        print(f"  !! 警告：目标 {num} 与实际归档 {sorted(added)} 不一致")
                else:
                    print("  (无新增，可能已归档)")
                done |= after
            except Exception as e:
                print(f"  !! {num} 下载失败 {type(e).__name__}: {e}")
                failed[num] = str(e)[:120]
        done.add(num)
        st["done"] = sorted(done)
        st["failed"] = failed
        st["count"] = st.get("count", 0) + 1
        save_json(st_path, st)
        processed += 1
        if not back_to_list():
            print("  返回列表失败，中止"); break

    print(f"\n本次处理 {processed} 张，用时 {time.time()-start:.0f}s")
    status(out_dir, since)


def main():
    args = sys.argv[1:]
    if "--out" not in args:
        print(__doc__); return
    out_dir = args[args.index("--out") + 1]
    patient = args[args.index("--patient") + 1] if "--patient" in args else ""
    since = args[args.index("--since") + 1] if "--since" in args else ""
    download_dir = args[args.index("--downloads") + 1] if "--downloads" in args else fetch.archive_default_downloads()
    os.makedirs(out_dir, exist_ok=True)
    if "--status" in args:
        status(out_dir, since); return
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else None
    harvest(out_dir, patient, limit, since, download_dir)


if __name__ == "__main__":
    main()
