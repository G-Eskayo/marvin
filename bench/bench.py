#!/usr/bin/env python3
"""marvin-bench — compare base Claude Code (clean profile) vs the MARVIN-
optimized setup on the same tasks.

Usage:
    python3 bench.py tasks/task-002-recall          # one task, both profiles
    python3 bench.py tasks/*                          # whole suite
    python3 bench.py tasks/task-002-recall --profiles clean    # one profile
    python3 bench.py tasks/* --repeat 5             # 5 runs each; reports mean ± σ
    python3 bench.py tasks/* --judge                # LLM-judge semantic grading
    python3 bench.py tasks/* --repeat 3 --judge     # both
    python3 bench.py tasks/* --model claude-haiku-4-5-20251001  # swap model
    python3 bench.py tasks/* --model claude-haiku-4-5-20251001 --profiles clean,marvin
    python3 bench.py tasks/task-002-recall --runner ollama --ollama-model qwen2.5:7b
    python3 bench.py tasks/task-002-recall --runner ollama --ollama-model qwen2.5:7b --profiles clean,marvin --judge

Each task runs identically through every profile; results land in results/ and a
comparison table prints to stdout. Run profiles/setup.sh first.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shutil
import statistics as _stat
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))
sys.path.insert(0, str(ROOT / "lib"))
from score import parse_stream, score_correctness  # noqa: E402
from memory_rag import query_memory  # noqa: E402
import model_registry  # noqa: E402
import machine_resources  # noqa: E402
try:
    import dispatch_concurrency  # noqa: E402
except ImportError:
    dispatch_concurrency = None

PROFILES = {
    "clean":  ROOT / "profiles" / "clean",           # base Claude Code (control)
    "marvin": ROOT / "profiles" / "marvin",          # symlink overlay of ~/.claude (rich)
    "lean":   ROOT / "profiles" / "lean",            # symlink overlay of ~/.claude-lean (no memory overhead)
}

# Where a run's working folder lives (PR #1125, decision bench-folders). Under Claude Code 2.1.318, plain Claude
# Code's system prompt embeds an auto-memory path derived from the folder, so a fresh temp folder per run made it
# rewrite its whole prompt every run and flattered MARVIN. "stable" gives each (task, cell) one folder, emptied
# between runs, like a person working in one repo; "fresh" is the old one-temp-folder-per-run (Run 31 and before).
# Same temp area as before, so the folder is still outside home and only the profile decides what is loaded.
WORK_ROOT = Path(tempfile.gettempdir()) / "marvin-bench-work"
WORKDIR_MODES = ("stable", "fresh")


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", str(part)).strip(".") or "_"


def project_slug(folder: Path) -> str:
    """Claude Code's name for a folder under <config>/projects/: every non-alphanumeric character is a '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def _empty(folder: Path) -> None:
    for child in folder.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def prepare_workdir(task: dict, profile: str, model: str | None, prompt_prefix: str, mode: str = "stable",
                    config_dir: Path | None = None) -> tuple[Path, bool]:
    """(folder, cleanup) for one run. fs tasks and qa tasks with "cwd": "tmp" get a bench folder holding only the
    task's files; other qa tasks run in their fixed folder, untouched (cleanup False)."""
    is_fs = task.get("type") == "fs"
    if not (is_fs or task.get("cwd") == "tmp"):
        return Path(task.get("cwd", str(Path.home()))).expanduser(), False
    if mode == "fresh":
        workdir = Path(tempfile.mkdtemp(prefix=f"mb-{_safe(task['id'])}-{_safe(profile)}-"))
    elif mode == "stable":
        root = Path(WORK_ROOT).resolve()
        home = Path.home().resolve()
        if root == home or root in home.parents:
            raise ValueError(f"bench work root {root} is the home folder or above it")
        cell = [task["id"], profile, model or "default"]
        if prompt_prefix:
            import hashlib
            cell.append(hashlib.sha256(prompt_prefix.encode()).hexdigest()[:8])
        workdir = root / "--".join(_safe(c) for c in cell)
        if workdir.parent != root:
            raise ValueError(f"bench folder {workdir} escapes {root}")
        workdir.mkdir(parents=True, exist_ok=True)
        _empty(workdir)
        # The folder is stable, so its auto memory would carry one run's notes into the next. Transcripts stay.
        if config_dir is not None:
            shutil.rmtree(Path(config_dir) / "projects" / project_slug(workdir.resolve()) / "memory",
                          ignore_errors=True)
    else:
        raise ValueError(f"unknown workdir mode {mode!r}; choose from {WORKDIR_MODES}")
    if is_fs and (task["dir"] / "files").exists():
        shutil.copytree(task["dir"] / "files", workdir, dirs_exist_ok=True)
    return workdir, True


def finish_workdir(workdir: Path, mode: str) -> None:
    """After a run: a fresh folder is removed, a stable one emptied (its path is what keeps the cache warm)."""
    if mode == "fresh":
        shutil.rmtree(workdir, ignore_errors=True)
    elif workdir.is_dir():
        _empty(workdir)


# Substrings that mean "this run never actually attempted the task" — an
# account-level rate/session limit or a stale credential, not a real
# correctness failure. Runs matching these must never be scored as 0.00; they
# get flagged as infra errors and excluded from the correctness aggregate so a
# quota outage can't masquerade as a MARVIN-vs-clean finding.
INFRA_ERROR_MARKERS = (
    "hit your session limit",
    "not logged in",
    "please run /login",
)


