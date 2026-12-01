"""An account with several subscriptions is shown one at a time, as HelloFresh's apps show it.

HelloFresh's apps (Android 26.48 and iOS 26.43, read statically; see the API findings, "Several
subscriptions on one account") put the main subscription first, count only the subscriptions a
customer can switch between, and show the one chosen. A seasonal box (Thanksgiving, Christmas)
is a subscription of its own but isn't one of those. Every account detail here is made up.
"""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from unittest import mock

import pytest

from custom_components.hellofresh.models import (
    HelloFreshAccountData,
    HelloFreshOrder,
    HelloFreshWeek,
    main_subscription_first,
    next_box_discount_for,
    next_delivery_billing,
)
from custom_components.hellofresh.parsers import local_today
from custom_components.hellofresh.services import (
    _get_account_summary,
    _get_delivery_options,
    _get_weeks,
)
from test_client_fixes import OTHER_SUB, SUB, Account, FakeHelloFresh, make_client

NEXT = (local_today() + timedelta(days=6)).isoformat()
MAIN, SECOND, SEASONAL, THIRD = "1000001", "1000002", "1000003", "1000004"


def _raw(
    sub_id: str,
    *,
    tags: tuple = (),
    canceled_at: str | None = None,
    next_delivery: str | None = NEXT,
    blocked: bool = False,
    family: str = "classic-box-unified",
    name: str = "Classic",
) -> dict:
    """A subscriptions-list row as HelloFresh's apps read it."""
    raw: dict = {
        "id": int(sub_id),
        "productType": {
            "productName": name,
            "specs": {"meals": 3, "size": 2},
            "family": {"handle": family, "tags": list(tags)},
        },
        "isActive": canceled_at is None,
    }
    if next_delivery:
        raw["nextDelivery"] = next_delivery
    if canceled_at:
        raw["canceledAt"] = canceled_at
    if blocked:
        raw["isBlocked"] = True
    return raw


def _subs(*raws: dict):
    client = make_client(FakeHelloFresh())
    return [client._subscription_from_raw_subscription(raw) for raw in raws]


def _ids(subscriptions) -> list[str]:
    return [sub.subscription_id for sub in subscriptions]


# ---- which subscription is the main one -----------------------------------------------------


def test_a_seasonal_box_listed_first_does_not_become_the_main_subscription() -> None:
    ordered = main_subscription_first(_subs(_raw(SEASONAL, tags=("seasonal",)), _raw(MAIN)))

    assert _ids(ordered) == [MAIN, SEASONAL]


def test_cancelled_plans_go_last_the_most_recently_cancelled_first() -> None:
    ordered = main_subscription_first(
        _subs(
            _raw("1000009", canceled_at="2026-01-10T10:00:00+0000", next_delivery=None),
            _raw(MAIN),
            _raw("1000008", canceled_at="2026-06-02T10:00:00+0000", next_delivery=None),
        )
    )

    assert _ids(ordered) == [MAIN, "1000008", "1000009"]


@pytest.mark.parametrize("order", [(MAIN, SECOND), (SECOND, MAIN)])
def test_hellofreshs_own_order_is_kept_between_two_main_plans(order) -> None:
    assert _ids(main_subscription_first(_subs(*(_raw(sub) for sub in order)))) == list(order)


@pytest.mark.parametrize(
    ("raw", "switchable"),
    [
        (_raw(MAIN), True),
        (_raw(MAIN, tags=("SEASONAL",)), False),
        (_raw(MAIN, canceled_at="2026-06-02T10:00:00+0000"), False),
        (_raw(MAIN, blocked=True), False),
        (_raw(MAIN, next_delivery=None), False),
        (_raw(MAIN, family="vms"), False),
    ],
    ids=["meal-kit", "seasonal", "cancelled", "blocked", "nothing-coming", "vms"],
)
def test_which_subscriptions_can_be_switched_between(raw: dict, switchable: bool) -> None:
    """The apps' multiSubscriptionEligible: not seasonal, accessible, not cancelled, not vms."""
    assert _subs(raw)[0].is_switchable is switchable


