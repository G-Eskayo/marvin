#!/usr/bin/env python3
"""Tests for model_watch.py: HuggingFace model release monitoring.

The fake HF answers in the real API's shape, checked against real answers saved in tests/fixtures/hf/ (2026-12-14):
search is a JSON list of {id, author, lastModified, tags}; the tree, at /tree/main?recursive=true, is a JSON list of
{type, path, size}. Nothing here reaches the network, notify, or the real state folder.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "lib"))

import model_watch as mw  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hf"
QWEN3_30B_TOTAL = 30_532_122_624
QWEN3_30B_ACTIVE = 3_300_000_000
GB = 1024 ** 3


def fixture(name):
    return json.loads((FIXTURES / name).read_text())


class FakeHF:
    """search: {query: [result, ...]}, trees: {repo_id: [file, ...]}. Records every URL; `fail` fails URLs containing it."""

    def __init__(self, search=None, trees=None, fail=None):
        self.search, self.trees, self.fail, self.calls = search or {}, trees or {}, fail, []

    def __call__(self, url):
        self.calls.append(url)
        if self.fail and self.fail in url:
            raise mw.SourceError(f"HF API error: {url}")
        if "/tree/" in url:
            repo = urllib.parse.unquote(url.split("/api/models/")[1].split("/tree/")[0])
            return self.trees.get(repo, [])
        query = urllib.parse.unquote(url.split("search=")[1].split("&")[0])
        return self.search.get(query, [])

    def tree_calls(self):
        return [u for u in self.calls if "/tree/" in u]


def result(repo_id, author=None, modified="2026-11-15T00:00:00.000Z", tags=("gguf",)):
    out = {"_id": "x", "id": repo_id, "lastModified": modified, "tags": list(tags)}
    if author is not False:
        out["author"] = author or repo_id.split("/")[0]
    return out


def gguf_tree(*variants):
    """[(path, bytes), ...] as real tree entries, plus the README and .gitattributes every repo has."""
    files = [{"type": "file", "path": ".gitattributes", "size": 1500}, {"type": "file", "path": "README.md", "size": 9000}]
    return files + [{"type": "file", "path": p, "size": s} for p, s in variants]


def watchlist(**over):
    e = {"name": "qwen3", "query": "Qwen3-30B-A3B", "want_formats": ["gguf", "mlx"],
         "trusted_authors": ["unsloth", "bartowski", "mlx-community", "lmstudio-community"],
         "exclude": ["uncensored", "lora", "abliterated", "merge"], "max_bpw": 2.5,
         "total_params": QWEN3_30B_TOTAL, "active_params": QWEN3_30B_ACTIVE}
    e.update(over)
    return {"entries": [e]}


MACHINES = {"machines": [{"id": "mac-mini-1", "memory_gb": 16}, {"id": "macbook-pro", "memory_gb": 16},
                         {"id": "mac-mini-2012", "memory_gb": 16}],
            "classes": [{"name": "512 GB class", "memory_gb": 512}]}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(mw, "STATE_DIR", tmp_path / "model-watch")
    told = []
    monkeypatch.setattr(mw, "tell", lambda title, msg: told.append((title, msg)))
    wl, mc = tmp_path / "watchlist.json", tmp_path / "machines.json"
    wl.write_text(json.dumps(watchlist()))
    mc.write_text(json.dumps(MACHINES))

    def run(hf, today="2026-12-14", **over):
        if over:
            wl.write_text(json.dumps(watchlist(**over)))
        return mw.run(wl, mc, get_hf=hf, today=today)
    return {"tmp": tmp_path, "told": told, "wl": wl, "mc": mc, "run": run}


UNSLOTH = "unsloth/Qwen3-30B-A3B-GGUF"
SMALL_QUANT = int(2.4 * QWEN3_30B_TOTAL / 8)   # 2.4 bpw


def one_good_repo(repo=UNSLOTH, modified="2026-11-15T00:00:00.000Z", author=None):
    return FakeHF(search={"Qwen3-30B-A3B": [result(repo, author=author, modified=modified)]},
                  trees={repo: gguf_tree((f"{repo.split('/')[1]}-UD-IQ1_S.gguf", SMALL_QUANT))})


# ── the real API's shapes ───────────────────────────────────────────────────

def test_search_asks_for_author_and_last_modified_and_reads_the_real_list():
    """A bare search carries neither author nor lastModified (checked 2026-12-14); expand[] adds them."""
    urls = []
    got = mw.search_models("Qwen3-30B-A3B", lambda u: urls.append(u) or fixture("search-qwen3-30b-a3b.json"))
    assert all(f"expand[]={f}" in urls[0] for f in ("author", "lastModified", "tags"))
    assert {"id", "author", "lastModified", "tags"} <= set(got[0]) and len(got) == 7
    with pytest.raises(mw.SourceError, match="not a list"):
        mw.search_models("q", lambda u: {"data": []})


def test_the_tree_call_is_recursive_and_reads_paths_from_the_real_list():
    urls = []
    files = mw.fetch_tree(UNSLOTH, lambda u: urls.append(u) or fixture("tree-unsloth-qwen3-30b-a3b-gguf.json"))
    assert urls == [f"https://huggingface.co/api/models/{UNSLOTH}/tree/main?recursive=true"]
    assert all(f["type"] == "file" for f in files) and "BF16" not in {f["path"] for f in files}  # folders dropped
    assert "Qwen3-30B-A3B-Q4_K_M.gguf" in {f["path"] for f in files}
    with pytest.raises(mw.SourceError, match="not a list"):
        mw.fetch_tree("a/b", lambda u: {"tree": []})


def test_a_real_gguf_repos_size_is_per_quant_not_the_whole_repo():
    """Review finding: summing every file in a quant repo gave ~131 bpw here, so every real quant was filtered out."""
    files = mw.fetch_tree(UNSLOTH, lambda u: fixture("tree-unsloth-qwen3-30b-a3b-gguf.json"))
    assert mw.calculate_bpw(sum(f["size"] for f in files), QWEN3_30B_TOTAL) > 100
    variants = mw.weight_variants(files, "gguf")
    assert len(variants) == 26 and "BF16" in variants  # 25 single-file quants + the sharded BF16 folder
    assert variants["BF16"] == 61_095_803_424 and "README" not in "".join(variants)
    name, size, bpw = mw.pick_variant(variants, QWEN3_30B_TOTAL, 2.5)
    assert name == "Qwen3-30B-A3B-UD-IQ1_S" and bpw == pytest.approx(2.3695, abs=1e-3)
    assert mw.pick_variant(variants, QWEN3_30B_TOTAL, 4.6)[0] == "Qwen3-30B-A3B-Q4_K_S"  # largest under the cap
    assert mw.pick_variant(variants, QWEN3_30B_TOTAL, 1.0) is None


def test_shards_of_one_quant_count_together_and_mmproj_is_not_weights():
    v = mw.weight_variants([{"path": "M-Q4_K_M-00001-of-00002.gguf", "size": 5}, {"path": "M-Q4_K_M-00002-of-00002.gguf", "size": 6},
                            {"path": "M-Q8_0.gguf", "size": 20}, {"path": "mmproj-F16.gguf", "size": 99},
                            {"path": "bad.gguf", "size": "big"}, {"path": "neg.gguf", "size": -1}], "gguf")
    assert v == {"M-Q4_K_M": 11, "M-Q8_0": 20}


def test_a_real_mlx_repo_is_mlx_by_its_tag_and_sized_by_its_safetensors():
    """Review finding: MLX/AWQ/GPTQ/EXL3/NVFP4 ship as .safetensors; extension matching never found them."""
    files = mw.fetch_tree("x", lambda u: fixture("tree-mlx-community-qwen3-30b-a3b-4bit.json"))
    assert mw.detect_format("mlx-community/Qwen3-30B-A3B-4bit", ["mlx", "safetensors"], files, ["gguf", "mlx"]) == "mlx"
    assert mw.weight_variants(files, "mlx") == {"": 17_174_780_668}  # tokenizer/config/merges don't count


@pytest.mark.parametrize("repo,tags,wanted,fmt", [
    ("cyankiwi/Qwen3-Coder-30B-A3B-Instruct-AWQ-4bit", ["safetensors"], ["awq"], "awq"),
    ("x/Model-GPTQ-Int4", [], ["gptq"], "gptq"),
    ("turboderp/Model-exl3", [], ["exl3"], "exl3"),
    ("nvidia/Model-NVFP4", [], ["nvfp4"], "nvfp4"),
    ("mlx-community/Model-4bit", ["mlx"], ["awq", "mlx"], "mlx"),        # one of the wanted, in the entry's order
    ("mlx-community/Model-4bit", ["mlx"], ["gguf"], None),                # not wanted
    ("x/Model-awqward", [], ["awq"], None),                               # a whole name token, not a substring
])
def test_safetensors_formats_come_from_tags_or_the_name(repo, tags, wanted, fmt):
    files = [{"path": "model.safetensors", "size": 1}]
    assert mw.detect_format(repo, tags, files, wanted) == fmt


def test_the_detected_format_is_one_the_entry_wants_even_when_another_comes_first():
    """Review finding: the first recognised file's format was returned, wanted or not."""
    files = [{"path": "a.safetensors", "size": 1}, {"path": "b.gguf", "size": 1}]
    assert mw.detect_format("x/Model-MLX", ["mlx"], files, ["gguf"]) == "gguf"
    assert mw.detect_format("x/Model-MLX", ["mlx"], files, ["mlx", "gguf"]) == "mlx"


