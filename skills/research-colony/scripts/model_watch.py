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


def search_models(query: str, get_json: Callable[[str], object] = http_json) -> list[dict]:
    """Search HuggingFace for models matching query."""
    url = f"https://huggingface.co/api/models?search={urllib.parse.quote(query)}&limit=100"
    try:
        data = get_json(url)
    except SourceError:
        raise

    if isinstance(data, dict):
        data = data.get("data", [])
    elif not isinstance(data, list):
        raise SourceError(f"HF search returned unexpected shape: {type(data).__name__}")

    return data


def fetch_tree(repo_id: str, get_json: Callable[[str], object] = http_json) -> list[dict]:
    """Fetch recursive file tree for a model."""
    url = f"https://huggingface.co/api/models/{urllib.parse.quote(repo_id)}/tree"
    try:
        data = get_json(url)
    except SourceError:
        raise

    if not isinstance(data, dict):
        raise SourceError(f"HF tree for {repo_id} returned non-dict shape")

    return data.get("tree", [])


# ── filtering and analysis ────────────────────────────────────────────────

def has_exclude_word(repo_id: str, model_name: str, exclude_words: list[str]) -> bool:
    """Check if repo/model contains any exclude word."""
    text = f"{repo_id} {model_name}".lower()
    return any(word.lower() in text for word in exclude_words)


def is_trusted_author(author: str, trusted_authors: list[str]) -> bool:
    """Check if author is in trusted list."""
    return author.lower() in trusted_authors


def has_wanted_format(files: list[dict], wanted_formats: list[str]) -> bool:
    """Check if file list has any wanted format."""
    extensions = {".gguf", ".mlx", ".exl3", ".nvfp4", ".awq", ".gptq"}
    for fmt in wanted_formats:
        for f in files:
            if f.get("name", "").lower().endswith(f".{fmt}"):
                return True
    return False


def get_format_from_files(files: list[dict]) -> str | None:
    """Determine the format from files."""
    for f in files:
        name = f.get("name", "").lower()
        if name.endswith(".gguf"):
            return "gguf"
        elif name.endswith(".mlx"):
            return "mlx"
        elif name.endswith(".exl3"):
            return "exl3"
        elif name.endswith(".nvfp4"):
            return "nvfp4"
        elif name.endswith(".awq"):
            return "awq"
        elif name.endswith(".gptq"):
            return "gptq"
    return None


def total_tree_size(files: list[dict]) -> int:
    """Sum of all file sizes in tree."""
    return sum(f.get("size", 0) for f in files if isinstance(f, dict))


def calculate_bpw(tree_size: int, total_params: int) -> float:
    """Bits per weight from tree size and parameter count."""
    if total_params <= 0:
        return 0
    bytes_total = tree_size
    bits_total = bytes_total * 8
    return bits_total / total_params


def get_fit_text(tree_size: int, machines: dict) -> str:
    """Text describing fit across machines."""
    min_device_memory_gb = min(machines.values()) if machines else 16
    model_size_gb = tree_size / (1024**3)

    if model_size_gb <= min_device_memory_gb * 0.8:
        return f"fits in {int(min_device_memory_gb)} GB RAM"
    elif model_size_gb <= min_device_memory_gb:
        return f"fits in {int(min_device_memory_gb)} GB with minimal overhead"
    else:
        return f"doesn't fit in {int(min_device_memory_gb)} GB (needs {int(model_size_gb)} GB)"


def get_format_note(fmt: str, machines: dict) -> str:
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

    for entry in watchlist:
        try:
            models = search_models(entry["query"], get_hf)
        except SourceError as exc:
            errors.append(str(exc))
            continue

        for model in models:
            if not isinstance(model, dict):
                continue

            repo_id = model.get("modelId") or model.get("repo_id")
            author = model.get("author")
            model_name = model.get("modelName") or model.get("id", "")
            last_modified = model.get("lastModified") or today

            if not repo_id or not author:
                continue

            author_name = author.get("name") if isinstance(author, dict) else str(author)

            # Exclude filtering
            if has_exclude_word(repo_id, model_name, entry["exclude"]):
                continue

            # Trusted author check
            is_trusted = is_trusted_author(author_name, entry["trusted_authors"])

            # Fetch tree
            try:
                files = fetch_tree(repo_id, get_hf)
            except SourceError:
                # Skip this candidate, don't mark told; will retry next run
                continue

            if not files:
                continue

            # Format check
            if not has_wanted_format(files, entry["want_formats"]):
                continue

            detected_format = get_format_from_files(files)
            if not detected_format:
                continue

            # Calculate size and bpw
            size = total_tree_size(files)
            bpw = calculate_bpw(size, entry["total_params"])

            # Check bpw fit
            if bpw > entry["max_bpw"]:
                continue

            # Build state entry
            prev = state.get(repo_id, {})
            prev_modified = prev.get("last_modified")

            trust_label = "trusted" if is_trusted else "unverified"
            fit_text = get_fit_text(size, machines)
            format_note = get_format_note(detected_format, machines)

            entry_data = {
                "repo_id": repo_id,
                "model_name": model_name,
                "author": author_name,
                "trust": trust_label,
                "format": detected_format,
                "size_bytes": size,
                "bpw": round(bpw, 2),
                "fit": fit_text,
                "format_note": format_note,
                "last_modified": last_modified,
                "told": prev.get("told", False),
                "told_updated": prev.get("told_updated", False),
                "first_seen": prev.get("first_seen", today),
            }

            # Decide if we should tell
            should_tell = False
            tell_label = ""

            if not entry_data["told"]:
                should_tell = True
                tell_label = "new"
                entry_data["told"] = True
                new_models.append(entry_data)
            elif prev_modified and prev_modified != last_modified and not entry_data["told_updated"]:
                should_tell = True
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
                lines.append(f"  {m['repo_id']}: {m['model_name']} ({m['trust']}, {m['format']}, "
                           f"{m['size_bytes']//1_000_000_000:.1f}B, {m['bpw']} bpw, {m['fit']})")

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
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=False, default="run")
    r = sub.add_parser("run", help="fetch, filter, alert about new models")
    r.add_argument("--watchlist", type=Path, default=None)
    r.add_argument("--machines", type=Path, default=None)
    sub.add_parser("show", help="current watched models")

    a = ap.parse_args(argv)

    if a.cmd == "show":
        print(show())
        return 0

    try:
        watchlist_path = a.watchlist or default_watchlist()
        machines_path = a.machines or default_machines()
        result = run(watchlist_path, machines_path)
        print(json.dumps(result))
        return 0 if not result.get("errors") else 1
    except WatchlistError as exc:
        print(f"model_watch: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"model_watch: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