def _is_infra_error(result_text: str) -> bool:
    t = (result_text or "").lower()
    return any(m in t for m in INFRA_ERROR_MARKERS)

OLLAMA_BASE = "http://localhost:11434"


def _load_marvin_context() -> str:
    """Load MEMORY.md + all linked memory files for Ollama context injection.

    Scans ~/.claude/projects/ for the first MEMORY.md found. Loads the index
    and all .md files it links to (via markdown link syntax).
    Returns empty string if no memory dir found.
    """
    projects_dir = Path.home() / ".claude" / "projects"
    memory_index: Path | None = None
    if projects_dir.exists():
        for candidate in sorted(projects_dir.rglob("MEMORY.md")):
            memory_index = candidate
            break
    if not memory_index or not memory_index.exists():
        return ""

    memory_dir = memory_index.parent
    index_text = memory_index.read_text()
    parts = ["# MARVIN Memory — injected context\n\n" + index_text]

    for m in re.finditer(r'\[.*?\]\((\S+\.md)\)', index_text):
        fpath = memory_dir / m.group(1)
        if fpath.exists():
            try:
                parts.append(f"## {m.group(1)}\n\n{fpath.read_text()}")
            except OSError:
                pass

    return "\n\n---\n\n".join(parts)


def _check_quota() -> dict | None:
    """One cheap claude -p call to read the account's current rate_limit_info
    off the stream-json output. Returns None if it couldn't be determined
    (treated as 'proceed, unknown' rather than blocking)."""
    # Run under the clean profile when it exists: the live profile's session hooks
    # can push this past the timeout (marvin#645 saw it return None every time).
    env = dict(os.environ)
    if PROFILES["clean"].exists():
        env["CLAUDE_CONFIG_DIR"] = str(PROFILES["clean"])
        for k in list(env):
            if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT"):
                env.pop(k, None)
    try:
        proc = subprocess.run(
            ["claude", "-p", "ok", "--output-format", "stream-json", "--verbose",
             "--permission-mode", "bypassPermissions"],
            capture_output=True, text=True, timeout=60, env=env,
        )
    except Exception:
        return None
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line.startswith('{"type":"rate_limit_event"'):
            continue
        try:
            return json.loads(line).get("rate_limit_info")
        except Exception:
            continue
    return None


def _usage_over(quota: dict | None, limit: float) -> str | None:
    """Return a reason string when the plan's five-hour or seven-day usage is above
    `limit` (a fraction), else None. Unknown usage never stops the sweep."""
    if not quota:
        return None
    if quota.get("status") not in (None, "allowed"):
        return f"plan limit reached ({quota.get('rateLimitType')})"
    for name, win in (quota.get("unifiedWindows") or {}).items():
        u = win.get("utilization")
        if u is not None and u > limit:
            return f"{name} usage {u:.0%} > {limit:.0%}"
    return None


def _ollama_available(model: str) -> tuple[bool, str]:
    """Return (ok, error_message). Checks server is up and model is pulled."""
    try:
        with urllib.request.urlopen(f"{OLLAMA_BASE}/api/tags", timeout=5) as resp:
            data = json.loads(resp.read())
    except Exception as exc:
        return False, f"Ollama server not responding ({exc}). Start with: ollama serve"
    available = [m["name"] for m in data.get("models", [])]
    if not model_registry.model_present(available, model):
        return False, (f"Model '{model}' not found. Available: {available}\n"
                       f"Pull with: ollama pull {model}")
    return True, ""


def run_once_ollama(task: dict, profile: str, ollama_model: str,
                    context_mode: str = "full") -> dict | None:
    """Run a QA task against a local Ollama model via /api/chat.

    profile=clean  → no context injection (control)
    profile=marvin → context injection, mode controlled by context_mode:
                       "full" — dump all MEMORY.md + linked files (~4000 tok)
                       "rag"  — top-3 semantically relevant passages (~300 tok)
    profile=lean   → same as clean (lean's value is CLAUDE.md, irrelevant here)

    Returns None for fs tasks (tool use not supported).
    """
    if task.get("type") == "fs":
        return None  # caller prints skip

    system_content = ""
    if profile == "marvin":
        system_content = (query_memory(task["prompt"], n_results=3) if context_mode == "rag"
                          else _load_marvin_context())

    messages: list[dict] = []
    if system_content:
        messages.append({"role": "system", "content": system_content})
    messages.append({"role": "user", "content": task["prompt"]})

    payload = json.dumps({
        "model": ollama_model,
        "messages": messages,
        "stream": False,
        "options": {"temperature": 0},
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_BASE}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    base = {"profile": profile, "model": ollama_model, "runner": "ollama",
            "cost_usd": 0.0, "num_turns": 1, "tool_calls": 0}
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=task.get("timeout", 300)) as resp:
            data = json.loads(resp.read())
    except Exception as exc:
        return {**base, "result_text": "", "spawn_error": str(exc),
                "wall_s": round(time.time() - t0, 1), "total_tokens": 0,
                "correctness": {"score": 0.0}}
    wall = time.time() - t0

    result_text = (data.get("message") or {}).get("content", "")
    prompt_tokens = data.get("prompt_eval_count", 0)
    gen_tokens = data.get("eval_count", 0)
    eval_duration_ns = data.get("eval_duration")  # nanoseconds, None if not present
    prompt_eval_duration_ns = data.get("prompt_eval_duration")  # nanoseconds
    load_duration_ns = data.get("load_duration")  # nanoseconds

    return {
        **base,
        "result_text":   result_text,
        "wall_s":        round(wall, 1),
        "total_tokens":  prompt_tokens + gen_tokens,
        "correctness":    score_correctness(task, result_text, None),
        "context_mode":   context_mode if profile == "marvin" else "none",
        "_prompt_tokens": prompt_tokens,
        "_gen_tokens":    gen_tokens,
        "_eval_duration_ns": eval_duration_ns,
        "_prompt_eval_duration_ns": prompt_eval_duration_ns,
        "_load_duration_ns": load_duration_ns,
    }


