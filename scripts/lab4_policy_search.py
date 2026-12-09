"""Lexical search over a synthetic policy corpus for Lab 4 experiments."""

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from ml.models.baseline import SearchDocument

CORPUS = Path("docs/experiments/fixtures/lab4-policy-corpus.jsonl")


def terms(text: str) -> set[str]:
    return {word[:5] for word in re.findall(r"[^\W\d_]{4,}", text.casefold().replace("ё", "е"))}


class PolicyFixtureRetriever:
    def __init__(self, path: Path):
        self.index = defaultdict(list)
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            doc = SearchDocument(row["id"], row["text"], row["version"])
            self.index[row["company_id"], doc.version].append((doc, terms(doc.text)))

    def search(
        self, *, company_id: str, policy_version: str, query: str, limit: int
    ) -> list[SearchDocument]:
        if limit <= 0:
            return []
        collection = self.index.get((company_id, policy_version), ())
        frequency = Counter(term for _, keywords in collection for term in keywords)
        query_terms = terms(query)
        ranked = []
        for doc, keywords in collection:
            score = sum(
                math.log1p(len(collection) / frequency[term])
                for term in sorted(keywords & query_terms)
            )
            if score:
                ranked.append((score, doc))
        ranked.sort(key=lambda match: (-match[0], match[1].source_id))
        return [doc for _, doc in ranked[:limit]]
