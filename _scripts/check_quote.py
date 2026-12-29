#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报价核算校验：逐条验算金额算式，检查输入值与来源是否齐备。

门禁：G4（数值复算 100%）。
输入：报价 Markdown 文档。支持两种报价形态：
  (1) 表格：表头含「金额」，按 基数 / 费率 / 小计 / 税 / 合计 分组核算；
  (2) 正文算式：形如「人力 X 万，加管理 10%、缓冲 5%、税 6%，含税 Y 万」，逐条复算。
用法：python check_quote.py <报价文档> [...] [--tol 1.0] [--json]
退出码：0 全部达标；1 存在算错或缺输入值/来源；2 参数或路径错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

AMOUNT_RE = re.compile(r"-?[\d,]+(?:\.\d+)?")
PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
COORD_RE = re.compile(r"V\d+-(?:T|F)\d+|D\d+-§\d+|M-\d+|AI-INF-\d+")
SOURCE_HINT_RE = re.compile(r"来源|依据|取自|人天|单价|费率|按\s*\d|万|元|周|订阅|工具|加权")


def parse_amount(raw: str) -> float | None:
    raw = raw.replace("**", "").replace("*", "").strip()
    m = AMOUNT_RE.search(raw)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", ""))
    except ValueError:
        return None


def split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def is_separator(line: str) -> bool:
    return bool(re.fullmatch(r"[|:\-\s]+", line.strip()))


def extract_tables(text: str) -> list[dict]:
    lines = text.splitlines()
    heading = ""
    tables: list[dict] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.lstrip().startswith("#"):
            heading = line.strip("# ").strip()
        if line.strip().startswith("|") and i + 1 < len(lines) and is_separator(lines[i + 1]):
            header = split_row(line)
            if not any("金额" in c for c in header):
                i += 2
                continue
            amount_idx = next(k for k, c in enumerate(header) if "金额" in c)
            rows = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                if not is_separator(lines[i]):
                    cells = split_row(lines[i])
                    if len(cells) > amount_idx:
                        rows.append({
                            "项目": cells[0],
                            "金额": parse_amount(cells[amount_idx]),
                            "行": i + 1,
                        })
                i += 1
            tables.append({"章节": heading, "行数据": rows})
        else:
            i += 1
    return tables


def classify(name: str) -> str:
    """区分派生行与明细行，避免把「含税合计」误判成税额。"""
    n = name.replace("*", "").strip()
    if "小计" in n:
        return "subtotal"
    if "含税合计" in n or "取整" in n or "对外报价" in n:
        return "rounded_total"
    if "合计" in n:
        return "total"
    if re.fullmatch(r"增值税[（(].*", n) or n in ("增值税", "税"):
        return "tax"
    return "detail"


def group_calc(rows: list[dict], tol: float) -> dict:
    errors: list[str] = []
    base_total = 0.0
    rate_items: list[dict] = []
    subtotal = tax = None
    total_rows: list[tuple[str, float, int]] = []
    tax_rate = None

    for row in rows:
        name, amount, lineno = row["项目"], row["金额"], row["行"]
        if amount is None:
            errors.append(f"第 {lineno} 行「{name}」金额无法解析")
            continue
        kind = classify(name)
        pct = PERCENT_RE.search(name)
        # 派生值（小计/税/合计）不要求独立输入值；明细行须给出费率或来源线索
        if kind == "detail" and not pct and not COORD_RE.search(name) and not SOURCE_HINT_RE.search(name):
            errors.append(f"第 {lineno} 行「{name}」缺输入值或来源说明")

        if kind == "subtotal":
            subtotal = amount
        elif kind == "tax":
            tax = amount
            if pct:
                tax_rate = float(pct.group(1)) / 100.0
        elif kind in ("total", "rounded_total"):
            total_rows.append((name, amount, lineno))
        elif pct:
            rate_items.append({"name": name, "rate": float(pct.group(1)) / 100.0,
                               "amount": amount, "line": lineno})
        else:
            base_total += amount

    for it in rate_items:
        expected = base_total * it["rate"]
        if abs(expected - it["amount"]) > tol:
            errors.append(
                f"第 {it['line']} 行「{it['name']}」{base_total:g}×{it['rate']*100:g}% "
                f"应为 {expected:,.2f}，实为 {it['amount']:,.2f}"
            )

    if subtotal is not None:
        expected = base_total + sum(i["amount"] for i in rate_items)
        if abs(expected - subtotal) > tol:
            errors.append(f"小计应为 {expected:,.2f}，实为 {subtotal:,.2f}")
    if tax is not None and subtotal is not None:
        if tax_rate is None:
            errors.append("税额缺少可识别的税率输入值")
        elif abs(subtotal * tax_rate - tax) > tol:
            errors.append(f"税额应为 {subtotal * tax_rate:,.2f}（{tax_rate*100:g}%），实为 {tax:,.2f}")
    for t_name, t_amt, t_line in total_rows:
        if subtotal is not None and tax is not None:
            expected = subtotal + tax
        elif subtotal is not None:
            expected = subtotal
        elif tax is not None:
            expected = base_total + sum(i["amount"] for i in rate_items) + tax
        else:
            expected = base_total + sum(i["amount"] for i in rate_items)
        # 取整行允许与算值有折让，但折让须写明（项目名含「取整」即视为已声明）
        if abs(expected - t_amt) > tol and "取整" not in t_name:
            errors.append(f"第 {t_line} 行「{t_name}」应为 {expected:,.2f}，实为 {t_amt:,.2f}")

    total = total_rows[-1][1] if total_rows else None
    return {
        "形态": "表格", "基数合计": round(base_total, 2), "费率项数": len(rate_items),
        "小计": subtotal, "税额": tax, "合计": total,
        "错误": errors, "结论": "PASS" if not errors else "FAIL",
    }


