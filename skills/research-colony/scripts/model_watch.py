#!/usr/bin/env python3
"""HuggingFace model release watch (#1656, #1657): daily monitor of trusted model authors for new releases.

Each watch-entry queries HuggingFace by model name, filters by trusted authors and format, calculates
bits-per-weight (bpw) from tree size, checks compatibility with registered machines, and tells the owner
once per new model found. Deterministic: no model calls, one HTTP search per entry, one tree call per candidate.

Watch config lives in instance/config/model-watch/watchlist.json (which authors, what formats, parameter
counts for size-to-bpw fallback); machine memory facts come from instance/config/model-watch/machines.json
(or marvin-network.json if Decision A is chosen). State (what we've told) is per-machine under
~/.agents/var/model-watch/.

    model_watch.py run              fetch, filter, tell
    model_watch.py show             the current matches, best first, as a table
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path
from typing import Callable

LIB = Path(__file__).resolve().parents[3] / "lib"
sys.path.insert(0, str(LIB))

TIMEOUT_S = 30
USER_AGENT = "MARVIN-model-watch"
STATE_DIR = Path.home() / ".agents" / "var" / "model-watch"

KNOWN_FORMATS = {"gguf", "mlx", "exl3", "nvfp4", "awq", "gptq"}
GPU_FORMATS = {"exl3", "nvfp4", "awq"}
SAFE_FORMATS = {"gguf", "mlx"}


class SourceError(Exception):
    """HuggingFace couldn't be reached or answered something unexpected."""


class WatchlistError(Exception):
    """Watchlist config is missing or malformed."""


# ── loading and validation ───────────────────────────────────────────────────

def load_watchlist(path: Path) -> list[dict]:
    """Load and validate watchlist. Refused before any HF call."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise WatchlistError(f"watchlist at {path}: {exc}") from None

    entries = data.get("entries")
    if not isinstance(entries, list) or not entries:
        raise WatchlistError("watchlist must have 'entries' list with at least one entry")

    validated = []
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict):
            raise WatchlistError(f"entry {i}: not a dict")

        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise WatchlistError(f"entry {i}: 'name' must be a non-empty string")

        query = entry.get("query")
        if not isinstance(query, str) or not query.strip():
            raise WatchlistError(f"entry '{name}': 'query' must be a non-empty string")

        formats = entry.get("want_formats", ["gguf"])
        if not isinstance(formats, list) or not all(isinstance(f, str) for f in formats):
            raise WatchlistError(f"entry '{name}': 'want_formats' must be a list of strings")

        for fmt in formats:
            if fmt not in KNOWN_FORMATS:
                raise WatchlistError(f"entry '{name}': want_formats contains unknown format '{fmt}'")

        trusted = entry.get("trusted_authors", [])
        if not isinstance(trusted, list) or not all(isinstance(a, str) for a in trusted):
            raise WatchlistError(f"entry '{name}': 'trusted_authors' must be a list of strings")

        exclude = entry.get("exclude", [])
        if not isinstance(exclude, list) or not all(isinstance(w, str) for w in exclude):
            raise WatchlistError(f"entry '{name}': 'exclude' must be a list of strings")

        max_bpw = entry.get("max_bpw")
        if not isinstance(max_bpw, (int, float)) or isinstance(max_bpw, bool) or max_bpw <= 0:
            raise WatchlistError(f"entry '{name}': 'max_bpw' must be a positive number")

        total_params = entry.get("total_params")
        if not isinstance(total_params, int) or total_params <= 0:
            raise WatchlistError(f"entry '{name}': 'total_params' must be a positive integer")

        active_params = entry.get("active_params")
        if not isinstance(active_params, int) or active_params <= 0:
            raise WatchlistError(f"entry '{name}': 'active_params' must be a positive integer")

        validated.append({
            "name": name,
            "query": query,
            "want_formats": formats,
            "trusted_authors": [a.lower() for a in trusted],
            "exclude": exclude,
            "max_bpw": max_bpw,
            "total_params": total_params,
            "active_params": active_params,
        })

    return validated


def load_machines(path: Path) -> dict:
    """Load machine registry with memory info."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise WatchlistError(f"machines at {path}: {exc}") from None

    machines = {}
    for m in data.get("machines", []):
        if isinstance(m, dict) and m.get("id") and m.get("memory_gb"):
            machines[m["id"]] = m["memory_gb"]

    if not machines:
        raise WatchlistError("no machines with memory_gb found")

    return machines


