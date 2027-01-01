"""Comprehensive multi-brand & edge-case test suite for Module 13.5 (Scenarios A-G)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from app.core.config import BACKEND_ROOT


def _seed_multibrand_catalog(client) -> dict[str, dict]:
    """Seed 3 distinct brands and 5 SKUs with search aliases."""
    specs = [
        {
            "sku": "SKU-NP-JKT01",
            "product_name": "Aero Winter Jacket",
            "brand": "NorthPeak Apparel",
            "category_name": "Outerwear & Jackets",
            "aliases": ["aero jacket", "winter jacket", "puffer"],
            "variant": "Navy",
            "size": "L",
        },
        {
            "sku": "SKU-NP-SNK02",
            "product_name": "Trail Runner Sneakers",
            "brand": "NorthPeak Apparel",
            "category_name": "Footwear",
            "aliases": ["trail sneakers", "running shoes"],
            "variant": "Slate",
            "size": "42",
        },
        {
            "sku": "SKU-VS-HDP01",
            "product_name": "Pulse Pro Headphones",
            "brand": "VoltSound Tech",
            "category_name": "Electronics & Audio",
            "aliases": ["pulse headphones", "pulse pro"],
            "variant": "Matte Black",
        },
        {
            "sku": "SKU-VS-SPK02",
            "product_name": "BassMini Speaker",
            "brand": "VoltSound Tech",
            "category_name": "Electronics & Audio",
            "aliases": ["bassmini", "mini speaker"],
            "variant": "Coral",
        },
        {
            "sku": "SKU-HC-MUG01",
            "product_name": "Thermal Travel Mug",
            "brand": "HomeCraft Living",
            "category_name": "Home & Living",
            "aliases": ["travel mug", "thermal mug"],
            "variant": "Steel",
        },
    ]
    created: dict[str, dict] = {}
    for spec in specs:
        res = client.post("/v1/catalog/skus", json=spec)
        assert res.status_code == 200, res.text
        row = res.json()
        created[row["sku"]] = row
    return created


def _cleanup_local_file(file_meta: dict | None) -> None:
    if not file_meta or not file_meta.get("file_path"):
        return
    fp = Path(file_meta["file_path"])
    if not fp.is_absolute():
        fp = BACKEND_ROOT / fp
    if fp.exists() and fp.is_file():
        fp.unlink()


def test_scenario_a_pure_service_review_and_scenario_e_general_brand(client):
    _seed_multibrand_catalog(client)

    # Verify default physical + service categories exist
    cats = client.get("/v1/catalog/categories").json()["categories"]
    cat_types = {c["name"]: c["offering_type"] for c in cats}
    assert cat_types["Outerwear & Jackets"] == "physical_product"
    assert cat_types["Delivery & Logistics"] == "service"
    assert cat_types["Customer Support"] == "service"
    assert cat_types["Billing & Refunds"] == "service"

    # Scenario A — Pure Service Review (No SKU)
    res_a = client.post(
        "/v1/feedback/imports",
        json={"text": "Support agent took 4 days to reply to my billing email.", "channel": "support"},
    )
    assert res_a.status_code == 200, res_a.text
    it_a = res_a.json()["items"][0]
    assert it_a["analysis_status"] == "COMPLETED"
    assert it_a["offering_type"] == "service"
    assert it_a["product_links"] == []
    assert it_a["product_sku"] is None

    # Scenario E — General Brand Feedback
    res_e = client.post(
        "/v1/feedback/imports",
        json={"text": "I really love shopping with NorthPeak overall!", "channel": "web"},
    )
    assert res_e.status_code == 200, res_e.text
    it_e = res_e.json()["items"][0]
    assert it_e["analysis_status"] == "COMPLETED"
    assert it_e["offering_type"] == "general_brand"
    assert it_e["product_links"] == []

    # Verify neither pollutes physical SKU rollups
    rollup = client.get("/v1/catalog/rollup").json()
    assert rollup["by_offering_type"]["service"] == 1
    assert rollup["by_offering_type"]["general_brand"] == 1
    for cat in rollup["categories"]:
        for sku in cat["skus"]:
            assert sku["feedback_count"] == 0


def test_scenario_b_single_brand_multi_product_mixed_review_zero_cross_pollution(client):
    skus = _seed_multibrand_catalog(client)

    # Zero explicit SKU fields supplied — local PhraseMatcher must resolve BOTH SKUs automatically!
    res = client.post(
        "/v1/feedback/imports",
        json={
            "text": "The Aero Jacket zipper broke on day one, but the Trail Sneakers are super comfortable and delivery was fast.",
            "channel": "web",
        },
    )
    assert res.status_code == 200, res.text
    item = res.json()["items"][0]
    assert item["analysis_status"] == "COMPLETED"
    assert item["offering_type"] == "mixed"

    links_by_code = {lnk["sku_code"]: lnk for lnk in item["product_links"]}
    assert "SKU-NP-JKT01" in links_by_code
    assert "SKU-NP-SNK02" in links_by_code
    assert links_by_code["SKU-NP-JKT01"]["match_source"] == "local_entity_ruler"
    assert links_by_code["SKU-NP-SNK02"]["match_source"] == "local_entity_ruler"

    # Inspect clause-level aspect-to-SKU attribution
    labels = client.get(f"/v1/sentiment/items/{item['id']}/labels").json()["labels"]
    by_theme = {lbl["theme_id"]: lbl for lbl in labels}
    assert by_theme["product_quality"]["polarity"] == "negative"
    assert by_theme["product_quality"]["sku_id"] == skus["SKU-NP-JKT01"]["id"]
    assert by_theme["product_quality"]["product_ref"] == "SKU-NP-JKT01"

    assert by_theme["sizing_fit"]["polarity"] == "positive"
    assert by_theme["sizing_fit"]["sku_id"] == skus["SKU-NP-SNK02"]["id"]
    assert by_theme["sizing_fit"]["product_ref"] == "SKU-NP-SNK02"

    assert by_theme["delivery"]["polarity"] == "positive"
    assert by_theme["delivery"]["sku_id"] is None  # service clause stays service-level

    # Verify per-SKU rollup sentiment has ZERO cross-pollution!
    rollup = client.get("/v1/catalog/rollup").json()
    cats = {c["category_name"]: c for c in rollup["categories"]}

    outer_skus = {s["sku"]: s for s in cats["Outerwear & Jackets"]["skus"]}
    assert outer_skus["SKU-NP-JKT01"]["feedback_count"] == 1
    assert outer_skus["SKU-NP-JKT01"]["sentiment_split"]["negative"] == 1
    assert outer_skus["SKU-NP-JKT01"]["sentiment_split"]["positive"] == 0
    assert outer_skus["SKU-NP-JKT01"]["feedbacks"][0]["sku_sentiment"] == "negative"

    foot_skus = {s["sku"]: s for s in cats["Footwear"]["skus"]}
    assert foot_skus["SKU-NP-SNK02"]["feedback_count"] == 1
    assert foot_skus["SKU-NP-SNK02"]["sentiment_split"]["positive"] == 1
    assert foot_skus["SKU-NP-SNK02"]["sentiment_split"]["negative"] == 0
    assert foot_skus["SKU-NP-SNK02"]["feedbacks"][0]["sku_sentiment"] == "positive"


def test_scenario_c_multi_brand_explicit_multi_sku_csv_json_and_text(client):
    _seed_multibrand_catalog(client)

    # 1. Direct text with explicit multi-SKU list under VoltSound Tech
    r_text = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Both sound crisp and loud with amazing audio clarity!",
            "product_skus": ["SKU-VS-HDP01", "SKU-VS-SPK02"],
            "brand": "VoltSound Tech",
            "channel": "web",
        },
    )
    assert r_text.status_code == 200, r_text.text
    it_text = r_text.json()["items"][0]
    assert {l["sku_code"] for l in it_text["product_links"]} == {"SKU-VS-HDP01", "SKU-VS-SPK02"}
    assert it_text["offering_type"] == "physical_product"

    # 2. CSV upload with comma-separated product_skus (raw CSV archived locally)
    csv_buf = io.StringIO()
    writer = csv.DictWriter(csv_buf, fieldnames=["external_id", "product_skus", "brand", "text"])
    writer.writeheader()
    writer.writerow(
        {
            "external_id": "vs-csv-1",
            "product_skus": "SKU-VS-HDP01, SKU-VS-SPK02",
            "brand": "VoltSound Tech",
            "text": "Great pairing for desk work, love the build quality.",
        }
    )
    r_csv = client.post(
        "/v1/feedback/imports",
        files={"file": ("voltsound_reviews.csv", csv_buf.getvalue().encode("utf-8"), "text/csv")},
    )
    assert r_csv.status_code == 200, r_csv.text
    csv_body = r_csv.json()
    assert csv_body["file_metadata"]["stored_locally"] is True
    assert (BACKEND_ROOT / csv_body["file_metadata"]["file_path"]).exists()
    assert {l["sku_code"] for l in csv_body["items"][0]["product_links"]} == {"SKU-VS-HDP01", "SKU-VS-SPK02"}

    # 3. JSON upload for HomeCraft Living (raw JSON archived locally)
    json_bytes = json.dumps(
        [
            {
                "external_id": "hc-json-1",
                "product_sku": "SKU-HC-MUG01",
                "brand": "HomeCraft Living",
                "text": "Keeps coffee hot for 8 hours, fantastic mug!",
            }
        ]
    ).encode("utf-8")
    r_json = client.post(
        "/v1/feedback/imports",
        files={"file": ("homecraft_reviews.json", json_bytes, "application/json")},
    )
    assert r_json.status_code == 200, r_json.text
    json_body = r_json.json()
    assert json_body["file_metadata"]["stored_locally"] is True
    assert (BACKEND_ROOT / json_body["file_metadata"]["file_path"]).exists()

    # Verify brand & category separation in rollup
    rollup = client.get("/v1/catalog/rollup").json()
    cats = {c["category_name"]: c for c in rollup["categories"]}

    elec_brands = {b["brand"]: b for b in cats["Electronics & Audio"]["brands"]}
    assert "VoltSound Tech" in elec_brands
    assert "NorthPeak Apparel" not in elec_brands
    vs_skus = {s["sku"]: s for s in elec_brands["VoltSound Tech"]["skus"]}
    assert vs_skus["SKU-VS-HDP01"]["feedback_count"] == 2
    assert vs_skus["SKU-VS-SPK02"]["feedback_count"] == 2

    home_brands = {b["brand"]: b for b in cats["Home & Living"]["brands"]}
    assert "HomeCraft Living" in home_brands
    assert home_brands["HomeCraft Living"]["skus"][0]["sku"] == "SKU-HC-MUG01"
    assert home_brands["HomeCraft Living"]["skus"][0]["feedback_count"] == 1


def test_scenario_d_unmapped_mention_and_one_click_sku_mapping(client):
    _seed_multibrand_catalog(client)

    # Unknown product "Solar Backpack" mentioned in random feedback
    r1 = client.post(
        "/v1/feedback/imports",
        json={"text": "The Solar Backpack strap tore immediately after one hike.", "channel": "web"},
    )
    assert r1.status_code == 200, r1.text
    item = r1.json()["items"][0]
    unmapped_links = [l for l in item["product_links"] if l["sku_id"] is None]
    assert len(unmapped_links) == 1
    assert unmapped_links[0]["raw_product_mention"] == "Solar Backpack"
    link_id = unmapped_links[0]["id"]

    rollup_before = client.get("/v1/catalog/rollup").json()
    assert any(m["link_id"] == link_id and m["raw_product_mention"] == "Solar Backpack" for m in rollup_before["unmapped_mentions"])

    # One-click map to brand-new SKU-NP-BPK03 under Accessories + save alias
    mapped = client.post(
        f"/v1/catalog/links/{link_id}/map",
        json={
            "new_sku": "SKU-NP-BPK03",
            "product_name": "Solar Backpack",
            "brand": "NorthPeak Apparel",
            "category_name": "Accessories",
            "add_as_alias": True,
        },
    )
    assert mapped.status_code == 200, mapped.text
    mbody = mapped.json()
    assert mbody["sku_code"] == "SKU-NP-BPK03"
    assert mbody["category_name"] == "Accessories"
    assert "solar backpack" in mbody["aliases"]

    # Rollup now shows 0 unmapped mentions and SKU-NP-BPK03 under Accessories -> NorthPeak Apparel
    rollup_after = client.get("/v1/catalog/rollup").json()
    assert rollup_after["unmapped_mentions"] == []
    cats = {c["category_name"]: c for c in rollup_after["categories"]}
    acc_skus = {s["sku"]: s for s in cats["Accessories"]["skus"]}
    assert acc_skus["SKU-NP-BPK03"]["feedback_count"] == 1
    assert acc_skus["SKU-NP-BPK03"]["brand"] == "NorthPeak Apparel"

    # Follow-up review mentioning "Solar Backpack" now matches automatically via refreshed local_entity_ruler!
    r2 = client.post(
        "/v1/feedback/imports",
        json={"text": "Really impressed by the Solar Backpack pockets and comfort!", "channel": "app"},
    )
    assert r2.status_code == 200, r2.text
    links2 = r2.json()["items"][0]["product_links"]
    assert any(l["sku_code"] == "SKU-NP-BPK03" and l["match_source"] == "local_entity_ruler" for l in links2)


def test_scenario_f_cohorts_idempotent_returns_nlp_defects_and_qa_tasks(client):
    _seed_multibrand_catalog(client)
    local_files_to_clean: list[dict | None] = []

    try:
        # 1. Create order cohort: SKU-NP-JKT01 -> 400 eligible orders
        coh = client.post(
            "/v1/feedback/returns/cohorts",
            json={
                "sku": "SKU-NP-JKT01",
                "cohort_start": "2026-01-01",
                "cohort_end": "2026-12-31",
                "channel": "all",
                "eligible_orders": 400,
            },
        )
        assert coh.status_code == 200, coh.text
        assert coh.json()["accepted"] == 1

        # 2. Import 40 returns via CSV (broken_zipper, size L)
        csv_buf = io.StringIO()
        writer = csv.DictWriter(
            csv_buf,
            fieldnames=["order_id", "sku", "variant", "size", "defect_code", "returned_at", "return_reason_text"],
        )
        writer.writeheader()
        for i in range(1, 41):
            writer.writerow(
                {
                    "order_id": f"ORD-JKT-{i:03d}",
                    "sku": "SKU-NP-JKT01",
                    "variant": "Navy",
                    "size": "L",
                    "defect_code": "broken_zipper",
                    "returned_at": "2026-06-15T10:00:00Z",
                    "return_reason_text": "Zipper snapped on first wear." if i == 1 else "",
                }
            )
        csv_bytes = csv_buf.getvalue().encode("utf-8")

        imp1 = client.post(
            "/v1/feedback/returns/import",
            files={"file": ("np_jkt_returns.csv", csv_bytes, "text/csv")},
        )
        assert imp1.status_code == 200, imp1.text
        b1 = imp1.json()
        local_files_to_clean.append(b1.get("file_metadata"))
        assert b1["accepted"] == 40
        assert b1["updated"] == 0
        assert b1["file_metadata"]["stored_locally"] is True

        # Exact 40 / 400 = 10.0% deterministic return rate
        sum1 = client.get("/v1/feedback/returns/summary?sku=SKU-NP-JKT01").json()
        assert sum1["returned_orders"] == 40
        assert sum1["eligible_orders"] == 400
        assert sum1["return_rate"] == 10.0
        assert sum1["return_rate_pct"] == 10.0
        assert sum1["return_rate_status"] == "ok"

        # 3. Re-import exact same CSV -> 0 duplicates (all 40 updated in place!)
        imp2 = client.post(
            "/v1/feedback/returns/import",
            files={"file": ("np_jkt_returns_retry.csv", csv_bytes, "text/csv")},
        )
        assert imp2.status_code == 200, imp2.text
        b2 = imp2.json()
        local_files_to_clean.append(b2.get("file_metadata"))
        assert b2["accepted"] == 40
        assert b2["updated"] == 40

        sum2 = client.get("/v1/feedback/returns/summary?sku=SKU-NP-JKT01").json()
        assert sum2["returned_orders"] == 40
        assert sum2["return_rate"] == 10.0

        # 4. Import 5 returns for SKU-VS-HDP01 with NO cohort + omitted defect_code + PII in return reason
        hdp_rows = [
            {
                "order_id": f"ORD-HDP-{i:03d}",
                "sku": "SKU-VS-HDP01",
                "variant": "Matte Black",
                "returned_at": "2026-06-18T12:00:00Z",
                "return_reason_text": "Contact sarah.ahmed@example.com — battery died and won't turn on!" if i == 1 else "",
            }
            for i in range(1, 6)
        ]
        imp_hdp = client.post("/v1/feedback/returns/import", json={"returns": hdp_rows})
        assert imp_hdp.status_code == 200, imp_hdp.text
        assert imp_hdp.json()["accepted"] == 5

        sum_hdp = client.get("/v1/feedback/returns/summary?sku=SKU-VS-HDP01").json()
        assert sum_hdp["returned_orders"] == 5
        assert sum_hdp["eligible_orders"] is None
        assert sum_hdp["return_rate"] is None
        assert sum_hdp["return_rate_status"] == "Unavailable"

        # Verify PII redacted + NLP defect inferred (defective_hardware / inferred_nlp)
        hdp_returns = client.get("/v1/feedback/returns?sku=SKU-VS-HDP01").json()["returns"]
        with_reason = next(r for r in hdp_returns if r["comment_redacted"])
        assert "sarah.ahmed@example.com" not in with_reason["comment_redacted"]
        assert "[EMAIL_" in with_reason["comment_redacted"]
        assert with_reason["defect_code"] == "defective_hardware"
        assert with_reason["defect_source"] == "inferred_nlp"

        # Verify linked feedback row has record_type='return'
        fb_items = {it["id"]: it for it in client.get("/v1/feedback/items").json()["items"]}
        assert fb_items[with_reason["feedback_id"]]["record_type"] == "return"

        # 5. Open QA Task for SKU-NP-JKT01 (broken_zipper) -> auto-attaches 10.0% rate + linked returns & redacted quote
        qa = client.post(
            "/v1/feedback/qa-tasks",
            json={
                "sku": "SKU-NP-JKT01",
                "defect_code": "broken_zipper",
                "severity": "high",
                "title": "Audit Aero Jacket zipper supplier batch",
                "description": "10% return spike on size L Navy",
            },
        )
        assert qa.status_code == 200, qa.text
        task = qa.json()
        assert task["severity"] == "high"
        assert task["status"] == "open"
        assert task["return_rate_pct"] == 10.0
        assert len(task["linked_return_ids"]) > 0
        assert len(task["evidence_quotes"]) >= 1
        assert task["resolved_at"] is None

        p1 = client.patch(f"/v1/feedback/qa-tasks/{task['id']}", json={"status": "in_progress"})
        assert p1.status_code == 200 and p1.json()["status"] == "in_progress"
        assert p1.json()["resolved_at"] is None

        p2 = client.patch(f"/v1/feedback/qa-tasks/{task['id']}", json={"status": "resolved"})
        assert p2.status_code == 200 and p2.json()["status"] == "resolved"
        assert p2.json()["resolved_at"] is not None
    finally:
        for fm in local_files_to_clean:
            _cleanup_local_file(fm)


def test_scenario_g_isolated_competitor_brands_and_aligned_benchmark(client):
    _seed_multibrand_catalog(client)

    # Seed owned reviews across Outerwear & Electronics
    r_own1 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "The Aero Jacket feels warm and sturdy, great winter coat!",
            "channel": "web",
            "timestamp": "2026-06-10T10:00:00Z",
        },
    )
    r_own2 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Pulse Pro Headphones have incredible sound quality.",
            "channel": "web",
            "timestamp": "2026-06-12T10:00:00Z",
        },
    )
    assert r_own1.status_code == 200 and r_own2.status_code == 200

    owned_rollup_before = client.get("/v1/catalog/rollup").json()
    owned_count_before = sum(owned_rollup_before["by_offering_type"].values())
    assert owned_count_before == 2

    # Ingest Competitor Brand 1: RivalWear (Outerwear & Jackets)
    comp1 = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "RivalWear Outerwear Reviews",
            "competitor_name": "RivalWear",
            "items": [
                {
                    "external_id": "rw-1",
                    "text": "RivalWear jacket zipper broke on the first day.",
                    "category_name": "Outerwear & Jackets",
                    "channel": "web",
                    "timestamp": "2026-06-11T10:00:00Z",
                },
                {
                    "external_id": "rw-2",
                    "text": "RivalWear coat arrived late and runs small.",
                    "category_name": "Outerwear & Jackets",
                    "channel": "web",
                    "timestamp": "2026-06-13T10:00:00Z",
                },
            ],
        },
    )
    assert comp1.status_code == 200, comp1.text

    # Ingest Competitor Brand 2: AudioMax (Electronics & Audio)
    comp2 = client.post(
        "/v1/feedback/competitors/import",
        json={
            "name": "AudioMax Audio Reviews",
            "competitor_name": "AudioMax",
            "items": [
                {
                    "external_id": "am-1",
                    "text": "AudioMax headphones battery died within a week.",
                    "category_name": "Electronics & Audio",
                    "channel": "web",
                    "timestamp": "2026-06-14T10:00:00Z",
                }
            ],
        },
    )
    assert comp2.status_code == 200, comp2.text

    # HARD ISOLATION CHECK: Owned rollup & owned return totals MUST NOT change at all!
    owned_rollup_after = client.get("/v1/catalog/rollup").json()
    assert sum(owned_rollup_after["by_offering_type"].values()) == owned_count_before
    ret_summary = client.get("/v1/feedback/returns/summary").json()
    assert ret_summary["owned_feedback_total"] == owned_count_before

    # Aligned comparison: NorthPeak Outerwear vs RivalWear (2026-06-01 .. 2026-06-30, web)
    cmp_rw = client.get(
        "/v1/returns/competitors/compare",
        params={
            "competitor_name": "RivalWear",
            "category_name": "Outerwear & Jackets",
            "channel": "web",
            "start_date": "2026-06-01",
            "end_date": "2026-06-30",
        },
    )
    assert cmp_rw.status_code == 200, cmp_rw.text
    rw_body = cmp_rw.json()
    assert rw_body["n_owned"] == 1
    assert rw_body["n_competitor"] == 2
    assert rw_body["competitor"]["return_rate"] is None
    assert rw_body["competitor"]["competitor_return_rate"] is None
    assert rw_body["competitor"]["return_rate_status"] == "Unavailable"
    assert len(rw_body["competitors_by_name"]) == 1
    assert rw_body["competitors_by_name"][0]["competitor_name"] == "RivalWear"
    assert len(rw_body["small_sample_notes"]) >= 1

    # Aligned comparison: VoltSound Audio vs AudioMax
    cmp_am = client.get(
        "/v1/returns/competitors/compare",
        params={
            "competitor_name": "AudioMax",
            "category_name": "Electronics & Audio",
        },
    )
    assert cmp_am.status_code == 200, cmp_am.text
    am_body = cmp_am.json()
    assert am_body["n_owned"] == 1
    assert am_body["n_competitor"] == 1
    assert am_body["competitors_by_name"][0]["competitor_name"] == "AudioMax"
