"""Evidence-package generation.

Assembles a frozen, tamper-evident bundle for a single flagged market: the
captured raw snapshot (markets can be edited or removed upstream, so evidence
never points at the live page), the detection verdict and its legal basis, and
the price/volume timeline since first detection. The output is a self-contained
JSON document plus a human-readable rendering for further review.
"""
