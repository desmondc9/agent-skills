# -*- coding: utf-8 -*-
"""主会话侧控制台：向独立桌面里的 cua_agent.py 发命令，并对截图做 OCR。

用法：
    python cua.py shot                     # 截图 + OCR 出文字与坐标
    python cua.py mp                       # 截图 + OCR，只打印小程序窗口区域
    python cua.py click X Y / dblclick / rclick
    python cua.py key "page_down"
    python cua.py type "文本"
    python cua.py clip                     # 读独立桌面剪贴板
    python cua.py scroll X Y N
    python cua.py windows                  # 列出窗口（用于确认小程序是否打开）
    python cua.py find "查看详情"
    python cua.py quit

作为模块：
    import cua
    cua.send("click", x=100, y=200)
    cua.ocr()                  -> [{"text","cx","cy","box","score"}, ...]
    cua.find_mp_window()       -> (x0, y0, x1, y1) 或 None
    cua.ocr_mp()               -> 仅小程序窗口区域的 OCR 框（坐标已换算回全屏）
"""
import json
import os
import sys
import time

BASE = os.environ.get("ZS_CUA_DIR", r"C:\Temp")
CMD = os.path.join(BASE, "cua_cmd.json")
RESULT = os.path.join(BASE, "cua_result.json")
SHOT = os.path.join(BASE, "cua_shot.png")
MP_TITLE = "复旦大学附属中山医院"   # 小程序窗口标题

_id = 0
_ocr_engine = None
_mp_rect = None


def send(action, **kw):
    """向独立桌面助手发一条命令并等待结果。"""
    global _id
    _id += 1
    cid = _id + int(time.time())
    cmd = {"id": cid, "action": action}
    cmd.update(kw)
    for _ in range(60):
        if not os.path.exists(CMD):
            break
        time.sleep(0.1)
    with open(CMD, "w", encoding="utf-8") as f:
        json.dump(cmd, f, ensure_ascii=False)
    for _ in range(120):
        if os.path.exists(RESULT):
            try:
                with open(RESULT, encoding="utf-8") as f:
                    r = json.load(f)
                if r.get("id") == cid:
                    return r
            except Exception:
                pass
        time.sleep(0.1)
    return {"ok": False, "msg": "timeout waiting result（助手未运行？用 start_agent.vbs 启动）"}


def agent_alive():
    """检查助手是否在响应。"""
    r = send("windows")
    return bool(r.get("ok"))


def ocr(path=SHOT):
    """对截图做 OCR，返回文字框列表（含中心坐标）。"""
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    result, _ = _ocr_engine(path)
    boxes = []
    if not result:
        return boxes
    for box, text, score in result:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        boxes.append({"text": text,
                      "cx": int(sum(xs) / len(xs)),
                      "cy": int(sum(ys) / len(ys)),
                      "box": [[int(x), int(y)] for x, y in box],
                      "score": round(float(score), 2)})
    return boxes


def find_mp_window(refresh=False):
    """定位小程序窗口矩形 (x0, y0, x1, y1)；未找到返回 None。"""
    global _mp_rect
    if _mp_rect is not None and not refresh:
        return _mp_rect
    r = send("windows")
    for w in r.get("windows", []):
        if w["title"].strip() == MP_TITLE:
            _mp_rect = tuple(w["rect"])
            return _mp_rect
    return None


def ocr_mp(refresh=False):
    """只对小程序窗口区域做 OCR（裁剪后再识别，更快），坐标换算回全屏。"""
    global _mp_rect
    rect = find_mp_window(refresh=True) if refresh else find_mp_window()
    if rect is None:
        rect = find_mp_window(refresh=True)
    if rect is None:
        return []
    _mp_rect = rect
    if not send("screenshot").get("ok"):
        return []
    time.sleep(0.15)
    from PIL import Image
    x0, y0, x1, y1 = rect
    crop_path = os.path.join(BASE, "cua_mp.png")
    Image.open(SHOT).crop((x0, y0, x1, y1)).save(crop_path)
    out = []
    for b in ocr(crop_path):
        b["cx"] += x0
        b["cy"] += y0
        out.append(b)
    return out


def find_text(boxes, needle):
    return [b for b in boxes if needle in b["text"]]


def show(boxes):
    for b in sorted(boxes, key=lambda z: (z["cy"], z["cx"])):
        print(f"  ({b['cx']:>4},{b['cy']:>4})  {b['text']}")
    print(f"--- {len(boxes)} 项 ---")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return
    a = args[0]
    if a == "shot":
        print("shot:", send("screenshot"))
        time.sleep(0.2)
        show(ocr())
    elif a == "mp":
        show(ocr_mp(refresh=True))
    elif a in ("click", "dblclick", "rclick", "move"):
        print(send(a, x=int(args[1]), y=int(args[2])))
    elif a == "key":
        print(send("key", keys=args[1]))
    elif a == "type":
        print(send("type", text=args[1]))
    elif a == "clip":
        print("CLIP:", repr(send("clipboard_get").get("text", "")))
    elif a == "setclip":
        print(send("clipboard_set", text=args[1]))
    elif a == "scroll":
        print(send("scroll", x=int(args[1]), y=int(args[2]), amount=int(args[3])))
    elif a == "windows":
        r = send("windows")
        if not r.get("ok"):
            print("助手无响应：", r.get("msg")); return
        for w in r.get("windows", []):
            print(f"  {w['hwnd']:>8} {w['rect']}  {w['title']}")
    elif a == "find":
        time.sleep(0.2)
        show(find_text(ocr_mp(refresh=True), args[1] if len(args) > 1 else ""))
    elif a == "quit":
        print(send("quit"))
    else:
        print("未知命令：", a)


if __name__ == "__main__":
    main()
