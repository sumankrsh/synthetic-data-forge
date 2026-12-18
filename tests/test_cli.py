from __future__ import annotations

import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from data_forge import cli

from .conftest import CONTRACT, EXAMPLES, MASKED, REFERENCE, ROOT

runner = CliRunner()


def run(*args):
    return runner.invoke(cli.app, [str(a) for a in args])


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "out"
    result = run("generate", CONTRACT, "-o", folder)
    assert result.exit_code == 0, result.output
    return folder


def test_generate_reports_what_it_wrote(out):
    result = run("generate", CONTRACT, "-o", out)  # rewriting its own folder is fine
    assert result.exit_code == 0
    assert "Planted 112 defects of 7 kinds" in result.output
    assert "Schema drift: 3 changes in drift/policies.csv" in result.output
    assert "Clean rows meet the contract: 0 violations" in result.output
    assert sorted(p.name for p in out.iterdir()) == [
        "claims.csv",
        "customers.csv",
        "defects.csv",
        "drift",
        "manifest.json",
        "policies.csv",
    ]


def test_generate_with_reference_and_report(tmp_path):
    report = tmp_path / "report.html"
    result = run("generate", CONTRACT, "-o", tmp_path / "o", "--real", REFERENCE, "--report", report)
    assert result.exit_code == 0, result.output
    assert "Privacy: 0 of 1,919 rows copy a real row" in result.output
    page = report.read_text()
    assert page.startswith("<!doctype html>") and "<script" not in page
    assert "Fidelity to the reference sample" in page and "annual_premium" in page


def test_privacy_command_fails_on_the_masked_extract():
    result = run("privacy", MASKED, "--real", REFERENCE, "--contract", CONTRACT)
    assert result.exit_code == 1
    assert "80 quasi copies, 3 copied identifiers" in result.output


def test_example_pipeline_and_score(out, tmp_path):
    caught = tmp_path / "caught.csv"
    subprocess.run([sys.executable, EXAMPLES / "pipeline.py", out, caught], check=True, capture_output=True)
    result = run("score", out, "--caught", caught)
    assert result.exit_code == 0
    assert "Caught 52 of 115 planted defects (45.2%)" in result.output
    assert "False alarms: 0 clean rows rejected" in result.output
    assert run("score", out, "--caught", caught, "--fail-under", 90).exit_code == 1


def test_report_command_writes_markdown(out, tmp_path):
    md = tmp_path / "r.md"
    result = run("report", out, "--contract", CONTRACT, "--real", REFERENCE, "-o", md)
    assert result.exit_code == 0
    text = md.read_text()
    assert "## Planted defects (the answer key)" in text and "## Privacy against" in text


def test_fidelity_and_kinds_commands(out):
    result = run("fidelity", out, "--contract", CONTRACT)
    assert result.exit_code == 0 and "Fidelity to the contract:" in result.output
    assert "late_record" in run("kinds").output


def test_errors_exit_2_with_a_message(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("tables: {t: {columns: {c: {type: decimal}}}}")
    result = run("generate", bad, "-o", tmp_path / "x")
    assert result.exit_code == 2
    assert run("score", tmp_path, "--caught", bad).exit_code == 2
    assert run("fidelity", tmp_path).exit_code == 2


def test_installed_command_runs(tmp_path):
    exe = os.path.join(os.path.dirname(sys.executable), "data-forge")
    if not os.path.exists(exe):
        pytest.skip("console script not installed")
    proc = subprocess.run([exe, "--version"], capture_output=True, text=True, cwd=ROOT)
    assert proc.returncode == 0 and "synthetic-data-forge 0.1.0" in proc.stdout