@pytest.mark.parametrize(
    ("tags", "names"),
    [
        (["seasonal"], {"SEASONAL"}),
        ([{"type": "Seasonal"}], {"SEASONAL"}),
        (["wine-club", {"name": "trial meal"}], {"WINE_CLUB", "TRIAL_MEAL"}),
        ("seasonal", set()),  # not a list: no tags
    ],
)
def test_family_tags_are_read_however_hellofresh_spells_them(tags, names) -> None:
    raw = _raw(MAIN)
    raw["productType"]["family"]["tags"] = tags

    assert _subs(raw)[0].family_tags == names


def test_a_wine_club_is_not_a_main_plan() -> None:
    ordered = main_subscription_first(_subs(_raw(SECOND, tags=("wine-club",)), _raw(MAIN)))

    assert _ids(ordered) == [MAIN, SECOND]


@pytest.mark.parametrize("status", ["CANCELED", "Cancelled", "canceled"])
def test_a_cancelled_status_in_any_spelling_cancels(status: str) -> None:
    """The subscriptions read has no status, but one a region sends is taken as it is."""
    raw = _raw(MAIN)
    raw["status"] = status

    sub = _subs(raw)[0]

    assert sub.is_canceled is True
    assert sub.is_switchable is False


def test_cancelled_plans_are_ordered_by_when_they_were_cancelled_not_by_their_text() -> None:
    """02:00 UTC on June 2 sorts after 23:00 on June 1 as text, but 23:00 at -0500 is later."""
    ordered = main_subscription_first(
        _subs(
            _raw("1000008", canceled_at="2026-06-02T02:00:00+0000", next_delivery=None),
            _raw("1000009", canceled_at="2026-06-01T23:00:00-0500", next_delivery=None),
            _raw(MAIN),
        )
    )

    assert _ids(ordered) == [MAIN, "1000009", "1000008"]


@pytest.mark.parametrize(
    ("where", "handle", "seasonal"),
    [
        ("family", "seasonal-thanksgiving-turkey-2023", True),
        ("family", "thanksgiving-menu", True),
        ("product_type", "seasonal-christmas-box", True),
        ("family", "mothersday-brunch", True),
        ("family", "grilling-surfturf", True),
        ("family", "brunch-box", True),
        ("family", "classic-box-unified", False),
        ("family", "seasonality-box", False),
    ],
)
def test_a_seasonal_box_is_known_by_its_name_without_a_tag(
    where: str, handle: str, seasonal: bool
) -> None:
    """The apps' SEASONAL tag hasn't been seen in a payload. The handles their texts give their
    seasonal boxes are known as well, on the product family or the product type."""
    raw = _raw(SEASONAL)
    if where == "family":
        raw["productType"]["family"]["handle"] = handle
    else:
        raw["productType"]["handle"] = handle

    sub = _subs(raw)[0]

    assert sub.is_seasonal is seasonal
    assert sub.is_switchable is not seasonal


async def test_the_client_lists_the_main_subscription_first() -> None:
    """Everything that reads the primary subscription (sensors, selects, the plan price)
    follows the main box, not a seasonal box HelloFresh happens to list first."""

    class SeasonalFirst(Account):
        def _subscriptions(self, _params, _body):
            seasonal = {**self.subscription(), "id": int(OTHER_SUB)}
            seasonal["productType"] = {
                **seasonal["productType"],
                "family": {"handle": "thanksgiving-box", "tags": ["seasonal"]},
            }
            return 200, {"items": [seasonal, self.subscription()]}

    server = FakeHelloFresh()
    SeasonalFirst(server)
    client = make_client(server)

    data = await client.async_get_account_data()

    assert data.primary_subscription.subscription_id == SUB
    assert _ids(data.subscriptions) == [SUB, OTHER_SUB]


# ---- the account as one subscription sees it ------------------------------------------------


