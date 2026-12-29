#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for req-pipeline-workflow gate and init scripts."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "_scripts"


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS_DIR / filename)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


check_evidence = load_module("check_evidence", "check_evidence.py")
check_quote = load_module("check_quote", "check_quote.py")
check_html = load_module("check_html", "check_html.py")
init_project = load_module("init_project", "init_project.py")


class TestCheckEvidence(unittest.TestCase):
    def test_same_video_dual_timestamps_is_single_source(self) -> None:
        items = [
            {
                "id": "R-001",
                "file": "02-需求/R-001.md",
                "coord": "V2-T15, V2-T20",
                "mark": "材料明示",
                "status": "草稿",
                "priority": "P0",
            }
        ]
        report = check_evidence.analyze(items, coverage_min=90.0, dual_min=80.0)
        self.assertEqual(report["证据覆盖率"], 100.0)
        self.assertEqual(report["双源率"], 0.0)
        self.assertEqual(len(report["单源条目"]), 1)
        self.assertEqual(report["结论"], "FAIL")

    def test_same_video_transcript_and_frame_is_single_source(self) -> None:
        items = [
            {
                "id": "R-002",
                "file": "02-需求/R-002.md",
                "coord": "V2-T15, V2-F120",
                "mark": "材料明示",
                "status": "草稿",
                "priority": "P0",
            }
        ]
        report = check_evidence.analyze(items, coverage_min=90.0, dual_min=80.0)
        self.assertEqual(report["双源率"], 0.0)
        self.assertEqual(report["结论"], "FAIL")

    def test_same_doc_two_sections_is_single_source(self) -> None:
        items = [
            {
                "id": "R-003",
                "file": "02-需求/R-003.md",
                "coord": "D3-§1, D3-§5",
                "mark": "材料明示",
                "status": "草稿",
                "priority": "P0",
            }
        ]
        report = check_evidence.analyze(items, coverage_min=90.0, dual_min=80.0)
        self.assertEqual(report["双源率"], 0.0)
        self.assertEqual(report["结论"], "FAIL")

    def test_cross_video_and_cross_type_are_dual_source(self) -> None:
        items = [
            {
                "id": "R-004",
                "file": "02-需求/R-004.md",
                "coord": "V1-T15, V2-T30",
                "mark": "材料明示",
                "status": "草稿",
                "priority": "P0",
            },
            {
                "id": "R-005",
                "file": "02-需求/R-005.md",
                "coord": "V2-T15, D3-§5",
                "mark": "材料明示",
                "status": "草稿",
                "priority": "P0",
            },
            {
                "id": "R-006",
                "file": "02-需求/R-006.md",
                "coord": "D3-§5, M-02",
                "mark": "材料明示",
                "status": "草稿",
                "priority": "P0",
            },
        ]
        report = check_evidence.analyze(items, coverage_min=90.0, dual_min=80.0)
        self.assertEqual(report["双源率"], 100.0)
        self.assertEqual(report["结论"], "PASS")

    def test_ai_inf_excluded_from_dual_source(self) -> None:
        items = [
            {
                "id": "R-007",
                "file": "02-需求/R-007.md",
                "coord": "V2-T15, AI-INF-01",
                "mark": "AI 推断",
                "status": "草稿",
                "priority": "P0",
            }
        ]
        report = check_evidence.analyze(items, coverage_min=90.0, dual_min=80.0)
        self.assertEqual(report["双源率"], 0.0)
        self.assertEqual(report["结论"], "FAIL")

    def test_invalid_format_and_mark_fail(self) -> None:
        items = [
            {
                "id": "R-008",
                "file": "02-需求/R-008.md",
                "coord": "BAD-COORD",
                "mark": "猜测",
                "status": "草稿",
                "priority": "P0",
            }
        ]
        report = check_evidence.analyze(items, coverage_min=90.0, dual_min=80.0)
        self.assertEqual(len(report["坐标格式非法"]), 1)
        self.assertEqual(len(report["来源标记非法"]), 1)
        self.assertEqual(report["结论"], "FAIL")