# ── fetching ───────────────────────────────────────────────────────────────

def http_json(url: str) -> object:
    """Fetch JSON from URL."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            return json.loads(resp.read())
    except (OSError, ValueError) as exc:
        raise SourceError(f"{url}: {exc}") from None


SEARCH_EXPAND = ("author", "lastModified", "tags")   # a bare search carries neither author nor lastModified
LARGE_CLASS_GB = 512                                   # the fixed "512 GB class" every fit line also reports
RAM_HEADROOM = 0.8                                     # a model "fits" when it takes at most 80% of a machine's RAM


def search_models(query: str, get_json: Callable[[str], object] = http_json) -> list[dict]:
    """HF search: a JSON list of {id, author, lastModified, tags} (the expand[] fields; checked against the real API,
    tests/fixtures/hf/)."""
    expand = "".join(f"&expand[]={f}" for f in SEARCH_EXPAND)
    data = get_json(f"https://huggingface.co/api/models?search={urllib.parse.quote(query)}&limit=100{expand}")
    if not isinstance(data, list):
        raise SourceError(f"HF search for {query!r} returned {type(data).__name__}, not a list")
    return data


def fetch_tree(repo_id: str, get_json: Callable[[str], object] = http_json) -> list[dict]:
    """Every file in the repo, one recursive call: a JSON list of {type, path, size}."""
    url = f"https://huggingface.co/api/models/{urllib.parse.quote(repo_id, safe='/')}/tree/main?recursive=true"
    data = get_json(url)
    if not isinstance(data, list):
        raise SourceError(f"HF tree for {repo_id} returned {type(data).__name__}, not a list")
    return [f for f in data if isinstance(f, dict) and f.get("type", "file") == "file" and isinstance(f.get("path"), str)]


# ── filtering and analysis ────────────────────────────────────────────────

def has_exclude_word(repo_id: str, model_name: str, exclude_words: list[str]) -> bool:
    """Check if repo/model contains any exclude word."""
    text = f"{repo_id} {model_name}".lower()
    return any(word.lower() in text for word in exclude_words)


def is_trusted_author(author: str, trusted_authors: list[str]) -> bool:
    """Check if author is in trusted list."""
    return author.lower() in trusted_authors


def _name_tokens(repo_id: str) -> set[str]:
    return set(re.split(r"[-_./ ]+", repo_id.lower()))


def detect_format(repo_id: str, tags: list, files: list[dict], wanted: list[str]) -> str | None:
    """The first of the entry's wanted formats this repo ships, or None. GGUF is its own file type; the rest ship as
    .safetensors, so they're told by HF's tag ("mlx") or the repo's name ("...-AWQ-4bit", "...-exl3", "...-NVFP4").
    A repo with only .bin/.pt weights is never a candidate."""
    tags = {str(t).lower() for t in tags or []}
    tokens = _name_tokens(repo_id)
    has_gguf = any(f["path"].lower().endswith(".gguf") for f in files)
    has_safetensors = any(f["path"].lower().endswith(".safetensors") for f in files)
    for fmt in wanted:
        if fmt == "gguf":
            if has_gguf:
                return fmt
        elif has_safetensors and (fmt in tags or fmt in tokens):
            return fmt
    return None


_SHARD = re.compile(r"-\d{5}-of-\d{5}$")


def weight_variants(files: list[dict], fmt: str) -> dict[str, int]:
    """{variant: bytes} of the weights alone. A GGUF repo holds many quants (one file, shards of one, or a folder per
    quant); each is its own variant, and mmproj (vision) files aren't weights. Other formats are one variant: the
    .safetensors files. Config, tokenizer and README files never count."""
    out: dict[str, int] = {}
    for f in files:
        path, size = f["path"], f.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0:
            continue
        low = path.lower()
        if fmt == "gguf":
            if not low.endswith(".gguf") or "mmproj" in low:
                continue
            key = path.rsplit("/", 1)[0] if "/" in path else _SHARD.sub("", path[:-5])
        elif low.endswith(".safetensors"):
            key = ""
        else:
            continue
        out[key] = out.get(key, 0) + size
    return out


def calculate_bpw(size_bytes: int, total_params: int) -> float:
    """Bits per weight from the weights' size and the parameter count."""
    if total_params <= 0:
        return 0
    return size_bytes * 8 / total_params


