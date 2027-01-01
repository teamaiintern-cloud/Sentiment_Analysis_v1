def _catalog():
    return [{"sku": "JACKET-01", "variant": "navy", "size": "M", "defect_codes": ["ZIP", "STAIN"]}]


def test_return_rate_40_of_400_is_10_percent(client):
    returns = [
        {
            "sku": "JACKET-01",
            "variant": "navy",
            "size": "M",
            "defect_code": "ZIP",
            "order_id": f"ORD-{i:04d}",
            "returned_at": "2026-12-10T00:00:00Z",
            "comment": "The zip broke after one week.",
        }
        for i in range(40)
    ]
    imported = client.post(
        "/v1/feedback/returns/import",
        json={
            "catalog": _catalog(),
            "cohorts": [
                {
                    "sku": "JACKET-01",
                    "variant": "navy",
                    "size": "M",
                    "eligible_orders": 400,
                    "window_start": "2026-12-01T00:00:00Z",
                    "window_end": "2026-12-31T00:00:00Z",
                }
            ],
            "returns": returns,
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["accepted"] == 40
    summary = client.get("/v1/feedback/returns/summary?sku=JACKET-01")
    assert summary.status_code == 200, summary.text
    body = summary.json()
    assert body["returned_orders"] == 40
    assert body["eligible_orders"] == 400
    assert body["n"] == 400
    assert body["return_rate"] == 10.0


def test_invalid_sku_goes_to_import_errors(client):
    imported = client.post(
        "/v1/feedback/returns/import",
        json={
            "catalog": _catalog(),
            "returns": [{"sku": "UNKNOWN-99", "defect_code": "ZIP", "order_id": "ORD-X", "comment": "Broken zip"}],
        },
    )
    assert imported.status_code == 200, imported.text
    assert imported.json()["accepted"] == 0
    assert imported.json()["rejected"] == 1
    assert "not in the tenant catalog" in imported.json()["errors"][0]["error_reason"]


def test_zero_eligible_orders_is_unavailable(client):
    imported = client.post(
        "/v1/feedback/returns/import",
        json={
            "catalog": _catalog(),
            "cohorts": [{"sku": "JACKET-01", "eligible_orders": 0}],
            "returns": [],
        },
    )
    assert imported.status_code == 200, imported.text
    summary = client.get("/v1/feedback/returns/summary?sku=JACKET-01")
    assert summary.json()["return_rate"] is None
    assert summary.json()["return_rate_status"] == "Unavailable"


def test_return_comment_is_redacted_and_classified(client):
    imported = client.post(
        "/v1/feedback/returns/import",
        json={
            "catalog": _catalog(),
            "returns": [
                {
                    "sku": "JACKET-01",
                    "variant": "navy",
                    "size": "M",
                    "defect_code": "ZIP",
                    "order_id": "ORD-PII",
                    "comment": "Call Ali at 0300-5551234, the zip broke.",
                }
            ],
        },
    )
    assert imported.status_code == 200, imported.text
    assert "Ali" not in imported.text
    assert "0300-5551234" not in imported.text
    items = client.get("/v1/feedback/items").json()["items"]
    assert items
    assert "Ali" not in items[0]["redacted_original"]
    assert items[0]["analysis_status"] == "COMPLETED"
    labels = client.get(f"/v1/sentiment/items/{items[0]['id']}/labels")
    assert labels.status_code == 200
    assert labels.json()["labels"]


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
    assert body["competitor"]["return_rate"] is None
    summary = client.get("/v1/feedback/returns/summary")
    assert summary.json()["owned_feedback_total"] == 1