class TestCheckQuote(unittest.TestCase):
    def _write_temp(self, content: str) -> Path:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "quote.md"
        p.write_text(content, encoding="utf-8")
        return p

    def test_full_table_pass_and_mismatch(self) -> None:
        ok_doc = """# 报价明细

| 项目 | 金额（元） |
|---|---|
| 后端开发（10人天） | 20000 |
| 管理费（10%） | 2000 |
| 小计 | 22000 |
| 增值税（6%） | 1320 |
| 含税合计 | 23320 |
"""
        r_ok = check_quote.check_file(self._write_temp(ok_doc), tol=1.0)
        self.assertEqual(r_ok["结论"], "PASS")

        bad_doc = ok_doc.replace("23320", "24000")
        r_bad = check_quote.check_file(self._write_temp(bad_doc), tol=1.0)
        self.assertEqual(r_bad["结论"], "FAIL")
        self.assertTrue(any("含税合计" in e for e in r_bad["全部错误"]))

    def test_multiple_total_rows_validate_both(self) -> None:
        doc = """# 报价

| 项目 | 金额（元） |
|---|---|
| 开发（10人天） | 10000 |
| 小计 | 10000 |
| 增值税（6%） | 600 |
| 含税合计 | 10999 |
| 对外报价（取整） | 10500 |
"""
        r = check_quote.check_file(self._write_temp(doc), tol=1.0)
        self.assertEqual(r["结论"], "FAIL")
        self.assertEqual(len(r["全部错误"]), 1)
        self.assertIn("含税合计", r["全部错误"][0])
        self.assertIn("10,999.00", r["全部错误"][0])

    def test_simple_detail_and_total_mismatch_caught(self) -> None:
        doc = """# 简表

| 项目 | 金额（元） |
|---|---|
| 需求梳理（2人天） | 4000 |
| 联调（3人天） | 6000 |
| 合计 | 12000 |
"""
        r = check_quote.check_file(self._write_temp(doc), tol=1.0)
        self.assertEqual(r["结论"], "FAIL")
        self.assertTrue(any("10,000.00" in e and "12,000.00" in e for e in r["全部错误"]))

    def test_narrative_line_number_and_tolerance(self) -> None:
        prefix = "\n".join(f"说明第 {i} 行" for i in range(1, 15))
        # Line 15: 100 * (1 + 0.1 + 0.05) * 1.06 = 121.9
        ok_text = prefix + "\n人力 100 万，加管理 10%、缓冲 5%、税 6%，含税 122.0 万。\n"
        r_ok = check_quote.check_file(self._write_temp(ok_text), tol=1.0)
        self.assertEqual(r_ok["结论"], "PASS")
        self.assertEqual(r_ok["分组"][0]["行"], 15)

        bad_text = prefix + "\n人力 100 万，加管理 10%、缓冲 5%、税 6%，含税 125.0 万。\n"
        r_bad = check_quote.check_file(self._write_temp(bad_text), tol=1.0)
        self.assertEqual(r_bad["结论"], "FAIL")
        self.assertEqual(r_bad["分组"][0]["行"], 15)


class TestCheckHtml(unittest.TestCase):
    def _check(self, html: str) -> dict:
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        p = Path(td.name) / "page.html"
        p.write_text(html, encoding="utf-8")
        return check_html.check_file(p, threshold=4.5)

    def test_clean_html_passes(self) -> None:
        html = """<!doctype html>
<html><head><style>
:root { --primary: #0F766E; --bg: #FFFFFF; }
.badge { color: var(--bg); background: var(--primary); }
</style></head><body><div class="badge">OK</div></body></html>
"""
        r = self._check(html)
        self.assertEqual(r["结论"], "PASS")

    def test_unclosed_tag_hostile_var_and_low_contrast_fail(self) -> None:
        html = """<html><head><style>
:root { --fg: #777777; --bg: #888888; }
.bad { color: var(--fg); background: var(--bg); border-color: var(--node-border); }
</style></head><body><div><span>oops</div></body></html>
"""
        r = self._check(html)
        self.assertEqual(r["结论"], "FAIL")
        self.assertTrue(r["标签错误"])
        self.assertIn("--node-border", r["宿主变量残留"])
        self.assertTrue(r["对比度不足"])


class TestInitProject(unittest.TestCase):
    def test_init_copies_kit_and_places_brief_at_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "demo-project"
            code, _ = init_project.init_project(target)
            self.assertEqual(code, 0)

            for layer in ("00-接入", "01-定级", "02-需求", "03-评审", "04-架构", "05-交付"):
                self.assertTrue((target / layer).is_dir())

            self.assertTrue((target / "任务简报.md").is_file())
            self.assertFalse((target / "05-交付" / "任务简报.md").exists())

            copied_templates = [p.name for p in (target / "_templates").iterdir() if p.is_file()]
            copied_scripts = [p.name for p in (target / "_scripts").iterdir() if p.is_file()]
            self.assertEqual(len(copied_templates), 6)
            self.assertEqual(len(copied_scripts), 4)

            # Second run is idempotent and does not overwrite edits
            brief = target / "任务简报.md"
            brief.write_text("# 自定义任务简报\n", encoding="utf-8")
            code2, msg2 = init_project.init_project(target)
            self.assertEqual(code2, 0)
            self.assertIn("已跳过", msg2)
            self.assertEqual(brief.read_text(encoding="utf-8"), "# 自定义任务简报\n")

            # --force overwrites existing files
            code3, msg3 = init_project.init_project(target, force=True)
            self.assertEqual(code3, 0)
            self.assertIn("已覆盖", msg3)
            self.assertEqual(brief.read_text(encoding="utf-8"), "# 任务简报\n")

    def test_init_no_copy_kit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "empty-kit"
            code, _ = init_project.init_project(target, copy_kit=False)
            self.assertEqual(code, 0)
            self.assertEqual(list((target / "_templates").iterdir()), [])
            self.assertEqual(list((target / "_scripts").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