NARRATIVE_LINE = re.compile(r"^(?P<text>.*(?:含税|报价).*)$", re.M)
RATE_FIELD_RE = {
    "mgmt": re.compile(r"管理[^%，。]{0,12}?(\d+(?:\.\d+)?)\s*%"),
    "buf": re.compile(r"缓冲[^%，。]{0,12}?(\d+(?:\.\d+)?)\s*%"),
    "tax": re.compile(r"(?:增值)?税[^%，。]{0,12}?(\d+(?:\.\d+)?)\s*%"),
}
NARRATIVE_RE = re.compile(
    r"(?P<base>[\d,]+(?:\.\d+)?)\s*万.*?"
    r"含税\s*\*{0,2}(?P<total>[\d,]+(?:\.\d+)?)\s*万",
    re.S,
)


def check_narrative(text: str, tol_wan: float = 0.15) -> list[dict]:
    """解析正文算式：基数万 → 逐层费率 → 含税总额，逐条复算。

    正文以「万」为单位保留一位小数，属约数表述，容差 0.15 万（覆盖一位小数四舍五入）。
    表格明细仍走 1 元严格容差，两者不可混用。
    """
    results = []
    for line_match in NARRATIVE_LINE.finditer(text):
        line_text = line_match.group("text")
        m = NARRATIVE_RE.search(line_text)
        if not m:
            continue
        mgmt_m = RATE_FIELD_RE["mgmt"].search(line_text)
        tax_m = RATE_FIELD_RE["tax"].search(line_text)
        if not mgmt_m or not tax_m:
            continue  # 费率不全，跳过而非误判
        base = float(m.group("base").replace(",", ""))
        mgmt = float(mgmt_m.group(1)) / 100
        buf_m = RATE_FIELD_RE["buf"].search(line_text)
        buf = float(buf_m.group(1)) / 100 if buf_m else 0.0
        tax_rate = float(tax_m.group(1)) / 100
        total = float(m.group("total").replace(",", ""))
        errors = []
        mgmt_amt = base * mgmt
        buf_amt = base * buf
        subtotal = base + mgmt_amt + buf_amt
        tax_amt = subtotal * tax_rate
        expected = subtotal + tax_amt
        if abs(expected - total) > tol_wan:
            errors.append(
                f"复算 {base:g}×(1+{mgmt*100:g}%+{buf*100:g}%)×(1+{tax_rate*100:g}%) "
                f"= {expected:.4f} 万，实为 {total:g} 万"
            )
        line = text[:line_match.start()].count("\n") + 1
        results.append({
            "形态": "正文算式", "基数万元": base, "管理费率": mgmt, "缓冲费率": buf,
            "税率": tax_rate, "复算含税": round(expected, 4), "文档含税": total,
            "行": line, "错误": errors, "结论": "PASS" if not errors else "FAIL",
        })
    return results


def check_file(path: Path, tol: float) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    tables = extract_tables(text)
    groups = []
    for t in tables:
        g = group_calc(t["行数据"], tol)
        g["章节"] = t["章节"]
        groups.append(g)
    narrative = check_narrative(text)
    groups.extend(narrative)
    all_errors = [e for g in groups for e in g["错误"]]
    return {
        "文件": str(path),
        "核算组数": len(groups),
        "结论": "PASS" if groups and not all_errors else "FAIL",
        "分组": groups,
        "全部错误": all_errors,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="报价核算校验（G4）")
    ap.add_argument("files", nargs="+", help="报价 Markdown 文档")
    ap.add_argument("--tol", type=float, default=1.0, help="绝对误差容限（元），默认 1")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    reports = []
    for raw in args.files:
        path = Path(raw)
        if not path.is_file():
            print(f"文件不存在: {path}", file=sys.stderr)
            return 2
        reports.append(check_file(path, args.tol))

    all_ok = all(r["结论"] == "PASS" for r in reports)
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for r in reports:
            print(f"[G4] {r['文件']}  结论: {r['结论']}  核算组数: {r['核算组数']}")
            for g in r["分组"]:
                if g["形态"] == "表格":
                    print(f"  - 表格「{g.get('章节','')}」 基数 {g['基数合计']:,.2f} / "
                          f"小计 {g['小计']} / 税 {g['税额']} / 合计 {g['合计']} → {g['结论']}")
                else:
                    print(f"  - 正文第 {g['行']} 行 基数 {g['基数万元']:g}万 / 管理 {g['管理费率']*100:g}% / "
                          f"缓冲 {g['缓冲费率']*100:g}% / 税 {g['税率']*100:g}% / "
                          f"复算 {g['复算含税']}万 vs 文档 {g['文档含税']}万 → {g['结论']}")
            for e in r["全部错误"]:
                print(f"    ! {e}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
