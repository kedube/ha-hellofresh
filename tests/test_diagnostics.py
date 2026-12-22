"""Diagnostics redaction tests.

The diagnostics export is meant to be shared on GitHub issues, so PII and stable account
identifiers must never survive redaction — including when they ride along inside the captured
request params in ``debug_trace`` (menu_attempts / history_attempts), which are nested several
levels deep.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from homeassistant.components.diagnostics import async_redact_data
import pytest

from custom_components.hellofresh import diagnostics as diagnostics_module
from custom_components.hellofresh.api import (
    HelloFreshAccountData,
    HelloFreshClient,
    HelloFreshRecipe,
    HelloFreshWeek,
)
from custom_components.hellofresh.diagnostics import TO_REDACT
from custom_components.hellofresh.normalizers import _template_debug_path


def _redact(payload):
    return async_redact_data(payload, TO_REDACT)


def test_debug_trace_params_redact_pii_and_identifiers() -> None:
    """postcode / customerPlanId / subscription must be redacted inside debug_trace params."""
    diagnostics = {
        "runtime": {
            "debug_trace": {
                "menu_attempts": [
                    {
                        "path": "/gw/my-deliveries/menu",
                        "params": {
                            "postcode": "01103",
                            "customerPlanId": "00000000-0000-4000-8000-a00000000001",
                            "subscription": "1000001",
                            "product-sku": "US-CBU-3-2-0",
                        },
                    }
                ],
                "history_attempts": [
                    {
                        "path": "/gw/my-deliveries/past-deliveries",
                        "params": {"subscription": "1000001", "postalCode": "01103"},
                    }
                ],
            }
        }
    }

    redacted = _redact(diagnostics)
    menu_params = redacted["runtime"]["debug_trace"]["menu_attempts"][0]["params"]
    history_params = redacted["runtime"]["debug_trace"]["history_attempts"][0]["params"]

    assert menu_params["postcode"] == "**REDACTED**"
    assert menu_params["customerPlanId"] == "**REDACTED**"
    assert menu_params["subscription"] == "**REDACTED**"
    assert history_params["subscription"] == "**REDACTED**"
    assert history_params["postalCode"] == "**REDACTED**"
    # Non-PII generic box/plan SKU is preserved (useful for debugging box-type issues).
    assert menu_params["product-sku"] == "US-CBU-3-2-0"


def test_new_identifier_keys_redacted() -> None:
    """customerUUID / public_id / coupon_code must not survive redaction."""
    diagnostics = {
        "runtime": {
            "debug_trace": {
                "payment_attempts": [
                    {
                        "path": "/gw/payments/balance/transactions",
                        "params": {"customerUUID": "cust-uuid-123", "types": "DEBIT"},
                    }
                ],
                "tracking_attempts": [{"path": "/gw/scm/...", "public_id": "track-uuid-456"}],
            },
            "subscriptions": [{"coupon_code": "HF-VOUCHER-789"}],
        }
    }

    redacted = _redact(diagnostics)
    trace = redacted["runtime"]["debug_trace"]
    assert trace["payment_attempts"][0]["params"]["customerUUID"] == "**REDACTED**"
    assert trace["tracking_attempts"][0]["public_id"] == "**REDACTED**"
    assert redacted["runtime"]["subscriptions"][0]["coupon_code"] == "**REDACTED**"


def test_the_coupon_in_a_refused_wallet_request_is_redacted() -> None:
    body = {"legacyVoucherCode": "SAVE20", "legacyVoucherShippedDiscountedBoxes": 2}
    redacted = _redact({"runtime": {"debug_trace": {"wallet_attempts": [{"json_payload": body}]}}})
    sent = redacted["runtime"]["debug_trace"]["wallet_attempts"][0]["json_payload"]
    assert sent == {"legacyVoucherCode": "**REDACTED**", "legacyVoucherShippedDiscountedBoxes": 2}


def test_pricing_attempt_payload_ids_redacted() -> None:
    """The cart-pricing debug trace records its full json_payload, whose ID keys use the
    all-caps-ID spelling (customerID/subscriptionID/planID) — async_redact_data is
    case-sensitive, so each spelling must be listed or the export leaks stable ids."""
    diagnostics = {
        "runtime": {
            "debug_trace": {
                "pricing_attempts": [
                    {
                        "path": "/gw/api/cart/price",
                        "json_payload": {
                            "customerID": 12345678,
                            "subscriptionID": 1000001,
                            "planID": "00000000-0000-4000-8000-a00000000001",
                            "boxSize": 3,
                        },
                    }
                ],
            }
        }
    }

    payload = _redact(diagnostics)["runtime"]["debug_trace"]["pricing_attempts"][0]["json_payload"]
    assert payload["customerID"] == "**REDACTED**"
    assert payload["subscriptionID"] == "**REDACTED**"
    assert payload["planID"] == "**REDACTED**"
    assert payload["boxSize"] == 3  # non-identifying request shape is kept for debugging


def test_template_debug_path_strips_account_identifiers() -> None:
    """Ids baked into a path string (unreachable by key-name redaction) are templated out."""
    cases = {
        "/gw/api/subscriptions/1000001/delivery_dates/2026-W25": (
            "/gw/api/subscriptions/{id}/delivery_dates/2026-W25"
        ),
        "/gw/api/subscriptions/1000001/oneoff": "/gw/api/subscriptions/{id}/oneoff",
        "/gw/api/customers/me/subscriptions/1000001/deliveries": (
            "/gw/api/customers/me/subscriptions/{id}/deliveries"
        ),
        "/gw/api/plans/00000000-0000-4000-8000-a00000000001/changePlanDeliveryDetails": (
            "/gw/api/plans/{id}/changePlanDeliveryDetails"
        ),
        "/gw/payments/customers/cust-uuid-123/balance": ("/gw/payments/customers/{id}/balance"),
        "/gw/scm/tracking-ids/track/public-id/track-uuid-456": (
            "/gw/scm/tracking-ids/track/public-id/{id}"
        ),
        # A non-identifier path (ISO week) is left untouched.
        "/gw/v1/carts/2026-W25": "/gw/v1/carts/2026-W25",
        # The balance regex must NOT fire on /customers/me/subscriptions/... (no /balance).
        "/gw/api/customers/me/info": "/gw/api/customers/me/info",
    }
    for raw, expected in cases.items():
        assert _template_debug_path(raw) == expected, raw


def test_record_debug_attempt_templates_path() -> None:
    """The recorder itself templates the path, so the stored trace never holds a raw id."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    client._record_debug_attempt(
        "delivery_attempts",
        {
            "path": "/gw/api/customers/me/subscriptions/1000001/deliveries",
            "subscription_id": "1000001",
        },
    )
    stored = client._debug_trace["delivery_attempts"][0]
    assert stored["path"] == "/gw/api/customers/me/subscriptions/{id}/deliveries"
    # The separate subscription_id KEY is left for key-name redaction to scrub downstream.
    assert stored["subscription_id"] == "1000001"


