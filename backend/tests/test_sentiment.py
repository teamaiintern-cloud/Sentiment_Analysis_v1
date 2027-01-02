from uuid import uuid4

from app.features.sentiment.clause_split import split_clauses
from app.features.sentiment.local_nlp import classify_text_local, extract_entities
from app.features.sentiment.taxonomy import DEFAULT_THEMES
from app.models import FeedbackItem, FeedbackSource, TaxonomyVersion


def _taxonomy():
    return TaxonomyVersion(
        workspace_id=uuid4(),
        project_id=uuid4(),
        version=1,
        themes_json=DEFAULT_THEMES,
        synonyms_json={theme["theme_id"]: theme["synonyms"] for theme in DEFAULT_THEMES},
        regex_split_rules=["but", "however", "although", "yet", "except", "lekin", "magar"],
        exclusions_json={},
        active=True,
    )


def test_taxonomy_create_and_activate(client):
    listed = client.get("/v1/sentiment/taxonomies")
    assert listed.status_code == 200, listed.text
    assert listed.json()["taxonomies"]
    active = client.get("/v1/sentiment/taxonomies/active")
    assert active.status_code == 200
    names = {theme["name"] for theme in active.json()["themes"]}
    assert "Delivery" in names

    created = client.post(
        "/v1/sentiment/taxonomies",
        json={
            "themes": active.json()["themes"]
            + [{"theme_id": "warranty", "name": "Warranty", "synonyms": ["warranty"], "sub_aspects": [], "exclusions": []}],
            "activate": False,
        },
    )
    assert created.status_code == 200, created.text
    version = created.json()["version"]
    activated = client.post(f"/v1/sentiment/taxonomies/{version}/activate")
    assert activated.status_code == 200, activated.text
    assert activated.json()["active"] is True
    current = client.get("/v1/sentiment/taxonomies/active")
    assert current.json()["version"] == version


def test_mixed_comment_splits_into_two_aspect_labels_with_quotes(client):
    text = "Fast delivery, but the jacket zipper broke on day one"
    chunks = split_clauses(text)
    assert len(chunks) == 2

    labels, _ = classify_text_local(text, _taxonomy())
    by_theme = {row["theme_id"]: row for row in labels}
    assert by_theme["delivery"]["polarity"] == "positive"
    assert "Fast delivery" in by_theme["delivery"]["quote_text"]
    assert by_theme["product_quality"]["polarity"] == "negative"
    assert "zipper" in by_theme["product_quality"]["quote_text"].lower() or "jacket" in by_theme["product_quality"]["quote_text"].lower()

    imported = client.post(
        "/v1/feedback/imports",
        json={"text": text, "external_id": "absa-mixed-1"},
    )
    assert imported.status_code == 200, imported.text
    item = imported.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    assert item["overall_sentiment"] == "mixed"

    got = client.get(f"/v1/sentiment/items/{item['id']}/labels")
    assert got.status_code == 200, got.text
    rows = {row["theme_id"]: row for row in got.json()["labels"]}
    assert rows["delivery"]["polarity"] == "positive"
    assert rows["product_quality"]["polarity"] == "negative"
    assert rows["delivery"]["quote_text"] in text
    assert rows["product_quality"]["quote_text"] in text


def test_override_permanently_wins_over_reclassification(client):
    imported = client.post(
        "/v1/feedback/imports",
        json={"text": "Fast delivery but the zip broke", "external_id": "absa-override"},
    )
    feedback_id = imported.json()["items"][0]["id"]
    labels = client.get(f"/v1/sentiment/items/{feedback_id}/labels").json()["labels"]
    delivery = next(row for row in labels if row["theme_id"] == "delivery")
    original = delivery["polarity"]

    overridden = client.put(
        f"/v1/sentiment/labels/{delivery['id']}/override",
        json={"polarity": "neutral", "reason": "reviewer correction"},
    )
    assert overridden.status_code == 200, overridden.text
    assert overridden.json()["override_reviewer_id"]
    assert overridden.json()["override_at"]

    again = client.post("/v1/sentiment/classify-batch", json={"feedback_ids": [feedback_id]})
    assert again.status_code == 200
    labels = client.get(f"/v1/sentiment/items/{feedback_id}/labels").json()["labels"]
    delivery = next(row for row in labels if row["theme_id"] == "delivery")
    assert delivery["polarity"] == "neutral"
    assert delivery["overridden"] is True
    assert delivery["ai_polarity"] == original


