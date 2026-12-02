---
name: zhongshan-hospital-invoice
description: 从本机微信小程序「复旦大学附属中山医院」批量下载患者电子发票 PDF 并整理成缴费汇总表。适用于用户要求把某患者在中山医院的缴费记录/电子发票/电子票据下载到本地、按时间汇总成表格、或补齐历史发票时。涵盖小程序 GUI 自动化（独立桌面 + OCR）、票据平台直链下载（绕开 Chrome 拦截）、PDF 票面解析、票据号与缴费记录匹配、Excel 汇总表生成。
---

# 中山医院电子发票批量下载与汇总

## Overview

把患者在「复旦大学附属中山医院」微信小程序里的电子发票批量下载到本机，解析票面，与缴费记录逐笔匹配，生成带公式的 Excel 汇总表。整套流程已在 2026-12 实测跑通（36 笔缴费 / 35 张发票 / 零失败）。

核心思路：小程序只能逐张「复制链接」，但拿到链接后可直接调用票据平台 `download` 接口下载 PDF，无需经过 Chrome 的「不安全下载」放行；GUI 操作用 OCR 文字坐标驱动，不依赖视觉模型。

## 安全边界（必须遵守）

- 只读操作。**绝不点击**支付、退费、挂号、预约、「下载电子票据PDF」、「邮箱发送」、卡包相关按钮。
- 不输入任何密码、支付密码、验证码。
- 所有文件只保存在本机工作区，不上传、不外发。
- 不删除用户下载目录（脚本自动探测当前用户的「下载」文件夹，可用 `--downloads` 指定）里的任何文件；重复 PDF 只跳过，不清理。
- 向票据平台只发起页面自身会发出的请求（GET 页面、页面内嵌的 `loadPjxx`、`download`），不构造含个人信息的额外探测请求。

## Workflow Decision Tree

1. **用户只给了几个票据链接 / 小程序已复制好链接** → 直接 `scripts/fetch.py --cuaclip` 下载，跳到第 5 步。
2. **用户要某时间段全部发票** → 完整流程：第 1 步到第 6 步。
3. **已有 `records.json` + 发票目录，只要汇总表** → 只跑第 5 步 `build_summary.py`。
4. **内置电脑操作（`create_task`）的视觉模型报错** → 用本 skill 的 `cua_agent.py` 自建通道（第 2 步「方式 B」），不要反复重试内置工具。

## 第 1 步：确认环境与参数

向用户确认或在任务上下文中取得：**患者姓名**、**起始日期**（默认本年 1 月 1 日）、**输出目录**（默认工作区下 `<医院>_<患者>_缴费汇总/`）。

依赖检查（一次性）：

```bash
python -c "import pywin32, PIL, rapidocr_onnxruntime, pypdf, openpyxl" 2>/dev/null || \
python -m pip install pywin32 pillow rapidocr-onnxruntime pypdf "openpyxl>=3.1.0"
```

确认微信已登录、独立桌面（child_session）可用。设置共享目录（默认 `C:\Temp`，所有脚本通过环境变量 `ZS_CUA_DIR` 读取）。

## 第 2 步：在独立桌面里建立 GUI 控制通道

**方式 A（首选）**：内置电脑操作工具正常时，直接用它打开微信 → 搜索「复旦大学附属中山医院」→ 进入小程序 → 首页下拉到「便民服务」→「电子票据」→ 右上「切换」选就诊人 → 时间筛选选「近一年」。然后**仍要启动 `cua_agent.py`**（第 3 步的扫描/下载脚本依赖它读独立桌面剪贴板与截图）。

**方式 B（内置视觉模型不可用时）**：全程用自建通道。

1. 用电脑操作工具的 `open_app` 打开 `scripts/start_agent.vbs`（可传两个参数：Python 解释器路径、scripts 目录）。这会在独立桌面内常驻一个隐藏的 Python 助手。`.bat` / `cmd.exe /c` 在独立桌面里不稳定，不要用。
2. 验证助手存活：
   ```bash
   python scripts/cua.py windows      # 列出独立桌面窗口
   ```
   能看到窗口列表即成功；超时则检查 `C:\Temp\cua_alive.txt` 日志。
3. 打开微信（`open_app "C:\Program Files\Tencent\Weixin\Weixin.exe"`），再用 OCR 坐标操作：
   ```bash
   python scripts/cua.py shot                       # 整屏 OCR，找搜索框坐标
   python scripts/cua.py click <x> <y>              # 点搜索框
   python scripts/cua.py type "复旦大学附属中山医院"
   python scripts/cua.py shot                       # 找「最近使用过的小程序」里的条目并点击
   ```
4. 进入小程序后，后续一律用 `python scripts/cua.py mp` 只看小程序窗口区域的 OCR。
5. 首页向下滚动找「电子票据」入口：`python scripts/cua.py scroll <cx> <cy> -5`，再 `mp` 确认，点击进入。
6. 在电子票据页：点「切换」选就诊人；点右上「近三十天→」切到「近一年」。

遇到订阅消息弹窗等遮挡，点「拒绝」或关闭即可，不要点「允许」以外的任何业务按钮。

界面细节与坑见 `references/miniprogram-ui.md`。

## 第 3 步：扫描完整票据清单

```bash
python scripts/scan.py --out "<输出目录>" --since 2026-01-01
```

