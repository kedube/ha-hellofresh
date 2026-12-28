"""Applying a coupon code (issue #29).

No capture has this request: it follows the script of the website's "Redeem code" page
(December 2026), which checks a code and applies it in one call. HelloFresh is faked behind the client's transport (see test_client_fixes.py), so
the real request path runs. The codes are made up.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest import mock

from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.hellofresh.models import (
    HelloFreshError,
    HelloFreshInvalidRequestError,
    HelloFreshNotImplementedError,
    HelloFreshRateLimitedError,
)
from custom_components.hellofresh.services import SERVICES
from test_client_fixes import CUSTOMER_UUID, PLAN, polled
from test_service_dispatch import ISSUE_DELETE, _coordinator, _hass, _register

CODE = "SAVE20"
APPLY = "/gw/benefit-distribution/v1/distributables"
KEEP = "ATTACHMENT_MODE_ERROR_ON_CONFLICT"
REPLACE = "ATTACHMENT_MODE_REPLACE_ON_CONFLICT"


async def _account(refusal=None):
    """A polled account whose HelloFresh takes any coupon, or refuses each one as given."""
    server, account, client, data = await polled()
    account.coupon = None
    plain = account.subscription

    def attach(_params, body):
        if refusal:
            return refusal
        if account.coupon and body["mode"] == KEEP:
            return 409, {}
        account.coupon = body["distributable"]["reference"]
        return 200, {}

    account.subscription = lambda: {**plain(), "couponCode": account.coupon}
    server.route("POST", APPLY, attach)
    return server, account, client, len(server.requests)


# ---- the client ---------------------------------------------------------------------------------


async def test_a_code_is_applied_in_one_request_and_shown() -> None:
    server, account, client, start = await _account()

    assert await client.async_apply_coupon(f"  {CODE} ") == {"accepted": True, "reason": None}

    (sent,) = server.writes(start)
    assert (sent["method"], sent["path"]) == ("POST", APPLY)
    assert sent["params"] == {"country": "US", "locale": "en-US"}
    assert sent["json"] == {
        "distributable": {
            "reference": CODE,
            "businessDivision": {"brand": "BRAND_HELLOFRESH", "regionCode": "US"},
        },
        "mode": KEEP,
        "customerId": CUSTOMER_UUID,
        "customerPlanId": PLAN,
    }
    # The subscription was read again: the coupon sensor and the card show it at once.
    assert client.last_account_data.subscriptions[0].coupon_code == CODE


async def test_a_code_is_sent_in_capitals_as_the_website_does() -> None:
    server, account, client, _start = await _account()

    await client.async_apply_coupon(CODE.lower())

    assert account.coupon == CODE


@pytest.mark.parametrize("status", [400, 404, 410, 422])
@pytest.mark.parametrize("replace", [False, True])
async def test_a_code_hellofresh_refuses_is_an_answer(status: int, replace: bool) -> None:
    server, account, client, _start = await _account((status, {"error": "invalid"}))

    answer = await client.async_apply_coupon(CODE, replace=replace)

    assert answer == {"accepted": False, "reason": "invalid_code"}


@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (400, {"code": 9, "message": "attachment rule violation"}, "not_allowed"),
        (
            404,
            {
                "code": 5,
                "message": "rpc error: code = NotFound desc = rpc error: code = NotFound desc = "
                "not found: voucher not found\ncan't find voucher code",
            },
            "invalid_code",
        ),
        (400, {"code": 3, "message": "code=9 is malformed"}, "invalid_code"),
        (400, {"code": 91}, "invalid_code"),
        (400, {}, "invalid_code"),
    ],
)
async def test_a_code_over_a_limit_is_told_apart_from_an_unknown_one(
    status: int, body: dict, reason: str
) -> None:
    """The first two are HelloFresh's answers in issue #29's log."""
    server, account, client, _start = await _account((status, body))

    assert await client.async_apply_coupon(CODE) == {"accepted": False, "reason": reason}


async def test_an_active_coupon_is_only_replaced_when_asked() -> None:
    server, account, client, start = await _account()
    account.coupon = "OLD10"

    answer = await client.async_apply_coupon(CODE)
    assert answer == {"accepted": False, "reason": "active_coupon"}
    assert account.coupon == "OLD10"

    assert (await client.async_apply_coupon(CODE, replace=True))["accepted"] is True
    assert account.coupon == CODE
    assert [sent["json"]["mode"] for sent in server.writes(start)] == [KEEP, REPLACE]


async def test_a_conflict_while_replacing_is_an_error() -> None:
    """Asked to replace, "set replace to true" would be no help."""
    server, account, client, _start = await _account((409, {}))

    with pytest.raises(HelloFreshError, match="HTTP 409"):
        await client.async_apply_coupon(CODE, replace=True)


@pytest.mark.parametrize(
    ("status", "error"),
    [(500, HelloFreshError), (403, HelloFreshError), (429, HelloFreshRateLimitedError)],
)
async def test_a_failed_request_says_nothing_about_the_code(status: int, error: type) -> None:
    """An outage or a rate limit is an error, never "this code is invalid"."""
    server, account, client, _start = await _account((status, {}))

    with pytest.raises(error):
        await client.async_apply_coupon(CODE)


async def test_the_log_says_why_a_code_was_refused_but_not_the_code(caplog) -> None:
    """Whoever reads a shared log could use the code, and HelloFresh's answer may repeat it."""
    caplog.set_level(logging.DEBUG)
    server, account, client, _start = await _account(
        (400, {"code": 1012, "message": f"{CODE} was used too often"})
    )
    await client.async_apply_coupon(CODE)

    ours = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components")]
    assert [message for message in ours if "{code} was used too often" in message]
    assert not [message for message in ours if CODE in message]


