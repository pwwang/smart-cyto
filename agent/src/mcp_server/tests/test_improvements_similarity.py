"""Normalisation and token similarity for R snippets."""

from src.improvements import similarity


def test_comments_and_whitespace_do_not_change_a_snippet():
    a = "x <- colMeans(seurat_obj$group == 'AD')\nprint(x)"
    b = "x <- colMeans(seurat_obj$group == 'AD')   # mean per group\nprint(x)\n"
    assert similarity.normalise(a) == similarity.normalise(b)
    assert similarity.jaccard(similarity.normalise(a), similarity.normalise(b)) == 1.0


def test_hash_is_stable_across_formatting():
    a = similarity.code_hash(similarity.normalise("x <- 1"))
    b = similarity.code_hash(similarity.normalise("x <- 1   # comment"))
    assert a == b and len(a) == 40


def test_a_hash_inside_a_string_is_not_a_comment():
    norm = similarity.normalise('x <- "a # b"')
    assert "#" in norm


def test_jaccard_separates_different_work():
    a = similarity.normalise("x <- colMeans(seurat_obj$group == 'AD')")
    b = similarity.normalise("FindClusters(seurat_obj, resolution = 0.5)")
    assert similarity.jaccard(a, b) < 0.5


def test_signature_lists_called_functions():
    norm = similarity.normalise("x <- colMeans(seurat_obj$group == 'AD'); print(x)")
    assert similarity.signature(norm) == ("colMeans", "print")
