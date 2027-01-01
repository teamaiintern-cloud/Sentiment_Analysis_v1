from app.providers.gemini.classifier import GeminiClassifier


def test_simple_single_polarity_completes_via_local_nlp(client, monkeypatch):
    llm_calls = {"count": 0}

    def boom(*_args, **_kwargs):
        llm_calls["count"] += 1
        raise AssertionError("Simple single-polarity text should finalize via LOCAL NLP without calling LLM")

    monkeypatch.setattr(GeminiClassifier, "classify_feedback", boom)

    imported = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Fast delivery and great packaging, loved it!",
            "external_id": "pipe-local-1",
        },
    )
    assert imported.status_code == 200, imported.text
    item = imported.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    assert item["analysis_tier"] == "LOCAL"
    assert item["overall_sentiment"] == "positive"
    assert llm_calls["count"] == 0

    detail = client.get(f"/v1/sentiment/pipeline/jobs/{item['id']}").json()
    assert detail["analysis_status"] == "COMPLETED"
    assert detail["analysis_tier"] == "LOCAL"
    assert detail["job"]["status"] == "COMPLETED"
    trace = detail["pipeline_trace"]
    assert trace["analysis_tier"] == "LOCAL"
    assert trace["was_escalated"] is False
    assert trace["escalation_reasons"] == []
    assert trace["local_nlp"]["confidence"] >= 0.80
    assert trace["local_nlp"]["execution_time_ms"] >= 0
    assert trace["llm_api"] is None


def test_mixed_contrastive_text_completes_locally_when_absa_covers_both_sides(client, monkeypatch):
    llm_calls = {"count": 0}

    def boom(*_args, **_kwargs):
        llm_calls["count"] += 1
        raise AssertionError("Local ABSA already split mixed aspects; LLM should not be required")

    monkeypatch.setattr(GeminiClassifier, "classify_feedback", boom)

    text = "Fast delivery, but the jacket zipper broke on day one."
    imported = client.post(
        "/v1/feedback/imports",
        json={"text": text, "external_id": "pipe-mixed-1"},
    )
    assert imported.status_code == 200, imported.text
    item = imported.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    assert item["analysis_tier"] == "LOCAL"
    assert item["overall_sentiment"] == "mixed"
    assert llm_calls["count"] == 0

    detail = client.get(f"/v1/sentiment/pipeline/jobs/{item['id']}").json()
    assert detail["job"]["status"] == "COMPLETED"
    trace = detail["pipeline_trace"]
    assert trace["analysis_tier"] == "LOCAL"
    assert trace["was_escalated"] is False
    assert trace["local_nlp"]["clauses"]
    assert trace["local_nlp"]["chunk_analysis"]
    assert trace["llm_api"] is None

    by_theme = {row["theme_id"]: row for row in detail["labels"]}
    assert by_theme["delivery"]["polarity"] == "positive"
    assert by_theme["product_quality"]["polarity"] == "negative"
    assert detail["signals"]["stated_intent"]
    assert detail["signals"]["inferred_tone"]


