"""Test that research documents accurately represent their sources and claims."""
import re
from pathlib import Path


def test_no_unfetched_claims_labeled_as_facts():
    """Verify that claims labeled 'Fact' have actually been fetched/accessed.

    Defect: vLLM section had claims labeled "Fact (from GitHub)" and "Fact (from vLLM docs)"
    but research was blocked from accessing those sources. Labels should match actual access.
    """
    report_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "self-hosted-inference-python-to-cpp-2026-12-02.md"
    content = report_path.read_text()

    # Check for "Fact (from X)" patterns where X implies a source that was accessed
    fact_patterns = re.findall(r'\*\*Fact \(from ([^)]+)\)', content)

    # Get the permission constraints section
    permission_section = content[content.find("## Permission and access constraints"):]

    # List sources that were actually denied/blocked
    denied_sources = {
        'GitHub': 'WebFetch denied' in permission_section,
        'vLLM docs': 'WebFetch denied' in permission_section or 'access constraints' in permission_section,
        'vLLM GitHub': 'WebFetch denied' in permission_section,
        'official docs': 'WebFetch denied' in permission_section or 'access constraints' in permission_section,
        'docs': 'access constraints' in permission_section,
    }

    # Verify that facts use appropriate labels for their verification status
    for fact_source in fact_patterns:
        # If a source was denied/blocked, claims shouldn't be labeled as facts from that source
        source_was_denied = False
        for source_key, was_denied in denied_sources.items():
            if was_denied and source_key.lower() in fact_source.lower():
                source_was_denied = True
                break

        if source_was_denied:
            # This is a defect - unfetched source shouldn't be labeled as "Fact"
            assert False, f"Claim labeled 'Fact (from {fact_source})' but that source was denied/blocked in permission section. Use 'Finding' or 'Constraint' instead."


def test_vllm_architecture_correctly_characterized():
    """Verify vLLM is described as Python serving + C++ kernels, not C++ executor."""
    report_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "self-hosted-inference-python-to-cpp-2026-12-02.md"
    content = report_path.read_text()

    # Check architecture table - look for the vLLM row specifically
    assert "| **vLLM** | OpenAI API (Python) | C++ kernels (CUDA/CPU) | Active |" in content, \
        "vLLM should be described as having C++ kernels, not executor"
    assert "| **vLLM** | OpenAI API (Python) | C++ executor" not in content, \
        "vLLM should not be described as having C++ executor"

    # Same check in evidence-log
    evidence_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "evidence-log.md"
    evidence_content = evidence_path.read_text()

    # E20 section should correctly characterize vLLM
    e20_section = evidence_content[evidence_content.find("### E20"):evidence_content.find("### E21")]
    assert "C++ kernels" in e20_section, "E20 should describe vLLM as C++ kernels"
    assert "C++ executor" not in e20_section, "E20 should not describe vLLM as C++ executor"


def test_tgi_architecture_correctly_characterized():
    """Verify TGI is described as Rust launcher/router + Python server, not backwards."""
    report_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "self-hosted-inference-python-to-cpp-2026-12-02.md"
    content = report_path.read_text()

    # TGI should NOT be in the Python boundary + compiled core pattern table
    # since it has the opposite architecture (Rust boundary + Python core)
    table_section = content[content.find("| Framework"):content.find("*Note:")]
    assert "| **Text Generation Inference**" not in table_section, \
        "TGI should not be in the Python boundary + compiled core pattern table since it has opposite architecture"

    # TGI should be noted as a separate case
    assert "Text Generation Inference (Rust launcher, Python model server)" in content or \
           "*Note: Text Generation Inference (Rust launcher" in content, \
        "TGI should be noted separately as having a different architecture from the main pattern"

    # Same check in evidence-log E21
    evidence_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "evidence-log.md"
    evidence_content = evidence_path.read_text()

    e21_section = evidence_content[evidence_content.find("### E21"):]
    assert "Rust launcher/router" in e21_section, "E21 should describe TGI launcher as Rust"
    assert "Python model server" in e21_section, "E21 should specifically mention Python model server component"

    # E20 should NOT cite TGI as evidence for the Python boundary + compiled hot path pattern
    e20_section = evidence_content[evidence_content.find("### E20"):evidence_content.find("### E21")]
    assert "Text Generation Inference" not in e20_section, \
        "E20 should not cite TGI as evidence for Python boundary + compiled pattern since TGI has opposite architecture"


