from app.backend.ingestion.document_tracker import (
    calculate_file_hash,
    get_document_id,
    get_document_status,
    load_index_state,
    save_index_state,
)


def test_hash_changes_only_when_content_changes(tmp_path):
    pdf = tmp_path / "policy.pdf"

    pdf.write_bytes(b"version 1")
    first = calculate_file_hash(str(pdf))
    again = calculate_file_hash(str(pdf))

    pdf.write_bytes(b"version 2")
    second = calculate_file_hash(str(pdf))

    assert first == again
    assert first != second


def test_document_id_is_relative_to_root(tmp_path):
    nested = tmp_path / "hr" / "leave.pdf"
    nested.parent.mkdir()
    nested.write_bytes(b"x")

    assert get_document_id(str(nested), str(tmp_path)) == "hr/leave.pdf"


def test_document_status():
    state = {"a.pdf": {"hash": "111"}}

    assert get_document_status("b.pdf", "999", state) == "new"
    assert get_document_status("a.pdf", "111", state) == "unchanged"
    assert get_document_status("a.pdf", "222", state) == "changed"


def test_state_round_trip_keeps_arabic_names(tmp_path):
    state_path = tmp_path / "state" / "index_state.json"
    state = {"01_سياسة_كلمات_المرور.pdf": {"hash": "abc"}}

    save_index_state(state_path, state)

    assert load_index_state(state_path) == state


def test_missing_state_file_returns_empty(tmp_path):
    assert load_index_state(tmp_path / "missing.json") == {}