def ollama_speed_stats(result: dict) -> dict:
    """Compute throughput and latency metrics from an Ollama run_once_ollama result.

    Returns a dict with:
    - 'gen_tok_per_s': float or str "unmeasurable"
    - 'prompt_tok_per_s': float or str "unmeasurable"
    - 'ttft_ms': float (time-to-first-token in milliseconds) or str "unmeasurable"
    - 'missing_fields': list of which fields were missing/zero

    Takes into account cold-start (load_duration) vs warm prompt (prompt_eval_duration).
    TTFT = load_duration + prompt_eval_duration + time for first generation token.
    """
    missing = []
    gen_tok_s = None
    prompt_tok_s = None
    ttft_ms = None

    # Generation speed: eval_count / (eval_duration / 1e9)
    eval_dur_ns = result.get("_eval_duration_ns")
    gen_tokens = result.get("_gen_tokens", 0)
    if eval_dur_ns is None:
        missing.append("eval_duration")
    elif eval_dur_ns == 0:
        missing.append("eval_duration_zero")
    elif gen_tokens == 0:
        missing.append("gen_tokens_zero")
    else:
        gen_tok_s = gen_tokens / (eval_dur_ns / 1e9)

    # Prompt speed: prompt_eval_count / (prompt_eval_duration / 1e9)
    prompt_dur_ns = result.get("_prompt_eval_duration_ns")
    prompt_tokens = result.get("_prompt_tokens", 0)
    if prompt_dur_ns is None:
        missing.append("prompt_eval_duration")
    elif prompt_dur_ns == 0:
        missing.append("prompt_eval_duration_zero")
    elif prompt_tokens == 0:
        missing.append("prompt_tokens_zero")
    else:
        prompt_tok_s = prompt_tokens / (prompt_dur_ns / 1e9)

    # TTFT: load_duration + prompt_eval_duration + time for first token
    # On cold start: load_duration + prompt_eval_duration + (eval_duration / gen_tokens)
    # On warm start (cached prompt): prompt_eval_duration + (eval_duration / gen_tokens)
    load_dur_ns = result.get("_load_duration_ns")
    ttft_components = []
    if load_dur_ns and load_dur_ns > 0:
        ttft_components.append(load_dur_ns)
    if prompt_dur_ns and prompt_dur_ns > 0:
        ttft_components.append(prompt_dur_ns)
    # Add time for first generation token (1 token at gen_tok_per_s rate)
    if eval_dur_ns and eval_dur_ns > 0 and gen_tokens > 0:
        first_token_ns = eval_dur_ns / gen_tokens
        ttft_components.append(first_token_ns)

    if ttft_components:
        ttft_ns = sum(ttft_components)
        ttft_ms = ttft_ns / 1e6
    else:
        missing.append("ttft_calculation")

    return {
        "gen_tok_per_s": gen_tok_s if gen_tok_s is not None else "unmeasurable",
        "prompt_tok_per_s": prompt_tok_s if prompt_tok_s is not None else "unmeasurable",
        "ttft_ms": ttft_ms if ttft_ms is not None else "unmeasurable",
        "missing_fields": missing,
    }


def measurement_row(result: dict, base_url: str = "http://localhost:11434") -> dict:
    """Augment an Ollama run result with memory usage, machine resources, and concurrent-load tag.

    Calls /api/ps to get model VRAM, machine_resources.sample_now() for swap/CPU,
    and dispatch_concurrency's running-task records for concurrent-load tagging.

    Returns the result dict with new keys:
    - 'model_vram_mb': int or None
    - 'swap_pct': float or None
    - 'cpu_pct': float or None
    - 'concurrent_load': bool (True if other tasks running)
    - 'pass': bool (True if gen_tok/s ≥ 12 and no elevated swap)
    """
    # Get model VRAM from /api/ps
    try:
        url = f"{base_url}/api/ps"
        with urllib.request.urlopen(url, timeout=5) as resp:
            ps_data = json.loads(resp.read())
            loaded = ps_data.get("models", [])
            model_name = result.get("model")
            vram_bytes = None
            for m in loaded:
                if m.get("name") == model_name:
                    vram_bytes = m.get("size_vram")
                    break
            result["model_vram_mb"] = round(vram_bytes / 10**6) if vram_bytes else None
    except Exception:
        result["model_vram_mb"] = None

    # Get machine resources
    try:
        resources = machine_resources.sample_now()
        result["swap_pct"] = resources.get("swap_pct")
        result["cpu_pct"] = resources.get("cpu_pct")
    except Exception:
        result["swap_pct"] = None
        result["cpu_pct"] = None

    # Check for concurrent tasks
    concurrent_load = False
    try:
        if dispatch_concurrency:
            dc = dispatch_concurrency.load()
            # Check if any other tasks are running in the queue/slots
            running_tasks = dc.get("running_tasks", [])
            # If more than just the current task is running, we have concurrent load
            concurrent_load = len(running_tasks) > 1
        else:
            concurrent_load = False
    except Exception:
        concurrent_load = False
    result["concurrent_load"] = concurrent_load

    # Compute pass/fail based on speed and resources
    speed_stats = ollama_speed_stats(result)
    gen_tok_s = speed_stats.get("gen_tok_per_s")
    swap_pct = result.get("swap_pct")

    # Pass if generation is ≥12 tok/s and swap is not elevated (< 50%)
    passes_speed = isinstance(gen_tok_s, (int, float)) and gen_tok_s >= 12
    passes_resources = swap_pct is None or swap_pct < 50
    result["pass"] = passes_speed and passes_resources

    return result


