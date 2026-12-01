"""A change to one week reaches the box it names when two subscriptions share the week id.

Week ids are ISO weeks, so an account with two subscriptions has two boxes under one id. Every
service for one week takes an optional ``subscription_id``; without it the week was always the
primary subscription's, so skipping the second subscription's box from the card skipped the
first one's delivery instead.

HelloFresh is faked behind the client's transport (see test_client_fixes.py); every account
detail is made up.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import pytest
import voluptuous as vol

from custom_components.hellofresh.models import HelloFreshInvalidRequestError
from custom_components.hellofresh.services import SERVICES
from test_client_fixes import OTHER_SUB, SUB, Account, FakeHelloFresh, make_client
from test_service_dispatch import ISSUE_DELETE, _call, _coordinator, _hass, _register

WEEK_SERVICES = (
    "select_meals",
    "select_market_items",
    "preview_meal_price",
    "change_week_servings",
    "skip_week",
    "unskip_week",
    "reschedule_week",
)


class TwoSubscriptionAccount(Account):
    """The fake account with a second subscription whose box is in the same week."""

    def __init__(self, server: FakeHelloFresh) -> None:
        super().__init__(server)
        server.route(
            "PATCH",
            f"/gw/api/subscriptions/{OTHER_SUB}/delivery_dates/{self.week_id}",
            self._status,
        )

    def _subscriptions(self, _params, _body):
        return 200, {"items": [self.subscription(), {**self.subscription(), "id": int(OTHER_SUB)}]}

    def _weeks(self, params, _body):
        week = self.week()
        if str(params.get("subscription")) == OTHER_SUB:
            week["subscriptionId"] = int(OTHER_SUB)
        return 200, {"items": [week]}


async def _polled():
    server = FakeHelloFresh()
    account = TwoSubscriptionAccount(server)
    client = make_client(server)
    data = await client.async_get_account_data()
    shared = {week.subscription_id for week in data.weeks if week.week_id == account.week_id}
    assert shared == {SUB, OTHER_SUB}
    return server, account, client


def _patched(server, start: int) -> list[str]:
    return [write["path"] for write in server.writes(start) if write["method"] == "PATCH"]


async def test_a_skip_for_the_second_subscription_skips_its_box() -> None:
    server, account, client = await _polled()
    start = len(server.requests)

    await client.async_skip_week(account.week_id, subscription_id=OTHER_SUB)

    assert _patched(server, start) == [
        f"/gw/api/subscriptions/{OTHER_SUB}/delivery_dates/{account.week_id}"
    ]


async def test_without_a_subscription_the_primary_box_is_the_one_changed() -> None:
    server, account, client = await _polled()
    start = len(server.requests)

    await client.async_skip_week(account.week_id)

    assert _patched(server, start) == [
        f"/gw/api/subscriptions/{SUB}/delivery_dates/{account.week_id}"
    ]


async def test_a_meal_change_for_the_second_subscription_writes_its_cart() -> None:
    server, account, client = await _polled()
    start = len(server.requests)

    await client.async_select_meals(
        account.week_id, ["recipe-11", "recipe-18", "recipe-20"], subscription_id=OTHER_SUB
    )

    carts = [write for write in server.writes(start) if write["method"] == "PUT"]
    assert [cart["params"]["subscription"] for cart in carts] == [OTHER_SUB]


async def test_a_subscription_without_that_week_is_the_callers_input() -> None:
    server, account, client = await _polled()
    start = len(server.requests)

    with pytest.raises(HelloFreshInvalidRequestError, match="week not found"):
        await client.async_skip_week(account.week_id, subscription_id="7777777")
    assert server.writes(start) == []


@pytest.mark.parametrize("name", WEEK_SERVICES)
def test_every_week_service_takes_a_subscription(name: str) -> None:
    spec = next(spec for spec in SERVICES if spec.name == name)
    schema = vol.Schema(spec.fields)
    required = {
        "select_meals": {"recipe_ids": ["recipe-11"]},
        "select_market_items": {"quantities": {"m1": 1}},
        "preview_meal_price": {"recipe_ids": ["recipe-11"]},
        "change_week_servings": {"servings": 4},
        "reschedule_week": {"delivery_option": "US-1-0800-2000"},
    }.get(name, {})

    data = schema({"week_id": "2026-W47", "subscription_id": OTHER_SUB, **required})

    assert data["subscription_id"] == OTHER_SUB


@pytest.mark.parametrize(
    ("service", "method", "data", "args"),
    [
        ("skip_week", "async_skip_week", {}, ()),
        ("unskip_week", "async_unskip_week", {}, ()),
        ("reschedule_week", "async_change_one_off_delivery", {"delivery_option": "d"}, ("d",)),
        ("select_market_items", "async_select_market_items", {"quantities": {"m1": 1}}, None),
    ],
)
def test_the_services_pass_whose_week_it_is_to_the_client(service, method, data, args) -> None:
    client = SimpleNamespace(**{method: mock.AsyncMock(return_value=False)})
    hass = _hass({"entry1": _coordinator("entry1", client=client)})
    handlers = _register(hass)

    with mock.patch(ISSUE_DELETE):
        _call(
            handlers[service], {"week_id": "2026-W47", "subscription_id": OTHER_SUB, **data}, hass
        )

    called = getattr(client, method)
    assert called.await_args.kwargs == {"subscription_id": OTHER_SUB}
    if args is not None:
        assert called.await_args.args == ("2026-W47", *args)
