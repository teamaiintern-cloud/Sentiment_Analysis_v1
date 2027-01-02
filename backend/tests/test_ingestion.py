import io
import json
from pathlib import Path

from sqlalchemy import func, select

from app.core.config import BACKEND_ROOT, get_settings
from app.models import FeedbackFtsDocument, FeedbackItem, FeedbackSource, ImportErrorRow


def _csv_bytes(rows):
    header = "external_id,text,timestamp,channel,sku,region,app_version,customer_tier\n"
    lines = [header]
    for row in rows:
        lines.append(
            ",".join(
                [
                    row.get("external_id", ""),
                    '"' + row.get("text", "").replace('"', '""') + '"',
                    row.get("timestamp", ""),
                    row.get("channel", "web"),
                    row.get("sku", "SKU-1"),
                    row.get("region", "PK"),
                    row.get("app_version", "1.0"),
                    row.get("customer_tier", "standard"),
                ]
            )
            + "\n"
        )
    return "".join(lines).encode("utf-8")


def test_direct_text_ingestion_and_transparent_duplicate_flag(client, db, tenant):
    # Direct text input #1
    r1 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Great service and super fast delivery!",
            "channel": "web",
            "product_sku": "JACKET-01",
            "display_name": "manual-test",
        },
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["accepted"] == 1
    assert b1["rejected"] == 0
    item1 = b1["items"][0]
    assert item1["analysis_status"] == "COMPLETED"
    assert item1["is_duplicate_content"] is False

    # Direct text input #2 with identical text MUST NOT be silently dropped;
    # instead it is accepted and transparently flagged.
    r2 = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Great service and super fast delivery!",
            "channel": "web",
            "product_sku": "JACKET-01",
        },
    )
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["accepted"] == 1
    item2 = b2["items"][0]
    assert item2["id"] != item1["id"]
    assert item2["is_duplicate_content"] is True
    assert item2["duplicate_of_id"] == item1["id"]

    count = db.scalar(
        select(func.count()).select_from(FeedbackItem).where(FeedbackItem.project_id == tenant["project_id"])
    )
    assert count == 2


