"""Honest, un-saturatable retrieval benchmark for stoa.

Additive-only: this package builds a distractor-rich, bucketed benchmark (fact-graph corpus + 6 question
buckets + per-bucket scoring) and measures stoa vs naive vs closed-book with statistical rigor. It reuses the
core engine through the existing eval seams (``run_eval``/``score_arm``/``ingest_corpus``/``Judge``/``metrics``)
and MUST NOT modify any retrieval/ingest/provider/model/config code.
"""
