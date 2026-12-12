"""Per-user improvement loops: journal, detectors, proposals.

Import order matters: ``journal`` imports ``paths``; ``detect`` imports both;
``instrument`` imports ``detect`` and the MCP identity layer.
"""
