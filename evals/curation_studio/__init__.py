"""Maintainer-only Eval Curation Studio (spot-check reviewer + eval set builder).

Operates strictly outside production code (``recipeboxer/``). Decrypts vaults
in memory only and persists review feedback and staged uploads strictly outside
the repository (default ``~/.cache/recipeboxer_curation/``).
"""