def pick_variant(variants: dict[str, int], total_params: int, max_bpw: float) -> tuple[str, int, float] | None:
    """The largest (best-quality) variant within max_bpw, as (name, bytes, bpw); None when none is small enough."""
    fitting = [(size, name) for name, size in variants.items() if calculate_bpw(size, total_params) <= max_bpw]
    if not fitting:
        return None
    size, name = max(fitting)
    return name, size, calculate_bpw(size, total_params)


def fit_on(size_bytes: int, memory_gb: float, total_params: int, active_params: int) -> str:
    """One machine's answer: fits in RAM; only by streaming experts from SSD (a MoE model whose active experts fit
    when the whole doesn't); or doesn't fit."""
    gb = size_bytes / 1024 ** 3
    room = memory_gb * RAM_HEADROOM
    if gb <= room:
        return "fits in RAM"
    if active_params < total_params and gb * active_params / total_params <= room:
        return "only by streaming experts from SSD"
    return f"doesn't fit (needs {gb:.0f} GB)"


def get_fit_text(size_bytes: int, machines: dict, total_params: int, active_params: int) -> str:
    """Fit on every registered machine plus the fixed 512 GB class, e.g.
    "mac-mini-1 16 GB: only by streaming experts from SSD; 512 GB class: fits in RAM"."""
    rows = sorted(machines.items()) + [(f"{LARGE_CLASS_GB} GB class", LARGE_CLASS_GB)]
    parts = []
    for name, mem in rows:
        label = name if name.endswith("class") else f"{name} {mem:g} GB"
        parts.append(f"{label}: {fit_on(size_bytes, mem, total_params, active_params)}")
    return "; ".join(parts)


def get_format_note(fmt: str, machines: dict | None = None) -> str:
    """Note about format compatibility."""
    if fmt in GPU_FORMATS:
        return "needs NVIDIA/CUDA"
    elif fmt == "mlx":
        return "Apple Silicon only"
    elif fmt == "gguf":
        return "runs anywhere"
    return ""


# ── state management ───────────────────────────────────────────────────────

def _state_path() -> Path:
    return STATE_DIR / "models.json"


