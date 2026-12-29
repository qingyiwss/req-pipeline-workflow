#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""证据链校验：检查需求条目的坐标、来源标记与证据覆盖率。

门禁：G1（双源率 >= 80%）、G5（证据覆盖率 >= 90%）。
输入：一个项目根目录，扫描 02-需求/ 与 03-评审/ 下的 Markdown 文件。
条目识别：带 YAML frontmatter 且含「编号」字段的文件；字段名兼容中英文别名。
用法：python check_evidence.py <项目根目录> [--coverage 90] [--dual 80] [--json]
退出码：0 全部达标；1 存在未达标项；2 参数或路径错误。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MARK_ALIASES = {
    "材料明示": "材料明示", "明示": "材料明示", "explicit": "材料明示", "green": "材料明示",
    "ai推断": "AI 推断", "ai 推断": "AI 推断", "推断": "AI 推断", "inferred": "AI 推断", "amber": "AI 推断",
    "待业务确认": "待业务确认", "待确认": "待业务确认", "pending": "待业务确认", "red": "待业务确认",
}
COORD_PATTERN = re.compile(
    r"^(?:V\d+-(?:T|F)\d+|D\d+-§\d+|M-\d+|AI-INF-\d+)(?:\s*[,，;；]\s*(?:V\d+-(?:T|F)\d+|D\d+-§\d+|M-\d+|AI-INF-\d+))*$"
)
COORD_TOKEN = re.compile(r"V\d+-(?:T|F)\d+|D\d+-§\d+|M-\d+|AI-INF-\d+")
SOURCE_ID_RE = re.compile(r"^(?:[VD]\d+|M-\d+)")

FIELD_ALIASES = {
    "编号": ("编号", "id", "req_id"),
    "来源坐标": ("来源坐标", "坐标", "evidence", "source_coordinate", "source"),
    "来源标记": ("来源标记", "来源类型", "标记", "mark", "source_mark"),
    "状态": ("状态", "status"),
    "优先级": ("优先级", "priority"),
}


def parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """解析 YAML frontmatter，返回（字段字典, 正文）。不依赖 PyYAML，只处理 key: value。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    meta: dict[str, str] = {}
    for line in lines[1:end]:
        m = re.match(r"^\s*([^:#]+?)\s*[:：]\s*(.*?)\s*$", line)
        if m:
            meta[m.group(1).strip()] = m.group(2).strip().strip("\"'")
    return meta, "\n".join(lines[end + 1:])


def pick(meta: dict[str, str], canonical: str) -> str:
    for key in FIELD_ALIASES[canonical]:
        if key in meta:
            return meta[key]
    return ""


def scan_items(root: Path, subdirs: tuple[str, ...]) -> list[dict]:
    """扫描指定子目录，返回需求条目列表。"""
    items: list[dict] = []
    seen: set[str] = set()
    for sub in subdirs:
        base = root / sub
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.md")):
            text = path.read_text(encoding="utf-8", errors="replace")
            meta, _ = parse_frontmatter(text)
            rid = pick(meta, "编号")
            if not rid:
                continue
            if rid in seen:
                continue
            seen.add(rid)
            items.append({
                "id": rid,
                "file": str(path.relative_to(root)).replace("\\", "/"),
                "coord": pick(meta, "来源坐标"),
                "mark": pick(meta, "来源标记"),
                "status": pick(meta, "状态"),
                "priority": pick(meta, "优先级"),
            })
    return items


def normalize_mark(raw: str) -> str | None:
    return MARK_ALIASES.get(raw.strip().lower())


def analyze(items: list[dict], coverage_min: float, dual_min: float) -> dict:
    total = len(items)
    missing_coord: list[str] = []
    bad_format: list[str] = []
    bad_mark: list[str] = []
    single_source: list[str] = []
    covered = 0
    dual = 0

    for item in items:
        coord = item["coord"]
        mark = normalize_mark(item["mark"])
        valid_coord = bool(coord) and bool(COORD_PATTERN.fullmatch(coord))
        if not coord:
            missing_coord.append(f"{item['id']} ({item['file']}) 缺来源坐标")
        elif not valid_coord:
            bad_format.append(f"{item['id']} ({item['file']}) 坐标格式非法: {coord}")

        tokens = COORD_TOKEN.findall(coord) if valid_coord else []
        if tokens:
            covered += 1
            # 双源：去掉 AI 推断坐标后，须来自 >=2 个不同材料来源（如 V1 与 V2、V2 与 D3、D3 与 M-01）
            material = [t for t in tokens if not t.startswith("AI-INF")]
            sources = {
                m.group(0) for t in material if (m := SOURCE_ID_RE.match(t))
            }
            if len(sources) >= 2:
                dual += 1
            else:
                single_source.append(f"{item['id']} ({item['file']}) 仅单一来源: {coord}")

        if mark is None:
            bad_mark.append(f"{item['id']} ({item['file']}) 来源标记非法或缺失: {item['mark'] or '(空)'}")

    coverage = covered / total * 100 if total else 0.0
    dual_rate = dual / total * 100 if total else 0.0
    ok = bool(total) and coverage >= coverage_min and dual_rate >= dual_min and not bad_format and not bad_mark

    return {
        "门禁": "G1/G5",
        "条目总数": total,
        "无条目": total == 0,
        "证据覆盖率": round(coverage, 2),
        "覆盖率阈值": coverage_min,
        "双源率": round(dual_rate, 2),
        "双源率阈值": dual_min,
        "坐标缺失": missing_coord,
        "坐标格式非法": bad_format,
        "来源标记非法": bad_mark,
        "单源条目": single_source,
        "结论": "PASS" if ok else "FAIL",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="需求条目证据链校验（G1/G5）")
    ap.add_argument("root", nargs="?", default=".", help="项目根目录")
    ap.add_argument("--subdirs", default="02-需求,03-评审", help="扫描子目录，逗号分隔")
    ap.add_argument("--coverage", type=float, default=90.0, help="证据覆盖率阈值，默认 90")
    ap.add_argument("--dual", type=float, default=80.0, help="双源率阈值，默认 80")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    if not root.is_dir():
        print(f"路径不是目录: {root}", file=sys.stderr)
        return 2

    subdirs = tuple(s.strip() for s in args.subdirs.split(",") if s.strip())
    items = scan_items(root, subdirs)
    report = analyze(items, args.coverage, args.dual)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"证据链校验 [{report['门禁']}]  结论: {report['结论']}")
        print(f"扫描目录: {', '.join(subdirs)}")
        if report["无条目"]:
            print("提示: 未找到任何需求条目。请确认目录结构与 frontmatter 的「编号」字段。")
        print(f"条目总数: {report['条目总数']}")
        print(f"证据覆盖率: {report['证据覆盖率']}% / 阈值 {report['覆盖率阈值']}%")
        print(f"双源率: {report['双源率']}% / 阈值 {report['双源率阈值']}%")
        for title, key in (
            ("坐标缺失", "坐标缺失"), ("坐标格式非法", "坐标格式非法"),
            ("来源标记非法", "来源标记非法"), ("单源条目", "单源条目"),
        ):
            rows = report[key]
            print(f"\n{title} ({len(rows)}):")
            for row in rows:
                print(f"  - {row}")
    return 0 if report["结论"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
