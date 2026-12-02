# -*- coding: utf-8 -*-
"""从小程序「复制链接」得到的票据链接直接下载电子发票 PDF（绕开 Chrome 的「下载不安全文件」放行）。

用法：
    python fetch.py --out <输出目录> --patient <姓名> --cuaclip      # 从独立桌面剪贴板读链接并下载
    python fetch.py --out <输出目录> --patient <姓名> "<qr 链接>" [...]  # 显式传链接
    python fetch.py --out <输出目录> --patient <姓名> --file links.txt

链接形式（都支持）：
    http://zsyydzpj.zs-hospital.sh.cn:17500/fspj/qr?code=Zs80UF&info=<密文>
    http://zsyydzpj.zs-hospital.sh.cn:17500/fspj/toPreview?bm=Zs80UF&h=<加密单据号>

流程：
    qr 链接 → GET 页面 → 解析 formData.djh（加密单据号）
            → 复现页面自身的 POST loadPjxx（预热，显著降低 download 偶发 500）
            → GET download?bm=Zs80UF&h=<djh>   （带重试退避）
            → 按 Content-Disposition 文件名保存到下载目录
            → 调用 archive.py 归档到 <输出目录>/发票/ 并登记 invoices.json

注意：票据平台的 qr 页面与 download 接口会偶发「密文解密失败」或 HTTP 500（PDF 懒生成 / 限流），
      因此所有请求都带重试与退避，不要因为一次失败就放弃。
"""
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request

BASE = "http://zsyydzpj.zs-hospital.sh.cn:17500/fspj/"
ORIGIN = "http://zsyydzpj.zs-hospital.sh.cn:17500"
BM = "Zs80UF"
INVOICE_PREFIX = "31060126"
HERE = os.path.dirname(os.path.abspath(__file__))
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


def new_opener(referer=None):
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", UA), ("Referer", referer or BASE + "qr")]
    return op


def get_form(link, op, tries=5):
    """GET qr 页面并解析页面内嵌的 formData（JS 对象字面量 → dict）。"""
    last = ""
    for i in range(tries):
        try:
            html = op.open(link, timeout=30).read().decode("utf-8", "replace")
            if "密文解密失败" in html:
                last = "密文解密失败"
            else:
                m = re.search(r"var formData = JSON.stringify\((.*?)\);", html, re.S)
                if m:
                    js = re.sub(r"'(\w+)'\s*:", r'"\1":', m.group(1))
                    return json.loads(js)
                last = "页面无 formData(len=%d)" % len(html)
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, e)
        time.sleep(0.8 * (i + 1))
    raise RuntimeError("qr 页面重试 %d 次仍失败：%s" % (tries, last))


def get_djh(link, op=None):
    """从链接解析出加密单据号 djh（即 download 接口的 h 参数）。"""
    q = urllib.parse.urlparse(link)
    qs = urllib.parse.parse_qs(q.query)
    if "h" in qs:
        return qs["h"][0]
    if "info" not in qs:
        raise ValueError("链接里既没有 h 也没有 info 参数")
    op = op or new_opener(link)
    form = get_form(link, op)
    return form["djh"].replace("\\/", "/")


def warm_up(link, op, form):
    """复现 qr 页面自身的 loadPjxx 调用（仅使用页面给出的 formData，不额外构造数据）。"""
    req = urllib.request.Request(
        BASE + "loadPjxx",
        data=json.dumps(form, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json;charset=UTF-8",
                 "X-Requested-With": "XMLHttpRequest",
                 "Referer": link, "Origin": ORIGIN,
                 "Accept": "application/json, text/javascript, */*; q=0.01",
                 "User-Agent": UA})
    return op.open(req, timeout=30).read()


def download(djh, op, tries=6):
    """下载 PDF，重试应对服务端偶发 500。返回 (filename, bytes)。"""
    url = BASE + "download?bm=" + BM + "&h=" + urllib.parse.quote(djh, safe="")
    last = ""
    for i in range(tries):
        try:
            resp = op.open(url, timeout=60)
            data = resp.read()
            cd = resp.headers.get("Content-Disposition", "")
            m = re.search(r'filename="?([^";]+)"?', cd)
            fname = m.group(1) if m else "unknown.pdf"
            if data.startswith(b"%PDF"):
                return fname, data
            last = "返回的不是 PDF：%r" % data[:100]
        except Exception as e:
            last = "%s: %s" % (type(e).__name__, e)
        time.sleep(1.0 * (i + 1))
    raise RuntimeError("download 重试 %d 次仍失败：%s" % (tries, last))


def fetch_one(link, out_dir, patient, download_dir):
    """下载一个链接对应的发票并归档，返回可读的结果字符串。"""
    link = link.strip()
    op = new_opener(link)
    djh = get_djh(link, op)
    q = urllib.parse.urlparse(link)
    if "info" in urllib.parse.parse_qs(q.query):
        try:
            form = get_form(link, op)
            warm_up(link, op, form)
        except Exception:
            pass  # 预热非强制，download 仍有重试兜底
    fname, data = download(djh, op)
    path = os.path.join(download_dir, fname)
    if os.path.exists(path):
        stem, ext = os.path.splitext(fname)
        for i in range(1, 50):
            alt = os.path.join(download_dir, f"{stem} ({i}){ext}")
            if not os.path.exists(alt):
                path = alt
                break
    with open(path, "wb") as f:
        f.write(data)
    num = re.search(INVOICE_PREFIX + r"_(\d{10})", fname)
    if not num:
        return f"WARN  已保存 {os.path.basename(path)}，但文件名里没解析出票据号"
    number = num.group(1)
    out = subprocess.run(
        [sys.executable, os.path.join(HERE, "archive.py"),
         "--out", out_dir, "--patient", patient, "--downloads", download_dir, number],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return (f"OK    {os.path.basename(path)}  {len(data)}B\n      "
            + (out.stdout or out.stderr).strip().replace("\n", "\n      "))


def read_cua_clip():
    """从独立桌面 child_session 的剪贴板读链接（主会话剪贴板读不到，必须经助手）。"""
    sys.path.insert(0, HERE)
    import cua
    return (cua.send("clipboard_get").get("text") or "").strip()


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if "--out" not in args or "--patient" not in args:
        print(__doc__)
        return
    out_dir = args[args.index("--out") + 1]
    patient = args[args.index("--patient") + 1]
    download_dir = args[args.index("--downloads") + 1] if "--downloads" in args else archive_default_downloads()
    links = []
    if "--cuaclip" in args:
        links = [read_cua_clip()]
    elif "--file" in args:
        with open(args[args.index("--file") + 1], encoding="utf-8") as f:
            links = [l for l in f if l.strip()]
    else:
        links = [a for a in args if a.startswith("http")]
    if not any(l.strip() for l in links):
        print("没有可用的票据链接（剪贴板为空？请先在小程序点「复制链接」）")
        return
    for l in links:
        try:
            print(fetch_one(l.strip(), out_dir, patient, download_dir))
        except Exception as e:
            print(f"ERR   {l[:80]}  -> {type(e).__name__}: {e}")
    lp = os.path.join(out_dir, "invoices.json")
    if os.path.exists(lp):
        with open(lp, encoding="utf-8") as f:
            print(f"LEDGER 共 {len(json.load(f))} 张")


def archive_default_downloads():
    import archive
    return archive.DEFAULT_DOWNLOAD_DIR


if __name__ == "__main__":
    main()
