from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
OLD_SAMPLE = ROOT / "ELA Grade 4 Week 1 Old.docx"
NEW_SAMPLE = ROOT / "#Week1_LevelD_ELA New.docx"


@pytest.fixture(scope="session")
def old_sample() -> Path:
    if not OLD_SAMPLE.exists():
        pytest.skip("sample Old.docx not present")
    return OLD_SAMPLE


@pytest.fixture(scope="session")
def new_sample() -> Path:
    if not NEW_SAMPLE.exists():
        pytest.skip("sample New.docx not present")
    return NEW_SAMPLE
