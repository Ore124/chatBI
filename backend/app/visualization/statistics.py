"""Test item statistics. Input paths come from Store only."""

import uuid

from ..core.config import LIMITS


def _xlsx_records(path, sheet_name="", columns=None):
    """Excel 只读流式解析；仅加载绘图相关列，仍逐行读以避免大量模型输出。"""
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    try:
        if sheet_name and sheet_name not in wb.sheetnames:
            raise ValueError("工作表不存在，可用工作表: " + ", ".join(wb.sheetnames[:20]))
        ws = wb[sheet_name] if sheet_name else wb[wb.sheetnames[0]]
        iterator = ws.iter_rows(values_only=True)
        header = next(iterator, None)
        if not header:
            raise ValueError("Excel 工作表为空")
        names = [str(c).strip() if c is not None else "" for c in header]
        if len(names) != len(set(names)):
            raise ValueError("Excel 列名重复，不能安全选择测试项")
        keep = columns or names
        missing = [x for x in keep if x not in names]
        if missing:
            raise ValueError("找不到字段: " + ", ".join(missing))
        indexes = [(x, names.index(x)) for x in keep]
        for row in iterator:
            yield {name: row[i] if i < len(row) else None for name, i in indexes}
    finally:
        wb.close()


def list_items(path, keyword=""):
    from collections import Counter

    counts = Counter()
    for r in _xlsx_records(path, columns=["Name"]):
        name = str(r.get("Name") or "").strip()
        if name and keyword.casefold() in name.casefold():
            counts[name] += 1
    return [{"Name": k, "次数": v} for k, v in counts.most_common(100)]