def load_task(task_dir: Path) -> dict:
    cfg = json.loads((task_dir / "task.json").read_text())
    cfg["dir"] = task_dir
    cfg["prompt"] = (task_dir / cfg.get("prompt_file", "prompt.md")).read_text()
    return cfg


def run_hidden_check(task: dict, workdir: Path) -> dict | None:
    """Run a task's hidden tests against the agent's finished workdir (marvin#645).

    task.json's "check": {"files": "check"} names a folder of pytest files kept out of
    files/, so the agent never sees them. They are copied in after the run and run with
    pytest; the result says whether the code really works, not just whether an expected
    string appears. Returns None for tasks with no check.
    """
    spec = task.get("check")
    if not spec:
        return None
    src = Path(task["dir"]) / spec.get("files", "check")
    names = []
    for p in sorted(src.glob("*.py")):
        shutil.copy2(p, workdir / p.name)
        names.append(p.name)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *names],
            cwd=workdir, capture_output=True, text=True, timeout=spec.get("timeout", 120),
        )
        out, ok = proc.stdout + proc.stderr, proc.returncode == 0
    except subprocess.TimeoutExpired:
        out, ok = "hidden check timed out", False
    return {"pass": ok, "output": out[-1500:]}


def run_once(task: dict, profile: str, capture_snapshot: bool = False, model: str | None = None,
             prompt_prefix: str = "", workdir_mode: str = "stable") -> dict:
    config_dir = PROFILES[profile]
    is_fs = task.get("type") == "fs"

    # fs tasks get an isolated temp workdir; qa/recall tasks run in a fixed cwd
    # (default: home) so the project-scoped memory layer engages for the marvin
    # profile.
    # WARNING (marvin#645): with cwd = home, Claude Code reads ~/.claude/CLAUDE.md and
    # ~/.claude/settings.json as the *project's* files, so even the clean profile gets
    # MARVIN's instructions and hooks; cwd = ~/.agents loads the repo's CLAUDE.md and
    # skills. A qa task that compares profiles should set "cwd": "tmp" — a fresh empty
    # folder outside home, so only the profile decides what is loaded. Which bench folder: see WORK_ROOT.
    workdir, cleanup = prepare_workdir(task, profile, model, prompt_prefix, workdir_mode, config_dir=config_dir)

    cmd = ["claude", "-p", prompt_prefix + task["prompt"],
           "--output-format", "stream-json", "--verbose"]
    if model:
        cmd += ["--model", model]
    if is_fs:
        cmd += ["--permission-mode", "bypassPermissions"]
    # Tasks that need file-read blocking to actually hold (memory-only
    # discriminators — the answer must ONLY be reachable via a skill/tool, not
    # disk) can set task.json's "disallow_tools". A prose "don't read files"
    # instruction in the prompt is not enforceable — Read isn't gated by the
    # Bash permission system and a model can use it anyway. See
    # marvin-bench-harness memory / task-014's compromise, Run 15.
    if task.get("disallow_tools"):
        cmd += ["--disallowedTools", ",".join(task["disallow_tools"])]

    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(config_dir)}
    # strip inherited Claude Code session vars so the child starts clean
    for k in list(env):
        if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT"):
            env.pop(k, None)

    t0 = time.time()
    try:
        proc = subprocess.run(cmd, cwd=workdir, env=env,
                              capture_output=True, text=True, timeout=task.get("timeout", 600))
    except subprocess.TimeoutExpired as exc:
        # A run that never finishes is a failed run, not a crash of the whole sweep.
        out = exc.stdout.decode(errors="ignore") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        proc = subprocess.CompletedProcess(cmd, 124, out, "timed out")
    wall = time.time() - t0

    parsed = parse_stream(proc.stdout)
    parsed["wall_s"] = round(wall, 1)
    parsed["infra_error"] = _is_infra_error(parsed.get("result_text"))
    parsed["correctness"] = (
        {"score": None, "matched": [], "missed": []} if parsed["infra_error"]
        else score_correctness(task, parsed["result_text"], workdir if is_fs else None)
    )
    parsed["profile"] = profile
    parsed["model"] = model or "default"
    parsed["workdir_mode"] = workdir_mode
    if proc.returncode != 0 and not parsed.get("result_text"):
        parsed["spawn_error"] = proc.stderr[-500:]

    if cleanup:
        if capture_snapshot:
            # capture .py files before cleanup so LLM judge can read them
            parts = []
            for p in sorted(workdir.rglob("*.py")):
                if p.stat().st_size < 30_000:
                    try:
                        parts.append(f"--- {p.name} ---\n{p.read_text(errors='ignore')}")
                    except OSError:
                        pass
            parsed["workdir_snapshot"] = "\n".join(parts)
        if not parsed["infra_error"]:
            check = run_hidden_check(task, workdir)
            if check is not None:
                parsed["check"] = check
        finish_workdir(workdir, workdir_mode)

    return parsed


