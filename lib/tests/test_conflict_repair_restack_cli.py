"""conflict_repair.py restack <repo> <head> <base> (marvin#1680): the auto-restack's way into conflict repair."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conflict_repair  # noqa: E402

SCRIPT = Path(conflict_repair.__file__)


def test_repairs_against_the_base_pr_branch_not_main():
    seen = {}

    def fake_repair(repo, head, clone, base, run_tests=None, pr=None):
        seen.update(repo=repo, head=head, clone=clone, base=base, run_tests=run_tests)
        return {"outcome": "repaired", "detail": "both sides only added lines"}

    code, out = conflict_repair.restack_cli(["restack", "G-Eskayo/marvin", "ticket/2-b", "ticket/1-a"],
                                            do_repair=fake_repair, where_fn=lambda r: ("/clone", "main"))
    assert code == 0 and out["outcome"] == "repaired"
    assert seen == {"repo": "G-Eskayo/marvin", "head": "ticket/2-b", "clone": "/clone", "base": "ticket/1-a",
                    "run_tests": conflict_repair.default_tests}


def test_a_repair_that_declines_exits_1_with_its_reason():
    code, out = conflict_repair.restack_cli(["restack", "o/r", "b", "a"],
                                            do_repair=lambda *a, **k: {"outcome": "rebuild", "files": ["x.py"], "reason": "real conflict"},
                                            where_fn=lambda r: ("/clone", "main"))
    assert code == 1 and out["reason"] == "real conflict"


def test_a_crashing_repair_is_an_answer_not_a_traceback():
    def boom(*a, **k):
        raise RuntimeError("git exploded")
    code, out = conflict_repair.restack_cli(["restack", "o/r", "b", "a"], do_repair=boom, where_fn=lambda r: ("/clone", "main"))
    assert code == 1 and out["outcome"] == "error" and "git exploded" in out["reason"]


def test_no_clone_here():
    code, out = conflict_repair.restack_cli(["restack", "o/r", "b", "a"], do_repair=lambda *a, **k: 1 / 0, where_fn=lambda r: (None, "main"))
    assert code == 1 and out["outcome"] == "rebuild"


def test_bad_arguments_exit_2_and_print_usage_as_json():
    for argv in ([], ["restack", "o/r", "b"], ["repair", "o/r", "b", "a"], ["restack", "o/r", "", "a"]):
        assert conflict_repair.restack_cli(argv)[0] == 2
    p = subprocess.run([sys.executable, str(SCRIPT), "restack"], capture_output=True, text=True)
    assert p.returncode == 2
    assert json.loads(p.stdout.strip())["outcome"] == "error"
