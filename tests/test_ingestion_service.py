"""
Unit tests for incremental ingestion.

OpenSearch is replaced with an in-memory repository and PDF
loading is patched out, so these tests run in CI without any
infrastructure.
"""

import pytest
from langchain_core.documents import Document

from app.backend.ingestion import service as ingestion_module
from app.backend.ingestion.service import IngestionService


class InMemoryRepository:

    def __init__(self):
        self.chunks = {}
        self.deleted = []

    def document_exists(self, document_id):
        return document_id in self.chunks

    def delete_document(self, document_id):
        self.deleted.append(document_id)
        self.chunks.pop(document_id, None)

    def index_chunks(self, chunks, document_id):
        self.chunks[document_id] = chunks

    def refresh(self):
        pass


@pytest.fixture(autouse=True)
def fake_pdf_loader(monkeypatch):
    # Treat each "PDF" as one page of plain text.
    def load(paths):
        return [
            Document(
                page_content=open(path, encoding="utf-8").read(),
                metadata={"source": path, "page": 0},
            )
            for path in paths
        ]

    monkeypatch.setattr(ingestion_module, "load_pdf_docs", load)


@pytest.fixture
def setup(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    repo = InMemoryRepository()
    service = IngestionService(
        repository=repo,
        documents_root=docs,
        state_path=tmp_path / "state.json",
    )
    return docs, repo, service


def test_first_run_indexes_everything(setup):
    docs, repo, service = setup
    (docs / "a.pdf").write_text("سياسة كلمات المرور", encoding="utf-8")
    (docs / "b.pdf").write_text("VPN guide", encoding="utf-8")

    result = service.ingest_folder()

    assert sorted(result["new"]) == ["a.pdf", "b.pdf"]
    assert set(repo.chunks) == {"a.pdf", "b.pdf"}


def test_second_run_skips_unchanged_files(setup):
    docs, repo, service = setup
    (docs / "a.pdf").write_text("text", encoding="utf-8")
    service.ingest_folder()

    result = service.ingest_folder()

    assert result["unchanged"] == ["a.pdf"]
    assert result["new"] == []
    assert repo.deleted == []


def test_changed_file_replaces_old_chunks(setup):
    docs, repo, service = setup
    pdf = docs / "a.pdf"
    pdf.write_text("old text", encoding="utf-8")
    service.ingest_folder()

    pdf.write_text("new text", encoding="utf-8")
    result = service.ingest_folder()

    assert result["changed"] == ["a.pdf"]
    assert repo.deleted == ["a.pdf"]
    assert repo.chunks["a.pdf"][0].page_content == "new text"


def test_deleted_file_is_removed_from_index(setup):
    docs, repo, service = setup
    (docs / "a.pdf").write_text("keep", encoding="utf-8")
    (docs / "b.pdf").write_text("remove", encoding="utf-8")
    service.ingest_folder()

    (docs / "b.pdf").unlink()
    result = service.ingest_folder()

    assert result["deleted"] == ["b.pdf"]
    assert "b.pdf" not in repo.chunks
    assert "a.pdf" in repo.chunks


def test_document_missing_from_index_is_reindexed(setup):
    # State file says the file is indexed, but OpenSearch lost it
    # (for example after recreating the index).
    docs, repo, service = setup
    (docs / "a.pdf").write_text("text", encoding="utf-8")
    service.ingest_folder()

    repo.chunks.clear()
    result = service.ingest_folder()

    assert result["reindexed"] == ["a.pdf"]
    assert "a.pdf" in repo.chunks


def test_chunks_carry_document_id_and_hash(setup):
    docs, repo, service = setup
    (docs / "a.pdf").write_text("text", encoding="utf-8")

    service.ingest_folder()

    metadata = repo.chunks["a.pdf"][0].metadata
    assert metadata["document_id"] == "a.pdf"
    assert len(metadata["hash"]) == 64