def test_missing_llm_key_or_llm_error_falls_back_cleanly_to_completed(client, monkeypatch):
    # 1. Missing LLM key
    monkeypatch.setattr(GeminiClassifier, "is_configured", lambda self: False)
    r1 = client.post(
        "/v1/feedback/imports",
        json={"text": "The product arrived on Tuesday.", "external_id": "pipe-nokey"},
    )
    assert r1.status_code == 200, r1.text
    item1 = r1.json()["items"][0]
    assert item1["analysis_status"] == "COMPLETED"
    job1 = client.get(f"/v1/sentiment/pipeline/jobs/{item1['id']}").json()
    assert job1["job"]["status"] == "COMPLETED"
    assert job1["pipeline_trace"]["execution_mode"] == "LOCAL_FALLBACK"

    # 2. Transient LLM exception
    monkeypatch.setattr(GeminiClassifier, "is_configured", lambda self: True)

    def fail_llm(*_args, **_kwargs):
        raise RuntimeError("Simulated 503 upstream failure")

    monkeypatch.setattr(GeminiClassifier, "classify_feedback", fail_llm)
    r2 = client.post(
        "/v1/feedback/imports",
        json={"text": "The item is on the table today.", "external_id": "pipe-err"},
    )
    assert r2.status_code == 200, r2.text
    item2 = r2.json()["items"][0]
    assert item2["analysis_status"] == "COMPLETED"
    job2 = client.get(f"/v1/sentiment/pipeline/jobs/{item2['id']}").json()
    assert job2["job"]["status"] == "COMPLETED"
    assert job2["pipeline_trace"]["execution_mode"] == "LOCAL_FALLBACK"
    assert job2["pipeline_trace"]["llm_api"]["succeeded"] is False
    assert job2["pipeline_trace"]["llm_api"]["model"]  # Model name must never be empty/None
    assert job2["pipeline_trace"]["llm_error"]


def test_curly_apostrophe_negative_sentence_never_scores_positive(client):
    text = "The jacket feels cheap and doesn\u2019t fit well, so I\u2019m disappointed."
    res = client.post("/v1/feedback/imports", json={"text": text, "external_id": "curly-neg-1"})
    assert res.status_code == 200, res.text
    item = res.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    assert item["overall_sentiment"] == "negative"

    detail = client.get(f"/v1/sentiment/pipeline/jobs/{item['id']}").json()
    trace = detail["pipeline_trace"]
    assert trace["local_nlp"]["tentative_overall_sentiment"] == "negative"
    assert trace["local_nlp"]["tentative_intent"] == "product_defect"
    assert trace["local_nlp"]["tentative_tone"] == "frustrated"
    # Confidence consistency: top-level overall_confidence matches trace overall_confidence
    assert detail["overall_confidence"] == trace["overall_confidence"]
    by_theme = {lbl["theme_id"]: lbl for lbl in detail["labels"]}
    assert "product_quality" in by_theme and by_theme["product_quality"]["polarity"] == "negative"
    assert "sizing_fit" in by_theme and by_theme["sizing_fit"]["polarity"] == "negative"


def test_pipeline_completeness_counters_reconcile_100_percent(client):
    # Clear local comments, including mixed ABSA that local NLP already split, stay LOCAL.
    client.post("/v1/feedback/imports", json={"text": "Fast delivery and great quality, loved it!", "external_id": "sum-local"})
    client.post("/v1/feedback/imports", json={"text": "Fast delivery, but the jacket zipper broke on day one.", "external_id": "sum-mixed"})

    comp = client.get("/v1/sentiment/pipeline/completeness")
    assert comp.status_code == 200, comp.text
    body = comp.json()
    assert body["total_items"] == 2
    assert body["completed_count"] == 2
    assert body["analyzed_locally_count"] == 2
    assert body["analyzed_by_llm_count"] == 0
    assert body["local_percentage"] == 100.0
    assert body["llm_percentage"] == 0.0
    assert body["pending_count"] == 0
    assert body["review_required"] == 0
    assert body["failed_count"] == 0
    assert body["reconciled"] is True
    assert body["complete"] is True


def test_threshold_update(client):
    updated = client.put("/v1/sentiment/pipeline/threshold", json={"tau": 0.75})
    assert updated.status_code == 200, updated.text
    assert updated.json()["tau"] == 0.75
    completeness = client.get("/v1/sentiment/pipeline/completeness")
    assert completeness.json()["tau"] == 0.75


def test_classifier_provider_interface_exists():
    from app.providers.gemini.classifier import GeminiClassifier as Gemini
    from app.providers.openai.classifier import OpenAIClassifier
    from app.providers.registry import get_classifier_llm

    assert hasattr(Gemini, "classify_feedback")
    assert hasattr(OpenAIClassifier, "classify_feedback")
    assert get_classifier_llm().__class__.__name__ in {"GeminiClassifier", "OpenAIClassifier"}
