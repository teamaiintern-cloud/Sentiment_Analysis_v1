import io
import logging

from sqlalchemy import select

from app.features.pii_redaction.engine import redact_text
from app.models import FeedbackFtsDocument, FeedbackItem, ImportErrorRow, PiiVaultEncrypted, RedactionAudit


RAW = "Fast delivery from Ali (0300-5551234), but the jacket zip broke on day one."


def test_preview_user_examples(client):
    first = client.post(
        "/v1/privacy/redact-preview",
        json={"text": "Ref INV_2026_00841, acct: ACCT-77812-US, ticket #TCK-4419 — still missing."},
    )
    assert first.status_code == 200, first.text
    redacted = first.json()["redacted_text"]
    assert "INV_2026_00841" not in redacted
    assert "ACCT-77812-US" not in redacted
    assert "TCK-4419" not in redacted

    second = client.post(
        "/v1/privacy/redact-preview",
        json={"text": "Paid 4532-0150-9912-3456 and IBAN NL91 ABNA 0417 1643 00; build 20261228100000 is not a card."},
    )
    assert second.status_code == 200, second.text
    redacted = second.json()["redacted_text"]
    assert "4532-0150-9912-3456" not in redacted
    assert "NL91 ABNA 0417 1643 00" not in redacted
    assert "20261228100000" in redacted
    assert "build" in redacted


def test_redaction_masks_name_and_phone():
    result = redact_text(RAW)
    assert "Ali" not in result.redacted_text
    assert "0300-5551234" not in result.redacted_text
    assert result.verified
    assert any(e["entity_type"] == "PHONE" for e in result.entities)


def test_locations_and_brands_are_not_falsely_redacted(client):
    samples = [
        "Shipping to Karachi was great, bought on Amazon.",
        "Apple headphones arrived in Lahore, Checkout was smooth.",
        "Great service! Really loved the Jacket and Shoes.",
    ]
    for text in samples:
        res = client.post("/v1/privacy/redact-preview", json={"text": text})
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["redacted_text"] == text, f"False positive redaction: {body}"
        assert body["entities"] == []
        assert body["verified"] is True


def test_preview_and_ingest_store_no_raw_pii(client, db, tenant, caplog):
    preview = client.post("/v1/privacy/redact-preview", json={"text": RAW})
    assert preview.status_code == 200, preview.text
    assert "Ali" not in preview.text
    assert "0300-5551234" not in preview.text

    csv = (
        "external_id,text,email\n"
        'pii-1,"Fast delivery to Karachi from Ali (0300-5551234), but the jacket zip broke on day one. Reach me at ali@example.com",ops@example.com\n'
    )
    with caplog.at_level(logging.INFO):
        imported = client.post(
            "/v1/feedback/imports",
            files={"file": ("pii.csv", io.BytesIO(csv.encode("utf-8")), "text/csv")},
        )
    assert imported.status_code == 200, imported.text
    assert "Ali" not in imported.text
    assert "0300-5551234" not in imported.text
    assert "ali@example.com" not in imported.text
    assert "Karachi" in imported.text  # Location preserved!
    assert "Ali" not in caplog.text
    assert "0300-5551234" not in caplog.text

    item = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "pii-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    assert item is not None
    assert "Ali" not in item.redacted_original
    assert "0300-5551234" not in item.redacted_original
    assert "ali@example.com" not in item.redacted_original
    assert "Karachi" in item.redacted_original

    fts = db.scalar(select(FeedbackFtsDocument).where(FeedbackFtsDocument.feedback_id == item.id))
    assert "Ali" not in fts.redacted_text