def statistics(
    path,
    items,
    mode,
    mock,
    duplicate_policy="error",
    group_column="StationKey",
    filter_column="",
    filter_value="",
    bins=30,
    show_limits=True,
):
    sheet_name = ""
    test_items = items
    chart_type = mode
    title = ""
    try:
        import math
        from collections import Counter, defaultdict

        import matplotlib

        matplotlib.use("Agg")
        from datetime import datetime

        import matplotlib.pyplot as plt

        mode = str(chart_type).strip().lower()
        if mode not in ("trend", "subplots", "scatter", "histogram", "boxplot", "spc"):
            raise ValueError("chart_type 仅支持 trend/subplots/scatter/histogram/boxplot/spc")
        items = list(dict.fromkeys(str(x).strip() for x in (test_items or []) if str(x).strip()))
        if not 1 <= len(items) <= 8:
            raise ValueError("test_items 需要1至8个有效测试项名称")
        if mode == "scatter" and len(items) != 2:
            raise ValueError("scatter 要求恰好选择两个测试项")
        if mode == "spc" and len(items) != 1:
            raise ValueError("SPC 控制图一次仅分析一个测试项")
        if str(group_column) not in ("StationKey", "VariantKey"):
            raise ValueError("group_column 必须为 StationKey 或 VariantKey")
        if str(filter_column) not in ("", "LineKey", "StationKey", "VariantKey", "Result", "SourceTable"):
            raise ValueError("不支持的筛选字段")
        if duplicate_policy not in ("error", "latest"):
            raise ValueError("duplicate_policy 仅支持 error 或 latest")
        desired = [
            "Name",
            "Value",
            "SerialKey",
            "RunKey",
            "LocalTime",
            "MeasuredAt",
            "SpecLow",
            "SpecHigh",
            "Result",
            "StationKey",
            "VariantKey",
            "LineKey",
            "SourceTable",
        ]
        # 读取表头以兼容部分列缺失的普通 Excel
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            if sheet_name and sheet_name not in wb.sheetnames:
                raise ValueError("工作表不存在")
            ws = wb[sheet_name] if sheet_name else wb[wb.sheetnames[0]]
            head = next(ws.iter_rows(max_row=1, values_only=True), None)
            columns = [str(h).strip() for h in (head or []) if h is not None]
        finally:
            wb.close()
        if "Name" not in columns or "Value" not in columns:
            raise ValueError("绘图需要 Name 和 Value 字段；请确认 Excel 是 MES 测试项长表")
        time_col = (
            "LocalTime" if "LocalTime" in columns else ("MeasuredAt" if "MeasuredAt" in columns else "")
        )
        if mode in ("trend", "subplots", "spc") and not time_col:
            raise ValueError("时间趋势绘图需要 LocalTime 或 MeasuredAt")
        if mode == "scatter" and "SerialKey" not in columns:
            raise ValueError("相关性散点图需要 SerialKey 进行产品关联")
        if mode == "boxplot" and group_column not in columns:
            raise ValueError("箱线图缺少分组字段 " + group_column)
        if filter_column and filter_column not in columns:
            raise ValueError("Excel 缺少筛选字段 " + filter_column)
        needed = [c for c in desired if c in columns]
        series = {x: [] for x in items}
        scanned = 0
        invalid = Counter()
        for row in _xlsx_records(path, sheet_name, needed):
            scanned += 1
            name = str(row.get("Name") or "").strip()
            if name not in series:
                continue
            if filter_column and str(row.get(filter_column) or "").strip() != str(filter_value).strip():
                continue
            try:
                val = float(row.get("Value"))
                if not math.isfinite(val):
                    raise ValueError("nonfinite")
            except (TypeError, ValueError):
                invalid[name] += 1
                continue
            raw_time = row.get(time_col) if time_col else None
            if isinstance(raw_time, str):
                try:
                    raw_time = datetime.fromisoformat(raw_time)
                except ValueError:
                    raw_time = None
            if mode in ("trend", "subplots", "spc") and not isinstance(raw_time, datetime):
                invalid[name] += 1
                continue

            def number(z):
                try:
                    a = float(z)
                    return a if math.isfinite(a) else None
                except (TypeError, ValueError):
                    return None

            series[name].append(
                {
                    "value": val,
                    "time": raw_time,
                    "identifier": str(row.get("SerialKey") or "").strip(),
                    "header": str(row.get("RunKey") or "").strip(),
                    "lo": number(row.get("SpecLow")),
                    "up": number(row.get("SpecHigh")),
                    "group": str(row.get(group_column) or "").strip(),
                }
            )
        sizes = {k: len(v) for k, v in series.items()}
        if not any(sizes.values()):
            return {
                "status": "empty",
                "message": "指定测试项没有可绘制的有效数值",
                "excluded": dict(invalid),
            }
        if mode == "scatter" and any(not sizes[k] for k in items):
            return {"status": "empty", "message": "相关性散点图的两个测试项均需要有效数值", "counts": sizes}
        if mode == "spc" and sizes[items[0]] < 3:
            return {"status": "error", "message": "SPC I-MR 控制图至少需要3个有效且按时间排序的观测值"}
        max_points = max(1, min(int(LIMITS["plot_points"]), 150000))
        # 时序图按各序列实际绘制点总数计算；散点图按 SerialKey 配对后的点数计算。
        # 坚持不静默抽样；即使有多条序列也不突破配置上限。
        if mode in ("trend", "subplots", "spc") and sum(sizes.values()) > max_points:
            return {
                "status": "over_limit",
                "message": f"绘图超过{max_points}个有效点，请按产线、工站或时间范围拆分 Excel",
                "counts": sizes,
                "max_plot_points": max_points,
            }
        # 分布与箱线图也遵守统一的有效输入点上限，避免超大图表占用过多内存。
        if mode in ("histogram", "boxplot") and sum(sizes.values()) > max_points:
            return {
                "status": "over_limit",
                "message": f"绘图输入超过{max_points}个有效点，请缩小范围后重试",
                "counts": sizes,
                "max_plot_points": max_points,
            }
        plt.rcParams["axes.unicode_minus"] = False
        fig = None
        extras = {}
        if mode == "scatter":
            aligned = []
            maps = []
            for name in items:
                index = defaultdict(list)
                for row in series[name]:
                    if row["identifier"] and row["header"]:
                        # RunKey 优先，仅两项共享同一 RunKey 时直接严格配对
                        index[(row["identifier"], row["header"])].append(row)
                maps.append(index)
            # RunKey 在不同站/流程可能不同，未一致时退回 SerialKey 仅在一对一时匹配
            common = set(maps[0]) & set(maps[1])
            if common:
                keys = common
                indexes = maps
                match_rule = "SerialKey+RunKey"
            else:
                indexes = []
                for name in items:
                    index = defaultdict(list)
                    for row in series[name]:
                        if row["identifier"]:
                            index[row["identifier"]].append(row)
                    indexes.append(index)
                keys = set(indexes[0]) & set(indexes[1])
                match_rule = "SerialKey"
            duplicates = sum(1 for key in keys if len(indexes[0][key]) > 1 or len(indexes[1][key]) > 1)
            if duplicates and duplicate_policy == "error":
                return {
                    "status": "ambiguous",
                    "message": "有重复测试/返工记录，默认不任意配对；请在问题中明确写明“最新一次”",
                    "ambiguous_keys": duplicates,
                    "join_rule": match_rule,
                }
            for key in keys:
                a, b = indexes[0][key], indexes[1][key]
                if duplicate_policy == "latest":
                    a = sorted(a, key=lambda r: r["time"] or datetime.min)[-1:]
                    b = sorted(b, key=lambda r: r["time"] or datetime.min)[-1:]
                aligned.append((a[0]["value"], b[0]["value"]))
            if not aligned:
                return {
                    "status": "empty",
                    "message": "没有匹配的 SerialKey 测试数据",
                    "join_rule": match_rule,
                }
            if len(aligned) > max_points:
                return {
                    "status": "over_limit",
                    "message": f"相关性散点图超过{max_points}个有效配对点，请缩小范围后重试",
                    "paired_count": len(aligned),
                    "max_plot_points": max_points,
                }
            fig, ax = plt.subplots(figsize=(10, 6))
            ax.scatter([x for x, y in aligned], [y for x, y in aligned], s=12, alpha=0.6)
            ax.set_xlabel(items[0])
            ax.set_ylabel(items[1])
            ax.set_title(title or "Parameter Correlation")
            extras.update(
                {
                    "paired_count": len(aligned),
                    "join_rule": match_rule,
                    "duplicate_policy": duplicate_policy,
                }
            )
        elif mode in ("trend", "subplots", "spc"):
            if mode == "subplots":
                fig, axes = plt.subplots(
                    len(items), 1, figsize=(12, 3.7 * len(items)), sharex=True, squeeze=False
                )
                axes = [a[0] for a in axes]
            elif mode == "spc":
                fig, axes = plt.subplots(2, 1, figsize=(12, 8), sharex=True)
            else:
                fig, ax = plt.subplots(figsize=(12, 6))
                axes = [ax]
            for i, name in enumerate(items):
                ax = axes[i] if mode == "subplots" else axes[0]
                rows = sorted(series[name], key=lambda r: r["time"])
                ts = [r["time"] for r in rows]
                values = [r["value"] for r in rows]
                ax.plot(ts, values, marker=".", markersize=2.5, linewidth=0.7, label=name)
                if mode == "spc":
                    # I-MR 控制图：CL 为平均值，MRbar/d2 with d2=1.128; 3-sigma limits = mean ±2.66 MRbar
                    mr = [abs(values[j] - values[j - 1]) for j in range(1, len(values))]
                    mrbar = sum(mr) / len(mr)
                    mean = sum(values) / len(values)
                    ucl = mean + 2.66 * mrbar
                    lcl = mean - 2.66 * mrbar
                    for level, lab in ((ucl, "UCL"), (mean, "CL"), (lcl, "LCL")):
                        ax.axhline(level, linestyle="--", label=lab)
                    axes[1].plot(ts[1:], mr, ".-", label="MR(2)")
                    axes[1].axhline(mrbar, linestyle="--", color="#007c80", label="Mean MR")
                    axes[1].set_ylabel("Moving range")
                    axes[1].set_ylim(bottom=0)
                    axes[1].grid(alpha=0.2)
                    extras.update(
                        {
                            "control_chart": "I-MR (moving range of 2)",
                            "MRbar": round(mrbar, 8),
                            "CL": round(mean, 8),
                            "UCL": round(ucl, 8),
                            "LCL": round(lcl, 8),
                            "out_of_control_points": sum(x > ucl or x < lcl for x in values),
                            "caveat": "探索性 I-MR 图。请核实时间顺序与过程可比性，规格限和控制限分开计算。",
                        }
                    )
                elif show_limits:
                    for field, label in (("lo", "LSL"), ("up", "USL")):
                        arr = [r[field] for r in rows]
                        if any(x is not None for x in arr):
                            ax.plot(ts, arr, linestyle="--", linewidth=0.9, label=f"{name} {label}")
                ax.set_ylabel("Value")
                ax.grid(alpha=0.2)
                if mode == "subplots":
                    ax.set_title(name)
            for ax in axes:
                ax.legend(fontsize=7, loc="best")
            axes[-1].set_xlabel(time_col)
            fig.autofmt_xdate()
            if mode != "subplots":
                axes[0].set_title(title or ("SPC I Chart" if mode == "spc" else "MES Test Value Trend"))
        elif mode == "histogram":
            fig, ax = plt.subplots(figsize=(10, 6))
            for name in items:
                if sizes[name]:
                    ax.hist(
                        [x["value"] for x in series[name]],
                        bins=max(5, min(150, int(bins))),
                        alpha=0.45,
                        label=name,
                    )
            ax.set_xlabel("Value")
            ax.set_ylabel("Frequency")
            ax.legend(fontsize=8)
            ax.set_title(title or "Test Value Distribution")
        elif mode == "boxplot":
            grouped = defaultdict(list)
            for name in items:
                for row in series[name]:
                    grouped[(name, row["group"] or "(empty)")].append(row["value"])
            if len(grouped) > 40:
                return {
                    "status": "over_limit",
                    "message": "分组超过40组，请缩小条件",
                    "group_count": len(grouped),
                }
            keys = sorted(grouped)
            fig, ax = plt.subplots(figsize=(max(10, len(keys) * 0.5), 6))
            ax.boxplot(
                [grouped[k] for k in keys], tick_labels=[f"{x} / {y}" for x, y in keys], showfliers=True
            )
            ax.tick_params(axis="x", labelrotation=70)
            ax.set_ylabel("Value")
            ax.set_title(title or "Test Value By Group")
        fig.tight_layout()

        dest = path.with_name(uuid.uuid4().hex + ".png")
        if mock:
            fig.text(0.99, 0.99, "SIMULATED DATA", ha="right", va="top", color="#995520", fontsize=10)
        fig.savefig(dest, dpi=130, format="png", bbox_inches="tight")
        summary = {
            name: {
                "count": len(rows),
                "mean": round(sum(r["value"] for r in rows) / len(rows), 6) if rows else None,
            }
            for name, rows in series.items()
        }
        return {
            "status": "success",
            "path": dest,
            "summary": summary,
            "excluded": dict(invalid),
            "details": extras,
        }
    finally:
        if "plt" in locals():
            plt.close("all")
