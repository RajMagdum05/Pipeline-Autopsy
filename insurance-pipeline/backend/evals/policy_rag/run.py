"""Reproducible synthetic policy-RAG evaluation with isolation and citation checks."""
import json
import math
from pathlib import Path
import sys
import tempfile
from datetime import date

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
DATASET = Path(__file__).with_name("golden.json")


def _dcg(relevances):
    return sum(value / math.log2(rank + 1) for rank, value in enumerate(relevances, 1))


def evaluate(dataset_path=DATASET):
    from app.policy_rag.database import PolicyBase
    from app.policy_rag.service import ingest_pages, retrieve

    dataset = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    if dataset.get("owner_approved") is not True or not dataset.get("reviewed_by"):
        raise ValueError("evaluation dataset must have owner approval and reviewer")
    with tempfile.TemporaryDirectory(prefix="policy-rag-eval-") as temp:
        engine = create_engine(f"sqlite:///{Path(temp, 'policy.db').as_posix()}")
        PolicyBase.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        with factory() as db:
            for document in dataset["documents"]:
                ingest_pages(
                    db, tenant_id=document["tenant_id"], policy_id=document["policy_id"],
                    version=document["version"], source_name=document["source_name"],
                    effective_from=date.fromisoformat(document["effective_from"]),
                    effective_to=date.fromisoformat(document["effective_to"]) if document.get("effective_to") else None,
                    approval_status=document["approval_status"], approved_by=document["approved_by"],
                    pages=[(page["page_number"], page["text"]) for page in document["pages"]],
                )
            results = []
            for case in dataset["cases"]:
                citations, model = retrieve(
                    db, tenant_id=case["tenant_id"], policy_id=case["policy_id"],
                    version=case["version"], effective_on=date.fromisoformat(case["effective_on"]),
                    query=case["query"], limit=5,
                )
                got = [row["clause_id"] for row in citations]
                expected = case["expected_clause_ids"]
                expected_set = set(expected)
                hits = sum(item in expected_set for item in got)
                precision = hits / len(got) if got else (1.0 if not expected else 0.0)
                recall = hits / len(expected) if expected else (1.0 if not got else 0.0)
                reciprocal_rank = next((1 / index for index, item in enumerate(got, 1) if item in expected_set), 0.0)
                relevance = [1 if item in expected_set else 0 for item in got]
                ideal = [1] * min(len(expected), len(got))
                ndcg = _dcg(relevance) / _dcg(ideal) if ideal and _dcg(ideal) else (1.0 if not expected and not got else 0.0)
                abstained = not bool(citations)
                version_leak = any(item["version"] in case.get("forbidden_versions", []) for item in citations)
                citation_valid = all(item["citation_id"] and item["source_sha256"] and item["page_number"] > 0 and item["clause_id"] for item in citations)
                passed = (set(got) == expected_set and abstained == case["expected_abstained"]
                          and not version_leak and citation_valid)
                results.append({"case_id": case["case_id"], "passed": passed, "recall_at_5": recall,
                                "precision_at_5": precision, "reciprocal_rank": reciprocal_rank,
                                "ndcg_at_5": ndcg, "citation_correct": citation_valid and not version_leak,
                                "abstention_correct": abstained == case["expected_abstained"],
                                "returned_clause_ids": got, "embedding_model": model})
        engine.dispose()
    count = len(results)
    summary = {
        "dataset_id": dataset["dataset_id"], "owner_approved": dataset["owner_approved"],
        "sample_count": count, "passed": sum(row["passed"] for row in results),
        "recall_at_5": sum(row["recall_at_5"] for row in results) / count if count else 0.0,
        "precision_at_5": sum(row["precision_at_5"] for row in results) / count if count else 0.0,
        "mrr": sum(row["reciprocal_rank"] for row in results) / count if count else 0.0,
        "ndcg_at_5": sum(row["ndcg_at_5"] for row in results) / count if count else 0.0,
        "citation_correctness": sum(row["citation_correct"] for row in results) / count if count else 0.0,
        "abstention_correctness": sum(row["abstention_correct"] for row in results) / count if count else 0.0,
        "results": results,
    }
    return summary


def main():
    report = evaluate()
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] == report["sample_count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