def load_state() -> dict:
    """Load persisted state (what we've already told)."""
    try:
        data = json.loads(_state_path().read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: object) -> None:
    """Atomic write: tempfile + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(fd, "w") as fh:
        json.dump(data, fh, indent=1)
    os.replace(tmp, path)


def tell(title: str, message: str) -> None:
    """Alert the owner via the standard notify path (ADR 0083)."""
    import notify
    notify.notify(title, message)


# ── run ────────────────────────────────────────────────────────────────────

def run(watchlist_path: Path, machines_path: Path, get_hf: Callable[[str], object] = http_json, today: str | None = None) -> dict:
    """Fetch models, filter, calculate, tell."""

    # Load and validate config before any network
    try:
        watchlist = load_watchlist(watchlist_path)
        machines = load_machines(machines_path)
    except WatchlistError as exc:
        print(f"model_watch: {exc}", file=sys.stderr)
        raise

    today = today or date.today().isoformat()
    state = load_state()
    new_models = []
    updated_models = []
    errors = []

    seen_this_run: set[str] = set()
    for entry in watchlist:
        try:
            models = search_models(entry["query"], get_hf)
        except SourceError as exc:
            errors.append(str(exc))
            continue

        for model in models:
            if not isinstance(model, dict):
                continue
            repo_id = model.get("id") or model.get("modelId")
            if not isinstance(repo_id, str) or "/" not in repo_id:
                continue
            author_name = model.get("author") or repo_id.split("/", 1)[0]
            if isinstance(author_name, dict):
                author_name = author_name.get("name") or repo_id.split("/", 1)[0]
            model_name = repo_id.split("/", 1)[1]
            last_modified = model.get("lastModified") or today

            if repo_id in seen_this_run:      # matched by an earlier entry this run: one tree call per repo
                continue
            if has_exclude_word(repo_id, model_name, entry["exclude"]):
                continue
            prev = state.get(repo_id, {})
            if prev.get("told") and prev.get("last_modified") == last_modified:
                seen_this_run.add(repo_id)    # told, and unchanged since: nothing to fetch, nothing to say
                continue

            is_trusted = is_trusted_author(str(author_name), entry["trusted_authors"])
            try:
                files = fetch_tree(repo_id, get_hf)
            except SourceError:
                continue                       # not marked told: retried next run
            seen_this_run.add(repo_id)

            detected_format = detect_format(repo_id, model.get("tags") or [], files, entry["want_formats"])
            if not detected_format:
                continue
            picked = pick_variant(weight_variants(files, detected_format), entry["total_params"], entry["max_bpw"])
            if not picked:
                continue
            variant, size, bpw = picked

            prev_modified = prev.get("last_modified")
            entry_data = {
                "repo_id": repo_id,
                "model_name": model_name,
                "author": str(author_name),
                "trust": "trusted" if is_trusted else "unverified",
                "format": detected_format,
                "variant": variant,
                "size_bytes": size,
                "bpw": round(bpw, 2),
                "fit": get_fit_text(size, machines, entry["total_params"], entry["active_params"]),
                "format_note": get_format_note(detected_format),
                "last_modified": last_modified,
                "told": prev.get("told", False),
                "told_updated": prev.get("told_updated", False),
                "first_seen": prev.get("first_seen", today),
            }

            tell_label = ""
            if not entry_data["told"]:
                tell_label = "new"
                entry_data["told"] = True
                new_models.append(entry_data)
            elif prev_modified and prev_modified != last_modified and not entry_data["told_updated"]:
                tell_label = "updated"
                entry_data["told_updated"] = True
                updated_models.append(entry_data)

            entry_data["tell_label"] = tell_label
            state[repo_id] = entry_data

    # Write state atomically
    _write_json(_state_path(), state)

    # Tell once per run if there are new/updated models
    all_to_tell = new_models + updated_models
    if all_to_tell:
        parts = []
        lines = []

        if new_models:
            n = len(new_models)
            parts.append(f"{n} new model{'s' if n != 1 else ''}")
            for m in new_models:
                quant = f" {m['variant']}" if m.get("variant") else ""
                lines.append(f"  {m['repo_id']}{quant}: {m['author']} ({m['trust']}), {m['format']}, "
                             f"{m['size_bytes'] / 1024 ** 3:.1f} GB, {m['bpw']} bpw, {m['format_note']}; {m['fit']}")

        if updated_models:
            n = len(updated_models)
            parts.append(f"{n} model{'s' if n != 1 else ''} updated")
            for m in updated_models:
                lines.append(f"  {m['repo_id']}: {m['model_name']} (updated: {m['last_modified']})")

        tell(f"Model watch: {', '.join(parts)}", "\n".join(lines))

    return {
        "fetched_entries": len(watchlist),
        "new_models": len(new_models),
        "updated_models": len(updated_models),
        "errors": errors,
    }


def show(state_path: Path | None = None) -> str:
    """Current models as a table."""
    if state_path is None:
        state_path = _state_path()

    state = load_state()
    rows = sorted(
        (e for e in state.values() if isinstance(e, dict)),
        key=lambda e: e.get("repo_id", "")
    )

    if not rows:
        return "No models watched yet"

    out = ["| repo | model | author | format | bpw | fit |",
           "|---|---|---|---|---|---|"]
    for e in rows:
        out.append(f"| {e.get('repo_id', '')} | {e.get('model_name', '')[:40]} | "
                  f"{e.get('author', '')[:20]} | {e.get('format', '')} | "
                  f"{e.get('bpw', '')} | {e.get('fit', '')[:40]} |")

    return "\n".join(out)


def default_watchlist() -> Path:
    """Default watchlist path."""
    import instance
    return instance.path("config", "model-watch", "watchlist.json")


def default_machines() -> Path:
    """Default machines path."""
    import instance
    return instance.path("config", "model-watch", "machines.json")


def main(argv: list[str] | None = None) -> int:
    """`run` (the default, also with no arguments) or `show`. Never raises and never exits: run_colony calls it
    between its other steps. argv=None means no arguments, never the caller's sys.argv."""
    ap = argparse.ArgumentParser(prog="model_watch.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="fetch, filter, alert about new models")
    r.add_argument("--watchlist", type=Path, default=None)
    r.add_argument("--machines", type=Path, default=None)
    sub.add_parser("show", help="current watched models")
    try:
        a = ap.parse_args([] if argv is None else argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2

    if a.cmd == "show":
        print(show())
        return 0

    try:
        watchlist_path = getattr(a, "watchlist", None) or default_watchlist()
        machines_path = getattr(a, "machines", None) or default_machines()
        result = run(watchlist_path, machines_path)
        print(json.dumps(result))
        return 0 if not result.get("errors") else 1
    except WatchlistError as exc:
        print(f"model_watch: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 — one broken step never takes down the colony run
        print(f"model_watch: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
