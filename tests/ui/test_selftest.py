"""The packaged-build self-test is part of the release process."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication

from leafkit.selftest import run_self_test


def test_packaged_self_test_passes(qapp: QApplication, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_self_test(qapp) == 0
    assert "self-test: OK" in capsys.readouterr().out
