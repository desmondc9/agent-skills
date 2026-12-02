# -*- coding: utf-8 -*-
"""归档电子发票：按票据号在下载目录找到 PDF → 解析票面 → 复制到 发票/ → 登记到 invoices.json。

用法：
    python archive.py --out <输出目录> --patient <患者姓名> <票据号> [<票据号> ...] [--force]
    python archive.py --out <输出目录> --patient <姓名> --all      # 扫描下载目录里所有 31060126_*.pdf

票据代码 31060126 为中山医院门诊电子票据的固定前缀；票面项目与金额由 PDF 首页文本解析。
"""
import glob
import json
import os
import re
import shutil
import sys

from pypdf import PdfReader

INVOICE_PREFIX = "31060126"
CATS = "西药费|中成药费|中草药费|化验费|检查费|治疗费|诊察费|卫生材料费|手术费|床位费|护理费|放射费|输血费|其他"


def default_download_dir():
    """探测当前用户的「下载」文件夹（Windows 可能被重定向到其他盘）。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as k:
            p = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            return os.path.expandvars(p)
    except Exception:
        return os.path.join(os.path.expanduser("~"), "Downloads")


DEFAULT_DOWNLOAD_DIR = default_download_dir()


def parse(path, patient):
    """解析 PDF 首页，返回票面信息字典。"""
    r = PdfReader(path)
    text = "\n".join((p.extract_text() or "") for p in r.pages[:1])
    info = {}
    m = re.search(INVOICE_PREFIX + r"\s+(\d{10})", text)
    info["票据号"] = m.group(1) if m else ""
    info["交款人"] = patient if patient and patient in text else ""
    cats = re.findall(rf"({CATS})\s+([\d,]+\.\d{{2}})", text)
    info["项目"] = [f"{c} {a}" for c, a in cats]
    info["票面金额"] = round(sum(float(a.replace(",", "")) for _, a in cats), 2) if cats else None
    m = re.search(r"\n[^\n]*元[^\n]*\n(\d{4}-\d{2}-\d{2})\n", text)
    info["开票日期"] = m.group(1) if m else ""
    m = re.search(r"业务流水号：\n(?:.*\n){3,5}?(\d{6,})\n", text)
    info["业务流水号"] = m.group(1) if m else ""
    return info


def ledger_path(out_dir):
    return os.path.join(out_dir, "invoices.json")


def load_ledger(out_dir):
    p = ledger_path(out_dir)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_ledger(out_dir, d):
    with open(ledger_path(out_dir), "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)


def archive(number, ledger, out_dir, patient, download_dir=DEFAULT_DOWNLOAD_DIR, force=False):
    invoice_dir = os.path.join(out_dir, "发票")
    if not force and number in ledger and os.path.exists(os.path.join(invoice_dir, ledger[number]["文件名"])):
        return f"SKIP  {number} 已归档：{ledger[number]['文件名']}"
    cands = glob.glob(os.path.join(download_dir, f"{INVOICE_PREFIX}_{number}*.pdf"))
    if not cands:
        return f"MISS  {number} 下载目录里没有对应 PDF"
    plain = [p for p in cands if not re.search(r"\(\d+\)\.pdf$", p)]
    src = plain[0] if plain else max(cands, key=os.path.getmtime)
    info = parse(src, patient)
    if info["票据号"] != number:
        return f"ERR   {number} 票面票据号不符：{info['票据号']}（{os.path.basename(src)}）"
    if not info["票面金额"]:
        return f"ERR   {number} 无法解析票面金额"
    if patient and not info["交款人"]:
        return f"ERR   {number} 票面交款人不是「{patient}」，已拒绝归档"
    os.makedirs(invoice_dir, exist_ok=True)
    name = f"{info['开票日期']}_{number}_{info['票面金额']:.2f}元.pdf"
    dst = os.path.join(invoice_dir, name)
    shutil.copy2(src, dst)
    info["文件名"] = name
    info["来源文件"] = os.path.basename(src)
    info["大小"] = os.path.getsize(dst)
    ledger[number] = info
    return f"OK    {number} → {name}  项目：{'；'.join(info['项目'])}"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if "--out" not in args:
        print(__doc__)
        return
    out_dir = args[args.index("--out") + 1]
    patient = args[args.index("--patient") + 1] if "--patient" in args else ""
    force = "--force" in args
    download_dir = args[args.index("--downloads") + 1] if "--downloads" in args else DEFAULT_DOWNLOAD_DIR
    numbers = [a for a in args if re.fullmatch(r"\d{10}", a)]
    if "--all" in args:
        found = {re.search(r"_(\d{10})", os.path.basename(p)).group(1)
                 for p in glob.glob(os.path.join(download_dir, f"{INVOICE_PREFIX}_*.pdf"))}
        numbers = sorted(found)
    os.makedirs(out_dir, exist_ok=True)
    ledger = load_ledger(out_dir)
    for n in numbers:
        print(archive(n, ledger, out_dir, patient, download_dir, force))
    save_ledger(out_dir, ledger)
    print(f"LEDGER 共 {len(ledger)} 张 → {ledger_path(out_dir)}")


if __name__ == "__main__":
    main()
