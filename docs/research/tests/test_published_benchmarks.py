"""
Validation tests for published-agent-benchmarks-2026-12-04.md

Ensures all benchmark facts are accurate, well-sourced, and internally consistent.
"""

import re
import os
from pathlib import Path


class TestPublishedBenchmarks:
    """Validate benchmark data in the research doc."""

    @classmethod
    def setup_class(cls):
        """Load the benchmark doc once for all tests."""
        doc_path = Path(__file__).parent.parent / "published-agent-benchmarks-2026-12-04.md"
        with open(doc_path, "r") as f:
            cls.doc_content = f.read()

    def test_swe_bench_verified_task_count(self):
        """SWE-bench Verified must have 500 tasks, not 300."""
        # Extract the SWE-bench Verified row from the table - look for "500 real issues"
        match = re.search(
            r"\|\s*\*\*SWE-bench Verified\*\*\s*\|.*?\|\s*(\d+)\s+real issues\s*\|",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "SWE-bench Verified row not found in table"
        task_count = int(match.group(1))
        assert task_count == 500, f"Expected 500 tasks, got {task_count}"

    def test_swe_bench_lite_task_count(self):
        """SWE-bench Lite must have 300 tasks, not ~50."""
        match = re.search(
            r"\|\s*\*\*SWE-bench Lite\*\*\s*\|.*?\|\s*(\d+)\s+issues\s*\(subset",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "SWE-bench Lite row not found in table"
        task_count = int(match.group(1))
        assert task_count == 300, f"Expected 300 tasks for Lite, got {task_count}"

    def test_swe_bench_lite_is_subset_of_full_not_verified(self):
        """SWE-bench Lite should be described as subset of full SWE-bench, not Verified."""
        match = re.search(
            r"\|\s*\*\*SWE-bench Lite\*\*.*?\|\s*.*?\|\s*([^|]*subset[^|]*)\s*\|",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "SWE-bench Lite description not found"
        description = match.group(1)
        assert (
            "full SWE-bench" in description or "full SWE-bench" in description.lower()
        ), "Lite should be described as subset of full SWE-bench, not Verified"
        assert (
            "Verified" not in description or "not" in description.lower()
        ), "Lite should not be described as a subset of Verified"

    def _rows(self):
        """{benchmark name: cells} for every row of the comparison table, keyed by its header names."""
        lines = self.doc_content.splitlines()
        head = next(i for i, l in enumerate(lines) if l.startswith("|") and "$/Task" in l)
        names = [c.strip() for c in lines[head].strip().strip("|").split("|")]
        rows = {}
        for line in lines[head + 2:]:
            if not line.startswith("|"):
                break
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows[cells[0].strip("*")] = dict(zip(names, cells))
        return rows

    @staticmethod
    def cost_is_sourced_or_marked(cell: str) -> bool:
        """A cost is an explicit placeholder, free to self-host, or a figure that names where it came from."""
        c = cell.lower()
        if c in ("(source needed)", "(pending)") or c.startswith("free (self-hosted)"):
            return True
        has_figure = bool(re.search(r"\$\s*\d", cell))
        names_source = bool(re.search(r"\(from [^)]+\)|https?://|\(reported\)|reproduction report", cell, re.I))
        return has_figure and names_source

    def test_the_cost_checker_accepts_sourced_figures_and_refuses_bare_ones(self):
        ok = self.cost_is_sourced_or_marked
        assert ok("(source needed)") and ok("(pending)") and ok("free (self-hosted)")
        assert ok("$0.42 (from SWE-agent reproduction report, 2025-06)")
        assert ok("~$210 (est.) (from https://example.org/costs)")
        assert ok("$1,900 (reported)")
        assert not ok("$0.42")
        assert not ok("~$210 (est.)")
        assert not ok("cheap")
        assert not ok("")

    def test_cost_figures_have_sources(self):
        """Every $/Task and Estimated $/Run cell cites a source or says plainly that it has none."""
        rows = self._rows()
        assert "SWE-bench Verified" in rows
        for name, row in rows.items():
            for col in ("$/Task (pub. or repro.)", "Estimated $/Run"):
                assert self.cost_is_sourced_or_marked(row[col]), f"{name}: {col} = {row[col]!r} has no source"

    def test_nothing_unsourced_is_called_complete(self):
        """A row with '(source needed)' fields can't be marked complete or fully sourced anywhere in the doc."""
        rows = self._rows()
        for name, row in rows.items():
            if any(v == "(source needed)" for v in row.values()):
                for claim in ("✅ **" + name + ":**", name + " fully sourced", name + ":** complete"):
                    assert claim not in self.doc_content, f"{name} has unsourced fields but the doc says: {claim}"

    def test_internal_repo_docs_are_never_called_primary(self):
        for m in re.finditer(r"[^.\n]*local-models-review-2026-11-11\.md[^.\n]*", self.doc_content):
            assert "primary sources in the repo" not in m.group(0), m.group(0)

    def test_swe_bench_verified_license_is_mit(self):
        """SWE-bench Verified LICENSE file is MIT, not Apache-2.0."""
        match = re.search(
            r"\|\s*\*\*SWE-bench Verified\*\*\s*\|.*?\|\s*([A-Za-z0-9\-\.]+)\s*\|\s*500",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "SWE-bench Verified license not found in table"
        license_text = match.group(1).strip()
        assert (
            license_text == "MIT"
        ), f"SWE-bench Verified license should be MIT (from LICENSE file), got {license_text}"

    def test_latest_baseline_not_stale(self):
        """Latest baseline should not be from 2025-09-29 in a doc dated 2026-12-04 without explanation."""
        # Check if we mention 2025-09-29 as the latest published baseline
        match = re.search(r"2025-09-29", self.doc_content)
        if match:
            # If the doc cites a 2025 baseline, it MUST have a note specifically
            # about checking the leaderboard for newer entries in that same section
            swe_bench_section = re.search(
                r"### Named Candidates.*?(?=\n### |## )",
                self.doc_content,
                re.DOTALL,
            )
            assert swe_bench_section, "SWE-bench section not found"
            section_text = swe_bench_section.group(0)
            # Must have an explicit note about newer leaderboard entries
            assert "newer leaderboard entries" in section_text.lower() or (
                "note:" in section_text.lower() and "2025-09-29" in section_text and "newer" in section_text.lower()
            ), "Doc should explicitly note that the leaderboard may have newer entries than 2025-09-29"

    def test_task_duration_has_source(self):
        """Task duration in table rows must have a source or be marked as requiring one."""
        # Extract table rows from the comparison table (after "Sourced Comparison Table" header)
        table_match = re.search(
            r"## Sourced Comparison Table\n\n.*?\n(\|.*?\|.*?\n)+",
            self.doc_content,
            re.DOTALL,
        )
        assert table_match, "Sourced Comparison Table not found"
        table_text = table_match.group(0)

        # Check SWE-bench row: duration must be explicitly marked as requiring a source
        # or have a citation showing the source
        swe_row = re.search(
            r"\|\s*\*\*SWE-bench Verified\*\*.*?\|\s*([^|]+?Task duration.*?)\s*\|",
            table_text,
            re.DOTALL,
        )
        assert swe_row, "SWE-bench Verified row not found in table"
        duration_cell = swe_row.group(1) if swe_row else ""

        # Duration claim must have "[" (citation) or explicitly say it requires/needs a source
        has_citation = "[" in duration_cell
        needs_source = (
            "require" in duration_cell.lower() and "source" in duration_cell.lower()
        )
        assert has_citation or needs_source, (
            f"Task duration in table must have a citation [ref] or be marked as requiring a source. "
            f"Found: {duration_cell[:100]}"
        )

    def test_disagreement_analysis_consistency(self):
        """Disagreement analysis must be internally consistent."""
        # Extract the disagreement table
        match = re.search(
            r"## Disagreement Handling.*?\n\n(.*?)\n\n---",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "Disagreement section not found"
        disagreement_section = match.group(1)

        # Check for Sonnet scores - both rows should show 77.2%
        sonnet_matches = re.findall(r"Claude Sonnet\s+4\.5.*?\|\s*([\d.]+)%", disagreement_section)
        assert len(sonnet_matches) >= 2, "Should have at least 2 Sonnet entries for comparison"

        # Both should be 77.2% (zero variance)
        assert sonnet_matches[0] == "77.2", f"First Sonnet score should be 77.2%, got {sonnet_matches[0]}"
        assert sonnet_matches[1] == "77.2", f"Second Sonnet score should be 77.2%, got {sonnet_matches[1]}"

        # Check that the finding section doesn't claim variance where there is none
        finding_match = re.search(r"\*\*Finding:\*\*.*?(?=\n\n)", disagreement_section, re.DOTALL)
        assert finding_match, "Finding section not found"
        finding_text = finding_match.group(0)

        # The finding should correctly state that Sonnet shows "consistent" or "zero" variance
        assert "consistent" in finding_text.lower() or "zero" in finding_text.lower(), (
            "Finding should state that Sonnet 4.5 scores are consistent, not variable"
        )

        # The finding should correctly describe Qwen variance (1.2 points)
        assert "1.2" in finding_text, "Finding should mention the 1.2-point variance for Qwen"

    def test_disagreement_table_covers_multiple_models(self):
        """Disagreement table should cover both Claude and local models."""
        match = re.search(
            r"## Disagreement Handling.*?## Non-Viable",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "Disagreement section not found"
        disagreement_section = match.group(0)

        # Check that we have both Claude and local model entries
        has_sonnet = bool(re.search(r"Claude Sonnet\s*4\.5", disagreement_section))
        has_qwen = bool(re.search(r"Qwen\d+\.\d+", disagreement_section))

        assert has_sonnet, "Should have Claude Sonnet entries in disagreement analysis"
        assert has_qwen, "Should have Qwen entries for local model comparison"

    def test_primary_vs_secondary_source_labels(self):
        """Disagreement table must clearly label primary vs. secondary sources."""
        match = re.search(
            r"## Disagreement Handling.*?## Non-Viable",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "Disagreement section not found"
        disagreement_section = match.group(0)

        # Must have explicit PRIMARY/SECONDARY labels in the table rows
        has_primary_label = bool(re.search(r"\(PRIMARY\)", disagreement_section))
        has_secondary_label = bool(re.search(r"\(SECONDARY", disagreement_section))

        assert has_primary_label, "Disagreement table must label at least one source as PRIMARY"
        assert has_secondary_label, (
            "Disagreement table must label secondary sources (e.g., SECONDARY — quotes Anthropic)"
        )

    def test_qwen_model_gap_not_quantization(self):
        """Qwen 9B vs 4B gap must be described as model size, not quantization."""
        match = re.search(
            r"## Disagreement Handling.*?## Non-Viable",
            self.doc_content,
            re.DOTALL,
        )
        assert match, "Disagreement section not found"
        disagreement_section = match.group(0)

        # Look for the 9B vs 4B comparison in the Finding
        finding_match = re.search(r"\*\*Finding:\*\*.*?(?=\n\n)", disagreement_section, re.DOTALL)
        assert finding_match, "Finding section not found in disagreement analysis"
        finding_text = finding_match.group(0)

        # Must mention model size difference, not mischaracterize as quantization variance
        assert "model size" in finding_text.lower() or "9b vs 4b" in finding_text.lower(), (
            "Finding should describe the 9B vs 4B difference as a model size difference, not quantization"
        )
        # Should NOT call it pure "quantization" without noting it's also a size difference
        assert not re.search(r"quantization.*?\(Qwen.*9B.*4B\)", finding_text), (
            "9B vs 4B gap should not be called pure quantization variance"
        )


if __name__ == "__main__":
    import pytest

    pytest.main([__file__, "-v"])
