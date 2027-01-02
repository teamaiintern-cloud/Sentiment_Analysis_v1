from app.features.pii_redaction.engine import redact_text


def _assert_clean(text: str, forbidden: list[str]):
    result = redact_text(text)
    for item in forbidden:
        assert item not in result.redacted_text, f"Expected {item!r} redacted in: {result.redacted_text!r}"
    assert result.verified
    return result


def test_invoice_account_ticket_are_not_person():
    text = "Ref INV_2026_00841, acct: ACCT-77812-US, ticket #TCK-4419 — still missing."
    result = _assert_clean(text, ["INV_2026_00841", "ACCT-77812-US", "TCK-4419"])
    kinds = {e["entity_type"] for e in result.entities}
    assert "PERSON" not in kinds
    assert "ORDER_ID" in kinds or "ACCOUNT_ID" in kinds


def test_card_iban_and_build_number():
    text = "Paid 4532-0150-9912-3456 and IBAN NL91 ABNA 0417 1643 00; build 20261228100000 is not a card."
    result = _assert_clean(text, ["4532-0150-9912-3456", "NL91 ABNA 0417 1643 00"])
    assert "20261228100000" in result.redacted_text
    assert "build" in result.redacted_text
    assert any(e["entity_type"] == "CARD" for e in result.entities)
    assert any(e["entity_type"] == "IBAN" for e in result.entities)


def test_cnic_ssn_ip_and_street_address_redacted():
    text = (
        "CNIC 42101-1234567-1, SSN 123-45-6789, IP 192.168.10.42, "
        "ship to 742 Evergreen Terrace, Karachi."
    )
    result = _assert_clean(
        text,
        ["42101-1234567-1", "123-45-6789", "192.168.10.42", "742 Evergreen Terrace"],
    )
    kinds = {e["entity_type"] for e in result.entities}
    assert "CNIC" in kinds
    assert "SSN" in kinds
    assert "IP" in kinds
    assert "ADDRESS" in kinds
    # City name Karachi MUST remain preserved
    assert "Karachi" in result.redacted_text


def test_person_phone_email_still_redact():
    result = _assert_clean(
        "Ali called 0300-5551234 and +92 300 5551234 or ali@example.com",
        ["Ali", "0300-5551234", "+92 300 5551234", "ali@example.com"],
    )
    assert any(e["entity_type"] == "PERSON" for e in result.entities)
    assert any(e["entity_type"] == "PHONE" for e in result.entities)
    assert any(e["entity_type"] == "EMAIL" for e in result.entities)


def test_locations_brands_and_products_not_redacted():
    for text in [
        "Shipping to Karachi was great, bought on Amazon.",
        "Apple headphones arrived in Lahore, Checkout was smooth.",
        "Great service! Really loved the Jacket and Shoes.",
        "Competitor zipper failed in Islamabad.",
        "SKU JACKET-01 version 1.4.0 on 2026-12-28",
    ]:
        result = redact_text(text)
        assert result.redacted_text == text, f"Unexpected redaction: {result.redacted_text!r}"
        assert result.entities == []
        assert result.verified


def test_placeholders_are_not_reredacted():
    result = redact_text("Already redacted [PERSON_1] and [EMAIL_1]")
    assert result.redacted_text == "Already redacted [PERSON_1] and [EMAIL_1]"
    assert result.verified


def test_card_with_spaces_still_redacts():
    result = _assert_clean("Paid 4532 0150 9912 3456 today.", ["4532 0150 9912 3456"])
    assert any(e["entity_type"] == "CARD" for e in result.entities)


def test_mixed_name_and_ticket():
    result = _assert_clean("Ali opened ticket #TCK-4419", ["Ali", "TCK-4419"])
    kinds = [e["entity_type"] for e in result.entities]
    assert "PERSON" in kinds
    assert "ORDER_ID" in kinds


def test_named_roads_housing_addresses_and_south_asian_names_redacted_while_cities_preserved():
    # Exact user-reported case: named road without house number + lowercase "road"
    r1 = _assert_clean(
        "Shipping to Karachi to Ali, (0300-5551234), it will be sent to Chaudhry road",
        ["Ali", "0300-5551234", "Chaudhry road"],
    )
    assert r1.redacted_text == "Shipping to Karachi to [PERSON_1], ([PHONE_1]), it will be sent to [ADDRESS_1]"

    # Compound house/flat/sector/phase/block/town addresses merge into one clean [ADDRESS_1]
    r2 = _assert_clean(
        "Deliver to Sarah Khan at House 12 Street 5 DHA Phase 6 Karachi",
        ["Sarah Khan", "House 12", "Street 5", "DHA Phase 6"],
    )
    assert r2.redacted_text == "Deliver to [PERSON_1] at [ADDRESS_1] Karachi"

    r3 = _assert_clean(
        "Sent to 42 Chaudhry Road, Model Town, Lahore",
        ["42 Chaudhry Road", "Model Town"],
    )
    assert r3.redacted_text == "Sent to [ADDRESS_1], Lahore"
    assert all(e["entity_type"] == "ADDRESS" for e in r3.entities)

    r4 = _assert_clean("Ship to Flat 4B, Clifton Block 5, Karachi", ["Flat 4B", "Clifton Block 5"])
    assert r4.redacted_text == "Ship to [ADDRESS_1], Karachi"

    r5 = _assert_clean("Please deliver to 123 main street by tomorrow", ["123 main street"])
    assert r5.redacted_text == "Please deliver to [ADDRESS_1] by tomorrow"

    r6 = _assert_clean("My address is Sector F-7/2, Street 14, Islamabad", ["Sector F-7/2", "Street 14"])
    assert r6.redacted_text == "My address is [ADDRESS_1], Islamabad"

    # South Asian person name after explicit cue + Tariq road as ADDRESS (not PERSON)
    r7 = _assert_clean(
        "Call Usman at +92-321-9876543 or email usman@company.pk about ORD-9921",
        ["Usman", "+92-321-9876543", "usman@company.pk", "ORD-9921"],
    )
    assert r7.redacted_text == "Call [PERSON_1] at [PHONE_1] or email [EMAIL_1] about [ORDER_ID_1]"

    spoken = _assert_clean(
        "I am [PERSON_1] and I'm calling about order number 123456.",
        ["123456"],
    )
    assert "[ORDER_ID_1]" in spoken.redacted_text
    assert "FR40401" in redact_text("The FR40401 refrigerator arrived yesterday.").redacted_text

    r8 = _assert_clean(
        "Send refund to Bilal, (0333-1234567), Tariq road branch",
        ["Bilal", "0333-1234567", "Tariq road"],
    )
    assert r8.redacted_text == "Send refund to [PERSON_1], ([PHONE_1]), [ADDRESS_1] branch"

    # Non-address idioms must NOT be falsely redacted
    idiom = "Package fell off on the road and went the wrong way in the first place"
    assert redact_text(idiom).redacted_text == idiom
