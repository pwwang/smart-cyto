"""Base definitions for format readers."""

# FORMAT_INFO is a plain dict with these keys:
#   name: str        - human-readable format name
#   description: str - one-line description
#   extensions: list[str] - file extensions associated with this format
#   file_patterns: list[str] - key files that indicate this format
#
# Each reader module exports:
#   FORMAT_INFO: dict
#   can_handle(path: str) -> bool
#   extract_sample_name(path: str) -> str