def test_refund_example_intent_entity_tone_queue(client):
    imported = client.post(
        "/v1/feedback/imports",
        json={"text": "I need my refund, the headphones failed", "external_id": "sig-1"},
    )
    feedback_id = imported.json()["items"][0]["id"]
    signals = client.get(f"/v1/sentiment/items/{feedback_id}/signals")
    assert signals.status_code == 200, signals.text
    body = signals.json()
    assert body["stated_intent"] == "refund_request"
    assert body["inferred_tone"] in {"frustrated", "frustration"}
    assert body["suggested_queue"] == "billing_queue"
    assert any(entity["text"].lower() == "headphones" for entity in body["entities_json"])


def test_tone_edit_does_not_change_intent(client):
    imported = client.post(
        "/v1/feedback/imports",
        json={"text": "I need my refund, the headphones failed", "external_id": "sig-2"},
    )
    feedback_id = imported.json()["items"][0]["id"]
    patched = client.patch(
        f"/v1/sentiment/items/{feedback_id}/signals",
        json={"inferred_tone": "neutral", "reason": "tone correction"},
    )
    assert patched.status_code == 200, patched.text
    body = patched.json()
    assert body["inferred_tone"] == "neutral"
    assert body["stated_intent"] == "refund_request"
    assert body["suggested_queue"] == "billing_queue"
    assert any(entity["text"].lower() == "headphones" for entity in body["entities_json"])
    assert body["override_reviewer_id"]
    assert body["override_at"]


def test_entities_never_leak_pii_placeholders(client):
    text = "Contact [EMAIL_1] or [PHONE_1] about the jacket ordered on Amazon."
    entities = extract_entities(text)
    entity_texts = [e["text"] for e in entities]
    assert not any("EMAIL" in t or "PHONE" in t or "[" in t for t in entity_texts)
    assert any(t.lower() == "jacket" for t in entity_texts)

    imported = client.post(
        "/v1/feedback/imports",
        json={"text": "Fast delivery from Ali (0300-5551234) at ali@example.com, but the jacket zip broke", "external_id": "pii-absa"},
    )
    assert imported.status_code == 200, imported.text
    feedback_id = imported.json()["items"][0]["id"]
    labels = client.get(f"/v1/sentiment/items/{feedback_id}/labels")
    signals = client.get(f"/v1/sentiment/items/{feedback_id}/signals")
    blob = labels.text + signals.text
    assert "Ali" not in blob
    assert "0300-5551234" not in blob
    assert "ali@example.com" not in blob
    for ent in signals.json()["entities_json"]:
        assert "EMAIL_1" not in ent["text"]
        assert "PHONE_1" not in ent["text"]
        assert "PERSON_1" not in ent["text"]


def test_jacket_comment_gets_positive_quality_label(client):
    labels, _ = classify_text_local("The jacket is great", _taxonomy())
    assert labels
    assert labels[0]["theme_id"] == "product_quality"
    assert labels[0]["polarity"] == "positive"
    assert labels[0]["quote_text"] in "The jacket is great"

    imported = client.post("/v1/feedback/imports", json={"text": "The jacket is great", "external_id": "absa-jacket"})
    item = imported.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    stored = client.get(f"/v1/sentiment/items/{item['id']}/labels").json()["labels"]
    assert stored
    assert stored[0]["theme_id"] == "product_quality"
    assert stored[0]["polarity"] == "positive"


def test_informational_call_clauses_are_neutral_and_complaint_is_negative():
    from app.features.sentiment.local_nlp import score_polarity

    assert score_polarity("I am [PERSON_1] and I'm calling about order number 123456")[0] == "neutral"
    assert score_polarity("I want to know what you're going to do about this")[0] == "neutral"
    text = (
        "I am extremely dissatisfied with my recent order. "
        "I am [PERSON_1] and I'm calling about [ORDER_ID_1]. "
        "The FR40401 refrigerator arrived yesterday and it's damaged. "
        "There's a huge dent on the side and it's not cooling properly. "
        "I want to know what you're going to do about this. "
        "I demand the replacement and I want it delivered as soon as possible. "
        "I've been without a working refrigerator for two days now."
    )
    labels, clauses = classify_text_local(text, _taxonomy())
    polarities = {row["quote_text"]: row["polarity"] for row in labels}
    assert all(polarity != "positive" for polarity in polarities.values())
    assert any("without a working refrigerator" in quote for quote in polarities)
    from app.features.sentiment.local_nlp import compute_overall_sentiment

    overall, _ = compute_overall_sentiment(labels, text, clauses)
    assert overall == "negative"


