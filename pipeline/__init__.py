"""The live hourly pipeline (Phase 5, D-60): schedule gate, audit log, monitors, issues.

Each module is plain Python with its side effects (git, GitHub, HTTP) behind small functions
that tests replace, so every failure path can be tested without the network.
"""
