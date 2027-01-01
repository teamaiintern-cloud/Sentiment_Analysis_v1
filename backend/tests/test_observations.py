from uuid import UUID, uuid4

from sqlalchemy import select

from app.models import FeedbackItem, Observation, ObservationMember


def _import_classify(client, rows):
    imported = client.post("/v1/feedback/imports", json=rows)
    assert imported.status_code == 200, imported.text
    ids = [row["id"] for row in imported.json()["items"]]
    return ids


def _ensure_second_observation(db, tenant, observations, feedback_ids):
    if len(observations) >= 2:
        return observations[0]["id"], observations[1]["id"]
    first_id = observations[0]["id"]
    second = Observation(
        obs_id=uuid4(),
        workspace_id=tenant["workspace_id"],
        project_id=tenant["project_id"],
        theme_id="delivery",
        title="second delivery cluster",
        status="active",
        lookback_days=90,
    )
    db.add(second)
    db.flush()
    for feedback_id in feedback_ids[:2]:
        db.add(
            ObservationMember(
                workspace_id=tenant["workspace_id"],
                project_id=tenant["project_id"],
                obs_id=second.obs_id,
                feedback_id=UUID(str(feedback_id)),
                quote_text="Delivery was late",
                excluded=False,
            )
        )
    db.commit()
    return first_id, str(second.obs_id)


