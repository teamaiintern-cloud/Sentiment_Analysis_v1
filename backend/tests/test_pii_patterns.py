import io

from app.features.pii_redaction.engine import redact_text
from app.models import PiiRule


def test_invalid_regex_rejected(client):
    response = client.put(
        "/v1/privacy/patterns",
        json={"rules": [{"name": "bad", "entity_type": "ORDER_ID", "pattern": "(", "enabled": True}]},
    )
    assert response.status_code == 400, response.text
    assert "Invalid regex" in response.text


def test_empty_match_regex_rejected(client):
    response = client.put(
        "/v1/privacy/patterns",
        json={"rules": [{"name": "empty", "entity_type": "CUSTOM", "pattern": "a*", "enabled": True}]},
    )
    assert response.status_code == 400, response.text


def test_disabled_pattern_does_not_run_and_can_be_deleted(client):
    created = client.put(
        "/v1/privacy/patterns",
        json={"rules": [{"name": "tenant-zx", "entity_type": "ORDER_ID", "pattern": r"\bZX-\d{6}\b", "enabled": True}]},
    )
    assert created.status_code == 200, created.text
    rule_id = created.json()["rules"][0]["id"]

    enabled = client.post("/v1/privacy/redact-preview", json={"text": "Please check ZX-123456 today."})
    assert "ZX-123456" not in enabled.json()["redacted_text"]

    disabled = client.put(
        "/v1/privacy/patterns",
        json={
            "rules": [
                {
                    "id": rule_id,
                    "name": "tenant-zx",
                    "entity_type": "ORDER_ID",
                    "pattern": r"\bZX-\d{6}\b",
                    "enabled": False,
                }
            ]
        },
    )
    assert disabled.status_code == 200, disabled.text
    preview = client.post("/v1/privacy/redact-preview", json={"text": "Please check ZX-123456 today."})
    assert preview.status_code == 200
    assert "ZX-123456" in preview.json()["redacted_text"]

    deleted = client.delete(f"/v1/privacy/patterns/{rule_id}")
    assert deleted.status_code == 200, deleted.text
    listed = client.get("/v1/privacy/patterns").json()["rules"]
    assert all(r["id"] != rule_id for r in listed)


def test_custom_pattern_uses_typed_placeholder_and_import(client):
    put = client.put(
        "/v1/privacy/patterns",
        json={"rules": [{"name": "tenant-zx", "entity_type": "ORDER_ID", "pattern": r"\bZX-\d{6}\b", "enabled": True}]},
    )
    assert put.status_code == 200, put.text
    preview = client.post("/v1/privacy/redact-preview", json={"text": "Please check ZX-123456 today."})
    assert preview.status_code == 200
    assert "ZX-123456" not in preview.json()["redacted_text"]
    assert any(item["entity_type"] == "ORDER_ID" for item in preview.json()["entities"])

    imported = client.post(
        "/v1/feedback/imports",
        files={"file": ("z.csv", io.BytesIO(b'external_id,text\nzx-1,"Please check ZX-123456 today."\n'), "text/csv")},
    )
    assert imported.status_code == 200, imported.text
    assert "ZX-123456" not in imported.text


def test_custom_pattern_does_not_override_card_detector():
    rule = PiiRule(name="digits", entity_type="CUSTOM", pattern=r"\d{4}-\d{4}-\d{4}-\d{4}", enabled=True)
    result = redact_text("Paid 4532-0150-9912-3456 today.", tenant_rules=[rule])
    assert "4532-0150-9912-3456" not in result.redacted_text
    assert any(item["entity_type"] == "CARD" for item in result.entities)
    assert "20261228100000" in redact_text("build 20261228100000 is not a card.", tenant_rules=[rule]).redacted_text
