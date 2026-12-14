"""Review findings on the local-model benchmark (marvin#1212), each tested so it can't come back.

No test here reaches a real engine, writes bench/RESULTS.md, or sleeps for real: engines are fakes, the result writer
is a recorder, and the memory gate's clock is injected.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(BENCH / "lib"))

import accuracy_gate  # noqa: E402
import arm_scheduler  # noqa: E402
import benchmark_orchestrator as bo  # noqa: E402
from tasks.fixtures import CLASSIFY_FIXTURE  # noqa: E402


# ── the prompt and the label ─────────────────────────────────────────────────────────────────────────────────────────

def test_the_prompt_asks_for_one_of_the_fixtures_labels():
    msgs = bo.classify_messages("what did we decide")
    system = msgs[0]["content"]
    assert msgs[0]["role"] == "system" and msgs[-1] == {"role": "user", "content": "what did we decide"}
    assert bo.LABELS == ["architecture", "coding", "recall", "research"]
    assert all(label in system for label in bo.LABELS) and "only" in system


@pytest.mark.parametrize("reply,label", [
    ("recall", "recall"), ("Recall.", "recall"), ("  RESEARCH\n", "research"), ("The intent is: coding", "coding"),
    ("architecture!", "architecture"),
    ("recall or research", "unknown"),        # names two: not a classification
    ("I think you're asking about memory", "unknown"), ("", "unknown"), (None, "unknown"),
    ("recalled", "unknown"),                   # whole words only
])
def test_the_label_is_read_out_of_a_chat_reply(reply, label):
    assert bo.extract_label(reply) == label


def test_the_sample_covers_every_label_not_just_the_first_rows():
    idx = bo.sample_indices()
    assert len(idx) == bo.SAMPLE_SIZE == len(set(idx))
    assert {CLASSIFY_FIXTURE[i][1] for i in idx} == set(bo.LABELS)
    assert {CLASSIFY_FIXTURE[i][1] for i in range(10)} == {"recall"}  # why: the first 10 rows are one label
    assert bo.sample_indices(4, 8) == [0, 2, 4, 6]
    assert bo.sample_indices(50, 3) == [0, 1, 2] and bo.sample_indices(0, 5) == [0]


# ── accuracy over the rows run, per model ────────────────────────────────────────────────────────────────────────────

def _run(arm, model, rows, task="classify", timed_out=False):
    return {"run": {"arm": arm, "model": model, "task_type": task, "memory_gate_timed_out": timed_out},
            "results": [{"input": i, "expected": e, "predicted": p,
                         "metrics": {"total_tokens": 20, "total_duration_ms": 1000, "time_to_first_token_ms": 50}}
                        for i, e, p in rows]}


def test_a_perfect_model_on_ten_rows_is_judged_on_those_ten_and_adopted():
    """Finding: predictions were spread over all 100 fixture rows, 90 never run became 'unknown', accuracy <= 10%."""
    rows = [(CLASSIFY_FIXTURE[i][0], CLASSIFY_FIXTURE[i][1], CLASSIFY_FIXTURE[i][1]) for i in bo.sample_indices()]
    r = bo.summarise_model("A", "qwen2.5:7b", [_run("A", "qwen2.5:7b", rows)], accuracy_gate.AccuracyGate())
    assert r.accuracy == 1.0 and r.adopted and r.model == "qwen2.5:7b" and r.arm == "A"
    assert r.tokens_per_second == 20.0 and r.ttft_p50_ms == 50 and r.num_runs == 1


def test_one_wrong_answer_in_ten_misses_the_95_bar():
    rows = [(f"in{i}", "recall", "recall" if i else "coding") for i in range(10)]
    r = bo.summarise_model("A", "m", [_run("A", "m", rows)], accuracy_gate.AccuracyGate())
    assert r.accuracy == 0.9 and not r.adopted and "90.0%" in r.reason


def test_each_model_gets_its_own_verdict(monkeypatch, tmp_path):
    """Finding: every model on an arm went into one dict keyed by input, so later models overwrote earlier ones."""
    good = {t: e for t, e in CLASSIFY_FIXTURE}

    class FakeWrapper:
        def __init__(self, client):
            pass

        def chat_completions(self, model, messages, request_id):
            text = messages[-1]["content"]
            reply = good[text] if model == "qwen2.5:14b" else "Sure! Happy to help with that."

            class M:
                response_text = reply

                def to_dict(self):
                    return {"total_tokens": 10, "total_duration_ms": 500}
            return M(), None

    written = {}

    class Writer:
        timestamp = "T"

        def write_raw_runs(self, arm, runs):
            written.setdefault("raw", []).append(arm)

        def write_summary_table(self, results):
            written["summary"] = results

        def generate_pr_description(self, results):
            return ""

    monkeypatch.setattr(bo, "MetricsWrapper", FakeWrapper)
    monkeypatch.setattr(bo, "V1Client", lambda url: None)
    monkeypatch.setattr(bo, "ResultWriter", Writer)
    arm = arm_scheduler.ArmConfig(name="A", engine="ollama", base_url="", models=["qwen2.5:3b", "qwen2.5:14b"])
    monkeypatch.setattr(bo, "build_default_arms", lambda: [arm])
    orch = bo.BenchmarkOrchestrator.__new__(bo.BenchmarkOrchestrator)
    orch.machine_type = "local"
    monkeypatch.setattr(orch, "verify_provisioning", lambda: {"ollama": True})
    monkeypatch.setattr(orch, "memory_gate", lambda: (None, "test"))
    out = orch.run_full_benchmark()
    by_model = {r["model"]: r for r in out["results"]}
    assert set(by_model) == {"qwen2.5:3b", "qwen2.5:14b"}
    assert by_model["qwen2.5:14b"]["accuracy"] == 1.0 and by_model["qwen2.5:14b"]["adopted"]
    assert by_model["qwen2.5:3b"]["accuracy"] == 0.0 and not by_model["qwen2.5:3b"]["adopted"]
    assert out["memory_gate"] == "test" and len(written["summary"]) == 2


def test_a_run_after_a_memory_gate_timeout_is_never_adopted():
    rows = [(f"in{i}", "recall", "recall") for i in range(10)]
    r = bo.summarise_model("A", "m", [_run("A", "m", rows, timed_out=True)], accuracy_gate.AccuracyGate())
    assert r.accuracy == 1.0 and not r.adopted
    assert r.errors == ["memory gate timed out before 1 run(s): results may be contaminated"]
    assert "memory gate timed out" in r.reason


def test_an_embed_only_model_has_no_accuracy_and_is_not_adopted_by_default():
    r = bo.summarise_model("A", "nomic", [{"run": {"arm": "A", "model": "nomic", "task_type": "embed"},
                                            "results": [{"input": "x", "metrics": {}}]}], accuracy_gate.AccuracyGate())
    assert r.accuracy is None and not r.adopted and r.tokens_per_second == "unknown"


# ── the machine under test ───────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("machine,env,host", [("mini", "BENCH_MINI_HOST", "m.lan"), ("box", "BENCH_BOX_HOST", "b.lan")])
def test_every_engine_on_a_remote_machine_is_on_that_machine(monkeypatch, machine, env, host):
    """Finding: on mini only llama, on box only ollama went remote; the rest silently benchmarked localhost."""
    monkeypatch.setenv(env, host)
    o = bo.BenchmarkOrchestrator.__new__(bo.BenchmarkOrchestrator)
    o.machine_type = machine
    assert o._get_base_url("ollama") == f"http://{host}:11434"
    assert o._get_base_url("vllm-metal") == f"http://{host}:8000"
    assert o._get_base_url("llama-server") == f"http://{host}:8080"


def test_remote_hosts_have_defaults_and_local_stays_local(monkeypatch):
    monkeypatch.delenv("BENCH_MINI_HOST", raising=False)
    o = bo.BenchmarkOrchestrator.__new__(bo.BenchmarkOrchestrator)
    o.machine_type = "mini"
    assert o._get_base_url("vllm") == "http://mini.local:8000"
    o.machine_type = "local"
    assert [o._get_base_url(e) for e in ("ollama", "vllm-metal", "llama-server")] == [
        "http://localhost:11434", "http://localhost:8000", "http://localhost:8080"]


@pytest.mark.parametrize("machine", ["mini", "box"])
def test_a_remote_machine_gets_no_local_memory_reading_as_its_gate(machine):
    """Finding: test_slot.free_memory() read this machine's memory and called it the remote's."""
    o = bo.BenchmarkOrchestrator.__new__(bo.BenchmarkOrchestrator)
    o.machine_type = machine
    gate, note = o.memory_gate()
    assert gate is None and note.startswith("not applied") and machine in note


# ── the memory gate's wait ───────────────────────────────────────────────────────────────────────────────────────────

class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def test_the_wait_returns_true_as_soon_as_memory_is_free():
    calls = iter([False, False, True])
    s = arm_scheduler.ArmScheduler([], memory_gate_fn=lambda: next(calls))
    clock = _Clock()
    assert s._wait_for_memory("A", "m", timeout=60, clock=clock, sleep=clock.sleep) is True
    assert clock.t == pytest.approx(0.2)


def test_a_timed_out_wait_is_logged_and_reported(capsys):
    """Finding: after 60 s the loop broke silently and the run went ahead unmarked."""
    s = arm_scheduler.ArmScheduler([], memory_gate_fn=lambda: False)
    clock = _Clock()
    assert s._wait_for_memory("B", "qwen", timeout=1, clock=clock, sleep=clock.sleep) is False
    assert 1.0 <= clock.t < 1.15  # gave up at the timeout, not before and not long after
    assert "still short after 1s before arm B qwen" in capsys.readouterr().err


def test_the_default_wait_is_60_seconds(capsys):
    s = arm_scheduler.ArmScheduler([], memory_gate_fn=lambda: False)
    clock = _Clock()
    assert s._wait_for_memory("A", "m", clock=clock, sleep=clock.sleep) is False
    assert 60 <= clock.t < 60.15 and arm_scheduler.MEMORY_GATE_TIMEOUT_S == 60


def test_runs_carry_the_timeout_mark(monkeypatch):
    arm = arm_scheduler.ArmConfig(name="A", engine="ollama", base_url="", models=["chat", "nomic-embed-text"])
    s = arm_scheduler.ArmScheduler([arm], repeats=1, concurrency_levels=[1])
    answers = iter([False, True])
    monkeypatch.setattr(s, "_wait_for_memory", lambda a, m: next(answers))
    runs = list(s.generate_runs())
    assert [(r.task_type, r.model, r.memory_gate_timed_out) for r in runs] == [
        ("classify", "chat", True), ("embed", "nomic-embed-text", False)]


def test_vllm_and_llama_server_arms_ask_for_names_those_engines_serve():
    """Finding: Arms B and C used Ollama tags (qwen2.5:3b); vLLM serves Hugging Face names, so every request 404'd."""
    arms = {a.name: a for a in arm_scheduler.build_default_arms()}
    assert arms["B"].models == ["Qwen/Qwen2.5-3B-Instruct", "Qwen/Qwen2.5-7B-Instruct"]
    assert arms["C"].models == ["qwen2.5-3b-q4_k_m"] and arms["C"].max_concurrency == 1
    assert not any(":" in m for a in ("B", "C") for m in arms[a].models)
    guide = (BENCH.parent / "docs/guides/provisioning-local-benchmark.md").read_text()
    assert "--model Qwen/Qwen2.5-3B-Instruct" in guide and "--alias qwen2.5-3b-q4_k_m" in guide


