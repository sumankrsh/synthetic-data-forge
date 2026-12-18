from __future__ import annotations

from pathlib import Path

import pytest

from data_forge.contract import load_contract
from data_forge.forge import forge

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "insurance"
CONTRACT = EXAMPLES / "contract.yaml"
REFERENCE = EXAMPLES / "reference"
MASKED = EXAMPLES / "masked_extract"


@pytest.fixture(scope="session")
def contract():
    return load_contract(CONTRACT)


@pytest.fixture(scope="session")
def generated(tmp_path_factory, contract):
    out = tmp_path_factory.mktemp("forge") / "out"
    return forge(contract, out)
