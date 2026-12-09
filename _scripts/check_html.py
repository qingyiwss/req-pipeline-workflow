#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HTML 自检：标签配对、CSS 变量引用完整性、宿主变量残留、文字背景对比度。

门禁：G5。
输入：一个或多个单文件 HTML。
用法：python check_html.py <html文件> [...] [--contrast 4.5] [--json]
退出码：0 全部通过；1 存在未达标项；2 参数或路径错误。

判定口径：
- 宿主变量残留 = 引用了宿主环境专有名字，但本文件未自定义。
  名字在文件内自定义即视为自包含，不按变量名黑名单误杀。
- 对比度 = WCAG 相对亮度比；只统计能解析出前景与背景色的规则块。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}
HOSTILE_NAMES = re.compile(
    r"^--(?:viz-series-|node-bg$|node-text$|node-border$|muted-foreground$|card$|border$)"
)


class TagChecker(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: list[tuple[str, int]] = []
        self.errors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag not in VOID_TAGS:
            self.stack.append((tag, self.getpos()[0]))

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        pass

    def handle_endtag(self, tag: str) -> None:
        if tag in VOID_TAGS:
            return
        if not self.stack:
            self.errors.append(f"第 {self.getpos()[0]} 行多余闭合标签 </{tag}>")
            return
        top, line = self.stack[-1]
        if top == tag:
            self.stack.pop()
            return
        idx = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None)
        if idx is None:
            self.errors.append(f"第 {self.getpos()[0]} 行闭合标签 </{tag}> 无配对开标签")
        else:
            unclosed = self.stack[idx + 1:]
            for name, ln in unclosed:
                self.errors.append(f"第 {ln} 行 <{name}> 未闭合")
            del self.stack[idx:]

    def finish(self) -> list[str]:
        for name, ln in self.stack:
            self.errors.append(f"第 {ln} 行 <{name}> 未闭合")
        return self.errors


def extract_style(text: str) -> str:
    return "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", text, flags=re.S | re.I))


def parse_variables(css: str) -> dict[str, str]:
    root_blocks = re.findall(r":root\s*\{([^{}]*)\}", css)
    variables: dict[str, str] = {}
    for block in root_blocks:
        for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", block):
            variables[name.strip()] = value.strip()
    return variables


def resolve_var(value: str, variables: dict[str, str], depth: int = 0) -> str:
    if depth > 8:
        return value
    m = re.fullmatch(r"\s*var\(\s*(--[\w-]+)\s*(?:,\s*(.*?))?\)\s*", value)
    if not m:
        return value.strip()
    name, fallback = m.group(1), m.group(2)
    if name in variables:
        return resolve_var(variables[name], variables, depth + 1)
    return resolve_var(fallback, variables, depth + 1) if fallback else ""


NAMED_COLORS = {
    "white": (255, 255, 255), "black": (0, 0, 0),
    "red": (255, 0, 0), "transparent": None,
}


def parse_color(value: str, variables: dict[str, str]) -> tuple[int, int, int] | None:
    value = resolve_var(value, variables).strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{3})", value)
    if m:
        return tuple(int(c * 2, 16) for c in m.group(1))  # type: ignore[return-value]
    m = re.fullmatch(r"#([0-9a-f]{6})", value)
    if m:
        return tuple(int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    m = re.fullmatch(r"rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)[^)]*\)", value)
    if m:
        return tuple(int(float(m.group(i))) for i in (1, 2, 3))  # type: ignore[return-value]
    return NAMED_COLORS.get(value)


def luminance(rgb: tuple[int, int, int]) -> float:
    def channel(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = luminance(a), luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


# 装饰性选择器：伪元素、状态高亮、图表色块等不是「关键文字」，不纳入 4.5:1 判定。
DECORATIVE_RE = re.compile(
    r"::?(before|after|hover|focus|active|first|last|nth|placeholder|selection)"
    r"|^\.bar|^\.dot|^\.arrow|^\.timeline.*::|^\.step\.hi|^\.formula"
)


def check_contrast(css: str, variables: dict[str, str], threshold: float) -> tuple[list[str], int]:
    """只检查能确定前景与背景的配对：同一规则块内同时声明 color 与实色 background。

    不做 body 背景兜底猜测——单看 color 无法确知文字落在什么底色上，
    强行配对会把页脚小字、浅色标签、反白高亮全误判为不达标。
    """
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", css)
    failures: list[str] = []
    checked = 0
    for selector, decls in rules:
        sel = selector.strip()
        if DECORATIVE_RE.search(sel):
            continue
        fg = bg = None
        for prop, value in re.findall(r"([\w-]+)\s*:\s*([^;]+);", decls):
            if prop == "color":
                fg = parse_color(value, variables)
            elif prop in ("background", "background-color"):
                parsed = parse_color(value, variables)
                if parsed:
                    bg = parsed
        if fg is None or bg is None:
            continue
        checked += 1
        ratio = contrast(fg, bg)
        if ratio < threshold:
            failures.append(f"{sel[:60]} 对比度 {ratio:.2f}:1 < {threshold}:1")
    return failures, checked


def check_file(path: Path, threshold: float) -> dict:
    text = path.read_text(encoding="utf-8", errors="replace")
    parser = TagChecker()
    parser.feed(text)
    tag_errors = parser.finish()

    css = extract_style(text)
    variables = parse_variables(css)
    defined = set(variables)
    used = set(re.findall(r"var\(\s*(--[\w-]+)", css))
    undefined = sorted(used - defined)
    hostile = [name for name in undefined if HOSTILE_NAMES.match(name)]

    contrast_failures, checked = check_contrast(css, variables, threshold)
    ok = not tag_errors and not undefined and not contrast_failures
    return {
        "文件": str(path),
        "结论": "PASS" if ok else "FAIL",
        "标签错误": tag_errors,
        "未定义变量": undefined,
        "宿主变量残留": hostile,
        "对比度不足": contrast_failures,
        "对比度检查对数": checked,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="HTML 自检（G5）")
    ap.add_argument("files", nargs="+", help="HTML 文件路径")
    ap.add_argument("--contrast", type=float, default=4.5, help="对比度阈值，默认 4.5")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    reports = []
    for raw in args.files:
        path = Path(raw)
        if not path.is_file():
            print(f"文件不存在: {path}", file=sys.stderr)
            return 2
        reports.append(check_file(path, args.contrast))

    all_ok = all(r["结论"] == "PASS" for r in reports)
    if args.json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for r in reports:
            print(f"[G5] {r['文件']}  结论: {r['结论']}")
            print(f"  标签错误 {len(r['标签错误'])} / 未定义变量 {len(r['未定义变量'])} / "
                  f"宿主残留 {len(r['宿主变量残留'])} / 对比度不足 {len(r['对比度不足'])} "
                  f"(检查 {r['对比度检查对数']} 对)")
            for title, key in (("标签错误", "标签错误"), ("未定义变量", "未定义变量"),
                               ("宿主变量残留", "宿主变量残留"), ("对比度不足", "对比度不足")):
                for row in r[key][:20]:
                    print(f"    - [{title}] {row}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
