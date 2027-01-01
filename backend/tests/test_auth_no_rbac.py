"""Verify clean Supabase authentication with ZERO RBAC 403 restrictions."""

from fastapi.testclient import TestClient

from app.main import app


def test_unauthenticated_requests_return_401():
    app.dependency_overrides.clear()
    raw_client = TestClient(app)
    for path in ["/v1/session", "/v1/feedback/items", "/v1/privacy/vault", "/v1/sentiment/pipeline/completeness"]:
        resp = raw_client.get(path)
        assert resp.status_code == 401, f"Expected 401 for {path}, got {resp.status_code}"


def test_authenticated_user_has_full_access_with_zero_rbac_403(client):
    # 1. Session endpoint returns user/workspace/project cleanly (no RBAC roles required)
    sess = client.get("/v1/session")
    assert sess.status_code == 200, sess.text
    assert sess.json()["user_id"]
    assert sess.json()["workspace_id"]
    assert sess.json()["project_id"]

    # 2. Ingest with PII
    ingested = client.post(
        "/v1/feedback/imports",
        json={"text": "Fast delivery from Ali (0300-5551234), but the jacket zipper broke."},
    )
    assert ingested.status_code == 200, ingested.text
    source_id = ingested.json()["source_id"]
    feedback_id = ingested.json()["items"][0]["id"]

    # 3. PII Vault list, reveal, delete (previously blocked by compliance/admin RBAC)
    vault = client.get(f"/v1/privacy/vault?feedback_id={feedback_id}")
    assert vault.status_code == 200, vault.text
    entries = vault.json()["entries"]
    assert entries
    tok = entries[0]["token_id"]
    assert client.get(f"/v1/privacy/vault/{tok}/reveal").status_code == 200
    assert client.delete(f"/v1/privacy/vault/{tok}").status_code == 200

    # 4. Custom PII pattern PUT & DELETE (previously admin-only)
    pat = client.put(
        "/v1/privacy/patterns",
        json={"rules": [{"name": "open-rule", "entity_type": "ORDER_ID", "pattern": r"\bOP-\d{4}\b", "enabled": True}]},
    )
    assert pat.status_code == 200, pat.text
    rule_id = pat.json()["rules"][0]["id"]
    assert client.delete(f"/v1/privacy/patterns/{rule_id}").status_code == 200

    # 5. Label override & Signal override (previously editor-only)
    labels = client.get(f"/v1/sentiment/items/{feedback_id}/labels").json()["labels"]
    assert labels
    assert client.put(
        f"/v1/sentiment/labels/{labels[0]['id']}/override",
        json={"polarity": "neutral", "reason": "open user override"},
    ).status_code == 200
    assert client.patch(
        f"/v1/sentiment/items/{feedback_id}/signals",
        json={"inferred_tone": "neutral", "reason": "open signal override"},
    ).status_code == 200

    # 6. Pipeline threshold update (previously admin-only)
    assert client.put("/v1/sentiment/pipeline/threshold", json={"tau": 0.80}).status_code == 200

    # 7. Observations rebuild & curation (previously editor/admin-only)
    assert client.post("/v1/sentiment/observations/rebuild", json={}).status_code == 200
    obs = client.get("/v1/observations").json()["observations"]
    if obs:
        oid = obs[0]["id"]
        assert client.patch(f"/v1/observations/{oid}", json={"title": "Updated Title", "reason": "open"}).status_code == 200
        assert client.post(f"/v1/observations/{oid}/exclude-snippet", json={"feedback_id": feedback_id, "reason": "open"}).status_code == 200

    # 8. Source revoke/delete (previously admin-only)
    assert client.delete(f"/v1/feedback/sources/{source_id}").status_code == 200