从顶部滚到底、逐屏点「展开全部」，输出 `<输出目录>/inventory.json`，每条含票据号、金额、日期、支付时间、「查看详情」坐标。只读，不点详情。

检查输出：总数是否合理、是否有早于起始日期的「越界」票（「近一年」会带出上一年 12 月的票，`--since` 会在打印时标记，后续步骤自动过滤）。

## 第 4 步：逐张复制链接并下载

```bash
python scripts/harvest.py --out "<输出目录>" --patient "<姓名>" --since 2026-01-01 --limit 10
```

每张票自动执行：滚动定位 → 点「查看详情」→ 点「复制链接」→ 读独立桌面剪贴板 → `fetch.py` 下载 → `archive.py` 解析归档 → 返回列表。建议 `--limit 10` 分批跑并观察输出，确认无异常后去掉 `--limit` 跑完。

进度与状态：

```bash
python scripts/harvest.py --out "<输出目录>" --patient "<姓名>" --status
```

常见情况：
- 「未进入详情页」→ 该票已退费、「查看详情」灰色，正常，记入 `failed` 并在汇总表备注。
- 「download 重试 N 次仍失败」→ 先跳过；全部跑完后用 `--status` 查看失败列表，对失败票号重跑 `harvest.py`（已成功的会自动跳过）。
- 「复制链接失败」→ 多为点击时页面未加载完，重跑即可。

**不要**为了省事去点详情页里的「下载电子票据PDF」——那会触发 Chrome 的不安全下载拦截，需要逐次人工放行。

## 第 5 步：整理缴费记录并生成汇总表

缴费记录来自小程序「缴费记录」页（时间 / 金额 / 支付状态），整理成 `<输出目录>/records.json`：

```json
[{"时间": "2026-03-10 07:07:22", "金额": 40.00, "状态": "已支付"}]
```

票据号**不需要**手工填——`build_summary.py` 会按「金额+日期+时间」自动匹配台账与清单。生成：

```bash
python scripts/build_summary.py --out "<输出目录>" --patient "<姓名>"
```

输出 `<输出目录>/<姓名>_缴费记录汇总_<年份>.xlsx`，3 个 sheet：缴费汇总（明细 + 合计行 + 筛选）、按月汇总（12 个月公式 + 柱状图 + KPI）、数据说明（含 AI 辅助生成声明）。本机装有 Excel 时会自动用 COM 重算公式写入缓存值。

若明细表备注出现「同日同金额有 N 张候选票据，请按缴费时间人工确认」，说明该日有多张同金额票且清单缺少支付时间：回到小程序「电子票据」页核对支付时间，在 `records.json` 对应记录补上 `"票据号"` 字段后重新生成。

## 第 6 步：交付前核对

- 发票目录 PDF 数量 = 台账 `invoices.json` 条数 = 汇总表「已下载发票数」。
- 台账票面金额合计 应等于 已支付金额合计（已退费记录无发票，不计入）。
- 用 `openpyxl` 读 `data_only=True` 确认合计、净额、发票数等公式单元格有缓存值。
- 向用户说明：输出目录位置、发票命名规则、已退费记录、下载目录中可能存在的重复 PDF（未删除）、独立桌面与微信当前状态。

## 手动补救：只下载个别链接

小程序里点「复制链接」后：

```bash
python scripts/fetch.py --out "<输出目录>" --patient "<姓名>" --cuaclip
```

或显式传链接：

```bash
python scripts/fetch.py --out "<输出目录>" --patient "<姓名>" "http://zsyydzpj.zs-hospital.sh.cn:17500/fspj/qr?code=Zs80UF&info=..."
```

已归档的票会显示 `SKIP`，可放心重复执行。

## Resources

### scripts/

| 脚本 | 用途 | 运行位置 |
|---|---|---|
| `cua_agent.py` | 独立桌面常驻助手：截图/点击/按键/滚轮/剪贴板，经 `cua_cmd.json` 接收命令 | 独立桌面内（由 `start_agent.vbs` 启动） |
| `start_agent.vbs` | 在独立桌面内隐藏启动 `cua_agent.py`；用 `open_app` 打开 | 独立桌面 |
| `cua.py` | 主会话控制台：发命令、OCR、定位小程序窗口；也是其他脚本的基础模块 | 主会话 |
| `scan.py` | 扫描电子票据列表 → `inventory.json` | 主会话 |
| `harvest.py` | 逐张复制链接 + 下载 + 归档，状态存 `harvest_state.json` | 主会话 |
| `fetch.py` | 票据链接 → 直链下载 PDF → 调 `archive.py`；带重试与 `loadPjxx` 预热 | 主会话 |
| `archive.py` | 按票据号找 PDF → 解析票面 → 复制到 `发票/` → 登记台账；支持 `--all` 扫描下载目录 | 主会话 |
| `build_summary.py` | `records.json` + 台账 + 清单 → Excel 汇总表 | 主会话 |

所有脚本路径均参数化（`--out`、`--patient`、`--since`、`--downloads`），不含任何患者数据。

### references/

- `platform-api.md`：票据平台接口、`djh` 提取、偶发 500/密文解密失败的重试策略、PDF 票面解析正则。调试下载问题时阅读。
- `miniprogram-ui.md`：电子票据列表折叠结构、详情页返回方式、OCR 识别经验、独立桌面剪贴板与进程启动的坑。GUI 自动化卡住时阅读。
