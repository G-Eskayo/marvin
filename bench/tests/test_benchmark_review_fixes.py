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


# ── parsing, aggregation and reporting, on fakes (mutation coverage) ─────────────────────────────────────────────────

import io  # noqa: E402
import json  # noqa: E402

import metrics_wrapper  # noqa: E402
import result_writer  # noqa: E402
import v1_client  # noqa: E402


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_a_streamed_reply_is_read_chunk_by_chunk(monkeypatch):
    chunks = [{"choices": [{"delta": {"content": "rec"}}]}, {"choices": [{"delta": {"content": "all"}}]},
              {"choices": []}, {"choices": [{"delta": {"thinking": "hmm"}}]},
              {"usage": {"prompt_tokens": 7, "completion_tokens": 2, "total_tokens": 9}}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "not json\n" + "data: [DONE]\n"
    sent = {}

    def urlopen(req, timeout):
        sent["payload"] = json.loads(req.data)
        return _Resp(body.encode())
    monkeypatch.setattr(v1_client.urllib.request, "urlopen", urlopen)
    m = v1_client.V1Client("http://h/").chat_completions("qwen2.5:3b", [{"role": "user", "content": "x"}], request_id="r")
    assert m.response_text == "recall" and m.thinking_detected_in_response and not m.thinking_flag_set
    assert (m.input_tokens, m.output_tokens, m.total_tokens) == (7, 2, 9) and m.error is None
    assert m.time_to_first_token_ms is not None and sent["payload"]["stream"] is True
    assert sent["payload"]["stream_options"] == {"include_usage": True} and "thinking" not in sent["payload"]
    m3 = v1_client.V1Client("http://h").chat_completions("qwen3:8b", [])
    assert m3.thinking_flag_set and sent["payload"]["thinking"] == {"type": "disabled"}


def test_zero_token_counts_read_as_unknown_and_a_failed_stream_says_why(monkeypatch):
    monkeypatch.setattr(v1_client.urllib.request, "urlopen",
                        lambda req, timeout: _Resp(b'data: {"usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}\n'))
    m = v1_client.V1Client("http://h").chat_completions("m", [])
    assert (m.input_tokens, m.output_tokens, m.total_tokens) == ("unknown",) * 3 and m.response_text == ""

    def boom(req, timeout):
        raise OSError("connection refused")
    monkeypatch.setattr(v1_client.urllib.request, "urlopen", boom)
    assert v1_client.V1Client("http://h").chat_completions("m", []).error == "connection refused"


def test_embeddings_are_unwrapped_from_the_openai_shape(monkeypatch):
    c = v1_client.V1Client("http://h")
    monkeypatch.setattr(c, "_post_json", lambda *a, **k: {"data": [{"embedding": [1.0, 2.0]}, {"embedding": [3.0]}],
                                                           "usage": {"prompt_tokens": 4, "total_tokens": 4}})
    vecs, m = c.embeddings("e", "one text")
    assert vecs == [[1.0, 2.0], [3.0]] and m.input_tokens == 4 and m.total_tokens == 4 and m.error is None
    monkeypatch.setattr(c, "_post_json", lambda *a, **k: {"data": [[0.5]], "usage": {"prompt_tokens": 0, "total_tokens": 0}})
    vecs, m = c.embeddings("e", ["a"])
    assert vecs == [[0.5]] and m.input_tokens == "unknown" and m.total_tokens == "unknown"
    monkeypatch.setattr(c, "_post_json", lambda *a, **k: None)
    vecs, m = c.embeddings("e", ["a"])
    assert vecs == [] and m.error == "Embedding request failed"


class _FakeClient:
    def __init__(self, metrics):
        self.metrics = list(metrics)

    def chat_completions(self, model, messages, request_id, is_warm, **kw):
        m = self.metrics.pop(0)
        m.is_warm = is_warm
        return m

    def embeddings(self, model, input_texts, request_id, is_warm):
        m = self.metrics.pop(0)
        m.is_warm = is_warm
        return [[0.0]], m


def _m(rid, ttft=None, tokens=10, ms=1000.0, error=None):
    return v1_client.RequestMetrics(request_id=rid, model="m", total_duration_ms=ms, input_tokens=tokens,
                                    output_tokens=tokens, total_tokens=tokens, time_to_first_token_ms=ttft, error=error)


def test_batch_metrics_aggregate_one_models_requests(monkeypatch):
    w = metrics_wrapper.MetricsWrapper(_FakeClient([_m("1", 10), _m("2", 30, error="boom"), _m("3", 20)]))
    monkeypatch.setattr(w, "_sample_memory", lambda: None)
    assert w.get_batch_metrics("m") is None
    _, err1 = w.chat_completions("m", [], request_id="1")
    _, err2 = w.chat_completions("m", [], request_id="2")
    w.embeddings("m", ["x"], request_id="3")
    assert err1 == "" and err2 == "boom"
    b = w.get_batch_metrics("m")
    assert b.num_requests == 3 and b.cache_state == "mixed"  # first cold, then warm
    assert b.total_input_tokens == 30 and b.total_output_tokens == 30 and b.errors == ["boom"]
    assert (b.ttft_ms_min, b.ttft_ms_p50, b.ttft_ms_p95) == (10, 20, 30) and b.total_duration_ms == 3000.0
    assert set(w.requests_per_model) == {"m"} and len(w.requests_per_model["m"]) == 3


def test_one_ttft_gives_no_percentiles_and_all_warm_reads_warm(monkeypatch):
    w = metrics_wrapper.MetricsWrapper(_FakeClient([_m("1", 10)]))
    monkeypatch.setattr(w, "_sample_memory", lambda: None)
    w.model_cache_state["m"] = True
    w.chat_completions("m", [], request_id="1")
    b = w.get_batch_metrics("m")
    assert b.cache_state == "warm" and b.ttft_ms_min == 10 and b.ttft_ms_p50 is None and b.ttft_ms_p95 is None


def _result(arm, model, adopted, accuracy=0.97, reason="", errors=()):
    return result_writer.ArmResult(arm=arm, model=model, accuracy=accuracy, tokens_per_second=12.5, ttft_p50_ms=40.0,
                                   ttft_p95_ms=None, peak_rss_mb=900, max_compressed_mb=0, num_runs=1,
                                   errors=list(errors), adopted=adopted, reason=reason)


def test_the_summary_table_is_appended_with_one_row_per_model(tmp_path, monkeypatch):
    monkeypatch.setattr(result_writer, "ROOT", tmp_path)
    w = result_writer.ResultWriter(tmp_path / "results")
    w.write_summary_table([_result("A", "qwen2.5:14b", True), _result("A", "qwen2.5:3b", False, None, "too low")])
    text = (tmp_path / "RESULTS.md").read_text()
    assert text.startswith("# MARVIN Benchmark Results")
    assert "| A | qwen2.5:14b | 97% | 12.5 | 40ms | N/A | 900MB | ✅ Adopted |" in text
    assert "| A | qwen2.5:3b | N/A | 12.5 | 40ms | N/A | 900MB | ❌ Skipped: too low |" in text
    w.write_summary_table([_result("B", "x", True)])
    again = (tmp_path / "RESULTS.md").read_text()
    assert again.startswith(text) and again.count("# MARVIN Benchmark Results") == 1 and "| B | x |" in again


def test_raw_runs_land_in_the_results_folder(tmp_path):
    w = result_writer.ResultWriter(tmp_path / "results")
    path = w.write_raw_runs("A", [{"x": 1}])
    assert path.parent == tmp_path / "results" and json.loads(path.read_text())["runs"] == [{"x": 1}]


def test_the_pr_description_names_adopted_and_rejected_models():
    w = result_writer.ResultWriter.__new__(result_writer.ResultWriter)
    w.timestamp = "T"
    one = w.generate_pr_description([_result("A", "14b", True), _result("B", "3b", False, reason="low", errors=["e1"])])
    assert "#### ✅ Adopted Engines" in one and "- **Arm A** (14b)" in one and "Accuracy: 97%" in one
    assert "#### ❌ Rejected Engines" in one and "- **Arm B** (3b): low" in one and "  - e1" in one
    assert "Use **Arm A** as default." in one
    two = w.generate_pr_description([_result("A", "14b", True), _result("C", "q", True)])
    assert "Multiple arms passed" in two and "Rejected" not in two
    none = w.generate_pr_description([_result("B", "3b", False, reason="low")])
    assert "Adopted Engines" not in none and "All arms failed accuracy gate" in none


def test_no_engine_up_ends_the_run_with_the_checks():
    o = bo.BenchmarkOrchestrator.__new__(bo.BenchmarkOrchestrator)
    o.machine_type = "local"
    o.verify_provisioning = lambda: {"ollama": False, "vllm-metal": False}
    assert o.run_full_benchmark() == {"error": "no_engines_available", "checks": {"ollama": False, "vllm-metal": False}}


def test_throughput_needs_a_duration_and_p95_needs_twenty_ttfts():
    rows = [{"run": {"arm": "A", "model": "m", "task_type": "embed"},
             "results": [{"input": "x", "metrics": {"total_tokens": 10}}]}]
    assert bo.summarise_model("A", "m", rows, accuracy_gate.AccuracyGate()).tokens_per_second == "unknown"
    many = [{"run": {"arm": "A", "model": "m", "task_type": "embed"},
             "results": [{"input": str(i), "metrics": {"time_to_first_token_ms": i + 1}} for i in range(20)]}]
    r = bo.summarise_model("A", "m", many, accuracy_gate.AccuracyGate())
    assert r.ttft_p50_ms == 11 and r.ttft_p95_ms == 20
    r19 = bo.summarise_model("A", "m", [{"run": many[0]["run"], "results": many[0]["results"][:19]}], accuracy_gate.AccuracyGate())
    assert r19.ttft_p95_ms is None


def test_embedding_consistency_below_the_bar_fails():
    gate = accuracy_gate.AccuracyGate()
    same = gate.evaluate_embeddings("m", [[1.0, 0.0]], [[1.0, 0.0]])
    assert same.passed and same.embedding_consistency == pytest.approx(1.0)
    off = gate.evaluate_embeddings("m", [[1.0, 0.0]], [[0.0, 1.0]])
    assert not off.passed and off.embedding_consistency == pytest.approx(0.0, abs=1e-6)
    assert "Mean consistency" in off.errors[0]


def test_the_embed_task_returns_each_texts_vector(monkeypatch):
    class W:
        def __init__(self, client):
            pass

        def embeddings(self, model, input_texts, request_id):
            return [[float(len(input_texts[0]))]], v1_client.RequestMetrics(request_id=request_id, model=model,
                                                                             total_duration_ms=1.0)
    monkeypatch.setattr(bo, "MetricsWrapper", W)
    monkeypatch.setattr(bo, "V1Client", lambda url: None)
    o = bo.BenchmarkOrchestrator.__new__(bo.BenchmarkOrchestrator)
    out = o.run_embed_task("e", "http://h", [0, 1])
    assert len(out) == 2 and all(r["embedding"] == [float(len(r["input"]))] for r in out)
    assert {r["metrics"]["request_id"] for r in out} == {"e-embed-0", "e-embed-1"}


def test_a_single_embedding_is_unwrapped_too(monkeypatch):
    c = v1_client.V1Client("http://h")
    assert c.timeout == 300.0 and v1_client.RequestMetrics("r", "m", 1.0).thinking_detected_in_response is False
    monkeypatch.setattr(c, "_post_json", lambda *a, **k: {"data": [{"embedding": [9.0]}]})
    assert c.embeddings("e", "x")[0] == [[9.0]]


def test_two_ttfts_are_enough_for_percentiles(monkeypatch):
    w = metrics_wrapper.MetricsWrapper(_FakeClient([_m("1", 10), _m("2", 30)]))
    monkeypatch.setattr(w, "_sample_memory", lambda: None)
    w.chat_completions("m", [], request_id="1")
    w.chat_completions("m", [], request_id="2")
    b = w.get_batch_metrics("m")
    assert (b.ttft_ms_p50, b.ttft_ms_p95) == (30, 30)


def test_a_second_writer_on_the_same_folder_is_fine_and_arms_default_to_four_slots(tmp_path):
    result_writer.ResultWriter(tmp_path / "r")
    result_writer.ResultWriter(tmp_path / "r")
    assert arm_scheduler.ArmConfig(name="A", engine="ollama", base_url="", models=[]).max_concurrency == 4


@pytest.mark.skipif(not Path("/proc/self/status").exists(), reason="Linux memory path")
def test_linux_memory_samples_have_no_compressed_figure():
    w = metrics_wrapper.MetricsWrapper(None)
    w._sample_memory()
    assert w.memory_samples[-1].compressed_mb == 0 and w.memory_samples[-1].timestamp_ms > 1e12