def test_estimated_run_count_follows_the_concurrency_levels():
    assert arm_scheduler.ArmScheduler([], repeats=3, concurrency_levels=[1, 4]).estimated_run_count(4) == 48
    assert arm_scheduler.ArmScheduler([], repeats=2, concurrency_levels=[1]).estimated_run_count(3) == 12


# ── the accuracy gate's other branches ───────────────────────────────────────────────────────────────────────────────

def test_case_flips_against_a_baseline_fail_the_gate():
    gate = accuracy_gate.AccuracyGate(min_overall_accuracy=0.0)
    now = [("a", "recall"), ("b", "coding")]
    r = gate.evaluate_classification("m", now, now, baseline_results=[("a", "recall"), ("b", "research")])
    assert not r.passed and r.details["case_flips"] == [("b", "research", "coding")]
    same = gate.evaluate_classification("m", now, now, baseline_results=list(now))
    assert same.passed and same.details["case_flips"] == []


def test_a_baseline_of_another_length_is_reported_not_compared():
    gate = accuracy_gate.AccuracyGate(min_overall_accuracy=0.0)
    now = [("a", "recall")]
    r = gate.evaluate_classification("m", now, now, baseline_results=[("a", "x"), ("b", "y")])
    assert r.passed and "case_flips" not in r.details
    assert any("baseline has 2 results, current has 1" in e for e in r.errors)


def test_the_holdout_note_says_whether_a_holdout_exists(monkeypatch):
    gate = accuracy_gate.AccuracyGate(min_overall_accuracy=0.0)
    monkeypatch.setattr(accuracy_gate, "HOLDOUT_FIXTURE", [("x", "recall")])
    assert any("requires model classifier function" in e for e in gate.evaluate_classification("m", [("a", "r")]).errors)
    monkeypatch.setattr(accuracy_gate, "HOLDOUT_FIXTURE", [])
    assert "No holdout fixture available" in gate.evaluate_classification("m", [("a", "r")]).errors


def test_no_embeddings_fail_the_embedding_gate():
    r = accuracy_gate.AccuracyGate().evaluate_embeddings("m", [])
    assert not r.passed and r.errors == ["No embeddings provided"]
    assert accuracy_gate.AccuracyGate().evaluate_embeddings("m", [[1.0, 0.0]]).passed