def test_negation_and_delay_are_not_positive(client):
    chunks = split_clauses("not good, arrived late")
    assert len(chunks) == 2
    labels, _ = classify_text_local("not good, arrived late", _taxonomy())
    assert labels
    assert all(row["polarity"] != "positive" for row in labels)

    imported = client.post("/v1/feedback/imports", json={"text": "not good, arrived late", "external_id": "absa-neg"})
    item = imported.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    stored = client.get(f"/v1/sentiment/items/{item['id']}/labels").json()["labels"]
    assert stored
    assert all(row["polarity"] != "positive" for row in stored)


def test_unmatched_sentiment_is_stored_with_real_theme_not_other(client):
    imported = client.post(
        "/v1/feedback/imports",
        json={"text": "I am very happy with this purchase", "external_id": "absa-happy"},
    )
    assert imported.status_code == 200, imported.text
    item = imported.json()["items"][0]
    stored = client.get(f"/v1/sentiment/items/{item['id']}/labels").json()["labels"]
    assert stored
    assert all(row["theme_id"] != "other" for row in stored)
    assert all(row["polarity"] == "positive" for row in stored)
    assert item["overall_sentiment"] == "positive"

    negative = client.post(
        "/v1/feedback/imports",
        json={"text": "Would not recommend, waste of money", "external_id": "absa-waste"},
    )
    neg_item = negative.json()["items"][0]
    neg_labels = client.get(f"/v1/sentiment/items/{neg_item['id']}/labels").json()["labels"]
    assert neg_labels
    assert all(row["theme_id"] != "other" for row in neg_labels)
    assert all(row["polarity"] == "negative" for row in neg_labels)


def test_positive_refund_resolution_is_not_frustrated(client):
    imported = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Customer support was helpful and the refund was processed quickly",
            "external_id": "sig-refund-ok",
        },
    )
    signals = client.get(f"/v1/sentiment/items/{imported.json()['items'][0]['id']}/signals").json()
    assert signals["stated_intent"] != "refund_request"
    assert signals["inferred_tone"] == "satisfied"


def test_override_updates_overall_sentiment_and_survives_reclassify(client):
    imported = client.post(
        "/v1/feedback/imports",
        json={"text": "Fast delivery but the zip broke", "external_id": "absa-override-overall"},
    )
    feedback_id = imported.json()["items"][0]["id"]
    labels = client.get(f"/v1/sentiment/items/{feedback_id}/labels").json()["labels"]
    quality = next(row for row in labels if row["theme_id"] == "product_quality")
    overridden = client.put(
        f"/v1/sentiment/labels/{quality['id']}/override",
        json={"polarity": "positive", "reason": "reviewer says quality was fine"},
    )
    assert overridden.status_code == 200, overridden.text
    after = client.get(f"/v1/sentiment/items/{feedback_id}/labels").json()
    assert after["overall_sentiment"] == "positive"

    client.post("/v1/sentiment/classify-batch", json={"feedback_ids": [feedback_id]})
    again = client.get(f"/v1/sentiment/items/{feedback_id}/labels").json()
    quality = next(row for row in again["labels"] if row["id"] == quality["id"] or row["theme_id"] == "product_quality")
    assert quality["polarity"] == "positive"
    assert quality["overridden"] is True
    assert again["overall_sentiment"] == "positive"


def test_competitor_rows_excluded_from_owned_batch_by_default(client, db, tenant):
    source = FeedbackSource(
        workspace_id=tenant["workspace_id"],
        project_id=tenant["project_id"],
        type="internal",
        status="active",
        dataset_type="competitor",
        display_name="competitor",
        cursor_state={},
    )
    db.add(source)
    db.flush()
    item = FeedbackItem(
        workspace_id=tenant["workspace_id"],
        project_id=tenant["project_id"],
        source_id=source.id,
        external_id="comp-1",
        dataset_type="competitor",
        competitor_name="rival",
        redacted_original="Fast delivery but the zip broke",
        lang="en",
        status="accepted",
        metadata_json={},
        analysis_status="pending",
    )
    db.add(item)
    db.commit()
    classified = client.post("/v1/sentiment/classify-batch", json={})
    assert classified.status_code == 200, classified.text
    ids = {row["feedback_id"] for row in classified.json()["items"]}
    assert str(item.id) not in ids