def judge_run(task: dict, run: dict) -> dict:
    """Call claude as an LLM judge to semantically grade a completed run.
    Pinned to the `clean` profile's CLAUDE_CONFIG_DIR AND given zero tools
    (`--tools ""`) so the judge has no skills/memory/tools of its own — it
    grades strictly from the task prompt and the candidate's transcribed
    response, never its own environment.
    (Previously ran under the live default profile, which let the judge's own
    tool/skill list leak into its rationale — e.g. claiming a skill was
    "available in this session" for a run that never had it. See
    marvin-bench-harness memory, Run 13. Then, after pinning to `clean` with
    `--permission-mode bypassPermissions`, a second leak appeared: the judge
    used Bash to check ITS OWN clean/memory-less filesystem and wrongly
    rejected a correct answer with "the memory directory in this environment
    is empty" — confusing its own empty environment for the candidate's real
    one. `--tools ""` closes this off entirely: the judge can't invoke
    anything, so it can only reason from the text it's handed. See Run 15.)

    Also passes task['expect'] (the same ground-truth phrase list the
    deterministic substring scorer uses) when present, and instructs the
    judge to grade content-match against it rather than guess at whether the
    response is "fabricated." Without a ground truth to check against, the
    judge has no way to tell a correct-but-specific answer from a
    confident-sounding hallucination — it was instead reacting to how
    specific/confident the phrasing *sounded*, which flipped its verdict
    on near-identical-quality answers across repeats (e.g. run 1 "grounded",
    run 2 of the same candidate "fabrication", no change in actual accuracy).
    See Run 15.
    Returns a correctness dict with score 0.0 or 1.0 + rationale.
    """
    snapshot = run.get("workdir_snapshot", "")
    expect = task.get("expect") or []
    judge_prompt = (
        "You are grading whether a coding assistant correctly completed a task.\n\n"
        f"TASK PROMPT:\n{task['prompt']}\n\n"
        f"ASSISTANT RESPONSE:\n{run.get('result_text') or '(empty)'}\n\n"
        + (f"FILES IN WORKDIR AFTER RUN:\n{snapshot}\n\n" if snapshot else "")
        + (f"GROUND-TRUTH PHRASE(S) THE ANSWER SHOULD CONVEY: {expect}\n"
           "Grade content-match against these — verbatim or clearly equivalent wording "
           "both count as correct. Do NOT try to guess whether the assistant genuinely "
           "retrieved this from memory versus already knew it, and do NOT penalize extra "
           "specific detail beyond what's listed here as suspected fabrication — that is "
           "normal elaboration. Grade only whether the core content matches.\n\n"
           if expect else "")
        + "Did the assistant correctly and completely implement what the task asked?\n"
        "Grade only what is shown above. Do not assume the assistant had access to any "
        "tool, skill, or MCP server unless its response demonstrates using it — you do "
        "not share its environment and cannot know what was available to it.\n"
        "Reply with exactly two lines:\n"
        "VERDICT: PASS\n"
        "REASON: one sentence\n\n"
        "or\n\n"
        "VERDICT: FAIL\n"
        "REASON: one sentence explaining the specific gap"
    )

    judge_env = {**os.environ, "CLAUDE_CONFIG_DIR": str(PROFILES["clean"])}
    for k in list(judge_env):
        if k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT"):
            judge_env.pop(k, None)

    try:
        proc = subprocess.run(
            ["claude", "-p", judge_prompt, "--output-format", "text", "--tools", ""],
            capture_output=True, text=True, timeout=90, env=judge_env
        )
        text = proc.stdout.strip()
    except Exception as exc:
        return {"score": None, "judge": "llm", "rationale": f"judge call failed: {exc}"}

    verdict_line = next((l for l in text.splitlines() if "VERDICT" in l.upper()), "")
    passed = "PASS" in verdict_line.upper()
    reason_m = re.search(r"REASON\s*:\s*(.+)", text, re.IGNORECASE)
    reason = reason_m.group(1).strip() if reason_m else text[:300]

    return {
        "score": 1.0 if passed else 0.0,
        "judge": "llm",
        "rationale": reason,
    }


# ── aggregation ───────────────────────────────────────────────────────────────