def test_tokens_and_credentials_still_redacted() -> None:
    """The original token/credential redaction must remain intact."""
    diagnostics = {
        "config_entry": {
            "data": {
                "access_token": "secret-access",
                "refresh_token": "secret-refresh",
                "username": "user@example.com",
                "password": "hunter2",
            }
        }
    }

    data = _redact(diagnostics)["config_entry"]["data"]
    assert data["access_token"] == "**REDACTED**"
    assert data["refresh_token"] == "**REDACTED**"
    assert data["username"] == "**REDACTED**"
    assert data["password"] == "**REDACTED**"


def test_payment_descriptors_redacted() -> None:
    """Subscription payment method/gateway fields never reach a diagnostics export."""
    diagnostics = {
        "subscriptions": [
            {
                "payment_method": "visa **** 4242",
                "payment_gateway": "braintree",
                "paymentMethod": "PayPal user@example.com",
                "paymentGateway": "paypal",
            }
        ]
    }

    redacted = _redact(diagnostics)["subscriptions"][0]
    assert redacted["payment_method"] == "**REDACTED**"
    assert redacted["payment_gateway"] == "**REDACTED**"
    assert redacted["paymentMethod"] == "**REDACTED**"
    assert redacted["paymentGateway"] == "**REDACTED**"


def test_payment_card_details_redacted() -> None:
    """Card brand and expiry from the payment trace never reach a shared export."""
    diagnostics = {
        "debug_trace": {
            "payment_attempts": [
                {
                    "path": "/gw/payments/v1/checktokenstatus",
                    "status": 200,
                    "is_token_expiring": False,
                    "is_token_expired": False,
                    "card_type": "credit_card",
                    "card_brand": "mastercard",
                    "card_expiry": "2031-08",
                }
            ]
        },
        "account": {"payment_card_brand": "mastercard", "payment_card_expiry": "2031-08"},
    }

    redacted = _redact(diagnostics)
    attempt = redacted["debug_trace"]["payment_attempts"][0]
    assert attempt["card_brand"] == "**REDACTED**"
    assert attempt["card_expiry"] == "**REDACTED**"
    assert redacted["account"]["payment_card_brand"] == "**REDACTED**"
    assert redacted["account"]["payment_card_expiry"] == "**REDACTED**"
    # The health flags and generic token type stay: they are what diagnoses a card problem.
    assert attempt["is_token_expiring"] is False
    assert attempt["card_type"] == "credit_card"


def test_order_numbers_redacted() -> None:
    """Real order numbers never reach a shared export; the week each belongs to does."""
    diagnostics = {
        "orders": [{"order_id": "100000001", "week_id": "2026-W40", "status": "DELIVERED"}],
        "account": {"recent_order_id": "100000002"},
    }

    redacted = _redact(diagnostics)
    assert redacted["orders"][0]["order_id"] == "**REDACTED**"
    assert redacted["orders"][0]["week_id"] == "2026-W40"
    assert redacted["account"]["recent_order_id"] == "**REDACTED**"


