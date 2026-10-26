"""Optional Ragas integration point. Run only after collecting reviewed relevance labels.

Ragas is useful for evaluating retrieval/LLM-generated explanations, not as a substitute
for human-labelled ranking relevance. This starter's current retrieval baseline is TF-IDF.
Install with: uv sync --extra eval
Then adapt your dataset to the installed Ragas version's supported API.
"""

if __name__ == "__main__":
    print("Create a human-reviewed dataset first; see docs/EVALUATION.md.")
