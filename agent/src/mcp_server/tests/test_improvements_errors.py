"""Error classification shared by instrumentation and detection."""

from src.improvements import errors


def test_r_argument_errors_have_stable_classes():
    assert errors.classify("Error in FindClusters: unused argument (resolution = 0.5)") == "unknown_argument"
    assert errors.classify("Error: must be one of 'umap', 'tsne'") == "invalid_value"
    assert errors.classify("Error: argument \"features\" is missing, with no default") == "missing_argument"
    assert errors.classify("Error: cannot coerce type 'character' to double") == "type_mismatch"
    assert errors.classify("Error: object 'foo' not found") == "unknown_name"


def test_unknown_text_falls_back_to_a_stable_slug():
    first = errors.classify("Error: something odd happened here")
    second = errors.classify("Error: something odd happened here")
    assert first == second
    assert first.startswith("other:")
