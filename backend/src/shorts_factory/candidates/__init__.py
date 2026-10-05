"""Candidate engine: deterministic moment discovery + AI evaluation.

Phase 3 layer. Timestamps always originate from transcript/scene data;
AI output only references candidate/segment IDs and is validated before
any of it influences a timestamp (see ``boundary.py`` / ``ai.evaluation``).
"""