def test_pii_vault_list_reveal_and_delete_end_to_end(client, db, tenant):
    put = client.put(
        "/v1/privacy/patterns",
        json={
            "rules": [
                {
                    "name": "tenant-order",
                    "entity_type": "ORDER_ID",
                    "pattern": r"\bZX-\d{6}\b",
                    "enabled": True,
                }
            ]
        },
    )
    assert put.status_code == 200, put.text

    imported = client.post(
        "/v1/feedback/imports",
        json={
            "text": "Please refund order ZX-123456 for customer Sara at sara@example.com or 0300-5551234.",
            "external_id": "vault-e2e-1",
        },
    )
    assert imported.status_code == 200, imported.text
    feedback_id = imported.json()["items"][0]["id"]

    # 1. List vault keys (masked, no plaintext leaked in listing)
    listed = client.get(f"/v1/privacy/vault?feedback_id={feedback_id}")
    assert listed.status_code == 200, listed.text
    entries = listed.json()["entries"]
    assert len(entries) >= 3
    assert "sara@example.com" not in listed.text
    assert "ZX-123456" not in listed.text
    assert "0300-5551234" not in listed.text

    # 2. Reveal individual key via GET and POST (any logged-in user allowed, zero RBAC 403)
    first_token = entries[0]["token_id"]
    revealed_get = client.get(f"/v1/privacy/vault/{first_token}/reveal")
    assert revealed_get.status_code == 200, revealed_get.text
    assert revealed_get.json()["original_value"] in {"ZX-123456", "Sara", "sara@example.com", "0300-5551234"}

    revealed_post = client.post("/v1/privacy/vault/reveal", json={"token_id": first_token})
    assert revealed_post.status_code == 200, revealed_post.text
    assert revealed_post.json()["original_value"] == revealed_get.json()["original_value"]

    audit = db.scalar(
        select(RedactionAudit).where(
            RedactionAudit.token_id == first_token,
            RedactionAudit.action == "vault_reveal",
        )
    )
    assert audit is not None
    assert "ZX-123456" not in str(audit.entity_types)

    # 3. Delete single vault key -> permanently deleted while redacted placeholder stays intact in feedback!
    deleted_one = client.delete(f"/v1/privacy/vault/{first_token}")
    assert deleted_one.status_code == 200, deleted_one.text
    assert client.get(f"/v1/privacy/vault/{first_token}/reveal").status_code == 404

    item = db.scalar(select(FeedbackItem).where(FeedbackItem.id == feedback_id))
    assert item is not None
    assert "ZX-123456" not in item.redacted_original
    assert "sara@example.com" not in item.redacted_original

    # 4. Purge remaining vault keys for this feedback item
    purged = client.delete(f"/v1/privacy/vault/feedback/{feedback_id}")
    assert purged.status_code == 200, purged.text
    assert purged.json()["deleted_count"] >= 2
    remaining = client.get(f"/v1/privacy/vault?feedback_id={feedback_id}").json()["entries"]
    assert remaining == []

    # Redacted feedback text still exists safely
    db.expire_all()
    item_after = db.get(FeedbackItem, feedback_id)
    assert item_after is not None
    assert "[EMAIL_1]" in item_after.redacted_original or "[PHONE_1]" in item_after.redacted_original


def test_subject_deletion_purges_vault_feedback_and_fts(client, db, tenant):
    csv = 'external_id,text\ndel-1,"Fast delivery from Ali (0300-5551234), thanks."\n'
    imported = client.post(
        "/v1/feedback/imports",
        files={"file": ("d.csv", io.BytesIO(csv.encode("utf-8")), "text/csv")},
    )
    assert imported.status_code == 200, imported.text
    item = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "del-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    assert item is not None
    item_id = item.id
    deleted = client.post("/v1/privacy/delete-subject", json={"feedback_id": str(item_id)})
    assert deleted.status_code == 200, deleted.text
    db.expire_all()
    assert db.get(FeedbackItem, item_id) is None
    assert db.scalar(select(FeedbackFtsDocument).where(FeedbackFtsDocument.feedback_id == item_id)) is None
    assert db.scalar(select(PiiVaultEncrypted).where(PiiVaultEncrypted.feedback_id == item_id)) is None