def test_csv_import_saves_local_file_and_quarantines_malformed_rows(client, db, tenant):
    rows = [
        {
            "external_id": f"t-{i}",
            "text": f"Fast delivery and great quality on batch {i}!",
            "timestamp": "2026-12-01T10:00:00Z",
        }
        for i in range(12)
    ]
    rows.extend(
        [
            {"external_id": "bad-1", "text": "", "timestamp": "2026-12-01T10:00:00Z"},
            {"external_id": "bad-2", "text": "   ", "timestamp": ""},
            {"external_id": "bad-3", "text": "x", "timestamp": ""},
        ]
    )
    response = client.post(
        "/v1/feedback/imports",
        files={"file": ("feedback_sample.csv", io.BytesIO(_csv_bytes(rows)), "text/csv")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 12
    assert body["rejected"] == 3
    assert len(body["errors"]) == 3
    assert all(err["error_reason"] for err in body["errors"])

    # Hybrid storage check: raw CSV saved on local disk, metadata saved in Supabase
    source = db.scalar(
        select(FeedbackSource).where(FeedbackSource.project_id == tenant["project_id"])
    )
    assert source is not None
    assert source.file_name == "feedback_sample.csv"
    assert source.file_size and source.file_size > 0
    assert source.file_path
    saved_path = Path(source.file_path)
    if not saved_path.is_absolute():
        saved_path = BACKEND_ROOT / saved_path
    assert saved_path.exists()
    uploads_dir = get_settings().uploads_path()
    assert uploads_dir in saved_path.parents or saved_path.parent == uploads_dir
    assert source.row_counts["accepted"] == 12
    assert source.row_counts["rejected"] == 3

    items = db.scalars(
        select(FeedbackItem).where(FeedbackItem.project_id == tenant["project_id"])
    ).all()
    assert len(items) == 12
    assert all(it.analysis_status == "COMPLETED" for it in items)

    errors = db.scalars(
        select(ImportErrorRow).where(ImportErrorRow.project_id == tenant["project_id"])
    ).all()
    assert len(errors) == 3


def test_json_file_upload_saves_local_file_and_handles_errors(client, db, tenant):
    records = [
        {"external_id": "j-1", "comment": "Package arrived quickly and the fit was perfect.", "channel": "app"},
        {"external_id": "j-2", "comment": "Fast delivery, great service.", "channel": "web"},
        {"external_id": "j-bad", "comment": ""},
    ]
    raw_json = json.dumps(records).encode("utf-8")
    response = client.post(
        "/v1/feedback/imports",
        files={"file": ("reviews.json", io.BytesIO(raw_json), "application/json")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 2
    assert body["rejected"] == 1
    assert len(body["errors"]) == 1

    source = db.scalar(
        select(FeedbackSource).where(FeedbackSource.project_id == tenant["project_id"])
    )
    assert source.type == "json"
    assert source.file_name == "reviews.json"
    assert source.file_path
    json_saved = Path(source.file_path)
    if not json_saved.is_absolute():
        json_saved = BACKEND_ROOT / json_saved
    assert json_saved.exists()

    item = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "j-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    assert item is not None
    assert item.analysis_status == "COMPLETED"
    fts = db.scalar(select(FeedbackFtsDocument).where(FeedbackFtsDocument.feedback_id == item.id))
    assert fts is not None
    assert fts.redacted_text == item.redacted_original


def test_reimport_with_external_id_upserts_without_duplicate(client, db, tenant):
    first = [{"external_id": "ticket-1", "text": "The zipper broke on day one.", "timestamp": "2026-12-01T10:00:00Z"}]
    r1 = client.post("/v1/feedback/imports", files={"file": ("a.csv", io.BytesIO(_csv_bytes(first)), "text/csv")})
    assert r1.status_code == 200, r1.text
    source_id = r1.json()["source_id"]

    second = [{"external_id": "ticket-1", "text": "The zipper broke on day two after washing.", "timestamp": "2026-12-02T10:00:00Z"}]
    r2 = client.post(
        "/v1/feedback/imports",
        data={"source_id": source_id},
        files={"file": ("b.csv", io.BytesIO(_csv_bytes(second)), "text/csv")},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["updated"] == 1

    count = db.scalar(
        select(func.count()).select_from(FeedbackItem).where(
            FeedbackItem.project_id == tenant["project_id"],
            FeedbackItem.external_id == "ticket-1",
        )
    )
    assert count == 1
    item = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "ticket-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    assert "day two" in item.redacted_original
    assert item.analysis_status == "COMPLETED"
    assert item.dataset_type == "owned"


def test_csv_without_external_id_does_not_drop_identical_short_reviews(client, db, tenant):
    csv_raw = 'text,channel\n"Great service!",web\n"Great service!",mobile\n'.encode("utf-8")
    resp = client.post(
        "/v1/feedback/imports",
        files={"file": ("short.csv", io.BytesIO(csv_raw), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["accepted"] == 2
    count = db.scalar(
        select(func.count()).select_from(FeedbackItem).where(FeedbackItem.project_id == tenant["project_id"])
    )
    assert count == 2


def test_revoke_and_purge_source_maintains_integrity(client, db, tenant):
    rows = [{"external_id": "rev-1", "text": "Courier left the parcel in the rain.", "timestamp": "2026-12-01T10:00:00Z"}]
    imported = client.post("/v1/feedback/imports", files={"file": ("r.csv", io.BytesIO(_csv_bytes(rows)), "text/csv")})
    source_id = imported.json()["source_id"]
    item = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "rev-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    assert db.scalar(select(FeedbackFtsDocument).where(FeedbackFtsDocument.feedback_id == item.id)) is not None

    deleted = client.delete(f"/v1/feedback/sources/{source_id}")
    assert deleted.status_code == 200, deleted.text
    db.expire_all()
    assert db.scalar(select(FeedbackFtsDocument).where(FeedbackFtsDocument.source_id == source_id)) is None
    hidden = db.get(FeedbackItem, item.id)
    assert hidden.status == "hidden"

    # Analytics endpoints still respond cleanly after source deletion
    assert client.get("/v1/feedback/items").status_code == 200
    assert client.get("/v1/sentiment/themes").status_code == 200
    assert client.get("/v1/sentiment/pipeline/completeness").status_code == 200


def test_sync_csv_source_is_noop(client):
    rows = [{"external_id": "sync-1", "text": "Support replied the same day.", "timestamp": "2026-12-01T10:00:00Z"}]
    imported = client.post("/v1/feedback/imports", files={"file": ("s.csv", io.BytesIO(_csv_bytes(rows)), "text/csv")})
    source_id = imported.json()["source_id"]
    synced = client.post(f"/v1/feedback/sources/{source_id}/sync")
    assert synced.status_code == 200
    assert synced.json()["status"] == "noop"


def test_csv_bom_cp1252_numeric_ids_and_json_bom_ndjson_work_cleanly(client):
    from app.features.ingestion.service import parse_csv_bytes, parse_json_payload

    # Unit checks for Excel BOM, CP1252 apostrophes, non-float numeric IDs, and NDJSON
    bom_csv = "\ufeffexternal_id,product_sku,text\n101,SKU-001,Great jacket!\n,SKU-002,Fast shipping\n103,SKU-001,Broke\n".encode("utf-8")
    parsed_csv = parse_csv_bytes(bom_csv)
    assert parsed_csv[0]["external_id"] == "101"
    assert parsed_csv[1]["external_id"] is None
    assert parsed_csv[2]["external_id"] == "103"

    cp1252 = b"external_id,text\n1,It\x92s great quality!\n"
    assert parse_csv_bytes(cp1252)[0]["text"] == "It\u2019s great quality!"

    bom_json = '\ufeff{"reviews": [{"external_id": "j1", "text": "Loved it!"}]}'.encode("utf-8")
    assert parse_json_payload(bom_json)[0]["external_id"] == "j1"
    ndjson = b'{"external_id": "n1", "text": "Line one"}\n{"external_id": "n2", "text": "Line two"}\n'
    assert len(parse_json_payload(ndjson)) == 2

    # End-to-end upload of UTF-8 BOM CSV with address PII & numeric ID
    res = client.post(
        "/v1/feedback/imports",
        files={"file": ("excel_bom.csv", io.BytesIO(bom_csv), "text/csv")},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["accepted"] == 3
    assert body["rejected"] == 0
    assert body["file_metadata"]["stored_locally"] is True
    saved_disk = BACKEND_ROOT / body["file_metadata"]["file_path"]
    assert saved_disk.exists() and saved_disk.read_bytes() == bom_csv
    ext_ids = {item["external_id"] for item in body["items"]}
    assert "101" in ext_ids and "103" in ext_ids
    assert "101.0" not in ext_ids


def test_ecommerce_csv_reviewtext_and_category_map_into_analysis(client):
    from app.features.ingestion.service import map_row, parse_csv_bytes

    csv_path = Path(__file__).resolve().parents[2] / "data" / "E-commerce.csv"
    raw = csv_path.read_bytes()
    rows = parse_csv_bytes(raw)
    assert len(rows) == 31
    mapped = map_row(rows[0], None)
    assert mapped["text"]
    assert "camera" in mapped["text"].lower()
    assert mapped["category_name"] == "Electronics"
    assert mapped["product_name"] == "Electronics"
    assert "ReviewText" not in (mapped.get("extra") or {})

    response = client.post(
        "/v1/feedback/imports",
        files={"file": ("E-commerce.csv", io.BytesIO(raw), "text/csv")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 31
    assert body["rejected"] == 0
    first = body["items"][0]
    assert first["redacted_original"]
    assert "camera" in first["redacted_original"].lower()
    assert first["product_name"] == "Electronics"
    assert first["category_name"] == "Electronics"
    assert first["analysis_status"] == "COMPLETED"
    listed = client.get("/v1/feedback/items")
    assert listed.status_code == 200, listed.text
    match = next(item for item in listed.json()["items"] if item["id"] == first["id"])
    assert match["product_name"] == "Electronics"
    assert match["category_name"] == "Electronics"


def test_flexible_review_headers_and_semicolon_csv(client):
    from app.features.ingestion.service import map_row, parse_csv_bytes, parse_json_payload

    spaced = parse_csv_bytes(b"Review Text,Product Category\nGreat sound quality and fast delivery.,Electronics\n")
    mapped = map_row(spaced[0], None)
    assert mapped["text"] == "Great sound quality and fast delivery."
    assert mapped["product_name"] == "Electronics"
    assert mapped["category_name"] == "Electronics"

    semicolon = parse_csv_bytes(b"Category;ReviewText\nBooks;Loved the pacing and the ending.\n")
    mapped_semi = map_row(semicolon[0], None)
    assert mapped_semi["text"] == "Loved the pacing and the ending."
    assert mapped_semi["product_name"] == "Books"

    parsed_json = parse_json_payload({"ReviewText": "Battery died after two days.", "Category": "Electronics"})
    mapped_json = map_row(parsed_json[0], None)
    assert mapped_json["text"] == "Battery died after two days."
    assert mapped_json["product_name"] == "Electronics"

    response = client.post(
        "/v1/feedback/imports",
        files={
            "file": (
                "headers.csv",
                io.BytesIO(b"ReviewText,Category\nThe zipper broke on day one.,Apparel\n"),
                "text/csv",
            )
        },
    )
    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert "zipper" in item["redacted_original"].lower()
    assert item["product_name"] == "Apparel"
    assert item["category_name"] == "Apparel"
    assert item["analysis_status"] == "COMPLETED"
