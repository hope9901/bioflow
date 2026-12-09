"""Phase 2G — @stage retry / fault-tolerance tests."""
from __future__ import annotations

import pytest

from bioflow import MockBackend, set_backend, set_workspace, stage
from bioflow.core.runner import CommandResult


@pytest.fixture(autouse=True)
def _isolated_runtime(tmp_path):
    set_workspace(tmp_path / "ws")
    backend = MockBackend()
    set_backend(backend)
    yield backend


# ---------------------------------------------------------------------------
# Retry on failure
# ---------------------------------------------------------------------------

class TestStageRetry:

    def _make_flaky_backend(self, fail_first_n: int = 1):
        """Backend that fails the first N calls, then succeeds."""
        class Flaky:
            def __init__(self):
                self.calls = []

            def run(self, **kw):
                self.calls.append(dict(kw))
                if len(self.calls) <= fail_first_n:
                    return CommandResult(exit_code=1, stderr=f"flake #{len(self.calls)}")
                return CommandResult(exit_code=0)
        return Flaky()

    def test_retry_zero_no_retry(self):
        be = self._make_flaky_backend(fail_first_n=2)
        set_backend(be)

        @stage(image="x:1", cache=False, retry=0)
        def s(x):
            return f"echo {x}"

        r = s("a")
        assert not r.ok
        assert len(be.calls) == 1   # no retries

    def test_retry_succeeds_after_flake(self):
        be = self._make_flaky_backend(fail_first_n=2)
        set_backend(be)

        @stage(image="x:1", cache=False, retry=3)
        def s(x):
            return f"echo {x}"

        r = s("a")
        assert r.ok
        assert len(be.calls) == 3   # 2 fails + 1 success

    def test_retry_exhausted_returns_failure(self):
        be = self._make_flaky_backend(fail_first_n=99)   # always fail
        set_backend(be)

        @stage(image="x:1", cache=False, retry=2)
        def s(x):
            return f"echo {x}"

        r = s("a")
        assert not r.ok
        # 1 + 2 retries = 3 total attempts
        assert len(be.calls) == 3

    def test_success_first_try_no_extra_calls(self):
        be = MockBackend()
        set_backend(be)

        @stage(image="x:1", cache=False, retry=5)
        def s(x):
            return f"echo {x}"

        s("a")
        # Only 1 call even though retry=5 was allowed
        assert len(be.calls) == 1


# ---------------------------------------------------------------------------
# Retries keep the declared resources (``retry_with`` was removed in 0.4.1)
# ---------------------------------------------------------------------------

class TestRetryResources:

    def _record_resources_backend(self, fail_first_n=2):
        """Backend that captures cpu/ram_gb for each call and fails N times."""
        class Recorder:
            def __init__(self):
                self.calls = []
            def run(self, **kw):
                self.calls.append((kw["cpu"], kw["ram_gb"]))
                if len(self.calls) <= fail_first_n:
                    return CommandResult(exit_code=1, stderr="oom")
                return CommandResult(exit_code=0)
        return Recorder()

    def test_retries_use_the_declared_resources(self):
        be = self._record_resources_backend(fail_first_n=1)
        set_backend(be)

        @stage(image="x:1", cache=False,
               cpu=2, ram_gb=4.0, retry=2)
        def s(x): return f"echo {x}"

        s("a")
        assert be.calls == [(2, 4.0), (2, 4.0)]

    def test_retry_with_is_ignored_with_a_deprecation_warning(self):
        be = self._record_resources_backend(fail_first_n=2)
        set_backend(be)

        with pytest.warns(DeprecationWarning, match="retry_with"):
            @stage(image="x:1", cache=False,
                   cpu=2, ram_gb=4.0,
                   retry=3, retry_with={"ram_gb": "2x", "cpu": 16})
            def s(x): return f"echo {x}"

        assert s("a").ok
        # No bumping: every attempt keeps cpu=2, ram_gb=4.0.
        assert be.calls == [(2, 4.0)] * 3

    def test_no_warning_without_retry_with(self, recwarn):
        @stage(image="x:1", cache=False, retry=2)
        def s(x): return f"echo {x}"

        assert not [w for w in recwarn if issubclass(w.category, DeprecationWarning)]


# ---------------------------------------------------------------------------
# Cache interaction — successful retry should still cache
# ---------------------------------------------------------------------------

class TestRetryCacheInteraction:

    def test_successful_retry_writes_cache(self, tmp_path):
        class Flaky:
            def __init__(self): self.calls = 0
            def run(self, **kw):
                self.calls += 1
                if self.calls == 1:
                    return CommandResult(exit_code=1, stderr="first try fail")
                return CommandResult(exit_code=0)
        be = Flaky()
        set_backend(be)

        @stage(image="x:1", cache=True, retry=2)
        def s(x): return f"echo {x}"

        r1 = s("a")
        assert r1.ok and r1.cached is False
        assert be.calls == 2

        # Second invocation must be cached → 0 backend calls
        r2 = s("a")
        assert r2.ok and r2.cached is True
        assert be.calls == 2

    def test_failed_retry_does_not_poison_cache(self, tmp_path):
        class AlwaysFail:
            def __init__(self): self.calls = 0
            def run(self, **kw):
                self.calls += 1
                return CommandResult(exit_code=1, stderr="boom")
        be = AlwaysFail()
        set_backend(be)

        @stage(image="x:1", cache=True, retry=2)
        def s(x): return f"echo {x}"

        r1 = s("a")
        assert not r1.ok
        # 1 + 2 retries = 3 calls
        assert be.calls == 3

        # Re-running goes through retries again, NOT cached as success
        r2 = s("a")
        assert not r2.ok
        assert be.calls == 6
