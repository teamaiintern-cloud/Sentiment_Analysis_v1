import numpy as np

from app.features.insights.clustering import _cluster_labels, _vectorizer, cluster_algorithm
from app.features.insights.curation import locate_quote_span
from app.features.insights.track_b import draft_highlight_narrative, embed_aspect_phrases, track_b_enabled


def test_cluster_labels_handle_empty_and_tiny_samples():
    vectorizer = _vectorizer()
    assert list(_cluster_labels(vectorizer.fit_transform(["late delivery"]))) == [0]

    similar = vectorizer.fit_transform(["late delivery again", "late delivery again today"])
    labels = _cluster_labels(similar)
    assert labels.shape == (2,)
    assert set(int(x) for x in labels) <= {0, 1}

    distinct = vectorizer.fit_transform(["late delivery courier missed date", "great zipper quality fabric"])
    split = _cluster_labels(distinct)
    assert split.shape == (2,)


def test_cluster_algorithm_defaults_to_agglomerative(monkeypatch):
    monkeypatch.delenv("INSIGHTS_CLUSTER_ALGORITHM", raising=False)
    assert cluster_algorithm(None) == "agglomerative"
    assert cluster_algorithm("dbscan") == "dbscan"
    assert cluster_algorithm("unknown") == "agglomerative"


def test_track_b_hooks_stay_off_by_default(monkeypatch):
    monkeypatch.delenv("INSIGHTS_TRACK_B", raising=False)
    assert track_b_enabled() is False
    assert embed_aspect_phrases(["late delivery"]) is None
    assert draft_highlight_narrative({"title": "late"}) is None


def test_quote_span_verification_uses_redacted_offsets():
    text = "Delivery was late and the courier missed the date"
    start, end, verified = locate_quote_span(text, "Delivery was late", 0, 17)
    assert verified is True
    assert text[start:end] == "Delivery was late"

    start, end, verified = locate_quote_span(text, "courier missed the date", None, None)
    assert verified is True
    assert text[start:end] == "courier missed the date"

    start, end, verified = locate_quote_span(text, "not in the comment", None, None)
    assert verified is False
    assert start is None and end is None


def test_dbscan_fallback_labels_every_document():
    docs = [
        "late delivery courier missed date",
        "late delivery still waiting",
        "fast delivery arrived on time",
        "unrelated packaging crushed box",
    ]
    matrix = _vectorizer().fit_transform(docs)
    labels = _cluster_labels(matrix, "dbscan")
    assert labels.shape == (4,)
    assert np.all(labels >= 0)