async def test_nothing_is_sent_without_a_code_or_a_plan() -> None:
    server, account, client, start = await _account()

    with pytest.raises(HelloFreshInvalidRequestError):
        await client.async_apply_coupon("   ")
    client._cached_subscriptions[0].raw.pop("customerPlanId")
    with pytest.raises(HelloFreshNotImplementedError):
        await client.async_apply_coupon(CODE)
    assert server.writes(start) == []


# ---- the service --------------------------------------------------------------------------------


async def _serve(answer: dict, *, return_response: bool, **data):
    client = SimpleNamespace(async_apply_coupon=mock.AsyncMock(return_value=answer))
    coordinator = _coordinator("entry1", client=client)
    hass = _hass({"entry1": coordinator})
    call = SimpleNamespace(
        data={"coupon_code": CODE, "replace": False, **data},
        hass=hass,
        return_response=return_response,
    )
    with mock.patch(ISSUE_DELETE):
        response = await _register(hass)["apply_coupon"](call)
    return response, client.async_apply_coupon, coordinator


async def test_an_accepted_code_answers_and_refreshes() -> None:
    accepted = {"accepted": True, "reason": None}

    response, apply, coordinator = await _serve(
        accepted, return_response=True, replace=True, subscription_id="sub-2"
    )

    assert response == accepted
    apply.assert_awaited_once_with(CODE, replace=True, subscription_id="sub-2")
    assert coordinator.calls == ["entry1"]


@pytest.mark.parametrize("reason", ["invalid_code", "not_allowed", "active_coupon"])
async def test_a_refused_code_is_an_answer_or_an_error_never_silence(reason: str) -> None:
    refused = {"accepted": False, "reason": reason}

    response, _apply, coordinator = await _serve(refused, return_response=True)
    assert response == refused
    assert coordinator.calls == []  # nothing changed, so nothing is read again

    with pytest.raises(ServiceValidationError):
        await _serve(refused, return_response=False)


def test_a_code_of_digits_needs_no_quotes_in_yaml() -> None:
    fields = next(spec for spec in SERVICES if spec.name == "apply_coupon").fields
    code = next(check for marker, check in fields.items() if marker.schema == "coupon_code")
    assert code(12345) == "12345"
