"""Diagnostics support for HelloFresh."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import (
    CONF_ACCESS_TOKEN,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_USERNAME,
)
from .frontend import async_get_frontend_diagnostics
from .models import HelloFreshAccountData

# async_redact_data scrubs these keys at ANY nesting depth, so listing a key name covers it
# wherever it appears (entry data, serialized models, AND the debug_trace request-param blobs).
TO_REDACT = {
    CONF_ACCESS_TOKEN,
    # Long-lived credential (~60 days): refreshes access tokens, so it must never leak
    # through a shared diagnostics export.
    CONF_REFRESH_TOKEN,
    # Account login credentials now live in entry.data — never expose them.
    CONF_USERNAME,
    CONF_PASSWORD,
    "account_id",
    "subscription_id",
    "delivery_address",
    "tracking_number",
    "tracking_url",
    # HelloFresh order numbers (9 digits once an order is placed; the week id before that).
    # week_id beside them keeps the order-to-week mapping readable.
    "order_id",
    "orderId",
    "recent_order_id",
    # PII / stable account identifiers that leak through debug_trace request params
    # (menu_attempts / history_attempts record the full query params). These are not in the
    # serialized models but ride along in the captured params, so redact them by key name.
    "postcode",  # the user's ZIP/postal code — location PII
    "postalCode",  # camelCase variant seen in some payloads
    "subscription",  # the param-name form of subscription_id
    "customerPlanId",  # stable per-account plan UUID
    "customerId",
    "customer_id",
    "customerUUID",  # stable customer UUID in the balance-transactions params
    # The cart-pricing debug trace (pricing_attempts) records its full json_payload, whose
    # ID keys use yet another spelling — all-caps ID. async_redact_data is case-sensitive,
    # so each spelling must be listed.
    "customerID",
    "subscriptionID",
    "planID",
    # The wallet trace (wallet_attempts) records a refused request body, whose deliveries name
    # the subscription as subscriptionId, and whose top level names the plan as planId.
    "subscriptionId",
    "planId",
    "public_id",  # tracking public id — reconstructs the unauthenticated tracking page
    # A wallet benefit's id (each week's ``benefits``): the same per-account id on every week
    # the benefit covers. Its label, amount and status carry the diagnostic signal.
    "promise_id",
    "promiseId",
    # Proof of delivery: a photo of the customer's door and the name of whoever signed. The
    # photo URLs may also be bearer-style links anyone holding them can open.
    "delivery_photo_urls",
    "proof_of_delivery_photo_urls",
    "delivery_signed_by",
    "signed_by",
    # Active voucher/credit code on the subscription — a single-use code could be burned by
    # anyone who reads a shared export. Redact both the model field and any camelCase param.
    "coupon_code",
    "couponCode",
    # Wallet promise voucher codes (weekly discounts) — same reasoning as the coupon above.
    "voucher_code",
    "voucherCode",
    # The coupon again, as the wallet request names it (wallet_attempts traces a refused body).
    "legacyVoucherCode",
    # Payment descriptors from the subscription payload — whatever HelloFresh puts there
    # (card brand/suffix, PayPal identifier) has no diagnostic value; never export it.
    "payment_method",
    "paymentMethod",
    "payment_gateway",
    "paymentGateway",
    # The card's last four digits (binary_sensor attribute / account summary) are fine on a
    # private dashboard but have no place in a shared export. Same for the brand and expiry,
    # which payment_attempts records as card_brand / card_expiry; the is_token_expiring /
    # is_token_expired flags beside them already carry the diagnostic signal.
    "payment_card_last4",
    "card_last4",
    "payment_card_brand",
    "card_brand",
    "payment_card_expiry",
    "card_expiry",
    # Defensive: street/region fields if a raw address ever rides along in a param or payload.
    "region",
    "address1",
    "address2",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
) -> dict:
    """Return diagnostics for a config entry."""
    coordinator = getattr(config_entry, "runtime_data", None)
    data = coordinator.data if coordinator is not None and coordinator.data else None
    client = getattr(coordinator, "client", None)

    # Non-sensitive token timing — surfaced so a refresh-token rotation/persist problem is
    # diagnosable from a redacted export. These are timestamps/durations, never the tokens.
    token_health: dict[str, object] = {}
    if client is not None:
        token_expires_at = getattr(client, "token_expires_at", None)
        refresh_expires_at = getattr(client, "refresh_token_expires_at", None)
        token_health = {
            "access_token_expires_at": (token_expires_at.isoformat() if token_expires_at else None),
            "refresh_token_expires_at": (
                refresh_expires_at.isoformat() if refresh_expires_at else None
            ),
            "has_refresh_token": bool(getattr(client, "has_refresh_token", False)),
            "has_credentials": bool(getattr(client, "has_credentials", False)),
        }

    diagnostics = {
        "config_entry": {
            "entry_id": config_entry.entry_id,
            "title": config_entry.title,
            "data": dict(config_entry.data),
            "options": dict(config_entry.options),
        },
        "token_health": token_health,
        # The Week tab's plan, summarized: notes are typed by the household, so none of the
        # planned content is included — only how much is planned.
        "meal_plan": _meal_plan_summary(coordinator),
        # Expected card resource URLs (stamped with the release version) vs. what Lovelace
        # actually has registered — a mismatch means the user is loading a stale cached card.
        "frontend": async_get_frontend_diagnostics(hass),
        "runtime": {
            "account_id": getattr(data, "account_id", None),
            "subscription_id": getattr(data, "subscription_id", None),
            "locale": getattr(data, "locale", None),
            "account_data_available": getattr(data, "account_data_available", None),
            # Read directly: every account data object has its capabilities.
            "capabilities": data.capabilities.as_dict() if data else {},
            "debug_trace": getattr(data, "debug_trace", {}) if data else {},
            "subscription_count": len(getattr(data, "subscriptions", [])) if data else 0,
            "order_count": len(getattr(data, "orders", [])) if data else 0,
            "week_count": len(getattr(data, "weeks", [])) if data else 0,
            "public_menu_week_count": len(getattr(data, "public_menu_weeks", [])) if data else 0,
            "subscriptions": getattr(data, "serialized_subscriptions", []),
            "orders": getattr(data, "serialized_orders", []),
            "weeks": getattr(data, "serialized_weeks", []),
            "weeks_needing_selection": getattr(data, "serialized_weeks_needing_selection", []),
            "public_menu_weeks": _menu_weeks(data),
        },
    }

    return async_redact_data(diagnostics, TO_REDACT)


def _menu_weeks(data: HelloFreshAccountData | None) -> list[dict[str, Any]]:
    """The fetched menu weeks, without the recipe catalogs ``weeks`` already lists.

    When the account menu API answers, each menu week's catalog becomes its account week's
    recipe list (the same list), so writing it here as well doubled the export: with eight
    weeks of menus, nearly half the file was this second copy. Such a week gives its recipe
    count instead. A catalog no account week took, such as the public menu fallback's, is
    written in full.
    """
    if data is None:
        return []
    listed = {id(week.recipes) for week in data.weeks if week.recipes}
    rows: list[dict[str, Any]] = []
    for week in data.public_menu_weeks:
        if week.recipes and id(week.recipes) in listed:
            row = replace(week, recipes=[]).as_dict()
            del row["recipes"]
            row["recipe_count"] = len(week.recipes)
            row["recipes_listed_in"] = "weeks"
            rows.append(row)
        else:
            rows.append(week.as_dict())
    return rows


def _meal_plan_summary(coordinator: object) -> dict[str, object]:
    """How many days and meals are planned, and the settings that time them."""
    meal_plan = getattr(coordinator, "meal_plan", None)
    if meal_plan is None:
        return {}
    days = meal_plan.days
    return {
        "planned_days": len(days),
        "planned_meals": sum(len(meals) for meals in days.values() if isinstance(meals, dict)),
        "settings": meal_plan.settings.as_dict(),
    }
