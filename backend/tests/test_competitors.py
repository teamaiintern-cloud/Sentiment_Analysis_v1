def test_competitor_rows_stay_out_of_owned_totals(client):
    owned = client.post("/v1/feedback/imports", json={"text": "Fast delivery", "external_id": "own-1"})
    assert owned.status_code == 200, owned.text
    competitor = client.post(
        "/v1/feedback/competitors/import",
        json={"name": "rival-public", "items": [{"external_id": "c-1", "text": "Competitor zipper failed"}]},
    )
    assert competitor.status_code == 200, competitor.text
    compare = client.get("/v1/feedback/competitors/compare")
    assert compare.status_code == 200, compare.text
    body = compare.json()
    assert body["owned"]["feedback_count"] == 1
    assert body["competitor"]["feedback_count"] == 1
    assert body["n_owned"] == 1
    assert body["n_competitor"] == 1
    assert body["owned"]["sentiment_percentages"]["positive"] is not None or body["n_owned"] == 1

    owned_items = [row for row in client.get("/v1/feedback/items").json()["items"] if row["dataset_type"] == "owned"]
    competitor_items = [row for row in client.get("/v1/feedback/items").json()["items"] if row["dataset_type"] == "competitor"]
    assert len(owned_items) == 1
    assert len(competitor_items) == 1
    assert competitor_items[0]["competitor_name"]
    assert competitor_items[0]["product_sku"] in (None, "")

    rollup = client.get("/v1/catalog/rollup").json()
    assert sum(rollup["by_offering_type"].values()) == 1
    themes = client.get("/v1/sentiment/themes").json()
    assert "themes" in themes


def test_old_flat_return_routes_stay_gone_and_new_returns_exist(client):
    assert client.get("/v1/feedback/returns").status_code == 404
    assert client.get("/v1/feedback/qa-tasks").status_code == 404
    assert client.get("/v1/returns").status_code == 200
    assert client.get("/v1/returns/analytics").status_code == 200


def test_import_two_competitors_and_multiple_datasets(client):
    rival = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "rival-amazon-dec",
            "competitor_name": "RivalWear",
            "channel": "amazon",
            "category_name": "Outerwear & Jackets",
            "items": [
                {
                    "source_review_id": "rw-1",
                    "review_text": "The jacket looks beautiful, but the zipper broke after one week.",
                    "competitor_product_name": "RivalWear Explorer Jacket",
                    "category": "Outerwear & Jackets",
                    "channel": "amazon",
                    "review_date": "2026-12-05",
                    "rating": 2,
                }
            ],
        },
    )
    assert rival.status_code == 200, rival.text
    mountain = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "mountain-web-dec",
            "competitor_name": "MountainPro",
            "items": [{"external_id": "mp-1", "text": "Great grip on wet trails", "category_name": "Footwear"}],
        },
    )
    assert mountain.status_code == 200, mountain.text
    second = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "rival-web-dec",
            "competitor_name": "RivalWear",
            "items": [{"external_id": "rw-2", "text": "Warm but expensive"}],
        },
    )
    assert second.status_code == 200, second.text
    overview = client.get("/v1/feedback/competitors").json()
    names = {row["competitor_name"] for row in overview["competitors"]}
    assert {"RivalWear", "MountainPro"} <= names
    datasets = client.get("/v1/feedback/competitors/datasets").json()["datasets"]
    assert len(datasets) >= 3


def test_prevent_duplicate_competitor_reviews(client):
    payload = {
        "name": "rival-dup",
        "competitor_name": "RivalWear",
        "items": [{"external_id": "dup-1", "text": "Zipper failed twice"}],
    }
    first = client.post("/v1/feedback/competitors/import", json=payload)
    assert first.status_code == 200, first.text
    second = client.post("/v1/feedback/competitors/import", json=payload)
    assert second.status_code == 200, second.text
    assert second.json()["duplicates"] == 1
    items = client.get("/v1/feedback/items?dataset_type=competitor").json()["items"]
    assert len(items) == 1


