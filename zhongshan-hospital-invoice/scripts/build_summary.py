# -*- coding: utf-8 -*-
"""生成缴费记录 + 发票汇总工作簿（.xlsx），3 个 sheet：缴费汇总 / 按月汇总 / 数据说明。

用法：
    python build_summary.py --out <输出目录> --patient <姓名> [--title "..."]

输入：
    <输出目录>/records.json    缴费记录列表，每条：
                               {"时间": "2026-03-10 07:07:22", "金额": 40.00, "状态": "已支付",
                                "票据号": "1165642582"(可省略，自动按 日期+金额 匹配)}
    <输出目录>/invoices.json   archive.py 维护的发票台账（可选，有则同步文件名与票面项目）
    <输出目录>/inventory.json  scan.py 生成的票据清单（可选，用于补齐票据号）

输出：
    <输出目录>/<姓名>_缴费记录汇总_<年份>.xlsx
"""
import json
import os
import re
import sys
from datetime import datetime

try:
    import openpyxl
except ImportError:
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "openpyxl>=3.1.0"])
    import openpyxl

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

MONEY_FMT = '¥#,##0.00'
DT_FMT = 'yyyy-mm-dd hh:mm:ss'


def xl_color(css_hex):
    return "FF" + css_hex.removeprefix("#").upper()


XL_PRIMARY, XL_DARK, XL_LIGHT = xl_color("#4472C4"), xl_color("#2F5597"), xl_color("#D9E2F3")
XL_BORDER, XL_WHITE = xl_color("#BFBFBF"), xl_color("#FFFFFF")
XL_WARN_FG, XL_WARN_BG = xl_color("#9C0006"), xl_color("#FFC7CE")

thin = Side(style="thin", color=XL_BORDER)
box = Border(left=thin, right=thin, top=thin, bottom=thin)
head_font = Font(name="微软雅黑", size=10, bold=True, color=XL_WHITE)
body_font = Font(name="微软雅黑", size=10)
title_font = Font(name="微软雅黑", size=14, bold=True, color=XL_WHITE)
head_fill = PatternFill("solid", fgColor=XL_PRIMARY)
dark_fill = PatternFill("solid", fgColor=XL_DARK)
light_fill = PatternFill("solid", fgColor=XL_LIGHT)
center = Alignment(horizontal="center", vertical="center")
left_wrap = Alignment(horizontal="left", vertical="center", wrap_text=True)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def sync_records(records, ledger, inventory):
    """用台账 / 清单补齐每条记录的票据号、发票文件名、备注。

    匹配优先级：
      1) 记录自带票据号 → 直接查台账
      2) 「金额 + 日期」在台账中唯一 → 匹配
      3) 「金额 + 日期 + 时间(HH:MM)」与票据清单一致 → 匹配（同日同金额多张票的关键消歧手段）
      4) 「金额 + 日期」在清单中唯一且未占用 → 匹配
      5) 仍有多张候选 → 不猜，留空并在备注提示需人工确认
    """
    by_key = {}
    for no, info in ledger.items():
        by_key.setdefault((round(float(info["票面金额"]), 2), info["开票日期"]), []).append((no, info))
    inv_by_key, inv_by_time = {}, {}
    for no, v in (inventory or {}).items():
        if v.get("金额") is None or not v.get("日期"):
            continue
        k = (round(float(v["金额"]), 2), v["日期"])
        inv_by_key.setdefault(k, []).append(no)
        if v.get("时间"):
            inv_by_time.setdefault(k + (v["时间"],), []).append(no)
    for k in inv_by_key:
        inv_by_key[k].sort()
    used = set()   # 已被前面的记录占用的票号；同日同金额多张时按时间精确分配
    for r in records:
        dt = datetime.strptime(r["时间"], "%Y-%m-%d %H:%M:%S")
        key = (round(float(r["金额"]), 2), dt.strftime("%Y-%m-%d"))
        info = ledger.get(r.get("票据号", ""))
        if info is not None:
            used.add(r["票据号"])
        if info is None and not r.get("票据号"):
            cands = [(n, i) for n, i in by_key.get(key, []) if n not in used]
            if len(cands) == 1:
                r["票据号"], info = cands[0]
                used.add(r["票据号"])
        if info is None and not r.get("票据号") and r["状态"] == "已支付":
            by_time = [n for n in inv_by_time.get(key + (dt.strftime("%H:%M"),), []) if n not in used]
            free = [n for n in inv_by_key.get(key, []) if n not in used]
            if len(by_time) == 1:
                r["票据号"] = by_time[0]
            elif len(free) == 1:
                r["票据号"] = free[0]
            elif len(free) > 1:
                r["备注"] = f"同日同金额有 {len(free)} 张候选票据（{'、'.join(free)}），请按缴费时间人工确认"
                continue
            if r.get("票据号"):
                used.add(r["票据号"])
                info = ledger.get(r["票据号"])
        if info is not None:
            r["发票文件名"] = info["文件名"]
            items = "、".join(info["项目"])
            r["备注"] = ("发票已归档；票面项目：" + items) if items else "发票已归档"
        elif r["状态"] == "已退费":
            r["备注"] = "该笔已退费，未计入实际支出净额；无对应发票"
        elif "备注" not in r:
            r["备注"] = "发票待下载/归档"