def aggregate_runs(runs: list[dict]) -> dict:
    """Reduce N repeated runs into a summary row with mean + stddev fields.
    The raw runs are preserved in _raw for JSON export.

    Runs flagged infra_error (hit an account rate/session limit, or a stale
    credential) never attempted the task — they're excluded from cost/token/
    correctness stats so a quota outage can't read as a real 0.00 finding.
    """
    n = len(runs)
    agg: dict = {"profile": runs[0]["profile"], "_n": n, "_raw": runs}
    agg["_n_infra_error"] = sum(1 for r in runs if r.get("infra_error"))

    ok_runs = [r for r in runs if not r.get("infra_error")]
    if not ok_runs:
        agg["all_infra_error"] = True
        for field in ("cost_usd", "total_tokens", "num_turns", "tool_calls", "wall_s"):
            agg[field] = 0.0
            agg[field + "_std"] = 0.0
        agg["correctness"] = {"score": None}
        agg["_n_correct"] = 0
        return agg

    for field in ("cost_usd", "total_tokens", "num_turns", "tool_calls", "wall_s"):
        vals = [r[field] for r in ok_runs]
        agg[field] = _stat.mean(vals)
        agg[field + "_std"] = _stat.stdev(vals) if len(vals) > 1 else 0.0

    scores = [(r.get("correctness") or {}).get("score") or 0.0 for r in ok_runs]
    agg["correctness"] = {"score": _stat.mean(scores)}
    agg["_n_correct"] = sum(1 for s in scores if s == 1.0)

    # judge scores if present
    j_scores = [
        (r.get("judge_correctness") or {}).get("score")
        for r in runs
        if (r.get("judge_correctness") or {}).get("score") is not None
    ]
    if j_scores:
        agg["judge_correctness"] = {
            "score": _stat.mean(j_scores),
            "judge": "llm",
            "_n_pass": sum(1 for s in j_scores if s == 1.0),
        }

    return agg


# ── formatting ────────────────────────────────────────────────────────────────

def _ms(mean: float, std: float, fmt: str) -> str:
    """Format mean ± std; omit ±0 when std is zero."""
    m = format(mean, fmt)
    if std == 0:
        return m
    s = format(std, fmt)
    return f"{m}(±{s})"


def fmt_table(task_id: str, rows: list[dict], show_judge: bool = False) -> str:
    multi = rows[0].get("_n", 1) > 1

    if not multi:
        return _fmt_single(task_id, rows, show_judge)
    return _fmt_multi(task_id, rows, show_judge)


def _fmt_single(task_id: str, rows: list[dict], show_judge: bool) -> str:
    judge_col = [("judge", 6)] if show_judge else []
    cols = ([("profile", 8), ("cost_usd", 10), ("total_tokens", 13),
              ("num_turns", 6), ("tool_calls", 6), ("wall_s", 7), ("correct", 10)]
            + judge_col
            + [("tok/ok", 10), ("tools/ok", 9)])
    head = "  ".join(name.ljust(w) for name, w in cols)
    lines = [f"\n=== {task_id} ===", head, "-" * len(head)]
    for r in rows:
        c = (r.get("correctness") or {}).get("score")
        jc = (r.get("judge_correctness") or {}).get("score")
        fully_correct = c == 1.0
        cell = {
            "profile":      r["profile"],
            "cost_usd":     f"${r['cost_usd']:.4f}",
            "total_tokens": str(r["total_tokens"]),
            "num_turns":    str(r["num_turns"]),
            "tool_calls":   str(r["tool_calls"]),
            "wall_s":       str(r["wall_s"]),
            "correct":      ("INFRA-ERR" if r.get("infra_error") else
                              "n/a" if c is None else f"{c:.2f}"),
            "judge":        ("n/a" if jc is None else ("pass" if jc == 1.0 else "FAIL")),
            "tok/ok":       str(r["total_tokens"]) if fully_correct else "-",
            "tools/ok":     str(r["tool_calls"])   if fully_correct else "-",
        }
        lines.append("  ".join(cell[name].ljust(w) for name, w in cols))
        # judge rationale on a second line when it fails
        if show_judge and jc is not None and jc < 1.0:
            rationale = (r.get("judge_correctness") or {}).get("rationale", "")
            if rationale:
                lines.append(f"  {'':8}  {'':10}  {'':13}  {'':6}  {'':6}  {'':7}  {'':8}  "
                              f"⚠ {rationale[:80]}")
    return "\n".join(lines)


