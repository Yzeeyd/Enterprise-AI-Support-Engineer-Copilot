import argparse
import json
from pathlib import Path

from ranx import Qrels, Run, evaluate

from app.backend.embeddings import (
    get_embeddings_model
)

from app.backend.rag.hybrid_retriever import (
    HybridRetriever
)

from app.backend.search.client import (
    get_opensearch_client
)


QUESTIONS_PATH = (
    Path(__file__).parent
    / "questions.json"
)


METRICS = [
    "hit_rate@1",
    "hit_rate@3",
    "hit_rate@5",
    "mrr@5",
    "ndcg@5"
]


def load_questions(lang: str = "all"):
    with open(
        QUESTIONS_PATH,
        "r",
        encoding="utf-8"
    ) as file:
        questions = json.load(file)

    if lang != "all":
        questions = [q for q in questions if q.get("lang") == lang]

    return questions


def score_queries(qrels_data: dict, run_data: dict, query_ids: list) -> dict:
    """Compute retrieval metrics for a subset of queries."""

    qrels = Qrels({qid: qrels_data[qid] for qid in query_ids})
    run = Run({qid: run_data[qid] for qid in query_ids})

    scores = evaluate(qrels, run, METRICS)

    # ranx returns a float when only one metric is asked for
    return {metric: float(scores[metric]) for metric in METRICS}


def parse_args():
    parser = argparse.ArgumentParser(
        description="Document-level retrieval evaluation"
    )
    parser.add_argument(
        "--lang",
        choices=["all", "ar", "en"],
        default="all",
        help="Evaluate only questions in this language",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to save metrics and top-1 misses as JSON",
    )
    return parser.parse_args()


def main():

    args = parse_args()
    output_path = args.output

    questions = load_questions(args.lang)

    client = get_opensearch_client()

    embeddings = get_embeddings_model()

    retriever = HybridRetriever(
        client=client,
        embedding_model=embeddings
    )


    qrels_data = {}
    run_data = {}

    top1_misses = []


    for item in questions:

        query_id = item["id"]

        expected_documents = set(
            item["expected_documents"]
        )


        # Ground-truth documents
        qrels_data[query_id] = {
            document_id: 1
            for document_id
            in expected_documents
        }


        # Run real hybrid retrieval
        results = retriever.retrieve(
            query=item["question"],
            k=5
        )


        # Documents returned by retriever
        retrieved_documents = []

        for hit in results:

            document_id = (
                hit["_source"]["document_id"]
            )

            if document_id not in retrieved_documents:

                retrieved_documents.append(
                    document_id
                )


        # -----------------------------
        # Top-1 Error Analysis
        # -----------------------------

        top1_document = (
            retrieved_documents[0]
            if retrieved_documents
            else None
        )


        if top1_document not in expected_documents:

            expected_rank = None

            for rank, document_id in enumerate(
                retrieved_documents,
                start=1
            ):

                if document_id in expected_documents:

                    expected_rank = rank

                    break


            top1_misses.append(
                {
                    "id": query_id,

                    "question":
                        item["question"],

                    "expected":
                        item[
                            "expected_documents"
                        ],

                    "top1":
                        top1_document,

                    "expected_rank":
                        expected_rank
                }
            )


        # -----------------------------
        # Prepare run for ranx
        # -----------------------------

        documents = {}


        for hit in results:

            document_id = (
                hit["_source"]["document_id"]
            )

            score = float(
                hit["_score"]
            )


            # Multiple chunks may belong
            # to the same document.
            #
            # For document-level evaluation,
            # keep the highest score.
            if (
                document_id not in documents
                or
                score > documents[document_id]
            ):

                documents[document_id] = score


        run_data[query_id] = documents


    # -----------------------------
    # Calculate retrieval metrics
    # (overall + per language)
    # -----------------------------

    groups = {"all": [q["id"] for q in questions]}

    for item in questions:
        lang = item.get("lang", "unknown")
        groups.setdefault(lang, []).append(item["id"])

    report = {}

    for group, query_ids in groups.items():
        scores = score_queries(qrels_data, run_data, query_ids)
        report[group] = {"queries": len(query_ids), **scores}


    # -----------------------------
    # Print results
    # -----------------------------

    print(
        "\nRetrieval Evaluation"
    )

    print(
        "=" * 40
    )

    for group, result in report.items():

        print(f"\n[{group}]  queries: {result['queries']}")

        for metric in METRICS:
            print(f"{metric:<15} {result[metric]:.4f}")

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(
            json.dumps(
                {"metrics": report, "top1_misses": top1_misses},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"\nSaved results to {output_path}")


    # -----------------------------
    # Error Analysis
    # -----------------------------

    print(
        "\nTop-1 Error Analysis"
    )

    print(
        "=" * 40
    )


    if not top1_misses:

        print(
            "No Top-1 retrieval errors."
        )

    else:

        print(
            f"Top-1 misses: "
            f"{len(top1_misses)}"
        )


        for miss in top1_misses:

            print(
                "\n"
                + "-" * 40
            )

            print(
                f"Query ID: "
                f"{miss['id']}"
            )

            print(
                f"Question: "
                f"{miss['question']}"
            )


            print(
                "Expected:"
            )

            for document in miss["expected"]:

                print(
                    f"  - {document}"
                )


            print(
                f"Top-1 result: "
                f"{miss['top1']}"
            )


            if (
                miss["expected_rank"]
                is not None
            ):

                print(
                    f"Expected document rank: "
                    f"{miss['expected_rank']}"
                )

            else:

                print(
                    "Expected document was not "
                    "found in Top-5."
                )


if __name__ == "__main__":

    main()