def test_bin_and_pt_weights_are_never_a_format():
    files = [{"path": "pytorch_model.bin", "size": 9}, {"path": "model.pt", "size": 9}]
    for fmt in ("gguf", "mlx", "awq"):
        assert mw.detect_format("x/Model-mlx-awq-gguf", ["mlx", "awq", "gguf"], files, [fmt]) is None


# ── fit: every machine, the 512 GB class, MoE streaming ─────────────────────

def test_fit_names_every_machine_and_the_512_gb_class():
    text = mw.get_fit_text(10 * GB, {"mac-mini-1": 16, "big": 64}, 100, 100)
    assert text == "big 64 GB: fits in RAM; mac-mini-1 16 GB: fits in RAM; 512 GB class: fits in RAM"


def test_a_moe_too_big_for_ram_fits_only_by_streaming_experts():
    # 60 GB model, 10% active: 6 GB of active experts fit 16 GB (12.8 usable); the whole fits only the 512 GB class
    text = mw.get_fit_text(60 * GB, {"mac-mini-1": 16}, QWEN3_30B_TOTAL, QWEN3_30B_TOTAL // 10)
    assert text == "mac-mini-1 16 GB: only by streaming experts from SSD; 512 GB class: fits in RAM"


def test_a_dense_model_too_big_for_ram_does_not_fit_and_never_streams():
    text = mw.get_fit_text(60 * GB, {"mac-mini-1": 16}, 100, 100)
    assert text.startswith("mac-mini-1 16 GB: doesn't fit (needs 60 GB)")


def test_a_moe_whose_active_part_is_too_big_does_not_fit():
    assert mw.fit_on(600 * GB, 16, 100, 50) == "doesn't fit (needs 600 GB)"
    assert mw.fit_on(600 * GB, 512, 100, 50) == "only by streaming experts from SSD"


def test_the_fit_line_is_at_the_80_percent_headroom():
    assert mw.fit_on(int(12.8 * GB), 16, 1, 1) == "fits in RAM"
    assert mw.fit_on(int(12.9 * GB), 16, 1, 1).startswith("doesn't fit")


def test_format_notes():
    assert [mw.get_format_note(f) for f in ("exl3", "nvfp4", "awq", "mlx", "gguf", "gptq")] == [
        "needs NVIDIA/CUDA", "needs NVIDIA/CUDA", "needs NVIDIA/CUDA", "Apple Silicon only", "runs anywhere", ""]


# ── run: telling ────────────────────────────────────────────────────────────

def test_a_new_quant_is_told_once_with_everything_the_owner_needs(env):
    hf = one_good_repo()
    out = env["run"](hf)
    assert out == {"fetched_entries": 1, "new_models": 1, "updated_models": 0, "errors": []}
    (title, msg), = env["told"]
    assert title == "Model watch: 1 new model"
    assert UNSLOTH in msg and "UD-IQ1_S" in msg and "unsloth (trusted)" in msg and "gguf" in msg
    assert "2.4 bpw" in msg and "runs anywhere" in msg and "mac-mini-2012 16 GB: fits in RAM" in msg
    assert "512 GB class: fits in RAM" in msg


def test_the_same_repo_on_a_second_unchanged_run_is_silent_and_fetches_no_tree(env):
    """Review finding: every run re-fetched every result's tree, even repos already told and unchanged."""
    hf = one_good_repo()
    env["run"](hf)
    hf.calls.clear()
    env["run"](hf)
    assert len(env["told"]) == 1 and hf.tree_calls() == []


def test_an_updated_repo_is_told_once_more_then_silent(env):
    env["run"](one_good_repo(modified="2026-11-15T00:00:00.000Z"))
    out = env["run"](one_good_repo(modified="2026-12-01T00:00:00.000Z"))
    assert out["updated_models"] == 1 and env["told"][-1][0] == "Model watch: 1 model updated"
    assert "updated: 2026-12-01" in env["told"][-1][1]
    env["run"](one_good_repo(modified="2026-12-01T00:00:00.000Z"))
    assert len(env["told"]) == 2


def test_an_unverified_uploader_is_still_told_and_labelled(env):
    """Was vacuous before (its assertions sat under `if told`)."""
    env["run"](one_good_repo(repo="someone/Qwen3-30B-A3B-GGUF"))
    assert len(env["told"]) == 1 and "someone (unverified)" in env["told"][0][1]


def test_an_author_missing_from_the_answer_is_read_from_the_repo_id(env):
    env["run"](one_good_repo(author=False))
    assert "unsloth (trusted)" in env["told"][0][1]


def test_several_new_models_make_one_tell_naming_each(env):
    """Was vacuous before."""
    repos = ["unsloth/Qwen3-30B-A3B-GGUF", "bartowski/Qwen3-30B-A3B-GGUF", "lmstudio-community/Qwen3-30B-A3B-GGUF"]
    hf = FakeHF(search={"Qwen3-30B-A3B": [result(r) for r in repos]},
                trees={r: gguf_tree(("M-IQ1_S.gguf", SMALL_QUANT)) for r in repos})
    assert env["run"](hf)["new_models"] == 3
    (title, msg), = env["told"]
    assert title == "Model watch: 3 new models" and all(r in msg for r in repos)


def test_the_size_derived_bpw_is_reported_not_the_names(env):
    """A repo named 2-bit whose files work out to 4 bpw: reported (and judged) at 4."""
    name = "unsloth/Qwen3-30B-A3B-2bit-GGUF"
    four_bpw = int(4.0 * QWEN3_30B_TOTAL / 8)
    hf = FakeHF(search={"Qwen3-30B-A3B": [result(name)]}, trees={name: gguf_tree(("M-2bit.gguf", four_bpw))})
    env["run"](hf)
    assert env["told"] == []                      # over the 2.5 cap, whatever the name says
    env["run"](hf, max_bpw=8.5)
    state = json.loads((env["tmp"] / "model-watch" / "models.json").read_text())
    assert state[name]["bpw"] == 4.0 and "4.0 bpw" in env["told"][0][1]


def test_exclude_words_veto_a_candidate_before_any_tree_call(env):
    bad = "huihui-ai/Qwen3-30B-A3B-abliterated"
    hf = FakeHF(search={"Qwen3-30B-A3B": [result(bad)]}, trees={bad: gguf_tree(("M.gguf", SMALL_QUANT))})
    env["run"](hf)
    assert env["told"] == [] and hf.tree_calls() == []


def test_a_repo_matched_by_two_entries_is_fetched_once(env):
    two = watchlist()
    two["entries"].append({**two["entries"][0], "name": "again"})
    env["wl"].write_text(json.dumps(two))
    hf = one_good_repo()
    mw.run(env["wl"], env["mc"], get_hf=hf, today="2026-12-14")
    assert len(hf.tree_calls()) == 1 and len(env["told"]) == 1


def test_one_tree_call_per_candidate_even_with_thousands_of_files(env):
    files = [(f"shard/M-Q2_K-{i:05d}-of-03000.gguf", SMALL_QUANT // 3000) for i in range(3000)]
    hf = FakeHF(search={"Qwen3-30B-A3B": [result(UNSLOTH)]}, trees={UNSLOTH: gguf_tree(*files)})
    env["run"](hf)
    assert len(hf.tree_calls()) == 1 and len(env["told"]) == 1
    state = json.loads((env["tmp"] / "model-watch" / "models.json").read_text())
    assert state[UNSLOTH]["size_bytes"] == (SMALL_QUANT // 3000) * 3000 and state[UNSLOTH]["variant"] == "shard"


# ── run: failures ───────────────────────────────────────────────────────────

def test_a_failed_search_is_reported_and_leaves_prior_state_alone(env):
    env["run"](one_good_repo())
    before = (env["tmp"] / "model-watch" / "models.json").read_text()
    out = env["run"](FakeHF(fail="search="))
    assert out["errors"] and "HF API error" in out["errors"][0]
    assert (env["tmp"] / "model-watch" / "models.json").read_text() == before and len(env["told"]) == 1


def test_one_entry_failing_does_not_stop_the_others(env):
    two = watchlist()
    two["entries"].insert(0, {**two["entries"][0], "name": "broken", "query": "broken-query"})
    env["wl"].write_text(json.dumps(two))
    hf = one_good_repo()
    hf.fail = "broken-query"
    out = mw.run(env["wl"], env["mc"], get_hf=hf, today="2026-12-14")
    assert len(out["errors"]) == 1 and out["new_models"] == 1


def test_a_failed_tree_skips_only_that_repo_and_it_is_retried_next_run(env):
    hf = one_good_repo()
    hf.fail = "/tree/"
    assert env["run"](hf)["new_models"] == 0 and env["told"] == []
    hf.fail = None
    assert env["run"](hf)["new_models"] == 1


def test_a_delisted_repo_is_neither_an_error_nor_retold(env):
    env["run"](one_good_repo())
    out = env["run"](FakeHF(search={"Qwen3-30B-A3B": []}))
    assert out["errors"] == [] and len(env["told"]) == 1


def test_a_corrupt_state_file_reads_as_empty(env):
    (env["tmp"] / "model-watch").mkdir()
    (env["tmp"] / "model-watch" / "models.json").write_text("{not json")
    assert env["run"](one_good_repo())["new_models"] == 1


def test_the_state_write_goes_through_a_temp_file_and_replace(env, monkeypatch):
    """Atomic: the data is written to a temp file in the same folder, then os.replace'd over the real one."""
    replaced = []
    real = mw.os.replace
    monkeypatch.setattr(mw.os, "replace", lambda a, b: replaced.append((Path(a), Path(b))) or real(a, b))
    env["run"](one_good_repo())
    (tmp, final), = replaced
    assert final == env["tmp"] / "model-watch" / "models.json" and tmp.parent == final.parent and tmp != final
    assert not tmp.exists() and UNSLOTH in json.loads(final.read_text())


# ── watchlist validation ────────────────────────────────────────────────────

def test_a_missing_watchlist_is_refused_before_any_hf_call(env):
    env["wl"].unlink()
    hf = FakeHF()
    with pytest.raises(mw.WatchlistError):
        mw.run(env["wl"], env["mc"], get_hf=hf)
    assert hf.calls == []


@pytest.mark.parametrize("field,value", [("max_bpw", "2.5"), ("trusted_authors", "bartowski"), ("want_formats", ["bin"]),
                                         ("exclude", [1]), ("total_params", 0), ("active_params", "3B"), ("query", "")])
def test_a_bad_field_is_refused_by_name(env, field, value):
    hf = FakeHF()
    with pytest.raises(mw.WatchlistError, match=field):
        env["run"](hf, **{field: value})
    assert hf.calls == []


# ── main: what run_colony calls ─────────────────────────────────────────────

def test_main_with_no_arguments_runs_and_never_reads_the_callers_argv(env, monkeypatch):
    """Review findings: add_subparsers(default=...) raised TypeError on every call; a bare call had no --watchlist;
    argv=None parsed run_colony's own sys.argv."""
    seen = []
    monkeypatch.setattr(mw, "default_watchlist", lambda: env["wl"])
    monkeypatch.setattr(mw, "default_machines", lambda: env["mc"])
    monkeypatch.setattr(mw, "run", lambda w, m: seen.append((w, m)) or {"errors": []})
    monkeypatch.setattr(sys, "argv", ["run_colony.py", "--some-colony-flag"])
    assert mw.main() == 0 and mw.main([]) == 0 and mw.main(["run"]) == 0
    assert seen == [(env["wl"], env["mc"])] * 3


def test_main_returns_codes_instead_of_raising_or_exiting(env, monkeypatch):
    monkeypatch.setattr(mw, "run", lambda w, m: {"errors": ["x"]})
    assert mw.main(["run", "--watchlist", str(env["wl"]), "--machines", str(env["mc"])]) == 1
    assert mw.main(["--bogus"]) == 2                         # argparse's exit turned into a return code

    def bad(w, m):
        raise mw.WatchlistError("no")
    monkeypatch.setattr(mw, "run", bad)
    assert mw.main(["run", "--watchlist", "w", "--machines", "m"]) == 2

    def boom(w, m):
        raise RuntimeError("boom")
    monkeypatch.setattr(mw, "run", boom)
    assert mw.main(["run", "--watchlist", "w", "--machines", "m"]) == 1


def test_main_run_end_to_end_on_files(env, monkeypatch, capsys):
    monkeypatch.setattr(mw, "http_json", one_good_repo())
    monkeypatch.setattr(mw, "run", lambda w, m, _run=mw.run: _run(w, m, get_hf=mw.http_json, today="2026-12-14"))
    assert mw.main(["run", "--watchlist", str(env["wl"]), "--machines", str(env["mc"])]) == 0
    assert json.loads(capsys.readouterr().out)["new_models"] == 1
    assert mw.main(["show"]) == 0 and UNSLOTH in capsys.readouterr().out


def test_the_state_and_alert_carry_the_model_name_and_size_in_gb(env):
    env["run"](one_good_repo())
    state = json.loads((env["tmp"] / "model-watch" / "models.json").read_text())[UNSLOTH]
    assert state["model_name"] == "Qwen3-30B-A3B-GGUF" and state["author"] == "unsloth"
    assert f"{SMALL_QUANT / GB:.1f} GB" == "8.5 GB" and ", 8.5 GB, 2.4 bpw," in env["told"][0][1]