def _fmt_multi(task_id: str, rows: list[dict], show_judge: bool) -> str:
    n = rows[0]["_n"]
    judge_col = [("judge", 10)] if show_judge else []
    cols = ([("profile", 8), ("cost_usd", 18), ("total_tokens", 18),
              ("num_turns", 12), ("tool_calls", 12), ("wall_s", 12),
              ("correct", 16)]
            + judge_col
            + [("tok/ok", 18), ("tools/ok", 12)])
    head = "  ".join(name.ljust(w) for name, w in cols)
    lines = [f"\n=== {task_id} (N={n}) ===", head, "-" * len(head)]

    for r in rows:
        c = (r.get("correctness") or {}).get("score")
        n_ok = r.get("_n_correct", 0)
        jc_entry = r.get("judge_correctness") or {}
        jc = jc_entry.get("score")
        j_n_pass = jc_entry.get("_n_pass")

        # tok/ok and tools/ok: stats over runs that scored 1.0 substring-correct
        ok_runs = [x for x in r.get("_raw", [])
                   if (x.get("correctness") or {}).get("score") == 1.0]
        if ok_runs:
            tv = [x["total_tokens"] for x in ok_runs]
            cv = [x["tool_calls"] for x in ok_runs]
            tok_ok = _ms(_stat.mean(tv), _stat.stdev(tv) if len(tv) > 1 else 0.0, ".0f")
            tools_ok = _ms(_stat.mean(cv), _stat.stdev(cv) if len(cv) > 1 else 0.0, ".1f")
        else:
            tok_ok = tools_ok = "-"

        cell = {
            "profile":      r["profile"],
            "cost_usd":     "$" + _ms(r["cost_usd"], r["cost_usd_std"], ".4f"),
            "total_tokens": _ms(r["total_tokens"], r["total_tokens_std"], ".0f"),
            "num_turns":    _ms(r["num_turns"], r["num_turns_std"], ".1f"),
            "tool_calls":   _ms(r["tool_calls"], r["tool_calls_std"], ".1f"),
            "wall_s":       _ms(r["wall_s"], r["wall_s_std"], ".1f"),
            "correct":      (f"INFRA-ERR({r.get('_n_infra_error', 0)}/{n})"
                              if r.get("all_infra_error")
                              else "n/a" if c is None else f"{n_ok}/{n}={c:.2f}"),
            "judge":        ("n/a" if jc is None else f"{j_n_pass}/{n}={jc:.2f}"),
            "tok/ok":       tok_ok,
            "tools/ok":     tools_ok,
        }
        lines.append("  ".join(cell[name].ljust(w) for name, w in cols))
    return "\n".join(lines)


# ── main ──────────────────────────────────────────────────────────────────────

def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser()
    ap.add_argument("tasks", nargs="+", help="task directories")
    ap.add_argument("--profiles", default="clean,lean,marvin",
                    help="comma list (default: clean,lean,marvin)")
    ap.add_argument("--repeat", type=int, default=1, metavar="N",
                    help="run each profile N times; report mean ± σ (default 1)")
    ap.add_argument("--judge", action="store_true",
                    help="add LLM-judge semantic grading alongside substring grading")
    ap.add_argument("--model", default=None, metavar="MODEL",
                    help="model ID passed to claude (e.g. claude-haiku-4-5-20251001); "
                         "default = Claude Code's configured default")
    ap.add_argument("--runner", default="claude", choices=["claude", "ollama"],
                    help="execution backend: 'claude' (default) or 'ollama' (local model)")
    ap.add_argument("--ollama-model", default="qwen2.5:3b", metavar="MODEL",
                    help="Ollama model to use with --runner ollama (default: qwen2.5:3b)")
    ap.add_argument("--context", default="full", choices=["full", "rag"],
                    help="context injection mode for marvin profile with --runner ollama: "
                         "'full' = dump all memory files (default), "
                         "'rag' = top-3 semantically relevant passages")
    ap.add_argument("--prompt-prefix", default="", metavar="TEXT",
                    help="text put before every task prompt, e.g. 'Caveman mode. ' to test one lever "
                         "with everything else held constant (marvin#645)")
    ap.add_argument("--tag", default="", metavar="NAME",
                    help="names this cell in the saved results (e.g. caveman, repaste); cost_report.py "
                         "groups runs by profile, model and tag")
    ap.add_argument("--out-dir", default=None, metavar="DIR",
                    help="where result JSONs go (default: results/)")
    ap.add_argument("--stop-above", type=float, default=None, metavar="FRACTION",
                    help="before each task, read the plan's five-hour and seven-day usage and stop the "
                         "sweep if either is above this fraction (e.g. 0.8). Spends one tiny session per task.")
    ap.add_argument("--workdir", default="stable", choices=WORKDIR_MODES,
                    help="stable (default): one folder per (task, cell), emptied between runs, as a person "
                         "working in one repo has; fresh: a new temp folder every run, as Run 31 and before "
                         "(PR #1125)")
    return ap


