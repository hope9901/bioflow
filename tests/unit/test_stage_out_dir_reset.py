"""Each stage attempt starts from an empty out_dir.

Retries, and a rerun after a failed run (same cache key, no sentinel), reuse
the same out_dir.  Tools that resume from or refuse existing state then fail
the same way on every attempt: hifiasm reloads the truncated ``asm.*.bin`` a
dead attempt left, and kb-python refuses to start when its ``--tmp`` directory
exists — which is exactly what an OOM kill leaves behind, so the "2x RAM"
retry could never succeed.  ``_run_once`` now clears out_dir before rendering
the command for every attempt, re-rendering so helper files a stage function
writes (scripts, input lists) are recreated.
"""
from __future__ import annotations

import pytest

from bioflow import MockBackend, set_backend, set_workspace, stage
from bioflow.core.runner import CommandResult


@pytest.fixture(autouse=True)
def _isolated_runtime(tmp_path):
    set_workspace(tmp_path / "ws")
    set_backend(MockBackend())


class _LeavesDebris:
    """Backend that records out_dir's contents at each start, then leaves a
    partial file behind and fails for the first ``fail_first_n`` calls."""

    def __init__(self, seen_dirs: list, fail_first_n: int) -> None:
        self.seen_dirs = seen_dirs
        self.fail_first_n = fail_first_n
        self.listings: list[list[str]] = []

    def run(self, **_kw):
        out_dir = self.seen_dirs[-1]
        self.listings.append(sorted(p.name for p in out_dir.iterdir()))
        if len(self.listings) <= self.fail_first_n:
            (out_dir / "asm.ec.bin").write_bytes(b"truncated")
            (out_dir / "kbtmp").mkdir(exist_ok=True)
            return CommandResult(exit_code=137, stderr="killed")
        (out_dir / "result.txt").write_text("ok")
        return CommandResult(exit_code=0)


def _stage_writing_a_helper(seen_dirs: list, **stage_kw):
    @stage(image="x:1", **stage_kw)
    def s(x, *, out_dir):
        seen_dirs.append(out_dir)
        (out_dir / "analyze.py").write_text("print(1)")   # helper file
        return f"tool {x} {out_dir}/analyze.py"

    return s


def test_retry_starts_from_an_empty_out_dir_with_helpers_recreated():
    seen: list = []
    be = _LeavesDebris(seen, fail_first_n=1)
    set_backend(be)
    s = _stage_writing_a_helper(seen, cache=False, retry=2)

    r = s("a")

    assert r.ok
    # Attempt 2 sees only the re-rendered helper, not attempt 1's debris.
    assert be.listings == [["analyze.py"], ["analyze.py"]]


def test_rerun_after_a_failed_run_does_not_inherit_its_debris():
    seen: list = []
    be = _LeavesDebris(seen, fail_first_n=1)
    set_backend(be)
    s = _stage_writing_a_helper(seen, cache=True, retry=0)

    assert not s("a").ok            # fails, leaves debris in the cache dir
    assert seen[0] == seen[-1]      # same cache-keyed out_dir is reused ...
    r = s("a")                      # ... by the rerun (no sentinel → miss)

    assert r.ok
    assert be.listings == [["analyze.py"], ["analyze.py"]]


def test_cache_hit_keeps_the_successful_outputs():
    seen: list = []
    be = _LeavesDebris(seen, fail_first_n=0)
    set_backend(be)
    s = _stage_writing_a_helper(seen, cache=True, retry=0)

    first = s("a")
    second = s("a")

    assert first.ok and second.ok and second.cached
    assert len(be.listings) == 1    # no second container run
    assert (second.out_dir / "result.txt").read_text() == "ok"