def test_proof_of_delivery_redacted() -> None:
    """A photo of the customer's door and the signer's name never reach a shared export."""
    diagnostics = {
        "orders": [
            {
                "delivery_photo_urls": ["https://pod.example/door.jpg"],
                "delivery_signed_by": "Pat Smith",
                "tracking_events": [{"time": "2026-09-28T07:56:00+00:00", "detail": "delivered"}],
            }
        ],
        "debug_trace": {
            "tracking_attempts": [{"proof_of_delivery_photo_urls": ["x"], "signed_by": "Pat"}]
        },
    }

    redacted = _redact(diagnostics)
    order = redacted["orders"][0]
    assert order["delivery_photo_urls"] == "**REDACTED**"
    assert order["delivery_signed_by"] == "**REDACTED**"
    # The scan history carries no PII and stays useful for debugging.
    assert order["tracking_events"][0]["detail"] == "delivered"
    attempt = redacted["debug_trace"]["tracking_attempts"][0]
    assert attempt["proof_of_delivery_photo_urls"] == "**REDACTED**"
    assert attempt["signed_by"] == "**REDACTED**"


def _export(monkeypatch, *, client=None, data=None) -> dict:
    """Run the real export for an entry holding ``client`` and ``data``."""
    monkeypatch.setattr(diagnostics_module, "async_get_frontend_diagnostics", lambda _hass: {})
    entry = SimpleNamespace(
        entry_id="entry-1",
        title="HelloFresh (US)",
        data={"username": "user@example.com", "password": "pw", "refresh_token": "r"},
        options={},
        runtime_data=SimpleNamespace(client=client, data=data, meal_plan=None),
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(
            diagnostics_module.async_get_config_entry_diagnostics(None, entry)  # type: ignore[arg-type]
        )
    finally:
        loop.close()


def test_a_menu_the_weeks_already_list_is_not_exported_twice(monkeypatch) -> None:
    """A menu week's catalog is its account week's recipe list; writing both doubled the export.

    A catalog no account week took (the public menu fallback's) is still written in full.
    """
    shared = [HelloFreshRecipe("r1", "Salmon"), HelloFreshRecipe("r2", "Tacos")]
    data = HelloFreshAccountData(
        weeks=[HelloFreshWeek("2026-W48", "2026-W48", recipes=shared)],
        public_menu_weeks=[
            HelloFreshWeek("2026-W48", "2026-W48", recipes=shared, source="account_menu_api"),
            HelloFreshWeek(
                "2026-W49",
                "2026-W49",
                recipes=[HelloFreshRecipe("r3", "Soup")],
                source="public_menu",
            ),
        ],
    ).finalize()

    runtime = _export(monkeypatch, data=data)["runtime"]

    assert [recipe["recipe_id"] for recipe in runtime["weeks"][0]["recipes"]] == ["r1", "r2"]
    listed, fallback = runtime["public_menu_weeks"]
    assert "recipes" not in listed
    assert (listed["recipe_count"], listed["recipes_listed_in"]) == (2, "weeks")
    assert (listed["week_id"], listed["source"]) == ("2026-W48", "account_menu_api")
    assert [recipe["recipe_id"] for recipe in fallback["recipes"]] == ["r3"]
    # The export leaves the live week as it was.
    assert data.public_menu_weeks[0].recipes is shared


def _token_health(monkeypatch, client) -> dict:
    """Run the real export for an entry holding ``client`` and return its token_health."""
    export = _export(monkeypatch, client=client)
    assert export["config_entry"]["data"] == {
        "username": "**REDACTED**",
        "password": "**REDACTED**",
        "refresh_token": "**REDACTED**",
    }
    return export["token_health"]


@pytest.mark.parametrize(
    ("has_refresh_token", "has_credentials"), [(True, True), (True, False), (False, False)]
)
def test_token_health_reads_the_clients_public_properties(
    monkeypatch, has_refresh_token, has_credentials
) -> None:
    """The export asks the client what it can sign in with, through its public surface.

    It used to reach for the client's private attributes, which would have gone on reporting
    False without a word had they been renamed. This client has the public properties only.
    """
    client = SimpleNamespace(
        token_expires_at=None,
        refresh_token_expires_at=None,
        has_refresh_token=has_refresh_token,
        has_credentials=has_credentials,
    )

    health = _token_health(monkeypatch, client)

    assert health["has_refresh_token"] is has_refresh_token
    assert health["has_credentials"] is has_credentials


def test_token_health_of_a_real_client_never_holds_the_secrets(monkeypatch) -> None:
    """Whether a refresh token and credentials exist is exported; what they are is not."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        refresh_token="secret-refresh",
        username="user@example.com",
        password="hunter2",
    )

    health = _token_health(monkeypatch, client)

    assert health["has_refresh_token"] is True
    assert health["has_credentials"] is True
    assert "secret-refresh" not in str(health) and "hunter2" not in str(health)