def build(out_dir, patient, title):
    records = load_json(os.path.join(out_dir, "records.json"), [])
    ledger = load_json(os.path.join(out_dir, "invoices.json"), {})
    inventory = load_json(os.path.join(out_dir, "inventory.json"), {}).get("tickets", {})
    if not records:
        print("!! 没有 records.json，无法生成汇总表"); return
    records.sort(key=lambda r: r["时间"])
    sync_records(records, ledger, inventory)

    year = records[0]["时间"][:4]
    title = title or f"{patient} {year} 年缴费记录汇总"
    out_path = os.path.join(out_dir, f"{patient}_缴费记录汇总_{year}.xlsx")

    wb = Workbook()
    wb.properties.title = title
    ws = wb.active
    ws.title = "缴费汇总"
    headers = ["序号", "缴费时间", "月份", "患者", "金额（元）", "支付状态", "票据号", "发票文件名", "备注"]
    for c, name in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=c, value=name)
        cell.font, cell.fill, cell.alignment, cell.border = head_font, head_fill, center, box
    DATA_START = 2
    for i, r in enumerate(records):
        row = DATA_START + i
        dt = datetime.strptime(r["时间"], "%Y-%m-%d %H:%M:%S")
        vals = [i + 1, dt, dt.strftime("%Y-%m"), patient, float(r["金额"]), r["状态"],
                r.get("票据号", ""), r.get("发票文件名", ""), r.get("备注", "")]
        for c, v in enumerate(vals, start=1):
            cell = ws.cell(row=row, column=c, value=v)
            cell.font, cell.border = body_font, box
            cell.alignment = center if c not in (8, 9) else left_wrap
        ws.cell(row=row, column=2).number_format = DT_FMT
        ws.cell(row=row, column=5).number_format = MONEY_FMT
        if r["状态"] == "已退费":
            for c in range(1, 10):
                ws.cell(row=row, column=c).fill = PatternFill("solid", fgColor=XL_WARN_BG)
                ws.cell(row=row, column=c).font = Font(name="微软雅黑", size=10, color=XL_WARN_FG)
    DATA_END = DATA_START + len(records) - 1
    TOTAL_ROW = DATA_END + 1
    ws.cell(row=TOTAL_ROW, column=1, value="合计").font = Font(name="微软雅黑", size=10, bold=True)
    ws.cell(row=TOTAL_ROW, column=5, value=f"=SUM(E{DATA_START}:E{DATA_END})").number_format = MONEY_FMT
    ws.cell(row=TOTAL_ROW, column=9, value="含已退费记录；净额见「按月汇总」")
    for c in range(1, 10):
        cell = ws.cell(row=TOTAL_ROW, column=c)
        cell.fill, cell.border, cell.alignment = dark_fill, box, center
        if c != 5:
            cell.font = Font(name="微软雅黑", size=10, bold=True, color=XL_WHITE)
    widths = [6, 20, 9, 8, 13, 10, 13, 34, 46]
    for c, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:I{DATA_END}"

    # ---- Sheet 2：按月汇总 + KPI ----
    ws2 = wb.create_sheet("按月汇总")
    ws2.merge_cells("A1:C1")
    ws2["A1"] = f"{patient} {year} 年缴费按月汇总"
    ws2["A1"].font, ws2["A1"].fill, ws2["A1"].alignment = title_font, dark_fill, center
    ws2.row_dimensions[1].height = 28
    for c, name in enumerate(["月份", "笔数", "金额（元）"], start=1):
        cell = ws2.cell(row=2, column=c, value=name)
        cell.font, cell.fill, cell.alignment, cell.border = head_font, head_fill, center, box
    M_START = 3
    for m in range(1, 13):
        row = M_START + m - 1
        ws2.cell(row=row, column=1, value=f"{year}-{m:02d}")
        ws2.cell(row=row, column=2, value=f"=COUNTIF(缴费汇总!$C${DATA_START}:$C${DATA_END},A{row})")
        ws2.cell(row=row, column=3, value=f"=SUMIF(缴费汇总!$C${DATA_START}:$C${DATA_END},A{row},缴费汇总!$E${DATA_START}:$E${DATA_END})")
        for c in range(1, 4):
            cell = ws2.cell(row=row, column=c)
            cell.font, cell.border, cell.alignment = body_font, box, center
        ws2.cell(row=row, column=3).number_format = MONEY_FMT
    M_END = M_START + 11
    M_TOTAL = M_END + 1
    ws2.cell(row=M_TOTAL, column=1, value="合计")
    ws2.cell(row=M_TOTAL, column=2, value=f"=SUM(B{M_START}:B{M_END})")
    ws2.cell(row=M_TOTAL, column=3, value=f"=SUM(C{M_START}:C{M_END})").number_format = MONEY_FMT
    for c in range(1, 4):
        cell = ws2.cell(row=M_TOTAL, column=c)
        cell.fill, cell.border, cell.alignment = light_fill, box, center
        cell.font = Font(name="微软雅黑", size=10, bold=True)
    KPI = M_TOTAL + 2
    kpis = [
        ("已支付金额合计", f"=SUMIF(缴费汇总!$F${DATA_START}:$F${DATA_END},\"已支付\",缴费汇总!$E${DATA_START}:$E${DATA_END})", MONEY_FMT),
        ("已退费金额合计", f"=SUMIF(缴费汇总!$F${DATA_START}:$F${DATA_END},\"已退费\",缴费汇总!$E${DATA_START}:$E${DATA_END})", MONEY_FMT),
        ("实际支出净额", f"=B{KPI}-B{KPI+1}", MONEY_FMT),
        ("缴费记录笔数", f"=COUNTA(缴费汇总!$B${DATA_START}:$B${DATA_END})", None),
        ("已下载发票数", f"=COUNTA(缴费汇总!$H${DATA_START}:$H${DATA_END})", None),
    ]
    for i, (k, f, fmt) in enumerate(kpis):
        r = KPI + i
        a = ws2.cell(row=r, column=1, value=k)
        b = ws2.cell(row=r, column=2, value=f)
        a.font, a.border, a.alignment = Font(name="微软雅黑", size=10, bold=True), box, center
        b.font, b.border, b.alignment = body_font, box, center
        if fmt:
            b.number_format = fmt
    ws2.conditional_formatting.add(f"A{KPI}:A{KPI+1}",
                                   CellIsRule(operator="equal", formula=['"已退费金额合计"'],
                                              fill=PatternFill("solid", fgColor=XL_WARN_BG),
                                              font=Font(color=XL_WARN_FG)))
    chart = BarChart()
    chart.type, chart.style, chart.title = "col", 10, "月度缴费金额"
    chart.y_axis.title, chart.x_axis.title = "金额（元）", "月份"
    chart.add_data(Reference(ws2, min_col=3, min_row=2, max_row=M_END), titles_from_data=True)
    chart.set_categories(Reference(ws2, min_col=1, min_row=M_START, max_row=M_END))
    chart.height, chart.width = 8, 18
    chart.legend = None
    ws2.add_chart(chart, "E2")
    for col, w in (("A", 18), ("B", 12), ("C", 16)):
        ws2.column_dimensions[col].width = w
    ws2.sheet_view.showGridLines = False

    # ---- Sheet 3：数据说明 ----
    ws3 = wb.create_sheet("数据说明")
    ws3.merge_cells("A1:B1")
    ws3["A1"] = "数据说明与整理进度"
    ws3["A1"].font, ws3["A1"].fill, ws3["A1"].alignment = title_font, dark_fill, center
    ws3.row_dimensions[1].height = 32
    for c, name in enumerate(["项目", "说明"], start=1):
        cell = ws3.cell(row=2, column=c, value=name)
        cell.font, cell.fill, cell.alignment, cell.border = head_font, head_fill, center, box
    refunded = [r for r in records if r["状态"] == "已退费"]
    notes = [
        ("数据来源", "本机微信小程序「复旦大学附属中山医院」→ 便民服务 → 缴费记录；筛选条件「近一年」，就诊人「%s」。" % patient),
        ("统计区间", "%s ~ %s。" % (records[0]["时间"][:10], records[-1]["时间"][:10])),
        ("金额口径", "「合计」为全部记录金额简单相加，含已退费；「实际支出净额」= 已支付金额合计 − 已退费金额合计，见「按月汇总」。"),
        ("退费记录", "；".join(f"{r['时间']} {r['金额']:.2f} 元" for r in refunded) if refunded else "无。"),
        ("票据号", f"从小程序「电子票据」页读取；已归档 {len(ledger)} 张发票，票据号、票面金额与票面项目以电子发票 PDF 首页文本解析为准（台账 invoices.json）。"),
        ("发票下载进度", f"已下载并归档 {len(ledger)} 张电子发票 PDF。明细表「发票文件名」留空即表示尚未下载/归档或该笔已退费。发票命名格式：开票日期_票据号_票面金额元.pdf。"),
        ("发票存放位置", os.path.join(out_dir, "发票") + os.sep),
        ("AI 辅助生成说明", "本汇总表由 AI 助手依据本机微信小程序展示的缴费记录与电子发票 PDF 自动整理生成（数据读取、票据号匹配、金额核对、表格排版与公式）；原始凭据请以「发票」目录中的 PDF 为准。"),
        ("数据边界", "所有文件仅保存在本机工作区，未上传、未外发；全程只读查询，未执行任何支付、退款或挂号操作。"),
        ("生成时间", datetime.now().strftime("%Y-%m-%d %H:%M")),
    ]
    for i, (k, v) in enumerate(notes, start=3):
        a, b = ws3.cell(row=i, column=1, value=k), ws3.cell(row=i, column=2, value=v)
        for cell in (a, b):
            cell.font, cell.border, cell.alignment = body_font, box, left_wrap
        a.fill = light_fill
        ws3.row_dimensions[i].height = 34
    ws3.column_dimensions["A"].width = 20
    ws3.column_dimensions["B"].width = 96
    ws3.sheet_view.showGridLines = False

    wb.save(out_path)
    print(f"SAVED: {out_path}")
    print(f"明细 {len(records)} 行；已同步发票 {sum(1 for r in records if r.get('发票文件名'))} 张")


def recalc_with_excel(path):
    """若本机装有 Excel，则用 COM 重算公式并写入缓存值（可选，失败不影响交付）。"""
    try:
        import win32com.client
        excel = win32com.client.DispatchEx("Excel.Application")
        excel.Visible, excel.DisplayAlerts = False, False
        wb = excel.Workbooks.Open(path)
        excel.CalculateFullRebuild()
        wb.Save()
        wb.Close(True)
        excel.Quit()
        print("Excel 重算完成（公式已写入缓存值）")
    except Exception as e:
        print(f"跳过 Excel 重算（{type(e).__name__}）；用 Excel 打开工作簿时会自动计算公式")


def records_year(out_dir):
    records = load_json(os.path.join(out_dir, "records.json"), [])
    return records[0]["时间"][:4] if records else "0000"


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if "--out" not in args or "--patient" not in args:
        print(__doc__); sys.exit(0)
    out_dir = args[args.index("--out") + 1]
    patient = args[args.index("--patient") + 1]
    title = args[args.index("--title") + 1] if "--title" in args else ""
    build(out_dir, patient, title)
    if "--no-recalc" not in args:
        recalc_with_excel(os.path.join(out_dir, f"{patient}_缴费记录汇总_{records_year(out_dir)}.xlsx"))
