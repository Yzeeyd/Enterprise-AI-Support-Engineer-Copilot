# Enterprise AI Support Engineer Copilot

A RAG assistant that answers IT-support and policy questions from a set of internal documents and cites the document it used. The knowledge base is Arabic; questions can be asked in Arabic or English and the model answers in the language of the question.

It runs in two modes with the same code:

- **Local:** Docker Compose + OpenSearch + Ollama
- **AWS:** S3/CloudFront (frontend), Lambda (FastAPI), Bedrock (LLM + embeddings), OpenSearch Serverless

**Demo:** https://d253hf6flplgb.cloudfront.net/ (public demo, don't enter real data)

> The 10 documents in `data/raw/doc` are synthetic, made for testing. They are not any company's real policies.

---

## How it works

```mermaid
flowchart LR
    UI[React UI\nS3 + CloudFront] -->|POST /api/v1/chat| L[Lambda\nFastAPI + Mangum]
    L -->|embed query| T[Bedrock\nTitan Embeddings V2]
    L -->|BM25 + kNN| OS[(OpenSearch\nServerless)]
    OS -->|top-k chunks| L
    L -->|context + question| Q[Bedrock\nQwen3 32B]
    Q -->|answer with citations| L
    L --> UI
```

**Retrieval.** One OpenSearch hybrid query runs BM25 (on `content`, `content.ar^2`, `content.en`) and a kNN vector search. BM25 catches exact terms like VPN, MFA, SLA; the vector side handles questions worded differently from the document.

The two result lists are fused by an OpenSearch search pipeline:

| | Local | AWS |
|---|---|---|
| Fusion | Reciprocal Rank Fusion (rank_constant 60) | min-max normalization + arithmetic mean (0.5 / 0.5) |
| LLM | Ollama, Qwen3.5 9B | Bedrock, Qwen3 32B |
| Embeddings | Ollama, Qwen3 Embedding | Titan Text Embeddings V2 (1024-d) |

The providers are picked with `LLM_PROVIDER`, `EMBEDDING_PROVIDER` and `OPENSEARCH_PROVIDER` (see `.env.example`).

**Generation.** The top chunks are numbered (`[1] file.pdf | Page 1`) and passed to the LLM with instructions to use only that context, cite sources as `[n]`, and say so when the context doesn't contain the answer.

**Ingestion.** Each PDF gets a stable ID (its path) and a SHA-256 hash stored in a state file. On each run:

| Situation | What happens |
|---|---|
| new file | load, chunk, embed, index |
| hash changed | delete old chunks, re-index |
| unchanged and in the index | skip |
| unchanged but missing from the index | re-index |
| file removed from the folder | delete its chunks and state |

So restarting the stack doesn't re-embed the whole knowledge base. Ingestion runs from the bootstrap job, not on API requests.

---

## Retrieval evaluation

`eval/questions.json` has 30 hand-labeled questions, each mapped to the document(s) that answer it:

- 20 in Arabic
- 10 in English (asked against the same Arabic documents)

Scoring is at document level (chunks from the same document count once).

```bash
python -m eval.evaluate_retrieval                  # all questions, with per-language breakdown
python -m eval.evaluate_retrieval --lang en        # English only
python -m eval.evaluate_retrieval --output eval/results/aws.json
```

Recorded results on the 20 Arabic questions:

| Setup | Hit@1 | Hit@3 | Hit@5 | MRR@5 | NDCG@5 |
|---|---:|---:|---:|---:|---:|
| Local (Ollama + RRF) | 0.95 | 1.00 | 1.00 | 0.975 | 0.982 |
| AWS (Titan + min-max) | 0.85 | 1.00 | 1.00 | 0.925 | 0.945 |

On AWS the right document was first for 17 of 20 questions and in the top 3 for all of them. These numbers are about retrieval only, not answer quality, and 20 questions is a small set.

---

## Running locally

Requirements: Docker, Python 3.11+, Ollama.

```bash
ollama pull qwen3-embedding:latest
ollama pull qwen3.5:9b

cp .env.example .env
docker compose up --build
```

Compose starts OpenSearch, waits for it, runs a one-shot `bootstrap` container (index + search pipeline + ingestion), then starts the backend and frontend.

- Frontend: http://localhost:5173
- API: http://localhost:8000 (Swagger at `/docs`)
- OpenSearch: http://localhost:9200

Backend without Docker: `pip install -r requirements.txt` then `uvicorn app.backend.main:app --reload`.

### API

```http
POST /api/v1/chat
{"question": "كيف أغير كلمة المرور؟", "k": 5}
```

Returns `answer` and a list of `sources` (file, chunk IDs, score). The score is a ranking value from the fusion step, not a probability.

---

## Tests

```bash
pip install -r requirements-dev.txt

pytest -m "not integration and not e2e"   # unit tests, no services needed
pytest -m integration                      # needs OpenSearch + embeddings
pytest -m e2e                              # needs the running app
```

Unit tests cover the API, the RAG service, incremental ingestion (with an in-memory repository) and the evaluation metrics. GitHub Actions runs them plus a frontend build on every push and PR to `main`. Integration and E2E tests are left out of CI because they need real infrastructure.

---

## Deploying to AWS

The backend is a Lambda container image (`app/backend/Dockerfile.lambda`, using the smaller `requirements-lambda.txt`) pushed to ECR.

```bash
docker buildx build --platform linux/amd64 --provenance=false \
  -f app/backend/Dockerfile.lambda -t enterprise-copilot-lambda:latest --load .
```

Lambda environment:

```env
LLM_PROVIDER=bedrock
EMBEDDING_PROVIDER=bedrock
OPENSEARCH_PROVIDER=serverless
AWS_REGION=us-east-1
OPENSEARCH_HOST=<collection-id>.aoss.us-east-1.on.aws   # no https://
INDEX_NAME=knowledge-base-bedrock
PIPELINE_NAME=hybrid-normalization-pipeline
BEDROCK_LLM_MODEL=qwen.qwen3-32b-v1:0
BEDROCK_EMBEDDING_MODEL=amazon.titan-embed-text-v2:0
BEDROCK_EMBEDDING_DIMENSIONS=1024
```

The execution role needs Bedrock invoke, OpenSearch Serverless (`aoss`) access and CloudWatch Logs, and the role ARN has to be in the collection's data access policy. Requests to OpenSearch Serverless are signed with SigV4.

---

## Project layout

```text
app/backend/
  api/          FastAPI routes and request/response models
  embeddings/   Ollama and Bedrock embedding providers
  llm/          Ollama and Bedrock LLM providers
  ingestion/    PDF loading, chunking, hash tracking
  rag/          BM25, vector and hybrid retrievers + RAG service
  search/       OpenSearch client, index, pipeline, repository
  bootstrap.py  one-shot setup + ingestion
app/frontend/   React + Vite
eval/           labeled questions + evaluation script
tests/          unit, integration and e2e tests
```

---

## Limitations

- Small synthetic corpus (10 Arabic documents) and a small evaluation set.
- Retrieval is evaluated; answer quality and citation correctness are not measured yet.
- No reranking model, no conversation memory, no authentication.
- Ingestion on AWS is run manually; there's no S3-triggered pipeline or infrastructure as code yet.

Next things I want to add: a cross-encoder reranker after hybrid retrieval, answer-level evaluation (including questions the documents can't answer), and Terraform for the AWS setup.
