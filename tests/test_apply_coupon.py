"""Applying a coupon code (issue #29).

No capture has these requests: they follow the script of the website's "Redeem code" page
(December 2026), which first checks the code with a dry run and then saves it on the
subscription. HelloFresh is faked behind the client's transport (see test_client_fixes.py), so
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
from test_client_fixes import CUSTOMER_UUID, PLAN, SUB, polled
from test_service_dispatch import ISSUE_DELETE, _coordinator, _hass, _register

CODE = "SAVE20"
CHECK = f"/gw/voucher-service/distributables/{CODE}/benefits"
APPLY = f"/gw/api/subscriptions/{SUB}"


async def _account(check=(200, {})):
    """A polled account whose subscription takes a coupon, and which checks codes as given."""
    server, account, client, data = await polled()
    account.coupon = None
    plain = account.subscription

    def save(_params, body):
        account.coupon = body["subscription"]["couponCode"]
        return 200, plain()

    account.subscription = lambda: {**plain(), "couponCode": account.coupon}
    server.route("POST", CHECK, check)
    server.route("PATCH", APPLY, save)
    return server, account, client, len(server.requests)


# ---- the client ---------------------------------------------------------------------------------


async def test_a_code_is_checked_then_saved_and_shown() -> None:
    server, account, client, start = await _account()

    assert await client.async_apply_coupon(f"  {CODE} ") == {"accepted": True, "reason": None}

    check, save = server.writes(start)
    assert (check["method"], check["path"]) == ("POST", CHECK)
    assert check["params"] == {"country": "US", "locale": "en-US", "dryrun": "true"}
    assert check["json"] == {"customer_id": CUSTOMER_UUID, "plan_id": PLAN}
    assert (save["method"], save["path"]) == ("PATCH", APPLY)
    assert save["params"] == {"country": "US", "locale": "en-US"}
    assert save["json"] == {"subscription": {"couponCode": CODE}}
    # The subscription was read again: the coupon sensor and the card show it at once.
    assert client.last_account_data.subscriptions[0].coupon_code == CODE


@pytest.mark.parametrize("status", [400, 404, 410, 422])
async def test_a_code_hellofresh_refuses_is_never_saved(status: int) -> None:
    server, account, client, start = await _account((status, {"error": "invalid"}))

    answer = await client.async_apply_coupon(CODE, replace=True)

    assert answer == {"accepted": False, "reason": "invalid_code"}
    assert server.paths(start, method="PATCH") == []


async def test_an_active_coupon_is_only_replaced_when_asked() -> None:
    server, account, client, start = await _account((409, {}))
    account.coupon = "OLD10"

    answer = await client.async_apply_coupon(CODE)
    assert answer == {"accepted": False, "reason": "active_coupon"}
    assert server.paths(start, method="PATCH") == [] and account.coupon == "OLD10"

    assert (await client.async_apply_coupon(CODE, replace=True))["accepted"] is True
    assert account.coupon == CODE


@pytest.mark.parametrize(
    ("status", "error"),
    [(500, HelloFreshError), (403, HelloFreshError), (429, HelloFreshRateLimitedError)],
)
async def test_a_failed_check_says_nothing_about_the_code(status: int, error: type) -> None:
    """An outage or a rate limit is an error, never "this code is invalid"."""
    server, account, client, start = await _account((status, {}))

    with pytest.raises(error):
        await client.async_apply_coupon(CODE)
    assert server.paths(start, method="PATCH") == []


async def test_a_refused_save_is_an_error_not_an_accepted_code() -> None:
    server, account, client, _start = await _account()
    server.route("PATCH", APPLY, (400, {}))

    with pytest.raises(HelloFreshError, match="HTTP 400"):
        await client.async_apply_coupon(CODE)


async def test_the_code_stays_out_of_logs_and_errors(caplog) -> None:
    """Whoever reads a shared log could use the code, and the check has it in its address."""
    caplog.set_level(logging.DEBUG)
    server, account, client, _start = await _account((404, {}))
    await client.async_apply_coupon(CODE)
    server.route("POST", CHECK, (500, {}))
    with pytest.raises(HelloFreshError) as failed:
        await client.async_apply_coupon(CODE)

    assert "/distributables/{code}/benefits" in str(failed.value)
    assert CODE not in str(failed.value)
    ours = [r.getMessage() for r in caplog.records if r.name.startswith("custom_components")]
    assert ours and not [message for message in ours if CODE in message]


async def test_a_code_is_one_path_segment() -> None:
    server, account, client, start = await _account()

    await client.async_apply_coupon("A/B?C")

    assert server.writes(start)[0]["path"].startswith(
        "/gw/voucher-service/distributables/A%2FB%3FC/benefits"
    )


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


@pytest.mark.parametrize("reason", ["invalid_code", "active_coupon"])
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
