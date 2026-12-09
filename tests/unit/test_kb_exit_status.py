"""scrna_seq's kb stages must fail when kb produces no output.

kb-python 0.28.2 catches a failing subcommand, logs the traceback and still
exits 0 (``kb_python/main.py``: ``except Exception: logger.exception(...)``
followed by a ``finally`` and no non-zero exit).  Without a check, a failed
``kb ref`` / ``kb count`` was recorded — and cached — as a successful stage.
Each command now ends with ``test -s`` on the file the next stage reads.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from bioflow.recipes.single_cell.scrna_seq import kb_count, kb_ref

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")

# Mimics kb 0.28.2 on error: prints a traceback, writes nothing, exits 0.
_KB_FAILS_QUIETLY = 'echo "Traceback: An exception occurred" >&2\nexit 0\n'

# Writes what each subcommand produces (paths taken from its -i/-g/-o args).
_KB_SUCCEEDS = """\
cmd="$1"; shift
while [ $# -gt 0 ]; do
  case "$1" in -i) I="$2";; -g) G="$2";; -o) O="$2";; esac; shift
done
if [ "$cmd" = ref ]; then echo idx > "$I"; echo t2g > "$G"; fi
if [ "$cmd" = count ]; then mkdir -p "$O/counts_unfiltered"; echo mtx > "$O/counts_unfiltered/cells_x_genes.mtx"; fi
exit 0
"""


def _sh(tmp_path: Path, kb_script: str, cmd: str) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    kb = bin_dir / "kb"
    kb.write_text("#!/bin/sh\n" + kb_script)
    kb.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env, check=False)


def _ref_cmd(tmp_path: Path) -> str:
    out = tmp_path / "ref"
    out.mkdir(exist_ok=True)
    return kb_ref.func(Path("/g.fa"), Path("/g.gtf"), out_dir=out)


def _count_cmd(tmp_path: Path) -> str:
    out = tmp_path / "count"
    out.mkdir(exist_ok=True)
    kbref = SimpleNamespace(out_dir=tmp_path / "ref")
    return kb_count.func(Path("/r1.fq.gz"), Path("/r2.fq.gz"), kbref, Path("/wl.txt"), out_dir=out)


@pytest.mark.parametrize("render", [_ref_cmd, _count_cmd], ids=["kb_ref", "kb_count"])
def test_kb_exit_0_without_output_fails_the_stage(tmp_path, render):
    proc = _sh(tmp_path, _KB_FAILS_QUIETLY, render(tmp_path))
    assert proc.returncode != 0
    assert "exception" in proc.stderr      # kb's own log still reaches the user


@pytest.mark.parametrize("render", [_ref_cmd, _count_cmd], ids=["kb_ref", "kb_count"])
def test_kb_success_still_passes(tmp_path, render):
    proc = _sh(tmp_path, _KB_SUCCEEDS, render(tmp_path))
    assert proc.returncode == 0, proc.stderr
