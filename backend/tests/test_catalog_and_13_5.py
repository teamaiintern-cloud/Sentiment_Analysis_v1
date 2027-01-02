"""Tests for SKU visibility, Product Catalog & Category Rollups, and Isolated Competitor Benchmark."""

from app.providers.gemini.client import GeminiClient


def test_llm_healthcheck_endpoint_returns_structured_diagnostics(client, monkeypatch):
    def fake_ping():
        return {
            "provider": "gemini",
            "model": "gemini-2.5-flash",
            "key_loaded": True,
            "key_prefix_masked": "AIzaSy...test",
            "key_length": 39,
            "key_source": "GEMINI_API_KEY (.env / os.environ)",
            "status": "ok",
            "latency_ms": 112,
            "error_detail": None,
        }

    monkeypatch.setattr("app.core.health.ping_gemini", fake_ping)
    res = client.get("/v1/health/llm")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["provider"] == "gemini"
    assert body["model"] == "gemini-2.5-flash"
    assert body["key_loaded"] is True
    assert body["key_prefix_masked"] == "AIzaSy...test"
    assert body["status"] == "ok"
    assert body["error_detail"] is None


def test_multi_sku_visibility_category_grouping_and_live_reassignment(client):
    # Submit 2 feedbacks with SKU-001 (Category: Outerwear) and 1 with SKU-002 (Category: Footwear)
    r1 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "The jacket feels cheap and doesn’t fit well, so I’m disappointed.",
            "product_sku": "sku-001",
            "product_name": "Winter Jacket",
            "category_name": "Outerwear",
        },
    )
    assert r1.status_code == 200, r1.text
    it1 = r1.json()["items"][0]
    assert it1["product_sku"] == "SKU-001"
    assert it1["category_name"] == "Outerwear"
    assert it1["overall_sentiment"] == "negative"

    r2 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Fast delivery on this jacket, warm and well stitched!",
            "product_sku": "SKU-001",
        },
    )
    assert r2.status_code == 200, r2.text
    it2 = r2.json()["items"][0]
    assert it2["product_sku"] == "SKU-001"
    assert it2["category_name"] == "Outerwear"
    assert it2["product_name"] == "Winter Jacket"

    r3 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Great shoes, super comfortable soles!",
            "product_sku": "SKU-002",
            "product_name": "Trail Runner",
            "category_name": "Footwear",
        },
    )
    assert r3.status_code == 200, r3.text
    it3 = r3.json()["items"][0]
    assert it3["product_sku"] == "SKU-002"
    assert it3["category_name"] == "Footwear"

    # Verify GET /v1/feedback/items surfaces SKU + Product + Category on all items
    listed = client.get("/v1/feedback/items").json()["items"]
    by_id = {row["id"]: row for row in listed}
    assert by_id[it1["id"]]["product_sku"] == "SKU-001"
    assert by_id[it1["id"]]["category_name"] == "Outerwear"
    assert by_id[it2["id"]]["product_sku"] == "SKU-001"
    assert by_id[it2["id"]]["category_name"] == "Outerwear"
    assert by_id[it3["id"]]["product_sku"] == "SKU-002"
    assert by_id[it3["id"]]["category_name"] == "Footwear"

    # Verify Category -> SKU Rollup groups 2 feedbacks under Outerwear -> SKU-001 and 1 under Footwear -> SKU-002
    rollup = client.get("/v1/catalog/rollup").json()
    cats = {c["category_name"]: c for c in rollup["categories"]}
    assert "Outerwear" in cats
    assert "Footwear" in cats
    outer_skus = {s["sku"]: s for s in cats["Outerwear"]["skus"]}
    foot_skus = {s["sku"]: s for s in cats["Footwear"]["skus"]}
    assert outer_skus["SKU-001"]["feedback_count"] == 2
    assert len(outer_skus["SKU-001"]["feedbacks"]) == 2
    assert foot_skus["SKU-002"]["feedback_count"] == 1

    # Reassign SKU-001 to a new custom category -> both feedbacks reflect the new category live!
    new_cat = client.post("/v1/catalog/categories", json={"name": "Winter Collection"}).json()
    sku_id = outer_skus["SKU-001"]["id"]
    patched = client.patch(f"/v1/catalog/skus/{sku_id}", json={"category_id": new_cat["id"]})
    assert patched.status_code == 200, patched.text

    listed_after = {row["id"]: row for row in client.get("/v1/feedback/items").json()["items"]}
    assert listed_after[it1["id"]]["category_name"] == "Winter Collection"
    assert listed_after[it2["id"]]["category_name"] == "Winter Collection"


def test_catalog_and_competitor_isolation_benchmark(client):
    fb = client.post(
        "/v1/feedback/imports",
        json={
            "text": "The jacket zipper broke on day one, very disappointed.",
            "product_sku": "SKU-QA-1",
            "category_name": "Outerwear",
        },
    )
    assert fb.status_code == 200, fb.text

    owned_rollup = client.get("/v1/catalog/rollup").json()
    owned_count = sum(owned_rollup["by_offering_type"].values())
    assert owned_count == 1

    comp = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "rival-outerwear",
            "items": [
                {"external_id": "rc-1", "text": "Competitor jacket zipper broke immediately", "product_sku": "SKU-QA-1"},
                {"external_id": "rc-2", "text": "Competitor shipping was fast", "product_sku": "SKU-QA-1"},
            ],
        },
    )
    assert comp.status_code == 200, comp.text

    owned_rollup_after = client.get("/v1/catalog/rollup").json()
    assert sum(owned_rollup_after["by_offering_type"].values()) == owned_count

    compare = client.get("/v1/feedback/competitors/compare")
    assert compare.status_code == 200, compare.text
    cbody = compare.json()
    assert cbody["n_owned"] == 1
    assert cbody["n_competitor"] == 2
    assert cbody["owned"]["feedback_count"] == 1
    assert cbody["competitor"]["feedback_count"] == 2
    assert sum(cbody["owned"]["sentiment_split"].values()) == 1
    assert sum(cbody["competitor"]["sentiment_split"].values()) == 2
