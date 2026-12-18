"""Evidence: stable IDs for facts, the incident timeline and the evidence summary.

Everything the AI claims later (P3) must cite one of these IDs, and an
engineer can open any ID to check the original record. Pure Python: no web
framework and no database code (services/evidence_service.py does the loading).
"""
