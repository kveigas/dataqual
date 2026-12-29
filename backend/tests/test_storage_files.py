from __future__ import annotations

import os
from pathlib import Path

import pytest
from dataqual.ingestion import ImportService
from dataqual.schemas.imports import ImportConfig, ImportStatus
from dataqual.storage import files


def test_import_survives_a_brief_lock_on_the_new_folder(
    service: ImportService,
    config: ImportConfig,
    valid_csv: bytes,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real, failures = os.replace, [PermissionError(13, "in use"), PermissionError(13, "in use")]

    def briefly_locked(source: Path, target: Path) -> None:
        if source.is_dir() and failures:
            raise failures.pop()
        real(source, target)

    monkeypatch.setattr(files.os, "replace", briefly_locked)
    record = service.import_bytes("valid.csv", valid_csv, config)
    assert failures == []
    assert record.status == ImportStatus.ACCEPTED


def test_a_lasting_permission_problem_is_still_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def always_locked(source: Path, target: Path) -> None:
        raise PermissionError(13, "denied")

    monkeypatch.setattr(files, "RETRY_DELAYS", (0.0, 0.0))
    monkeypatch.setattr(files.os, "replace", always_locked)
    with pytest.raises(PermissionError):
        files.replace_path(tmp_path / "a", tmp_path / "b")