def _week(week_id: str, sub_id: str | None, days: int) -> HelloFreshWeek:
    return HelloFreshWeek(
        week_id=week_id,
        display_name=week_id,
        subscription_id=sub_id,
        delivery_date=local_today() + timedelta(days=days),
        status="RUNNING",
    )


def _order(week_id: str, sub_id: str, days: int) -> HelloFreshOrder:
    return HelloFreshOrder(
        order_id=f"{sub_id}-{week_id}",
        week_id=week_id,
        status="scheduled",
        subscription_id=sub_id,
        delivery_date=local_today() + timedelta(days=days),
    )


VOUCHER = {"label": "$10 off premium meals", "status": "available", "amount": 10.0}


def _account(
    *raws: dict, days: tuple[int, ...] = (), voucher_for: str | None = None
) -> HelloFreshAccountData:
    """An account with one week 2026-W50 per subscription, as the poll leaves it.

    Each box is delivered ``days`` from today (6, 7, 8... by default) and billed 59.99, 69.99,
    79.99... as its order 30000000001, 30000000002...; ``voucher_for`` has a weekly discount.
    """
    subscriptions = main_subscription_first(_subs(*raws))
    ids = _ids(subscriptions)
    days = days or tuple(6 + index for index in range(len(ids)))
    weeks = [_week("2026-W50", sub, day) for sub, day in zip(ids, days, strict=True)]
    for week in weeks:
        if week.subscription_id == voucher_for:
            week.benefits = [dict(VOUCHER)]
    billed = {
        week.subscription_id: {
            "delivery_date": week.delivery_date,
            "total": round(59.99 + 10 * index, 2),
            "currency": "USD",
            "discount": None,
            "order_id": f"3000000000{index + 1}",
        }
        for index, week in enumerate(weeks)
    }
    total, currency, discount, order_id = next_delivery_billing(billed)
    data = HelloFreshAccountData(
        subscriptions=subscriptions,
        weeks=weeks,
        orders=[
            _order(w.week_id, w.subscription_id, day) for w, day in zip(weeks, days, strict=True)
        ],
        account_data_available=True,
        account_credit=12.5,
        account_credit_currency="USD",
        selected_plan_total_price=69.99,
        selected_plan_total_price_currency="USD",
        selected_plan_price_breakdown={"grand_total": 69.99},
        next_delivery_price_breakdown={"grand_total": 59.99, "week_id": "2026-W50"},
        next_delivery_by_subscription=billed,
        next_delivery_total=total,
        next_delivery_total_currency=currency,
        next_delivery_discount=discount,
        recent_order_id=order_id,
        next_box_discount=next_box_discount_for(weeks, local_today()),
    )
    return data.finalize()


def test_one_subscription_sees_only_its_own_weeks_and_comes_first() -> None:
    data = _account(_raw(MAIN), _raw(SECOND))

    second = data.for_subscription(SECOND)

    assert second.primary_subscription.subscription_id == SECOND
    assert {week.subscription_id for week in second.weeks} == {SECOND}
    assert {order.subscription_id for order in second.orders} == {SECOND}
    assert second.upcoming_orders and second.next_order.subscription_id == SECOND
    # The account's own figures stay. The plan's price is worked out for the main box only.
    assert second.account_credit == 12.5
    assert second.selected_plan_total_price is None
    assert second.selected_plan_price_breakdown is None
    assert second.next_delivery_price_breakdown is None
    # The account itself is left as it was.
    assert len(data.weeks) == 2
    assert data.primary_subscription.subscription_id == MAIN


def test_the_main_subscription_keeps_the_figures_worked_out_for_it() -> None:
    main = _account(_raw(MAIN), _raw(SECOND)).for_subscription(MAIN)

    assert main.selected_plan_total_price == 69.99
    assert main.selected_plan_price_breakdown == {"grand_total": 69.99}
    assert main.next_delivery_price_breakdown == {"grand_total": 59.99, "week_id": "2026-W50"}
    assert main.next_delivery_total == 59.99
    assert {week.subscription_id for week in main.weeks} == {MAIN}


