import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from newspaper_kaggle_coordinator import advance, RejectedSubmission


def job():
    return {"ref": "owner/eureka-ocr-gpu-example", "dataset_ref": "owner/eureka-ocr-data-example",
            "stage": "prepared"}


def test_separate_private_resources_and_restart(tmp_path):
    cli = Mock(owner="owner")
    cli.dataset_status.return_value = None
    state = job()
    advance(cli, tmp_path, state)
    assert state["stage"] == "dataset_requested"
    cli.submit.assert_called_once_with("datasets", "create", "-p", tmp_path / "dataset", "-t", "-q")
    cli.dataset_status.return_value = "ready"
    (tmp_path / "metadata").mkdir()
    (tmp_path / "metadata" / "dataset-metadata.json").write_text(json.dumps({"info": {"isPrivate": True}}))
    advance(cli, tmp_path, state)
    assert state["stage"] == "dataset_ready"
    cli.kernel_status.return_value = None
    advance(cli, tmp_path, state)
    assert state["stage"] == "kernel_requested"
    assert cli.submit.call_count == 2
    assert cli.submit.call_args.args[-4:] == ("--accelerator", "NvidiaTeslaT4", "-t", "3600")
    cli.kernel_status.return_value = "RUNNING"
    # Resume from the persisted state, without repeating an accepted submission.
    state = json.loads((tmp_path / "state.json").read_text())
    advance(cli, tmp_path, state)
    assert state["stage"] == "running"
    assert cli.submit.call_count == 2


def test_public_dataset_rejected_before_notebook_submission(tmp_path):
    cli = Mock(owner="owner")
    state = job()
    state["stage"] = "dataset_requested"
    cli.dataset_status.return_value = "ready"
    (tmp_path / "metadata").mkdir()
    (tmp_path / "metadata" / "dataset-metadata.json").write_text(json.dumps({"info": {"isPrivate": False}}))
    with pytest.raises(ValueError, match="not private"):
        advance(cli, tmp_path, state)
    cli.submit.assert_not_called()


def test_explicit_quota_rejection_leaves_queue_with_backoff(tmp_path):
    cli = Mock(owner="owner")
    cli.dataset_status.return_value = None
    cli.submit.side_effect = RejectedSubmission(429)
    state = job()
    with pytest.raises(RejectedSubmission):
        advance(cli, tmp_path, state)
    assert state["stage"] == "prepared"
    assert state["retry_at"] > 0
    advance(cli, tmp_path, state)
    cli.submit.assert_called_once()


def test_ambiguous_submissions_are_not_repeated(tmp_path):
    cli = Mock(owner="owner")
    cli.dataset_status.return_value = None
    cli.submit.side_effect = RuntimeError("network outcome uncertain")
    state = job()
    with pytest.raises(RuntimeError):
        advance(cli, tmp_path, state)
    assert state["stage"] == "dataset_requested"
    advance(cli, tmp_path, state)
    cli.submit.assert_called_once()