def test_no_false_adr_cross_references():
    """Verify all ADR references point to actual ADRs for the correct topics."""
    report_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "self-hosted-inference-python-to-cpp-2026-12-02.md"
    content = report_path.read_text()

    # thermal-forge should not reference ADR 0071 (which is engine/instance split)
    assert "thermal-forge / ADR 0071" not in content, "thermal-forge is a separate project, not ADR 0071 (engine/instance split)"

    # Should use correct reference
    assert "thermal-forge project" in content, "thermal-forge should be referenced as a project, not an ADR"


def test_verification_method_matches_actual_access():
    """Verify that claims about how something was verified match actual methods used."""
    evidence_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "evidence-log.md"
    content = evidence_path.read_text()

    # E18 should not claim "hardware state check" on actual machines
    # It should say "grep" or "repo state check"
    e18_section = content[content.find("### E18"):content.find("### E19")]

    # Check if E18 lists physical machines
    lists_machines = "Mac mini M4, MacBook Pro M1, Mac mini 2012" in e18_section

    if lists_machines:
        # This lists physical machines but research was headless
        # Verify it correctly says this was inferred, not physically checked
        assert "verified by grep" in e18_section or "verified by repo state check" in e18_section or "grep" in e18_section, \
            "E18 lists hardware but research was headless. Must verify via grep/repo state, not physical inspection."

    # Verify E18 never claims physical verification when research was headless/remote
    assert "physical inspection" not in e18_section.lower(), \
        "E18 should not claim physical inspection when research was headless"
    assert "checked in person" not in e18_section.lower(), \
        "E18 should not claim in-person verification when research was headless"


def test_pr_closure_method_matches_research_state():
    """Verify PR says 'Part of' not 'Closes' when research is incomplete."""
    tasks_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "pipeline-g-eskayo-marvin-49-tasks.md"
    content = tasks_path.read_text()

    design_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "pipeline-g-eskayo-marvin-49.md"
    design_content = design_path.read_text()

    # Check both the report status and PR closure method
    report_path = Path(__file__).resolve().parents[1] / "docs" / "research" / "self-hosted-inference-python-to-cpp-2026-12-02.md"
    report_content = report_path.read_text()

    # If report says "Research incomplete" or "blocked", PR should use "Part of"
    if "Research incomplete" in report_content or "Research is blocked" in report_content:
        # tasks.md should say "Part of #49"
        assert '"Part of #49"' in content or "'Part of #49'" in content, \
            "When research is incomplete/blocked, tasks.md should use 'Part of #49' not 'Closes #49'"
        assert '"Closes #49"' not in content and "'Closes #49'" not in content, \
            "tasks.md should not use 'Closes #49' when research acceptance criteria are not met"

        # design.md should also say "Part of #49" (must match tasks.md)
        assert '"Part of #49"' in design_content or "'Part of #49'" in design_content, \
            "design.md should also use 'Part of #49' to match tasks.md"
        assert '"Closes #49"' not in design_content and "'Closes #49'" not in design_content, \
            "design.md should not use 'Closes #49' when tasks.md says 'Part of #49'"


def test_no_contradictions_between_design_docs():
    """Verify design.md and design-tasks.md don't disagree on key directions."""
    design_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "pipeline-g-eskayo-marvin-49.md"
    tasks_path = Path(__file__).resolve().parents[1] / "docs" / "design" / "pipeline-g-eskayo-marvin-49-tasks.md"

    design_content = design_path.read_text()
    tasks_content = tasks_path.read_text()

    # Extract the PR closure method from both files (look for task 9)
    design_task_9 = design_content[design_content.find("9. Open the PR"):design_content.find("\n\n", design_content.find("9. Open the PR"))]
    tasks_task_9 = tasks_content[tasks_content.find("9. Open the PR"):tasks_content.find("\n\n", tasks_content.find("9. Open the PR"))]

    # Both should agree on "Part of #49" vs "Closes #49"
    design_says_part_of = "Part of #49" in design_task_9
    design_says_closes = "Closes #49" in design_task_9
    tasks_says_part_of = "Part of #49" in tasks_task_9
    tasks_says_closes = "Closes #49" in tasks_task_9

    # They must be consistent
    assert design_says_part_of == tasks_says_part_of, \
        "design.md and tasks.md must agree on whether to use 'Part of #49'"
    assert design_says_closes == tasks_says_closes, \
        "design.md and tasks.md must agree on whether to use 'Closes #49'"
