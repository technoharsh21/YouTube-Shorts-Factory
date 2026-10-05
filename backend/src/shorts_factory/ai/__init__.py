"""AI layer: provider abstraction + validated evaluation.

Nothing in this package may produce timestamps. The model receives
candidate IDs + transcript text and must answer with per-candidate
scores/reasoning; output is schema-validated, business-validated, and
retried (bounded) with the validation error before being trusted.
"""