def test_another_box_keeps_the_accounts_currency() -> None:
    """The card prices everything in the plan's currency; without it, it fell back to dollars."""
    second = _account(_raw(MAIN), _raw(SECOND)).for_subscription(SECOND)

    assert second.selected_plan_total_price_currency == "USD"
    assert second.next_delivery_total_currency == "USD"


def test_each_box_has_its_own_next_delivery_and_weekly_discount() -> None:
    """The second box comes first and only it has a voucher: the account's figures are its, the
    main box's view has its own and no voucher, the second box's view has the voucher."""
    data = _account(_raw(MAIN), _raw(SECOND), days=(8, 6), voucher_for=SECOND)
    main = data.for_subscription(MAIN)
    second = data.for_subscription(SECOND)

    assert (data.next_delivery_total, data.recent_order_id) == (69.99, "30000000002")
    assert data.next_box_discount == {**VOUCHER, "week_id": "2026-W50"}
    assert (main.next_delivery_total, main.recent_order_id) == (59.99, "30000000001")
    assert main.next_box_discount is None
    assert (second.next_delivery_total, second.recent_order_id) == (69.99, "30000000002")
    assert second.next_box_discount == {**VOUCHER, "week_id": "2026-W50"}


def test_two_boxes_on_one_day_are_one_delivery_for_the_account_and_their_own_for_each() -> None:
    data = _account(_raw(MAIN), _raw(SECOND), days=(6, 6))

    assert data.next_delivery_total == 129.98
    assert data.for_subscription(MAIN).next_delivery_total == 59.99
    assert data.for_subscription(SECOND).next_delivery_total == 69.99


def test_a_seasonal_box_is_shown_and_counted_with_whichever_box_is_shown() -> None:
    """The card lists a seasonal box's deliveries beside the chosen box's (it isn't a choice of
    its own), so the counts and the next delivery include them too."""
    data = _account(_raw(MAIN), _raw(SECOND), _raw(SEASONAL, tags=("seasonal",)), days=(8, 9, 6))

    main = data.for_subscription(MAIN)

    assert {week.subscription_id for week in main.weeks} == {MAIN, SEASONAL}
    assert len(main.upcoming_orders) == 2
    assert main.next_order.subscription_id == SEASONAL
    assert (main.next_delivery_total, main.recent_order_id) == (79.99, "30000000003")


def test_a_boxs_view_works_on_copies_of_the_accounts_weeks_and_orders() -> None:
    """Working the view out changes its weeks and orders; the entities show the account's."""
    data = _account(_raw(MAIN), _raw(SECOND))

    main = data.for_subscription(MAIN)
    main.weeks[0].status = "DELIVERED"
    main.orders[0].status = "delivered"

    assert data.get_week("2026-W50", MAIN).status == "RUNNING"
    assert {order.status for order in data.orders} == {"scheduled"}


def test_an_unknown_subscription_sees_the_whole_account() -> None:
    data = _account(_raw(MAIN), _raw(SECOND))

    assert data.for_subscription("7777777") is data


# ---- the services a card reads --------------------------------------------------------------


def _coordinator(data: HelloFreshAccountData, client=None) -> SimpleNamespace:
    return SimpleNamespace(
        data=data,
        config_entry=SimpleNamespace(entry_id="entry-1", title="HelloFresh", options={}),
        client=client or SimpleNamespace(base_url="https://www.hellofresh.com", menu_grace_weeks=2),
        last_update_success=True,
        delivery_in_progress=lambda: False,
        get_weeks_response=lambda build: build(),
    )


async def _summary(data: HelloFreshAccountData, **fields) -> dict:
    return await _get_account_summary(_coordinator(data), SimpleNamespace(data=fields))


async def test_an_account_with_one_subscription_to_switch_to_is_shown_whole() -> None:
    """A main box and a Thanksgiving box: no switcher, and the summary counts both boxes."""
    data = _account(_raw(MAIN), _raw(SEASONAL, tags=("seasonal",)))

    summary = await _summary(data, subscription_id=SEASONAL)

    assert summary["subscription_id"] is None
    assert summary["subscriptions"] == []
    assert summary["main_subscription_id"] == MAIN
    assert summary["upcoming_delivery_count"] == 2


