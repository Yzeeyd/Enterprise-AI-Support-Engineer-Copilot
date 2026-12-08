import json

import pytest

from eval import evaluate_retrieval as ev


def test_score_queries_on_a_known_ranking():
    qrels = {
        "q1": {"a.pdf": 1},
        "q2": {"b.pdf": 1},
    }
    run = {
        "q1": {"a.pdf": 0.9, "b.pdf": 0.1},  # correct doc at rank 1
        "q2": {"a.pdf": 0.9, "b.pdf": 0.5},  # correct doc at rank 2
    }

    scores = ev.score_queries(qrels, run, ["q1", "q2"])

    assert scores["hit_rate@1"] == pytest.approx(0.5)
    assert scores["hit_rate@3"] == pytest.approx(1.0)
    assert scores["mrr@5"] == pytest.approx((1 + 0.5) / 2)


def test_every_question_is_labeled_with_existing_documents():
    questions = ev.load_questions()
    documents = {
        path.name
        for path in (ev.QUESTIONS_PATH.parent.parent / "data/raw/doc").glob("*.pdf")
    }

    assert len({q["id"] for q in questions}) == len(questions)

    for q in questions:
        assert q["lang"] in {"ar", "en"}
        assert q["expected_documents"]
        assert set(q["expected_documents"]) <= documents, q["id"]


def test_main_reports_each_language(monkeypatch, tmp_path, capsys):
    # Fake retriever: always returns the first expected document,
    # so every metric should be 1.0.
    questions = {q["question"]: q for q in ev.load_questions()}

    class FakeRetriever:
        def __init__(self, **kwargs):
            pass

        def retrieve(self, query, k=5):
            doc = questions[query]["expected_documents"][0]
            return [{"_score": 1.0, "_source": {"document_id": doc}}]

    monkeypatch.setattr(ev, "HybridRetriever", FakeRetriever)
    monkeypatch.setattr(ev, "get_opensearch_client", lambda: None)
    monkeypatch.setattr(ev, "get_embeddings_model", lambda: None)

    output = tmp_path / "results.json"
    monkeypatch.setattr(
        "sys.argv", ["evaluate_retrieval", "--output", str(output)]
    )

    ev.main()

    report = json.loads(output.read_text(encoding="utf-8"))["metrics"]
    assert set(report) == {"all", "ar", "en"}
    assert report["ar"]["queries"] == 20
    assert report["en"]["queries"] == 10
    assert report["all"]["hit_rate@1"] == pytest.approx(1.0)
