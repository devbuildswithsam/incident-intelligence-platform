"""Repositories: the only layer that writes database queries.

Layers: api/ (routes) -> services/ (business rules) -> repositories/ (queries).
A repository takes a Session and never commits: the service that owns the
unit of work decides when to commit, so several changes succeed or fail together.
"""
