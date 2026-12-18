"""Record real CLI output into docs/demo.svg.

Run from the project root:  python scripts/make_demo.py
"""

from __future__ import annotations

import io
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from rich.console import Console
from typer.testing import CliRunner

from data_forge import cli

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = [
    "data-forge generate examples/insurance/contract.yaml -o out",
    "python examples/insurance/pipeline.py out caught.csv",
    "data-forge score out --caught caught.csv",
]


def main() -> None:
    console = Console(record=True, width=100, file=io.StringIO(), force_terminal=True, highlight=False)
    cli.console = console
    cli.err = console
    os.chdir(ROOT)
    shutil.rmtree("out", ignore_errors=True)
    for command in COMMANDS:
        console.print(f"[bold green]$[/bold green] [bold]{command}[/bold]")
        args = shlex.split(command)
        if args[0] == "python":
            proc = subprocess.run([sys.executable, *args[1:]], capture_output=True, text=True, check=True)
            console.print(proc.stdout.rstrip())
        else:
            result = CliRunner().invoke(cli.app, args[1:])
            if result.exception and not isinstance(result.exception, SystemExit):
                raise result.exception
        console.print()
    (ROOT / "docs").mkdir(exist_ok=True)
    console.save_svg(str(ROOT / "docs" / "demo.svg"), title="synthetic-data-forge")
    print("wrote docs/demo.svg")


if __name__ == "__main__":
    main()
