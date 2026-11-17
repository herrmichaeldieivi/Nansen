"""WS3 — CaseStore can persist its cases to a JSON snapshot and reload them."""
import json

import pytest

from nansen.core.bus import EventBus
from nansen.core.case import CaseMutation
from nansen.core.case_store import CaseStore
from nansen.core.store import StoreCorruptError


def test_case_survives_reload(tmp_path):
    path = tmp_path / "cases.json"
    cases = CaseStore(bus=EventBus(), path=str(path))
    case = cases.create(student={"full_name": "Durable"})
    cid = case.case_id
    owner = f"student:{case.student.student_id}"
    out = cases.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                   patch={"tickets": [{"issue": "x"}]},
                                   expected_version=1))
    assert out.case.version == 2

    reopened = CaseStore(bus=EventBus(), path=str(path))
    loaded = reopened.get(cid)
    assert loaded.version == 2
    assert loaded.tickets == [{"issue": "x"}]
    assert loaded.student.student_id == case.student.student_id
    assert len(loaded.events) == 2

    # the reloaded store keeps enforcing the same gates
    with pytest.raises(Exception):
        reopened.apply(CaseMutation(case_id=cid, actor=owner, event="case.noted",
                                    patch={"admission.status": "ACCEPT"},
                                    expected_version=2))


def test_no_path_means_memory_only(tmp_path):
    cases = CaseStore(bus=EventBus())
    cases.create(student={"full_name": "Ephemeral"})
    assert list(tmp_path.iterdir()) == []


def test_corrupt_snapshot_is_refused(tmp_path):
    path = tmp_path / "cases.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(StoreCorruptError):
        CaseStore(bus=EventBus(), path=str(path))


def test_snapshot_shape_is_explicit(tmp_path):
    path = tmp_path / "cases.json"
    cases = CaseStore(bus=EventBus(), path=str(path))
    case = cases.create(student={"full_name": "Shape"})
    blob = json.loads(path.read_text(encoding="utf-8"))
    assert blob["version"] == 1
    assert set(blob["cases"]) == {case.case_id}
