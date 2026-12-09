"""Every stage that pipes data between tools must run under ``set -o pipefail``.

Without it a ``bash -c 'producer | consumer'`` command exits with the
*consumer's* status.  If ``bwa mem`` / ``minimap2`` / ``bcftools view`` dies
part-way (OOM kill, bad index), ``samtools sort`` or ``bgzip`` still writes
whatever arrived and exits 0, so a truncated BAM/VCF is recorded as a
successful stage — and cached.  This guard renders every registered stage
command with mock arguments and fails on any data pipe in a ``bash -c`` body
that lacks ``set -o pipefail``.

Exempt by construction: pipes inside ``$(...)`` (their status is checked by
the surrounding ``&&``) and pipes in an ``if ...;`` condition, where
``pipefail`` would be *wrong* — ``producer | grep -q`` can SIGPIPE the
producer once grep has its match and flip the condition to false.
"""
from __future__ import annotations

import importlib.util
import re
import tempfile
from pathlib import Path

import pytest

from bioflow import recipes

_IC_PATH = Path(__file__).resolve().parents[1] / "integration" / "test_image_capabilities.py"


def _mock_args_fn():
    spec = importlib.util.spec_from_file_location("_imgcap_for_pipefail", _IC_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod._mock_args


def _rendered_commands():
    mock_args = _mock_args_fn()
    out_root = Path(tempfile.mkdtemp(prefix="pipefail_"))
    for rname in sorted(recipes.names()):
        for stage in getattr(recipes.get(rname), "stages", ()):
            args, kwargs = mock_args(stage.func)
            out_dir = out_root / f"{rname}.{stage.name}"
            out_dir.mkdir(parents=True, exist_ok=True)
            cmd = stage.func(*args, out_dir=out_dir, **kwargs)
            if isinstance(cmd, str):
                yield f"{rname}.{stage.name}", cmd


def _unguarded_data_pipe(body: str) -> bool:
    """True if *body* pipes data outside ``$(...)`` / ``if`` conditions."""
    body = re.sub(r"\$\([^)]*\)", "", body)            # command substitutions
    body = re.sub(r'"[^"]*"', '""', body)              # quoted args
    for segment in re.split(r"&&|\|\||;|\bthen\b|\belse\b", body):
        segment = segment.strip()
        if segment.startswith(("if ", "elif ", "while ")):
            continue
        if re.search(r"(?<!\|)\|(?!\|)", segment):
            return True
    return False


_CASES = list(_rendered_commands())

# Stages deliberately left without pipefail, with the reason.
_EXEMPT = {
    # A `;`-separated chain that only builds the Krona input text: each
    # step's status is discarded by `;` anyway and ktImportText's is the
    # stage's, so pipefail would change nothing.  Visualisation only.
    "metagenomics_profile.krona_chart",
}


def test_some_stage_commands_were_rendered():
    assert len(_CASES) > 50


@pytest.mark.parametrize("name,cmd", _CASES, ids=[n for n, _ in _CASES])
def test_data_pipes_run_under_pipefail(name, cmd):
    if name in _EXEMPT:
        pytest.skip("exempt: see _EXEMPT")
    for body in re.findall(r"bash -c '([^']*)'", cmd):
        if _unguarded_data_pipe(body):
            assert "set -o pipefail" in body, (
                f"{name}: a `bash -c` data pipe without `set -o pipefail` — a "
                f"failing producer would be reported as success:\n{body[:300]}"
            )


def test_guard_detects_the_pattern():
    assert _unguarded_data_pipe('bwa mem ref r1 r2 | samtools sort -o x.bam - && samtools index x.bam')
    assert not _unguarded_data_pipe('R1=$(ls d/*.fq.gz | head -1) && bwa mem ref "$R1" > x.sam')
    assert not _unguarded_data_pipe('if bcftools view -h "$RAW" | grep -q "^##INFO"; then X=1; fi')