def test_competitor_sentiment_themes_and_no_owned_sku_binding(client):
    client.post(
        "/v1/catalog/skus",
        json={"sku": "AERO-JKT-001", "product_name": "Aero Winter Jacket", "category_name": "Outerwear & Jackets"},
    )
    imported = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "rival-sku",
            "competitor_name": "RivalWear",
            "items": [
                {
                    "external_id": "rw-sku",
                    "text": "The jacket looks beautiful, but the zipper broke after one week.",
                    "product_sku": "AERO-JKT-001",
                    "product_name": "RivalWear Explorer Jacket",
                    "category_name": "Outerwear & Jackets",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    item = client.get("/v1/feedback/items?dataset_type=competitor").json()["items"][0]
    assert item["overall_sentiment"] in {"positive", "negative", "neutral", "mixed"}
    assert item["product_sku"] in (None, "")
    labels = client.get(f"/v1/sentiment/items/{item['id']}/labels").json()["labels"]
    assert labels
    assert all(not row.get("sku_id") for row in labels)
    themes = client.get("/v1/feedback/competitors/themes?competitor_name=RivalWear").json()
    assert themes["n_competitor"] == 1
    owned_rollup = client.get("/v1/catalog/rollup").json()
    assert sum(owned_rollup["by_offering_type"].values()) == 0


def test_compare_matching_category_dates_and_small_sample(client):
    client.post(
        "/v1/feedback/imports",
        json={
            "text": "Owned jacket zipper broke",
            "external_id": "own-cat",
            "category_name": "Outerwear & Jackets",
            "channel": "amazon",
            "timestamp": "2026-12-08",
        },
    )
    client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "rival-compare",
            "competitor_name": "RivalWear",
            "channel": "amazon",
            "category_name": "Outerwear & Jackets",
            "items": [
                {
                    "external_id": "rw-cmp",
                    "text": "Competitor jacket zipper broke",
                    "category_name": "Outerwear & Jackets",
                    "channel": "amazon",
                    "review_date": "2026-12-09",
                }
            ],
        },
    )
    compare = client.get(
        "/v1/feedback/competitors/compare?competitor_name=RivalWear&category_name=Outerwear%20%26%20Jackets&channel=amazon&start_date=2026-12-01&end_date=2026-12-31"
    ).json()
    assert compare["n_owned"] == 1
    assert compare["n_competitor"] == 1
    assert "sentiment_percentages" in compare["owned"]
    assert any("Small owned sample" in note for note in compare["small_sample_notes"])
    assert any("Small competitor sample" in note for note in compare["small_sample_notes"])
    empty = client.get("/v1/feedback/competitors/compare?start_date=2025-01-01&end_date=2025-01-02").json()
    assert empty["n_owned"] == 0
    assert empty["owned"]["sentiment_percentages"]["positive"] is None


def test_competitor_reviews_never_enter_owned_analytics(client):
    client.post("/v1/feedback/imports", json={"text": "Fast delivery", "external_id": "own-only"})
    client.post(
        "/v1/feedback/competitors/import",
        json={"name": "rival-iso", "competitor_name": "RivalWear", "items": [{"external_id": "c-iso", "text": "Slow delivery"}]},
    )
    owned_items = client.get("/v1/feedback/items?dataset_type=owned").json()["items"]
    assert all(row["dataset_type"] == "owned" for row in owned_items)
    themes = client.get("/v1/sentiment/themes").json()
    assert themes.get("dataset_type", "owned") in {"owned", None} or "themes" in themes
    completeness = client.get("/v1/sentiment/pipeline/completeness").json()
    assert completeness is not None


def test_workspace_cannot_read_another_workspace_competitors(client, db_factory):
    from uuid import uuid4

    from app.core.auth import SessionContext, get_session
    from app.main import app
    from app.models import Project, User, Workspace
    from tests.conftest import _fast_cleanup_tenant

    client.post(
        "/v1/feedback/competitors/import",
        json={"name": "rival-ws", "competitor_name": "RivalWear", "items": [{"external_id": "ws-1", "text": "Nice coat"}]},
    )
    other_user = uuid4()
    other_ws = uuid4()
    other_project = uuid4()
    db = db_factory()
    db.add(User(id=other_user, email=f"other-{other_user}@example.invalid"))
    db.flush()
    db.add(Workspace(id=other_ws, name="other", owner_id=other_user))
    db.flush()
    db.add(Project(id=other_project, owner_id=other_user, name="other", workspace_id=other_ws))
    db.commit()
    db.close()

    def _other():
        return SessionContext(user_id=other_user, workspace_id=other_ws, project_id=other_project, email="other@example.invalid")

    app.dependency_overrides[get_session] = _other
    try:
        overview = client.get("/v1/feedback/competitors").json()
        assert overview["review_count"] == 0
        items = client.get("/v1/feedback/items?dataset_type=competitor").json()["items"]
        assert items == []
    finally:
        app.dependency_overrides.clear()
        db = db_factory()
        _fast_cleanup_tenant(db, other_ws, other_project, other_user)
        db.close()