def test_theme_unique_counts_and_period_delta(client):
    _import_classify(
        client,
        [
            {"external_id": "th-1", "text": "Fast delivery but the zip broke", "timestamp": "2026-12-20T10:00:00Z"},
            {"external_id": "th-2", "text": "Delivery was late", "timestamp": "2026-12-21T10:00:00Z"},
            {"external_id": "th-3", "text": "Delivery was late last month", "timestamp": "2026-11-10T10:00:00Z"},
        ],
    )
    themes = client.get(
        "/v1/sentiment/themes",
        params={"window_start": "2026-12-01T00:00:00Z", "window_end": "2026-12-31T00:00:00Z"},
    )
    assert themes.status_code == 200, themes.text
    delivery = next(row for row in themes.json()["themes"] if row["theme_id"] == "delivery")
    quality = next(row for row in themes.json()["themes"] if row["theme_id"] == "product_quality")
    assert delivery["unique_count"] == 2
    assert quality["unique_count"] == 1
    assert delivery["period_delta"]["prior_unique_count"] == 1
    assert delivery["period_delta"]["unique_count_delta"] == 1

    detail = client.get(
        "/v1/sentiment/themes/delivery",
        params={"window_start": "2026-12-01T00:00:00Z", "window_end": "2026-12-31T00:00:00Z"},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["unique_count"] == 2


def test_tfidf_clustering_creates_late_delivery_observation(client):
    ids = _import_classify(
        client,
        [
            {"external_id": "cl-1", "text": "Delivery was late and the courier missed the date", "timestamp": "2026-12-20T10:00:00Z"},
            {"external_id": "cl-2", "text": "Late delivery again, still waiting for the parcel", "timestamp": "2026-12-21T10:00:00Z"},
            {"external_id": "cl-3", "text": "The courier left the parcel at the wrong door", "timestamp": "2026-12-22T10:00:00Z"},
        ],
    )
    rebuilt = client.post("/v1/sentiment/observations/rebuild", json={"theme_id": "delivery", "lookback_days": 90})
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["created"] >= 1
    observations = client.get("/v1/sentiment/observations", params={"theme_id": "delivery"}).json()["observations"]
    assert observations
    late = None
    for obs in observations:
        evidence = client.get(f"/v1/sentiment/observations/{obs['id']}/evidence").json()
        quotes = " ".join(
            (row.get("quote_text") or "") + " " + (row.get("redacted_text") or "") for row in evidence["evidence"]
        ).lower()
        if "late" in quotes:
            late = evidence
            break
    assert late is not None
    assert late["unique_count"] >= 1
    assert all(row["feedback_id"] in ids for row in late["evidence"])
    highlights = client.get("/v1/sentiment/highlights")
    assert highlights.status_code == 200, highlights.text
    assert highlights.json()["highlights"]
    card = highlights.json()["highlights"][0]
    assert card["unique_count"] >= 1
    assert card["evidence_refs"]
    assert "Associated with" in card["title"]


def test_drilldown_evidence_is_redacted(client):
    ids = _import_classify(
        client,
        [
            {
                "external_id": "pii-obs-1",
                "text": "Delivery was late, call Ali at 0300-5551234",
                "timestamp": "2026-12-20T10:00:00Z",
            }
        ],
    )
    client.post("/v1/sentiment/observations/rebuild", json={"theme_id": "delivery", "lookback_days": 90})
    observations = client.get("/v1/sentiment/observations", params={"theme_id": "delivery"}).json()["observations"]
    assert observations
    evidence = client.get(f"/v1/sentiment/observations/{observations[0]['id']}/evidence").json()
    blob = str(evidence)
    assert "0300-5551234" not in blob
    assert evidence["evidence"][0]["feedback_id"] == ids[0]
    assert evidence["evidence"][0]["redacted_text"]


def test_merge_deduplicates_shared_feedback_ids_and_rollback_works(client, db, tenant):
    ids = _import_classify(
        client,
        [
            {"external_id": f"mg-{i}", "text": f"Delivery was late for order {i}", "timestamp": "2026-12-20T10:00:00Z"}
            for i in range(6)
        ],
    )
    client.post("/v1/sentiment/observations/rebuild", json={"theme_id": "delivery", "lookback_days": 90})
    observations = client.get("/v1/observations").json()["observations"]
    assert observations
    target, source = _ensure_second_observation(db, tenant, observations, ids)
    for feedback_id in ids[:4]:
        assert client.post(f"/v1/observations/{target}/link", json={"feedback_id": feedback_id, "reason": "share"}).status_code == 200
        assert client.post(f"/v1/observations/{source}/link", json={"feedback_id": feedback_id, "reason": "share"}).status_code == 200

    target_ids = {row["feedback_id"] for row in client.get(f"/v1/observations/{target}").json()["members"] if not row["excluded"]}
    source_ids = {row["feedback_id"] for row in client.get(f"/v1/observations/{source}").json()["members"] if not row["excluded"]}
    expected = len(target_ids | source_ids)

    merged = client.post(
        "/v1/observations/merge",
        json={"source_id": source, "target_id": target, "reason": "dedupe shared ids"},
    )
    assert merged.status_code == 200, merged.text
    assert merged.json()["unique_count"] == expected

    aliased = client.get(f"/v1/observations/{source}")
    assert aliased.status_code == 200, aliased.text
    assert aliased.json()["id"] == target

    # Soft exclude keeps raw feedback intact and rollback restores it
    evidence = client.get(f"/v1/sentiment/observations/{target}/evidence").json()
    first_fid = evidence["evidence"][0]["feedback_id"]
    excluded = client.post(
        f"/v1/observations/{target}/exclude-snippet",
        json={"feedback_id": first_fid, "reason": "not representative"},
    )
    assert excluded.status_code == 200, excluded.text
    assert db.get(FeedbackItem, first_fid) is not None
    member = db.scalar(
        select(ObservationMember).where(
            ObservationMember.feedback_id == first_fid,
            ObservationMember.obs_id == UUID(str(target)),
        )
    )
    assert member is not None and member.excluded is True

    revisions = client.get(f"/v1/observations/{target}/revisions").json()["revisions"]
    exclude_rev = next(row for row in revisions if row["action"] == "exclude")
    rolled = client.post(f"/v1/observations/{target}/rollback/{exclude_rev['id']}", json={"reason": "undo exclude"})
    assert rolled.status_code == 200, rolled.text
    restored = client.get(f"/v1/sentiment/observations/{target}/evidence").json()
    assert restored["unique_count"] == expected


def test_competitor_rows_excluded_from_owned_theme_metrics(client):
    owned = client.post(
        "/v1/feedback/imports",
        json=[{"external_id": "own-theme-1", "text": "Delivery was late", "timestamp": "2026-12-20T10:00:00Z"}],
    )
    assert owned.status_code == 200, owned.text
    competitor = client.post(
        "/v1/feedback/competitors/import",
        json={"name": "rival-theme", "items": [{"external_id": "comp-theme-1", "text": "Delivery was late for competitor"}]},
    )
    assert competitor.status_code == 200, competitor.text
    competitor_id = competitor.json()["items"][0]["id"]
    competitor_labels = client.get(f"/v1/sentiment/items/{competitor_id}/labels")
    assert competitor_labels.status_code == 200, competitor_labels.text
    assert competitor_labels.json()["labels"]

    themes = client.get(
        "/v1/sentiment/themes",
        params={"window_start": "2026-12-01T00:00:00Z", "window_end": "2026-12-31T00:00:00Z"},
    )
    delivery = next(row for row in themes.json()["themes"] if row["theme_id"] == "delivery")
    assert delivery["unique_count"] == 1
    assert delivery["cohort_kpis"]["dataset_type"] == "owned"
    assert delivery["cohort_kpis"]["owned_feedback_volume"] == 1


def test_delivery_theme_fifty_comments_late_drilldown_and_prior_delta(client):
    current_late = [
        {
            "external_id": f"late-{i}",
            "text": f"Delivery was late and disappointing for order {i}",
            "timestamp": "2026-12-20T10:00:00Z",
        }
        for i in range(20)
    ]
    current_fast = [
        {
            "external_id": f"fast-{i}",
            "text": f"Fast delivery arrived on time for order {i}",
            "timestamp": "2026-12-21T10:00:00Z",
        }
        for i in range(30)
    ]
    prior_late = [
        {
            "external_id": f"prior-late-{i}",
            "text": f"Delivery was late last month for order {i}",
            "timestamp": "2026-11-10T10:00:00Z",
        }
        for i in range(10)
    ]
    _import_classify(client, current_late + current_fast + prior_late)

    themes = client.get(
        "/v1/sentiment/themes",
        params={"window_start": "2026-12-01T00:00:00Z", "window_end": "2026-12-31T00:00:00Z"},
    )
    assert themes.status_code == 200, themes.text
    delivery = next(row for row in themes.json()["themes"] if row["theme_id"] == "delivery")
    assert delivery["unique_count"] == 50
    assert delivery["sql_unique_count"] == 50
    assert delivery["count_method"] == "count_distinct_feedback_id"
    assert delivery["period_delta"]["prior_unique_count"] == 10
    assert delivery["period_delta"]["unique_count_delta"] == 40
    assert delivery["sentiment_split"]["negative"] >= 20
    assert delivery["negative_drivers"]
    assert delivery["cohort_kpis"]["theme_unique_count"] == 50
    assert delivery["cohort_kpis"]["owned_feedback_volume"] == 50

    rebuilt = client.post(
        "/v1/sentiment/observations/rebuild",
        json={"theme_id": "delivery", "lookback_days": 90, "algorithm": "agglomerative"},
    )
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["created"] >= 1
    assert rebuilt.json()["track"] == "A"

    observations = client.get("/v1/sentiment/observations", params={"theme_id": "delivery"}).json()["observations"]
    late = None
    for obs in observations:
        evidence = client.get(f"/v1/sentiment/observations/{obs['id']}/evidence").json()
        quotes = " ".join((row.get("quote_text") or "") + " " + (row.get("redacted_text") or "") for row in evidence["evidence"]).lower()
        if "late" in quotes and "fast delivery" not in quotes:
            late = evidence
            break
        if late is None and "late" in quotes:
            late = evidence
    assert late is not None
    assert late["unique_count"] >= 10
    assert late["evidence"]
    for row in late["evidence"]:
        assert row["redacted_text"]
        assert row["quote_text"]
        assert row["dataset_type"] == "owned"
        if row.get("quote_verified"):
            assert row["quote_start"] is not None
            assert row["quote_end"] is not None
            span = row["redacted_text"][row["quote_start"] : row["quote_end"]]
            assert span.lower() == row["quote_text"].lower() or row["quote_text"].lower() in row["redacted_text"].lower()

    highlights = client.get("/v1/sentiment/highlights")
    assert highlights.status_code == 200, highlights.text
    assert highlights.json()["highlights"]
    card = highlights.json()["highlights"][0]
    assert "unique_count" in card
    assert "period_delta" in card
    assert card["association_only"] is True


def test_empty_and_small_cluster_rebuilds_do_not_crash(client):
    empty = client.post("/v1/sentiment/observations/rebuild", json={"lookback_days": 30})
    assert empty.status_code == 200, empty.text
    assert empty.json()["created"] == 0
    themes = client.get("/v1/sentiment/themes")
    assert themes.status_code == 200, themes.text
    assert themes.json()["themes"]
    assert all(row["status"] == "Unavailable" for row in themes.json()["themes"])
    observations = client.get("/v1/sentiment/observations")
    assert observations.status_code == 200, observations.text
    assert observations.json()["observations"] == []
    highlights = client.get("/v1/sentiment/highlights")
    assert highlights.status_code == 200, highlights.text
    assert highlights.json()["highlights"] == []

    ids = _import_classify(
        client,
        [{"external_id": "small-1", "text": "Delivery was late", "timestamp": "2026-12-20T10:00:00Z"}],
    )
    rebuilt = client.post("/v1/sentiment/observations/rebuild", json={"theme_id": "delivery", "lookback_days": 90})
    assert rebuilt.status_code == 200, rebuilt.text
    assert rebuilt.json()["created"] >= 1
    observations = client.get("/v1/sentiment/observations", params={"theme_id": "delivery"}).json()["observations"]
    assert observations
    evidence = client.get(f"/v1/sentiment/observations/{observations[0]['id']}/evidence").json()
    assert evidence["unique_count"] == 1
    assert evidence["evidence"][0]["feedback_id"] == ids[0]


def test_revoked_source_is_excluded_from_theme_counts_and_evidence(client):
    imported = client.post(
        "/v1/feedback/imports",
        json=[{"external_id": "rev-1", "text": "Delivery was late", "timestamp": "2026-12-20T10:00:00Z"}],
    )
    assert imported.status_code == 200, imported.text
    source_id = imported.json()["source_id"]
    client.post("/v1/sentiment/observations/rebuild", json={"theme_id": "delivery", "lookback_days": 90})
    observations = client.get("/v1/sentiment/observations", params={"theme_id": "delivery"}).json()["observations"]
    assert observations
    revoked = client.delete(f"/v1/feedback/sources/{source_id}")
    assert revoked.status_code == 200, revoked.text
    themes = client.get(
        "/v1/sentiment/themes",
        params={"window_start": "2026-12-01T00:00:00Z", "window_end": "2026-12-31T00:00:00Z"},
    )
    delivery = next(row for row in themes.json()["themes"] if row["theme_id"] == "delivery")
    assert delivery["unique_count"] in {0, None}
    remaining = client.get("/v1/sentiment/observations", params={"theme_id": "delivery"}).json()["observations"]
    for obs in remaining:
        evidence = client.get(f"/v1/sentiment/observations/{obs['id']}/evidence").json()
        assert evidence["unique_count"] == 0
        assert evidence["evidence"] == []


def test_insights_api_response_schemas(client):
    _import_classify(
        client,
        [
            {"external_id": "schema-1", "text": "Delivery was late", "timestamp": "2026-12-20T10:00:00Z"},
            {"external_id": "schema-2", "text": "Fast delivery arrived on time", "timestamp": "2026-12-21T10:00:00Z"},
        ],
    )
    themes = client.get("/v1/sentiment/themes")
    assert themes.status_code == 200, themes.text
    body = themes.json()
    assert {"taxonomy_ver", "window_start", "window_end", "prior_window_start", "prior_window_end", "themes"} <= set(body)
    theme = next(row for row in body["themes"] if row["theme_id"] == "delivery")
    for key in ("theme_id", "name", "unique_count", "sentiment_split", "period_delta", "status", "positive_drivers", "negative_drivers", "cohort_kpis"):
        assert key in theme

    client.post("/v1/sentiment/observations/rebuild", json={"theme_id": "delivery", "lookback_days": 90})
    observations = client.get("/v1/sentiment/observations")
    assert observations.status_code == 200, observations.text
    obs = observations.json()["observations"][0]
    for key in ("id", "theme_id", "title", "status", "unique_count"):
        assert key in obs
    evidence = client.get(f"/v1/sentiment/observations/{obs['id']}/evidence")
    assert evidence.status_code == 200, evidence.text
    payload = evidence.json()
    assert {"observation_id", "unique_count", "evidence"} <= set(payload)
    row = payload["evidence"][0]
    for key in ("feedback_id", "quote_text", "redacted_text", "quote_start", "quote_end", "quote_verified", "dataset_type"):
        assert key in row

    highlights = client.get("/v1/sentiment/highlights")
    assert highlights.status_code == 200, highlights.text
    card = highlights.json()["highlights"][0]
    for key in ("id", "theme_id", "observation_id", "title", "unique_count", "sentiment_split", "period_delta", "evidence_refs"):
        assert key in card
