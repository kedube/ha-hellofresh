"""A service call that can't work as asked is refused as the caller's input, before any write.

``async_client_error`` turns a HelloFreshInvalidRequestError into a ServiceValidationError: Home
Assistant shows it as a mistake in the call rather than logging it as a failure. An unknown week,
too few meals, an unknown recipe or Market item, or a quantity over an item's limit were plain
HelloFreshErrors, which surfaced as general errors although nothing had been sent. A meal on the
menu that HelloFresh gives without its course index is HelloFresh's doing, not the caller's, and
stays a general error.

HelloFresh is faked behind the client's transport (see test_client_fixes.py); every account
detail is made up.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

from homeassistant.exceptions import ServiceValidationError
import pytest

from custom_components.hellofresh.coordinator import async_client_error
from custom_components.hellofresh.models import HelloFreshError, HelloFreshInvalidRequestError
from test_client_fixes import APP, Account, FakeHelloFresh, make_client, polled

MEALS = ["recipe-11", "recipe-18", "recipe-20"]


async def _refused(call) -> HelloFreshInvalidRequestError:
    server, account, client, _data = await polled()
    start = len(server.requests)
    with pytest.raises(HelloFreshInvalidRequestError) as raised:
        await call(client, account)
    assert server.writes(start) == []
    return raised.value


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(lambda c, a: c.async_select_meals("2026-W01", MEALS), id="unknown-week"),
        pytest.param(lambda c, a: c.async_select_meals(a.week_id, []), id="no-recipes"),
        pytest.param(lambda c, a: c.async_select_meals(a.week_id, ["recipe-11"]), id="one-meal"),
        pytest.param(
            lambda c, a: c.async_select_meals(a.week_id, MEALS, {"recipe-11": 0}),
            id="zero-quantity",
        ),
        pytest.param(
            lambda c, a: c.async_select_meals(a.week_id, [*MEALS, "recipe-404"]),
            id="unknown-recipe",
        ),
        pytest.param(
            lambda c, a: c.async_select_market_items(a.week_id, {"no-such-item": 1}),
            id="unknown-market-item",
        ),
        pytest.param(
            lambda c, a: c.async_select_market_items(a.week_id, {str(APP): 99}),
            id="over-the-limit",
        ),
        pytest.param(
            lambda c, a: c.async_preview_meal_price(a.week_id, ["recipe-404"]),
            id="preview-unknown-recipe",
        ),
        pytest.param(lambda c, a: c.async_skip_week("2026-W01"), id="skip-unknown-week"),
        pytest.param(
            lambda c, a: c.async_change_one_off_delivery(a.week_id, " "), id="no-delivery-option"
        ),
        pytest.param(lambda c, a: c.async_get_menu_courses("week 5"), id="bad-menu-week"),
    ],
)
async def test_a_call_that_cannot_work_is_the_callers_input(call) -> None:
    error = await _refused(call)

    hass = SimpleNamespace()
    entry = SimpleNamespace(entry_id="entry1", title="HelloFresh")
    with mock.patch(
        "custom_components.hellofresh.coordinator.async_create_write_actions_issue"
    ) as repair:
        assert isinstance(async_client_error(hass, entry, error), ServiceValidationError)
    repair.assert_not_called()


class UnindexedMenuAccount(Account):
    """A menu that gives Meal 32, not in the box yet, without its course index."""

    def _menu(self, params, body):
        status, menu = super()._menu(params, body)
        if status == 200:
            for meal in menu["meals"]:
                if meal["index"] == 32:
                    del meal["index"]
        return status, menu


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(
            lambda c, a: c.async_select_meals(a.week_id, [*MEALS, "recipe-32"]), id="save"
        ),
        pytest.param(lambda c, a: c.async_preview_meal_price(a.week_id, ["recipe-32"]), id="price"),
    ],
)
async def test_a_meal_helloFresh_gives_without_its_course_index_is_not_the_callers_mistake(
    call,
) -> None:
    """The call names a meal on the week's menu; that HelloFresh left out the index the cart
    keys it by is HelloFresh's doing, as for a chosen meal a Market save would drop."""
    server = FakeHelloFresh()
    account = UnindexedMenuAccount(server)
    client = make_client(server)
    await client.async_get_account_data()
    start = len(server.requests)

    with pytest.raises(HelloFreshError, match="without the course index") as raised:
        await call(client, account)

    assert not isinstance(raised.value, HelloFreshInvalidRequestError)
    assert server.writes(start) == []


async def test_an_unknown_meal_is_named_before_one_without_its_course_index() -> None:
    server = FakeHelloFresh()
    account = UnindexedMenuAccount(server)
    client = make_client(server)
    await client.async_get_account_data()

    with pytest.raises(HelloFreshInvalidRequestError, match="Unknown recipes .*: recipe-404$"):
        await client.async_select_meals(account.week_id, [*MEALS, "recipe-32", "recipe-404"])