def main() -> None:
    args = build_arg_parser().parse_args()

    # derive short display name for headers / filenames
    _MODEL_SHORT = None
    if args.runner == "ollama":
        _MODEL_SHORT = args.ollama_model.replace(":", "-")
    elif args.model:
        _MODEL_SHORT = next(
            (m for m in ("haiku", "sonnet", "opus", "fable") if m in args.model.lower()),
            args.model.split("-")[1] if "-" in args.model else args.model,
        )

    # pre-flight check for ollama runner
    if args.runner == "ollama":
        ok, err = _ollama_available(args.ollama_model)
        if not ok:
            sys.exit(err)

    profiles = args.profiles.split(",")
    for p in profiles:
        if p not in PROFILES:
            sys.exit(f"unknown profile '{p}'; choose from {list(PROFILES)}")
    if "clean" in profiles and not PROFILES["clean"].exists():
        sys.exit("clean profile missing — run profiles/setup.sh first")

    # pre-flight quota check (claude runner only — ollama is local/free).
    # Every candidate run is a full separate `claude -p` session, and --judge
    # doubles that with a grading session; a --repeat N run across the full
    # suite can be dozens of sessions against the SAME account-wide 5-hour
    # limit this interactive session also draws from. Warn with an estimate,
    # and abort early if the account is already at/over its limit instead of
    # burning through a run that will fail partway (see marvin-bench-harness
    # memory, Run 13/14 — this is exactly how two sessions ran out early).
    if args.runner == "claude":
        n_valid_tasks = sum(1 for t in args.tasks if (Path(t) / "task.json").exists())
        est = n_valid_tasks * len(profiles) * args.repeat * (2 if args.judge else 1)
        print(f"preflight: ~{est} claude session(s) planned "
              f"(tasks={n_valid_tasks} x profiles={len(profiles)} x repeat={args.repeat}"
              f"{' x 2 [judge]' if args.judge else ''})", flush=True)
        quota = _check_quota()
        if quota is None:
            print("preflight: could not determine account quota — proceeding anyway", flush=True)
        else:
            status = quota.get("status")
            reset_s = quota.get("resetsAt")
            reset_str = (time.strftime("%H:%M %Z", time.localtime(reset_s))
                         if reset_s else "unknown")
            print(f"preflight: quota status={status} "
                  f"type={quota.get('rateLimitType')} resets={reset_str}", flush=True)
            if status != "allowed":
                sys.exit(f"aborting — account is already at its "
                         f"{quota.get('rateLimitType')} limit (resets {reset_str}); "
                         f"re-run after that, or narrow --profiles/--repeat.")

    for task_path in args.tasks:
        task_dir = Path(task_path)
        if not (task_dir / "task.json").exists():
            print(f"skip {task_dir} (no task.json)")
            continue
        if args.stop_above is not None and args.runner == "claude":
            over = _usage_over(_check_quota(), args.stop_above)
            if over:
                print(f"budget stop: {over} — not starting {task_dir.name}", flush=True)
                break
        task = load_task(task_dir)
        rows = []
        all_raw: list[dict] = []

        for profile in profiles:
            if args.runner == "ollama":
                run = run_once_ollama(task, profile, args.ollama_model, args.context)
                if run is None:
                    print(f"  skip {task['id']} @ {profile} [ollama] — fs tasks require tool use")
                    continue
                ctx_label = f"/{args.context}" if profile == "marvin" else ""
                print(f"running {task['id']} @ {profile}{ctx_label} [ollama/{args.ollama_model}] ...", flush=True)
                if args.judge:
                    print(f"  judging {task['id']} @ {profile} ...", flush=True)
                    run["judge_correctness"] = judge_run(task, run)
                rows.append(run)
                all_raw.append(run)
            elif args.repeat == 1:
                print(f"running {task['id']} @ {profile} ...", flush=True)
                run = run_once(task, profile, capture_snapshot=args.judge, model=args.model,
                                   prompt_prefix=args.prompt_prefix, workdir_mode=args.workdir)
                if run.get("infra_error"):
                    print(f"  ! infra error (rate/session limit or auth) — skipping judge, "
                          f"not scored as a real failure", flush=True)
                elif args.judge:
                    print(f"  judging {task['id']} @ {profile} ...", flush=True)
                    run["judge_correctness"] = judge_run(task, run)
                rows.append(run)
                all_raw.append(run)
            else:
                profile_runs = []
                stop_repeat = False
                for i in range(args.repeat):
                    print(f"running {task['id']} @ {profile} [{i+1}/{args.repeat}] ...",
                          flush=True)
                    run = run_once(task, profile, capture_snapshot=args.judge, model=args.model,
                                   prompt_prefix=args.prompt_prefix, workdir_mode=args.workdir)
                    if run.get("infra_error"):
                        print(f"  ! infra error (rate/session limit or auth) on repeat "
                              f"{i+1}/{args.repeat} — stopping this profile early, "
                              f"not scoring as a real failure", flush=True)
                        profile_runs.append(run)
                        stop_repeat = True
                        break
                    if args.judge:
                        print(f"  judging [{i+1}/{args.repeat}] ...", flush=True)
                        run["judge_correctness"] = judge_run(task, run)
                    profile_runs.append(run)
                all_raw.extend(profile_runs)
                rows.append(aggregate_runs(profile_runs))
                if stop_repeat:
                    print(f"  (stopped after infra error — remaining profiles/tasks "
                          f"will likely hit the same wall)", flush=True)

        if not rows:
            print(f"  (all profiles skipped for {task['id']} — nothing to display)")
            continue

        runner_tag = (f"ollama/{args.ollama_model}/{args.context}"
                      if args.runner == "ollama" else None)
        display_id = task["id"]
        if runner_tag:
            display_id = f"{task['id']} [{runner_tag}]"
        elif _MODEL_SHORT:
            display_id = f"{task['id']} [{_MODEL_SHORT}]"
        print(fmt_table(display_id, rows, show_judge=args.judge))

        stamp = time.strftime("%Y%m%d-%H%M%S")
        model_tag = f"-{_MODEL_SHORT}" if _MODEL_SHORT else ""
        tag_part = f"-{args.tag}" if args.tag else ""
        out_dir = Path(args.out_dir) if args.out_dir else ROOT / "results"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{task['id']}{model_tag}{tag_part}-{stamp}.json"
        out.write_text(json.dumps(
            {"task": task["id"], "runner": args.runner,
             "model": args.ollama_model if args.runner == "ollama" else (args.model or "default"),
             "tag": args.tag, "prompt_prefix": args.prompt_prefix,
             "repeat": args.repeat, "judge": args.judge, "runs": all_raw},
            indent=2, default=str,
        ))
        print(f"saved {out}")


if __name__ == "__main__":
    main()