async def test_two_main_plans_show_the_main_one_unless_another_is_asked_for() -> None:
    data = _account(_raw(MAIN), _raw(SECOND, name="Veggie"))

    main = await _summary(data)
    second = await _summary(data, subscription_id=SECOND)
    unknown = await _summary(data, subscription_id="7777777")

    assert [main["subscription_id"], second["subscription_id"], unknown["subscription_id"]] == [
        MAIN,
        SECOND,
        MAIN,
    ]
    assert main["upcoming_delivery_count"] == 1
    assert second["selected_plan"] == "Veggie"
    assert second["selected_plan_total_price"] is None
    # The account's own figures are the whole account's.
    assert second["account_credit"] == 12.5
    assert [(c["subscription_id"], c["name"], c["main"]) for c in second["subscriptions"]] == [
        (MAIN, "Classic", True),
        (SECOND, "Veggie", False),
    ]
    assert second["subscriptions"][1] == {
        "subscription_id": SECOND,
        "name": "Veggie",
        "meals": 3,
        "servings": 2,
        "next_delivery": NEXT,
        "main": False,
    }


async def test_every_week_is_read_and_the_account_block_follows_the_subscription() -> None:
    data = _account(_raw(MAIN), _raw(SECOND))
    call = SimpleNamespace(data={"include_recipes": False, "subscription_id": SECOND})

    response = await _get_weeks(_coordinator(data), call)

    assert {week["subscription_id"] for week in response["weeks"]} == {MAIN, SECOND}
    assert response["account"]["subscription_id"] == SECOND
    assert response["account"]["main_subscription_id"] == MAIN
    assert [c["subscription_id"] for c in response["account"]["subscriptions"]] == [MAIN, SECOND]
    assert response["account"]["selected_plan_total_price"] is None
    # What the card prices the box in.
    assert response["account"]["selected_plan_total_price_currency"] == "USD"


async def test_the_summary_gives_the_shown_boxs_own_weekly_discount() -> None:
    data = _account(_raw(MAIN), _raw(SECOND), voucher_for=SECOND)

    main = await _summary(data)
    second = await _summary(data, subscription_id=SECOND)

    assert main["next_box_discount"] is None
    assert second["next_box_discount"] == {**VOUCHER, "week_id": "2026-W50"}


async def test_main_marks_the_accounts_main_subscription_even_when_it_cant_be_switched_to() -> None:
    """A main meal kit with no delivery coming can't be switched to: neither of the two that
    can be is the main one."""
    data = _account(_raw(MAIN, next_delivery=None), _raw(SECOND), _raw(THIRD))

    summary = await _summary(data)

    assert summary["main_subscription_id"] == MAIN
    assert summary["subscription_id"] == SECOND
    assert [(c["subscription_id"], c["main"]) for c in summary["subscriptions"]] == [
        (SECOND, False),
        (THIRD, False),
    ]


async def test_the_delivery_days_are_the_subscriptions_own() -> None:
    client = SimpleNamespace(async_get_delivery_options=mock.AsyncMock(return_value=[]))

    await _get_delivery_options(
        _coordinator(_account(_raw(MAIN)), client),
        SimpleNamespace(data={"subscription_id": SECOND}),
    )

    client.async_get_delivery_options.assert_awaited_once_with(subscription_id=SECOND)


def test_a_cancelled_plan_never_counts_as_coming() -> None:
    """A subscription cancelled with a next delivery still set isn't one to switch to."""
    sub = _subs(_raw(MAIN, canceled_at="2026-06-02T10:00:00+0000"))[0]

    assert sub.is_accessible is True
    assert sub.is_switchable is False
    assert sub.main_rank == 3
    assert date.fromisoformat(NEXT) == sub.next_delivery
