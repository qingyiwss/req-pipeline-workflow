#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""初始化项目目录骨架：创建六层目录、产物占位文件与索引。

重复执行默认幂等，已存在文件跳过；--force 覆盖已存在文件。
用法：python init_project.py <项目根目录> [--force] [--no-copy-kit]
退出码：0 创建或校验成功；1 目录名冲突；2 参数或路径错误。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

LAYERS = {
    "00-接入": ["材料清单.md", "来源评分.md"],
    "01-定级": ["级别裁定.md", "不可靠产物清单.md"],
    "02-需求": ["README.md"],
    "03-评审": ["评审清单.md", "需求基线表.md", "门禁裁定记录.md"],
    "04-架构": ["架构文档.md", "决策记录.md"],
    "05-交付": ["质量报告.md", "验证签名.md", "spec交接表.md"],
}


def init_project(root: Path, force: bool = False, copy_kit: bool = True) -> tuple[int, str]:
    if root.exists() and not root.is_dir():
        return 2, f"目标路径不是目录: {root}"

    created: list[str] = []
    skipped: list[str] = []
    overwritten: list[str] = []
    conflicts: list[str] = []

    def put_file(path: Path, content: str, rel: str, mode: int | None = None) -> None:
        if path.exists() and not force:
            skipped.append(rel)
            return
        existed = path.exists()
        path.write_text(content, encoding="utf-8", newline="\n")
        if mode is not None and (mode & 0o111):
            os.chmod(path, mode)
        if existed:
            overwritten.append(rel)
        else:
            created.append(rel)

    for layer, files in LAYERS.items():
        layer_dir = root / layer
        if not layer_dir.exists():
            layer_dir.mkdir(parents=True, exist_ok=True)
            created.append(layer + "/")
        elif not layer_dir.is_dir():
            conflicts.append(f"{layer} 已存在且不是目录")
            continue
        for name in files:
            put_file(layer_dir / name, f"# {Path(name).stem}\n", str(Path(layer) / name))

    put_file(root / "任务简报.md", "# 任务简报\n", "任务简报.md")

    kit_root = Path(__file__).resolve().parent.parent
    same_root = root.resolve() == kit_root.resolve()
    for extra in ("_templates", "_scripts"):
        d = root / extra
        if not d.exists():
            d.mkdir(parents=True, exist_ok=True)
            created.append(extra + "/")
        elif not d.is_dir():
            conflicts.append(f"{extra} 已存在且不是目录")
            continue
        if copy_kit and not same_root:
            src_dir = kit_root / extra
            if src_dir.is_dir():
                for src in sorted(src_dir.iterdir()):
                    if not src.is_file():
                        continue
                    mode = src.stat().st_mode & 0o777
                    content = src.read_text(encoding="utf-8")
                    put_file(d / src.name, content, f"{extra}/{src.name}", mode=mode)

    index_lines = [
        "# 项目目录",
        "",
        "由 req-pipeline 的 `init_project.py` 初始化。各层用途：",
        "",
        "| 目录 | 用途 | 主要产物 |",
        "|---|---|---|",
        "| 00-接入 | 材料盘点与来源评分 | 材料清单、来源评分 |",
        "| 01-定级 | 两道闸门裁定 | 级别裁定、不可靠产物清单 |",
        "| 02-需求 | 一条需求一个文件 | 需求条目 |",
        "| 03-评审 | 评审与人工门禁裁定 | 评审清单、需求基线表、门禁裁定记录 |",
        "| 04-架构 | 架构选型与决策 | 架构文档、决策记录 |",
        "| 05-交付 | 质量与交接 | 质量报告、验证签名、spec交接表 |",
        "",
        "根目录放置 `任务简报.md`，模板文件放入 `_templates/`，校验脚本放入 `_scripts/`。",
    ]
    put_file(root / "README.md", "\n".join(index_lines) + "\n", "README.md")

    if conflicts:
        return 1, "目录冲突：\n  " + "\n  ".join(conflicts)

    parts = []
    if created:
        parts.append("已创建 " + str(len(created)) + " 项：" + ", ".join(created[:6]))
    if skipped:
        parts.append("已跳过 " + str(len(skipped)) + " 项（加 --force 覆盖）")
    if overwritten:
        parts.append("已覆盖 " + str(len(overwritten)) + " 项")
    if not parts:
        parts.append("目录结构已完整，无需改动")
    return 0, "\n".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="初始化 req-pipeline 项目目录骨架")
    parser.add_argument("root", type=Path, help="项目根目录")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的索引文件")
    parser.add_argument("--no-copy-kit", action="store_true", help="只建空目录，不拷贝 _templates/ 与 _scripts/")
    args = parser.parse_args()

    code, msg = init_project(args.root.resolve(), args.force, copy_kit=not args.no_copy_kit)
    print(("OK " if code == 0 else "ERROR ") + msg)
    return code


if __name__ == "__main__":
    sys.exit(main())
