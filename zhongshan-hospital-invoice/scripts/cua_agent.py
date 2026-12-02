# -*- coding: utf-8 -*-
"""在独立桌面会话（child_session）里常驻的 GUI 助手：轮询命令文件，执行截图/点击/按键/剪贴板操作。

由主会话通过 VBS 启动（见 start_agent.vbs），与主会话通过共享文件通信：
  <工作目录>/cua_cmd.json     主会话写入命令 {"id": <int>, "action": ..., ...}
  <工作目录>/cua_result.json  助手写出结果 {"id":..., "ok":..., "msg":..., ...}
  <工作目录>/cua_shot.png     最新截图
  <工作目录>/cua_alive.txt    运行日志（用于确认助手存活）

工作目录由环境变量 ZS_CUA_DIR 指定，默认 C:\\Temp。

actions:
  screenshot              截全屏
  click      x, y         左键单击
  dblclick   x, y         双击
  rclick     x, y         右键单击
  move       x, y         移动鼠标
  key        keys         按键，支持 "+" 组合，如 "ctrl+l"、"page_down"、"end"
  type       text         输入文本（走剪贴板粘贴，支持中文）
  clipboard_get           读剪贴板文本
  clipboard_set  text     写剪贴板
  scroll     x, y, amount 滚轮（amount 正=上，负=下）
  windows                 列出顶层窗口标题与位置
  quit                    退出助手
"""
import json
import os
import time
import traceback

import win32api
import win32con
import win32gui
import win32clipboard
from PIL import ImageGrab

BASE = os.environ.get("ZS_CUA_DIR", r"C:\Temp")
os.makedirs(BASE, exist_ok=True)
CMD = os.path.join(BASE, "cua_cmd.json")
RESULT = os.path.join(BASE, "cua_result.json")
SHOT = os.path.join(BASE, "cua_shot.png")
ALIVE = os.path.join(BASE, "cua_alive.txt")

KEYS = {
    "enter": win32con.VK_RETURN, "return": win32con.VK_RETURN,
    "tab": win32con.VK_TAB, "esc": win32con.VK_ESCAPE, "escape": win32con.VK_ESCAPE,
    "space": win32con.VK_SPACE, "backspace": win32con.VK_BACK,
    "delete": win32con.VK_DELETE, "del": win32con.VK_DELETE,
    "home": win32con.VK_HOME, "end": win32con.VK_END,
    "page_up": win32con.VK_PRIOR, "pageup": win32con.VK_PRIOR,
    "page_down": win32con.VK_NEXT, "pagedown": win32con.VK_NEXT,
    "up": win32con.VK_UP, "down": win32con.VK_DOWN,
    "left": win32con.VK_LEFT, "right": win32con.VK_RIGHT,
    "f5": win32con.VK_F5, "f4": win32con.VK_F4,
    "ctrl": win32con.VK_CONTROL, "alt": win32con.VK_MENU, "shift": win32con.VK_SHIFT,
    "win": 0x5B,
}
for _c in "abcdefghijklmnopqrstuvwxyz":
    KEYS[_c] = ord(_c.upper())
for _c in "0123456789":
    KEYS[_c] = ord(_c)


def log(msg):
    with open(ALIVE, "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")


def screenshot():
    img = ImageGrab.grab(all_screens=False)
    img.save(SHOT)
    return {"size": list(img.size)}


def click(x, y, double=False, right=False):
    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.08)
    if right:
        win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTDOWN, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTUP, 0, 0)
    else:
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)
        if double:
            time.sleep(0.06)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0)
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0)


def press(keys):
    parts = [p.strip().lower() for p in keys.split("+")]
    codes = [KEYS.get(p) for p in parts]
    if any(c is None for c in codes):
        raise ValueError(f"未知按键：{keys} -> {parts}")
    for c in codes:
        win32api.keybd_event(c, 0, 0, 0)
    for c in reversed(codes):
        win32api.keybd_event(c, 0, win32con.KEYEVENTF_KEYUP, 0)


def clipboard_get():
    win32clipboard.OpenClipboard()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return ""
    finally:
        win32clipboard.CloseClipboard()


def clipboard_set(text):
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, str(text))
    finally:
        win32clipboard.CloseClipboard()


def list_windows():
    out = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if title.strip():
                r = win32gui.GetWindowRect(hwnd)
                out.append({"hwnd": hwnd, "title": title, "rect": list(r)})
        return True

    win32gui.EnumWindows(cb, None)
    return out


def run(cmd):
    a = cmd.get("action")
    if a == "screenshot":
        return screenshot()
    if a == "click":
        click(cmd["x"], cmd["y"]); return {"clicked": [cmd["x"], cmd["y"]]}
    if a == "dblclick":
        click(cmd["x"], cmd["y"], double=True); return {"dblclicked": [cmd["x"], cmd["y"]]}
    if a == "rclick":
        click(cmd["x"], cmd["y"], right=True); return {"rclicked": [cmd["x"], cmd["y"]]}
    if a == "move":
        win32api.SetCursorPos((int(cmd["x"]), int(cmd["y"]))); return {"moved": True}
    if a == "key":
        press(cmd["keys"]); return {"key": cmd["keys"]}
    if a == "type":
        clipboard_set(cmd["text"]); time.sleep(0.15); press("ctrl+v")
        return {"typed": len(cmd["text"])}
    if a == "clipboard_get":
        return {"text": clipboard_get()}
    if a == "clipboard_set":
        clipboard_set(cmd["text"]); return {"set": True}
    if a == "scroll":
        win32api.SetCursorPos((int(cmd["x"]), int(cmd["y"])))
        win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, int(cmd["amount"]) * 120, 0)
        return {"scrolled": cmd["amount"]}
    if a == "windows":
        return {"windows": list_windows()}
    raise ValueError(f"未知 action：{a}")


def main():
    with open(ALIVE, "w", encoding="utf-8") as f:
        f.write(f"AGENT START {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
    last_id = -1
    log("ready")
    while True:
        try:
            if os.path.exists(CMD):
                with open(CMD, encoding="utf-8") as f:
                    cmd = json.load(f)
                cid = cmd.get("id", 0)
                if cid != last_id:
                    last_id = cid
                    log(f"cmd {cid} {cmd.get('action')}")
                    res = {"id": cid, "ok": True, "msg": "", "shot": ""}
                    try:
                        extra = run(cmd)
                        if extra:
                            res.update(extra)
                        if cmd.get("action") == "screenshot":
                            res["shot"] = SHOT
                    except Exception as e:
                        res["ok"] = False
                        res["msg"] = f"{type(e).__name__}: {e}"
                        log("ERR " + traceback.format_exc().replace("\n", " ")[:400])
                    tmp = RESULT + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(res, f, ensure_ascii=False)
                    os.replace(tmp, RESULT)
                    try:
                        os.remove(CMD)
                    except OSError:
                        pass
                    if cmd.get("action") == "quit":
                        log("quit"); break
        except Exception:
            log("LOOP ERR " + traceback.format_exc().replace("\n", " ")[:400])
        time.sleep(0.25)


if __name__ == "__main__":
    main()
