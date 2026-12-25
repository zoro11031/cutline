"""deepsec: every action and every tool this repo's CI runs is named by a commit id, not by a tag.

`actions/checkout@v4` and `ref: v0.5.2` name tags, and a tag can be moved: the code it then points at
runs on the runner with the job's token and workspace. A 40-hex commit id cannot be moved. Each one
is the commit the tag pointed at when it was pinned (the peeled commit, for an annotated tag), with
the tag kept in a trailing comment for whoever bumps it.

The workflows are parsed, so a quoted or flow-style step is read as the runner reads it. A checkout
of another repository with no `ref:` is reported too: it follows a branch, the most movable of all.

What python.yml downloads is checked against a hash kept in this repo: the Python packages and the Rust installer.
"""
import os
import re
import subprocess
import unittest
from pathlib import Path

import pytest
import yaml

ROOT = next((p for p in Path(__file__).resolve().parents if (p / ".forgejo" / "workflows").is_dir()), None)
if ROOT is None:   # the GitHub branch leaves the forge's CI files out
    raise unittest.SkipTest("this copy has no .forgejo/workflows")
WORKFLOWS = sorted((ROOT / ".forgejo" / "workflows").glob("*.yml"))
COMMIT = re.compile(r"[0-9a-f]{40}")


def movable(text):
    """What a workflow's text names that somebody else could repoint: (what, why) pairs."""
    bad = []
    for job in yaml.safe_load(text)["jobs"].values():
        for step in job.get("steps") or []:
            uses = step.get("uses")
            if uses is None:
                continue
            if not COMMIT.fullmatch(uses.rpartition("@")[2]):
                bad.append((uses, "an action by tag"))
            with_ = step.get("with") or {}
            if "repository" in with_ and not COMMIT.fullmatch(str(with_.get("ref", ""))):
                bad.append((with_["repository"], "a tool by tag or branch"))
    for line in text.splitlines():
        s = line.strip()
        if not s.startswith("#") and re.search(r"(uses: \S+@|ref: )[0-9a-f]{40}", s) \
                and not re.search(r"[0-9a-f]{40}\s+# \S", s):
            bad.append((s, "an id with nothing beside it"))
    return bad


def test_the_corpus_is_the_workflows_this_repo_runs__control():
    assert "python.yml" in {p.name for p in WORKFLOWS}
    steps = [s for p in WORKFLOWS for j in yaml.safe_load(p.read_text())["jobs"].values() for s in j["steps"]]
    assert len([s for s in steps if "uses" in s]) >= 3
    assert [s for s in steps if "repository" in (s.get("with") or {})], "the CI-Scope checkout is the subject"


def test_every_action_and_tool_is_named_by_a_commit():
    # One test over every workflow, not one per file: a file that was already pinned passes with or without the fix.
    assert [(p.name, *b) for p in WORKFLOWS for b in movable(p.read_text())] == []


ID = "0123456789abcdef0123456789abcdef01234567"
JOB = "on:\n  pull_request:\njobs:\n  t:\n    steps:\n"


@pytest.mark.parametrize("steps, why", [
    ("      - uses: actions/checkout@v4\n", "an action by tag"),
    (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n          ref: v0.5.2\n",
     "a tool by tag or branch"),
    (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n",
     "a tool by tag or branch"),
    (f"      - uses: actions/checkout@{ID}\n", "an id with nothing beside it"),
    (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n          ref: {ID}\n",
     "an id with nothing beside it"),
    (f"      - {{uses: 'actions/checkout@v4'}}\n", "an action by tag"),
], ids=["action-tag", "tool-tag", "tool-no-ref", "action-no-comment", "tool-no-comment", "flow-style"])
def test_the_check_reports_what_can_be_moved__control(steps, why):
    assert why in [w for _, w in movable(JOB + steps)]


def test_the_check_passes_a_workflow_pinned_throughout__control():
    pinned = (f"      - uses: actions/checkout@{ID} # v4\n        with:\n          repository: o/tool\n"
              f"          ref: {ID} # v0.5.2\n      - run: echo ok\n")
    assert movable(JOB + pinned) == []


def _python_yml():
    return yaml.safe_load((ROOT / ".forgejo" / "workflows" / "python.yml").read_text())


def _runs(job):
    return [s["run"] for s in _python_yml()["jobs"][job]["steps"] if "run" in s]


@pytest.mark.parametrize("job, listed", [("test", "tests/requirements-ci.txt"), ("qt", "tests/requirements-ci-qt.txt")])
def test_packages_are_installed_by_hash(job, listed):
    installs = [line for run in _runs(job) for line in run.splitlines() if "pip install" in line and "if [ -f" not in line]
    assert len(installs) == 1
    assert installs[0].endswith(f"pip install -q --require-hashes --only-binary=:all: -r {listed}")
    assert (ROOT / listed).is_file()


@pytest.mark.parametrize("job", ["test", "qt"])
def test_a_changed_rust_installer_is_refused_before_it_runs(job, tmp_path):
    """The step itself, on a machine with no cargo, given an installer that is not the pinned one."""
    (script,) = [run for run in _runs(job) if "rustup" in run]
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("sh", "bash", "mkdir", "mktemp", "flock", "sha256sum", "chmod", "rm", "cat"):
        (tools / name).symlink_to(next(p for d in ("/usr/bin", "/bin") if (p := Path(d) / name).exists()))
    # curl writes the payload to its -o file, or to stdout as the old pipe took it
    (tools / "curl").write_text('#!/bin/sh\nout=/dev/stdout\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && out=$2; shift; done\n'
                                'printf "#!/bin/sh\\n: > \\"$HOME/RAN\\"\\nexit 1\\n" > "$out"\n: > "$HOME/FETCHED"\n')
    (tools / "curl").chmod(0o755)
    env = {"PATH": str(tools), "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "GITHUB_PATH": os.devnull,
           "GITHUB_ENV": os.devnull, **{k: str(v) for k, v in _python_yml().get("env", {}).items()}}
    r = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert (tmp_path / "FETCHED").exists(), r.stderr
    assert not (tmp_path / "RAN").exists()
    assert r.returncode != 0
