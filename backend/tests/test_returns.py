"""Returns import, SKU mapping, QA inspections, analytics, and isolation."""

from uuid import uuid4


def _sku(client, sku="AERO-JKT-001", name="Aero Winter Jacket"):
    res = client.post(
        "/v1/catalog/skus",
        json={
            "sku": sku,
            "product_name": name,
            "category_name": "Outerwear & Jackets",
            "brand": "NorthPeak",
            "variant": "Navy",
            "size": "M",
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_import_valid_csv_with_multiple_skus(client):
    _sku(client, "AERO-JKT-001")
    _sku(client, "TRAIL-SNK-002", "Trail Runner Sneakers")
    csv_body = (
        "external_return_id,sku,quantity,customer_reason,return_date,order_id\n"
        "R-100,AERO-JKT-001,1,The zipper is broken,2026-12-02,O-1\n"
        "R-100,TRAIL-SNK-002,2,runs small,2026-12-02,O-1\n"
    )
    res = client.post("/v1/returns/import", files={"file": ("returns.csv", csv_body, "text/csv")})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["accepted"] == 2
    listed = client.get("/v1/returns").json()
    assert listed["total"] == 1
    assert len(listed["returns"][0]["items"]) == 2


def test_import_valid_json_returns(client):
    _sku(client)
    res = client.post(
        "/v1/returns/import",
        json={
            "returns": [
                {
                    "external_return_id": "R-JSON-1",
                    "order_id": "O-9",
                    "return_date": "2026-12-04",
                    "items": [{"sku": "AERO-JKT-001", "quantity": 1, "customer_reason": "too small"}],
                }
            ]
        },
    )
    assert res.status_code == 200, res.text
    assert res.json()["accepted"] == 1
    detail = client.get("/v1/returns").json()["returns"][0]
    assert detail["external_return_id"] == "R-JSON-1"
    assert detail["items"][0]["return_reason_code"] == "runs_small"


def test_reject_invalid_return_file_format(client):
    res = client.post("/v1/returns/import", files={"file": ("returns.txt", b"nope", "text/plain")})
    assert res.status_code == 400


def test_detect_duplicate_return_records(client):
    _sku(client)
    payload = {"external_return_id": "R-DUP", "sku": "AERO-JKT-001", "quantity": 1, "customer_reason": "broken zipper"}
    first = client.post("/v1/returns/import", json=[payload])
    assert first.status_code == 200, first.text
    second = client.post("/v1/returns/import", json=[payload])
    assert second.status_code == 200, second.text
    assert second.json()["duplicates"] == 1
    assert client.get("/v1/returns").json()["total"] == 1


def test_unknown_sku_goes_to_unmapped_queue(client):
    res = client.post(
        "/v1/returns/import",
        json=[{"external_return_id": "R-UNK", "sku": "NOT-IN-CATALOG", "quantity": 1, "customer_reason": "damaged"}],
    )
    assert res.status_code == 200, res.text
    assert res.json()["unmapped"] == 1
    queued = client.get("/v1/returns/unmapped").json()["items"]
    assert queued[0]["sku_code"] == "NOT-IN-CATALOG"
    catalog = client.get("/v1/catalog/skus").json()["skus"]
    assert all(row["sku"] != "NOT-IN-CATALOG" for row in catalog)


def test_manually_map_unmapped_sku(client):
    sku = _sku(client)
    client.post(
        "/v1/returns/import",
        json=[{"external_return_id": "R-MAP", "sku": "UNKNOWN-1", "quantity": 1, "customer_reason": "poor fit"}],
    )
    item = client.get("/v1/returns/unmapped").json()["items"][0]
    mapped = client.post(f"/v1/returns/unmapped/{item['id']}/map", json={"sku_id": sku["id"]})
    assert mapped.status_code == 200, mapped.text
    assert mapped.json()["sku_code"] == "AERO-JKT-001"
    assert client.get("/v1/returns/unmapped").json()["items"] == []


def test_normalize_customer_reasons_without_overwriting_original(client):
    _sku(client)
    client.post(
        "/v1/returns/import",
        json=[{"external_return_id": "R-RSN", "sku": "AERO-JKT-001", "quantity": 1, "customer_reason": "The zipper is broken"}],
    )
    item = client.get("/v1/returns").json()["returns"][0]["items"][0]
    assert item["customer_reason"] == "The zipper is broken"
    assert item["return_reason_code"] == "broken_zipper"
    patched = client.patch(
        f"/v1/returns/{item['return_id']}",
        json={"items": [{"id": item["id"], "return_reason_code": "manufacturing_defect"}]},
    )
    assert patched.status_code == 200, patched.text
    updated = patched.json()["items"][0]
    assert updated["customer_reason"] == "The zipper is broken"
    assert updated["return_reason_code"] == "manufacturing_defect"


def _import_one(client):
    _sku(client)
    client.post(
        "/v1/returns/import",
        json=[{"external_return_id": "R-QA", "sku": "AERO-JKT-001", "quantity": 1, "customer_reason": "The zipper is broken"}],
    )
    ret = client.get("/v1/returns").json()["returns"][0]
    return ret, ret["items"][0]


def test_create_qa_inspection_and_confirm_defect(client):
    ret, item = _import_one(client)
    started = client.post(f"/v1/returns/{ret['id']}/inspections", json={"return_item_id": item["id"]})
    assert started.status_code == 200, started.text
    assert started.json()["inspection_status"] == "in_progress"
    done = client.patch(
        f"/v1/returns/inspections/{started.json()['id']}",
        json={
            "inspection_status": "completed",
            "qa_result": "defect_confirmed",
            "confirmed_defect_code": "broken_zipper",
            "disposition": "repair",
            "qa_notes": "Zipper teeth missing",
        },
    )
    assert done.status_code == 200, done.text
    assert done.json()["qa_result"] == "defect_confirmed"
    assert done.json()["disposition"] == "repair"
    detail = client.get(f"/v1/returns/{ret['id']}").json()
    assert detail["items"][0]["qa_confirmed_defect_code"] == "broken_zipper"
    assert detail["items"][0]["customer_reason"] == "The zipper is broken"


def test_record_no_defect_found_and_update_disposition(client):
    ret, item = _import_one(client)
    started = client.post(f"/v1/returns/{ret['id']}/inspections", json={"return_item_id": item["id"]})
    done = client.patch(
        f"/v1/returns/inspections/{started.json()['id']}",
        json={"inspection_status": "completed", "qa_result": "no_defect_found", "disposition": "restock"},
    )
    assert done.status_code == 200, done.text
    updated = client.patch(
        f"/v1/returns/inspections/{started.json()['id']}",
        json={"inspection_status": "completed", "disposition": "refund"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["disposition"] == "refund"
    assert updated.json()["qa_result"] == "no_defect_found"


def test_link_return_with_existing_owned_feedback(client):
    _sku(client)
    fb = client.post("/v1/feedback/imports", json={"text": "The Aero Jacket zipper broke after two days. I returned it.", "external_id": "fb-ret-1"})
    assert fb.status_code == 200, fb.text
    feedback_id = fb.json()["items"][0]["id"]
    client.post(
        "/v1/returns/import",
        json=[{"external_return_id": "R-FB", "sku": "AERO-JKT-001", "quantity": 1, "customer_reason": "zipper broke", "feedback_id": feedback_id}],
    )
    item = client.get("/v1/returns").json()["returns"][0]["items"][0]
    assert item["feedback_id"] == feedback_id
    assert item["linked_feedback"]["id"] == feedback_id
    owned = client.get("/v1/feedback/items?dataset_type=owned").json()["items"]
    assert len(owned) == 1


def test_return_counts_and_filters(client):
    _sku(client, "AERO-JKT-001")
    _sku(client, "TRAIL-SNK-002", "Trail Runner Sneakers")
    client.post(
        "/v1/returns/import",
        json=[
            {"external_return_id": "R-A", "sku": "AERO-JKT-001", "quantity": 1, "customer_reason": "zipper broken", "return_date": "2026-12-02"},
            {"external_return_id": "R-B", "sku": "TRAIL-SNK-002", "quantity": 3, "customer_reason": "runs small", "return_date": "2026-12-10"},
        ],
    )
    analytics = client.get("/v1/returns/analytics").json()
    assert analytics["total_returns"] == 2
    assert analytics["total_returned_units"] == 4
    assert analytics["return_rate"] is None
    filtered = client.get("/v1/returns/analytics?sku=AERO-JKT-001").json()
    assert filtered["total_returned_units"] == 1
    listed = client.get("/v1/returns?sku=TRAIL-SNK-002&reason=runs_small").json()
    assert listed["total"] == 1
    brand = client.get("/v1/returns?brand=NorthPeak").json()
    assert brand["total"] == 2
    dated = client.get("/v1/returns?start_date=2026-12-09&end_date=2026-12-11").json()
    assert dated["total"] == 1


def test_returns_are_workspace_scoped(client, db_factory):
    from app.core.auth import SessionContext, get_session
    from app.main import app
    from app.models import Project, User, Workspace

    _sku(client)
    client.post("/v1/returns/import", json=[{"external_return_id": "R-ISO", "sku": "AERO-JKT-001", "quantity": 1}])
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
        listed = client.get("/v1/returns").json()
        assert listed["total"] == 0
    finally:
        app.dependency_overrides.clear()
        db = db_factory()
        from tests.conftest import _fast_cleanup_tenant

        _fast_cleanup_tenant(db, other_ws, other_project, other_user)
        db.close()
