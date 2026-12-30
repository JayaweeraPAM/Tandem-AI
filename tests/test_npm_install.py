"""npm install by Tandem: one retry with fresh package lists, only for a version npm could not find."""
import json

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import buildcheck  # noqa: E402
import npm_install as n  # noqa: E402
from coding_engine import validation  # noqa: E402
from orchestrator import procs  # noqa: E402

ETARGET = ("npm error code ETARGET\nnpm error notarget No matching version found for @babel/types@^7.29.20.\n"
           "npm error A complete log of this run can be found in: C:\\x\\_logs\\1-debug-0.log\n")


class Npm:
    """procs.run stand-in: answers in order, remembers the commands."""
    def __init__(self, *answers):
        self.answers, self.cmds = list(answers), []

    def __call__(self, cmd, **k):
        self.cmds.append(cmd if isinstance(cmd, str) else " ".join(cmd))
        return self.answers.pop(0)

    def __enter__(self):
        self.old, procs.run = procs.run, self
        return self

    def __exit__(self, *a):
        procs.run = self.old


def _project(d):
    Path(d, "package.json").write_text(json.dumps({"scripts": {"build": "vite build"}, "dependencies": {"react": "1"},
                                                   "devDependencies": {"@vitejs/plugin-react": "4"}}))


def test_stale_lists_are_refreshed_once():
    with Npm((1, ETARGET, "ok"), (0, "added 60 packages", "ok")) as npm:
        assert n.install(".")[0] == 0
        assert len(npm.cmds) == 2 and "--prefer-online" not in npm.cmds[0] and npm.cmds[1].endswith(
            "--prefer-offline=false --prefer-online")
    with Npm((1, ETARGET, "ok"), (1, ETARGET, "ok")) as npm:      # the version really does not exist
        assert n.install(".")[0] == 1 and len(npm.cmds) == 2
    for answer in ((1, "npm error code ECONNRESET", "ok"), (0, "added 1", "ok"), (None, ETARGET, "timeout")):
        with Npm(answer) as npm:
            n.install(".")
            assert len(npm.cmds) == 1, answer
    assert n.reason(ETARGET) == "code ETARGET notarget No matching version found for @babel/types@^7.29.20."


def test_tandem_installs_what_the_coder_left_out():
    old, validation._npm = validation._npm, lambda: "npm.cmd"
    try:
        with tempfile.TemporaryDirectory() as d:
            with Npm() as npm:
                assert validation.ensure_installed(d) is None and not npm.cmds      # no package.json
            _project(d)
            assert n.missing(d) == ["react", "@vitejs/plugin-react"]
            with Npm((1, ETARGET, "ok"), (0, "added", "ok")):
                assert validation.ensure_installed(d)["ok"]
            with Npm((1, ETARGET, "ok"), (1, ETARGET, "ok")):
                r = validation.ensure_installed(d)
                assert not r["ok"] and r["fixable"] and "@babel/types" in r["output"]
            with Npm((1, "npm error code ECONNRESET", "ok")):
                assert not validation.ensure_installed(d)["fixable"]                # offline: not the coder's fault
            for name in n.missing(d):
                p = Path(d, "node_modules", name)
                p.mkdir(parents=True)
                (p / "package.json").write_text("{}")
            with Npm() as npm:
                assert validation.ensure_installed(d) is None and not npm.cmds
    finally:
        validation._npm = old


def test_engine_build_passes_after_a_good_install():
    with tempfile.TemporaryDirectory() as d:
        _project(d)
        with Npm((0, "added", "ok"), (0, "built", "ok")):
            assert buildcheck.run(d) == (True, "built", "")
        with Npm((0, "added", "ok"), (1, "boom", "ok")):
            assert buildcheck.run(d) == (False, "boom", "")
        with Npm((1, "npm error code E404", "ok")):
            assert buildcheck.run(d)[2] == ""
        with Npm((None, "", "stopped")):
            assert buildcheck.run(d)[2] == "stopped"


if __name__ == "__main__":
    test_stale_lists_are_refreshed_once()
    test_tandem_installs_what_the_coder_left_out()
    test_engine_build_passes_after_a_good_install()
    print("npm install tests passed")
