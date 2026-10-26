# Evaluation plan

## Offline baseline

`uv run python evals/run_eval.py` checks a small deterministic golden set and records binary relevance accuracy in SQLite. Treat this as a smoke test, not proof of production quality.

## Add a reviewed dataset

For each candidate, have a human label relevance (0–3), role fit, skill fit, seniority fit, location fit, compensation transparency, source legitimacy, and whether applying is worthwhile. Keep separate job and freelance slices. Never let an LLM be the only judge of its own output.

Track Precision@5, Recall@10, NDCG@10, pairwise ranking accuracy, duplicate rate, stale-listing rate, source coverage, and reviewer override rate. Compare changes against the same fixed dataset. Establish acceptance thresholds before tuning.

## Ragas

Ragas is relevant if/when retrieval-grounded explanations or RAG query synthesis are added. The current version uses TF-IDF lexical similarity, not a vector database, and should not claim RAGAS scores. Build a reviewed dataset with user query, retrieved contexts, answer, and ground truth; then use the installed Ragas version's documented API for context precision/recall and faithfulness. Do not send private resume data to a hosted evaluator without explicit consent.
