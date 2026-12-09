"""Unit tests for the HelloFresh API normalization layer."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta, timezone
import json
import logging
import time
from typing import cast

import pytest

from custom_components.hellofresh.api import (
    HelloFreshAccountData,
    HelloFreshAuthError,
    HelloFreshBotBlockedError,
    HelloFreshCapabilities,
    HelloFreshClient,
    HelloFreshError,
    HelloFreshFoodProfile,
    HelloFreshFoodProfileOptions,
    HelloFreshMarketItem,
    HelloFreshNotImplementedError,
    HelloFreshOrder,
    HelloFreshRecipe,
    HelloFreshSubscription,
    HelloFreshWeek,
)
from custom_components.hellofresh.parsers import local_today
from custom_components.hellofresh.sensor_helpers import (
    sensor_extra_state_attributes,
    sensor_native_value,
)


def _menu_weeks(result: dict[str, list[HelloFreshWeek] | list[str]]) -> list[HelloFreshWeek]:
    """Extract the typed week list from an account menu data result."""
    return cast("list[HelloFreshWeek]", result["weeks"])


# Home Assistant recorder drops state attributes larger than this many bytes.
_RECORDER_ATTR_CAP_BYTES = 16384


def test_week_needs_selection_respects_skip_and_counts() -> None:
    """A week needs selection when it is still editable AND HelloFresh auto-picked it OR it's
    below the minimum box.

    It must NOT fire merely because meals_selected < meals_required: a deliberate resize to fewer
    meals than the base plan (e.g. 2 on a 3-meal plan) is a complete, valid choice. And once the
    week is locked (deadline passed / meal swaps disallowed) nothing is actionable, so it must
    not fire either — mirroring the meal-planner card's editable-only banner.
    """
    editable = {"mealSwap": True}
    future_deadline = datetime.now(UTC) + timedelta(days=2)
    # Deliberate resize (2 selected, not preselected) — a complete choice, not "needs selection".
    assert (
        HelloFreshWeek(
            week_id="week-resized",
            display_name="Resized",
            meals_required=3,
            meals_selected=2,
            selection_deadline=future_deadline,
            allowed_actions=editable,
        ).needs_selection
        is False
    )
    # HelloFresh auto-picked the meals — worth reviewing, so it DOES need selection.
    assert (
        HelloFreshWeek(
            week_id="week-preselected",
            display_name="Preselected",
            meals_required=3,
            meals_selected=3,
            meals_preselected=True,
            selection_deadline=future_deadline,
            allowed_actions=editable,
        ).needs_selection
        is True
    )
    # Below the smallest valid box (0 meals) — genuinely incomplete.
    assert (
        HelloFreshWeek(
            week_id="week-empty",
            display_name="Empty",
            meals_required=3,
            meals_selected=0,
            selection_deadline=future_deadline,
            allowed_actions=editable,
        ).needs_selection
        is True
    )
    # A skipped week never needs selection, even if auto-picked / incomplete.
    assert (
        HelloFreshWeek(
            week_id="week-skipped",
            display_name="Skipped",
            meals_required=4,
            meals_selected=0,
            meals_preselected=True,
            is_skipped=True,
            selection_deadline=future_deadline,
            allowed_actions=editable,
        ).needs_selection
        is False
    )
    # A PAST week never needs selection (the box already shipped), even if preselected/empty.
    # Regression: this kept binary_sensor.needs_meal_selection on while "Weeks preselected by
    # HelloFresh" (which excludes past weeks) showed 0.
    assert (
        HelloFreshWeek(
            week_id="week-past",
            display_name="Past",
            delivery_date=local_today() - timedelta(days=30),
            meals_required=3,
            meals_selected=0,
            meals_preselected=True,
            allowed_actions=editable,
        ).needs_selection
        is False
    )
    # A LOCKED week (deadline passed) never needs selection: the box ships with whatever is on
    # it, so prompting is pointless. Matches the card's banner, which only counts editable weeks.
    assert (
        HelloFreshWeek(
            week_id="week-locked",
            display_name="Locked",
            delivery_date=local_today() + timedelta(days=3),
            selection_deadline=datetime.now(UTC) - timedelta(hours=1),
            meals_required=3,
            meals_selected=3,
            meals_preselected=True,
            allowed_actions=editable,
        ).needs_selection
        is False
    )
    # Same when the API disallows meal swaps (or omits allowedActions entirely) — the card
    # treats those weeks as read-only, so the sensor must too.
    assert (
        HelloFreshWeek(
            week_id="week-no-swap",
            display_name="No swap",
            delivery_date=local_today() + timedelta(days=3),
            selection_deadline=future_deadline,
            meals_required=3,
            meals_selected=3,
            meals_preselected=True,
            allowed_actions={"mealSwap": False},
        ).needs_selection
        is False
    )
    # A PAUSED week's box never ships; its auto-fill picks are phantom selections.
    assert (
        HelloFreshWeek(
            week_id="week-paused",
            display_name="Paused",
            status="PAUSED",
            delivery_date=local_today() + timedelta(days=3),
            selection_deadline=future_deadline,
            meals_required=3,
            meals_selected=3,
            meals_preselected=True,
            allowed_actions=editable,
        ).needs_selection
        is False
    )


def _account_data_with_large_menu() -> HelloFreshAccountData:
    """Build account data whose week carries a full menu (well over the recorder cap)."""
    recipes = [
        HelloFreshRecipe(
            recipe_id=f"r{i}",
            name=f"Recipe number {i} with a fairly descriptive dish title",
            description="A long-ish description repeated to bulk up the recipe payload. " * 4,
            ingredients=[f"Ingredient {j} for recipe {i}" for j in range(15)],
            tags=["Vegetarian", "Quick", "Family Friendly", "Calorie Smart"],
            image_url=f"https://img.hellofresh.com/recipes/{i}/hero-image-large.jpg",
        )
        for i in range(40)
    ]
    week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 17 - Jun 23",
        subscription_id="sub-1",
        delivery_date=date(2026, 6, 19),
        selection_deadline=datetime(2026, 6, 16, 18, 0),
        meals_required=3,
        meals_selected=1,
        slot_label="Fridays: 8AM - 8PM",
        recipes=recipes,
    )
    order = HelloFreshOrder(
        order_id="ord-1",
        week_id=week.week_id,
        status="scheduled",
        subscription_id="sub-1",
        delivery_date=week.delivery_date,
    )
    return HelloFreshAccountData(
        weeks=[week],
        orders=[order],
        subscriptions=[
            HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1", meals_required=3)
        ],
        capabilities=HelloFreshCapabilities(supports_meal_selection=True),
    ).finalize()


def test_sensor_attributes_stay_under_recorder_cap_with_large_menu() -> None:
    """No sensor attribute payload may exceed the recorder's 16 KB cap.

    Regression: a week's full recipe catalog (from the authenticated menu API) embedded in
    single-week sensor attributes blew the cap and the recorder dropped the attributes.
    """
    import json

    data = _account_data_with_large_menu()

    # Sanity: the full week serialization really is over the cap, so the test is meaningful.
    assert len(json.dumps(data.weeks[0].as_dict()).encode()) > _RECORDER_ATTR_CAP_BYTES

    affected_keys = [
        "next_order_status",
        "next_box_total_price",
        "next_delivery_subscription",
        "next_delivery_slot",
        "next_delivery_date",
        "next_delivery_week",
        "next_selection_deadline",
        "selected_meal_count",
        "required_meal_count",
        "weeks_needing_selection",
        "last_delivery_date",
    ]
    for key in affected_keys:
        attributes = sensor_extra_state_attributes(key, data)
        if attributes is None:
            continue
        size = len(json.dumps(attributes, default=str).encode())
        assert size <= _RECORDER_ATTR_CAP_BYTES, f"{key} attributes are {size} bytes (over cap)"


def test_api_base_url_attributes_carry_no_subscription_pii() -> None:
    """The diagnostic sensor's attributes go to the recorder UNREDACTED, so the full
    serialized subscriptions (delivery_address, payment_method, coupon_code) must never
    ride along — only a count. The redacted diagnostics export carries the full blob."""
    data = _account_data_with_large_menu()
    attributes = sensor_extra_state_attributes("api_base_url", data)
    assert attributes is not None
    # Exactly the summary shape — no serialized subscription blobs (or anything else) may
    # creep back in. (String-scanning is too blunt: capability FLAG NAMES legitimately
    # mention e.g. delivery_address.)
    assert sorted(attributes) == ["capabilities", "subscription_count"]
    assert attributes["subscription_count"] == 1


def test_week_summary_dict_omits_recipes_but_full_dict_keeps_them() -> None:
    """as_summary_dict drops recipes/action lists; as_dict (diagnostics) keeps them."""
    data = _account_data_with_large_menu()
    week = data.weeks[0]

    summary = week.as_summary_dict()
    # The heavy lists are dropped to stay under the recorder cap.
    assert "recipes" not in summary
    assert "allowed_actions" not in summary
    # The small, bounded one-off delivery-date options ARE kept (useful, recorder-safe).
    assert "available_one_off_options" in summary
    # Scalar metadata the dashboard/automations actually read is preserved.
    assert summary["week_id"] == "2026-W25"
    assert summary["meals_required"] == 3
    assert summary["slot_label"] == "Fridays: 8AM - 8PM"

    full = week.as_dict()
    assert len(full["recipes"]) == 40
    # Full serialization (diagnostics + serialized_weeks) still carries the catalog.
    assert data.serialized_weeks[0]["recipes"]


def test_account_data_finalize_builds_serialized_views() -> None:
    """Serialized attribute payloads should be derived in one place."""
    today = local_today()
    current_week_id = f"{today.isocalendar().year}-W{today.isocalendar().week:02d}"
    last_week = today - timedelta(days=7)
    last_week_id = f"{last_week.isocalendar().year}-W{last_week.isocalendar().week:02d}"
    week = HelloFreshWeek(
        week_id=current_week_id,
        display_name="Jun 10 - Jun 16",
        subscription_id="sub-1",
        delivery_date=today,
        # Deadline still ahead and swaps allowed: needs_selection now requires editability.
        selection_deadline=datetime.now(UTC) + timedelta(days=1),
        allowed_actions={"mealSwap": True},
        meals_required=3,
        meals_selected=1,
        recipes=[
            HelloFreshRecipe(
                recipe_id="r1",
                name="Pasta",
                ingredients=["Pasta", "Mushrooms"],
                tags=["Vegetarian"],
            )
        ],
    )
    order = HelloFreshOrder(
        order_id="ord-1",
        week_id=week.week_id,
        status="scheduled",
        subscription_id="sub-1",
        delivery_date=week.delivery_date,
        tracking_number="TRACK123",
    )
    public_menu = HelloFreshWeek(
        week_id="public-current",
        display_name="Current Menu",
        recipes=[HelloFreshRecipe(recipe_id="m1", name="Tacos")],
        source="public_menu",
    )

    data = HelloFreshAccountData(
        weeks=[week],
        orders=[order],
        past_delivery_weeks=[
            HelloFreshWeek(
                week_id=last_week_id,
                display_name="Jun 03 - Jun 09",
                subscription_id="sub-1",
                delivery_date=last_week,
                delivered_at=datetime(
                    last_week.year, last_week.month, last_week.day, 14, 37, tzinfo=UTC
                ),
                status="delivered",
                source="past_deliveries",
            )
        ],
        public_menu_weeks=[public_menu],
        subscriptions=[
            HelloFreshSubscription(
                subscription_id="sub-1",
                account_id="acct-1",
                display_name="Classic Plan",
                meals_required=3,
            )
        ],
        capabilities=HelloFreshCapabilities(
            supports_meal_selection=True,
        ),
    ).finalize()

    assert data.serialized_orders[0]["order_id"] == "ord-1"
    assert data.serialized_orders[0]["tracking_number"] == "TRACK123"
    assert data.serialized_weeks_needing_selection[0]["week_id"] == current_week_id
    assert data.serialized_weeks_needing_selection[0]["subscription_id"] == "sub-1"
    assert data.serialized_subscriptions[0]["display_name"] == "Classic Plan"
    assert data.next_selection_week is not None
    assert data.serialized_weeks_needing_selection[0]["week_id"] == current_week_id
    assert data.next_selection_week.week_id == current_week_id
    assert data.delivery_count_this_week == 1
    assert len(data.past_delivery_weeks) == 1
    assert data.last_delivery_week is not None
    assert data.last_delivery_week.week_id == last_week_id


def test_last_delivery_week_is_the_newest_box_with_a_carrier_arrival() -> None:
    """ "Last delivery day" resolves from the newest box the carrier has ACTUALLY delivered
    (``delivered_at``), from the main deliveries list when history is empty — and a box still
    in transit (past its scheduled day, but no carrier arrival yet) must not displace it.
    """
    today = local_today()
    data = HelloFreshAccountData(
        weeks=[
            # Scheduled two days ago but still on the truck: no carrier arrival, so it is
            # NOT the last delivery even though it is the newest past-dated week.
            HelloFreshWeek(
                week_id="in-transit",
                display_name="In transit",
                delivery_date=today - timedelta(days=2),
                status="SHIPPED",
            ),
            # A skipped week never ships; guard against a stray timestamp anyway.
            HelloFreshWeek(
                week_id="skipped-recent",
                display_name="Skipped",
                delivery_date=today - timedelta(days=3),
                delivered_at=datetime.now(UTC) - timedelta(days=3),
                is_skipped=True,
            ),
            HelloFreshWeek(
                week_id="delivered-newest",
                display_name="Delivered Newest",
                delivery_date=today - timedelta(days=9),
                delivered_at=datetime.now(UTC) - timedelta(days=9),
                status="DELIVERED",
            ),
            HelloFreshWeek(
                week_id="delivered-older",
                display_name="Delivered Older",
                delivery_date=today - timedelta(days=16),
                delivered_at=datetime.now(UTC) - timedelta(days=16),
                status="DELIVERED",
            ),
            HelloFreshWeek(
                week_id="future",
                display_name="Future",
                delivery_date=today + timedelta(days=5),
            ),
        ],
        orders=[],
        past_delivery_weeks=[],  # history endpoint returned nothing
        subscriptions=[
            HelloFreshSubscription(
                subscription_id="sub-1",
                account_id="acct-1",
                display_name="Classic Plan",
            )
        ],
        capabilities=HelloFreshCapabilities(),
    ).finalize()

    assert data.last_delivery_week is not None
    assert data.last_delivery_week.week_id == "delivered-newest"


def test_last_delivery_week_is_none_without_a_carrier_arrival() -> None:
    """Scheduled dates alone never produce a last delivery: with no carrier arrival on any
    week the sensor is Unknown rather than the scheduled day or the ISO week's Monday.

    The past-deliveries endpoint carries no dates at all (its weeks get stamped with the ISO
    week's Monday) and no carrier timestamps, so history-only data cannot resolve it.
    """
    today = local_today()
    data = HelloFreshAccountData(
        weeks=[
            HelloFreshWeek(
                week_id="scheduled-past",
                display_name="Scheduled, no tracking",
                delivery_date=today - timedelta(days=5),
                status="DELIVERED",
            ),
        ],
        orders=[],
        past_delivery_weeks=[
            HelloFreshWeek(
                week_id="history",
                display_name="History",
                delivery_date=today - timedelta(days=7),
                source="past_deliveries",
            ),
            HelloFreshWeek(
                week_id="upcoming",
                display_name="Upcoming",
                delivery_date=today + timedelta(days=2),
                source="past_deliveries",
            ),
        ],
        subscriptions=[
            HelloFreshSubscription(
                subscription_id="sub-1",
                account_id="acct-1",
                display_name="Classic Plan",
            )
        ],
        capabilities=HelloFreshCapabilities(),
    ).finalize()

    assert data.last_delivery_week is None
    assert sensor_native_value("last_delivery_date", data, "https://x") is None


def test_last_delivery_date_is_the_actual_arrival_not_the_iso_week_monday() -> None:
    """Regression for issue #6: a box scheduled for Wednesday Sep 2 reported Aug 31.

    ``/gw/my-deliveries/past-deliveries`` identifies a week only by its ISO id, so the history
    week is stamped with that week's MONDAY. The sensor must instead report the day the
    carrier actually delivered the box, taken from the matching account week.
    """
    history_week = HelloFreshWeek(
        week_id="2026-W36",
        display_name="2026-W36",
        subscription_id="sub-1",
        delivery_date=date(2026, 8, 31),  # Monday of ISO week 36 — a placeholder
        status="delivered",
        source="past_deliveries",
    )
    account_week = HelloFreshWeek(
        week_id="2026-W36",
        display_name="Aug 31 - Sep 6",
        subscription_id="sub-1",
        delivery_date=date(2026, 9, 2),  # scheduled for Wednesday
        delivered_at=datetime(2026, 9, 2, 18, 20, 50, tzinfo=UTC),  # arrived Wednesday
        status="DELIVERED",
    )
    data = HelloFreshAccountData(
        weeks=[account_week],
        orders=[],
        past_delivery_weeks=[history_week],
        subscriptions=[HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1")],
        capabilities=HelloFreshCapabilities(),
    ).finalize()

    assert data.last_delivery_week is not None
    assert data.last_delivery_week.week_id == "2026-W36"
    assert sensor_native_value("last_delivery_date", data, "https://x") == date(2026, 9, 2)
    # The history week wins (it carries the recipes), but its Monday placeholder is replaced
    # by the real scheduled day, so the sensor's attributes don't contradict its state.
    assert data.last_delivery_week is history_week
    attributes = sensor_extra_state_attributes("last_delivery_date", data)
    assert attributes["last_delivery_week"]["delivery_date"] == "2026-09-02"
    assert attributes["last_delivery_week"]["delivered_at"] == "2026-09-02T18:20:50+00:00"


def test_last_delivery_date_keeps_previous_box_while_the_next_is_on_the_way() -> None:
    """With a new box shipped but not yet delivered, the sensor keeps reporting the previous
    week's arrival, then moves to the new box once the carrier marks it delivered."""
    delivered = HelloFreshWeek(
        week_id="2026-W36",
        display_name="2026-W36",
        subscription_id="sub-1",
        delivery_date=date(2026, 9, 2),
        delivered_at=datetime(2026, 9, 2, 18, 20, tzinfo=UTC),
        status="DELIVERED",
    )
    on_the_way = HelloFreshWeek(
        week_id="2026-W37",
        display_name="2026-W37",
        subscription_id="sub-1",
        delivery_date=date(2026, 9, 9),
        status="SHIPPED",
    )
    data = HelloFreshAccountData(
        weeks=[delivered, on_the_way],
        subscriptions=[HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1")],
        capabilities=HelloFreshCapabilities(),
    ).finalize()
    assert sensor_native_value("last_delivery_date", data, "https://x") == date(2026, 9, 2)

    # The carrier hands the new box over a day late — the sensor follows the real arrival.
    on_the_way.status = "DELIVERED"
    on_the_way.delivered_at = datetime(2026, 9, 10, 15, 5, tzinfo=UTC)
    data = HelloFreshAccountData(
        weeks=[delivered, on_the_way],
        subscriptions=[HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1")],
        capabilities=HelloFreshCapabilities(),
    ).finalize()
    assert sensor_native_value("last_delivery_date", data, "https://x") == date(2026, 9, 10)


def test_next_order_skips_past_deliveries_and_picks_earliest_future() -> None:
    """next_order/upcoming_orders must resolve to future deliveries, not the oldest one.

    Regression: the deliveries endpoint returns a wide window (≈12 weeks back to 1 week
    ahead), so the order list contains many past orders. next_order must filter to
    delivery_date >= today and pick the earliest *future* order, not orders[0] (which is
    the oldest historical delivery).
    """
    today = local_today()
    orders = [
        HelloFreshOrder(
            order_id="past-old",
            week_id="w-old",
            status="delivered",
            subscription_id="sub-1",
            delivery_date=today - timedelta(weeks=10),
        ),
        HelloFreshOrder(
            order_id="past-recent",
            week_id="w-recent",
            status="delivered",
            subscription_id="sub-1",
            delivery_date=today - timedelta(days=3),
        ),
        HelloFreshOrder(
            order_id="future-next",
            week_id="w-next",
            status="scheduled",
            subscription_id="sub-1",
            delivery_date=today + timedelta(days=4),
        ),
        HelloFreshOrder(
            order_id="future-later",
            week_id="w-later",
            status="scheduled",
            subscription_id="sub-1",
            delivery_date=today + timedelta(days=11),
        ),
    ]
    data = HelloFreshAccountData(orders=orders).finalize()

    assert data.next_order is not None
    assert data.next_order.order_id == "future-next"
    assert data.next_order.delivery_date == today + timedelta(days=4)
    # upcoming_orders is future-only and sorted ascending.
    assert [o.order_id for o in data.upcoming_orders] == ["future-next", "future-later"]


def test_upcoming_orders_exclude_skipped_weeks() -> None:
    """A skipped upcoming week ships no box, so it drops out of upcoming_orders/next_order."""
    today = local_today()
    weeks = [
        HelloFreshWeek(
            week_id="w-next",
            display_name="Next",
            subscription_id="sub-1",
            delivery_date=today + timedelta(days=4),
            is_skipped=True,  # skipped: no delivery this week
        ),
        HelloFreshWeek(
            week_id="w-later",
            display_name="Later",
            subscription_id="sub-1",
            delivery_date=today + timedelta(days=11),
        ),
    ]
    orders = [
        HelloFreshOrder(
            order_id="skipped-next",
            week_id="w-next",
            status="skipped",
            subscription_id="sub-1",
            delivery_date=today + timedelta(days=4),
        ),
        HelloFreshOrder(
            order_id="future-later",
            week_id="w-later",
            status="scheduled",
            subscription_id="sub-1",
            delivery_date=today + timedelta(days=11),
        ),
    ]
    data = HelloFreshAccountData(weeks=weeks, orders=orders).finalize()

    # The skipped week is excluded; next real delivery is the later week.
    assert [o.order_id for o in data.upcoming_orders] == ["future-later"]
    assert data.next_order is not None
    assert data.next_order.order_id == "future-later"


def test_next_order_includes_todays_delivery() -> None:
    """A delivery scheduled for today still counts as upcoming."""
    today = local_today()
    data = HelloFreshAccountData(
        orders=[
            HelloFreshOrder(
                order_id="yesterday",
                week_id="w-y",
                status="delivered",
                subscription_id="sub-1",
                delivery_date=today - timedelta(days=1),
            ),
            HelloFreshOrder(
                order_id="today",
                week_id="w-t",
                status="scheduled",
                subscription_id="sub-1",
                delivery_date=today,
            ),
        ]
    ).finalize()

    assert data.next_order is not None
    assert data.next_order.order_id == "today"


def test_normalize_past_delivery_payload_extracts_recipe_history() -> None:
    """Delivered-history payloads should retain recipe summaries from the account API."""
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
    )

    weeks = client._normalize_past_delivery_payload(
        {
            "data": [
                {
                    "week": "2026-W23",
                    "delivery_date": "2026-06-08T12:00:00Z",
                    "subscription_id": "sub-1",
                    "recipe_count": 3,
                    "recipes": [
                        {
                            "id": "recipe-1",
                            "name": "Creamy Mushroom Pasta",
                            "headline": "Fast and cozy",
                            "prep_time": 10,
                            "ingredients": [{"name": "Pasta"}, {"name": "Mushrooms"}],
                        }
                    ],
                }
            ]
        },
        [subscription],
    )

    assert len(weeks) == 1
    assert weeks[0].week_id == "2026-W23"
    assert weeks[0].source == "past_deliveries"
    assert weeks[0].delivery_date == date(2026, 6, 8)
    assert weeks[0].recipes[0].name == "Creamy Mushroom Pasta"
    assert weeks[0].recipes[0].ingredients == ["Pasta", "Mushrooms"]


def test_normalize_past_delivery_derives_date_from_iso_week_when_absent() -> None:
    """The /gw/my-deliveries/past-deliveries payload gives only a ``week`` id (no date field).

    The week is stamped with the ISO week's Monday as a placeholder so it isn't date-less and
    sorts correctly. It is only a placeholder: ``finalize`` swaps in the matching account
    week's real scheduled date, and "Last delivery day" follows the carrier arrival instead
    (see ``test_last_delivery_date_is_the_actual_arrival_not_the_iso_week_monday``). Matches
    the real HAR shape: ``{"week": ..., "menuId": ..., "meals": [...]}``.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001", account_id="acct-1", locale="en-US", meals_required=3
    )

    weeks = client._normalize_past_delivery_payload(
        {
            "weeks": [
                {
                    "week": "2026-W27",
                    "menuId": "6a0689d177f0a38c916f4048",
                    "meals": [{"id": "r-1", "name": "Delivered Dish"}],
                }
            ]
        },
        [subscription],
    )

    assert len(weeks) == 1
    assert weeks[0].week_id == "2026-W27"
    # ISO week 2026-W27's Monday is Jun 29, 2026 — what the HelloFresh UI shows.
    assert weeks[0].delivery_date == date(2026, 6, 29)


def test_normalize_past_delivery_payload_preserves_holiday_and_one_off_metadata() -> None:
    """Past-delivery payloads should retain richer week metadata from the HAR."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    weeks = client._normalize_past_delivery_payload(
        {
            "items": [
                {
                    "id": "2026-W22",
                    "deliveryDate": "2026-05-25T12:00:00-0700",
                    "subStatus": "RATING",
                    "state": "DELIVERED",
                    "actionable": False,
                    "prepaid": False,
                    "deliveryBlocked": False,
                    "holidayDelivery": "2026-05-24T12:00:00-0700",
                    "isHolidayShiftVisible": True,
                    "allowedActions": {
                        "updateDeliveryAddress": False,
                        "updateDeliveryWeekday": False,
                    },
                    "availableOneOffOptions": [
                        {"handle": "US-1-0800-2000", "deliveryDate": "2026-05-25"}
                    ],
                    "deliveryOption": {
                        "deliveryName": "Sundays: 8AM - 8PM",
                        "type": "PLAN",
                    },
                    "recipes": [{"id": "recipe-1", "name": "Pasta"}],
                }
            ]
        },
        [HelloFreshSubscription(subscription_id="sub-1")],
    )

    assert len(weeks) == 1
    assert weeks[0].holiday_delivery_date == date(2026, 5, 24)
    assert weeks[0].holiday_shift_visible is True
    assert weeks[0].delivery_state == "DELIVERED"
    assert weeks[0].sub_status == "RATING"
    assert weeks[0].allowed_actions["updateDeliveryAddress"] is False
    assert weeks[0].available_one_off_options == [
        {"handle": "US-1-0800-2000", "delivery_date": "2026-05-25"}
    ]


def test_account_data_loads_profile_metrics_and_past_delivery_history() -> None:
    """Account refresh should retain authenticated profile and history data from extra endpoints."""
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
        # The cookbook listing runs beside the menu stage; this test does not stub it.
        enable_favorites=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_boxes_received():
        return 14

    async def fake_get_past_delivery_weeks(_subscriptions):
        return [
            HelloFreshWeek(
                week_id="2026-W23",
                display_name="Week 23",
                subscription_id="sub-1",
                delivery_date=date(2026, 6, 8),
                status="delivered",
                source="past_deliveries",
            )
        ]

    async def fake_get_upcoming_deliveries(_subscription):
        # The ranged deliveries payload is the only source of the carrier arrival timestamp;
        # the history week above is matched to it by week id.
        return (
            [
                HelloFreshWeek(
                    week_id="2026-W23",
                    display_name="Week 23",
                    subscription_id="sub-1",
                    delivery_date=date(2026, 6, 8),
                    delivered_at=datetime(2026, 6, 8, 20, 15, tzinfo=UTC),
                    status="DELIVERED",
                )
            ],
            [],
        )

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        return None

    async def fake_enrich_tracking(*_args, **_kwargs):
        return None

    async def fake_enrich_subscription_payments(*_args, **_kwargs):
        return None

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_boxes_received = fake_get_boxes_received  # type: ignore[method-assign]
    client._async_get_past_delivery_weeks = fake_get_past_delivery_weeks  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_enrich_order_tracking = fake_enrich_tracking  # type: ignore[method-assign]
    client._async_enrich_subscription_payment_dates = fake_enrich_subscription_payments  # type: ignore[method-assign]
    client._async_enrich_payment_method_status = fake_enrich_subscription_payments  # type: ignore[method-assign]
    client._async_enrich_next_box_price_breakdown = fake_enrich_subscription_payments  # type: ignore[method-assign]
    client._async_enrich_wallet_benefits = fake_enrich_subscription_payments  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert result.boxes_received == 14
    assert len(result.past_delivery_weeks) == 1
    assert result.last_delivery_week is not None
    assert result.last_delivery_week.week_id == "2026-W23"
    assert result.last_delivery_week.delivered_at == datetime(2026, 6, 8, 20, 15, tzinfo=UTC)


def test_payload_shape_not_flagged_when_subscription_backfills_week() -> None:
    """No 'shape changed' flag when the primary deliveries probe is empty but the
    subscription payload backfills a usable upcoming week (regression: the banner fired
    falsely on accounts whose deliveries endpoint returns only past weeks)."""
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=True,
        # The cookbook listing runs beside the menu stage; this test does not stub it.
        enable_favorites=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
        # The backfill reads next-delivery metadata from the raw subscription payload.
        raw={
            "nextModifiableDeliveryWeek": "2026-W26",
            "nextModifiableDeliveryDate": "2026-06-23",
        },
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_boxes_received():
        return 0

    async def fake_get_past_delivery_weeks(_subscriptions):
        return []

    async def fake_get_upcoming_deliveries(_subscription):
        # Primary deliveries probe finds nothing -> account_payload_found is False.
        return ([], [])

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        # No menu API; public-menu fallback will load instead.
        return None

    async def fake_get_public_menu_data():
        return {
            "weeks": [HelloFreshWeek(week_id="pub", display_name="Menu", source="public_menu")],
            "available_labels": [],
        }

    async def fake_noop(*_args, **_kwargs):
        return None

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_boxes_received = fake_get_boxes_received  # type: ignore[method-assign]
    client._async_get_past_delivery_weeks = fake_get_past_delivery_weeks  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_get_public_menu_data = fake_get_public_menu_data  # type: ignore[method-assign]
    client._async_enrich_order_tracking = fake_noop  # type: ignore[method-assign]
    client._async_enrich_subscription_payment_dates = fake_noop  # type: ignore[method-assign]
    client._async_enrich_account_credit = fake_noop  # type: ignore[method-assign]
    client._async_enrich_payment_method_status = fake_noop  # type: ignore[method-assign]
    client._async_enrich_next_box_price_breakdown = fake_noop  # type: ignore[method-assign]
    client._async_enrich_wallet_benefits = fake_noop  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    # The backfilled upcoming week is present, so the shape-changed flag stays off
    # even though public-menu weeks were also loaded.
    assert any(w.week_id == "2026-W26" and w.source != "public_menu" for w in result.weeks)
    assert result.capabilities.payload_shape_changed is False


def test_initial_account_payloads_are_fetched_concurrently() -> None:
    """Independent account payload calls should start before any one waits to finish."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscriptions = [
        HelloFreshSubscription(subscription_id="sub-1"),
        HelloFreshSubscription(subscription_id="sub-2"),
    ]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    release = asyncio.Event()
    started: set[str] = set()

    def mark_started(name: str) -> None:
        started.add(name)
        if started == {"boxes", "history", "delivery:sub-1", "delivery:sub-2"}:
            release.set()

    async def fake_get_boxes_received():
        mark_started("boxes")
        await release.wait()
        return 14

    async def fake_get_past_delivery_weeks(_subscriptions):
        mark_started("history")
        await release.wait()
        return [
            HelloFreshWeek(
                week_id="past-week",
                display_name="Past week",
                subscription_id="sub-1",
            )
        ]

    async def fake_get_upcoming_deliveries(subscription):
        mark_started(f"delivery:{subscription.subscription_id}")
        await release.wait()
        return (
            [
                HelloFreshWeek(
                    week_id=f"week-{subscription.subscription_id}",
                    display_name="Upcoming week",
                    subscription_id=subscription.subscription_id,
                )
            ],
            [
                HelloFreshOrder(
                    order_id=f"order-{subscription.subscription_id}",
                    week_id=f"week-{subscription.subscription_id}",
                    status="scheduled",
                    subscription_id=subscription.subscription_id,
                )
            ],
        )

    client._async_get_boxes_received = fake_get_boxes_received  # type: ignore[method-assign]
    client._async_get_past_delivery_weeks = fake_get_past_delivery_weeks  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]

    result = loop.run_until_complete(
        asyncio.wait_for(client._async_get_initial_account_payloads(subscriptions), 1)
    )

    boxes_received, past_weeks, weeks, orders, payload_found = result
    assert boxes_received == 14
    assert len(past_weeks) == 1
    assert len(weeks) == 2
    assert len(orders) == 2
    assert payload_found is True


def test_one_malformed_week_is_dropped_not_fatal() -> None:
    """A single unparseable week entry must cost THAT week, not the whole poll.

    Regression guard: the loop had no per-item protection, so one week shaped wrongly
    (here: not a dict at all, which raises AttributeError on .get) failed the entire
    refresh — every sensor went unavailable over one bad row. Oddly-shaped dict weeks
    are handled by the extractors' own defensiveness and still parse.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1")
    payload = {
        "items": [
            "not-a-week-dict",
            {"id": "week-odd", "meals": [{"recipe": "not-a-dict"}]},
            {"id": "week-good", "deliveryDate": "2026-06-12", "meals": []},
        ]
    }

    weeks, _orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert [week.week_id for week in weeks] == ["week-odd", "week-good"]


def test_paused_week_is_skipped() -> None:
    """A skipped week carries only ``status: "PAUSED"``; it must read as skipped.

    Regression guard: ``is_skipped`` looked only for ``skipped``/``isSkipped`` flags that
    HelloFresh never sends, so a skipped week showed the skip switch off (and turning it off
    sent nothing), still counted as an upcoming order, and never fired the skip events.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1")
    payload = {
        "items": [
            {"id": "2026-W39", "deliveryDate": "2026-09-21", "status": "PAUSED"},
            {
                "id": "2026-W40",
                "deliveryDate": "2026-09-28",
                "status": "RUNNING",
                "state": "PAUSED",
            },
            {"id": "2026-W41", "deliveryDate": "2026-10-05", "status": "skipped"},
            {"id": "2026-W42", "deliveryDate": "2026-10-12", "status": "RUNNING"},
        ]
    }

    weeks, _orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert {week.week_id: week.is_skipped for week in weeks} == {
        "2026-W39": True,
        "2026-W40": True,
        "2026-W41": True,
        "2026-W42": False,
    }


def test_holiday_shifted_week_shows_its_shifted_date() -> None:
    """A box moved for a holiday is dated (and ordered) on ``holidayDelivery``.

    The raw ``deliveryDate`` stays in ``raw`` for the skip/unskip PATCH, which must send it.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", account_id="acct-1")
    payload = {
        "items": [
            {
                "id": "2026-W52",
                "deliveryDate": "2026-12-21T12:00:00-0800",
                "holidayDelivery": "2026-12-19T12:00:00-0800",
                "status": "RUNNING",
            }
        ]
    }

    weeks, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert weeks[0].delivery_date == date(2026, 12, 19)
    assert weeks[0].holiday_delivery_date == date(2026, 12, 19)
    assert weeks[0].raw["deliveryDate"] == "2026-12-21T12:00:00-0800"
    assert orders[0].delivery_date == date(2026, 12, 19)


def test_normalize_weeks_payload_extracts_tracking_and_meals() -> None:
    """Delivery payloads should map into stable week and order models."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=4,
    )
    payload = {
        "items": [
            {
                "id": "week-123",
                "label": "Jun 10 - Jun 16",
                "deliveryDate": "2026-06-12",
                "selectionDeadline": "2026-06-09T18:00:00Z",
                "status": "packed",
                "mealsRequired": 3,
                "mealsSelected": 2,
                "meals": [
                    {
                        "id": "recipe-1",
                        "name": "Creamy Mushroom Pasta",
                        "selected": True,
                        "imageUrl": "https://example.com/recipe.jpg",
                        "ingredients": [{"name": "Mushrooms"}, {"name": "Pasta"}],
                        "tags": ["Veggie", "Quick"],
                        "nutrition": {"calories": "720"},
                    }
                ],
                "tracking": {
                    "trackingUrl": "https://carrier.example/track/123",
                    "trackingNumber": "TRACK123",
                    "trackingStatus": "in_transit",
                    "carrierName": "Carrier",
                },
                "price": "64.95",
                "currencyCode": "USD",
            }
        ]
    }

    weeks, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(weeks) == 1
    # 2 of 3 selected, not preselected: a complete deliberate choice, so it does NOT need
    # selection (a resize below the base plan is valid). See needs_selection semantics.
    assert weeks[0].needs_selection is False
    assert weeks[0].recipes[0].name == "Creamy Mushroom Pasta"
    assert weeks[0].recipes[0].ingredients == ["Mushrooms", "Pasta"]
    assert weeks[0].recipes[0].tags == ["Veggie", "Quick"]
    assert weeks[0].recipes[0].calories_kcal == 720.0
    assert weeks[0].subscription_id == "sub-1"
    assert len(orders) == 1
    assert orders[0].tracking_number == "TRACK123"
    assert orders[0].tracking_status == "in_transit"
    assert orders[0].total_price == 64.95
    assert orders[0].subscription_id == "sub-1"


def test_delivered_at_extracted_from_tracking_for_delivered_weeks_only() -> None:
    """A DELIVERED week carries the ACTUAL carrier delivery timestamp; others carry None.

    HAR-verified: the deliveries payload's ``tracking.delivery_date`` is a real timestamp
    once the box arrived (e.g. ``2026-06-29T22:20:50+0000``), but a scheduled-noon
    placeholder before then — so it must only be trusted on DELIVERED weeks. A stale
    ``status="DELIVERED"`` with a live non-delivered ``state`` must not set it either.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")
    payload = {
        "items": [
            {
                "id": "2026-W27",
                "status": "DELIVERED",
                "state": "DELIVERED",
                "deliveryDate": "2026-06-29T12:00:00-0700",
                "tracking": {
                    "tracking_code": "HF00000000000003",
                    "estimated_delivery_time": "2026-06-29T22:20:50+0000",
                    "delivery_date": "2026-06-29T22:20:50+0000",
                },
            },
            {
                # Not yet delivered: tracking.delivery_date is a scheduled placeholder.
                "id": "2026-W28",
                "status": "RUNNING",
                "state": "PREPARING",
                "deliveryDate": "2026-07-06T12:00:00-0700",
                "tracking": {
                    "tracking_code": "HF00000000000004",
                    "estimated_delivery_time": None,
                    "delivery_date": "2026-07-06T12:00:00+0000",
                },
            },
            {
                # Stale top-level DELIVERED while the live state says otherwise.
                "id": "2026-W29",
                "status": "DELIVERED",
                "state": "ON_THE_WAY",
                "tracking": {"delivery_date": "2026-07-13T12:00:00+0000"},
            },
            {"id": "2026-W30", "status": "RUNNING", "state": "RUNNING", "tracking": None},
        ]
    }

    weeks, _orders = client._normalize_weeks_payload(payload, subscription=subscription)
    by_id = {week.week_id: week for week in weeks}

    delivered_at = by_id["2026-W27"].delivered_at
    assert delivered_at is not None
    assert delivered_at.isoformat() == "2026-06-29T22:20:50+00:00"
    # Serialized for the cards with the full offset-bearing timestamp.
    assert by_id["2026-W27"].as_dict()["delivered_at"] == "2026-06-29T22:20:50+00:00"
    assert by_id["2026-W28"].delivered_at is None
    assert by_id["2026-W29"].delivered_at is None
    assert by_id["2026-W30"].delivered_at is None


def test_week_status_prefers_live_state_over_stale_status() -> None:
    """A box still in transit must not read as delivered from a stale top-level status.

    Observed in live data (today's box): status="DELIVERED" while state="ON_THE_WAY".
    The live `state` wins so next_order_status reflects the box that's still coming.
    HelloFresh box states seen: PREPARING, RUNNING, ON_THE_WAY, DELIVERED.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")

    for stale_status, live_state in [
        ("DELIVERED", "ON_THE_WAY"),
        ("DELIVERED", "PREPARING"),
        ("DELIVERED", "RUNNING"),
    ]:
        payload = {"items": [{"id": "wk", "status": stale_status, "state": live_state}]}
        weeks, _ = client._normalize_weeks_payload(payload, subscription=subscription)
        assert weeks[0].status == live_state

    # When state actually is DELIVERED, status is used as-is.
    delivered = {"items": [{"id": "2026-W24", "status": "DELIVERED", "state": "DELIVERED"}]}
    weeks2, _ = client._normalize_weeks_payload(delivered, subscription=subscription)
    assert weeks2[0].status == "DELIVERED"


def test_an_old_week_without_its_progress_is_delivered() -> None:
    """HelloFresh drops a box's progress after a few weeks, but subStatus RATING still says delivered.

    Capture 62: W35-W37 came back with status RUNNING, state UNKNOWN, subStatus RATING and no
    tracking, and the website shows them delivered. They read UNKNOWN, so the card said "Locked".
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")
    old = {"status": "RUNNING", "state": "UNKNOWN", "subStatus": "RATING", "tracking": None}
    payload = {
        "items": [
            {"id": "2026-W35", "deliveryDate": "2026-08-24T12:00:00-0700", **old},
            {"id": "2026-W42", "status": "DELIVERED", "state": "DELIVERED", "subStatus": "COOK_IT"},
            # A skipped week stays skipped, whatever its subStatus.
            {"id": "2026-W36", "status": "PAUSED", "state": "PAUSED", "subStatus": "RATING"},
            # The upcoming box keeps its live state.
            {"id": "2026-W43", "status": "RUNNING", "state": "RUNNING", "subStatus": "NULL"},
            # An unknown state alone says nothing: the status stands.
            {"id": "2026-W34", "status": "RUNNING", "state": "UNKNOWN"},
        ]
    }
    weeks, orders = client._normalize_weeks_payload(payload, subscription=subscription)
    by_id = {week.week_id: week for week in weeks}
    assert by_id["2026-W35"].status == "DELIVERED"
    assert by_id["2026-W35"].delivered_at is None  # no tracking, so the time isn't known
    assert by_id["2026-W42"].status == "DELIVERED"
    assert by_id["2026-W36"].status == "PAUSED" and by_id["2026-W36"].is_skipped
    assert by_id["2026-W43"].status == "RUNNING"
    assert by_id["2026-W34"].status == "RUNNING"
    old_order = {order.week_id: order for order in orders}["2026-W35"]
    # Its order reads delivered too, with no tracking status rather than HelloFresh's UNKNOWN.
    assert (old_order.status, old_order.tracking_status) == ("DELIVERED", None)


def test_next_order_status_reflects_on_the_way_box_today() -> None:
    """End to end: today's 'on the way' box is next_order with the live state, not stale."""
    today = local_today()
    weeks = [
        HelloFreshWeek(
            week_id="prev",
            display_name="Prev",
            subscription_id="sub-1",
            delivery_date=today - timedelta(days=7),
            status="DELIVERED",
        ),
        HelloFreshWeek(
            week_id="today",
            display_name="Today",
            subscription_id="sub-1",
            delivery_date=today,
            status="ON_THE_WAY",
        ),
    ]
    orders = [
        HelloFreshOrder(
            order_id="prev",
            week_id="prev",
            status="DELIVERED",
            subscription_id="sub-1",
            delivery_date=today - timedelta(days=7),
        ),
        HelloFreshOrder(
            order_id="today",
            week_id="today",
            status="ON_THE_WAY",
            subscription_id="sub-1",
            delivery_date=today,
        ),
    ]
    data = HelloFreshAccountData(weeks=weeks, orders=orders).finalize()

    assert data.next_order is not None
    assert data.next_order.order_id == "today"
    assert data.next_order.status == "ON_THE_WAY"


def test_normalize_weeks_payload_preserves_action_and_schedule_metadata() -> None:
    """Upcoming-delivery payloads should keep holiday, one-off, and action flags."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")
    payload = {
        "items": [
            {
                "id": "2026-W25",
                "deliveryDate": "2026-06-15T12:00:00-0700",
                "cutoffDate": "2026-06-10T23:59:59-0700",
                "status": "RUNNING",
                "subStatus": "NULL",
                "state": "RUNNING",
                "actionable": True,
                "prepaid": False,
                "deliveryBlocked": False,
                "holidayDelivery": None,
                "holidayMessage": None,
                "isHolidayShiftVisible": False,
                "allowedActions": {
                    "mealSwap": True,
                    "updateDeliveryAddress": True,
                    "updateDeliveryWeekday": True,
                    "pause": True,
                    "oneOffChange": True,
                    "updatePaymentMethod": True,
                    "donate": False,
                },
                "availableOneOffOptions": [
                    {"handle": "US-1-0800-2000", "deliveryDate": "2026-06-15"},
                    {"handle": "US-2-0800-2000", "deliveryDate": "2026-06-16"},
                ],
                "deliveryOption": {
                    "deliveryName": "Mondays: 8AM - 8PM",
                    "type": "PLAN",
                },
            }
        ]
    }

    weeks, _ = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(weeks) == 1
    assert weeks[0].actionable is True
    assert weeks[0].sub_status == "NULL"
    assert weeks[0].delivery_state == "RUNNING"
    assert weeks[0].allowed_actions["pause"] is True
    assert weeks[0].allowed_actions["updatePaymentMethod"] is True
    assert weeks[0].available_one_off_options[1]["delivery_date"] == "2026-06-16"


def test_normalize_weeks_payload_accepts_snake_case_tracking_fields() -> None:
    """Deliveries may expose tracking fields with SCM-style snake_case names."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
    )
    payload = {
        "items": [
            {
                "id": "2026-W24",
                "deliveryDate": "2026-06-08T12:00:00-0700",
                "status": "DELIVERED",
                "tracking": {
                    "tracking_link": "https://www.hellofresh.com/delivery-tracking/00000000-0000-4000-8000-f00000000001",
                    "tracking_code": "DUS0000000000000001",
                },
            }
        ]
    }

    _, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(orders) == 1
    assert orders[0].tracking_url == (
        "https://www.hellofresh.com/delivery-tracking/00000000-0000-4000-8000-f00000000001"
    )
    assert orders[0].tracking_number == "DUS0000000000000001"
    assert orders[0].carrier is None


def test_normalize_weeks_payload_extracts_nested_delivery_recipes_and_counts() -> None:
    """Delivery payloads may wrap recipes and counts in nested containers."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
    )
    # A FUTURE week (dated after today) with an OPEN deadline and swaps allowed, so the
    # needs_selection assertion is meaningful — a past or locked week can never need selection
    # regardless of its counts.
    future = local_today() + timedelta(days=10)
    payload = {
        "items": [
            {
                "deliveryWeek": future.strftime("%G-W%V"),
                "deliveryDate": future.isoformat(),
                "deadline": (future - timedelta(days=5)).strftime("%Y-%m-%dT23:59:59-07:00"),
                "deliveryStatus": "RUNNING",
                "allowedActions": {"mealSwap": True},
                "selection": {
                    "requiredMealCount": 2,
                    "selectedMealCount": 1,
                    "entries": {
                        "nodes": [
                            {"id": "recipe-1", "title": "Pasta", "selected": True},
                            {"id": "recipe-2", "name": "Tacos", "selected": False},
                        ]
                    },
                },
            }
        ]
    }

    weeks, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(weeks) == 1
    assert weeks[0].recipes[0].name == "Pasta"
    assert len(weeks[0].recipes) == 2
    assert weeks[0].meals_required == 2
    assert weeks[0].meals_selected == 1
    # 1 of 2 selected on a future week — below the minimum box, so it needs selection.
    assert weeks[0].needs_selection is True
    assert len(orders) == 1
    assert orders[0].status == "RUNNING"


def test_normalize_weeks_payload_extracts_meals_required_from_product_specs() -> None:
    """Delivery payloads may expose meal counts under product specs."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
    )
    payload = {
        "items": [
            {
                "id": "2026-W25",
                "deliveryDate": "2026-06-15",
                "cutoffDate": "2026-06-10T23:59:59-07:00",
                "status": "RUNNING",
                "product": {
                    "displayName": "Classic Box",
                    "specs": {"meals": 3},
                },
                "deliveryOption": {
                    "deliveryName": "Mon 8:00 AM - 8:00 PM",
                    "type": "standard",
                    "priceInCents": 1299,
                },
            }
        ]
    }

    weeks, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(weeks) == 1
    assert weeks[0].display_name == "Classic Box"
    assert weeks[0].menu_title == "Classic Box"
    assert weeks[0].meals_required == 3
    assert weeks[0].slot_label == "Mon 8:00 AM - 8:00 PM"
    assert weeks[0].shipping_method == "standard"
    assert len(orders) == 1
    assert orders[0].total_price == 12.99


def test_resized_week_meals_required_from_own_box_not_subscription_plan() -> None:
    """A week resized to a smaller box uses ITS box's meal count, not the plan's base count.

    Regression (HAR www.hellofresh.com.29.har, W32): the customer saved 2 meals on a 3-meal
    plan, so HelloFresh downsized that week's box to ``US-CBU-2-2-0`` (``product.specs.meals``
    = 2). Sourcing ``meals_required`` from the subscription plan (3) made the week look
    under-filled (2 < 3 ⇒ needs_selection), wrongly flagging it as still needing selection.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,  # base plan is 3 meals
    )
    payload = {
        "items": [
            {
                "id": "2026-W32",
                "deliveryDate": "2026-07-30",
                "status": "RUNNING",
                "product": {
                    "handle": "US-CBU-2-2-0",
                    "productName": "Classic - 2 meals per week for 2 people",
                    "specs": {"meals": 2, "size": 2},
                },
            }
        ]
    }

    weeks, _orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(weeks) == 1
    week = weeks[0]
    assert week.meals_required == 2  # the week's OWN box, not the plan's 3
    week.meals_selected = 2
    assert week.needs_selection is False  # 2 of a 2-meal box is complete


def test_delivery_menu_params_use_weeks_own_box_sku() -> None:
    """The menu request uses the WEEK's box SKU, not the subscription's base-plan SKU.

    Regression (W32): querying ``/gw/my-deliveries/menu`` with the base-plan SKU
    (``US-CBU-3-2-0``) returned the 3-meal default/preselected view instead of the resized
    week's real 2-meal selection. The week's own ``product.handle`` must win.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "preset": "quick",
            "shippingAddress": {"postcode": "01103"},
            "product": {"sku": "US-CBU-3-2-0"},  # base plan
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )
    account_week = HelloFreshWeek(
        week_id="2026-W32",
        display_name="Week 32",
        subscription_id="1000001",
        raw={
            "deliveryOption": {"handle": "US-1-0800-2000"},
            "product": {"handle": "US-CBU-2-2-0", "specs": {"meals": 2, "size": 2}},
        },
    )

    params = client._build_delivery_menu_params(subscription, account_week, plan_preference="quick")

    assert params is not None
    assert params["product-sku"] == "US-CBU-2-2-0"  # week's box, not US-CBU-3-2-0
    assert params["servings"] == "2"
    assert params["week"] == "2026-W32"


def test_order_total_prefers_subtotal_plus_shipping_and_defaults_currency() -> None:
    """Split subtotal and shipping fields should be combined into the visible total."""
    client = HelloFreshClient(session=None, country="us")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
    )
    payload = {
        "items": [
            {
                "id": "2026-W25",
                "deliveryDate": "2026-06-15",
                "status": "RUNNING",
                "pricing": {
                    "subTotalInCents": 5999,
                    "shippingAmountInCents": 1099,
                },
                "deliveryOption": {
                    "priceInCents": 1099,
                },
            }
        ]
    }

    _, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(orders) == 1
    assert orders[0].total_price == 70.98
    assert orders[0].currency == "USD"


def test_order_total_prefers_grand_total_over_shipping_only_cents() -> None:
    """A grand total should win over nested shipping-only price fields."""
    client = HelloFreshClient(session=None, country="us")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
    )
    payload = {
        "items": [
            {
                "id": "2026-W25",
                "deliveryDate": "2026-06-15",
                "status": "RUNNING",
                "grandTotal": "82.47",
                "deliveryOption": {
                    "priceInCents": 1299,
                },
            }
        ]
    }

    _, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(orders) == 1
    assert orders[0].total_price == 82.47
    assert orders[0].currency == "USD"


def test_order_total_falls_back_to_product_price_plus_special_fee_for_future_delivery() -> None:
    """Upcoming deliveries may only expose box price and special fee on the product."""
    client = HelloFreshClient(session=None, country="us")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
    )
    payload = {
        "items": [
            {
                "id": "2026-W25",
                "deliveryDate": "2026-06-15",
                "status": "RUNNING",
                "product": {
                    "price": 6594,
                    "specialFee": 1099,
                    "shippingPrice": 0,
                },
                "deliveryOption": {
                    "priceInCents": 0,
                },
            }
        ]
    }

    _, orders = client._normalize_weeks_payload(payload, subscription=subscription)

    assert len(orders) == 1
    assert orders[0].total_price == 76.93
    assert orders[0].currency == "USD"


def test_normalize_menu_weeks_infers_selected_meals_from_selection_quantity() -> None:
    """Menu payloads should treat selection.quantity as selected state and count."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
    )

    weeks = client._normalize_menu_weeks(
        [
            {
                "week": "2026-W25",
                "meals": [
                    {
                        "index": 11,
                        "selection": {"quantity": 1, "limit": 2},
                        "recipe": {"id": "recipe-1", "name": "Pasta"},
                    },
                    {
                        "index": 18,
                        "selection": {"quantity": 1, "limit": 2},
                        "recipe": {"id": "recipe-2", "name": "Tacos"},
                    },
                    {
                        "index": 19,
                        "selection": {"quantity": 2, "limit": 2},
                        "recipe": {"id": "recipe-4", "name": "Double Tacos"},
                    },
                    {
                        "index": 20,
                        "selection": {"quantity": 0, "limit": 2},
                        "recipe": {"id": "recipe-3", "name": "Burger"},
                    },
                ],
            }
        ],
        subscription=subscription,
    )

    assert len(weeks) == 1
    assert [recipe.is_selected for recipe in weeks[0].recipes] == [True, True, True, False]
    # selected_quantity captures the serving count; a doubled portion reads as 2, unselected None.
    assert [recipe.selected_quantity for recipe in weeks[0].recipes] == [1, 1, 2, None]


def test_normalize_menu_weeks_reads_meals_preselected_flag() -> None:
    """Week-level mealsPreselected marks a week as auto-picked by HelloFresh."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", meals_required=3)
    raw_meals = [
        {"index": i, "selection": {"quantity": 1}, "recipe": {"id": f"r-{i}", "name": f"M{i}"}}
        for i in (1, 2, 3)
    ]

    auto = client._normalize_menu_weeks(
        [{"week": "2026-W30", "mealsPreselected": True, "meals": raw_meals}],
        subscription=subscription,
    )
    customer = client._normalize_menu_weeks(
        [{"week": "2026-W31", "meals": raw_meals}],
        subscription=subscription,
    )
    assert auto[0].meals_preselected is True
    # A bare menu week carries no allowedActions/deadline, so it is not editable and therefore
    # not auto_picked (the sensor is a call to action now). In the real pipeline the flag is
    # merged onto the account week, whose editability decides — simulate that here.
    assert auto[0].auto_picked is False
    auto[0].allowed_actions = {"mealSwap": True}
    auto[0].selection_deadline = datetime.now(UTC) + timedelta(days=2)
    assert auto[0].auto_picked is True
    assert customer[0].meals_preselected is False
    assert customer[0].auto_picked is False


def test_normalize_menu_weeks_reads_menus_service_courses_container() -> None:
    """menus-service items wrap recipes in a ``courses`` list (each with a nested recipe)."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")

    # Mirrors the /gw/menus-service/menus item shape from the HAR capture.
    weeks = client._normalize_menu_weeks(
        [
            {
                "id": "menu-week-id",
                "week": "2026-W27",
                "courses": [
                    {"index": 1, "recipe": {"id": "r-1", "name": "Garlicky Chicken"}},
                    {"index": 2, "recipe": {"id": "r-2", "name": "Beef Tacos"}},
                ],
            }
        ],
        subscription=subscription,
    )

    assert len(weeks) == 1
    assert [recipe.name for recipe in weeks[0].recipes] == ["Garlicky Chicken", "Beef Tacos"]


def test_subscription_normalization_accepts_nested_plan_metadata() -> None:
    """Subscription payloads may expose plan metadata under renamed nested objects."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    subscription = client._subscription_from_raw_subscription(
        {
            "id": "sub-1",
            "customer": {"id": "acct-1", "locale": "en-US"},
            "subscriptionPlan": {
                "displayName": "Family Plan",
                "recipesPerWeek": 4,
                "servings": 2,
            },
        }
    )

    assert subscription.display_name == "Family Plan"
    assert subscription.plan_name == "Family Plan"
    assert subscription.meals_required == 4
    assert subscription.servings == 2


def test_subscription_normalization_reads_product_type_specs() -> None:
    """Subscription payloads may expose meals and servings under productType specs."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    subscription = client._subscription_from_raw_subscription(
        {
            "id": "1000001",
            "customer": {"id": "acct-1", "locale": "en-US"},
            "productType": {
                "productName": "Classic - 3 meals per week for 2 people",
                "specs": {
                    "meals": 3,
                    "size": 2,
                },
            },
        }
    )

    assert subscription.meals_required == 3
    assert subscription.servings == 2


def test_subscription_normalization_formats_delivery_address() -> None:
    """Subscription payloads should expose a compact delivery address string."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    subscription = client._subscription_from_raw_subscription(
        {
            "id": "sub-1",
            "customer": {"id": "acct-1", "locale": "en-US"},
            "shippingAddress": {
                "address1": "100 Main St",
                "city": "Anytown",
                "postcode": "01103",
                "region": {"code": "MA", "name": "Massachusetts"},
            },
        }
    )

    assert subscription.delivery_address == "100 Main St, Anytown, MA, 01103"


def test_subscription_normalization_preserves_settings_metadata() -> None:
    """Subscription settings payloads should retain operational account metadata."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    subscription = client._subscription_from_raw_subscription(
        {
            "id": "1000001",
            "status": "active",
            "customer": {
                "id": "acct-1",
                "locale": "en-US",
                "loyalty": {
                    "value": 335,
                    "boxesUntilNextFreebie": 2,
                },
            },
            "paymentMethod": "Credit Card",
            "paymentGateway": "Braintree",
            "couponCode": None,
            "preset": "quick",
            "deliveryWeekday": 1,
            "nextDelivery": "2026-06-15T00:00:00-0700",
            "nextDeliveryWeek": "2026-W25",
            "nextCutoffDate": "2026-06-10T23:59:59-0700",
            "nextModifiableDeliveryDate": "2026-06-15T00:00:00-0700",
            "nextModifiableDeliveryWeek": "2026-W25",
            "nextDeliveryTime": "US-1-0800-2000",
        }
    )

    assert subscription.preset == "quick"
    # No resolved planPreference on the raw payload yet, so plan_preference falls back to preset.
    assert subscription.plan_preference == "quick"
    assert subscription.delivery_weekday == 1
    assert subscription.next_delivery == date(2026, 6, 15)
    assert subscription.next_delivery_week == "2026-W25"
    assert subscription.next_cutoff_date is not None
    assert subscription.payment_method == "Credit Card"
    assert subscription.payment_gateway == "Braintree"
    assert subscription.loyalty_boxes_received == 335
    assert subscription.loyalty_boxes_until_next_freebie == 2


def test_subscription_plan_preference_prefers_resolved_over_preset() -> None:
    """A resolved planPreference on the raw payload wins over the preset fallback."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    subscription = client._subscription_from_raw_subscription(
        {
            "id": "sub-1",
            "customer": {"id": "acct-1", "locale": "en-US"},
            "preset": "quick",
            # The client writes the resolved active preference back onto the raw payload.
            "planPreference": "veggie",
        }
    )

    assert subscription.preset == "quick"
    assert subscription.plan_preference == "veggie"


def test_plan_preference_sensor_value_reads_from_primary_subscription() -> None:
    """sensor_native_value('plan_preference') surfaces the subscription's resolved preference."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = client._subscription_from_raw_subscription(
        {
            "id": "sub-1",
            "customer": {"id": "acct-1", "locale": "en-US"},
            "planPreference": "veggie",
        }
    )
    data = HelloFreshAccountData(subscriptions=[subscription]).finalize()

    assert sensor_native_value("plan_preference", data, "https://example.test") == "veggie"


def test_enrich_subscription_payment_dates_from_orders() -> None:
    """Subscription payment dates should come from real order creation timestamps."""
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        next_cutoff_date=datetime(2026, 6, 10, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        raw={"customer": {"uuid": "customer-uuid"}},
    )

    class DummyResponse:
        status = 200

    requests: list[dict[str, object | None]] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        requests.append({"path": path, "params": params, "extra_headers": extra_headers})
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "items": [
                {
                    "createdAt": "2026-06-04T00:13:06-0700",
                    "orderLines": [
                        {
                            "deliveryDate": "2026-06-08T00:00:00-0700",
                            "subscription": {"id": "1000001"},
                        }
                    ],
                }
            ]
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_enrich_subscription_payment_dates([subscription]))

    assert requests == [
        {
            "path": "/gw/api/customers/me/orders",
            # Uppercase country, matching the live site's HAR (country=US) and every other
            # /gw call — the earlier lowercase value worked only on the lenient US property.
            "params": {"country": "US", "locale": "en-US", "limit": 200},
            "extra_headers": None,
        }
    ]
    assert subscription.recent_payment_date == date(2026, 6, 4)
    assert subscription.next_payment_date == date(2026, 6, 11)
    # The diagnostics record of it carries the dates without the subscription id: redaction
    # goes by key name, and the id used to be the key.
    attempt = client._debug_trace["payment_attempts"][-1]
    assert attempt["subscription_payment_dates"] == [
        {"recent_payment_date": "2026-06-04", "next_payment_date": "2026-06-11"}
    ]
    assert subscription.subscription_id not in json.dumps(attempt)


def test_summarize_payload_includes_nested_first_item_structure() -> None:
    """Payload diagnostics should expose nested keys for the first returned item."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    summary = client._summarize_payload(
        {
            "items": [
                {
                    "deliveryWeek": "2026-W25",
                    "selection": {
                        "requiredMealCount": 2,
                        "entries": {
                            "nodes": [
                                {"id": "recipe-1", "name": "Pasta"},
                            ]
                        },
                    },
                }
            ]
        }
    )

    assert summary["items_count"] == 1
    first_item = summary["items_first_item"]
    assert isinstance(first_item, dict)
    assert first_item["deliveryWeek"] == "str"
    assert first_item["selection"]["type"] == "dict"
    assert "entries" in first_item["selection"]["keys"]
    assert "deliveryWeek" in summary["items_first_item_keys"]
    assert any(path.startswith("selection") for path in summary["items_interesting_paths"])


def test_account_data_exposes_skipped_week_and_capabilities() -> None:
    """Expanded account data should expose capability and skipped-week helpers."""
    data = HelloFreshAccountData(
        weeks=[
            HelloFreshWeek(
                week_id="week-1",
                display_name="Week 1",
                subscription_id="sub-1",
                delivery_date=date(2026, 6, 12),
                meals_required=3,
                meals_selected=1,
            ),
            HelloFreshWeek(
                week_id="week-2",
                display_name="Week 2",
                subscription_id="sub-1",
                delivery_date=date(2026, 6, 19),
                meals_required=3,
                meals_selected=3,
                is_skipped=True,
            ),
        ],
        subscriptions=[HelloFreshSubscription(subscription_id="sub-1")],
        capabilities=HelloFreshCapabilities(
            supports_meal_selection=True,
            using_public_menu_fallback=True,
        ),
    ).finalize()

    assert data.subscription_count == 1
    assert data.next_skipped_week is not None
    assert data.next_skipped_week.week_id == "week-2"
    assert data.capabilities.as_dict()["supports_write_actions"] is True


def test_account_data_finalize_prefers_latest_tracked_order() -> None:
    """Tracked shipment helpers should point at the most recent tracked order."""
    data = HelloFreshAccountData(
        orders=[
            HelloFreshOrder(
                order_id="old",
                week_id="2026-W21",
                status="delivered",
                delivery_date=date(2026, 5, 18),
                tracking_number="OLD",
            ),
            HelloFreshOrder(
                order_id="current",
                week_id="2026-W24",
                status="delivered",
                delivery_date=date(2026, 6, 8),
                tracking_number="NEW",
            ),
        ]
    ).finalize()

    assert data.tracked_order is not None
    assert data.tracked_order.order_id == "current"


def test_account_data_finalize_prefers_concrete_tracking_over_state_only_order() -> None:
    """A real tracked shipment should beat a later order with only generic status."""
    data = HelloFreshAccountData(
        orders=[
            HelloFreshOrder(
                order_id="delivered-box",
                week_id="2026-W24",
                status="delivered",
                delivery_date=date(2026, 6, 8),
                tracking_number="DUS0000000000000001",
                tracking_status="DELIVERED",
                carrier="DDASH",
            ),
            HelloFreshOrder(
                order_id="future-box",
                week_id="2026-W25",
                status="RUNNING",
                delivery_date=date(2026, 6, 15),
                tracking_status="RUNNING",
            ),
        ]
    ).finalize()

    assert data.tracked_order is not None
    assert data.tracked_order.order_id == "delivered-box"


def test_account_data_finalize_caches_serialized_weeks() -> None:
    """Finalize should cache whole-week serialization and indexed lookups."""
    week = HelloFreshWeek(
        week_id="week-1",
        display_name="Week 1",
        subscription_id="sub-1",
        delivery_date=date(2026, 6, 12),
        meals_required=3,
        meals_selected=1,
    )
    data = HelloFreshAccountData(weeks=[week]).finalize()

    assert data.serialized_weeks[0]["week_id"] == "week-1"
    assert data.get_week("week-1") is week


def test_account_menu_data_does_not_duplicate_single_payload_across_subscriptions() -> None:
    """Menu normalization should not fan out one payload across every subscription."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscriptions = [
        HelloFreshSubscription(subscription_id="sub-1"),
        HelloFreshSubscription(subscription_id="sub-2"),
    ]

    class DummyResponse:
        """Minimal response object."""

    requests: list[dict[str, object]] = []

    async def fake_api_get(path: str, params=None):
        requests.append({"path": path, "params": params})
        return DummyResponse()

    async def fake_response_json(_response):
        subscription_id = requests[-1]["params"]["subscription"]  # type: ignore[index]
        return {
            "weeks": [
                {
                    "id": f"menu-{subscription_id}",
                    "label": f"Menu {subscription_id}",
                    "recipes": [{"id": f"recipe-{subscription_id}", "name": "Pasta"}],
                }
            ]
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_account_menu_data(subscriptions))

    assert result is not None
    weeks = _menu_weeks(result)
    assert len(weeks) == 2
    assert weeks[0].subscription_id == "sub-1"
    assert weeks[1].subscription_id == "sub-2"
    assert [week.display_name for week in weeks] == ["Menu sub-1", "Menu sub-2"]


def test_upcoming_deliveries_uses_ranged_customer_deliveries_endpoint() -> None:
    """Deliveries loading should try the ranged customer deliveries endpoint from the HAR."""
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")

    class DummyResponse:
        """Minimal response object."""

        status = 200

    requests: list[dict[str, object | None]] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        requests.append({"path": path, "params": params, "extra_headers": extra_headers})
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "items": [
                {
                    "id": "2026-W24",
                    "subscriptionId": "sub-1",
                    "deliveryDate": "2026-06-08T12:00:00-0700",
                    "status": "DELIVERED",
                    "tracking": {
                        "tracking_link": "https://www.hellofresh.com/delivery-tracking/00000000-0000-4000-8000-f00000000001",
                        "tracking_code": "DUS0000000000000001",
                    },
                }
            ]
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks, orders = loop.run_until_complete(client._async_get_upcoming_deliveries(subscription))

    assert requests[0]["path"] == "/gw/api/customers/me/deliveries"
    params = requests[0]["params"]
    assert isinstance(params, dict)
    assert "rangeStart" in params
    assert "rangeEnd" in params
    assert len(weeks) == 1
    assert len(orders) == 1
    assert orders[0].tracking_number == "DUS0000000000000001"


def test_account_menu_data_accepts_nested_menu_payload_shape() -> None:
    """Nested authenticated menu payloads should not force public fallback."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        """Minimal response object."""

    async def fake_api_get(path: str, params=None):
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "data": {
                "menus": [
                    {
                        "id": "menu-sub-1",
                        "label": "Menu sub-1",
                        "entries": [{"id": "recipe-sub-1", "name": "Pasta"}],
                    }
                ]
            }
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_account_menu_data(subscriptions))

    assert result is not None
    weeks = _menu_weeks(result)
    assert len(weeks) == 1
    assert weeks[0].subscription_id == "sub-1"
    assert weeks[0].display_name == "Menu sub-1"
    assert weeks[0].recipes[0].name == "Pasta"


def test_account_menu_data_accepts_wrapped_recipe_collections() -> None:
    """Authenticated menu payloads may wrap recipes in container objects."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        """Minimal response object."""

    async def fake_api_get(path: str, params=None):
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "data": {
                "weeks": [
                    {
                        "id": "menu-sub-1",
                        "label": "Menu sub-1",
                        "recipes": {
                            "items": [
                                {
                                    "id": "recipe-sub-1",
                                    "name": "Pasta",
                                    "headline": "Creamy and quick",
                                }
                            ]
                        },
                    }
                ]
            }
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_account_menu_data(subscriptions))

    assert result is not None
    weeks = _menu_weeks(result)
    assert len(weeks) == 1
    assert weeks[0].display_name == "Menu sub-1"
    assert weeks[0].recipes[0].name == "Pasta"


def test_account_menu_data_falls_back_to_subscription_scoped_menu_endpoint() -> None:
    """Menu loading should try newer subscription-scoped endpoint families."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        """Minimal response object."""

    requests: list[dict[str, object | None]] = []

    async def fake_api_get(path: str, params=None):
        requests.append({"path": path, "params": params})
        if path != "/gw/api/customers/me/subscriptions/sub-1/menu":
            # A route that doesn't exist: the one answer that moves on to the next candidate.
            raise HelloFreshError("unreachable", status=404)
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "weeks": [
                {
                    "id": "menu-sub-1",
                    "label": "Menu sub-1",
                    "recipes": [{"id": "recipe-sub-1", "name": "Pasta"}],
                }
            ]
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_account_menu_data(subscriptions))

    assert result is not None
    assert [request["path"] for request in requests[:4]] == [
        "/gw/my-menu/weeks",
        "/gw/my-menu",
        "/gw/api/customers/me/menu",
        "/gw/api/customers/me/subscriptions/sub-1/menu",
    ]
    weeks = _menu_weeks(result)
    assert len(weeks) == 1
    assert weeks[0].recipes[0].name == "Pasta"


def test_past_delivery_history_asks_recent_deliveries_only_when_past_deliveries_fails() -> None:
    """past-deliveries is the history; the complaint form's list is its fallback only.

    It knows just the last couple of weeks, with image-less recipes, so asking for it on every
    poll cost a request for weeks past-deliveries had already answered.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        """Minimal response object."""

        status = 200

    requests: list[str] = []
    failing: set[str] = set()

    async def fake_api_get(path: str, params=None, extra_headers=None):
        requests.append(path)
        if path in failing:
            raise HelloFreshError("unavailable", status=503)
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "weeks": [
                {
                    "week": "2026-W24",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "recipe-1", "name": "Pasta"}],
                }
            ]
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks = loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))
    assert [week.week_id for week in weeks] == ["2026-W24"]
    assert requests == ["/gw/my-deliveries/past-deliveries"]

    requests.clear()
    failing.add("/gw/my-deliveries/past-deliveries")
    weeks = loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))
    assert [week.week_id for week in weeks] == ["2026-W24"]
    assert requests == [
        "/gw/my-deliveries/past-deliveries",
        "/gw/customer-complaints/users/me/deliveries",
    ]


def test_past_delivery_history_follows_next_week_cursor(monkeypatch: pytest.MonkeyPatch) -> None:
    """The past-deliveries endpoint is paginated via its ``nextWeek`` cursor.

    A single page covers only ~4 recent weeks (~131 days of the most recent few pages); without
    following ``nextWeek`` older weeks have no recipe data and the card shows the wrong meals.
    """
    # Pin "today" to the Monday after the newest fixture week (2026-W26). The cursor walk stops
    # at a floor relative to today, so on the real clock the fixed weeks below age out of range.
    monkeypatch.setattr(
        "custom_components.hellofresh.client_history.local_today", lambda: date(2026, 6, 22)
    )
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        status = 200

    requests: list[dict[str, object | None]] = []

    # Pages keyed by the `from` cursor; the first request has no `from`.
    pages: dict[str | None, dict[str, object]] = {
        None: {
            "weeks": [
                {
                    "week": "2026-W25",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "r25", "name": "A25"}],
                },
                {
                    "week": "2026-W24",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "r24", "name": "A24"}],
                },
            ],
            "nextWeek": "2026-W23",
        },
        "2026-W23": {
            "weeks": [
                {
                    "week": "2026-W23",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "r23", "name": "A23"}],
                },
                {
                    "week": "2026-W22",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "r22", "name": "A22"}],
                },
            ],
            "nextWeek": "2026-W21",
        },
        "2026-W21": {
            "weeks": [
                {
                    "week": "2026-W21",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "r21", "name": "A21"}],
                },
            ],
            "nextWeek": None,  # end of history
        },
    }

    async def fake_api_get(path: str, params=None, extra_headers=None):
        requests.append({"path": path, "params": params})
        # Force the other history endpoints to lose so past-deliveries wins.
        if path != "/gw/my-deliveries/past-deliveries":
            raise HelloFreshError("unavailable")
        return DummyResponse()

    async def fake_response_json(_response):
        cursor = requests[-1]["params"].get("from")  # type: ignore[union-attr]
        return pages[cursor]

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks = loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))

    week_ids = sorted(week.week_id for week in weeks)
    assert week_ids == ["2026-W21", "2026-W22", "2026-W23", "2026-W24", "2026-W25"]
    # The cursor was followed: requests with from=2026-W23 and from=2026-W21 were issued.
    cursors = [
        r["params"].get("from")  # type: ignore[union-attr]
        for r in requests
        if r["path"] == "/gw/my-deliveries/past-deliveries"
    ]
    assert "2026-W23" in cursors
    assert "2026-W21" in cursors


def test_paused_week_has_no_selected_meals() -> None:
    """A PAUSED week's auto-fill picks are phantom — no meal may show as selected.

    A future/undated paused week keeps its catalog for browsing (the customer could un-pause);
    is_selected and meals_selected are cleared. A PAST paused/skipped week never shipped and
    can't be edited, so its catalog (which can be the whole selectable menu) is dropped entirely
    — it must show an empty meal list, not a flood.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    paused = HelloFreshWeek(
        week_id="2024-W24",
        display_name="Paused Week",
        subscription_id="1000001",
        status="PAUSED",
        meals_selected=3,
        recipes=[
            HelloFreshRecipe(recipe_id="a", name="Auto A", is_selected=True, selected_quantity=1),
            HelloFreshRecipe(recipe_id="b", name="Auto B", is_selected=True, selected_quantity=1),
            HelloFreshRecipe(recipe_id="c", name="Browse C", is_selected=False),
        ],
    )
    past_paused = HelloFreshWeek(
        week_id="2026-W20",
        display_name="Past Paused Week",
        subscription_id="1000001",
        status="PAUSED",
        delivery_date=local_today() - timedelta(days=30),
        meals_selected=0,
        recipes=[HelloFreshRecipe(recipe_id=f"cat-{i}", name=f"Catalog {i}") for i in range(50)],
    )
    past_skipped = HelloFreshWeek(
        week_id="2026-W21",
        display_name="Past Skipped Week",
        subscription_id="1000001",
        status="DELIVERED",
        is_skipped=True,
        delivery_date=local_today() - timedelta(days=23),
        recipes=[HelloFreshRecipe(recipe_id=f"s-{i}", name=f"Skipped {i}") for i in range(40)],
    )
    active = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Active Week",
        subscription_id="1000001",
        status="RUNNING",
        meals_selected=1,
        recipes=[HelloFreshRecipe(recipe_id="x", name="Chosen", is_selected=True)],
    )

    client._clear_paused_week_selection([paused, past_paused, past_skipped, active])

    # Undated paused: catalog intact, nothing selected.
    assert [r.name for r in paused.recipes] == ["Auto A", "Auto B", "Browse C"]
    assert not any(r.is_selected for r in paused.recipes)
    assert all(r.selected_quantity is None for r in paused.recipes)
    assert paused.meals_selected == 0
    # Past paused / skipped: recipes dropped entirely, count zeroed.
    assert past_paused.recipes == []
    assert past_paused.meals_selected == 0
    assert past_skipped.recipes == []
    assert past_skipped.meals_selected == 0
    # Active week untouched.
    assert active.recipes[0].is_selected is True
    assert active.meals_selected == 1


def test_history_range_covers_a_full_year_past_the_boundary() -> None:
    """A ~year lookback must include the week from ~12 months ago, not stop one short.

    Regression: a plain 52-week lookback lands 364 days back, so the ~370-days-ago week fell
    outside the range and get_weeks returned [] for it. A user who wants a full year sets ~56
    weeks; that must reach at least 53 weeks back so the boundary box stays browsable.
    """
    from datetime import timedelta

    client = HelloFreshClient(session=None, history_weeks=56)  # type: ignore[arg-type]
    range_ = client._build_delivery_history_range()
    # The integration gates delivery dates with LOCAL today (they are local-market
    # calendar dates); expectations must match or they diverge near midnight UTC.
    today = local_today()
    # The week from 53 weeks ago (comfortably "a year back") must be at/after range_start.
    boundary = today - timedelta(weeks=53)
    boundary_iso = boundary.isocalendar()
    boundary_week = f"{boundary_iso.year}-W{boundary_iso.week:02d}"

    key = HelloFreshClient._iso_week_sort_key
    assert key(range_["range_start"]) <= key(boundary_week)


def test_history_range_honors_configured_lookback() -> None:
    """A custom history_weeks shrinks the fetch window; default falls back to the class default."""
    from datetime import timedelta

    short = HelloFreshClient(session=None, history_weeks=8)  # type: ignore[arg-type]
    default = HelloFreshClient(session=None)  # type: ignore[arg-type]
    key = HelloFreshClient._iso_week_sort_key
    # The integration gates delivery dates with LOCAL today (they are local-market
    # calendar dates); expectations must match or they diverge near midnight UTC.
    today = local_today()

    short_start = short._build_delivery_history_range()["range_start"]
    default_start = default._build_delivery_history_range()["range_start"]

    # 8-week window starts later (more recent) than the ~56-week default.
    assert key(short_start) > key(default_start)
    # And it lands right around 8 weeks back.
    expected = today - timedelta(weeks=8)
    expected_iso = expected.isocalendar()
    assert short_start == f"{expected_iso.year}-W{expected_iso.week:02d}"


def test_history_range_reaches_far_enough_into_the_future() -> None:
    """The future bound must reach past HelloFresh's menu-publish horizon so no upcoming week
    with a published menu is clipped (regression: a fixed 6-week reach dropped the last weeks)."""
    from datetime import timedelta

    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    range_end = client._build_delivery_history_range()["range_end"]
    # The integration gates delivery dates with LOCAL today (they are local-market
    # calendar dates); expectations must match or they diverge near midnight UTC.
    today = local_today()
    key = HelloFreshClient._iso_week_sort_key
    # A box 8 weeks out (within HelloFresh's typical publish window) must be at/before range_end.
    eight_out = today + timedelta(weeks=8)
    eight_iso = eight_out.isocalendar()
    assert key(range_end) >= key(f"{eight_iso.year}-W{eight_iso.week:02d}")


def test_iso_week_sort_key_orders_across_year_boundary() -> None:
    """ISO week ordering must be chronological, not lexical, across a year change."""
    key = HelloFreshClient._iso_week_sort_key
    assert key("2026-W01") > key("2025-W52")  # later in time despite smaller string
    assert key("2025-W24") < key("2025-W25")
    assert key("not-a-week") == (9999, 99)  # unparseable sorts last (never trips floor)


def test_past_delivery_history_prefers_recipe_bearing_endpoint() -> None:
    """A metadata-only history endpoint must not win over one carrying delivered recipes.

    The ranged ``/gw/api/customers/me/deliveries`` endpoint returns past weeks as shells with
    no recipe list. If it wins, every past week is left without its delivered meals and the
    dashboard shows the wrong selection for old weeks. ``/gw/my-deliveries/past-deliveries``
    carries the real delivered recipes and must be preferred even when the ranged endpoint
    answers first.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        status = 200

    requests: list[str] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        requests.append(path)
        if path == "/gw/customer-complaints/users/me/deliveries":
            raise HelloFreshError("unavailable")
        return DummyResponse()

    async def fake_response_json(_response):
        path = requests[-1]
        if path == "/gw/api/customers/me/deliveries":
            # Ranged endpoint: real weeks, but metadata-only (no recipes).
            return {
                "items": [
                    {"id": "2026-W07", "deliveryDate": "2026-02-09T12:00:00-0800"},
                    {"id": "2026-W06", "deliveryDate": "2026-02-02T12:00:00-0800"},
                ]
            }
        # past-deliveries: the same weeks WITH delivered recipes.
        return {
            "weeks": [
                {
                    "week": "2026-W07",
                    "subscriptionId": "sub-1",
                    "meals": [{"id": "delivered-7", "name": "Real Delivered Meal"}],
                },
            ],
            "nextWeek": None,
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks = loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))

    # The recipe-bearing past-deliveries result wins despite the ranged endpoint answering.
    assert any(week.recipes for week in weeks)
    assert {r.name for w in weeks for r in w.recipes} == {"Real Delivered Meal"}
    assert "/gw/my-deliveries/past-deliveries" in requests


def test_past_deliveries_overwrites_customer_complaints_recipes() -> None:
    """The comprehensive past-deliveries endpoint wins over customer-complaints per week.

    Regression (W26/W27, "no images"): ``/gw/customer-complaints/...`` returns the last couple of
    delivered weeks but its recipes are IMAGE-LESS (and carry a menu-style index). It runs first
    and all history weeks share source="past_deliveries", so the old "don't overwrite" guard let
    it block the authoritative ``/gw/my-deliveries/past-deliveries`` (which carries images) from
    replacing those weeks. The image-bearing endpoint must win.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    class DummyResponse:
        status = 200

    requests: list[str] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        requests.append(path)
        return DummyResponse()

    async def fake_response_json(_response):
        path = requests[-1]
        if path == "/gw/customer-complaints/users/me/deliveries":
            # Runs FIRST; recipes have an index but NO image.
            return {
                "weeks": [
                    {
                        "week": "2026-W26",
                        "subscriptionId": "sub-1",
                        "meals": [{"id": "meal-a", "name": "Cantina Fajitas", "index": 11}],
                    },
                ],
            }
        if path == "/gw/api/customers/me/deliveries":
            return {"items": []}
        # past-deliveries: the SAME week WITH images (and no menu index).
        return {
            "weeks": [
                {
                    "week": "2026-W26",
                    "subscriptionId": "sub-1",
                    "meals": [
                        {"id": "meal-a", "name": "Cantina Fajitas", "image": "https://img/a.jpg"},
                    ],
                },
            ],
            "nextWeek": None,
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks = loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))

    w26 = next(w for w in weeks if w.week_id == "2026-W26")
    # The image-bearing past-deliveries version won over the image-less customer-complaints one.
    assert w26.recipes[0].image_url == "https://img/a.jpg"
    assert w26.recipes[0].course_index is None


def test_account_menu_data_uses_authenticated_delivery_menu_endpoint() -> None:
    """The live delivery menu endpoint should be used when week metadata is available."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "preset": "chefschoice",
            "shippingAddress": {"postcode": "01103"},
            "product": {"sku": "US-CBU-3-2-0"},
            "productType": {"specs": {"size": 2}},
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )
    account_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15 - Jun 21",
        subscription_id="1000001",
        meals_required=3,
        meals_selected=1,
        raw={
            "deliveryOption": {"handle": "US-1-0800-2000"},
            "product": {"handle": "US-CBU-3-2-0"},
        },
    )

    class DummyResponse:
        """Minimal response object."""

        status = 200

    requests: list[dict[str, object | None]] = []

    async def fake_api_get(path: str, params=None):
        requests.append({"path": path, "params": params})
        if path == "/gw/v1/profile/me/unified-preferences":
            return DummyResponse()
        if path != "/gw/my-deliveries/menu":
            raise HelloFreshError("unexpected endpoint")
        return DummyResponse()

    async def fake_response_json(_response):
        if requests[-1]["path"] == "/gw/v1/profile/me/unified-preferences":
            # planPreference is read from the dedicated unified-preferences endpoint
            # (unifiedPreferences.plans[customerPlanId]) — the canonical current source.
            return {"unifiedPreferences": {"plans": {"plan-123": {"planPreference": "quick"}}}}
        return {
            "id": "menu-id",
            "week": "2026-W25",
            "meals": [
                {
                    "index": 13,
                    "selection": {"limit": 2},
                    "recipe": {
                        "id": "recipe-1",
                        "name": "Honey Garlic Shrimp Po'Boys",
                        "headline": "Sweet, savory, and crunchy",
                    },
                }
            ],
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(
        client._async_get_account_menu_data([subscription], [account_week])
    )

    assert result is not None
    assert requests[0]["path"] == "/gw/v1/profile/me/unified-preferences"
    assert requests[1]["path"] == "/gw/my-deliveries/menu"
    assert requests[1]["params"] == {
        "customerPlanId": "plan-123",
        "delivery-option": "US-1-0800-2000",
        "exclude": "",
        "exclude-feedback": "true",
        "include-filters": "true",
        "include-future-feedback": "false",
        "locale": "en-US",
        "postcode": "01103",
        "preference": "quick",
        "product-sku": "US-CBU-3-2-0",
        "servings": "2",
        "subscription": "1000001",
        "week": "2026-W25",
    }
    weeks = _menu_weeks(result)
    assert len(weeks) == 1
    assert weeks[0].display_name == "Jun 15 - Jun 21"
    assert weeks[0].recipes[0].name == "Honey Garlic Shrimp Po'Boys"
    assert weeks[0].recipes[0].is_selected is False


async def _routes_not_found(path, params=None, extra_headers=None):
    """A GET to a route HelloFresh doesn't have: 404, as the real request raises it."""
    raise HelloFreshError(f"HelloFresh request failed for {path}: HTTP 404", status=404)


def test_account_menu_data_skips_menu_fetch_for_weeks_past_grace_window() -> None:
    """A past week older than the grace window must not trigger a (wasted) menu fetch.

    Its recipes are unconditionally replaced by the delivered-only set later, so downloading
    its menu is pure waste; only current/future/in-grace weeks should hit /gw/my-deliveries/menu.
    """
    from datetime import timedelta

    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "shippingAddress": {"postcode": "01103"},
            "product": {"sku": "US-CBU-3-2-0"},
            "productType": {"specs": {"size": 2}},
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )
    # The integration gates delivery dates with LOCAL today (they are local-market
    # calendar dates); expectations must match or they diverge near midnight UTC.
    today = local_today()
    # menu_grace_weeks default is 2; a week delivered 10 weeks ago is well past the floor.
    old_week = HelloFreshWeek(
        week_id="2026-old",
        display_name="Old",
        subscription_id="1000001",
        delivery_date=today - timedelta(weeks=10),
        raw={"deliveryOption": {"handle": "US-1-0800-2000"}},
    )
    # A future week must still be fetched.
    future_week = HelloFreshWeek(
        week_id="2026-future",
        display_name="Future",
        subscription_id="1000001",
        delivery_date=today + timedelta(weeks=1),
        raw={"deliveryOption": {"handle": "US-1-0800-2000"}},
    )

    fetched_weeks: list[str] = []

    async def fake_fetch(subscription, account_week):  # noqa: ARG001
        fetched_weeks.append(account_week.week_id)
        return []

    client._async_get_delivery_menu_week_data = fake_fetch  # type: ignore[method-assign]
    # With no week menu, the stage probes its fallback routes: none of them exists here.
    client._async_api_get = _routes_not_found  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_get_account_menu_data([subscription], [old_week, future_week])
    )

    assert "2026-future" in fetched_weeks
    assert "2026-old" not in fetched_weeks


@pytest.mark.parametrize(
    ("latest", "expected"),
    [
        # Weeks after the last published menu are skipped; the latest week itself is fetched.
        ("2026-W33", ["2026-W32", "2026-W33"]),
        # The comparison is (year, week), so a new year's weeks sort after December's.
        ("2026-W52", ["2026-W32", "2026-W33", "2026-W34", "2026-W52"]),
        # Without a readable value every week is fetched, as before.
        (None, ["2026-W32", "2026-W33", "2026-W34", "2026-W52", "2027-W01"]),
        ("not-a-week", ["2026-W32", "2026-W33", "2026-W34", "2026-W52", "2027-W01"]),
    ],
)
def test_account_menu_data_skips_weeks_without_a_published_menu(latest, expected) -> None:
    """No menu request for a week after the subscription's ``weekWithLatestMenu``.

    HelloFresh answers those with 404 NOT_FOUND; a diagnostics export showed the two furthest
    weeks failing on every poll. HelloFresh's Android app skips them the same way.
    """
    from datetime import timedelta

    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    raw = {"customerPlanId": "plan-123"}
    if latest is not None:
        raw["weekWithLatestMenu"] = latest
    subscription = HelloFreshSubscription(subscription_id="1000001", raw=raw)
    today = local_today()
    weeks = [
        HelloFreshWeek(
            week_id=week_id,
            display_name=week_id,
            subscription_id="1000001",
            delivery_date=today + timedelta(weeks=offset),
        )
        for offset, week_id in enumerate(
            ["2026-W32", "2026-W33", "2026-W34", "2026-W52", "2027-W01"], start=1
        )
    ]
    fetched: list[str] = []

    async def fake_fetch(subscription, account_week):  # noqa: ARG001
        fetched.append(account_week.week_id)
        return []

    client._async_get_delivery_menu_week_data = fake_fetch  # type: ignore[method-assign]
    # With no week menu, the stage probes its fallback routes: none of them exists here.
    client._async_api_get = _routes_not_found  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_get_account_menu_data([subscription], weeks))

    assert fetched == expected
    skipped = [
        attempt["week_id"]
        for attempt in client._debug_trace.get("menu_attempts", [])
        if attempt.get("skipped") == "menu_not_published"
    ]
    assert skipped == [week.week_id for week in weeks if week.week_id not in expected]


def test_past_delivery_purchased_addons_become_market_items() -> None:
    """A shipped week's lowercase ``addons`` array must become its market items.

    HAR-verified shape: past-deliveries reports what was BOUGHT as a flat ``addons`` list with no
    index/quantity/price/groupType — distinct from the browsable ``addOns`` catalog. Beyond the
    menu-grace window it is the only record of Market activity, so failing to parse it left every
    older week with an empty catalog and dropped it from the Market card.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001", account_id="a", locale="en-US", servings=2, raw={}
    )
    payload = {
        "weeks": [
            {
                "week": "2026-W25",
                "meals": [{"id": "meal-1", "name": "Cantina Steak"}],
                "addons": [
                    {
                        "id": "69fb4b89fd1622233825d098",
                        "name": "Pork & Shiitake Gyoza",
                        "headline": "Get ready to catch fillings! | 2-3 Servings",
                        "image": "https://img.hellofresh.com/gyoza.jpeg",
                        "category": "Pork",
                        "tags": [{"name": "Ready to Heat", "type": "addon-rth"}],
                        "nutrition": {"calories": 200},
                    },
                    {
                        "id": "6865744e9a91734697582de7",
                        "name": "Steelhead Trout",
                        "headline": "Reel-y tasty | 10 oz | 2 Servings",
                        "image": "https://img.hellofresh.com/trout.jpeg",
                        "category": "Seafood",
                    },
                ],
            }
        ]
    }

    weeks = client._normalize_past_delivery_payload(payload, [subscription])
    assert len(weeks) == 1
    items = weeks[0].market_items
    assert [item.name for item in items] == ["Pork & Shiitake Gyoza", "Steelhead Trout"]
    # History records no count; a listed add-on is one unit and is by definition selected.
    assert all(item.is_selected and item.selected_quantity == 1 for item in items)
    assert items[0].category == "Pork"
    assert items[0].image_url == "https://img.hellofresh.com/gyoza.jpeg"
    # No index: it is the cart selection unit and must never be fabricated for a past week.
    assert all(item.index is None for item in items)
    # No groupType in history — the card renders these ungrouped rather than inventing a shelf.
    assert all(item.group_type is None for item in items)
    # The add-ons must NOT leak into the meal list.
    assert [r.name for r in weeks[0].recipes] == ["Cantina Steak"]


def test_merge_past_delivery_market_items_onto_account_weeks() -> None:
    """Purchased add-ons land on the matching PAST account week, never a current/future one."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    today = local_today()

    past_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15",
        subscription_id="1000001",
        source="past_deliveries",
        market_items=[
            HelloFreshMarketItem(item_id="a-1", name="Pork & Shiitake Gyoza", is_selected=True),
        ],
    )
    # A bare shell, which is what the ranged deliveries endpoint returns for history.
    old_account_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15",
        subscription_id="1000001",
        delivery_date=today - timedelta(weeks=9),
    )
    client._merge_past_delivery_market_items(
        account_weeks=[old_account_week], past_delivery_weeks=[past_week]
    )
    assert [i.name for i in old_account_week.market_items] == ["Pork & Shiitake Gyoza"]

    # The current week keeps its live catalog: replacing it would strip the ability to order.
    current = HelloFreshWeek(
        week_id="2026-W25",
        display_name="This week",
        subscription_id="1000001",
        delivery_date=today,
        market_items=[HelloFreshMarketItem(item_id="cat-1", name="Catalog Item", index=3)],
    )
    client._merge_past_delivery_market_items(
        account_weeks=[current], past_delivery_weeks=[past_week]
    )
    assert [i.name for i in current.market_items] == ["Catalog Item"]


def test_purchased_market_items_skip_malformed_and_duplicate_entries() -> None:
    """Malformed/nameless/duplicate ``addons`` entries are dropped, not rendered as blank tiles."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    items = client._build_purchased_market_items(
        {
            "addons": [
                "not-a-dict",  # wrong type entirely
                {"id": "x-1"},  # no name — nothing to show
                {"id": "a-1", "name": "Gyoza"},
                {"id": "a-1", "name": "Gyoza (dupe)"},  # same id: keep only the first
            ]
        }
    )
    assert [item.name for item in items] == ["Gyoza"]

    # A week with no ``addons`` key, or a non-list value, yields nothing rather than raising.
    assert client._build_purchased_market_items({}) == []
    assert client._build_purchased_market_items({"addons": {"not": "a list"}}) == []


def test_market_items_never_cross_subscriptions() -> None:
    """Two subscriptions sharing an ISO week must not inherit each other's purchases.

    The id-only fallback exists for payloads that omit a subscription id on one side; when BOTH
    sides carry ids that differ, matching on week id alone would stamp another box's add-ons
    onto this week.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    past_date = local_today() - timedelta(weeks=9)

    other_sub_history = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15",
        subscription_id="OTHER-SUB",
        source="past_deliveries",
        market_items=[HelloFreshMarketItem(item_id="a-1", name="Someone Else's Gyoza")],
    )
    mine = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15",
        subscription_id="1000001",
        delivery_date=past_date,
    )
    client._merge_past_delivery_market_items(
        account_weeks=[mine], past_delivery_weeks=[other_sub_history]
    )
    assert mine.market_items == []

    # But when the history side omits its subscription id, the id-only fallback DOES apply.
    unattributed = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15",
        subscription_id=None,
        source="past_deliveries",
        market_items=[HelloFreshMarketItem(item_id="a-1", name="Pork & Shiitake Gyoza")],
    )
    client._merge_past_delivery_market_items(
        account_weeks=[mine], past_delivery_weeks=[unattributed]
    )
    assert [i.name for i in mine.market_items] == ["Pork & Shiitake Gyoza"]


def test_past_delivery_addons_do_not_leak_into_meal_list_without_catalog() -> None:
    """An old week's add-ons stay out of My Menu even when no ``addOns`` catalog survives.

    _delivered_meals_only used to identify add-ons only via the week's catalog, which is gone
    past the grace window — so a bought add-on would have shown up as a delivered meal.

    The account week starts as the client finds it: a bare shell with no Market items, since
    the purchased list is only merged onto it AFTER the meals. The history week's own add-ons
    are what identifies them, and the meal count follows the filtered list.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    gyoza = "69fb4b89fd1622233825d098"
    account_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15",
        subscription_id="1000001",
        delivery_date=local_today() - timedelta(weeks=9),
        raw={},
    )
    past_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="2026-W25",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=3,
        recipes=[
            HelloFreshRecipe(recipe_id="meal-1", name="Cantina Steak"),
            HelloFreshRecipe(recipe_id="meal-2", name="Chicken"),
            HelloFreshRecipe(recipe_id=gyoza, name="Pork & Shiitake Gyoza"),
        ],
        market_items=[
            HelloFreshMarketItem(item_id=gyoza, name="Pork & Shiitake Gyoza", recipe_id=gyoza)
        ],
    )
    assert [r.name for r in client._delivered_meals_only(account_week, past_week)] == [
        "Cantina Steak",
        "Chicken",
    ]

    # The client's order: meals first, then the Market.
    client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[account_week], past_delivery_weeks=[past_week]
    )
    client._merge_past_delivery_market_items(
        account_weeks=[account_week], past_delivery_weeks=[past_week]
    )
    assert [r.name for r in account_week.recipes] == ["Cantina Steak", "Chicken"]
    assert account_week.meals_selected == 2
    assert [i.name for i in account_week.market_items] == ["Pork & Shiitake Gyoza"]


def test_past_delivery_pagination_cap_covers_max_history_weeks() -> None:
    """The page cap must scale with history_weeks, not stop short of the 104-week maximum."""
    from custom_components.hellofresh.const import MAX_HISTORY_WEEKS

    client = HelloFreshClient(session=None, history_weeks=MAX_HISTORY_WEEKS)  # type: ignore[arg-type]
    max_pages = max(20, (client._history_weeks // 2) + 10)
    # Pages have held ~4 weeks; even at a conservative 2 weeks/page the cap must clear the floor.
    assert max_pages * 2 >= MAX_HISTORY_WEEKS + 2


def test_delivery_menu_rejects_substitute_menu_for_mismatched_week() -> None:
    """A menu payload for a different week than requested must not be stamped onto the week.

    The planning-menu endpoint does not serve real history; for a past week it can return a
    nearest/current menu. Labeling those recipes with the requested past week shows the wrong
    meals, so a ``week`` mismatch is rejected and no recipes are attached.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "preset": "quick",
            "shippingAddress": {"postcode": "01103"},
            "product": {"sku": "US-CBU-3-2-0"},
            "productType": {"specs": {"size": 2}},
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )
    account_week = HelloFreshWeek(
        week_id="2026-W07",  # a past week
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        meals_required=3,
        raw={
            "deliveryOption": {"handle": "US-1-0800-2000"},
            "product": {"handle": "US-CBU-3-2-0"},
        },
    )

    class DummyResponse:
        status = 200

    async def fake_api_get(path: str, params=None):
        if path == "/gw/api/subscriptions/1000001/product_options":
            raise HelloFreshError("not available")  # fall back to the subscription preset
        return DummyResponse()

    async def fake_response_json(_response):
        # The endpoint returns the CURRENT week's menu instead of the requested past week.
        return {
            "id": "menu-id",
            "week": "2026-W30",
            "meals": [
                {"index": 1, "recipe": {"id": "r-current", "name": "Current Week Dish"}},
            ],
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks = loop.run_until_complete(
        client._async_get_delivery_menu_week_data(subscription, account_week)
    )

    assert weeks == []


def test_merge_past_delivery_recipes_fills_recipe_free_account_weeks() -> None:
    """Delivered meals (past-deliveries) fill account weeks that lack their own recipes."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    # Past week: deliveries endpoint gave only metadata (no recipes).
    past_account_week = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        delivery_date=date(2026, 2, 13),
    )
    # Upcoming week already carries recipes from the live menu — must not be overwritten.
    upcoming_account_week = HelloFreshWeek(
        week_id="2026-W30",
        display_name="Jul 20 - Jul 26",
        subscription_id="1000001",
        recipes=[HelloFreshRecipe(recipe_id="live-1", name="Live Menu Dish")],
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=3,
        recipes=[
            HelloFreshRecipe(recipe_id="d-1", name="Delivered Pot Pie"),
            HelloFreshRecipe(recipe_id="d-2", name="Delivered Tacos"),
            HelloFreshRecipe(recipe_id="d-3", name="Delivered Pasta"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[past_account_week, upcoming_account_week],
        past_delivery_weeks=[delivered_week],
    )

    by_id = {week.week_id: week for week in merged}
    assert [r.name for r in by_id["2026-W07"].recipes] == [
        "Delivered Pot Pie",
        "Delivered Tacos",
        "Delivered Pasta",
    ]
    assert by_id["2026-W07"].meals_selected == 3
    # The upcoming week's live-menu recipes are preserved untouched.
    assert [r.name for r in by_id["2026-W30"].recipes] == ["Live Menu Dish"]


def test_merge_past_delivery_leaves_current_week_menu_intact() -> None:
    """A current/future week is never collapsed to delivered-only, even if past-deliveries lists it.

    Once a week's cutoff passes it can start reporting as "delivered" while it is still the
    current, editable week. Replacing its full browsable menu with just the delivered/selected
    meals would strip the customer's ability to see or change their options. Only weeks dated
    strictly before today get the delivered-only replacement.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    # The merge gates "past" on UTC (matching normalizers), so pin the boundary to UTC too.
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    # Current week: full menu catalog present, dated today (not past).
    current_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="This Week",
        subscription_id="1000001",
        delivery_date=today,
        recipes=[
            HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A"),
            HelloFreshRecipe(recipe_id="m-2", name="Menu Dish B"),
            HelloFreshRecipe(recipe_id="m-3", name="Menu Dish C"),
            HelloFreshRecipe(recipe_id="m-4", name="Menu Dish D"),
        ],
    )
    # past-deliveries also reports this week id (cutoff passed) with a smaller delivered set.
    delivered_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="This Week",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=2,
        recipes=[
            HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A"),
            HelloFreshRecipe(recipe_id="m-2", name="Menu Dish B"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[current_week],
        past_delivery_weeks=[delivered_week],
    )

    # Full menu is preserved; not collapsed to the 2 delivered meals.
    assert [r.name for r in merged[0].recipes] == [
        "Menu Dish A",
        "Menu Dish B",
        "Menu Dish C",
        "Menu Dish D",
    ]


def test_merge_past_delivery_clears_preselected_flag() -> None:
    """A delivered week is your real selection, so its meals_preselected flag is cleared.

    The menu's mealsPreselected flag for a long-past week is stale/default; once the week has
    delivery history, what shipped IS the user's selection, so the "Preselected" badge must not
    show. Applies whether or not the week already carries a browsable catalog.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    # Catalog already present (menu served the grid) and wrongly flagged preselected.
    week_with_catalog = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        delivery_date=date(2026, 2, 13),
        meals_preselected=True,
        recipes=[
            HelloFreshRecipe(recipe_id="d-1", name="Delivered One"),
            HelloFreshRecipe(recipe_id="other", name="Catalog Filler"),
        ],
    )
    # No catalog yet; recipes come straight from delivered history.
    week_without_catalog = HelloFreshWeek(
        week_id="2025-W40",
        display_name="Sep 28 - Oct 4",
        subscription_id="1000001",
        delivery_date=date(2025, 10, 1),
        meals_preselected=True,
    )
    delivered_a = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        source="past_deliveries",
        recipes=[HelloFreshRecipe(recipe_id="d-1", name="Delivered One")],
    )
    delivered_b = HelloFreshWeek(
        week_id="2025-W40",
        display_name="Sep 28 - Oct 4",
        subscription_id="1000001",
        source="past_deliveries",
        recipes=[HelloFreshRecipe(recipe_id="d-2", name="Delivered Two")],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[week_with_catalog, week_without_catalog],
        past_delivery_weeks=[delivered_a, delivered_b],
    )

    by_id = {week.week_id: week for week in merged}
    assert by_id["2026-W07"].meals_preselected is False
    assert by_id["2025-W40"].meals_preselected is False


def test_merge_past_delivery_shows_only_delivered_replacing_any_catalog() -> None:
    """A past week older than the grace window shows ONLY the delivered meals.

    Whatever the planning-menu endpoint attached is discarded for old history: beyond the
    menu grace window it can be a bloated multi-week aggregate, and there's no reliable way to
    tell that from a real per-week menu, so we never keep it. Past-deliveries (with images) is
    authoritative and replaces it. (Weeks inside the grace window instead keep their catalog
    with the delivered meals overlaid — see the grace-window tests.)
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    past_account_week = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        delivery_date=date(2026, 2, 13),
        meals_required=3,
        # A large attached catalog (e.g. the aggregate fallback) — must not survive.
        recipes=[
            HelloFreshRecipe(recipe_id=f"cat-{i}", name=f"Catalog {i}", course_index=i)
            for i in range(400)
        ],
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=3,
        recipes=[
            HelloFreshRecipe(recipe_id="d-1", name="Delivered A", image_url="https://img/a.jpg"),
            HelloFreshRecipe(recipe_id="d-2", name="Delivered B", image_url="https://img/b.jpg"),
            HelloFreshRecipe(recipe_id="d-3", name="Delivered C", image_url="https://img/c.jpg"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[past_account_week],
        past_delivery_weeks=[delivered_week],
    )

    week = merged[0]
    # Only the 3 delivered meals remain (catalog gone), all selected, all with images.
    assert [r.name for r in week.recipes] == ["Delivered A", "Delivered B", "Delivered C"]
    assert all(r.is_selected for r in week.recipes)
    assert all(r.image_url for r in week.recipes)
    assert week.meals_selected == 3


def test_merge_past_delivery_shows_delivered_only_without_menu_catalog() -> None:
    """An older past week with no menu catalog shows exactly the delivered meals.

    When the planning menu no longer serves the week (only the ~3 delivered meals are present,
    not a browsable grid), there's nothing to browse — show just what shipped, with images.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    # No menu catalog attached (account week has no recipes of its own).
    past_account_week = HelloFreshWeek(
        week_id="2025-W40",
        display_name="Sep 28 - Oct 4",
        subscription_id="1000001",
        delivery_date=date(2025, 10, 1),
        meals_required=3,
    )
    delivered_week = HelloFreshWeek(
        week_id="2025-W40",
        display_name="Sep 28 - Oct 4",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=3,
        recipes=[
            HelloFreshRecipe(recipe_id="d-1", name="Delivered A", image_url="https://img/a.jpg"),
            HelloFreshRecipe(recipe_id="d-2", name="Delivered B", image_url="https://img/b.jpg"),
            HelloFreshRecipe(recipe_id="d-3", name="Delivered C", image_url="https://img/c.jpg"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[past_account_week],
        past_delivery_weeks=[delivered_week],
    )

    week = merged[0]
    assert [r.name for r in week.recipes] == ["Delivered A", "Delivered B", "Delivered C"]
    assert all(r.is_selected for r in week.recipes)
    assert all(r.image_url for r in week.recipes)
    assert week.meals_selected == 3


def test_merge_past_delivery_grace_window_keeps_catalog_with_delivered_overlay() -> None:
    """A week delivered within the grace window keeps its full menu; delivered meals overlay it.

    HelloFresh still publishes the real menu for the immediately previous week, so instead of
    collapsing it to delivered-only, the browsable catalog is kept and the delivered history
    (the selection source of truth) is overlaid: the menu's own stale selection flags are
    cleared, catalog entries matching a delivered meal — by id, or by name when ids differ —
    are re-selected, and a delivered meal missing from the catalog is appended.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    recent_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Last Week",
        subscription_id="1000001",
        delivery_date=today - timedelta(days=3),
        meals_preselected=True,
        recipes=[
            # Stale menu flag: the menu marks a meal the customer never got (auto-fill view).
            HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A", is_selected=True, course_index=0),
            HelloFreshRecipe(recipe_id="m-2", name="Menu Dish B", course_index=1),
            HelloFreshRecipe(recipe_id="m-3", name="Menu Dish C", course_index=2),
            HelloFreshRecipe(recipe_id="m-4", name="Menu Dish D", course_index=3),
        ],
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Last Week",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=2,
        recipes=[
            # Matches m-2 by id; a doubled portion whose quantity must carry over.
            HelloFreshRecipe(recipe_id="m-2", name="Menu Dish B", selected_quantity=2),
            # Different id than the catalog's m-3 — must match by name instead.
            HelloFreshRecipe(recipe_id="hist-3", name="Menu Dish C"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[recent_week],
        past_delivery_weeks=[delivered_week],
    )

    week = merged[0]
    # Full catalog preserved (not collapsed to the 2 delivered meals).
    assert [r.name for r in week.recipes] == [
        "Menu Dish A",
        "Menu Dish B",
        "Menu Dish C",
        "Menu Dish D",
    ]
    # Exactly the delivered meals are selected; the menu's stale flag on A is cleared.
    assert [r.name for r in week.recipes if r.is_selected] == ["Menu Dish B", "Menu Dish C"]
    by_id = {r.recipe_id: r for r in week.recipes}
    assert by_id["m-2"].selected_quantity == 2
    # Portions, not dishes: the doubled B fills two of the box's meals, C the third.
    assert week.meals_selected == 3
    assert week.meals_preselected is False


def test_merge_past_delivery_grace_window_appends_unmatched_delivered_meal() -> None:
    """A delivered meal absent from the kept catalog is appended, selected — never hidden."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    recent_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Last Week",
        subscription_id="1000001",
        delivery_date=today - timedelta(days=2),
        recipes=[HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A", course_index=0)],
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Last Week",
        subscription_id="1000001",
        source="past_deliveries",
        recipes=[HelloFreshRecipe(recipe_id="hist-9", name="Off-Menu Special")],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[recent_week],
        past_delivery_weeks=[delivered_week],
    )

    week = merged[0]
    assert [r.name for r in week.recipes] == ["Menu Dish A", "Off-Menu Special"]
    assert [r.name for r in week.recipes if r.is_selected] == ["Off-Menu Special"]


def test_merge_past_delivery_grace_window_without_catalog_shows_delivered_only() -> None:
    """A recent week whose menu fetch yielded nothing falls back to delivered-only.

    The grace window only keeps a catalog that actually exists (the per-week menu fetch
    validated its week id). When the endpoint rejected/returned nothing, the week has no
    recipes of its own, so it gets the plain delivered-only fill — same as an old week.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    recent_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Last Week",
        subscription_id="1000001",
        delivery_date=today - timedelta(days=3),
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Last Week",
        subscription_id="1000001",
        source="past_deliveries",
        meals_selected=2,
        recipes=[
            HelloFreshRecipe(recipe_id="d-1", name="Delivered A"),
            HelloFreshRecipe(recipe_id="d-2", name="Delivered B"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[recent_week],
        past_delivery_weeks=[delivered_week],
    )

    week = merged[0]
    assert [r.name for r in week.recipes] == ["Delivered A", "Delivered B"]
    assert all(r.is_selected for r in week.recipes)


def test_merge_past_delivery_never_crosses_subscriptions() -> None:
    """Delivered meals from ANOTHER subscription's same-id week must not fill this week.

    With two subscriptions, one ISO week id maps to two different delivered menus; the
    id-only fallback used to stamp whichever was indexed last onto both weeks.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    account_week = HelloFreshWeek(
        week_id="2026-W20",
        display_name="Week",
        subscription_id="sub-1",
        delivery_date=local_today() - timedelta(weeks=10),
        recipes=[],
    )
    other_subs_week = HelloFreshWeek(
        week_id="2026-W20",
        display_name="Week",
        subscription_id="sub-2",
        source="past_deliveries",
        recipes=[HelloFreshRecipe(recipe_id="d-9", name="Other Household Dish")],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[account_week],
        past_delivery_weeks=[other_subs_week],
    )
    assert merged[0].recipes == []

    # The id-only fallback still applies when the delivered week carries no subscription id.
    unowned_week = HelloFreshWeek(
        week_id="2026-W20",
        display_name="Week",
        subscription_id=None,
        source="past_deliveries",
        recipes=[HelloFreshRecipe(recipe_id="d-1", name="Delivered A")],
    )
    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[account_week],
        past_delivery_weeks=[unowned_week],
    )
    assert [r.name for r in merged[0].recipes] == ["Delivered A"]


def test_merge_past_delivery_older_than_grace_replaces_catalog() -> None:
    """A week just OUTSIDE the grace window still collapses to delivered-only.

    Boundary check for the default grace window: one day past it, the attached catalog (which
    for old weeks can be an untrustworthy aggregate) is discarded in favor of what shipped.
    """
    from custom_components.hellofresh.const import DEFAULT_MENU_GRACE_WEEKS

    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    old_week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Older Week",
        subscription_id="1000001",
        delivery_date=today - timedelta(weeks=DEFAULT_MENU_GRACE_WEEKS, days=1),
        recipes=[
            HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A"),
            HelloFreshRecipe(recipe_id="m-2", name="Menu Dish B"),
            HelloFreshRecipe(recipe_id="m-3", name="Menu Dish C"),
        ],
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Older Week",
        subscription_id="1000001",
        source="past_deliveries",
        recipes=[HelloFreshRecipe(recipe_id="d-1", name="Delivered A")],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[old_week],
        past_delivery_weeks=[delivered_week],
    )

    week = merged[0]
    assert [r.name for r in week.recipes] == ["Delivered A"]
    assert week.recipes[0].is_selected is True


def test_menu_grace_weeks_option_is_honored() -> None:
    """The grace window follows the menu_grace_weeks option, not the built-in default.

    0 disables the grace entirely (yesterday's week collapses to delivered-only despite its
    catalog); a raised value keeps a week browsable that the 2-week default would collapse.
    None (option unset) falls back to DEFAULT_MENU_GRACE_WEEKS.
    """
    from custom_components.hellofresh.const import DEFAULT_MENU_GRACE_WEEKS

    today = local_today()  # matches the integration's LOCAL delivery-date gating

    def _week_pair(days_ago: int) -> tuple[HelloFreshWeek, HelloFreshWeek]:
        account_week = HelloFreshWeek(
            week_id="2026-W27",
            display_name="Week",
            subscription_id="1000001",
            delivery_date=today - timedelta(days=days_ago),
            recipes=[
                HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A"),
                HelloFreshRecipe(recipe_id="m-2", name="Menu Dish B"),
            ],
        )
        delivered_week = HelloFreshWeek(
            week_id="2026-W27",
            display_name="Week",
            subscription_id="1000001",
            source="past_deliveries",
            recipes=[HelloFreshRecipe(recipe_id="m-1", name="Menu Dish A")],
        )
        return account_week, delivered_week

    # Grace disabled: even yesterday's week is delivered-only.
    client = HelloFreshClient(session=None, menu_grace_weeks=0)  # type: ignore[arg-type]
    assert client.menu_grace_weeks == 0
    account_week, delivered_week = _week_pair(days_ago=1)
    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[account_week], past_delivery_weeks=[delivered_week]
    )
    assert [r.name for r in merged[0].recipes] == ["Menu Dish A"]

    # Raised window: a 16-day-old week (past the 2-week default) keeps its catalog.
    client = HelloFreshClient(session=None, menu_grace_weeks=3)  # type: ignore[arg-type]
    account_week, delivered_week = _week_pair(days_ago=16)
    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[account_week], past_delivery_weeks=[delivered_week]
    )
    assert [r.name for r in merged[0].recipes] == ["Menu Dish A", "Menu Dish B"]
    assert [r.name for r in merged[0].recipes if r.is_selected] == ["Menu Dish A"]

    # Unset option falls back to the default.
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    assert client.menu_grace_weeks == DEFAULT_MENU_GRACE_WEEKS


def test_paused_week_in_grace_window_keeps_catalog_unselected() -> None:
    """A paused/skipped week inside the grace window keeps its catalog, selection cleared.

    Mirrors the grace treatment of shipped weeks: the catalog is the real published menu, so
    it stays browsable; but nothing shipped, so no meal may show as selected. Weeks older than
    the grace window still drop their recipes entirely (covered by the phantom-selection test).
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    recent_skipped = HelloFreshWeek(
        week_id="2026-W27",
        display_name="Skipped Last Week",
        subscription_id="1000001",
        status="PAUSED",
        delivery_date=local_today() - timedelta(days=3),
        meals_selected=3,
        recipes=[
            HelloFreshRecipe(recipe_id="a", name="Auto A", is_selected=True, selected_quantity=1),
            HelloFreshRecipe(recipe_id="b", name="Browse B"),
        ],
    )

    client._clear_paused_week_selection([recent_skipped])

    assert [r.name for r in recent_skipped.recipes] == ["Auto A", "Browse B"]
    assert not any(r.is_selected for r in recent_skipped.recipes)
    assert recent_skipped.meals_selected == 0


def test_merge_past_delivery_does_not_leak_market_items_into_meals() -> None:
    """A delivered market add-on must not be appended to the meal list.

    Regression for market items showing up in the My Menu meal list: the delivered record
    includes ordered add-ons (appetizers/sides), but those belong to the Market view only. A
    delivered item that is a known market item for the week (from the week's addOns catalog) is
    recognised and skipped, never appended to recipes.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    account_week = HelloFreshWeek(
        week_id="2026-W24",
        display_name="Jun 8 - Jun 14",
        subscription_id="1000001",
        delivery_date=date(2026, 6, 10),
        recipes=[
            HelloFreshRecipe(recipe_id="meal-1", name="Meal One"),
            HelloFreshRecipe(recipe_id="meal-2", name="Meal Two"),
            HelloFreshRecipe(recipe_id="meal-3", name="Meal Three"),
        ],
        # The week's market catalog lives in raw.addOns (parsed by _build_market_items).
        raw={
            "addOns": {
                "groups": [
                    {
                        "type": "appetizer",
                        "addOns": [
                            {
                                "index": 17597,
                                "recipe": {
                                    "id": "market-1",
                                    "name": "Brie & Charcuterie Board",
                                },
                            },
                            {
                                "index": 10817,
                                "recipe": {
                                    "id": "market-2",
                                    "name": "Caramelized Onion & Feta Pastry Bites",
                                },
                            },
                        ],
                    }
                ]
            }
        },
    )
    delivered_week = HelloFreshWeek(
        week_id="2026-W24",
        display_name="Jun 8 - Jun 14",
        subscription_id="1000001",
        source="past_deliveries",
        recipes=[
            HelloFreshRecipe(recipe_id="meal-1", name="Meal One"),
            HelloFreshRecipe(recipe_id="meal-2", name="Meal Two"),
            HelloFreshRecipe(recipe_id="meal-3", name="Meal Three"),
            # Two market add-ons that were ALSO delivered.
            HelloFreshRecipe(recipe_id="market-1", name="Brie & Charcuterie Board"),
            HelloFreshRecipe(recipe_id="market-2", name="Caramelized Onion & Feta Pastry Bites"),
        ],
    )

    merged = client._merge_past_delivery_recipes_into_account_weeks(
        account_weeks=[account_week],
        past_delivery_weeks=[delivered_week],
    )

    names = [r.name for r in merged[0].recipes]
    assert "Brie & Charcuterie Board" not in names
    assert "Caramelized Onion & Feta Pastry Bites" not in names
    selected = {r.name for r in merged[0].recipes if r.is_selected}
    assert selected == {"Meal One", "Meal Two", "Meal Three"}


def test_delivery_menu_preference_falls_back_to_subscription_preset() -> None:
    """Missing preference data should not block the authenticated menu request (uses preset)."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "preset": "chefschoice",
            "shippingAddress": {"postcode": "01103"},
            "product": {"sku": "US-CBU-3-2-0"},
            "productType": {"specs": {"size": 2}},
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )
    account_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Jun 15 - Jun 21",
        subscription_id="1000001",
        raw={
            "deliveryOption": {"handle": "US-1-0800-2000"},
            "product": {"handle": "US-CBU-3-2-0"},
        },
    )

    class DummyResponse:
        """Minimal response object."""

        status = 200

    requests: list[dict[str, object | None]] = []

    async def fake_api_get(path: str, params=None):
        requests.append({"path": path, "params": params})
        # Both preference sources are unavailable, so the menu request must use the preset.
        if path in (
            "/gw/v1/profile/me/unified-preferences",
            "/gw/profile-service/v2/customers/me/profile",
        ):
            raise HelloFreshError("not available")
        return DummyResponse()

    async def fake_response_json(_response):
        return {"id": "menu-id", "week": "2026-W25", "meals": []}

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_get_delivery_menu_week_data(subscription, account_week))

    menu_request = next(r for r in requests if r["path"] == "/gw/my-deliveries/menu")
    assert menu_request["params"]["preference"] == "chefschoice"  # type: ignore[index]


def test_account_menu_candidate_detection_accepts_wrapped_recipe_collections() -> None:
    """Week candidate detection should keep wrapped recipe payloads reachable."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    raw_weeks = client._extract_menu_week_candidates(
        {
            "data": {
                "weeks": [
                    {
                        "id": "menu-sub-1",
                        "label": "Menu sub-1",
                        "entries": {"nodes": [{"id": "recipe-sub-1", "title": "Pasta"}]},
                    }
                ]
            }
        }
    )

    assert len(raw_weeks) == 1
    assert raw_weeks[0]["id"] == "menu-sub-1"


def test_account_data_does_not_flag_public_menu_fallback_when_delivery_weeks_have_recipes() -> None:
    """Structured delivery recipes should suppress the menu fallback warning."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        # Favorites would issue a cookbook request this test does not stub.
        enable_favorites=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        return None

    async def fake_get_public_menu_data():
        return {
            "weeks": [
                HelloFreshWeek(
                    week_id="public-current",
                    display_name="Public Menu",
                    recipes=[HelloFreshRecipe(recipe_id="public-1", name="Burger")],
                    source="public_menu",
                )
            ],
            "available_labels": ["Public Menu"],
        }

    async def fake_get_upcoming_deliveries(_subscription):
        return (
            [
                HelloFreshWeek(
                    week_id="week-1",
                    display_name="Week 1",
                    subscription_id="sub-1",
                    meals_required=3,
                    meals_selected=1,
                    recipes=[HelloFreshRecipe(recipe_id="recipe-1", name="Pasta")],
                )
            ],
            [],
        )

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_get_public_menu_data = fake_get_public_menu_data  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert result.capabilities.using_public_menu_fallback is False
    assert result.weeks[0].recipes[0].name == "Pasta"
    assert "Week 1" in result.available_menu_labels


def test_account_data_merges_authenticated_menu_catalog_into_delivery_week() -> None:
    """Authenticated delivery menu recipes should enrich the account week."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        # Favorites would issue a cookbook request this test does not stub.
        enable_favorites=False,
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_upcoming_deliveries(_subscription):
        return (
            [
                HelloFreshWeek(
                    week_id="2026-W25",
                    display_name="Week 25",
                    subscription_id="sub-1",
                    meals_required=3,
                    meals_selected=1,
                    recipes=[HelloFreshRecipe(recipe_id="recipe-1", name="Selected Pasta")],
                )
            ],
            [],
        )

    async def fake_get_account_menu_data(_subscriptions, weeks):
        assert weeks[0].week_id == "2026-W25"
        return {
            "weeks": [
                HelloFreshWeek(
                    week_id="2026-W25",
                    display_name="Week 25",
                    subscription_id="sub-1",
                    recipes=[
                        HelloFreshRecipe(
                            recipe_id="recipe-1", name="Selected Pasta", is_selected=False
                        ),
                        HelloFreshRecipe(recipe_id="recipe-2", name="Burger", is_selected=False),
                    ],
                    source="account_menu_api",
                )
            ],
            "available_labels": ["Week 25"],
        }

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert result.capabilities.supports_account_menu_api is True
    assert [recipe.name for recipe in result.weeks[0].recipes] == ["Selected Pasta", "Burger"]
    assert result.weeks[0].recipes[0].is_selected is True
    assert result.weeks[0].recipes[1].is_selected is False


def test_menu_week_id_prefers_iso_week_over_object_id() -> None:
    """menus-service items carry both an internal ``id`` and the ISO ``week``; use the week.

    Keying a menu week by its Mongo ``id`` made it never match the account week (keyed by ISO
    week) in the merge, so a week's catalog was mis-attached. The ISO ``week`` must win.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", meals_required=3)
    raw_weeks = [
        {
            "id": "69fd3eb97be32aa3369601a0",
            "week": "2026-W26",
            "courses": [
                {"index": 1, "recipe": {"id": "r-1", "name": "Dish One"}},
                {"index": 2, "recipe": {"id": "r-2", "name": "Dish Two"}},
            ],
        }
    ]

    weeks = client._normalize_menu_weeks(raw_weeks, subscription=subscription)

    assert len(weeks) == 1
    assert weeks[0].week_id == "2026-W26"


def test_merge_does_not_fabricate_selection_on_catalog_sized_account_week() -> None:
    """A catalog-sized account week must not have its whole catalog marked selected.

    When the account week holds a full browsable catalog (not just the chosen meals) and none
    are flagged selected, the merge must NOT fall back to "every recipe is selected" — that
    fabricated the wrong selection on past weeks. A genuine selection-sized list still projects.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    # Catalog-sized account week (same size as the menu week), nothing genuinely selected.
    catalog_account_week = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="c-1", name="A", is_selected=False),
            HelloFreshRecipe(recipe_id="c-2", name="B", is_selected=False),
            HelloFreshRecipe(recipe_id="c-3", name="C", is_selected=False),
        ],
    )
    menu_week = HelloFreshWeek(
        week_id="2026-W07",
        display_name="Feb 9 - Feb 15",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="c-1", name="A", is_selected=False),
            HelloFreshRecipe(recipe_id="c-2", name="B", is_selected=False),
            HelloFreshRecipe(recipe_id="c-3", name="C", is_selected=False),
        ],
        source="account_menu_api",
    )

    merged = client._merge_menu_weeks_into_account_weeks(
        account_weeks=[catalog_account_week],
        menu_weeks=[menu_week],
    )

    assert not any(r.is_selected for r in merged[0].recipes)


def test_merge_keeps_richest_menu_variant_per_week() -> None:
    """When a week arrives as several menu variants, the richest (most recipes) wins."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    account_week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="sub-1",
    )
    small_variant = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="sub-1",
        recipes=[HelloFreshRecipe(recipe_id="only-1", name="Solo")],
        source="account_menu_api",
    )
    full_catalog = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="sub-1",
        recipes=[HelloFreshRecipe(recipe_id=f"r-{i}", name=f"Dish {i}") for i in range(20)],
        source="account_menu_api",
    )

    # Small variant listed AFTER the full catalog — last-wins would have picked the small one.
    merged = client._merge_menu_weeks_into_account_weeks(
        account_weeks=[account_week],
        menu_weeks=[full_catalog, small_variant],
    )

    assert len(merged[0].recipes) == 20


def test_merge_preserves_menu_selection_when_account_week_has_no_recipes() -> None:
    """When the deliveries payload lists no recipes, the menu week's own selection wins.

    The live /gw/api/customers/me/deliveries payload returns counts but no recipe list, so
    account_week.recipes is empty; the per-recipe selection comes from /gw/my-deliveries/menu
    (each chosen meal has selection.quantity > 0). Regression guard: the merge previously
    recomputed is_selected from the empty account week and blanked every recipe.
    """
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    account_week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Classic Box",
        subscription_id="sub-1",
        meals_required=3,
        meals_selected=3,
        recipes=[],
    )
    menu_week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Classic Box",
        subscription_id="sub-1",
        source="account_menu_api",
        recipes=[
            HelloFreshRecipe(
                recipe_id="chosen-a", name="Fajitas", course_index=11, is_selected=True
            ),
            HelloFreshRecipe(
                recipe_id="not-chosen", name="Burger", course_index=12, is_selected=False
            ),
            HelloFreshRecipe(
                recipe_id="chosen-b", name="Ravioli", course_index=20, is_selected=True
            ),
        ],
    )

    merged = client._merge_menu_weeks_into_account_weeks(
        account_weeks=[account_week],
        menu_weeks=[menu_week],
    )

    selected = {recipe.recipe_id for recipe in merged[0].recipes if recipe.is_selected}
    assert selected == {"chosen-a", "chosen-b"}
    assert [recipe.course_index for recipe in merged[0].recipes] == [11, 12, 20]


def test_recipe_parses_variant_distinguishing_fields() -> None:
    """A menu meal's surcharge, badge, and protein should be parsed so variants are distinct.

    Same-named portion/premium variants are differentiated by the `charge` object, the
    recipe `label` badge, and nutrition (protein/calories) — all surfaced for the card.
    """
    client = HelloFreshClient(session=None, access_token="t")  # type: ignore[arg-type]
    raw_meal = {
        "index": 126,
        "charge": {"label": "+12.98/serving", "unitAmount": 1298, "reason": "premium"},
        "recipe": {
            "id": "r-126",
            "name": "Cantina Sirloin Steak Fajitas",
            "label": {"text": "Premium Picks"},
            "category": "Beef",
            "tags": [{"name": "double-protein"}, {"name": "Pork-free"}],
            "nutrition": {"calories": 1630, "protein": 80},
        },
    }
    recipe = client._recipe_from_raw_meal(raw_meal, default_selected=False)
    assert recipe.course_index == 126
    assert recipe.surcharge_label == "+12.98/serving"
    assert recipe.surcharge_cents == 1298
    assert recipe.badge == "Premium Picks"
    assert recipe.protein_g == 80
    assert recipe.calories_kcal == 1630
    assert "double-protein" in recipe.tags
    # The fields round-trip through serialization (the get_weeks / card data path).
    assert recipe.as_dict()["surcharge_label"] == "+12.98/serving"


def test_recipe_parses_variation_title_from_modularity() -> None:
    """Same-named variants get a human-readable modifier from the menu `modularity` block.

    HelloFresh lists portion/ingredient variants as separate meals sharing one name; the
    `modularity` array names how each differs ("2x Bacon", "Ground Turkey") via an `index`
    that equals the meal's own `index`. The base meal has no modifier.
    """
    client = HelloFreshClient(session=None, access_token="t")  # type: ignore[arg-type]
    titles = client._build_variation_titles(
        {
            "modularity": [
                {
                    "defaultCourseIndex": 350,
                    "variations": [
                        {"index": 351, "title": "2x Chicken Cutlets"},
                        {"index": 352, "title": "2x Bacon"},
                    ],
                    "addOns": [{"index": 16528, "title": "Pitas"}],
                }
            ]
        }
    )
    # `addOns` are Market cross-sells shown beside the dish, not variants of it.
    assert titles == {351: "2x Chicken Cutlets", 352: "2x Bacon"}

    base = client._recipe_from_raw_meal(
        {"index": 350, "recipe": {"id": "r0", "name": "Bourguignon"}},
        default_selected=False,
        variation_titles=titles,
    )
    variant = client._recipe_from_raw_meal(
        {"index": 352, "recipe": {"id": "r2", "name": "Bourguignon"}},
        default_selected=False,
        variation_titles=titles,
    )
    assert base.variation_title is None
    assert variant.variation_title == "2x Bacon"
    assert variant.as_dict()["variation_title"] == "2x Bacon"


def test_variation_group_clusters_variants_including_renamed_swaps() -> None:
    """Every meal in a variant group shares the base dish's index as its ``variation_group``.

    Regression (W33 "Air Fryer Sour Cream & Onion Salmon"): the group includes protein swaps
    that carry a DIFFERENT name (an "Icelandic Cod" variant). Grouping by name alone scatters
    those, so the card groups by ``variation_group`` — the modularity ``defaultCourseIndex`` —
    which all members (base + every variation) map to.
    """
    from custom_components.hellofresh.models import HelloFreshRecipe, HelloFreshWeek
    from custom_components.hellofresh.normalizers import HelloFreshPayloadNormalizer

    raw_week = {
        "modularity": [
            {
                "defaultCourseIndex": 68,
                "variations": [
                    {"index": 348, "title": "2x Salmon"},
                    {"index": 350, "title": "Asparagus"},
                    {"index": 351, "title": "Green Beans"},
                    {"index": 349, "title": "Icelandic Cod"},
                ],
            },
            # A lone dish with no variants must NOT get a group key.
            {"defaultCourseIndex": 500, "variations": []},
        ]
    }
    groups = HelloFreshPayloadNormalizer._modularity_maps(raw_week).groups
    assert groups == {68: 68, 348: 68, 350: 68, 351: 68, 349: 68}
    assert 500 not in groups

    week = HelloFreshWeek(
        week_id="2026-W33",
        display_name="Week 33",
        recipes=[
            HelloFreshRecipe(recipe_id="r68", name="Salmon", course_index=68),
            HelloFreshRecipe(recipe_id="r349", name="Cod", course_index=349),  # different name
            HelloFreshRecipe(recipe_id="r500", name="Standalone", course_index=500),
        ],
        raw=raw_week,
    )
    HelloFreshPayloadNormalizer()._apply_variation_titles([week])
    by_id = {r.recipe_id: r for r in week.recipes}
    # Salmon and the renamed Cod share the group key, so the card clusters them.
    assert by_id["r68"].variation_group == 68
    assert by_id["r349"].variation_group == 68
    # A standalone dish stays ungrouped.
    assert by_id["r500"].variation_group is None
    assert by_id["r349"].as_dict()["variation_group"] == 68


def _real_shaped_modularity() -> dict:
    """A W42-shaped `modularity` block (HAR 56): every meal has an entry, every entry has addOns.

    Options have entries of their own too (usually without variations), and here the option
    idx 161's own entry comes BEFORE its base's entry, as a list order the site doesn't promise.
    """
    cross_sells = [
        {"index": 10003, "title": "Garlic Bread"},
        {"index": 17662, "title": "Cookie Skillet"},
    ]
    return {
        "modularity": [
            {
                "defaultCourseIndex": 161,
                "noVariationsDefaultTitle": None,
                "variations": [],
                "addOns": cross_sells,
            },
            {
                "defaultCourseIndex": 1,
                "noVariationsDefaultTitle": "No Change",
                "addOns": cross_sells,
                "variations": [
                    {
                        "index": 164,
                        "title": "2x Broccoli",
                        "quantity": 2,
                        "ingredient": {
                            "name": "Broccoli",
                            "imageUrl": "https://d3hvwccx09j84u.cloudfront.net/200,200/ingredient/64b6-638c.png",
                        },
                    },
                    {
                        "index": 161,
                        "title": "2x Chicken Cutlets",
                        "ingredient": {
                            "imageURL": "https://d3hvwccx09j84u.cloudfront.net/200,200/ingredient/59c2-4f7e.png"
                        },
                    },
                    {
                        "index": 162,
                        "title": "Salmon",
                        "ingredient": {"imagePath": "/ingredient/68d5-f7e3.png"},
                    },
                ],
            },
            {
                "defaultCourseIndex": 500,
                "noVariationsDefaultTitle": None,
                "variations": [],
                "addOns": cross_sells,
            },
        ]
    }


def test_variation_groups_ignore_suggested_add_ons() -> None:
    """Regression: `addOns` made EVERY dish a "variant group" of itself plus its cross-sells.

    Real payloads give each dish Market cross-sells under `addOns` (never meals), so counting
    them as members turned standalone dishes into groups, and an option whose own entry came
    first in the list became the base of its own group instead of joining its dish.
    """
    from custom_components.hellofresh.normalizers import HelloFreshPayloadNormalizer

    groups = HelloFreshPayloadNormalizer._modularity_maps(_real_shaped_modularity()).groups
    assert groups == {1: 1, 164: 1, 161: 1, 162: 1}
    assert 500 not in groups and 10003 not in groups


def test_variation_options_follow_the_website_list() -> None:
    """Each option carries its place in the site's list and a loadable ingredient photo; the base
    dish carries the site's label for the unchanged version."""
    from custom_components.hellofresh.models import HelloFreshRecipe, HelloFreshWeek
    from custom_components.hellofresh.normalizers import HelloFreshPayloadNormalizer

    raw_week = _real_shaped_modularity()
    week = HelloFreshWeek(
        week_id="2026-W42",
        display_name="Week 42",
        recipes=[
            HelloFreshRecipe(
                recipe_id=f"r{idx}", name="Crunchy Hot Honey Chicken", course_index=idx
            )
            for idx in (1, 164, 161, 162, 500)
        ],
        raw=raw_week,
    )
    HelloFreshPayloadNormalizer()._apply_variation_titles([week])
    by_idx = {r.course_index: r.as_dict() for r in week.recipes}

    assert by_idx[1]["variation_default_title"] == "No Change"
    assert by_idx[1]["variation_order"] is None and by_idx[1]["variation_title"] is None
    assert [by_idx[i]["variation_order"] for i in (164, 161, 162)] == [0, 1, 2]
    assert by_idx[161]["variation_title"] == "2x Chicken Cutlets"
    # The retired CloudFront host answers 502; the same file loads from the working host.
    base = "https://img.hellofresh.com/f_auto,fl_lossy,q_auto,w_640/hellofresh_s3"
    assert by_idx[164]["variation_image_url"] == f"{base}/ingredient/64b6-638c.png"
    assert by_idx[161]["variation_image_url"] == f"{base}/ingredient/59c2-4f7e.png"
    assert by_idx[162]["variation_image_url"] == f"{base}/ingredient/68d5-f7e3.png"
    # A dish without options gets none of it.
    assert {
        k: by_idx[500][k] for k in ("variation_group", "variation_order", "variation_default_title")
    } == {
        "variation_group": None,
        "variation_order": None,
        "variation_default_title": None,
    }


def test_meatless_recipe_gets_veggie_preference_from_tag() -> None:
    """A meatless dish (no protein category) tagged Veggie/Vegan resolves preference to Veggie.

    Meat meals carry `category` = Poultry/Beef/Pork/Seafood, which drives the tile's color dot
    and label. Plant-based dishes have no protein category; without this fallback they'd render
    an unlabeled neutral dot with no signal that they're meatless.
    """
    client = HelloFreshClient(session=None, access_token="t")  # type: ignore[arg-type]

    veggie = client._recipe_from_raw_meal(
        {
            "index": 10,
            "recipe": {
                "id": "v1",
                "name": "Silky Sicilian Penne",
                "tags": ["pasta-noodles", "Veggie"],
            },
        },
        default_selected=False,
    )
    assert veggie.preference == "Veggie"
    assert veggie.as_dict()["preference"] == "Veggie"

    # A protein category still wins over the tag fallback.
    poultry = client._recipe_from_raw_meal(
        {
            "index": 11,
            "recipe": {
                "id": "p1",
                "name": "Chicken Bake",
                "category": "Poultry",
                "tags": ["High Protein"],
            },
        },
        default_selected=False,
    )
    assert poultry.preference == "Poultry"

    # A meat dish with no veggie tag keeps whatever category it has (here none).
    plain = client._recipe_from_raw_meal(
        {"index": 12, "recipe": {"id": "m1", "name": "Mystery Meal", "tags": ["Quick"]}},
        default_selected=False,
    )
    assert plain.preference is None


def test_account_data_collects_debug_trace_for_menu_and_delivery_attempts() -> None:
    """Debug trace should expose endpoint attempts for diagnostics."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        # Favorites would issue a cookbook request this test does not stub.
        enable_favorites=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        client._record_debug_attempt(  # type: ignore[attr-defined]
            "menu_attempts",
            {
                "subscription_id": "sub-1",
                "path": "/gw/my-menu",
                "status": 200,
                "payload_summary": {"top_level_keys": ["data"]},
                "recognized_week_count": 0,
            },
        )
        return None

    async def fake_get_public_menu_data():
        return {
            "weeks": [
                HelloFreshWeek(
                    week_id="public-current",
                    display_name="Public Menu",
                    recipes=[HelloFreshRecipe(recipe_id="public-1", name="Burger")],
                    source="public_menu",
                )
            ],
            "available_labels": ["Public Menu"],
        }

    async def fake_get_upcoming_deliveries(_subscription):
        client._record_debug_attempt(  # type: ignore[attr-defined]
            "delivery_attempts",
            {
                "subscription_id": "sub-1",
                "path": "/gw/my-deliveries/upcoming-deliveries",
                "status": 200,
                "payload_summary": {"top_level_keys": ["items"]},
                "recognized_week_count": 1,
            },
        )
        return (
            [
                HelloFreshWeek(
                    week_id="week-1",
                    display_name="Week 1",
                    subscription_id="sub-1",
                    meals_required=3,
                    meals_selected=1,
                    recipes=[HelloFreshRecipe(recipe_id="recipe-1", name="Pasta")],
                )
            ],
            [],
        )

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_get_public_menu_data = fake_get_public_menu_data  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert result.debug_trace["menu_attempts"][0]["path"] == "/gw/my-menu"
    assert result.debug_trace["delivery_attempts"][0]["recognized_week_count"] == 1


def test_account_data_enriches_order_price_from_cart_endpoint() -> None:
    """Cart pricing should override partial delivery totals when menu metadata is available."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        country="us",
        # The cookbook listing runs beside the menu stage; this test does not stub it.
        enable_favorites=False,
    )
    # The week must stay in the future so the cart-price path treats it as the next order
    # (``isFutureWeek=true``). ``week_id`` is just an opaque label echoed into ``hfWeek``.
    future_delivery = local_today() + timedelta(days=7)
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        meals_required=3,
        raw={
            "customerPlanId": "plan-123",
            "shippingAddress": {
                "address1": "100 Main St",
                "postcode": "01103",
                "region": "MA",
            },
        },
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_upcoming_deliveries(_subscription):
        return (
            [
                HelloFreshWeek(
                    week_id="2026-W25",
                    display_name="Week 25",
                    subscription_id="1000001",
                    delivery_date=future_delivery,
                    meals_required=3,
                    meals_selected=3,
                    raw={
                        "product": {
                            "handle": "US-CBU-3-2-0",
                            "price": 6594,
                        },
                        "deliveryOption": {"handle": "US-1-0800-2000"},
                    },
                )
            ],
            [
                HelloFreshOrder(
                    order_id="2026-W25",
                    week_id="2026-W25",
                    status="scheduled",
                    subscription_id="1000001",
                    delivery_date=future_delivery,
                    total_price=76.93,
                    currency="USD",
                )
            ],
        )

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        return {
            "weeks": [
                HelloFreshWeek(
                    week_id="2026-W25",
                    display_name="Week 25",
                    subscription_id="1000001",
                    source="account_menu_api",
                    raw={
                        "meals": [
                            {
                                "index": 68,
                                "selection": {"quantity": 1},
                                "charge": {"handle": "US-CHARGE-0-0-0"},
                                "recipe": {"id": "recipe-68", "name": "Meal 68"},
                            },
                            {
                                "index": 80,
                                "selection": {"quantity": 1},
                                "charge": {"handle": "US-CHARGE-0-0-0"},
                                "recipe": {"id": "recipe-80", "name": "Meal 80"},
                            },
                            {
                                "index": 55,
                                "selection": {"quantity": 1},
                                "charge": {"handle": "US-CHARGE-0-0-0"},
                                "recipe": {"id": "recipe-55", "name": "Meal 55"},
                            },
                        ]
                    },
                    recipes=[
                        HelloFreshRecipe(recipe_id="recipe-68", name="Meal 68", is_selected=False),
                        HelloFreshRecipe(recipe_id="recipe-80", name="Meal 80", is_selected=False),
                        HelloFreshRecipe(recipe_id="recipe-55", name="Meal 55", is_selected=False),
                    ],
                )
            ],
            "available_labels": ["Week 25"],
        }

    class DummyResponse:
        """Minimal response object."""

        status = 200

    pricing_requests: list[dict[str, object | None]] = []

    async def fake_api_request(
        method: str, path: str, params=None, json_payload=None, authenticated=True
    ):
        pricing_requests.append(
            {
                "method": method,
                "path": path,
                "params": params,
                "json_payload": json_payload,
            }
        )
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "grandTotal": 97.5,
            "subTotal": 96.5,
            "shippingAmount": 10.99,
            "discountAmount": 9.99,
            "currencyCode": "USD",
        }

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert result.next_order is not None
    assert result.next_order.total_price == 97.5
    assert result.next_order.currency == "USD"
    assert pricing_requests[0]["path"] == "/gw/v1/carts/2026-W25/price"
    assert pricing_requests[0]["params"] == {"isFutureWeek": "true"}
    assert pricing_requests[0]["json_payload"] == {
        "boxSize": 2,
        "isFirstOrder": False,
        "customerID": 20000001,
        "isRecurring": True,
        "subscriptionID": 1000001,
        "planID": "plan-123",
        "products": [
            {
                "handle": "US-CBU-3-2-0",
                "deliveryOption": "US-1-0800-2000",
                "hfWeek": "2026-W25",
                "unitPrice": 65.94,
            },
            {
                "boxSku": "US-CBU-3-2-0",
                "handle": "US-CHARGE-0-0-0",
                "hfWeek": "2026-W25",
                "quantityPerCourse": [
                    {"index": 68, "quantity": 1},
                    {"index": 80, "quantity": 1},
                    {"index": 55, "quantity": 1},
                ],
                "recipeIndexes": ["68", "80", "55"],
            },
        ],
        "shippingAddress": {
            "address1": "100 Main St",
            "postcode": "01103",
            "region": "MA",
        },
        "locale": "en-US",
        "country": "US",
    }


def test_account_data_backfills_next_selection_week_from_subscription_metadata() -> None:
    """Subscription next-delivery metadata should keep selection sensors usable."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        # Favorites would issue a cookbook request this test does not stub.
        enable_favorites=False,
    )
    # A FUTURE modifiable week — needs_selection (and thus next_selection_week) only considers
    # upcoming weeks, since a past box can't be changed.
    future = local_today() + timedelta(days=10)
    future_week = future.strftime("%G-W%V")
    future_iso = future.strftime("%Y-%m-%dT00:00:00-0700")
    # Cutoff still ahead: the week must count as editable/needing selection. A PAST cutoff
    # would (correctly) exclude it now that needs_selection is gated on editability.
    future_cutoff = (future - timedelta(days=5)).strftime("%Y-%m-%dT23:59:59-0700")
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        meals_required=3,
        raw={
            "id": "1000001",
            "isActive": True,
            "nextDelivery": future_iso,
            "nextDeliveryWeek": future_week,
            "nextModifiableDeliveryDate": future_iso,
            "nextModifiableDeliveryWeek": future_week,
            "nextCutoffDate": future_cutoff,
            "nextDeliveryOption": {
                "deliveryName": "Mondays: 8AM - 8PM",
                "type": "PLAN",
            },
            "productType": {
                "productName": "Classic - 3 meals per week for 2 people",
                "specs": {"meals": 3},
            },
        },
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_upcoming_deliveries(_subscription):
        return ([], [])

    async def fake_get_account_menu_data(_subscriptions, weeks):
        assert len(weeks) == 1
        assert weeks[0].week_id == future_week
        return {
            "weeks": [
                HelloFreshWeek(
                    week_id=future_week,
                    display_name="Upcoming Week",
                    subscription_id="1000001",
                    delivery_date=future,
                    meals_required=3,
                    meals_selected=1,
                    source="account_menu_api",
                    recipes=[
                        HelloFreshRecipe(recipe_id="recipe-1", name="Pasta", is_selected=True)
                    ],
                )
            ],
            "available_labels": ["Upcoming Week"],
        }

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert result.next_selection_week is not None
    assert result.next_selection_week.week_id == future_week
    assert result.next_selection_week.selection_deadline is not None
    assert result.next_selection_week.selection_progress == "1/3"
    assert result.next_selection_week.slot_label == "Mondays: 8AM - 8PM"


def test_account_data_derives_write_capabilities_from_allowed_actions() -> None:
    """Allowed action flags should be reflected in runtime capabilities."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
        # The cookbook listing runs beside the menu stage; this test does not stub it.
        enable_favorites=False,
    )
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US", meals_required=3)
    actionable_week = HelloFreshWeek(
        week_id="2026-W25",
        display_name="Week 25",
        subscription_id="sub-1",
        delivery_date=date(2026, 6, 15),
        meals_required=3,
        meals_selected=1,
        allowed_actions={
            "updateDeliveryAddress": True,
            "updateDeliveryWeekday": True,
            "pause": True,
            "oneOffChange": True,
            "updatePaymentMethod": True,
            "donate": False,
        },
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_boxes_received():
        return None

    async def fake_get_past_delivery_weeks(_subscriptions):
        return []

    async def fake_get_upcoming_deliveries(_subscription):
        return ([actionable_week], [])

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        return None

    async def fake_enrich_tracking(*_args, **_kwargs):
        return None

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_boxes_received = fake_get_boxes_received  # type: ignore[method-assign]
    client._async_get_past_delivery_weeks = fake_get_past_delivery_weeks  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_enrich_order_tracking = fake_enrich_tracking  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    capabilities = result.capabilities.as_dict()
    assert capabilities["supports_update_delivery_address"] is True
    assert capabilities["supports_update_delivery_weekday"] is True
    assert capabilities["supports_pause"] is True
    assert capabilities["supports_one_off_change"] is True
    assert capabilities["supports_update_payment_method"] is True
    assert capabilities["supports_donation"] is False


def test_account_data_enriches_tracking_from_scm_public_tracking_endpoint() -> None:
    """Orders with HelloFresh tracking links should be enriched from SCM tracking data."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
        # The cookbook listing runs beside the menu stage; this test does not stub it.
        enable_favorites=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
    )
    # Delivered today: tracking is looked up for boxes delivered in the last few days only.
    tracked_week = HelloFreshWeek(
        week_id="2026-W24",
        display_name="Week 24",
        subscription_id="1000001",
        delivery_date=local_today(),
        status="DELIVERED",
    )
    tracked_order = HelloFreshOrder(
        order_id="300000004",
        week_id="2026-W24",
        status="DELIVERED",
        subscription_id="1000001",
        delivery_date=local_today(),
        tracking_url="https://www.hellofresh.com/delivery-tracking/00000000-0000-4000-8000-f00000000001",
        tracking_number="DUS0000000000000001",
    )

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_upcoming_deliveries(_subscription):
        return ([tracked_week], [tracked_order])

    async def fake_get_account_menu_data(_subscriptions, _weeks):
        return None

    class DummyResponse:
        """Minimal response object."""

        status = 200

    tracking_requests: list[dict[str, object | None]] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        tracking_requests.append(
            {
                "path": path,
                "params": params,
                "extra_headers": extra_headers,
            }
        )
        return DummyResponse()

    async def fake_response_json(_response):
        return {
            "boxes": [
                {
                    "external_id": "H4182317000",
                    "carrier": "DDASH",
                    "delivery_date": "2026-06-08T12:00:00Z",
                    "tracking_code": "DUS0000000000000001",
                    "public_url": "https://www.doordash.com/orders/drive?trackingNumber=DUS0000000000000001",
                    "carrier_tracking_url": "https://www.doordash.com/orders/drive?trackingNumber=DUS0000000000000001",
                    "hf_tracking_url": "https://www.hellofresh.com/delivery-tracking/00000000-0000-4000-8000-f00000000001",
                    "internal_status": "delivered",
                    "last_status": {
                        "status": "delivered",
                        "internal_status": "delivered",
                    },
                }
            ]
        }

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_upcoming_deliveries = fake_get_upcoming_deliveries  # type: ignore[method-assign]
    client._async_get_account_menu_data = fake_get_account_menu_data  # type: ignore[method-assign]
    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_account_data())

    assert tracking_requests == [
        {
            "path": "/gw/scm/tracking-ids/track/public-id/00000000-0000-4000-8000-f00000000001",
            "params": {"country": "US", "locale": "en-US"},
            "extra_headers": {"x-requested-by": "shipping-and-tracking"},
        }
    ]
    assert result.tracked_order is not None
    assert result.tracked_order.tracking_number == "DUS0000000000000001"
    assert result.tracked_order.tracking_status == "delivered"
    assert result.tracked_order.carrier == "DoorDash"
    assert result.tracked_order.tracking_url == (
        "https://www.doordash.com/orders/drive?trackingNumber=DUS0000000000000001"
    )


class _MenuResponse:
    """A week-menu answer, for the read a cart write makes of its week before writing."""

    status = 200

    def __init__(self, payload: dict) -> None:
        self._payload = payload

    async def json(self, content_type=None):
        return self._payload


def _menu_from_week(week: HelloFreshWeek) -> dict:
    """The week's menu as HelloFresh would answer it, built from the test's week.

    The meals are the week's ``_menu_payload`` meals when it has them, else its recipes with
    their selection; the Market catalog is its market items with theirs.
    """
    meals = (week.raw.get("_menu_payload") or {}).get("meals")
    if meals is None:
        meals = [
            {
                "index": recipe.course_index,
                "recipe": {"id": recipe.recipe_id, "name": recipe.name},
                "selection": {
                    "quantity": (recipe.selected_quantity or 1) if recipe.is_selected else 0
                },
            }
            for recipe in week.recipes
            if recipe.course_index is not None
        ]
    groups: dict = {}
    for item in week.market_items:
        group = groups.setdefault(
            (item.group_type, item.sku),
            {"groupType": item.group_type, "sku": item.sku, "addOns": []},
        )
        selection = None
        if item.is_selected or item.preselected_quantity:
            selection = {
                "skipped": not item.is_selected,
                "oneOffQuantity": (item.selected_quantity or 1) if item.is_selected else 0,
                "preselectedQuantity": item.preselected_quantity or 0,
            }
        group["addOns"].append(
            {
                "index": item.index,
                "sku": item.sku,
                "maxQuantity": item.max_quantity,
                "recipe": {"id": item.item_id, "name": item.name},
                "selection": selection,
            }
        )
    return {"week": week.week_id, "meals": meals, "addOns": {"groups": list(groups.values())}}


def _menu_read(week: HelloFreshWeek, path: str) -> _MenuResponse:
    """Answer the cart write's read of ``week``'s menu; any other read is a 404."""
    if path == "/gw/my-deliveries/menu":
        return _MenuResponse(_menu_from_week(week))
    raise HelloFreshError(f"HelloFresh request failed for {path}: HTTP 404", status=404)


def test_async_select_meals_uses_cart_update_endpoint_from_menu_payload() -> None:
    """Meal selection should use the cart update API with menu indexes from the authenticated menu."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "product": {"sku": "US-CBU-3-2-0"},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="1000001",
        selection_deadline=datetime(2026, 6, 17, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        meals_required=3,
        meals_selected=0,
        recipes=[
            HelloFreshRecipe(recipe_id="recipe-11", name="Meal 11", is_selected=False),
            HelloFreshRecipe(recipe_id="recipe-18", name="Meal 18", is_selected=False),
            HelloFreshRecipe(recipe_id="recipe-20", name="Meal 20", is_selected=False),
        ],
        raw={
            "product": {"handle": "US-CBU-3-2-0"},
            "_menu_payload": {
                "week": "2026-W26",
                "meals": [
                    {
                        "index": 11,
                        "selection": {"limit": 2},
                        "recipe": {"id": "recipe-11", "name": "Meal 11"},
                    },
                    {
                        "index": 18,
                        "selection": {"limit": 2},
                        "recipe": {"id": "recipe-18", "name": "Meal 18"},
                    },
                    {
                        "index": 20,
                        "selection": {"limit": 2},
                        "recipe": {"id": "recipe-20", "name": "Meal 20"},
                    },
                ],
            },
        },
    )
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()

    requests: list[dict[str, object | None]] = []

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_subscription_plan_preference(_subscription):
        return "quick"

    async def fake_api_request(
        method: str,
        path: str,
        params=None,
        json_payload=None,
        extra_headers=None,
        _allow_refresh_retry=True,
    ):
        if method == "GET":
            # The write reads the week's menu again first; the writes are what is checked.
            return _menu_read(week, path)
        requests.append(
            {
                "method": method,
                "path": path,
                "params": params,
                "json_payload": json_payload,
                "extra_headers": extra_headers,
            }
        )

        class DummyResponse:
            status = 200

        return DummyResponse()

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_subscription_plan_preference = fake_get_subscription_plan_preference  # type: ignore[method-assign]
    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client.async_select_meals("2026-W26", ["recipe-11", "recipe-18", "recipe-20"])
    )

    assert requests == [
        {
            "method": "PUT",
            "path": "/gw/v1/carts/2026-W26",
            "params": {
                "customer": "20000001",
                "cutoff_time": "2026-06-17T23:59:59-07:00",
                "ignore_addons": "false",
                "preference": "quick",
                "product-sku": "US-CBU-3-2-0",
                "subscription": "1000001",
                "update_quantity": "true",
                "week": "2026-W26",
            },
            "json_payload": {
                "extras": [],
                "meals": [
                    {"index": 11, "quantity": 1},
                    {"index": 18, "quantity": 1},
                    {"index": 20, "quantity": 1},
                ],
            },
            "extra_headers": {"x-requested-by": "shopping-experience-web"},
        }
    ]


def _select_meals_client_with_cart_response(cart_body):
    """Build a select-meals client whose cart PUT returns ``cart_body`` as JSON."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "product": {"sku": "US-CBU-3-2-0"},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="1000001",
        selection_deadline=datetime(2026, 6, 17, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        meals_required=3,
        recipes=[
            HelloFreshRecipe(recipe_id="recipe-11", name="Meal 11", is_selected=False),
            HelloFreshRecipe(recipe_id="recipe-18", name="Meal 18", is_selected=False),
            HelloFreshRecipe(recipe_id="recipe-20", name="Meal 20", is_selected=False),
        ],
        raw={
            "product": {"handle": "US-CBU-3-2-0"},
            "_menu_payload": {
                "week": "2026-W26",
                "meals": [
                    {
                        "index": 11,
                        "selection": {"limit": 2},
                        "recipe": {"id": "recipe-11", "name": "Meal 11"},
                    },
                    {
                        "index": 18,
                        "selection": {"limit": 2},
                        "recipe": {"id": "recipe-18", "name": "Meal 18"},
                    },
                    {
                        "index": 20,
                        "selection": {"limit": 2},
                        "recipe": {"id": "recipe-20", "name": "Meal 20"},
                    },
                ],
            },
        },
    )
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_pref(_s):
        return "quick"

    class CartResponse:
        status = 200

        async def json(self, content_type=None):
            return cart_body

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, _allow_refresh_retry=True
    ):
        if method == "GET":
            return _menu_read(week, path)
        return CartResponse()

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_subscription_plan_preference = fake_pref  # type: ignore[method-assign]
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    return client


def test_async_select_meals_returns_true_on_seamless_downgrade() -> None:
    """A cart response of hasSeamlessDowngraded=true propagates as a True return."""
    client = _select_meals_client_with_cart_response({"hasSeamlessDowngraded": True})
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    downgraded = loop.run_until_complete(
        client.async_select_meals("2026-W26", ["recipe-11", "recipe-18", "recipe-20"])
    )
    assert downgraded is True


def test_async_select_meals_returns_false_when_not_downgraded() -> None:
    """The normal cart response (hasSeamlessDowngraded=false) returns False."""
    client = _select_meals_client_with_cart_response({"hasSeamlessDowngraded": False})
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    downgraded = loop.run_until_complete(
        client.async_select_meals("2026-W26", ["recipe-11", "recipe-18", "recipe-20"])
    )
    assert downgraded is False


def test_async_select_meals_upgrades_box_sku_when_over_selecting() -> None:
    """Selecting MORE distinct meals than the plan holds upgrades the cart's product-sku.

    HelloFresh encodes the plan size in the box SKU (``US-CBU-3-2-0`` = 3 meals for 2 people).
    Picking a 4th distinct meal on a 3-meal plan must raise the meal digit to ``US-CBU-4-2-0``,
    matching the web app; otherwise the cart endpoint rejects the write with MEAL_SIZE_MISMATCH.
    The people digit is unchanged.
    """
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "product": {"sku": "US-CBU-3-2-0"},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    week = HelloFreshWeek(
        week_id="2026-W32",
        display_name="Week 32",
        subscription_id="1000001",
        selection_deadline=datetime(2026, 7, 29, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        meals_required=3,
        meals_selected=0,
        recipes=[
            HelloFreshRecipe(recipe_id=f"recipe-{i}", name=f"Meal {i}", is_selected=False)
            for i in (11, 48, 59, 47)
        ],
        raw={
            "product": {"handle": "US-CBU-3-2-0"},
            "_menu_payload": {
                "week": "2026-W32",
                "meals": [
                    {
                        "index": i,
                        "selection": {"limit": 2},
                        "recipe": {"id": f"recipe-{i}", "name": f"Meal {i}"},
                    }
                    for i in (11, 48, 59, 47)
                ],
            },
        },
    )
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()

    requests: list[dict[str, object | None]] = []

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_get_subscription_plan_preference(_subscription):
        return "quick"

    async def fake_api_request(
        method: str,
        path: str,
        params=None,
        json_payload=None,
        extra_headers=None,
        _allow_refresh_retry=True,
    ):
        if method == "GET":
            return _menu_read(week, path)
        requests.append(
            {"method": method, "path": path, "params": params, "json_payload": json_payload}
        )

        class DummyResponse:
            status = 200

        return DummyResponse()

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_subscription_plan_preference = fake_get_subscription_plan_preference  # type: ignore[method-assign]
    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client.async_select_meals("2026-W32", ["recipe-11", "recipe-48", "recipe-59", "recipe-47"])
    )

    assert len(requests) == 1
    assert requests[0]["params"]["product-sku"] == "US-CBU-4-2-0"
    assert requests[0]["json_payload"]["meals"] == [
        {"index": 11, "quantity": 1},
        {"index": 48, "quantity": 1},
        {"index": 59, "quantity": 1},
        {"index": 47, "quantity": 1},
    ]


def test_sku_for_meal_count_resizes_box_both_directions() -> None:
    """The SKU meal digit resizes up or down to match the selection, ignoring unknown shapes."""
    fn = HelloFreshClient._sku_for_meal_count
    # Raise when over-selecting.
    assert fn("US-CBU-3-2-0", 4) == "US-CBU-4-2-0"
    assert fn("US-CBU-3-2-0", 5) == "US-CBU-5-2-0"
    # Lower when under-selecting (a smaller box for the week) — HAR-confirmed.
    assert fn("US-CBU-3-2-0", 2) == "US-CBU-2-2-0"
    # No change when the count matches the base plan.
    assert fn("US-CBU-3-2-0", 3) == "US-CBU-3-2-0"
    # Never resize below the minimum box: a sub-minimum count (e.g. 0 meals on a market-only
    # write with no confirmed meals, or 1) keeps the base SKU instead of an invalid box.
    assert fn("US-CBU-3-2-0", 0) == "US-CBU-3-2-0"
    assert fn("US-CBU-3-2-0", 1) == "US-CBU-3-2-0"
    # Servings digit is preserved when the meal digit changes.
    assert fn("US-CBU-2-4-0", 3) == "US-CBU-3-4-0"
    # Unknown / non-box (zero-meal add-on/charge) SKUs are returned untouched.
    assert fn("US-CHARGE-0-0-0", 4) == "US-CHARGE-0-0-0"
    assert fn("not-a-sku", 4) == "not-a-sku"


def _build_select_meals_client() -> tuple[HelloFreshClient, list[dict[str, object | None]]]:
    """Build a client + week wired for select_meals call-shape assertions."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "product": {"sku": "US-CBU-3-2-0"},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="1000001",
        selection_deadline=datetime(2026, 6, 17, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        meals_required=3,
        meals_selected=0,
        recipes=[
            HelloFreshRecipe(recipe_id=f"recipe-{i}", name=f"Meal {i}") for i in (11, 18, 20, 32)
        ],
        raw={
            "product": {"handle": "US-CBU-3-2-0"},
            "_menu_payload": {
                "week": "2026-W26",
                "meals": [
                    {
                        "index": i,
                        "selection": {"limit": 2},
                        "recipe": {"id": f"recipe-{i}", "name": f"Meal {i}"},
                    }
                    for i in (11, 18, 20, 32)
                ],
            },
        },
    )
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()
    requests: list[dict[str, object | None]] = []

    async def fake_get_subscriptions():
        return [subscription]

    async def fake_pref(_subscription):
        return "quick"

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, _allow_refresh_retry=True
    ):
        if method == "GET":
            # The snapshot's week, so a test that changes it changes what HelloFresh answers.
            return _menu_read(client._last_account_data.get_week("2026-W26"), path)
        requests.append(
            {"method": method, "path": path, "params": params, "json_payload": json_payload}
        )

        class DummyResponse:
            status = 200

        return DummyResponse()

    client._async_get_subscriptions = fake_get_subscriptions  # type: ignore[method-assign]
    client._async_get_subscription_plan_preference = fake_pref  # type: ignore[method-assign]
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    return client, requests


def test_async_select_meals_allows_more_than_required() -> None:
    """Selecting MORE meals than the base plan is allowed (the box resizes up for the week)."""
    client, requests = _build_select_meals_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client.async_select_meals("2026-W26", ["recipe-11", "recipe-18", "recipe-20", "recipe-32"])
    )
    assert len(requests) == 1
    meals = requests[0]["json_payload"]["meals"]
    assert [m["index"] for m in meals] == [11, 18, 20, 32]


def test_async_select_meals_sends_per_recipe_quantities() -> None:
    """A quantities map should set the per-meal serving count in the cart payload."""
    client, requests = _build_select_meals_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client.async_select_meals(
            "2026-W26",
            ["recipe-11", "recipe-18"],
            quantities={"recipe-11": 2},
        )
    )
    assert len(requests) == 1
    meals = requests[0]["json_payload"]["meals"]
    # recipe-11 gets quantity 2; recipe-18 defaults to 1.
    assert {m["index"]: m["quantity"] for m in meals} == {11: 2, 18: 1}


def test_box_size_counts_each_portion() -> None:
    """A meal at quantity 2 takes two of the box's meals, as in HelloFresh's Android app.

    2 + 1 portions on a 3-meal plan keep the 3-meal box (counting distinct meals shrank it to 2,
    one meal short); 2 + 2 grow it to 4; one meal at quantity 2 is the smallest, 2-meal box.
    """
    client, requests = _build_select_meals_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    for quantities in ({"recipe-11": 2}, {"recipe-11": 2, "recipe-18": 2}):
        loop.run_until_complete(
            client.async_select_meals("2026-W26", ["recipe-11", "recipe-18"], quantities)
        )
    loop.run_until_complete(client.async_select_meals("2026-W26", ["recipe-11"], {"recipe-11": 2}))

    assert [request["params"]["product-sku"] for request in requests] == [
        "US-CBU-3-2-0",
        "US-CBU-4-2-0",
        "US-CBU-2-2-0",
    ]


def test_cart_write_keeps_the_weeks_own_box() -> None:
    """A week resized for that delivery is written with its own box, not the plan's.

    Here the plan is 3 meals for 2 people but this week's box is for 4 people; the old lookup
    took the subscription's SKU first and wrote the week back as a box for 2.
    """
    client, requests = _build_select_meals_client()
    week = client._last_account_data.get_week("2026-W26")
    week.raw["product"] = {"handle": "US-CBU-3-4-0"}
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client.async_select_meals("2026-W26", ["recipe-11", "recipe-18", "recipe-20"])
    )

    assert requests[0]["params"]["product-sku"] == "US-CBU-3-4-0"


def test_async_select_meals_allows_fewer_meals_than_plan() -> None:
    """Selecting FEWER distinct meals than the base plan is allowed (the box resizes down).

    Two meals on a 3-meal plan is a valid smaller box (>= MIN_MEALS_PER_WEEK), not an error.
    """
    client, requests = _build_select_meals_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_select_meals("2026-W26", ["recipe-11", "recipe-18"]))
    assert len(requests) == 1
    meals = requests[0]["json_payload"]["meals"]
    assert [m["index"] for m in meals] == [11, 18]


def test_async_select_meals_rejects_below_minimum_box() -> None:
    """A single distinct meal is below HelloFresh's smallest box and is rejected client-side."""
    client, _requests = _build_select_meals_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="at least 2 meals"):
        loop.run_until_complete(client.async_select_meals("2026-W26", ["recipe-11"]))


def test_async_select_meals_rejects_invalid_quantity() -> None:
    """A non-positive quantity is rejected before any request is made."""
    client, requests = _build_select_meals_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="must be a positive integer"):
        loop.run_until_complete(
            client.async_select_meals(
                "2026-W26",
                ["recipe-11", "recipe-18", "recipe-20"],
                quantities={"recipe-11": 0},
            )
        )
    assert requests == []


def _build_market_select_client() -> tuple[HelloFreshClient, list[dict[str, object | None]]]:
    """Client + week wired with a market catalog for select_market_items assertions."""
    from custom_components.hellofresh.models import HelloFreshMarketItem

    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "product": {"sku": "US-CBU-3-2-0"},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="1000001",
        selection_deadline=datetime(2026, 7, 22, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        meals_required=3,
        recipes=[
            HelloFreshRecipe(
                recipe_id="recipe-11", name="Meal 11", is_selected=True, course_index=11
            ),
        ],
        market_items=[
            HelloFreshMarketItem(
                item_id="m-app",
                name="Salmon Bites",
                index=70185,
                sku="US-AAB-0-0-0",
                group_type="appetizer",
                max_quantity=6,
            ),
            HelloFreshMarketItem(
                item_id="m-des",
                name="Bundt Cake",
                index=70200,
                sku="US-DES-0-0-0",
                group_type="dessert",
                max_quantity=4,
            ),
        ],
        raw={"product": {"handle": "US-CBU-3-2-0"}, "_menu_payload": {"week": "2026-W26"}},
    )
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()
    requests: list[dict[str, object | None]] = []

    async def fake_subs():
        return [subscription]

    async def fake_pref(_s):
        return "quick"

    async def fake_req(
        method, path, params=None, json_payload=None, extra_headers=None, _allow_refresh_retry=True
    ):
        if method == "GET":
            # HelloFresh answers with the week as the test left it (selection, add-ons).
            return _menu_read(client._last_account_data.get_week("2026-W26"), path)
        requests.append({"method": method, "path": path, "json_payload": json_payload})

        class R:
            status = 200

        return R()

    client._async_get_subscriptions = fake_subs  # type: ignore[method-assign]
    client._async_get_subscription_plan_preference = fake_pref  # type: ignore[method-assign]
    client._async_api_request = fake_req  # type: ignore[method-assign]
    return client, requests


def test_market_item_parses_oneoff_selection_quantity() -> None:
    """A selected Market add-on uses selection.oneOffQuantity/preselectedQuantity, not quantity."""
    from custom_components.hellofresh.normalizers import HelloFreshPayloadNormalizer

    norm = HelloFreshPayloadNormalizer.__new__(HelloFreshPayloadNormalizer)
    raw_week = {
        "addOns": {
            "groups": [
                {
                    "groupType": "appetizer",
                    "addOns": [
                        {
                            "index": 11002,
                            "sku": "US-APP-0-0-0",
                            "isSoldOut": False,
                            "selection": {
                                "skipped": False,
                                "oneOffQuantity": 1,
                                "preselectedQuantity": 0,
                            },
                            "priceCatalog": {"basePrice": 699},
                            "maxQuantity": 6,
                            "recipe": {"id": "gyoza", "name": "Pork & Shiitake Gyoza"},
                        },
                        {
                            "index": 11003,
                            "sku": "US-APP-1-0-0",
                            "selection": None,  # unselected items carry null selection
                            "priceCatalog": {"basePrice": 599},
                            "recipe": {"id": "potatoes", "name": "Truffle Potatoes"},
                        },
                    ],
                }
            ]
        }
    }
    items = norm._build_market_items(raw_week)
    by_name = {i.name: i for i in items}
    gyoza = by_name["Pork & Shiitake Gyoza"]
    assert gyoza.is_selected is True
    assert gyoza.selected_quantity == 1
    assert gyoza.price == 6.99
    potatoes = by_name["Truffle Potatoes"]
    assert potatoes.is_selected is False
    assert potatoes.selected_quantity is None


def test_select_market_items_writes_extras_and_preserves_meals() -> None:
    """Market selection writes extras[] and keeps the existing meal selection in the cart."""
    client, requests = _build_market_select_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_select_market_items("2026-W26", {"m-app": 2}))

    assert len(requests) == 1
    payload = requests[0]["json_payload"]
    # HAR-confirmed shape: grouped by groupType+sku with a oneOff/preselected selection list.
    assert payload["extras"] == [
        {
            "groupType": "appetizer",
            "sku": "US-AAB-0-0-0",
            "selection": [
                {
                    "index": 70185,
                    "oneOffQuantity": 2,
                    "preselectedQuantity": 0,
                    "courses": [],
                }
            ],
        }
    ]
    # The selected meal is preserved so a market write doesn't clear the box's meals.
    assert payload["meals"] == [{"index": 11, "quantity": 1}]


def test_select_market_items_keeps_base_sku_when_meals_below_minimum() -> None:
    """A market-only write must not resize the box SKU below the minimum.

    The shared cart builder sizes the box SKU from the meal list. On a market write that meal
    list is the week's *existing* selection, which can be under the minimum (here 1 confirmed
    meal, and it would be 0 on an unconfirmed/preselected week). The SKU must stay at the base
    plan (``US-CBU-3-2-0``), never an invalid ``US-CBU-1-2-0`` / ``US-CBU-0-2-0``.
    """
    from custom_components.hellofresh.models import HelloFreshMarketItem

    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        access_token="token",
        enable_public_menu_fallback=False,
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={
            "customerPlanId": "plan-123",
            "product": {"sku": "US-CBU-3-2-0"},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="Week 26",
        subscription_id="1000001",
        selection_deadline=datetime(2026, 7, 22, 23, 59, 59, tzinfo=timezone(timedelta(hours=-7))),
        meals_required=3,
        recipes=[
            # Only ONE confirmed meal — below MIN_MEALS_PER_WEEK.
            HelloFreshRecipe(
                recipe_id="recipe-11", name="Meal 11", is_selected=True, course_index=11
            ),
        ],
        market_items=[
            HelloFreshMarketItem(
                item_id="m-app",
                name="Salmon Bites",
                index=70185,
                sku="US-AAB-0-0-0",
                group_type="appetizer",
                max_quantity=6,
            ),
        ],
        raw={"product": {"handle": "US-CBU-3-2-0"}, "_menu_payload": {"week": "2026-W26"}},
    )
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()
    requests: list[dict[str, object | None]] = []

    async def fake_subs():
        return [subscription]

    async def fake_pref(_s):
        return "quick"

    async def fake_req(
        method, path, params=None, json_payload=None, extra_headers=None, _allow_refresh_retry=True
    ):
        if method == "GET":
            return _menu_read(week, path)
        requests.append({"params": params})

        class R:
            status = 200

        return R()

    client._async_get_subscriptions = fake_subs  # type: ignore[method-assign]
    client._async_get_subscription_plan_preference = fake_pref  # type: ignore[method-assign]
    client._async_api_request = fake_req  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_select_market_items("2026-W26", {"m-app": 1}))

    assert len(requests) == 1
    assert requests[0]["params"]["product-sku"] == "US-CBU-3-2-0"


def test_select_market_items_rejects_over_max_quantity() -> None:
    """Requesting more than a market item's max_quantity is rejected before any request."""
    client, requests = _build_market_select_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="at most 4"):
        loop.run_until_complete(client.async_select_market_items("2026-W26", {"m-des": 5}))
    assert requests == []


def test_select_market_items_resolves_by_sku_and_index() -> None:
    """Items can be addressed by id, sku, or index; zero-qty entries are dropped."""
    client, requests = _build_market_select_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client.async_select_market_items("2026-W26", {"US-AAB-0-0-0": 1, "70200": 0})
    )
    payload = requests[0]["json_payload"]
    assert payload["extras"] == [
        {
            "groupType": "appetizer",
            "sku": "US-AAB-0-0-0",
            "selection": [
                {
                    "index": 70185,
                    "oneOffQuantity": 1,
                    "preselectedQuantity": 0,
                    "courses": [],
                }
            ],
        }
    ]


def test_select_market_items_multiple_groups_produce_separate_extras() -> None:
    """Two items in different groups/skus become two separate extras[] entries (HAR-confirmed)."""
    client, requests = _build_market_select_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_select_market_items("2026-W26", {"m-app": 1, "m-des": 1}))
    extras = requests[0]["json_payload"]["extras"]
    by_sku = {g["sku"]: g for g in extras}
    assert set(by_sku) == {"US-AAB-0-0-0", "US-DES-0-0-0"}
    assert by_sku["US-AAB-0-0-0"] == {
        "groupType": "appetizer",
        "sku": "US-AAB-0-0-0",
        "selection": [
            {"index": 70185, "oneOffQuantity": 1, "preselectedQuantity": 0, "courses": []}
        ],
    }
    assert by_sku["US-DES-0-0-0"]["groupType"] == "dessert"
    assert by_sku["US-DES-0-0-0"]["selection"][0]["index"] == 70200


def test_select_market_items_preserves_recurring_quantity() -> None:
    """``oneOffQuantity`` is the week's whole quantity; the recurring quantity is sent unchanged.

    HelloFresh's Android app writes ``{oneOffQuantity: <wanted>, preselectedQuantity: <recurring>}``.
    Writing the difference (2 + 1 for a total of 3) would apply as 2.
    """
    client, requests = _build_market_select_client()
    # Mark m-app as having 1 recurring serving already.
    week = client._last_account_data.get_week("2026-W26")
    app_item = next(i for i in week.market_items if i.item_id == "m-app")
    app_item.preselected_quantity = 1
    app_item.is_selected = True
    app_item.selected_quantity = 1

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_select_market_items("2026-W26", {"m-app": 3}))
    selection = requests[0]["json_payload"]["extras"][0]["selection"][0]
    assert selection == {
        "index": 70185,
        "oneOffQuantity": 3,
        "preselectedQuantity": 1,
        "courses": [],
    }


def test_removing_a_recurring_market_item_keeps_it_at_zero_for_the_week() -> None:
    """A recurring add-on removed for one week stays in the cart at ``oneOffQuantity: 0``.

    That is how HelloFresh's Android app removes it; leaving it out would not cancel the
    recurring order for the week.
    """
    client, requests = _build_market_select_client()
    week = client._last_account_data.get_week("2026-W26")
    app_item = next(i for i in week.market_items if i.item_id == "m-app")
    app_item.preselected_quantity = 2
    app_item.is_selected = True
    app_item.selected_quantity = 2

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_select_market_items("2026-W26", {}))
    selections = [
        entry for group in requests[0]["json_payload"]["extras"] for entry in group["selection"]
    ]
    assert selections == [
        {"index": 70185, "oneOffQuantity": 0, "preselectedQuantity": 2, "courses": []}
    ]


def _parse_market_selection(selection: dict | None, **extra) -> object:
    from custom_components.hellofresh.normalizers import HelloFreshPayloadNormalizer

    norm = HelloFreshPayloadNormalizer.__new__(HelloFreshPayloadNormalizer)
    raw_item = {
        "index": 10089,
        "selection": selection,
        "priceCatalog": {"basePrice": 899},
        "recipe": {"id": "trout", "name": "Steelhead Trout"},
        **extra,
    }
    if "sku" not in extra:
        raw_item["sku"] = "US-APR-0-0-0"
    items = norm._build_market_items(
        {
            "addOns": {
                "groups": [{"groupType": "protein", "sku": "US-GRP-0-0-0", "addOns": [raw_item]}]
            }
        }
    )
    return items[0]


def test_market_item_parses_preselected_quantity() -> None:
    """The week's quantity is ``oneOffQuantity`` when set, else the recurring quantity.

    HelloFresh's Android app reads it as ``(skipped || oneOff > 0) ? oneOff : preselected``;
    the two are never added together.
    """
    changed = _parse_market_selection(
        {"skipped": False, "oneOffQuantity": 1, "preselectedQuantity": 2}
    )
    assert changed.selected_quantity == 1
    assert changed.preselected_quantity == 2

    recurring = _parse_market_selection(
        {"skipped": False, "oneOffQuantity": 0, "preselectedQuantity": 2}
    )
    assert recurring.selected_quantity == 2
    assert recurring.is_selected is True

    skipped = _parse_market_selection(
        {"skipped": True, "oneOffQuantity": 0, "preselectedQuantity": 2}
    )
    assert skipped.is_selected is False
    assert skipped.selected_quantity is None
    assert skipped.preselected_quantity == 2


def test_market_item_reads_limits_sku_and_meal_links_like_the_app() -> None:
    """quantityOptions give the limit, the group SKU fills a missing one, courses are kept."""
    item = _parse_market_selection(
        {"oneOffQuantity": 1, "preselectedQuantity": 0, "courses": [{"index": 4}]},
        sku=None,
        quantityOptions=[{"quantity": 1}, {"quantity": 2}, {"quantity": 4}],
    )
    assert item.max_quantity == 4
    assert item.sku == "US-GRP-0-0-0"
    assert item.courses == [4]
    # Its own index is what the cart orders it by, and stays apart from the linked meal's.
    assert item.index == 10089


def test_scm_tracking_prefers_external_status_label() -> None:
    """SCM tracking should prefer the customer-facing status over internal labels."""
    from custom_components.hellofresh.parsers import extract_scm_tracking_details

    details = extract_scm_tracking_details(
        {
            "carrier": "DDASH",
            "tracking_code": "TRACK123",
            "last_status": {
                "status": "in_transit",
                "internal_status": "transit",
            },
        }
    )

    assert details["tracking_status"] == "in_transit"
    assert details["carrier"] == "DoorDash"


def test_api_request_refreshes_expiring_access_token_before_request() -> None:
    """Expiring access tokens should be renewed via the refresh token automatically."""
    requests: list[dict[str, object | None]] = []

    class DummyResponse:
        """Minimal response object."""

        def __init__(self, status: int, payload: dict[str, object]) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        """Minimal session object."""

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            requests.append({"method": "POST", "url": url, "json": json, "headers": headers})
            return DummyResponse(
                200,
                {
                    "access_token": "fresh-token",
                    "expires_in": 1800,
                    "refresh_token": "refresh-456",
                },
            )

        async def request(self, method: str, url: str, params=None, json=None, headers=None):
            requests.append(
                {
                    "method": method,
                    "url": url,
                    "params": params,
                    "json": json,
                    "headers": headers,
                }
            )
            return DummyResponse(200, {"ok": True})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stale-token",
        refresh_token="refresh-123",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()) - 1790,
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    response = loop.run_until_complete(client._async_api_get("/gw/api/customers/me/subscriptions"))

    assert response.status == 200
    assert requests[0]["url"] == "https://www.hellofresh.com/gw/refresh"
    assert requests[0]["json"] == {"refresh_token": "refresh-123"}
    assert requests[1]["headers"]["Authorization"] == "Bearer fresh-token"  # type: ignore[index]


def test_api_request_retries_after_401_with_refreshed_token() -> None:
    """A 401 should trigger one refresh-and-retry attempt when refresh metadata exists."""
    requests: list[dict[str, object | None]] = []

    class DummyResponse:
        """Minimal response object."""

        def __init__(self, status: int, payload: dict[str, object]) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        """Minimal session object."""

        def __init__(self) -> None:
            self.request_calls = 0

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            requests.append({"method": "POST", "url": url, "json": json, "headers": headers})
            return DummyResponse(200, {"access_token": "fresh-token", "expires_in": 1800})

        async def request(self, method: str, url: str, params=None, json=None, headers=None):
            self.request_calls += 1
            requests.append(
                {
                    "method": method,
                    "url": url,
                    "params": params,
                    "json": json,
                    "headers": headers,
                }
            )
            if self.request_calls == 1:
                return DummyResponse(401, {"error": "expired"})
            return DummyResponse(200, {"ok": True})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="expired-token",
        refresh_token="refresh-123",
        username="user@example.com",
        password="pw",
        token_issued_at=int(__import__("time").time()),  # now, so expiry is far in the future
        token_expires_in=86400,  # 24 h — proactive refresh won't fire
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    response = loop.run_until_complete(client._async_api_get("/gw/api/customers/me/subscriptions"))

    assert response.status == 200
    assert requests[0]["method"] == "GET"
    assert requests[1]["url"] == "https://www.hellofresh.com/gw/refresh"
    assert requests[2]["headers"]["Authorization"] == "Bearer fresh-token"  # type: ignore[index]


def test_concurrent_401s_rotate_refresh_token_only_once() -> None:
    """Concurrent 401s must trigger a single refresh, not one rotation per request.

    Regression: Auth0 rotates (and invalidates) the refresh token on every use. The
    coordinator fetches many endpoints concurrently, so when the access token expires
    several requests 401 at once. Without a re-check inside the refresh lock, each one
    forced its own rotation, burning the refresh token the previous waiter had just
    obtained — which killed auth after a few hours instead of lasting ~60 days.
    """
    refresh_calls = 0
    rotations: list[str] = []

    class DummyResponse:
        def __init__(self, status: int, payload: dict[str, object]) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        def __init__(self) -> None:
            self.access_token = "expired-token"

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            nonlocal refresh_calls
            # Yield so any racing waiters reach the lock before this rotation completes.
            await asyncio.sleep(0)
            # A stale (already-rotated) refresh token would be rejected by Auth0.
            if json is not None and json.get("refresh_token") != "refresh-current":
                return DummyResponse(403, {"error": "invalid_grant"})
            refresh_calls += 1
            self.access_token = f"fresh-token-{refresh_calls}"
            rotations.append("refresh-current")
            return DummyResponse(
                200,
                {
                    "access_token": self.access_token,
                    "refresh_token": "refresh-current",  # rotation returns a token (same value here)
                    "expires_in": 1800,
                },
            )

        async def request(self, method: str, url: str, params=None, json=None, headers=None):
            # Yield so all five gathered requests get their 401 before any refresh runs,
            # forcing real contention on the refresh lock.
            await asyncio.sleep(0)
            auth = (headers or {}).get("Authorization", "")
            if auth == "Bearer expired-token":
                return DummyResponse(401, {"error": "expired"})
            return DummyResponse(200, {"ok": True})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="expired-token",
        refresh_token="refresh-current",
        username="user@example.com",
        password="pw",
        token_issued_at=int(__import__("time").time()),
        token_expires_in=86400,  # proactive refresh won't fire; force the reactive 401 path
    )

    async def _hammer() -> list[object]:
        return await asyncio.gather(*(client._async_api_get(f"/gw/endpoint/{i}") for i in range(5)))

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    results = loop.run_until_complete(_hammer())

    assert all(cast("DummyResponse", r).status == 200 for r in results)
    # The crux: five concurrent 401s, but exactly one refresh-token rotation.
    assert refresh_calls == 1


def test_reboot_uses_valid_access_token_when_proactive_refresh_fails() -> None:
    """A still-valid stored access token must survive a reboot even if refresh fails.

    On startup the proactive (half-life) refresh fires for any token older than half its
    life. If the stored refresh token was already rotated in a prior session, that refresh
    returns 403 — but the stored access token is still valid and should keep working
    instead of failing setup with a reauth prompt.
    """
    api_calls = 0

    class DummyResponse:
        def __init__(self, status: int, payload: dict[str, object]) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            # Refresh token was rotated in a previous session -> Auth0 rejects it.
            return DummyResponse(403, {"error": "invalid_grant"})

        async def request(self, method: str, url: str, params=None, json=None, headers=None):
            nonlocal api_calls
            if url.endswith("/login"):  # the sign-in page, loaded before a password login
                return DummyResponse(200, {})
            api_calls += 1
            # The stored access token is still valid -> the API accepts it.
            assert (headers or {}).get("Authorization") == "Bearer stored-valid-token"
            return DummyResponse(200, {"ok": True})

    now = int(datetime.now(timezone.utc).timestamp())
    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stored-valid-token",
        refresh_token="rotated-away-token",
        username="user@example.com",
        password="pw",
        # Issued 20 min ago on a 30-min token: past half-life (proactive refresh fires)
        # but still ~10 min of real life left.
        token_issued_at=now - 1200,
        token_expires_in=1800,
        refresh_expires_in=5184000,
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    response = loop.run_until_complete(client._async_api_get("/gw/api/customers/me/subscriptions"))

    assert response.status == 200
    assert api_calls == 1
    # The still-valid stored token is retained, not discarded.
    assert client._access_token == "stored-valid-token"


def test_async_ensure_token_fresh_refreshes_expiring_token() -> None:
    """The public token-refresh helper renews a token that is near expiry."""
    posts: list[dict[str, object | None]] = []

    class DummyResponse:
        def __init__(self, status: int, payload: dict[str, object]) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append({"url": url, "json": json})
            return DummyResponse(200, {"access_token": "renewed-token", "expires_in": 1800})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stale-token",
        refresh_token="refresh-123",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()) - 1790,
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    # The timer keeps a token fresh only once a request has carried it (an idle one lapses).
    client._tokens.authorization_header()
    loop.run_until_complete(client.async_ensure_token_fresh())

    assert posts and posts[0]["url"] == "https://www.hellofresh.com/gw/refresh"
    assert client._access_token == "renewed-token"


class _AuthFlowResponse:
    """Minimal aiohttp-like response for the /gw auth endpoints."""

    def __init__(
        self,
        status: int,
        payload: dict | None = None,
        *,
        text: str | None = None,
        headers: dict | None = None,
    ) -> None:
        self.status = status
        self._payload = payload if payload is not None else {}
        self._text = text
        self.headers = headers or {}

    async def json(self, content_type=None):
        return self._payload

    async def text(self):
        return self._text if self._text is not None else str(self._payload)


class _SignInPage:
    """The sign-in page a password login loads before it signs in, as a browser does."""

    async def request(self, method, url, params=None, json=None, headers=None):
        assert (method, url.rsplit("/", 1)[1]) == ("GET", "login")
        return _AuthFlowResponse(
            200, text="<!doctype html><title>Log in</title>", headers={"content-type": "text/html"}
        )


def test_rejected_login_raises_a_login_rejected_auth_error() -> None:
    """A 401 from /gw/login is still an auth error, distinguishable as a credential rejection."""
    from custom_components.hellofresh.api import HelloFreshLoginRejectedError  # noqa: PLC0415

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app"})
            return _AuthFlowResponse(401, text='{"error":"invalid_grant"}', headers=_JSON_HEADERS)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="wrong",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshLoginRejectedError):
        loop.run_until_complete(client._async_login(force=True))
    assert issubclass(HelloFreshLoginRejectedError, HelloFreshAuthError)


def test_email_check_sends_what_the_sign_in_page_sends() -> None:
    """POST {email, country} to /gw/auth/email/status with the sign-in page's headers (HAR 59)."""
    posts: list[dict] = []

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            posts.append({"url": url, "params": params, "json": json, "headers": headers})
            return _AuthFlowResponse(200, text='{"registered":false}', headers=_JSON_HEADERS)

    client = HelloFreshClient(session=DummySession(), country="uk")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    assert loop.run_until_complete(client.async_email_registered(" u@example.com ")) is False

    (post,) = posts
    assert post["url"] == "https://www.hellofresh.co.uk/gw/auth/email/status"
    assert post["params"] is None
    assert post["json"] == {"email": "u@example.com", "country": "GB"}
    assert post["headers"]["Accept"] == "application/json, text/plain, */*"
    assert post["headers"]["Content-Type"] == "application/json"
    assert post["headers"]["Referer"] == "https://www.hellofresh.co.uk/login"
    assert "x-request-id" not in post["headers"]


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        ("registered", True),
        ("not_a_bool", None),
        ("server_error", None),
        ("connection_error", None),
        ("not_json", None),
    ],
)
def test_email_check_answers_only_when_hellofresh_does(outcome: str, expected) -> None:
    """Anything but a clear yes/no is "no answer", so setup falls back to its generic error."""
    from aiohttp import ClientError  # noqa: PLC0415

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if outcome == "connection_error":
                raise ClientError("reset")
            return {
                "registered": _AuthFlowResponse(
                    200, text='{"registered":true}', headers=_JSON_HEADERS
                ),
                "not_a_bool": _AuthFlowResponse(
                    200, text='{"registered":"yes"}', headers=_JSON_HEADERS
                ),
                "server_error": _AuthFlowResponse(503, text='{"error":"x"}', headers=_JSON_HEADERS),
                "not_json": _AuthFlowResponse(
                    200, text="ok", headers={"Content-Type": "text/plain"}
                ),
            }[outcome]

    client = HelloFreshClient(session=DummySession())  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    assert loop.run_until_complete(client.async_email_registered("u@example.com")) is expected
    client._tokens.raise_if_bot_blocked()  # none of these is a block


def test_email_check_respects_and_records_bot_blocks(monkeypatch) -> None:
    """A blocked check starts the cooldown; during a cooldown no check is sent at all."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    monkeypatch.setattr(token_manager, "monotonic", lambda: 1000.0)
    posts: list[str] = []

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            return _AuthFlowResponse(
                403, text=_BOT_BLOCK_HTML, headers={"Content-Type": "text/html"}
            )

    client = HelloFreshClient(session=DummySession())  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    assert loop.run_until_complete(client.async_email_registered("u@example.com")) is None
    assert client._tokens._block_backoff.next_attempt_at == 1300
    assert loop.run_until_complete(client.async_email_registered("u@example.com")) is None
    assert len(posts) == 1


def test_login_runs_app_token_then_login_when_no_refresh_token() -> None:
    """With credentials but no refresh token, the client logs in via /gw/auth/token + /gw/login."""
    posts: list[dict] = []

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append({"url": url, "params": params, "json": json})
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            return _AuthFlowResponse(
                200,
                {
                    "access_token": "user-token",
                    "refresh_token": "R-new",
                    "expires_in": 1800,
                    "refresh_expires_in": 5184000,
                    "token_type": "Bearer",
                },
            )

        async def request(self, method, url, params=None, json=None, headers=None):
            return _AuthFlowResponse(200, {"ok": True})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_login(force=True))

    # App token is fetched first, then credentials are POSTed to /gw/login.
    assert posts[0]["url"] == "https://www.hellofresh.com/gw/auth/token"
    assert posts[0]["params"] == {"grant_type": "client_credentials", "client_id": "senf"}
    assert posts[1]["url"] == "https://www.hellofresh.com/gw/login"
    assert posts[1]["json"] == {"username": "user@example.com", "password": "pw"}
    assert client._access_token == "user-token"
    assert client._refresh_token == "R-new"


def test_refresh_falls_back_to_login_when_refresh_token_rejected() -> None:
    """A rejected /gw/refresh must fall through to a full login when credentials exist."""
    posts: list[str] = []

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            if url.endswith("/gw/refresh"):
                return _AuthFlowResponse(403, {"error": "invalid_grant"})
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            return _AuthFlowResponse(
                200, {"access_token": "user-token", "refresh_token": "R-new", "expires_in": 1800}
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stale",
        refresh_token="R-dead",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_refresh_access_token(force=True))

    assert posts[0].endswith("/gw/refresh")  # tried refresh first
    assert posts[1].endswith("/gw/auth/token")  # then logged in
    assert posts[2].endswith("/gw/login")
    assert client._access_token == "user-token"
    assert client._refresh_token == "R-new"


def test_refresh_without_credentials_raises_when_token_rejected() -> None:
    """A rejected refresh with no credentials configured surfaces an auth error (no login)."""

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            return _AuthFlowResponse(403, {"error": "invalid_grant"})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stale",
        refresh_token="R-dead",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshAuthError):
        loop.run_until_complete(client._async_refresh_access_token(force=True))


def _refresh_client(refresh_status: int, refresh_body: str, posts: list[str]) -> HelloFreshClient:
    """A client with stored credentials whose /gw/refresh answers with the given status."""

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            if url.endswith("/gw/refresh"):
                return _AuthFlowResponse(refresh_status, text=refresh_body, headers=_JSON_HEADERS)
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            return _AuthFlowResponse(
                200, {"access_token": "user-token", "refresh_token": "R-new", "expires_in": 1800}
            )

    return HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stale",
        refresh_token="R-dead",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, '{"error":"invalid_grant"}'),
        (400, ""),
        (422, '{"error":"invalid_token"}'),
    ],
)
def test_refresh_rejected_with_400_falls_back_to_login(status: int, body: str) -> None:
    """A 400 (or a 4xx naming an invalid grant) means the refresh token is dead.

    HelloFresh's Android app signs out on 400, 401 and 403 from /refresh. Treating a 400 as
    transient re-posted the dead token every few minutes and never used the stored password.
    """
    posts: list[str] = []
    client = _refresh_client(status, body, posts)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_refresh_access_token(force=True))

    assert [url.rsplit("/gw/", 1)[1] for url in posts] == ["refresh", "auth/token", "login"]
    assert client._access_token == "user-token"


@pytest.mark.parametrize("status", [429, 500, 503])
def test_refresh_rate_limit_and_server_errors_stay_transient(status: int) -> None:
    """A 429 or 5xx from /gw/refresh is not a rejection: no password login, no auth error."""
    posts: list[str] = []
    client = _refresh_client(status, '{"error":"invalid_grant"}', posts)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError) as excinfo:
        loop.run_until_complete(client._async_refresh_access_token(force=True))

    assert not isinstance(excinfo.value, HelloFreshAuthError)
    assert [url.rsplit("/gw/", 1)[1] for url in posts] == ["refresh"]


def test_login_requiring_a_password_reset_says_so() -> None:
    """401 ``access_denied_password_must_be_rotated`` is a password reset, not a wrong password."""
    from custom_components.hellofresh.api import (  # noqa: PLC0415
        HelloFreshLoginRejectedError,
        HelloFreshPasswordResetRequiredError,
    )

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app"})
            return _AuthFlowResponse(
                401,
                text='{"error":"access_denied_password_must_be_rotated"}',
                headers=_JSON_HEADERS,
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="old",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshPasswordResetRequiredError):
        loop.run_until_complete(client._async_login(force=True))
    assert issubclass(HelloFreshPasswordResetRequiredError, HelloFreshLoginRejectedError)


def test_login_rate_limit_stops_posting_the_password() -> None:
    """A 429 on /gw/login locks sign-in; no password is posted again until it should be over.

    HelloFresh's app reads 429 as "temporarily locked due to too many login attempts", and
    every further attempt can extend the lock.
    """
    from custom_components.hellofresh.api import HelloFreshRateLimitedError  # noqa: PLC0415

    logins: list[str] = []

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app"})
            logins.append(url)
            return _AuthFlowResponse(
                429, text="{}", headers={**_JSON_HEADERS, "Retry-After": "900"}
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshRateLimitedError):
        loop.run_until_complete(client._async_login(force=True))
    with pytest.raises(HelloFreshRateLimitedError, match="not retrying"):
        loop.run_until_complete(client._async_login(force=True))

    assert len(logins) == 1
    lock = client._tokens._login_locked_until - time.monotonic()
    assert 890 < lock <= 900


_BOT_BLOCK_HTML = (
    '<!DOCTYPE html>\n<!--[if lt IE 7]> <html class="no-js ie6 oldie" lang="en-US"> '
    '<![endif]-->\n<html class="no-js" lang="en-US"><head><title>Access denied</title>'
)


def test_login_bot_block_raises_transient_error_not_auth_error() -> None:
    """An HTML 403 on /gw/login is a WAF block, not bad credentials.

    It must surface as a (transient, retriable) HelloFreshError so Home Assistant does not
    prompt the user to re-enter correct credentials. The login must NOT be retried as a
    different exception path.
    """
    posts: list[str] = []

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            # /gw/login is blocked by edge bot protection with an HTML challenge page.
            return _AuthFlowResponse(
                403,
                text=_BOT_BLOCK_HTML,
                headers={"Content-Type": "text/html; charset=UTF-8"},
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError) as excinfo:
        loop.run_until_complete(client._async_login(force=True))

    assert not isinstance(excinfo.value, HelloFreshAuthError)
    # Its own subclass, so the config flow can say "blocked" instead of "could not connect".
    assert isinstance(excinfo.value, HelloFreshBotBlockedError)
    assert "bot protection" in str(excinfo.value)
    assert posts[-1].endswith("/gw/login")


@pytest.mark.parametrize("log_auth_diagnostics", [False, True])
def test_login_cloudflare_warning_respects_diagnostics_option(
    caplog, log_auth_diagnostics: bool
) -> None:
    """Only the opted-in warning includes bounded Cloudflare markers, never the body."""

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            return _AuthFlowResponse(
                403,
                text="<html><span class='cf-error-code'>1020</span> private marker</html>",
                headers={
                    "CONTENT-TYPE": "text/html",
                    "CF-MITIGATED": "challenge",
                    "Cf-Ray": "8ac2aa51e94d72e0-YYZ",
                },
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="private@example.com",
        password="private-password",
        log_auth_diagnostics=log_auth_diagnostics,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING), pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_login(force=True))

    assert "HTTP 403" in caplog.text
    assert ("cf-mitigated=challenge" in caplog.text) is log_auth_diagnostics
    assert ("cf-error=1020 (firewall rule)" in caplog.text) is log_auth_diagnostics
    assert ("ray-id=8ac2aa51e94d72e0-YYZ" in caplog.text) is log_auth_diagnostics
    assert "private marker" not in caplog.text
    assert "private@example.com" not in caplog.text
    assert "private-password" not in caplog.text


def test_refresh_logs_browser_signature_block_from_plain_text(caplog) -> None:
    """Cloudflare error 1010 is classified even when a block page is not HTML."""

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            return _AuthFlowResponse(
                403,
                text="Error 1010. Ray ID: 8ac2aa51e94d72e0-YYZ. private marker",
                headers={"content-type": "text/plain"},
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        refresh_token="refresh-token",
        refresh_expires_in=5184000,
        log_auth_diagnostics=True,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING), pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._tokens._async_refresh_with_token())

    assert "cf-error=1010 (browser signature block)" in caplog.text
    assert "ray-id=8ac2aa51e94d72e0-YYZ" in caplog.text
    assert "cf-mitigated=none" in caplog.text
    assert "private marker" not in caplog.text


def test_cf_mitigated_header_marks_json_auth_response_as_challenge(caplog) -> None:
    """The explicit challenge header wins even when the block body is JSON."""

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            return _AuthFlowResponse(
                403,
                text='{"error":"challenge"}',
                headers={"cF-MiTiGaTeD": "challenge", "cf-ray": "bad-ray;private"},
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        refresh_token="refresh-token",
        log_auth_diagnostics=True,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING), pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._tokens._async_refresh_with_token())

    assert "cf-mitigated=challenge" in caplog.text
    assert "ray-id=none" in caplog.text
    assert "bad-ray;private" not in caplog.text


def test_auth_diagnostics_logs_successful_steps_without_secrets(caplog) -> None:
    """Successful login steps are logged at debug only, never as warnings (#13)."""

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "private-app-token"})
            return _AuthFlowResponse(200, {"access_token": "private-user-token"})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="private@example.com",
        password="private-password",
        log_auth_diagnostics=True,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.DEBUG):
        loop.run_until_complete(client._async_login(force=True))

    assert "authentication diagnostic: /gw/auth/token returned HTTP 200" in caplog.text
    assert "authentication diagnostic: /gw/login returned HTTP 200" in caplog.text
    assert not [
        r for r in caplog.records if r.levelno >= logging.WARNING and "diagnostic" in r.message
    ]
    assert "private-app-token" not in caplog.text
    assert "private-user-token" not in caplog.text
    assert "private-password" not in caplog.text


def test_auth_error_summary_does_not_log_reflected_credentials(caplog) -> None:
    """Server-controlled auth messages must not expose credentials in HA logs."""

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            return _AuthFlowResponse(
                403,
                text='{"error":"invalid_grant","message":"private@example.com",'
                '"detail":"private-password"}',
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="private@example.com",
        password="private-password",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING), pytest.raises(HelloFreshAuthError):
        loop.run_until_complete(client._async_login(force=True))
    assert "error=invalid_grant" in caplog.text
    assert "private@example.com" not in caplog.text
    assert "private-password" not in caplog.text


@pytest.mark.parametrize("payload", [[], "unexpected", None])
def test_auth_success_requires_json_object(payload) -> None:
    """A malformed success response becomes a controlled authentication error."""

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            response = _AuthFlowResponse(200)
            response._payload = payload
            return response

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshAuthError, match="JSON object"):
        loop.run_until_complete(client._async_login(force=True))


@pytest.mark.parametrize("blocked_step", ["/gw/login"])
def test_html_200_auth_response_starts_backoff(blocked_step, caplog) -> None:
    """A challenge page with HTTP 200 must not count as successful authentication."""
    posts = []

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            if url.endswith(blocked_step):
                return _AuthFlowResponse(
                    200,
                    text="<html>Cloudflare challenge</html>",
                    headers={"content-type": "text/html"},
                )
            return _AuthFlowResponse(200, {"access_token": "app-token"})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.DEBUG), pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_login(force=True))
    assert client._tokens._block_backoff.consecutive_blocks == 1
    assert posts[-1].endswith(blocked_step)
    assert f"authentication diagnostic: {blocked_step} returned HTTP 200" not in caplog.text


def test_app_token_timeout_is_nonfatal() -> None:
    """A transient app-token timeout does not prevent a working login request."""

    class DummySession(_SignInPage):
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                raise TimeoutError("temporary timeout")
            return _AuthFlowResponse(200, {"access_token": "user-token"})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_login(force=True))
    assert client._tokens.access_token == "user-token"


def test_refresh_bot_block_does_not_fall_back_to_login() -> None:
    """An HTML 403 on /gw/refresh must not escalate into a login against the same WAF.

    The refresh raises a transient HelloFreshError; the refresh-then-login orchestration
    only falls back to login on a real HelloFreshAuthError, so no /gw/login is attempted
    and the existing refresh token is kept.
    """
    posts: list[str] = []

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            return _AuthFlowResponse(
                403,
                text=_BOT_BLOCK_HTML,
                headers={"Content-Type": "text/html"},
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="stale",
        refresh_token="R-live",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError) as excinfo:
        loop.run_until_complete(client._async_refresh_access_token(force=True))

    assert not isinstance(excinfo.value, HelloFreshAuthError)
    assert isinstance(excinfo.value, HelloFreshBotBlockedError)
    assert posts == [posts[0]] and posts[0].endswith("/gw/refresh")  # no login fallback
    assert client._refresh_token == "R-live"  # refresh token preserved

    with pytest.raises(HelloFreshBotBlockedError, match="retry in"):
        loop.run_until_complete(client._tokens.async_force_refresh_if_unchanged("stale"))
    assert len(posts) == 1  # a reactive 401 must not bypass the cooldown


def test_bot_block_backoff_grows_and_is_shared_across_entries(monkeypatch) -> None:
    """Blocked auth attempts pause all entries on one session until a full auth succeeds."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    clock = [1000.0]
    monkeypatch.setattr(token_manager, "monotonic", lambda: clock[0])
    posts: list[str] = []
    login_results = [403, 403, 200, 403]

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            status = login_results.pop(0)
            if status == 403:
                return _AuthFlowResponse(403, headers={"cf-mitigated": "challenge"})
            return _AuthFlowResponse(200, {"access_token": "user-token"})

    session = DummySession()
    first = HelloFreshClient(session=session, username="first@example.com", password="pw")  # type: ignore[arg-type]
    second = HelloFreshClient(session=session, username="second@example.com", password="pw")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(first._async_login(force=True))
    assert len(posts) == 2
    assert first._tokens._block_backoff.next_attempt_at == 1300
    assert first._tokens._block_backoff.record_block() == 300
    assert first._tokens._block_backoff.next_attempt_at == 1300

    with pytest.raises(HelloFreshBotBlockedError, match="retry in 300 seconds"):
        loop.run_until_complete(second._async_login(force=True))
    assert len(posts) == 2

    clock[0] = 1300
    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(second._async_login(force=True))
    assert len(posts) == 4
    assert first._tokens._block_backoff.next_attempt_at == 1900

    clock[0] = 1899
    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(first._async_login(force=True))
    assert len(posts) == 4

    clock[0] = 1900
    loop.run_until_complete(first._async_login(force=True))
    assert len(posts) == 6
    assert first._tokens._block_backoff.consecutive_blocks == 0

    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(second._async_login(force=True))
    assert len(posts) == 8
    assert first._tokens._block_backoff.next_attempt_at == 2200


def test_bot_block_backoff_caps_at_one_hour(monkeypatch) -> None:
    """Repeated blocks cannot make the pause grow without bound."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    clock = [1000.0]
    monkeypatch.setattr(token_manager, "monotonic", lambda: clock[0])
    backoff = token_manager._AuthBlockBackoff()
    for expected in (300, 600, 1200, 2400, 3600, 3600):
        assert backoff.record_block() == expected
        clock[0] += expected
    assert backoff.consecutive_blocks == 5


def test_backoff_is_shared_across_distinct_entry_sessions_on_one_loop() -> None:
    """Cookie isolation must still preserve an IP-wide pause across HA entries.

    The pause is per HelloFresh site: a block on one country's host leaves the others alone.
    """
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    loop = asyncio.new_event_loop()

    class DummySession:
        def __init__(self):
            self._loop = loop

    site = "https://www.hellofresh.com"
    first = token_manager._backoff_for_session(DummySession(), site)  # type: ignore[arg-type]
    second = token_manager._backoff_for_session(DummySession(), site)  # type: ignore[arg-type]
    other_site = token_manager._backoff_for_session(
        DummySession(),  # type: ignore[arg-type]
        "https://www.hellofresh.co.uk",
    )
    assert first is second
    assert other_site is not first
    loop.close()


_SIGNED_IN = {
    "access_token": "user-token",
    "refresh_token": "R-new",
    "expires_in": 1800,
    "refresh_expires_in": 5184000,
    "token_type": "Bearer",
}


def _challenge(status: int) -> _AuthFlowResponse:
    """Cloudflare's challenge, as it answers any request it challenges."""
    return _AuthFlowResponse(
        status,
        text="<!DOCTYPE html><title>Just a moment...</title>",
        headers={"cf-mitigated": "challenge", "content-type": "text/html"},
    )


@pytest.mark.parametrize("status", [200, 403, 429])
def test_a_challenged_app_token_does_not_stop_the_sign_in(monkeypatch, caplog, status) -> None:
    """Cloudflare can challenge the app token and not the sign-in, which doesn't need it."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    monkeypatch.setattr(token_manager, "monotonic", lambda: 1000.0)
    posts: list[str] = []

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url.rsplit("/gw/", 1)[1])
            if url.endswith("/gw/auth/token"):
                return _challenge(status)
            return _AuthFlowResponse(200, _SIGNED_IN)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING):
        loop.run_until_complete(client._async_login(force=True))

    assert posts == ["auth/token", "login"]
    assert client._access_token == "user-token"
    # No cooldown: only the sign-in's own answer can start one.
    assert client._tokens._block_backoff.consecutive_blocks == 0
    assert (
        f"app-token request was challenged by bot protection (HTTP {status}); "
        "signing in without it; cf-mitigated=challenge" in caplog.text
    )
    assert "sign-in succeeded although bot protection challenged the app-token request" in (
        caplog.text
    )


def test_a_sign_in_challenged_after_the_app_token_starts_one_cooldown(monkeypatch) -> None:
    """When Cloudflare challenges the sign-in too, its answer starts the cooldown, once."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    monkeypatch.setattr(token_manager, "monotonic", lambda: 1000.0)
    posts: list[str] = []

    class DummySession(_SignInPage):
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url.rsplit("/gw/", 1)[1])
            return _challenge(403)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_login(force=True))

    assert posts == ["auth/token", "login"]
    assert client._tokens._block_backoff.consecutive_blocks == 1
    assert client._tokens._block_backoff.next_attempt_at == 1300


def test_the_sign_in_page_is_loaded_first_like_a_browser() -> None:
    """A password sign-in loads the regional sign-in page as a top-level page first."""
    calls: list[tuple[str, str, dict]] = []

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            calls.append((method, url, headers or {}))
            return _AuthFlowResponse(
                200, text="<!doctype html>", headers={"content-type": "text/html"}
            )

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            calls.append(("POST", url, headers or {}))
            return _AuthFlowResponse(200, _SIGNED_IN)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="ca",
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_login(force=True))

    assert [(method, url) for method, url, _ in calls] == [
        ("GET", "https://www.hellofresh.ca/login"),
        ("POST", "https://www.hellofresh.ca/gw/auth/token"),
        ("POST", "https://www.hellofresh.ca/gw/login"),
    ]
    page = calls[0][2]
    assert page["Sec-Fetch-Mode"] == "navigate"
    assert page["Sec-Fetch-Dest"] == "document"
    assert page["Accept-Language"] == "en-CA,en;q=0.9"
    assert "Authorization" not in page


@pytest.mark.parametrize("page", ["challenge", "error", "timeout"])
def test_the_sign_in_page_never_stops_the_sign_in(monkeypatch, caplog, page) -> None:
    """A challenged, failed or unreachable sign-in page is logged and the sign-in goes on."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    monkeypatch.setattr(token_manager, "monotonic", lambda: 1000.0)
    posts: list[str] = []

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            if page == "timeout":
                raise TimeoutError
            if page == "error":
                return _AuthFlowResponse(502, text="<html>Bad gateway</html>")
            return _challenge(403)

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url.rsplit("/gw/", 1)[1])
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app-token"})
            return _AuthFlowResponse(200, _SIGNED_IN)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING):
        loop.run_until_complete(client._async_login(force=True))

    assert posts == ["auth/token", "login"]
    assert client._access_token == "user-token"
    assert client._tokens._block_backoff.consecutive_blocks == 0
    challenged = page == "challenge"
    assert ("sign-in page was challenged by bot protection (HTTP 403)" in caplog.text) is challenged
    assert (
        "sign-in succeeded although bot protection challenged the sign-in page" in caplog.text
    ) is (challenged)


def test_a_sign_in_past_two_challenges_names_both(caplog) -> None:
    """The success line names everything Cloudflare challenged on the way."""

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _challenge(403)

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _challenge(403)
            return _AuthFlowResponse(200, _SIGNED_IN)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING):
        loop.run_until_complete(client._async_login(force=True))

    assert (
        "sign-in succeeded although bot protection challenged the sign-in page and the "
        "app-token request" in caplog.text
    )


def test_challenges_before_the_sign_in_stay_out_of_the_log_without_diagnostics(caplog) -> None:
    """With authentication diagnostics off, the challenges are logged at debug level only."""

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _challenge(403)

        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            if url.endswith("/gw/auth/token"):
                return _challenge(403)
            return _AuthFlowResponse(200, _SIGNED_IN)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        username="user@example.com",
        password="pw",
        log_auth_diagnostics=False,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with caplog.at_level(logging.WARNING):
        loop.run_until_complete(client._async_login(force=True))

    assert client._access_token == "user-token"
    assert [
        record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING
    ] == []


def test_data_cloudflare_block_pauses_calls_without_refresh(monkeypatch) -> None:
    """A blocked data call does not retry through auth or reissue on the next poll."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    clock = [1000.0]
    monkeypatch.setattr(token_manager, "monotonic", lambda: clock[0])
    requests: list[str] = []
    blocked = [True]

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            requests.append(url)
            if blocked[0]:
                return _AuthFlowResponse(
                    403,
                    text="<html>Cloudflare challenge</html>",
                    headers={"content-type": "text/html", "cf-mitigated": "challenge"},
                )
            return _AuthFlowResponse(200, {"ok": True})

        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            raise AssertionError("a data challenge must not trigger token refresh")

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="user-token",
        refresh_token="refresh-token",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_api_request("GET", "/api/example"))
    with pytest.raises(HelloFreshBotBlockedError, match="retry in"):
        loop.run_until_complete(client._async_api_request("GET", "/api/example"))
    assert len(requests) == 1

    clock[0] = 1300
    blocked[0] = False
    loop.run_until_complete(client._async_api_request("GET", "/api/example"))
    assert len(requests) == 2
    assert client._tokens._block_backoff.consecutive_blocks == 1
    blocked[0] = True
    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_api_request("GET", "/api/example"))
    assert client._tokens._block_backoff.next_attempt_at == 1900


_JSON_HEADERS = {"Content-Type": "application/json"}


def test_public_html_pages_do_not_trip_the_bot_backoff() -> None:
    """A website page is HTML by design; loading one must not pause every request.

    Regression (4.01): every HTML response counted as a Cloudflare block, so the build-id
    scrape behind All Recipes and the public-menu fallback paused auth and data for every
    account, for 5 minutes doubling to an hour.
    """

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _AuthFlowResponse(
                200,
                text='<!doctype html><html><script>{"buildId":"build-7"}</script></html>',
                headers={"Content-Type": "text/html; charset=utf-8"},
            )

    client = HelloFreshClient(session=DummySession(), access_token="t")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    assert loop.run_until_complete(client._async_get_build_id()) == "build-7"
    loop.run_until_complete(client._async_get_public_menu_data())
    # The page parse runs in a worker thread; join it so no thread outlives the test.
    loop.run_until_complete(loop.shutdown_default_executor())
    client._tokens.raise_if_bot_blocked()  # no cooldown was started
    assert client._tokens._block_backoff.consecutive_blocks == 0


@pytest.mark.parametrize("curl_headers", [False, True])
def test_public_menu_page_loads_as_a_chrome_navigation(monkeypatch, curl_headers: bool) -> None:
    """The public menu goes through the Chrome-impersonating transport as a page load.

    It used to be the one request sent on aiohttp's fingerprint, which a strict Cloudflare
    region answers with a 403 -- and that block then paused the entry's auth and data calls.
    """
    from custom_components.hellofresh import client_menus  # noqa: PLC0415

    calls: list[dict] = []

    async def fake_async_request(session, method, url, **kwargs):
        calls.append({"method": method, "url": url, **kwargs})
        return _AuthFlowResponse(
            200, text="<!doctype html><html></html>", headers={"Content-Type": "text/html"}
        )

    monkeypatch.setattr(client_menus, "async_request", fake_async_request)
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="be",
        access_token="t",
        use_curl_cffi_headers=curl_headers,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_get_public_menu_data())
    loop.run_until_complete(loop.shutdown_default_executor())

    (call,) = calls
    assert call["method"] == "GET"
    assert call["url"] == "https://www.hellofresh.be/menus"
    assert call["navigation"] is True
    assert call["use_curl_cffi_headers"] is curl_headers
    headers = {name.lower(): value for name, value in call["headers"].items()}
    assert headers["sec-fetch-mode"] == "navigate"
    assert headers["sec-fetch-site"] == "none"
    assert headers["sec-fetch-user"] == "?1"
    assert headers["sec-fetch-dest"] == "document"
    assert headers["upgrade-insecure-requests"] == "1"
    assert headers["priority"] == "u=0, i"
    assert headers["accept"].startswith("text/html,")
    assert headers["accept-language"].startswith("nl-BE,")
    # A typed-URL page load carries no credentials, origin, referer or cache directives.
    for absent in ("authorization", "origin", "referer", "cache-control", "pragma"):
        assert absent not in headers


def test_data_requests_send_the_web_apps_fetch_headers() -> None:
    """Every /gw call carries what Chrome sends for the web app's fetch(), and nothing else.

    Captured Chrome sends Accept */*, the viewport hints and fresh tracing ids on every /gw
    call, Origin only when the method is not GET, and no cache headers outside a DevTools
    "Disable cache" session.
    """
    sent: list[tuple[str, dict]] = []

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            sent.append((method, {name.lower(): value for name, value in headers.items()}))
            return _AuthFlowResponse(200, {"ok": True})

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="be",
        access_token="t",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_api_request("GET", "/gw/example"))
    loop.run_until_complete(client._async_api_request("GET", "/gw/example"))
    loop.run_until_complete(client._async_api_request("POST", "/gw/example", json_payload={"a": 1}))

    (_, first), (_, second), (_, post) = sent
    for headers in (first, post):
        assert headers["accept"] == "*/*"
        assert headers["authorization"] == "Bearer t"
        assert headers["dpr"] == "1" and headers["viewport-width"] == "1280"
        assert headers["sec-fetch-mode"] == "cors" and headers["priority"] == "u=1, i"
        assert headers["accept-language"].startswith("nl-BE,")
        assert not {"cache-control", "pragma"} & set(headers)
    assert "origin" not in first
    assert post["origin"] == "https://www.hellofresh.be"
    assert first["traceparent"] != second["traceparent"]
    assert first["x-request-id"] != second["x-request-id"]
    assert first["traceparent"].split("-")[1] == first["x-b3-traceid"]


def test_a_refused_request_carries_its_http_status() -> None:
    """A rate limit (429) is told apart from other failures by the error's status."""

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _AuthFlowResponse(
                429, {"error": "too many requests"}, headers={"Content-Type": "application/json"}
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="t",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError) as raised:
        loop.run_until_complete(
            client._async_api_request("POST", "/gw/cookbook/v1/internal-recipes/search")
        )

    assert raised.value.status == 429
    assert HelloFreshError("no answer").status is None


def test_website_requests_look_like_the_browsers_own() -> None:
    """A page loads as a navigation; a Next.js data route as the router's fetch().

    Neither carries the /gw API client's headers: no token, no tracing ids, no feature
    headers, no Origin.
    """
    sent: dict[str, dict] = {}

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            sent[url.split("hellofresh.be", 1)[1]] = {
                name.lower(): value for name, value in headers.items()
            }
            return _AuthFlowResponse(200, {"ok": True}, headers={"Content-Type": "text/html"})

    client = HelloFreshClient(session=DummySession(), country="be", access_token="t")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_api_request("GET", "/recipes", authenticated=False))
    loop.run_until_complete(
        client._async_api_request("GET", "/_next/data/build/recipes.json", authenticated=False)
    )

    page, data = sent["/recipes"], sent["/_next/data/build/recipes.json"]
    assert page["sec-fetch-mode"] == "navigate" and page["priority"] == "u=0, i"
    assert data["x-nextjs-data"] == "1"
    assert data["accept"] == "*/*" and data["sec-fetch-mode"] == "cors"
    for headers in (page, data):
        for absent in ("authorization", "traceparent", "x-request-id", "x-market-api-version"):
            assert absent not in headers
        assert "origin" not in headers


def test_catalog_refreshes_a_rotated_build_id_through_the_real_request_path() -> None:
    """A data route's 404 reaches the caller, so a rotated build id is re-scraped.

    The request path used to raise on every 404, so the refresh-and-retry never ran outside
    tests that stubbed it: each catalog call went 404, then the page HTML, until a restart.
    """
    requested: list[str] = []

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            path = url.split("hellofresh.com", 1)[1]
            requested.append(path)
            if path == "/recipes":
                return _AuthFlowResponse(
                    200,
                    text='<html>{"buildId":"fresh-build"}</html>',
                    headers={"Content-Type": "text/html"},
                )
            if path.startswith("/_next/data/stale-build/"):
                return _AuthFlowResponse(
                    404, text="<html>Not found</html>", headers={"Content-Type": "text/html"}
                )
            return _AuthFlowResponse(200, {"pageProps": {"ok": True}})

    client = HelloFreshClient(session=DummySession(), access_token="t")  # type: ignore[arg-type]
    client._build_id = "stale-build"
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    payload = loop.run_until_complete(client._async_get_catalog_json("recipes.json"))

    assert payload == {"pageProps": {"ok": True}}
    assert client._build_id == "fresh-build"
    assert requested == [
        "/_next/data/stale-build/recipes.json",
        "/recipes",
        "/_next/data/fresh-build/recipes.json",
    ]
    client._tokens.raise_if_bot_blocked()  # the 404 page was not taken for a block


def test_public_menu_connection_error_leaves_the_poll_running(monkeypatch) -> None:
    """A dropped connection on the page load is a normal fallback failure, not a crash."""
    from aiohttp import ClientError  # noqa: PLC0415

    from custom_components.hellofresh import client_menus  # noqa: PLC0415

    async def failing_async_request(session, method, url, **kwargs):
        raise ClientError("curl_cffi GET request failed: Timeout")

    monkeypatch.setattr(client_menus, "async_request", failing_async_request)
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with pytest.raises(HelloFreshError, match="could not connect"):
        loop.run_until_complete(client._async_get_public_menu_data())
    assert (
        loop.run_until_complete(client._async_load_public_menu_fallback(HelloFreshAccountData()))
        is False
    )


@pytest.mark.parametrize(
    ("status", "response_headers"),
    [
        (403, {"Content-Type": "text/html"}),
        (200, {"Content-Type": "text/html", "cf-mitigated": "challenge"}),
    ],
)
def test_public_page_cloudflare_block_still_trips_the_backoff(status, response_headers) -> None:
    """A blocking status or an explicit challenge marker on a website page is still a block."""

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _AuthFlowResponse(status, text=_BOT_BLOCK_HTML, headers=response_headers)

    client = HelloFreshClient(session=DummySession(), access_token="t")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_api_request("GET", "/recipes", authenticated=False))
    assert client._tokens._block_backoff.consecutive_blocks == 1


@pytest.mark.parametrize("failure", ["http_503", "transport_error"])
def test_proactive_refresh_transient_failure_keeps_using_the_valid_token(failure: str) -> None:
    """A 5xx or network error on /gw/refresh must not fail a request the current token can serve."""
    from aiohttp import ClientError  # noqa: PLC0415

    posts: list[str] = []
    sent_auth: list[str] = []

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            if failure == "transport_error":
                raise ClientError("connection reset")
            return _AuthFlowResponse(503, text='{"error":"unavailable"}', headers=_JSON_HEADERS)

        async def request(self, method, url, params=None, json=None, headers=None):
            sent_auth.append(headers["Authorization"])
            return _AuthFlowResponse(200, {"ok": True})

    now = int(datetime.now(timezone.utc).timestamp())
    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="still-valid",
        refresh_token="R",
        token_issued_at=now - 1000,  # past half-life, 800 s left
        token_expires_in=1800,
        refresh_expires_in=5184000,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    response = loop.run_until_complete(client._async_api_request("GET", "/gw/example"))

    assert response.status == 200
    assert sent_auth == ["Bearer still-valid"]
    assert len(posts) == 1 and posts[0].endswith("/gw/refresh")
    assert client._refresh_token == "R"


def test_proactive_refresh_bot_block_still_pauses_requests() -> None:
    """A blocked refresh is not papered over by the still-valid token: the block pauses all calls."""

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            return _AuthFlowResponse(
                403, text=_BOT_BLOCK_HTML, headers={"Content-Type": "text/html"}
            )

        async def request(self, method, url, params=None, json=None, headers=None):
            raise AssertionError("a blocked refresh must not be followed by a data call")

    now = int(datetime.now(timezone.utc).timestamp())
    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="still-valid",
        refresh_token="R",
        token_issued_at=now - 1000,
        token_expires_in=1800,
        refresh_expires_in=5184000,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with pytest.raises(HelloFreshBotBlockedError):
        loop.run_until_complete(client._async_api_request("GET", "/gw/example"))


@pytest.mark.parametrize(
    ("scenario", "expected_posts", "expected_retry_posts"),
    [
        ("refresh_unavailable", ["refresh"], ["refresh"]),
        # A refused refresh token and a refused password are never posted a second time.
        ("refresh_and_login_rejected", ["refresh", "auth/token", "login"], []),
    ],
)
def test_failed_proactive_refresh_is_not_repeated_by_queued_requests(
    monkeypatch, scenario: str, expected_posts: list[str], expected_retry_posts: list[str]
) -> None:
    """One failed refresh per poll, not one per concurrent request.

    Every request waiting on the refresh used to repeat a failed attempt; with stored
    credentials a single poll sent a burst of password logins.
    """
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    clock = [1000.0]
    monkeypatch.setattr(token_manager, "monotonic", lambda: clock[0])
    posts: list[str] = []

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            await asyncio.sleep(0)  # real lock contention
            posts.append(url.rsplit("/gw/", 1)[-1])
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app"})
            if scenario == "refresh_unavailable":
                return _AuthFlowResponse(503, text='{"error":"unavailable"}', headers=_JSON_HEADERS)
            return _AuthFlowResponse(401, text='{"error":"invalid_grant"}', headers=_JSON_HEADERS)

        async def request(self, method, url, params=None, json=None, headers=None):
            await asyncio.sleep(0)
            return _AuthFlowResponse(200, {"ok": True})

    now = int(datetime.now(timezone.utc).timestamp())
    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="still-valid",
        refresh_token="R",
        token_issued_at=now - 1000,
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def poll():
        return await asyncio.gather(
            *(client._async_api_request("GET", f"/gw/x{i}") for i in range(6))
        )

    responses = loop.run_until_complete(poll())
    assert [r.status for r in responses] == [200] * 6
    assert posts == expected_posts

    # Once the reuse window has passed, the next request makes a real attempt again, unless
    # HelloFresh's answer was final.
    clock[0] += 61
    loop.run_until_complete(client._async_api_request("GET", "/gw/again"))
    assert posts == expected_posts + expected_retry_posts


def test_failed_reactive_refresh_is_not_repeated_by_concurrent_401s(monkeypatch) -> None:
    """Concurrent 401s share one failed refresh-and-login rather than each running their own."""
    from custom_components.hellofresh import token_manager  # noqa: PLC0415

    monkeypatch.setattr(token_manager, "monotonic", lambda: 1000.0)
    posts: list[str] = []

    class DummySession:
        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            await asyncio.sleep(0)
            posts.append(url.rsplit("/gw/", 1)[-1])
            if url.endswith("/gw/auth/token"):
                return _AuthFlowResponse(200, {"access_token": "app"})
            return _AuthFlowResponse(401, text='{"error":"invalid_grant"}', headers=_JSON_HEADERS)

        async def request(self, method, url, params=None, json=None, headers=None):
            await asyncio.sleep(0)
            return _AuthFlowResponse(401, text='{"error":"invalid_token"}', headers=_JSON_HEADERS)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="revoked",
        refresh_token="R",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="wrong",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    async def poll():
        return await asyncio.gather(
            *(client._async_api_request("GET", f"/gw/x{i}") for i in range(6)),
            return_exceptions=True,
        )

    results = loop.run_until_complete(poll())
    assert all(isinstance(result, HelloFreshAuthError) for result in results)
    assert posts == ["refresh", "auth/token", "login"]


def test_data_403_with_a_valid_token_is_not_an_auth_failure() -> None:
    """403 means "not allowed", not "token expired": no refresh-token rotation and no reauth."""

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _AuthFlowResponse(403, text='{"error":"forbidden"}', headers=_JSON_HEADERS)

        async def post(self, url, params=None, json=None, headers=None, **_kwargs):
            raise AssertionError("a 403 on a valid token must not spend a refresh")

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="valid",
        refresh_token="R",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with pytest.raises(HelloFreshError, match="HTTP 403") as excinfo:
        loop.run_until_complete(client._async_api_request("GET", "/gw/benefit-pass/v1/pricing"))
    assert not isinstance(excinfo.value, HelloFreshAuthError)
    assert client._refresh_token == "R"


def test_data_403_with_an_expired_token_is_still_an_auth_failure() -> None:
    """A 403 on an expired token that cannot be renewed still asks for reauthentication."""

    class DummySession:
        async def request(self, method, url, params=None, json=None, headers=None):
            return _AuthFlowResponse(403, text='{"error":"forbidden"}', headers=_JSON_HEADERS)

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        access_token="expired",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()) - 3600,
        token_expires_in=1800,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    with pytest.raises(HelloFreshAuthError):
        loop.run_until_complete(client._async_api_request("GET", "/gw/example"))


def test_upcoming_deliveries_prefers_last_successful_endpoint() -> None:
    """After one endpoint succeeds, the next poll should try it first (sticky probing)."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", locale="en-US")

    # The first two candidate paths 404; the third (upcoming-deliveries + from) returns weeks.
    winning_params_key = "from,subscription"

    class DummyResponse:
        status = 200

    calls: list[str] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        param_keys = ",".join(sorted(params)) if params else ""
        calls.append(f"{path}?{param_keys}")
        if path == "/gw/my-deliveries/upcoming-deliveries" and param_keys == winning_params_key:
            return DummyResponse()
        raise HelloFreshError("HTTP 404", status=404)

    async def fake_response_json(_response):
        return {"weeks": [{"id": "2026-W25", "deliveryDate": "2026-06-19"}]}

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    weeks_1, _ = loop.run_until_complete(client._async_get_upcoming_deliveries(subscription))
    assert weeks_1  # found via the third candidate
    first_poll_calls = len(calls)
    assert first_poll_calls >= 3  # it had to probe past the earlier candidates

    calls.clear()
    # A new poll resets the per-poll shared-GET memo (async_get_account_data does this);
    # simulate that boundary so the second call issues real requests again.
    client._shared_get_tasks = {}
    weeks_2, _ = loop.run_until_complete(client._async_get_upcoming_deliveries(subscription))
    assert weeks_2
    # Second poll hits the remembered winner on the very first request — no wasted probes.
    assert calls[0] == f"/gw/my-deliveries/upcoming-deliveries?{winning_params_key}"
    assert len(calls) == 1


def test_cart_price_is_cached_for_identical_request() -> None:
    """An unchanged cart-pricing request must not be re-POSTed on the next poll."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(subscription_id="sub-1", account_id="42", locale="en-US")
    week = HelloFreshWeek(week_id="2026-W25", display_name="W25", subscription_id="sub-1")

    post_count = 0

    async def fake_build(_sub, _week):
        return {"boxSize": 2, "products": [{"handle": "X"}]}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        nonlocal post_count
        post_count += 1
        return object()

    async def fake_response_json(_response):
        return {"grandTotal": 97.5, "currency": "USD"}

    client._build_cart_price_payload = lambda _s, _w: {  # type: ignore[method-assign]
        "boxSize": 2,
        "products": [{"handle": "X"}],
    }
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    first = loop.run_until_complete(client._async_get_cart_price_for_week(subscription, week))
    second = loop.run_until_complete(client._async_get_cart_price_for_week(subscription, week))

    assert first == second == {"grandTotal": 97.5, "currency": "USD"}
    assert post_count == 1  # second call served from cache, no second POST


def test_cart_price_cache_is_fifo_bounded() -> None:
    """The pricing cache must not grow without bound over the client's lifetime."""
    from custom_components.hellofresh.client_pricing import _CART_PRICE_CACHE_MAX

    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    for i in range(_CART_PRICE_CACHE_MAX + 10):
        client._store_cart_price(f"key-{i}", {"grandTotal": i})

    assert len(client._cart_price_cache) == _CART_PRICE_CACHE_MAX
    # Oldest keys were evicted; the most recent ones remain.
    assert "key-0" not in client._cart_price_cache
    assert f"key-{_CART_PRICE_CACHE_MAX + 9}" in client._cart_price_cache


def test_order_price_falls_back_to_calculate_when_cart_price_has_no_total() -> None:
    """When the cart-price endpoint yields no total, /gw/calculate supplies it."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        raw={"customerPlanId": "plan-1", "sku": "US-CBU-3-2-0", "postcode": "01103"},
    )
    week = HelloFreshWeek(
        week_id="2026-W27",
        display_name="W27",
        subscription_id="1000001",
        raw={"deliveryOption": {"handle": "US-1-0800-2000"}},
    )
    order = HelloFreshOrder(order_id="o-1", week_id="2026-W27", status="scheduled")

    calls: list[str] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        calls.append(path)
        return object()

    async def fake_response_json(_response):
        # Cart-price endpoint answers without a recognizable total; calculate supplies one.
        if calls[-1].endswith("/price"):
            return {"unrelated": True}
        return {"grandTotal": 88.25, "currency": "USD"}

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_apply_order_price(subscription, week, order))

    assert any(p == "/gw/calculate" for p in calls)
    assert order.total_price == 88.25
    assert order.currency == "USD"


def test_enrich_selected_plan_price_reads_recurring_grand_total() -> None:
    """The plan-price enrichment posts the recurring /gw/calculate and stores grandTotal."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        # Real subscription shape from the HAR: the delivery-option handle lives under
        # deliveryOption.handle, while productType.handle ALSO holds the product SKU. A blind
        # nested "handle" lookup would wrongly use the SKU as the delivery option.
        raw={
            "customerPlanId": "plan-1",
            "product": {"sku": "US-CBU-3-2-0"},
            "productType": {"handle": "US-CBU-3-2-0"},
            "deliveryOption": {"handle": "US-1-0800-2000"},
            "shippingAddress": {"postcode": "01103"},
        },
    )

    requests: list[dict[str, object | None]] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        requests.append({"method": method, "path": path, "json_payload": json_payload})
        return object()

    async def fake_response_json(_response):
        # grandTotal already includes shipping (subTotal 65.94 + shippingAmount 10.99).
        return {
            "grandTotal": 76.93,
            "subTotal": 65.94,
            "shippingAmount": 10.99,
            "currency": "USD",
        }

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    data = HelloFreshAccountData()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_enrich_selected_plan_price(data, [subscription]))

    # Single recurring calculate call, with no per-week product (plan-level pricing).
    assert [r["path"] for r in requests] == ["/gw/calculate"]
    payload = requests[0]["json_payload"]
    assert isinstance(payload, dict)
    assert payload["isRecurring"] is True
    assert payload["planID"] == "plan-1"
    assert payload["products"] == [{"handle": "US-CBU-3-2-0", "deliveryOption": "US-1-0800-2000"}]
    assert data.selected_plan_total_price == 76.93
    assert data.selected_plan_total_price_currency == "USD"


def test_enrich_selected_plan_price_skips_when_payload_cannot_be_built() -> None:
    """With insufficient subscription metadata, no request is made and the price stays None."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    # Missing customerPlanId / sku / handle -> _build_calculate_payload returns None.
    subscription = HelloFreshSubscription(subscription_id="1000001", account_id="20000001")

    called = False

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        nonlocal called
        called = True
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    data = HelloFreshAccountData()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_enrich_selected_plan_price(data, [subscription]))

    assert called is False
    assert data.selected_plan_total_price is None
    assert data.selected_plan_total_price_currency is None


def _client_with_known_week(week: HelloFreshWeek) -> HelloFreshClient:
    """Return a client whose loaded account data contains ``week``."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._last_account_data = HelloFreshAccountData(weeks=[week]).finalize()
    return client


def test_skip_week_uses_verified_delivery_status_patch() -> None:
    """Skip should PATCH delivery_dates with status PAUSED (the HAR-verified shape)."""
    week = HelloFreshWeek(
        week_id="2026-W30",
        display_name="W30",
        subscription_id="1000001",
        raw={
            "cutoffDate": "2026-07-15T23:59:59-0700",
            "deliveryDate": "2026-07-20T12:00:00-0700",
        },
    )
    client = _client_with_known_week(week)

    captured: dict[str, object] = {}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        captured.update(method=method, path=path, params=params, json_payload=json_payload)
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_skip_week("2026-W30"))

    assert captured["method"] == "PATCH"
    assert captured["path"] == "/gw/api/subscriptions/1000001/delivery_dates/2026-W30"
    assert captured["json_payload"] == {
        "delivery": {
            "cutoffDate": "2026-07-15T23:59:59-0700",
            "deliveryDate": "2026-07-20T12:00:00-0700",
            "status": "PAUSED",
            "subscriptionId": "1000001",
            "id": "2026-W30",
        }
    }


def test_unskip_week_sets_status_running() -> None:
    """Unskip should PATCH the same endpoint with status RUNNING."""
    week = HelloFreshWeek(
        week_id="2026-W30",
        display_name="W30",
        subscription_id="1000001",
        is_skipped=True,
        raw={
            "cutoffDate": "2026-07-15T23:59:59-0700",
            "deliveryDate": "2026-07-20T12:00:00-0700",
        },
    )
    client = _client_with_known_week(week)

    captured: dict[str, object] = {}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        captured.update(method=method, json_payload=json_payload)
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_unskip_week("2026-W30"))

    assert captured["method"] == "PATCH"
    assert captured["json_payload"]["delivery"]["status"] == "RUNNING"  # type: ignore[index]


def test_skip_week_without_a_delivery_date_is_refused_without_a_request() -> None:
    """The verified PATCH needs the week's delivery date; without one nothing is sent.

    It used to fall back to a matrix of guessed endpoints no capture has shown, sending writes
    nobody has seen HelloFresh accept.
    """
    week = HelloFreshWeek(week_id="2026-W30", display_name="W30", subscription_id="1000001")
    client = _client_with_known_week(week)

    paths: list[str] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        paths.append(path)
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshNotImplementedError, match="no delivery date"):
        loop.run_until_complete(client.async_skip_week("2026-W30"))
    assert paths == []


def test_skip_week_without_cutoff_still_uses_the_status_patch() -> None:
    """A missing cutoff no longer abandons the verified PATCH; the field is just left out.

    HelloFresh's Android app sends ``{"delivery": {"id", "status", "deliveryDate"}}`` with no
    ``cutoffDate`` for both skip and unskip.
    """
    week = HelloFreshWeek(
        week_id="2026-W30",
        display_name="W30",
        subscription_id="1000001",
        raw={"deliveryDate": "2026-07-27T12:00:00-0700", "id": "2026-W30"},
    )
    client = _client_with_known_week(week)
    sent: list[tuple[str, str, object]] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        sent.append((method, path, json_payload))
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_skip_week("2026-W30"))

    assert len(sent) == 1
    method, path, body = sent[0]
    assert (method, path) == ("PATCH", "/gw/api/subscriptions/1000001/delivery_dates/2026-W30")
    assert body == {
        "delivery": {
            "deliveryDate": "2026-07-27T12:00:00-0700",
            "status": "PAUSED",
            "subscriptionId": "1000001",
            "id": "2026-W30",
        }
    }


def test_reschedule_week_posts_oneoff_with_verified_body() -> None:
    """Reschedule should POST /oneoff with the HAR-verified body shape."""
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="W26",
        subscription_id="1000001",
        allowed_actions={"oneOffChange": True},
    )
    client = _client_with_known_week(week)
    captured: dict[str, object] = {}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        captured.update(method=method, path=path, params=params, json_payload=json_payload)
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_change_one_off_delivery("2026-W26", "US-2-0800-2000"))

    assert captured["method"] == "POST"
    assert captured["path"] == "/gw/api/subscriptions/1000001/oneoff"
    assert captured["json_payload"] == {
        "id": "1000001",
        "delivery_option": "US-2-0800-2000",
        "week": "2026-W26",
        "source": "reschedule-delivery-feature",
    }


def test_reschedule_week_blocked_when_capability_absent() -> None:
    """Reschedule must refuse when the week disallows one-off changes."""
    week = HelloFreshWeek(
        week_id="2026-W26",
        display_name="W26",
        subscription_id="1000001",
        allowed_actions={"oneOffChange": False},
    )
    client = _client_with_known_week(week)

    async def fake_api_request(*a, **k):  # pragma: no cover - must not be called
        raise AssertionError("no request should be sent when capability is absent")

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshNotImplementedError):
        loop.run_until_complete(client.async_change_one_off_delivery("2026-W26", "US-2-0800-2000"))


def test_change_delivery_weekday_patches_the_subscription() -> None:
    """Weekday change PATCHes the subscription (HAR 42), not the inferred plans endpoint.

    This test previously asserted ``POST /gw/api/plans/{id}/changePlanDeliveryDetails``, a shape
    that had never been observed in any capture. Capture 42 recorded the real web app making this
    change and it uses ``PATCH /gw/api/subscriptions/{id}``. Full contract lives in
    ``test_delivery_weekday_har42.py``; this keeps the original call site covered.
    """
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._cached_subscriptions = [
        HelloFreshSubscription(
            subscription_id="1000001",
            account_id="20000001",
            raw={"customerPlanId": "plan-1"},
        )
    ]
    captured: dict[str, object] = {}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        captured.update(method=method, path=path, json_payload=json_payload)
        return object()

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_change_delivery_weekday("US-1-0800-2000", 1))

    assert captured["method"] == "PATCH"
    assert captured["path"] == "/gw/api/subscriptions/1000001"
    assert captured["json_payload"] == {
        "subscription": {"id": "1000001", "deliveryTime": "US-1-0800-2000"}
    }


def test_authenticated_requests_send_feature_headers() -> None:
    """Authenticated reads should carry the HAR-observed market/feature headers."""
    client = HelloFreshClient(
        session=_HeaderCapturingSession(),  # type: ignore[arg-type]
        country="be",
        access_token="tok",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
    )
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_api_get("/gw/api/customers/me/subscriptions"))

    sent = client._session.last_headers  # type: ignore[attr-defined]
    assert sent["X-Market-API-Version"] == "2"
    assert sent["X-Food-Categorization"] == "v1"
    assert sent["x-sort-variations-by-quantity"] == "true"
    assert "Mozilla/5.0" in sent["User-Agent"]
    assert sent["Accept-Language"].startswith("nl-BE,nl;q=0.9")


class _HeaderCapturingSession:
    """Session stub that records the headers of the last request."""

    def __init__(self) -> None:
        self.last_headers: dict[str, str] = {}

    async def request(self, method, url, params=None, json=None, headers=None):
        self.last_headers = dict(headers or {})

        class _Resp:
            status = 200

        return _Resp()


def test_async_ensure_token_fresh_skips_when_token_has_life() -> None:
    """A token that is comfortably valid must not be refreshed by the timer helper."""
    posts: list[object] = []

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            posts.append(url)
            raise AssertionError("refresh should not be attempted for a healthy token")

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="healthy-token",
        refresh_token="refresh-123",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_ensure_token_fresh())

    assert posts == []
    assert client._access_token == "healthy-token"


def test_diagnostics_redacts_all_credential_fields() -> None:
    """Long-lived credentials and account login details must be in the redaction set."""
    from custom_components.hellofresh.const import (
        CONF_ACCESS_TOKEN,
        CONF_PASSWORD,
        CONF_REFRESH_TOKEN,
        CONF_USERNAME,
    )
    from custom_components.hellofresh.diagnostics import TO_REDACT

    for key in (
        CONF_ACCESS_TOKEN,
        CONF_REFRESH_TOKEN,
        CONF_USERNAME,
        CONF_PASSWORD,
    ):
        assert key in TO_REDACT


def test_token_lifetime_seconds_exposes_configured_lifetime() -> None:
    """The client exposes the access token lifetime for the refresh-timer cadence."""
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="us",
        token_expires_in=1800,
    )
    assert client.token_lifetime_seconds == 1800


def test_refresh_token_expiry_anchors_to_refresh_issue_time_not_access_token() -> None:
    """The 60-day refresh-token clock must not slide on every access-token refresh.

    Bug: _refresh_token_expired used the access token's issued_at (reset every ~15 min),
    so the deadline slid forward forever and never fired. It must anchor to when the
    refresh token itself was issued.
    """
    now = int(datetime.now(timezone.utc).timestamp())
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="us",
        access_token="A",
        refresh_token="R",
        token_issued_at=now,
        token_expires_in=1800,
        refresh_expires_in=5184000,  # 60 days
        refresh_token_issued_at=now - 5184000 - 10,  # issued just over 60 days ago
    )
    # Access token is fresh, but the refresh token is past its own 60-day life.
    assert client._refresh_token_expired() is True

    # A refresh token issued recently is NOT expired, even with an old access-token time.
    client2 = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="us",
        access_token="A",
        refresh_token="R",
        token_issued_at=now - 3600,  # access token "issued" an hour ago
        token_expires_in=1800,
        refresh_expires_in=5184000,
        refresh_token_issued_at=now - 86400,  # refresh token issued 1 day ago
    )
    assert client2._refresh_token_expired() is False


def test_refresh_token_issued_at_defaults_to_login_issued_at() -> None:
    """Legacy entries without a separate refresh_token_issued_at fall back to issued_at."""
    now = int(datetime.now(timezone.utc).timestamp())
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="us",
        access_token="A",
        refresh_token="R",
        token_issued_at=now - 100,
        token_expires_in=1800,
        refresh_expires_in=5184000,
        # refresh_token_issued_at omitted -> should adopt token_issued_at
    )
    assert client._refresh_token_issued_at == now - 100
    expiry = client.refresh_token_expires_at
    assert expiry is not None
    assert int(expiry.timestamp()) == (now - 100) + 5184000


def test_rotation_resets_refresh_token_clock_and_persists_it() -> None:
    """When Auth0 returns a new refresh token, its 60-day clock resets to now and persists."""
    persisted: list[dict] = []

    class DummyResponse:
        def __init__(self, status: int, payload: dict) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            return DummyResponse(
                200,
                {
                    "access_token": "A_new",
                    "refresh_token": "R_new",  # rotation
                    "expires_in": 1800,
                    # Note: Auth0 commonly omits refresh_expires_in on refresh.
                },
            )

    old_issue = int(datetime.now(timezone.utc).timestamp()) - 40 * 86400
    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="A_old",
        refresh_token="R_old",
        token_issued_at=old_issue,
        token_expires_in=1800,
        refresh_expires_in=5184000,
        refresh_token_issued_at=old_issue,
        username="user@example.com",
        password="pw",
        token_refresh_callback=persisted.append,
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_refresh_access_token(force=True))

    now = int(datetime.now(timezone.utc).timestamp())
    # Refresh-token clock reset to ~now (was 40 days ago).
    assert client._refresh_token_issued_at is not None
    assert abs(client._refresh_token_issued_at - now) <= 2
    assert client._refresh_token == "R_new"
    # Persisted payload carries the new anchor so it survives a reboot.
    assert persisted
    assert abs(persisted[-1]["refresh_token_issued_at"] - now) <= 2


def test_rotation_does_not_swallow_server_refresh_expires_in() -> None:
    """An explicit refresh_expires_in from the server must replace the stored value.

    Bug: ``coerce_int(...) or self._refresh_expires_in`` discarded a returned 0 or any
    smaller value. Use an explicit None check instead.
    """

    class DummyResponse:
        def __init__(self, status: int, payload: dict) -> None:
            self.status = status
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

    class DummySession:
        async def post(self, url: str, params=None, json=None, headers=None, **_kwargs):
            return DummyResponse(
                200,
                {
                    "access_token": "A_new",
                    "expires_in": 1800,
                    "refresh_expires_in": 1000000,  # server shortens the RT lifetime
                },
            )

    client = HelloFreshClient(
        session=DummySession(),  # type: ignore[arg-type]
        country="us",
        access_token="A",
        refresh_token="R",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
        refresh_expires_in=5184000,
        username="user@example.com",
        password="pw",
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_refresh_access_token(force=True))

    assert client._refresh_expires_in == 1000000


def test_token_timing_falls_back_to_jwt_claims_for_bare_token() -> None:
    """A bare access token's iat/exp claims should populate expiry timing."""
    import base64
    import json

    def _make_jwt(claims: dict) -> str:
        def _segment(data: dict) -> str:
            return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

        header = _segment({"alg": "RS256", "typ": "JWT"})
        return f"{header}.{_segment(claims)}.signature"

    issued_at = int(datetime.now(timezone.utc).timestamp())
    expires_at = issued_at + 1800
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="us",
        access_token=_make_jwt({"iat": issued_at, "exp": expires_at}),
    )

    assert client.token_lifetime_seconds == 1800
    token_expiry = client.token_expires_at
    assert token_expiry is not None
    assert int(token_expiry.timestamp()) == expires_at
    # No refresh token was supplied, so the refresh-token expiry stays unknown.
    assert client.refresh_token_expires_at is None


def test_explicit_token_timing_takes_precedence_over_jwt() -> None:
    """Explicit issued-at/expires-in should not be overridden by JWT claims."""
    import base64
    import json

    def _make_jwt(claims: dict) -> str:
        def _segment(data: dict) -> str:
            return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

        header = _segment({"alg": "RS256", "typ": "JWT"})
        return f"{header}.{_segment(claims)}.signature"

    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        country="us",
        access_token=_make_jwt({"iat": 1, "exp": 2}),
        token_issued_at=1781271373,
        token_expires_in=1800,
    )
    assert client.token_lifetime_seconds == 1800


def test_token_refresh_interval_derives_cadence_from_lifetime() -> None:
    """The proactive refresh cadence sits well below the token lifetime, within bounds."""
    from datetime import timedelta

    from custom_components.hellofresh.coordinator import (
        MAX_TOKEN_REFRESH_INTERVAL,
        MIN_TOKEN_REFRESH_INTERVAL,
        _token_refresh_interval,
    )

    # 30-minute token -> refresh every ~7.5 min (a quarter of its life).
    assert _token_refresh_interval(1800) == timedelta(minutes=7, seconds=30)
    # A very short token clamps up to the 2-minute floor.
    assert _token_refresh_interval(120) == MIN_TOKEN_REFRESH_INTERVAL
    # A long token clamps down to the 10-minute ceiling.
    assert _token_refresh_interval(86400) == MAX_TOKEN_REFRESH_INTERVAL
    # Missing lifetime falls back to the default and still yields a valid interval.
    assert MIN_TOKEN_REFRESH_INTERVAL <= _token_refresh_interval(None) <= MAX_TOKEN_REFRESH_INTERVAL


def test_token_refresh_timer_never_lets_token_expire() -> None:
    """Regression: the timer must tick inside the refresh window before any expiry.

    The original 2/3-of-lifetime interval (20 min for a 30-min token) stepped over the
    narrow pre-expiry window, leaving the token dead for ~10 min each cycle. This
    simulates the real interaction between _token_refresh_interval (coordinator) and
    _token_expiring_soon (token manager) and asserts the token is never past expiry at a tick.
    """
    from custom_components.hellofresh.client import (
        _TOKEN_MIN_REMAINING_BEFORE_REFRESH,
        _TOKEN_REFRESH_AT_LIFETIME_FRACTION,
    )
    from custom_components.hellofresh.coordinator import _token_refresh_interval

    for lifetime in (600, 1800, 3600, 7200):
        interval = _token_refresh_interval(lifetime).total_seconds()

        def refresh_at(issued: float, life: int = lifetime) -> float:
            return min(
                issued + life * _TOKEN_REFRESH_AT_LIFETIME_FRACTION,
                issued + life - _TOKEN_MIN_REMAINING_BEFORE_REFRESH,
            )

        issued = 0.0
        for tick in range(1, 60):
            now = tick * interval
            assert now <= issued + lifetime, (
                f"token expired before refresh: lifetime={lifetime}, interval={interval}, "
                f"now={now}, expires={issued + lifetime}"
            )
            if now >= refresh_at(issued):
                issued = now


def test_async_unload_entry_without_a_coordinator() -> None:
    """Unload must not fail for an entry that never got a coordinator (no runtime_data)."""
    from types import SimpleNamespace

    from custom_components.hellofresh import async_unload_entry

    entry_id = "entry-abc"

    async def _unload_platforms(_entry, _platforms) -> bool:
        return True

    hass = SimpleNamespace(
        data={},
        config_entries=SimpleNamespace(async_unload_platforms=_unload_platforms),
    )
    entry = SimpleNamespace(entry_id=entry_id)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    assert loop.run_until_complete(async_unload_entry(hass, entry)) is True  # type: ignore[arg-type]


class _FakeEntry:
    """Minimal stand-in for a HA ConfigEntry."""

    def __init__(self, data: dict, options: dict | None = None) -> None:
        self.entry_id = "entry-1"
        self.data = data
        self.options = options or {}


class _FakeConfigEntries:
    """Records async_update_entry calls and applies them to the fake entry."""

    def __init__(self, entry=None) -> None:
        self.update_calls: list[dict] = []
        self._entry = entry

    def async_update_entry(self, entry, data=None, options=None) -> bool:
        call: dict = {}
        if data is not None:
            entry.data = data
            call["data"] = data
        if options is not None:
            entry.options = options
            call["options"] = options
        self.update_calls.append(call)
        return True

    def async_get_known_entry(self, _entry_id):
        return self._entry


def _fake_hass_for_entry(entry=None):
    from types import SimpleNamespace

    config_entries = _FakeConfigEntries(entry)
    hass = SimpleNamespace(data={}, config_entries=config_entries)
    return hass, config_entries


def test_heal_moves_legacy_credentials_from_options_into_data() -> None:
    """Entries that stored credentials in options must heal into data-only on load."""
    from custom_components.hellofresh import _heal_credential_storage
    from custom_components.hellofresh.const import (
        CONF_ACCESS_TOKEN,
        CONF_COUNTRY,
        CONF_REFRESH_TOKEN,
        CONF_SCAN_INTERVAL_MINUTES,
    )

    # data is missing the refresh token; options carries the real credentials (legacy state).
    entry = _FakeEntry(
        data={CONF_COUNTRY: "us", CONF_ACCESS_TOKEN: "A0"},
        options={
            CONF_ACCESS_TOKEN: "A0",
            CONF_REFRESH_TOKEN: "R0",
            CONF_SCAN_INTERVAL_MINUTES: 180,
        },
    )
    hass, _ = _fake_hass_for_entry()

    _heal_credential_storage(hass, entry)  # type: ignore[arg-type]

    # Refresh token is now in data; credentials are gone from options; preferences remain.
    assert entry.data[CONF_REFRESH_TOKEN] == "R0"
    assert CONF_REFRESH_TOKEN not in entry.options
    assert CONF_ACCESS_TOKEN not in entry.options
    assert entry.options[CONF_SCAN_INTERVAL_MINUTES] == 180


def test_heal_prefers_fresher_data_token_over_stale_options_token() -> None:
    """When both stores have a token, data wins (runtime refresh keeps data current)."""
    from custom_components.hellofresh import _heal_credential_storage
    from custom_components.hellofresh.const import (
        CONF_ACCESS_TOKEN,
        CONF_COUNTRY,
        CONF_REFRESH_TOKEN,
    )

    entry = _FakeEntry(
        data={CONF_COUNTRY: "us", CONF_ACCESS_TOKEN: "A_fresh", CONF_REFRESH_TOKEN: "R_fresh"},
        options={CONF_ACCESS_TOKEN: "A_stale", CONF_REFRESH_TOKEN: "R_stale"},
    )
    hass, _ = _fake_hass_for_entry()

    _heal_credential_storage(hass, entry)  # type: ignore[arg-type]

    assert entry.data[CONF_REFRESH_TOKEN] == "R_fresh"
    assert entry.data[CONF_ACCESS_TOKEN] == "A_fresh"
    assert CONF_REFRESH_TOKEN not in entry.options


def test_heal_is_noop_when_options_has_no_credentials() -> None:
    """A clean entry (no creds in options) must not be rewritten."""
    from custom_components.hellofresh import _heal_credential_storage
    from custom_components.hellofresh.const import (
        CONF_ACCESS_TOKEN,
        CONF_COUNTRY,
        CONF_SCAN_INTERVAL_MINUTES,
    )

    entry = _FakeEntry(
        data={CONF_COUNTRY: "us", CONF_ACCESS_TOKEN: "A0"},
        options={CONF_SCAN_INTERVAL_MINUTES: 180},
    )
    hass, config_entries = _fake_hass_for_entry()

    _heal_credential_storage(hass, entry)  # type: ignore[arg-type]

    assert config_entries.update_calls == []  # no rewrite


# ---------------------------------------------------------------------------
# Billing logic: _accumulate_order_prices
# ---------------------------------------------------------------------------


def _make_client() -> HelloFreshClient:
    """Return a minimal HelloFreshClient for unit-testing pure methods."""

    class _NullSession:
        pass

    return HelloFreshClient(session=_NullSession(), country="us")  # type: ignore[arg-type]


def _billing_item(
    subscription_id: str,
    delivery_date: str,
    grand_total: float,
    currency: str = "USD",
    created_at: str = "2026-06-11T00:00:00Z",
    order_nr: str = "30000000003",
) -> dict:
    return {
        "orderNr": order_nr,
        "grandTotal": grand_total,
        "currency": currency,
        "createdAt": created_at,
        "orderLines": [
            {
                "deliveryDate": delivery_date,
                "subscription": {"id": subscription_id},
            }
        ],
    }


def test_accumulate_order_prices_sums_multiple_charges_same_date() -> None:
    """Three charges for the same (subscription, delivery_date) must be summed, not deduped."""
    client = _make_client()
    items = [
        _billing_item("sub-1", "2026-06-15", 4.59),
        _billing_item("sub-1", "2026-06-15", 15.98),
        _billing_item("sub-1", "2026-06-15", 76.93),
    ]
    _, _, _, price_by_key, _ = client._accumulate_order_prices(items)

    assert ("sub-1", date(2026, 6, 15)) in price_by_key
    total, currency = price_by_key[("sub-1", date(2026, 6, 15))]
    assert round(total, 2) == 97.50
    assert currency == "USD"


def test_apply_prices_to_orders_sets_billed_total_and_survives_cart_overwrite() -> None:
    """The summed billing total is written to billed_total_price and is not clobbered by a later
    cart/estimate write to total_price (so the card can show the sensor-matching figure)."""
    client = _make_client()
    order = HelloFreshOrder(
        order_id="ord-1",
        week_id="2026-W25",
        status="open",
        subscription_id="sub-1",
        delivery_date=date(2026, 6, 15),
    )
    price_by_key = {("sub-1", date(2026, 6, 15)): (97.50, "USD")}

    client._apply_prices_to_orders([order], price_by_key)
    assert order.total_price == 97.50
    assert order.billed_total_price == 97.50
    assert order.billed_total_currency == "USD"

    # A later cart/calculate estimate overwrites total_price but must leave billed_total_price.
    order.total_price = 89.99
    assert order.billed_total_price == 97.50
    assert order.as_dict()["billed_total_price"] == 97.50


def test_accumulate_order_prices_separates_different_dates() -> None:
    """Charges for different delivery dates accumulate independently."""
    client = _make_client()
    items = [
        _billing_item("sub-1", "2026-06-08", 80.00, created_at="2026-06-01T00:00:00Z"),
        _billing_item("sub-1", "2026-06-15", 97.50),
    ]
    _, _, _, price_by_key, _ = client._accumulate_order_prices(items)

    assert round(price_by_key[("sub-1", date(2026, 6, 8))][0], 2) == 80.00
    assert round(price_by_key[("sub-1", date(2026, 6, 15))][0], 2) == 97.50


def test_accumulate_order_prices_ignores_orders_that_were_not_charged() -> None:
    """A failed, cancelled or charged-back order is not a payment.

    HelloFresh's Android app counts only ``paymentStatus: "paid"`` lines as a successful order.
    Without the check a failed charge dated the "recent payment" and added to spending.
    """
    client = _make_client()
    paid = _billing_item("sub-1", "2026-06-08", 80.00, created_at="2026-06-01T00:00:00Z")
    paid["orderLines"][0]["paymentStatus"] = "paid"
    unpaid = []
    for status, created in (("failed", "05"), ("CANCELED", "06"), ("chargeback", "07")):
        item = _billing_item(
            "sub-1",
            f"2026-06-{int(created) + 9:02d}",
            50.0,
            created_at=f"2026-06-{created}T00:00:00Z",
        )
        item["orderLines"][0]["paymentStatus"] = status
        unpaid.append(item)
    not_billed_yet = _billing_item("sub-1", "2026-06-22", 97.50, created_at="2026-06-08T00:00:00Z")

    latest, _, _, price_by_key, _ = client._accumulate_order_prices([paid, *unpaid, not_billed_yet])

    assert set(price_by_key) == {("sub-1", date(2026, 6, 8)), ("sub-1", date(2026, 6, 22))}
    # The latest charge is the un-billed-status order created on Jun 8, not the failed Jun 7 one.
    assert latest["sub-1"] == datetime(2026, 6, 8, tzinfo=UTC)


def test_accumulate_order_prices_future_vs_past_tracking() -> None:
    """Already-charged orders update latest_by_subscription; future deliveries populate future_by_subscription.

    The recent-charge accumulator keys off ``createdAt`` (the actual charge), not the
    delivery date: HelloFresh bills a box days before it ships, so the most recently billed
    order is a real recent payment even while its delivery is still upcoming.
    """
    client = _make_client()
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    older_charge = today - timedelta(days=14)
    recent_charge = today - timedelta(days=3)
    future_delivery = today + timedelta(days=4)
    items = [
        _billing_item(
            "sub-1",
            (today - timedelta(days=10)).isoformat(),
            80.00,
            created_at=f"{older_charge.isoformat()}T00:00:00Z",
        ),
        # Charged 3 days ago for a box that hasn't been delivered yet — the real last charge.
        _billing_item(
            "sub-1",
            future_delivery.isoformat(),
            97.50,
            created_at=f"{recent_charge.isoformat()}T00:00:00Z",
        ),
    ]
    latest, future, _, _, _ = client._accumulate_order_prices(items)

    assert "sub-1" in latest
    assert latest["sub-1"].date() == recent_charge  # most recent CHARGE, not last delivery
    assert "sub-1" in future
    assert future["sub-1"][0] == future_delivery


def test_accumulate_order_prices_next_order_nr_is_earliest_future() -> None:
    """next_order_nr_by_subscription should point to the nearest upcoming delivery."""
    client = _make_client()
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    nearest_future = today + timedelta(days=3)
    farther_future = today + timedelta(days=10)
    items = [
        _billing_item("sub-1", farther_future.isoformat(), 90.00, order_nr="30000000005"),
        _billing_item("sub-1", nearest_future.isoformat(), 97.50, order_nr="30000000003"),
    ]
    _, _, next_order_nr, _, _ = client._accumulate_order_prices(items)

    assert next_order_nr.get("sub-1") == "30000000003"


# ---------------------------------------------------------------------------
# Billing logic: _compute_next_delivery_total
# ---------------------------------------------------------------------------


def test_compute_next_delivery_total_sums_across_subscriptions() -> None:
    """next_delivery_total should sum all charges whose delivery date equals the earliest future date."""
    client = _make_client()
    future_by_subscription = {
        "sub-1": (date(2026, 6, 15), datetime(2026, 6, 11, tzinfo=timezone.utc)),
    }
    next_order_nr = {"sub-1": "30000000003"}
    price_by_key: dict[tuple[str, date], tuple[float, str | None]] = {
        ("sub-1", date(2026, 6, 15)): (97.50, "USD"),
        ("sub-1", date(2026, 6, 22)): (85.00, "USD"),
    }
    data = HelloFreshAccountData().finalize()
    client._compute_next_delivery_total(data, future_by_subscription, next_order_nr, price_by_key)

    assert data.next_delivery_total == 97.50
    assert data.next_delivery_total_currency == "USD"
    assert data.recent_order_id == "30000000003"


def test_compute_next_delivery_total_keeps_each_subscriptions_next_delivery() -> None:
    """The account's next delivery is the earliest; each subscription's own is kept beside it,
    for a card showing that box (HelloFreshAccountData.for_subscription)."""
    client = _make_client()
    future_by_subscription = {
        "sub-1": (date(2026, 6, 22), datetime(2026, 6, 18, tzinfo=timezone.utc)),
        "sub-2": (date(2026, 6, 15), datetime(2026, 6, 11, tzinfo=timezone.utc)),
    }
    next_order_nr = {"sub-1": "30000000004", "sub-2": "30000000003"}
    price_by_key: dict[tuple[str, date], tuple[float, str | None]] = {
        ("sub-1", date(2026, 6, 22)): (85.00, "USD"),
        ("sub-2", date(2026, 6, 15)): (45.50, "USD"),
    }
    discount_by_key = {("sub-1", date(2026, 6, 22)): (10.0, "SAVE10")}
    data = HelloFreshAccountData().finalize()

    client._compute_next_delivery_total(
        data, future_by_subscription, next_order_nr, price_by_key, discount_by_key
    )

    assert (data.next_delivery_total, data.recent_order_id) == (45.50, "30000000003")
    assert data.next_delivery_discount is None
    assert data.next_delivery_by_subscription == {
        "sub-1": {
            "delivery_date": date(2026, 6, 22),
            "total": 85.0,
            "currency": "USD",
            "discount": 10.0,
            "order_id": "30000000004",
        },
        "sub-2": {
            "delivery_date": date(2026, 6, 15),
            "total": 45.5,
            "currency": "USD",
            "discount": None,
            "order_id": "30000000003",
        },
    }


def test_compute_next_delivery_total_empty_future() -> None:
    """With no future deliveries, data fields remain None."""
    client = _make_client()
    data = HelloFreshAccountData().finalize()
    client._compute_next_delivery_total(data, {}, {}, {})

    assert data.next_delivery_total is None
    assert data.recent_order_id is None


# ---------------------------------------------------------------------------
# Billing logic: recent_payment_date only uses past deliveries
# ---------------------------------------------------------------------------


def test_recent_payment_date_is_most_recent_actual_charge() -> None:
    """recent_payment_date is the latest order ALREADY CHARGED, even if its box is upcoming.

    Regression: filtering on delivery date left this ~a week behind the customer's real last
    charge, because the upcoming box (billed days ago) was skipped in favour of the prior one.
    """
    client = _make_client()
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    older_charge = today - timedelta(days=14)
    recent_charge = today - timedelta(days=3)
    items = [
        _billing_item(
            "sub-1",
            (today - timedelta(days=10)).isoformat(),
            80.00,
            created_at=f"{older_charge.isoformat()}T00:00:00Z",
        ),
        _billing_item(
            "sub-1",
            (today + timedelta(days=4)).isoformat(),  # box not yet delivered
            97.50,
            created_at=f"{recent_charge.isoformat()}T00:00:00Z",  # but already billed
        ),
    ]
    latest, future, _, _, _ = client._accumulate_order_prices(items)

    subscriptions = [HelloFreshSubscription(subscription_id="sub-1")]
    client._apply_recent_payment_dates(subscriptions, latest, future)

    assert subscriptions[0].recent_payment_date == recent_charge


def test_recent_payment_date_none_when_charge_is_still_in_the_future() -> None:
    """A charge dated in the future (not yet billed) does not count as a recent payment."""
    client = _make_client()
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    future_charge = today + timedelta(days=2)
    items = [
        _billing_item(
            "sub-1",
            (today + timedelta(days=7)).isoformat(),
            97.50,
            created_at=f"{future_charge.isoformat()}T00:00:00Z",
        ),
    ]
    latest, future, _, _, _ = client._accumulate_order_prices(items)

    subscriptions = [HelloFreshSubscription(subscription_id="sub-1")]
    client._apply_recent_payment_dates(subscriptions, latest, future)

    assert subscriptions[0].recent_payment_date is None


def test_enrich_account_credit_reads_balance_amount_and_currency() -> None:
    """The credit balance endpoint populates account_credit (cents -> major units)."""
    client = _make_client()
    captured: dict[str, object] = {}

    async def fake_api_get(path, params=None, **_kwargs):
        captured["path"] = path
        captured["params"] = params
        return object()

    async def fake_response_json(_response):
        return {
            "amount": 8992,
            "cash": 8992,
            "bonus": 0,
            "currencyCode": "USD",
            "restrictedAmount": 0,
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    data = HelloFreshAccountData()
    subscription = HelloFreshSubscription(subscription_id="sub-1", raw={"uuid": "cust-uuid-1"})

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_enrich_account_credit(data, [subscription]))

    assert data.account_credit == 89.92
    assert data.account_credit_currency == "USD"
    assert captured["path"] == "/gw/payments/customers/cust-uuid-1/balance"
    assert captured["params"] == {"business_unit": "US", "country": "US"}


def test_enrich_account_credit_skips_without_customer_uuid() -> None:
    """No credit is recorded when the subscription payload has no customer UUID."""
    client = _make_client()

    async def fail_api_get(*_args, **_kwargs):
        raise AssertionError("balance endpoint should not be called without a UUID")

    client._async_api_get = fail_api_get  # type: ignore[method-assign]

    data = HelloFreshAccountData()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_enrich_account_credit(data, [HelloFreshSubscription(subscription_id="s")])
    )

    assert data.account_credit is None
    assert data.account_credit_currency is None


def test_get_week_returns_full_recipe_detail_for_dashboard() -> None:
    """The get_weeks service reads per-week recipes via get_week + as_dict.

    Recipes are kept out of sensor attributes, so the dashboard relies on this
    serialization carrying recipe names and is_selected for the chosen week.
    """
    data = HelloFreshAccountData(
        weeks=[
            HelloFreshWeek(
                week_id="2026-W25",
                display_name="Week 25",
                subscription_id="sub-1",
                delivery_date=date(2026, 6, 16),
                meals_required=2,
                meals_selected=1,
                recipes=[
                    HelloFreshRecipe(recipe_id="r1", name="Pasta", is_selected=True),
                    HelloFreshRecipe(recipe_id="r2", name="Tacos", is_selected=False),
                ],
            ),
            HelloFreshWeek(
                week_id="2026-W26",
                display_name="Week 26",
                subscription_id="sub-1",
                delivery_date=date(2026, 6, 23),
            ),
        ],
    ).finalize()

    week = data.get_week("2026-W25")
    assert week is not None
    payload = week.as_dict()
    assert payload["week_id"] == "2026-W25"
    assert payload["meals_selected"] == 1
    selected = [r["name"] for r in payload["recipes"] if r["is_selected"]]
    assert selected == ["Pasta"]
    # Unknown week resolves to None (service returns an empty list in that case).
    assert data.get_week("2026-W99") is None


def test_uk_uses_gb_country_code_and_locale() -> None:
    """The UK config key maps to the API's GB country code and en-GB locale.

    Regression: sending country=UK / locale=en-UK made /gw/login and /gw/refresh fail,
    so the integration only worked in the US. Confirmed from a UK HAR where the site
    posts {"country":"GB"}.
    """
    from custom_components.hellofresh.const import api_country_code, api_locale

    assert api_country_code("uk") == "GB"
    assert api_locale("uk") == "en-GB"
    # Other regions: code upper-cases, locale is the native default.
    assert api_country_code("us") == "US"
    assert api_locale("us") == "en-US"
    assert api_country_code("de") == "DE"
    assert api_locale("de") == "de-DE"
    assert api_locale("nl") == "nl-NL"


def test_auth_query_sends_api_country_code_for_uk() -> None:
    """The /gw login/refresh auth query uses GB / en-GB for a UK account."""
    client = HelloFreshClient(
        session=None,  # type: ignore[arg-type]
        country="uk",
        username="u",
        password="p",
    )
    query = client._tokens._auth_query()
    assert query == {"country": "GB", "locale": "en-GB"}


def test_refresh_headers_match_browser_and_regional_language() -> None:
    """Refresh uses the observed fetch headers and fresh, consistent tracing IDs."""
    client = HelloFreshClient(session=None, country="be")  # type: ignore[arg-type]
    first = client._tokens._auth_headers(content_type="text/plain;charset=UTF-8")
    second = client._tokens._auth_headers(content_type="text/plain;charset=UTF-8")

    assert first["Accept"] == "*/*"
    assert first["Content-Type"] == "text/plain;charset=UTF-8"
    assert first["Accept-Language"].startswith("nl-BE,nl;q=0.9")
    assert first["DPR"] == "1"
    assert first["Viewport-Width"].isdigit()
    _, trace_id, span_id, flags = first["traceparent"].split("-")
    assert len(trace_id) == 32 and len(span_id) == 16 and flags == "01"
    assert first["x-b3-traceid"] == trace_id
    assert first["x-b3-spanid"] == span_id
    assert first["x-b3-sampled"] == "1"
    assert first["x-request-id"] != second["x-request-id"]
    assert first["traceparent"] != second["traceparent"]

    # HAR 59: the sign-in page posts /gw/login with its axios client (axios Accept, JSON, no
    # x-request-id); the app token comes from the fetch() client (*/*, x-request-id) and has
    # no body, so like a browser it sends no Content-Type. No request sends the cache headers
    # that only DevTools "Disable cache" captures showed.
    login = client._tokens._auth_headers(content_type="application/json", login=True)
    app_token = client._tokens._auth_headers(content_type=None)
    assert login["Content-Type"] == "application/json"
    assert login["Accept"] == "application/json, text/plain, */*"
    assert "x-request-id" not in login and login["traceparent"].startswith("00-")
    assert app_token["Accept"] == "*/*"
    assert "x-request-id" in app_token
    assert "Content-Type" not in app_token
    for headers in (first, login, app_token):
        assert not {"Cache-Control", "Pragma"} & set(headers)


def _status_for(raw_subscription: dict) -> str | None:
    """Normalize a raw subscriptions-payload item and return its derived status."""
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        access_token="token",
    )
    return client._subscription_from_raw_subscription(raw_subscription).status


def test_subscription_status_derived_from_real_payload_fields() -> None:
    """The live subscriptions payload has no `status` field; status is derived from
    `canceledAt` / `pausedAt` / `isActive` (regression: sensor showed Unknown because the
    normalizer looked only for a non-existent `status`/`state` key)."""
    # Active account: only isActive=True, the paused/cancelled timestamps null.
    assert _status_for({"id": "s", "isActive": True, "pausedAt": None, "canceledAt": None}) == (
        "active"
    )
    # Paused account.
    assert _status_for({"id": "s", "isActive": False, "pausedAt": "2026-06-01T00:00:00-0700"}) == (
        "paused"
    )
    # Cancelled wins over paused.
    assert (
        _status_for(
            {
                "id": "s",
                "isActive": False,
                "pausedAt": "2026-06-01T00:00:00-0700",
                "canceledAt": "2026-06-02T00:00:00-0700",
            }
        )
        == "cancelled"
    )
    # endlessPausedAt carries a stale historical date even on active accounts -> must be ignored.
    assert (
        _status_for({"id": "s", "isActive": True, "endlessPausedAt": "2020-12-12T00:00:00-0800"})
        == "active"
    )
    # An explicit status field (other regions / future drift) still wins.
    assert _status_for({"id": "s", "status": "ACTIVE", "isActive": False}) == "ACTIVE"
    # Some markets report a status history: use its latest nonempty value, which the
    # subscription sensor then presents as a single readable state.
    raw = {"id": "s", "status": ["ec cancelled", "new", " "]}
    status = _status_for(raw)
    assert status == "new"
    data = HelloFreshAccountData(
        subscriptions=[HelloFreshSubscription(subscription_id="s", status=status)]
    ).finalize()
    assert sensor_native_value("subscription_status", data, "https://example") == "New"
    assert _status_for({"id": "s", "status": [" ", None], "isActive": True}) == "active"
    # Nothing usable -> None (sensor shows Unknown, as before).
    assert _status_for({"id": "s"}) is None


# --- Food profile (auto-preselection preferences) -----------------------------
# Payloads below are the exact shapes captured from the HelloFresh web app HAR for the
# /gw/profile-service/v2 profile and options endpoints.

_FOOD_PROFILE_OPTIONS = {
    "taste": {
        "exclusions": ["gluten", "pork", "shellfish", "spicy"],
        "mealTypes": ["quick-easy", "batch", "chef-style", "family-style"],
        "dietaryPreferences": ["flexitarian", "mostly-meat", "vegetarian", "pescatarian"],
        "nutritions": ["high-protein", "low-carb"],
        "cuisines": ["chinese", "indian", "italian"],
        "flavors": ["herbs", "cheesy", "spicy"],
        "dishTypes": ["pasta", "bowl", "salad"],
        "primaryProteins": ["beef", "pork", "tofu"],
    },
    "household": {"adults": [1, 2, 3, 4], "children": [0, 1, 2, 3]},
    "goals": {"goals": ["save-time", "try-new-recipes", "improve-health"]},
    "_meta": {"fieldsWithNone": ["taste.exclusions"]},
}

_FOOD_PROFILE = {
    "taste": {
        "exclusions": [],
        "dietaryPreferences": ["mostly-meat"],
        "cuisines": {"chinese": 100, "italian": 100},
        "primaryProteins": {"beef": 100, "tofu": -100},
        "flavors": {"cheesy": 100},
        "nutritions": ["high-protein"],
        "dishTypes": {"pasta": 100},
        "mealTypes": ["quick-easy", "batch"],
        "plans": {"abc": {"planPreference": "quick"}},
        "legacySinglePreference": "quick",
        "ingredients": {},
    },
    "household": {"totalPeople": 2, "adults": 2, "children": 0},
    "goals": {"goals": ["try-new-recipes", "save-time"]},
}


def test_food_profile_options_from_api_preserves_groups_and_meta() -> None:
    options = HelloFreshFoodProfileOptions.from_api(_FOOD_PROFILE_OPTIONS)
    assert options.taste["dietaryPreferences"] == [
        "flexitarian",
        "mostly-meat",
        "vegetarian",
        "pescatarian",
    ]
    assert options.household["adults"] == [1, 2, 3, 4]
    assert options.goals["goals"][0] == "save-time"
    # The _meta block (which fields support "None") is preserved for the card.
    assert options.meta["fieldsWithNone"] == ["taste.exclusions"]
    # Round-trips through as_dict for the response service.
    assert options.as_dict()["taste"]["cuisines"] == ["chinese", "indian", "italian"]


def test_food_profile_from_api_keeps_raw_extras() -> None:
    profile = HelloFreshFoodProfile.from_api(_FOOD_PROFILE)
    assert profile.taste["dietaryPreferences"] == ["mostly-meat"]
    assert profile.household["adults"] == 2
    # Extras the card never models still survive on .raw.
    assert profile.raw["taste"]["legacySinglePreference"] == "quick"
    # as_dict exposes only the three editable sections.
    assert set(profile.as_dict()) == {"taste", "household", "goals"}


def test_food_profile_build_patch_normalizes_weighted_fields() -> None:
    patch = HelloFreshFoodProfile.build_patch(
        {
            "taste": {
                "exclusions": ["gluten"],
                "dietaryPreferences": ["vegetarian"],
                # A bare list of liked slugs -> all +100.
                "cuisines": ["italian", "thai"],
                # Mixed weights get snapped to +/-100 by sign; 0 is dropped (neutral).
                "primaryProteins": {"beef": 50, "tofu": -3, "pork": 0},
            },
            "household": {"adults": 3, "children": 1},
            "goals": {"goals": ["save-time"]},
        }
    )
    assert patch["taste"]["exclusions"] == ["gluten"]
    assert patch["taste"]["dietaryPreferences"] == ["vegetarian"]
    assert patch["taste"]["cuisines"] == {"italian": 100, "thai": 100}
    assert patch["taste"]["primaryProteins"] == {"beef": 100, "tofu": -100}
    assert patch["household"] == {"adults": 3, "children": 1}
    assert patch["goals"] == {"goals": ["save-time"]}


def test_food_profile_build_patch_includes_only_supplied_sections() -> None:
    patch = HelloFreshFoodProfile.build_patch({"household": {"adults": 4}})
    assert patch == {"household": {"adults": 4}}


def test_async_get_food_profile_parses_response() -> None:
    client = HelloFreshClient(session=None, country="us")  # type: ignore[arg-type]

    async def fake_get(path, params=None, extra_headers=None):
        assert path == "/gw/profile-service/v2/customers/me/profile"
        assert params["regionCode"] == "US"
        assert params["brand"] == "BRAND_HELLOFRESH"

        class Resp:
            status = 200

            async def json(self, content_type=None):
                return _FOOD_PROFILE

        return Resp()

    client._async_api_get = fake_get  # type: ignore[method-assign]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    profile = loop.run_until_complete(client.async_get_food_profile())
    assert profile.taste["cuisines"]["italian"] == 100


def test_async_update_food_profile_patches_normalized_payload() -> None:
    client = HelloFreshClient(session=None, country="us")  # type: ignore[arg-type]
    sent: dict[str, object] = {}

    async def fake_req(
        method, path, params=None, json_payload=None, extra_headers=None, _allow_refresh_retry=True
    ):
        sent["method"] = method
        sent["path"] = path
        sent["params"] = params
        sent["json_payload"] = json_payload

        class Resp:
            status = 200

            async def json(self, content_type=None):
                return _FOOD_PROFILE

        return Resp()

    client._async_api_request = fake_req  # type: ignore[method-assign]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_update_food_profile({"taste": {"cuisines": ["italian"]}}))
    assert sent["method"] == "PATCH"
    assert sent["path"] == "/gw/profile-service/v2/customers/me/profile"
    assert sent["params"]["source"] == "food-profile"
    # The list-of-likes shorthand was normalized to the +100 map form before sending.
    assert sent["json_payload"] == {"taste": {"cuisines": {"italian": 100}}}


def test_async_update_food_profile_rejects_empty_changes() -> None:
    client = HelloFreshClient(session=None, country="us")  # type: ignore[arg-type]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="No food-profile changes"):
        loop.run_until_complete(client.async_update_food_profile({}))


def test_week_equality_ignores_raw_payload() -> None:
    """raw is excluded from __eq__ so the coordinator's per-poll deep-compare stays cheap.

    Two weeks identical in every normalized field but differing only in their (potentially
    multi-MB) raw payload must compare equal — otherwise always_update=False walks the whole
    raw dict graph every unchanged poll.
    """
    common = {
        "week_id": "2026-W25",
        "display_name": "Jun 15 - Jun 21",
        "subscription_id": "1000001",
        "meals_required": 3,
        "meals_selected": 3,
    }
    week_a = HelloFreshWeek(**common, raw={"huge": ["payload"] * 1000})
    week_b = HelloFreshWeek(**common, raw={})
    assert week_a == week_b
    # A change to a NORMALIZED field must still register as unequal (listeners should notify).
    week_c = HelloFreshWeek(**{**common, "meals_selected": 2}, raw={})
    assert week_a != week_c


def test_subscription_equality_ignores_raw_payload() -> None:
    """raw is excluded from HelloFreshSubscription equality for the same poll-compare reason."""
    common = {"subscription_id": "1000001", "account_id": "acct-1", "locale": "en-US"}
    sub_a = HelloFreshSubscription(**common, raw={"big": ["x"] * 1000})
    sub_b = HelloFreshSubscription(**common, raw={})
    assert sub_a == sub_b


def test_get_weeks_response_caches_per_data_generation() -> None:
    """get_weeks serialization is built once per coordinator data object and reused.

    Multiple cards calling get_weeks within one poll cycle must not each rebuild the multi-MB
    response; a new poll (new data object) invalidates the cache.
    """
    from custom_components.hellofresh.coordinator import HelloFreshDataUpdateCoordinator

    # Bypass __init__ (needs a real hass); exercise only the caching method + its one attribute.
    coordinator = object.__new__(HelloFreshDataUpdateCoordinator)
    coordinator._weeks_response_cache = None

    data_v1 = object()
    coordinator.data = data_v1
    builds = 0

    def build():
        nonlocal builds
        builds += 1
        return {"weeks": [], "account": {"gen": builds}}

    first = coordinator.get_weeks_response(build)
    second = coordinator.get_weeks_response(build)
    # Same data object → built once, second call is a cache hit returning the same object.
    assert builds == 1
    assert first is second

    # New poll assigns a fresh data object → cache miss → rebuild.
    coordinator.data = object()
    third = coordinator.get_weeks_response(build)
    assert builds == 2
    assert third is not first


def test_plan_preference_read_from_profile_service_taste_plans() -> None:
    """planPreference now comes from profile-service taste.plans[planId], not product_options.

    The preference is read from the dedicated /gw/v1/profile/me/unified-preferences endpoint
    (unifiedPreferences.plans[planId].planPreference) — the canonical current source. The
    profile-service is only consulted as a fallback, and the retired product_options is never
    hit.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        raw={"customerPlanId": "plan-abc", "preset": "chefschoice"},
    )

    class DummyResponse:
        status = 200

    calls: list[str] = []

    async def fake_api_get(path, params=None):
        calls.append(path)
        return DummyResponse()

    async def fake_response_json(_resp):
        # The unified-preferences endpoint carries the plan preference directly.
        return {"unifiedPreferences": {"plans": {"plan-abc": {"planPreference": "quick"}}}}

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    pref = loop.run_until_complete(client._async_get_subscription_plan_preference(subscription))

    assert pref == "quick"  # NOT the "chefschoice" preset fallback
    # Only the unified endpoint is hit — the plan was found there, so no profile-service fallback.
    assert calls == ["/gw/v1/profile/me/unified-preferences"]
    assert not any("product_options" in c for c in calls)


def test_plan_preference_falls_back_to_profile_service_when_unified_empty() -> None:
    """When unified-preferences lacks the plan, the profile-service taste.plans is consulted."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        raw={"customerPlanId": "plan-abc", "preset": "chefschoice"},
    )

    class DummyResponse:
        status = 200

    calls: list[str] = []

    async def fake_api_get(path, params=None):
        calls.append(path)
        return DummyResponse()

    async def fake_response_json(_resp):
        # Body depends on which path was just requested.
        if calls[-1] == "/gw/v1/profile/me/unified-preferences":
            return {"unifiedPreferences": {"plans": {}}}  # no matching plan
        return {"taste": {"plans": {"plan-abc": {"planPreference": "veggie"}}}}

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    pref = loop.run_until_complete(client._async_get_subscription_plan_preference(subscription))

    assert pref == "veggie"
    assert calls == [
        "/gw/v1/profile/me/unified-preferences",
        "/gw/profile-service/v2/customers/me/profile",
    ]


def test_plan_preference_falls_back_to_preset_without_profile_match() -> None:
    """With no plans entry and no legacy single preference, preset is the final fallback."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        raw={"customerPlanId": "plan-abc", "preset": "chefschoice"},
    )

    class DummyResponse:
        status = 200

    async def fake_api_get(path, params=None):
        return DummyResponse()

    async def fake_response_json(_resp):
        return {"taste": {"plans": {}}}  # no matching plan, no legacySinglePreference

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    pref = loop.run_until_complete(client._async_get_subscription_plan_preference(subscription))
    assert pref == "chefschoice"


def test_plan_preference_falls_back_to_the_highest_weight_preset() -> None:
    """With no preference anywhere, the region's top preset is used instead of skipping the menu.

    HelloFresh's Android app does the same when a subscription has no preset.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct-1",
        locale="en-US",
        raw={"customerPlanId": "plan-abc"},
    )

    async def no_preference(_subscription_id, _plan_id):
        return None

    async def presets(take=150):
        return [
            {"handle": "veggie", "weight": 40},
            {"handle": "chefschoice", "weight": 100},
            {"handle": "quick", "weight": 70},
        ]

    client._async_resolve_plan_preference = no_preference  # type: ignore[method-assign]
    client.async_get_presets = presets  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    pref = loop.run_until_complete(client._async_get_subscription_plan_preference(subscription))
    assert pref == "chefschoice"


def _catalog_client(response_body, status=200):
    """Build a client whose next _async_api_get returns response_body as JSON."""
    client = HelloFreshClient(session=None, access_token="token")  # type: ignore[arg-type]

    class Resp:
        def __init__(self):
            self.status = status

        async def json(self, content_type=None):
            return response_body

        async def text(self):
            return ""

    captured = {}

    async def fake_get(path, params=None, extra_headers=None):
        captured["path"] = path
        captured["params"] = params
        return Resp()

    client._async_api_get = fake_get  # type: ignore[method-assign]
    return client, captured


def test_get_delivery_options_parses_and_dedupes_by_handle() -> None:
    """delivery_dates_options items are flattened, deduped by handle, and sorted by weekday."""
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="acct",
        locale="en-US",
        raw={
            "productType": {"family": {"handle": "classic-box-unified"}},
            "shippingAddress": {"postcode": "01103"},
        },
    )
    # Two items repeat the same handles (as the real payload does across weeks).
    body = {
        "items": [
            {
                "deliveryOptions": [
                    {
                        "handle": "US-1-0800-2000",
                        "deliveryDay": 1,
                        "deliveryName": "Mondays: 8AM - 8PM",
                        "priceInCents": 0,
                        "isDefault": True,
                    },
                    {
                        "handle": "US-3-0800-2000",
                        "deliveryDay": 3,
                        "deliveryName": "Wednesdays: 8AM - 8PM",
                        "priceInCents": 0,
                        "isDefault": False,
                    },
                ]
            },
            {
                "deliveryOptions": [
                    {
                        "handle": "US-1-0800-2000",
                        "deliveryDay": 1,
                        "deliveryName": "Mondays: 8AM - 8PM",
                        "priceInCents": 0,
                        "isDefault": False,
                    },
                    {
                        "handle": "US-2-0800-2000",
                        "deliveryDay": 2,
                        "deliveryName": "Tuesdays: 8AM - 8PM",
                        "priceInCents": 0,
                        "isDefault": False,
                    },
                ]
            },
        ]
    }
    client, captured = _catalog_client(body)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    options = loop.run_until_complete(client.async_get_delivery_options(subscription))

    assert captured["path"] == "/gw/api/delivery_dates_options"
    assert captured["params"]["family"] == "classic-box-unified"
    assert captured["params"]["zip"] == "01103"
    # Account-settings context hints the web app always sends (HAR-confirmed).
    assert captured["params"]["customerPriority"] == "active_subscription"
    assert captured["params"]["customerJourney"] == "account_setting"
    # Deduped to 3 unique handles, sorted by weekday.
    handles = [o.handle for o in options]
    assert handles == ["US-1-0800-2000", "US-2-0800-2000", "US-3-0800-2000"]
    # Default flag survives dedup even though the second occurrence wasn't default.
    assert options[0].is_default is True
    assert options[0].delivery_name == "Mondays: 8AM - 8PM"


def test_get_delivery_options_returns_empty_without_family_or_zip() -> None:
    """No family handle or postcode → no request, empty list (nothing to query with)."""
    subscription = HelloFreshSubscription(
        subscription_id="1000001", account_id="acct", locale="en-US", raw={}
    )
    client, captured = _catalog_client({"items": []})
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    options = loop.run_until_complete(client.async_get_delivery_options(subscription))
    assert options == []
    assert captured == {}  # never issued a request


def test_get_plans_returns_list_shape() -> None:
    """/gw/api/plans returns a bare list of plan dicts."""
    body = [{"id": "plan-1", "planItems": [{"productHandle": "US-CBU-3-2-0"}]}]
    client, captured = _catalog_client(body)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    plans = loop.run_until_complete(client.async_get_plans())
    assert captured["path"] == "/gw/api/plans"
    assert captured["params"] == {"includeCanceled": "false"}
    assert plans == body


def test_get_presets_prefers_api_presets_endpoint() -> None:
    """get_presets returns {items:[...]}; the account-context /gw/api/presets is tried first."""
    body = {
        "items": [
            {"handle": "quick", "name": "Quick & Easy", "description": "Fast recipes"},
            {"handle": "veggie", "name": "Veggie", "description": "Vegetarian"},
        ]
    }
    client, captured = _catalog_client(body)
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    presets = loop.run_until_complete(client.async_get_presets())
    # The first candidate (/gw/api/presets) answered, so it's the one captured.
    assert captured["path"] == "/gw/api/presets"
    assert captured["params"]["sort"] == "-weight"
    assert [p["handle"] for p in presets] == ["quick", "veggie"]


def test_build_spending_dataset_aggregates_ledger() -> None:
    """The ledger collapses per-(sub, date) charges into weeks, months, and a running total."""
    past_a = date(2026, 5, 25)
    past_b = date(2026, 6, 1)
    past_c = date(2026, 6, 8)  # same month as past_b
    price_by_key = {
        ("sub-1", past_a): (80.0, "USD"),
        ("sub-1", past_b): (82.5, "USD"),
        # Two subscriptions delivering the same day sum into one week.
        ("sub-1", past_c): (82.5, "USD"),
        ("sub-2", past_c): (17.5, "USD"),
    }
    dataset = HelloFreshClient._build_spending_dataset(price_by_key)

    # Weeks are newest-first, with the same-day charges summed.
    assert [w["delivery_date"] for w in dataset["weeks"]] == [
        "2026-06-08",
        "2026-06-01",
        "2026-05-25",
    ]
    assert dataset["weeks"][0]["amount"] == 100.0  # 82.5 + 17.5
    assert all(w["upcoming"] is False for w in dataset["weeks"])

    # Monthly rollup: June has two boxes summed, May one.
    months = {m["month"]: m for m in dataset["months"]}
    assert months["2026-06"]["amount"] == 182.5  # 82.5 + 100.0
    assert months["2026-06"]["box_count"] == 2
    assert months["2026-05"]["amount"] == 80.0

    # Running total is the lifetime spend across all past deliveries.
    assert dataset["total"] == {"amount": 262.5, "currency": "USD", "box_count": 3, "discount": 0.0}


def test_build_spending_dataset_excludes_upcoming_from_running_total() -> None:
    """A not-yet-delivered box appears flagged upcoming but is not counted in the running total."""
    today = local_today()  # matches the integration's LOCAL delivery-date gating
    past = today - timedelta(days=7)
    future = today + timedelta(days=7)
    price_by_key = {
        ("sub-1", past): (90.0, "USD"),
        ("sub-1", future): (95.0, "USD"),
    }
    dataset = HelloFreshClient._build_spending_dataset(price_by_key)

    by_date = {w["delivery_date"]: w for w in dataset["weeks"]}
    assert by_date[future.isoformat()]["upcoming"] is True
    assert by_date[past.isoformat()]["upcoming"] is False
    # Only the past box counts toward the running total.
    assert dataset["total"] == {"amount": 90.0, "currency": "USD", "box_count": 1, "discount": 0.0}


def test_get_spending_fetches_orders_and_returns_ledger() -> None:
    """async_get_spending fetches the billing history and returns the aggregated dataset."""
    client = HelloFreshClient(session=None, access_token="token")  # type: ignore[arg-type]
    client._cached_subscriptions = [
        HelloFreshSubscription(subscription_id="1000001", locale="en-US", raw={})
    ]
    captured: dict[str, object] = {}

    class Resp:
        status = 200

    async def fake_api_get(path, params=None, extra_headers=None):
        captured["path"] = path
        captured["params"] = params
        return Resp()

    async def fake_response_json(_response):
        return {
            "items": [
                {
                    "createdAt": "2026-05-20T00:00:00-0700",
                    "grandTotal": "80.00",
                    "currencyCode": "USD",
                    "orderLines": [
                        {
                            "deliveryDate": "2026-05-25T00:00:00-0700",
                            "subscription": {"id": "1000001"},
                        }
                    ],
                },
                {
                    "createdAt": "2026-05-27T00:00:00-0700",
                    "grandTotal": "82.50",
                    "currencyCode": "USD",
                    "orderLines": [
                        {
                            "deliveryDate": "2026-06-01T00:00:00-0700",
                            "subscription": {"id": "1000001"},
                        }
                    ],
                },
            ]
        }

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    dataset = loop.run_until_complete(client.async_get_spending())

    assert captured["path"] == "/gw/api/customers/me/orders"
    assert captured["params"]["limit"] == 200
    assert [w["delivery_date"] for w in dataset["weeks"]] == ["2026-06-01", "2026-05-25"]
    assert dataset["total"] == {"amount": 162.5, "currency": "USD", "box_count": 2, "discount": 0.0}


def test_get_spending_returns_empty_when_no_subscriptions() -> None:
    """With no subscriptions, get_spending returns empty structures rather than erroring."""
    client = HelloFreshClient(session=None, access_token="token")  # type: ignore[arg-type]
    client._cached_subscriptions = []

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    dataset = loop.run_until_complete(client.async_get_spending())
    assert dataset == {"weeks": [], "months": [], "total": None, "truncated": False}


class _RoutedSession:
    """A session answering by path, as HelloFresh would: the client's whole request path runs.

    ``routes`` maps a path to ``(status, JSON body)``; any other path answers 404.
    """

    def __init__(self, routes: dict[str, tuple[int, object]]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str]] = []

    async def request(self, method, url, params=None, json=None, headers=None):
        path = url.split("://", 1)[-1].split("/", 1)[-1]
        path = "/" + path
        self.calls.append((method, path))
        status, body = self.routes.get(path, (404, {"status": "NOT_FOUND"}))
        return _AuthFlowResponse(status, body, headers={"Content-Type": "application/json"})


def _routed_client(
    routes: dict[str, tuple[int, object]],
) -> tuple[HelloFreshClient, _RoutedSession]:
    session = _RoutedSession(routes)
    client = HelloFreshClient(
        session=session,  # type: ignore[arg-type]
        access_token="t",
        token_issued_at=int(datetime.now(timezone.utc).timestamp()),
        token_expires_in=1800,
    )
    return client, session


def test_get_presets_falls_back_to_menus_service() -> None:
    """When /gw/api/presets 404s, get_presets falls back to /gw/menus-service/presets."""
    client, session = _routed_client(
        {"/gw/menus-service/presets": (200, {"items": [{"handle": "fit", "name": "Fit"}]})}
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    presets = loop.run_until_complete(client.async_get_presets())
    assert [path for _method, path in session.calls] == [
        "/gw/api/presets",
        "/gw/menus-service/presets",
    ]
    assert [p["handle"] for p in presets] == ["fit"]


def test_get_presets_does_not_fall_back_on_a_server_error() -> None:
    """Only a 404/405 says the first route is missing; a 500 is raised, not probed past."""
    client, session = _routed_client(
        {
            "/gw/api/presets": (500, {"error": "boom"}),
            "/gw/menus-service/presets": (200, {"items": [{"handle": "fit"}]}),
        }
    )

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError) as raised:
        loop.run_until_complete(client.async_get_presets())
    assert raised.value.status == 500
    assert [path for _method, path in session.calls] == ["/gw/api/presets"]


# ---------------------------------------------------------------------------
# Recipe videos, cookbook favorites, catalog browsing, and price preview
# ---------------------------------------------------------------------------


class _StubResponse:
    """Minimal stand-in for the transport response objects the client consumes."""

    def __init__(self, status: int, text: str = "") -> None:
        self.status = status
        self._text = text

    async def text(self) -> str:
        return self._text


def test_video_link_is_read_from_the_meal_wrapper_too() -> None:
    """`videoLink` sits on the RECIPE node in menu payloads but on the MEAL in past-deliveries.

    Reading only the recipe node silently dropped the clip for any meal that carries it on the
    wrapper alongside a non-empty nested recipe — the play button simply never appeared. The
    same trap as the empty-`recipe` bug: which node holds a field varies by endpoint.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    on_wrapper = client._recipe_from_raw_meal(
        {
            "name": "Sweet Heat Shrimp Tempura Bowls",
            "recipe": {"id": "r1", "name": "Sweet Heat Shrimp Tempura Bowls"},
            "videoLink": "https://media.hellofresh.com/dam/asset/AAA/clip.mp4",
        }
    )
    assert on_wrapper.video_url == "https://media.hellofresh.com/dam/asset/AAA/clip.mp4"

    # The recipe node stays authoritative when BOTH carry one.
    both = client._recipe_from_raw_meal(
        {
            "name": "X",
            "videoLink": "https://media.hellofresh.com/dam/asset/WRAP/clip.mp4",
            "recipe": {
                "id": "r2",
                "name": "X",
                "videoLink": "https://media.hellofresh.com/dam/asset/REC/clip.mp4",
            },
        }
    )
    assert both.video_url == "https://media.hellofresh.com/dam/asset/REC/clip.mp4"

    # A meal with no clip anywhere must stay None, not gain an empty string.
    assert (
        client._recipe_from_raw_meal({"name": "X", "recipe": {"id": "r3", "name": "X"}}).video_url
        is None
    )


def test_recipe_video_link_is_parsed_from_menu_payload() -> None:
    """`videoLink` on a menu recipe must surface as video_url (HAR: 2026-W36)."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    recipe = client._recipe_from_raw_meal(
        {
            "index": 33,
            "recipe": {
                "id": "6668640e2238",
                "name": "Yakitori-Style Steak Skewers",
                "image": "https://img.hellofresh.com/q_auto/recipes/image/steak.jpg",
                "videoLink": (
                    "https://media.hellofresh.com/dam/asset/d206d16f/"
                    "INTLBRAND_4341_US_wk36_33_R80319C_Rd1_Clip1.mp4"
                ),
            },
        }
    )

    assert recipe.video_url is not None
    assert recipe.video_url.endswith("Clip1.mp4")
    assert recipe.as_dict()["video_url"] == recipe.video_url


def test_recipe_without_video_link_has_none() -> None:
    """Most meals carry no `videoLink` at all; that must be None, not an empty string.

    Past-delivery payloads omit the field entirely, so delivered weeks always land here.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    absent = client._recipe_from_raw_meal({"recipe": {"id": "r1", "name": "No Video"}})
    blank = client._recipe_from_raw_meal(
        {"recipe": {"id": "r2", "name": "Blank Video", "videoLink": "   "}}
    )

    assert absent.video_url is None
    assert blank.video_url is None


def test_favorite_search_batches_and_maps_bookmark_ids() -> None:
    """The cookbook search is a filter: send candidate ids, get the bookmarked subset back."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    sent: list[list[str]] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        assert method == "POST"
        assert path.endswith("/internal-recipes/search")
        sent.append(list(json_payload["bookmark_ids"]))
        return _StubResponse(200)

    async def fake_response_json(_response):
        # HelloFresh echoes back only the ids that ARE bookmarked.
        return {"recipes": [{"id": "srv-1", "bookmark_id": "694053fe353e00bd89ba2d3e-en-US"}]}

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    found = loop.run_until_complete(
        client.async_get_favorite_recipe_ids(
            ["694053fe353e00bd89ba2d3e", "63aa8b5b1de163c0b20fb22b"]
        )
    )

    assert set(found) == {"694053fe353e00bd89ba2d3e"}
    assert found["694053fe353e00bd89ba2d3e"].favorite_id == "srv-1"
    # Locale suffix is added on the way out and stripped on the way back in.
    assert sent == [["694053fe353e00bd89ba2d3e-en-US", "63aa8b5b1de163c0b20fb22b-en-US"]]


def test_favorite_search_requests_are_batched() -> None:
    """More ids than the batch size must span multiple requests, not one huge body."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    batch_sizes: list[int] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        batch_sizes.append(len(json_payload["bookmark_ids"]))
        return _StubResponse(200)

    async def fake_response_json(_response):
        return {"recipes": []}

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    ids = [f"{index:024x}" for index in range(120)]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client.async_get_favorite_recipe_ids(ids))

    assert sum(batch_sizes) == 120
    assert max(batch_sizes) <= client._COOKBOOK_SEARCH_BATCH


def test_favorites_pass_leaves_state_unknown_when_lookup_fails() -> None:
    """A cookbook outage must leave is_favorite None (no heart), never a misleading False."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[HelloFreshRecipe(recipe_id="abc123", name="Dish")],
    )

    async def failing_api_request(*_args, **_kwargs):
        raise HelloFreshError("cookbook down")

    client._async_api_request = failing_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_apply_favorites([week]))

    assert week.recipes[0].is_favorite is None


def _cookbook_listing(rows: list[dict], *, has_more: bool = False, total: int | None = None):
    """A cookbook listing page (``GET external-recipes``)."""
    pagination = {"has_more": has_more, "total_count": len(rows) if total is None else total}
    if has_more:
        pagination["next_cursor"] = "next-page"
    return {"data": rows, "pagination": pagination}


def test_favorites_pass_marks_hits_and_misses_when_lookup_succeeds() -> None:
    """A complete cookbook listing marks non-bookmarked recipes False, not unknown."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="694053fe353e00bd89ba2d3e", name="Favorited"),
            HelloFreshRecipe(recipe_id="000000000000000000000000", name="Not favorited"),
        ],
    )
    requests: list[tuple[str, str]] = []

    async def fake_api_request(method, path, *_args, **_kwargs):
        requests.append((method, path))
        return _StubResponse(200)

    async def fake_response_json(_response):
        return _cookbook_listing([{"id": "row-1", "bookmark_id": "694053fe353e00bd89ba2d3e-en-US"}])

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_apply_favorites([week]))

    assert requests == [("GET", "/gw/cookbook/v1/external-recipes")]
    assert week.recipes[0].is_favorite is True
    assert week.recipes[1].is_favorite is False


def test_favorites_pass_reads_the_cookbook_once_however_long_the_menus() -> None:
    """Hearts come from one cookbook listing, not a search per 50 menu recipes.

    Searching every recipe on every published menu took about 60 requests a poll, and
    HelloFresh refused a third of them with 429.
    """
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    weeks = [
        HelloFreshWeek(
            week_id=f"2026-W4{number}",
            display_name=f"W4{number}",
            subscription_id="sub-1",
            recipes=[
                HelloFreshRecipe(recipe_id=f"{number}{index:023x}", name=f"Dish {index}")
                for index in range(460)
            ],
        )
        for number in range(5)
    ]
    favorite = weeks[2].recipes[7]
    requests: list[str] = []

    async def fake_api_request(method, path, *_args, **_kwargs):
        requests.append(path)
        return _StubResponse(200)

    async def fake_response_json(_response):
        return _cookbook_listing([{"id": "row-1", "bookmark_id": f"{favorite.recipe_id}-en-US"}])

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_apply_favorites(weeks))

    assert requests == ["/gw/cookbook/v1/external-recipes"]
    assert favorite.is_favorite is True
    assert sum(r.is_favorite is False for week in weeks for r in week.recipes) == 5 * 460 - 1


def test_favorites_pass_leaves_recipes_unknown_when_the_listing_stops_early() -> None:
    """A listing that didn't reach the end of the cookbook can't say a recipe isn't in it."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._COOKBOOK_LIST_MAX_PAGES = 1  # type: ignore[misc]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="694053fe353e00bd89ba2d3e", name="Favorited"),
            HelloFreshRecipe(recipe_id="000000000000000000000000", name="Maybe on page two"),
        ],
    )

    async def fake_api_request(*_args, **_kwargs):
        return _StubResponse(200)

    async def fake_response_json(_response):
        return _cookbook_listing(
            [{"id": "row-1", "bookmark_id": "694053fe353e00bd89ba2d3e-en-US"}],
            has_more=True,
            total=2,
        )

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_apply_favorites([week]))

    assert week.recipes[0].is_favorite is True
    assert week.recipes[1].is_favorite is None


def test_favorite_search_stops_after_a_rate_limit() -> None:
    """After a 429 the batches not yet sent are dropped instead of adding to the burst."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    sent: list[int] = []

    async def rate_limited(method, path, params=None, json_payload=None, **_kwargs):
        sent.append(len(json_payload["bookmark_ids"]))
        raise HelloFreshError(f"HelloFresh request failed for {path}: HTTP 429", status=429)

    client._async_api_request = rate_limited  # type: ignore[method-assign]

    ids = [f"{index:024x}" for index in range(1000)]  # 20 batches
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    found, answered = loop.run_until_complete(client._async_search_favorites(ids))

    assert (found, answered) == ({}, False)
    assert len(sent) < 1000 // client._COOKBOOK_SEARCH_BATCH
    assert client._debug_trace["cookbook_attempts"][-1]["rate_limited"] is True


def test_favorites_pass_is_skipped_when_disabled() -> None:
    """The option must prevent the extra request entirely."""
    client = HelloFreshClient(
        session=object(),  # type: ignore[arg-type]
        access_token="t",
        enable_favorites=False,
    )
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[HelloFreshRecipe(recipe_id="abc123", name="Dish")],
    )

    async def fail(*_args, **_kwargs):
        raise AssertionError("no cookbook request should be made when favorites are disabled")

    client._async_api_request = fail  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(client._async_apply_favorites([week]))

    assert week.recipes[0].is_favorite is None


def test_add_favorite_parses_created_bookmark() -> None:
    """The 201 body is rich (title, image, nutrition) — all of it should survive."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        assert method == "POST"
        assert json_payload == {
            "bookmark_id": "694053fe353e00bd89ba2d3e-en-US",
            "bookmark_source": "hellofresh",
        }
        return _StubResponse(201)

    async def fake_response_json(_response):
        return {
            "id": "6a80fd9bcbe7508b132a82cc",
            "bookmark_id": "694053fe353e00bd89ba2d3e-en-US",
            "url": "https://www.hellofresh.com/recipes/indian-style-butter-chicken",
            "title": "Indian-Style Butter Chicken & Rice",
            "headline": "with Dark Meat Chicken, Rice & Cheesy Garlic Naan",
            "thumbnail_url": "https://media.hellofresh.com/w_640/image/butter-chicken.jpg",
            "total_time": "PT35M",
            "prep_time": "PT35M",
            "nutrition": {"calories": 960, "protein": 43},
            "created_at": "2026-08-16T00:00:27Z",
        }

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    favorite = loop.run_until_complete(client.async_add_favorite("694053fe353e00bd89ba2d3e"))

    assert favorite.recipe_id == "694053fe353e00bd89ba2d3e"
    assert favorite.name == "Indian-Style Butter Chicken & Rice"
    assert favorite.total_time_minutes == 35
    assert favorite.calories_kcal == 960
    assert favorite.created_at is not None


def test_remove_favorite_reports_no_op_when_not_bookmarked() -> None:
    """Removing something that is not a favorite is a no-op, not an error."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def fake_search(_ids):
        return {}, True

    client._async_search_favorites = fake_search  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    removed = loop.run_until_complete(client.async_remove_favorite("abc123"))

    assert removed is False


def test_remove_favorite_deletes_row_under_external_recipes() -> None:
    """The delete targets the server row id under external-recipes (HAR: DELETE -> 204).

    The collection is counter-intuitive: bookmarks are CREATED under internal-recipes but
    listed and deleted under external-recipes, and the path takes the row `id`, never the
    bookmark_id. Pinning both here stops a "tidying" refactor from silently breaking it.
    """
    from custom_components.hellofresh.models import HelloFreshFavorite

    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    called: dict[str, str] = {}

    async def fake_search(_ids):
        return {
            "691f38f6927c3f76100b20a2": HelloFreshFavorite(
                bookmark_id="691f38f6927c3f76100b20a2-en-US",
                recipe_id="691f38f6927c3f76100b20a2",
                favorite_id="6a810007cbe7508b132a8347",
            )
        }, True

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        called["method"] = method
        called["path"] = path
        return _StubResponse(204)

    client._async_search_favorites = fake_search  # type: ignore[method-assign]
    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    removed = loop.run_until_complete(client.async_remove_favorite("691f38f6927c3f76100b20a2"))

    assert removed is True
    assert called["method"] == "DELETE"
    assert called["path"] == "/gw/cookbook/v1/external-recipes/6a810007cbe7508b132a8347"


def test_remove_favorite_raises_on_rejected_delete() -> None:
    """A rejected delete must raise rather than report a removal that did not happen."""
    from custom_components.hellofresh.models import HelloFreshFavorite

    # The refusal comes through the real request path, which raises for any 4xx.
    client, _session = _routed_client(
        {"/gw/cookbook/v1/external-recipes/srv-9": (403, {"error": "forbidden"})}
    )

    async def fake_search(_ids):
        return {
            "abc123": HelloFreshFavorite(
                bookmark_id="abc123-en-US", recipe_id="abc123", favorite_id="srv-9"
            )
        }, True

    client._async_search_favorites = fake_search  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="403"):
        loop.run_until_complete(client.async_remove_favorite("abc123"))


def test_list_favorites_pages_with_the_opaque_cursor() -> None:
    """external-recipes pages by an opaque `next_cursor`, echoed back verbatim.

    Shapes taken from real traffic: rows come newest-first, `total_count` reports the true
    cookbook size (the website's own UI only ever renders a 3-item preview), and the cursor
    is an opaque token that must be sent back as-is. An `offset` param is ignored by the
    server, so getting this wrong silently re-serves page one forever.
    """
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    pages = [
        {
            "data": [
                {
                    "id": "6a810684cbe7508b132a8457",
                    "bookmark_id": "59669b10043c3c7d9e0e9da2-en-US",
                    "title": "Crantastic Turkey Burgers",
                    "headline": "with Jammy Mayo and a Green Salad",
                    "thumbnail_url": "https://media.hellofresh.com/w_640/image/turkey.jpg",
                    "total_time": "PT35M",
                    "prep_time": "PT35M",
                    "nutrition": {"calories": 960, "protein": 43},
                    "created_at": "2026-08-16T00:38:28Z",
                }
            ],
            "pagination": {
                "has_more": True,
                "limit": 1,
                "total_count": 2,
                "next_cursor": "NmE4MTA2ODBjYmU3NTA4YjEzMmE4NDU2",
            },
        },
        {
            "data": [
                {
                    "id": "6a810680cbe7508b132a8456",
                    "bookmark_id": "590c7f243131001c5f56d143-en-US",
                    "title": "Lemon Basil Shrimp Skewers",
                }
            ],
            "pagination": {"has_more": False, "limit": 1, "total_count": 2},
        },
    ]
    seen_params: list[dict] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        assert method == "GET"
        assert path == "/gw/cookbook/v1/external-recipes"
        seen_params.append(dict(params or {}))
        return _StubResponse(200)

    call = {"n": 0}

    async def fake_response_json(_response):
        page = pages[min(call["n"], len(pages) - 1)]
        call["n"] += 1
        return page

    client._COOKBOOK_LIST_PAGE = 1
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    favorites = loop.run_until_complete(client.async_list_favorites())

    assert [f.recipe_id for f in favorites] == [
        "59669b10043c3c7d9e0e9da2",
        "590c7f243131001c5f56d143",
    ]
    # Full detail survives, unlike the id-only search endpoint.
    assert favorites[0].name == "Crantastic Turkey Burgers"
    assert favorites[0].calories_kcal == 960
    assert favorites[0].total_time_minutes == 35
    # Page one carries no cursor; page two echoes the server's token verbatim.
    assert "cursor" not in seen_params[0]
    assert seen_params[1]["cursor"] == "NmE4MTA2ODBjYmU3NTA4YjEzMmE4NDU2"


def test_list_favorites_stops_when_cursor_is_missing() -> None:
    """has_more with no usable cursor must end the loop, not spin re-requesting page one."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    calls = {"n": 0}

    async def fake_api_request(*_args, **_kwargs):
        calls["n"] += 1
        return _StubResponse(200)

    async def fake_response_json(_response):
        # Claims more pages exist but never hands back a token to reach them.
        return {
            "data": [{"id": "row-1", "bookmark_id": "aaa-en-US", "title": "Stuck"}],
            "pagination": {"has_more": True, "limit": 1, "total_count": 9},
        }

    client._COOKBOOK_LIST_PAGE = 1
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    favorites = loop.run_until_complete(client.async_list_favorites())

    assert [f.recipe_id for f in favorites] == ["aaa"]
    assert calls["n"] == 1


def test_list_favorites_stops_when_cursor_replays_the_same_page() -> None:
    """A cursor that re-serves identical rows must not accumulate duplicates."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    calls = {"n": 0}

    async def fake_api_request(*_args, **_kwargs):
        calls["n"] += 1
        return _StubResponse(200)

    async def fake_response_json(_response):
        return {
            "data": [{"id": "row-1", "bookmark_id": "aaa-en-US", "title": "Stuck"}],
            "pagination": {"has_more": True, "limit": 1, "next_cursor": "same-token"},
        }

    client._COOKBOOK_LIST_PAGE = 1
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    favorites = loop.run_until_complete(client.async_list_favorites())

    assert [f.recipe_id for f in favorites] == ["aaa"]
    # Second request contributed nothing new, so the loop stopped instead of burning
    # the whole page budget.
    assert calls["n"] == 2


def test_list_favorites_pages_past_a_page_of_imported_recipes(caplog) -> None:
    """A page of recipes imported from other sites (no ``bookmark_id``) must not end the listing.

    The cookbook also stores imports. Paging used to stop at a page that parsed to no
    bookmarks, then warn that pagination may have changed.
    """
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    pages = [
        {
            "data": [{"id": "imp-1", "title": "Grandma's Lasagna", "source_url": "https://x"}],
            "pagination": {"has_more": True, "total_count": 2, "next_cursor": "c2"},
        },
        {
            "data": [{"id": "row-2", "bookmark_id": "bbb-en-US", "title": "Shrimp Skewers"}],
            "pagination": {"has_more": False, "total_count": 2},
        },
    ]
    call = {"n": 0}

    async def fake_api_request(*_args, **_kwargs):
        return _StubResponse(200)

    async def fake_response_json(_response):
        page = pages[call["n"]]
        call["n"] += 1
        return page

    client._COOKBOOK_LIST_PAGE = 1
    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    favorites = loop.run_until_complete(client.async_list_favorites())

    assert [f.recipe_id for f in favorites] == ["bbb"]
    assert call["n"] == 2
    assert "pagination may have changed" not in caplog.text
    assert client._debug_trace["cookbook_attempts"][-1]["other_rows"] == 1


def test_catalog_rows_are_extracted_from_dehydrated_query_cache() -> None:
    """Catalog recipes live under a foodContentHubRecipe query whose `pages` is the flat list."""
    payload = {
        "pageProps": {
            "ssrPayload": {
                "dehydratedState": {
                    "queries": [
                        {
                            "queryKey": ["t9n", {"group": "recipe-archive"}],
                            "state": {"data": {"pages": [{"name": "not a recipe"}]}},
                        },
                        {
                            "queryKey": ["foodContentHubRecipe.all", {"limit": 20}],
                            "state": {
                                "data": {
                                    "pages": [
                                        {
                                            "recipeId": "61f051cc17c4db690168e112",
                                            "name": "Beef with Cheddar-Gouda Fondue",
                                            "imagePath": "/image/beef.jpg",
                                            "aggregateRating": 4.72,
                                            "aggregateRatingsCount": 3503,
                                            "prepTime": "PT35M",
                                        }
                                    ]
                                }
                            },
                        },
                    ]
                }
            }
        }
    }

    rows = HelloFreshClient._extract_catalog_rows(payload)

    assert len(rows) == 1
    assert rows[0]["recipeId"] == "61f051cc17c4db690168e112"


def test_catalog_rows_fall_back_to_best_rated_recipes() -> None:
    """When the query cache layout shifts, the page's bestRatedRecipes still works."""
    payload = {
        "pageProps": {
            "ssrPayload": {
                "dehydratedState": {"queries": []},
                "bestRatedRecipes": {"pages": [{"recipeId": "abc", "name": "Fallback Dish"}]},
            }
        }
    }

    rows = HelloFreshClient._extract_catalog_rows(payload)

    assert [row["name"] for row in rows] == ["Fallback Dish"]


def test_catalog_build_id_is_refreshed_once_on_404() -> None:
    """A rotated Next.js build id (deploy) must trigger exactly one re-scrape and retry."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._build_id = "stale-build"
    requested: list[str] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        requested.append(path)
        if path == "/recipes":
            return _StubResponse(200, text='window.x = {"buildId":"fresh-build"};')
        if path.startswith("/_next/data/stale-build/"):
            return _StubResponse(404)
        return _StubResponse(200)

    async def fake_response_json(_response):
        return {"ok": True}

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_catalog_json("recipes.json"))

    assert result == {"ok": True}
    assert client._build_id == "fresh-build"
    assert "/_next/data/stale-build/recipes.json" in requested
    assert "/_next/data/fresh-build/recipes.json" in requested


def _next_data_html(payload: dict) -> str:
    """A rendered catalog page carrying its SSR payload, as the real site ships it."""
    return (
        "<html><body><div>markup</div>"
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(payload)
        + "</script></body></html>"
    )


def test_catalog_falls_back_to_page_html_when_the_data_url_404s() -> None:
    """A 404 on EVERY build id must not empty the card.

    HelloFresh has served 404 for every `_next/data` catalog URL while the corresponding pages
    rendered perfectly — the All Recipes card reported "No recipes found" for the whole
    catalog. The same payload is embedded in the page's __NEXT_DATA__ blob, so the card keeps
    working through it.
    """
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._build_id = "b1"
    requested: list[str] = []
    # The HTML blob wraps the payload under `props`; the data URL does not.
    blob = {"props": {"pageProps": {"ssrPayload": {"marker": "from-html"}}}}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        requested.append(path)
        if path.startswith("/_next/data/"):
            return _StubResponse(404)
        if path == "/recipes":
            # Serves both the build-id re-scrape and the HTML fallback.
            return _StubResponse(200, text=_next_data_html(blob))
        return _StubResponse(404)

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_catalog_json("recipes.json"))

    # Unwrapped to the same shape the data URL returns, so callers need no special casing.
    assert result == {"pageProps": {"ssrPayload": {"marker": "from-html"}}}
    assert any(p.startswith("/_next/data/") for p in requested), "data URL was not tried first"


def test_catalog_html_fallback_maps_a_category_page_to_its_path() -> None:
    """`recipes/<slug>.json` must fall back to the `/recipes/<slug>` page, not `/recipes`."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._build_id = "b1"
    requested: list[str] = []
    blob = {"props": {"pageProps": {"ssrPayload": {"marker": "indian"}}}}

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        requested.append(path)
        if path.startswith("/_next/data/"):
            return _StubResponse(404)
        return _StubResponse(200, text=_next_data_html(blob))

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_catalog_json("recipes/indian-recipes.json"))

    assert result == {"pageProps": {"ssrPayload": {"marker": "indian"}}}
    assert "/recipes/indian-recipes" in requested


def test_catalog_prefers_the_data_url_when_it_works() -> None:
    """The fallback must not add a page fetch when the cheap JSON route is healthy."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._build_id = "b1"
    requested: list[str] = []
    auth_flags: list[bool] = []

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        requested.append(path)
        auth_flags.append(authenticated)
        return _StubResponse(200)

    async def fake_response_json(_response):
        return {"pageProps": {"ssrPayload": {"marker": "from-json"}}}

    client._async_api_request = fake_api_request  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client._async_get_catalog_json("recipes.json"))

    assert result == {"pageProps": {"ssrPayload": {"marker": "from-json"}}}
    assert requested == ["/_next/data/b1/recipes.json"], "an extra page fetch was made"
    # Public website document: the bearer token must NOT ride along.
    assert auth_flags == [False]


def test_catalog_html_fallback_survives_an_unparseable_page() -> None:
    """A page with no (or broken) __NEXT_DATA__ must return None, not raise."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    client._build_id = "b1"

    async def fake_api_request(
        method, path, params=None, json_payload=None, extra_headers=None, authenticated=True
    ):
        if path.startswith("/_next/data/"):
            return _StubResponse(404)
        return _StubResponse(200, text="<html><body>no blob here</body></html>")

    client._async_api_request = fake_api_request  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    assert loop.run_until_complete(client._async_get_catalog_json("recipes.json")) is None


def test_preview_meal_price_prices_hypothetical_selection() -> None:
    """Preview must price the REQUESTED courses, not the week's saved selection."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="r-a", name="A", course_index=1),
            HelloFreshRecipe(recipe_id="r-b", name="B", course_index=10),
        ],
    )
    subscription = HelloFreshSubscription(subscription_id="sub-1", account_id="42", locale="en-US")
    captured: dict[str, object] = {}

    async def fake_get_subscription(_week):
        return subscription

    async def fake_price(_sub, _week, course_quantities=None):
        captured["course_quantities"] = course_quantities
        return {
            "grandTotal": 90.91,
            "subTotal": 79.92,
            "shippingAmount": 10.99,
            "taxAmount": 0.0,
            "discountAmount": 0.0,
            "couponCode": "",
            "products": [
                {
                    "handle": "US-CHARGE-0-0-0",
                    "charges": [
                        {
                            "reason": "premium",
                            "amount": 1398,
                            "entity_id": "6a0df034bff716338a6d6f90",
                            "entity_type": "recipe",
                            "strategy": "per_meal",
                        }
                    ],
                }
            ],
        }

    client._get_known_week_or_raise = lambda _week_id, _subscription_id=None: week  # type: ignore[method-assign]
    client._async_get_subscription_for_week = fake_get_subscription  # type: ignore[method-assign]
    client._async_get_cart_price_for_week = fake_price  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(
        client.async_preview_meal_price("2026-W39", ["r-a", "r-b"], {"r-b": 2})
    )

    # Recipe ids are resolved to the course indexes the cart is keyed by.
    assert captured["course_quantities"] == {1: 1, 10: 2}
    assert result["grand_total"] == 90.91
    # A meal at quantity 2 takes two of the box's meals.
    assert result["meal_count"] == 3
    assert result["surcharges"][0]["reason"] == "premium"
    # Surcharges arrive in minor units and are exposed both ways.
    assert result["surcharges"][0]["amount_cents"] == 1398
    assert result["surcharges"][0]["amount"] == 13.98


def test_preview_meal_price_rejects_unknown_recipes() -> None:
    """An id that is not on the week (or has no course index) must fail loudly."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[HelloFreshRecipe(recipe_id="r-a", name="A", course_index=1)],
    )

    async def fake_get_subscription(_week):
        return HelloFreshSubscription(subscription_id="sub-1", account_id="42", locale="en-US")

    client._get_known_week_or_raise = lambda _week_id, _subscription_id=None: week  # type: ignore[method-assign]
    client._async_get_subscription_for_week = fake_get_subscription  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="Unknown recipes"):
        loop.run_until_complete(client.async_preview_meal_price("2026-W39", ["r-a", "nope"]))


def test_preview_price_payload_resizes_box_sku_for_meal_count() -> None:
    """Pricing more meals than the current box holds must upgrade the SKU, as a save does."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    groups = [
        {
            "handle": "US-CHARGE-0-0-0",
            "boxSku": "US-CBU-3-2-0",
            "quantityPerCourse": [{"index": 1, "quantity": 1}],
            "recipeIndexes": ["1"],
        }
    ]

    overridden = client._override_cart_selection_groups(
        groups, {1: 1, 5: 1, 9: 1, 14: 1}, default_box_sku="US-CBU-3-2-0"
    )

    assert len(overridden) == 1
    # 4 distinct meals -> the meal digit moves 3 -> 4.
    assert overridden[0]["boxSku"] == "US-CBU-4-2-0"
    assert overridden[0]["recipeIndexes"] == ["1", "5", "9", "14"]
    assert overridden[0]["quantityPerCourse"] == [
        {"index": 1, "quantity": 1},
        {"index": 5, "quantity": 1},
        {"index": 9, "quantity": 1},
        {"index": 14, "quantity": 1},
    ]


def test_cart_price_payload_is_built_like_the_apps() -> None:
    """The exact-price request can be built from a real menu, which carries no charge handles.

    Real weeks were always skipped ("missing_payload") because the builder wanted a
    ``charge.handle`` the menu never has and a full street address. HelloFresh's Android app
    builds ``<CC>-CHARGE-0-0-0`` itself, lists a meal once per portion, adds each Market
    add-on as its own product and sends only the postcode.
    """
    client = HelloFreshClient(session=object(), access_token="t", country="us")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        servings=2,
        raw={"shippingAddress": {"postcode": "02101"}, "product": {"sku": "US-CBU-3-2-0"}},
    )
    week = HelloFreshWeek(
        week_id="2026-W43",
        display_name="Week 43",
        subscription_id="1000001",
        raw={
            "product": {"handle": "US-CBU-3-2-0", "price": 6594},
            "deliveryOption": {"handle": "US-1-0800-2000"},
            "_menu_payload": {
                "meals": [
                    {"index": 7, "selection": {"quantity": 2}, "recipe": {"id": "a"}},
                    {"index": 9, "selection": {"quantity": 1}, "recipe": {"id": "b"}},
                    {"index": 12, "selection": {"quantity": 0}, "recipe": {"id": "c"}},
                ]
            },
        },
        market_items=[
            HelloFreshMarketItem(
                item_id="m1",
                name="Garlic Bread",
                index=10773,
                sku="US-AAB-0-0-0",
                is_selected=True,
                selected_quantity=2,
            ),
            HelloFreshMarketItem(item_id="m2", name="Cookies", index=10800, sku="US-ADE-0-0-0"),
        ],
    )

    payload = client._build_cart_price_payload(subscription, week)

    assert payload is not None
    assert payload["shippingAddress"] == {"postcode": "02101"}
    assert "planID" not in payload and "locale" not in payload
    box, charge, addon = payload["products"]
    assert box == {
        "handle": "US-CBU-3-2-0",
        "deliveryOption": "US-1-0800-2000",
        "hfWeek": "2026-W43",
        "unitPrice": 65.94,
    }
    assert charge == {
        "boxSku": "US-CBU-3-2-0",
        "handle": "US-CHARGE-0-0-0",
        "hfWeek": "2026-W43",
        "quantityPerCourse": [{"index": 7, "quantity": 2}, {"index": 9, "quantity": 1}],
        "recipeIndexes": ["7", "7", "9"],
    }
    assert addon == {
        "boxSku": "US-AAB-0-0-0",
        "handle": "US-AAB-0-0-0",
        "hfWeek": "2026-W43",
        "quantityPerCourse": [{"index": 10773, "quantity": 2}],
        "recipeIndexes": ["10773"],
    }


def test_cart_price_sends_the_regions_code() -> None:
    """The subscription's address holds its region as an object; the request wants the code.

    Sent as the object, every week's price was refused with HTTP 400 ("failed to parse price
    calculation request"). Without a code the region is left out, as HelloFresh's app does.
    """
    client = HelloFreshClient(session=object(), access_token="t", country="us")  # type: ignore[arg-type]
    address = {
        "address1": "1 Example Street",
        "postcode": "02101",
        "region": {"code": "MA", "name": "Massachusetts"},
    }

    assert client._extract_shipping_address_payload({"shippingAddress": address}) == {
        "address1": "1 Example Street",
        "postcode": "02101",
        "region": "MA",
    }
    address["region"] = {"name": "Massachusetts"}
    assert client._extract_shipping_address_payload({"shippingAddress": address}) == {
        "address1": "1 Example Street",
        "postcode": "02101",
    }


def test_calculate_sends_the_subscriptions_coupon() -> None:
    """``/gw/calculate`` prices the plan with its active coupon, as the app sends it."""
    client = HelloFreshClient(session=object(), access_token="t", country="us")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        raw={
            "customerPlanId": "plan-1",
            "couponCode": "SAVE10",
            "product": {"sku": "US-CBU-3-2-0"},
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )

    payload = client._build_calculate_payload(subscription)

    assert payload is not None
    assert payload["couponCode"] == "SAVE10"


def test_menu_delivery_option_is_read_from_its_own_field() -> None:
    """The menu's ``delivery-option`` is ``deliveryOption.handle``, never the product's handle."""
    client = HelloFreshClient(session=object(), access_token="t", country="us")  # type: ignore[arg-type]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        account_id="20000001",
        locale="en-US",
        servings=2,
        raw={"customerPlanId": "plan-1", "preset": "quick", "postcode": "02101"},
    )
    week = HelloFreshWeek(
        week_id="2026-W43",
        display_name="Week 43",
        subscription_id="1000001",
        raw={
            # Key order puts the product's handle first, as a deep search would find it.
            "product": {"handle": "US-CBU-3-2-0"},
            "deliveryOption": {"handle": "US-1-0800-2000"},
        },
    )

    params = client._build_delivery_menu_params(subscription, week)

    assert params is not None
    assert params["delivery-option"] == "US-1-0800-2000"
    assert params["product-sku"] == "US-CBU-3-2-0"


def _catalog_page_payload() -> dict:
    """A category page's react-query cache, mirroring the real Next.js payload's shape.

    A real category page carries THREE recipe queries: two scoped to the category by a
    ``recipeCollectionTags.id`` filter, and one generic "best rated overall" query that is
    identical on every category page.
    """

    def _query(name, where, pages):
        return {
            "queryKey": [name, {"searchParams": {"limit": len(pages), "where": where}}],
            "state": {"data": {"pages": pages}},
        }

    tag = {"recipeCollectionTags.id": {"equals": "69e66c8781155241b64c0d33"}}
    return {
        "pageProps": {
            "ssrPayload": {
                "dehydratedState": {
                    "queries": [
                        # Collection METADATA (the category's own title) — not recipes.
                        {
                            "queryKey": ["foodContentHubRecipeCollection.search", {}],
                            "state": {"data": {"docs": [{"name": "Indian Recipes"}]}},
                        },
                        _query(
                            "foodContentHubRecipe.all",
                            {**tag, "prepTime": {"in": ["PT20M"]}},
                            [{"recipeId": "i1", "name": "Tandoori Chicken"}],
                        ),
                        _query(
                            "foodContentHubRecipe.all",
                            tag,
                            [{"recipeId": "i2", "name": "Butter Chicken & Rice"}],
                        ),
                        # Generic cross-site listing: no collection tag.
                        _query(
                            "foodContentHubRecipe.all",
                            {"ratingsCount": {"greater_than_equal": 100}},
                            [
                                {"recipeId": "g1", "name": "Beef with Cheddar-Gouda Fondue"},
                                {"recipeId": "g2", "name": "Onion Crunch Chicken"},
                            ],
                        ),
                    ]
                },
                "bestRatedRecipes": {
                    "pages": [{"recipeId": "g1", "name": "Beef with Cheddar-Gouda Fondue"}]
                },
            }
        }
    }


def test_category_listing_excludes_the_generic_best_rated_query() -> None:
    """Picking a category must return THAT category's recipes.

    Every category page also embeds a generic "best rated overall" query — the same top-20 on
    every page. Concatenating it let it dominate (it is the largest and comes last), so
    "Indian Recipes" rendered beef fondue and steak. Only collection-tagged queries count.
    """
    rows = HelloFreshClient._extract_catalog_rows(
        _catalog_page_payload(), collection="indian-recipes"
    )
    names = [row["name"] for row in rows]

    assert names == ["Tandoori Chicken", "Butter Chicken & Rice"]
    assert not any("Fondue" in name for name in names)


def test_collection_scoped_queries_are_not_dropped_as_metadata() -> None:
    """The category queries must survive the collection-metadata exclusion.

    The original code excluded any query whose SERIALIZED key contained "Collection" — but the
    category queries carry `recipeCollectionTags` inside their `where` clause, so that test
    discarded exactly the rows we want and left only the generic list. The exclusion must match
    the query NAME, not the whole key.
    """
    rows = HelloFreshClient._extract_catalog_rows(
        _catalog_page_payload(), collection="indian-recipes"
    )

    assert rows, "collection-tagged queries were dropped"
    # The metadata query's payload must not leak in as if it were a recipe.
    assert all(row.get("name") != "Indian Recipes" for row in rows)


def test_top_level_listing_still_uses_the_generic_query() -> None:
    """Without a collection, the generic best-rated list is exactly what we want."""
    rows = HelloFreshClient._extract_catalog_rows(_catalog_page_payload())
    names = [row["name"] for row in rows]

    assert "Beef with Cheddar-Gouda Fondue" in names


def test_category_listing_does_not_fall_back_to_best_rated() -> None:
    """An empty category must render empty, not silently show unrelated recipes.

    `bestRatedRecipes` IS the generic list, so falling back to it for a category would
    reintroduce the very bug this guards against.
    """
    payload = _catalog_page_payload()
    queries = payload["pageProps"]["ssrPayload"]["dehydratedState"]["queries"]
    # Drop both collection-scoped queries, leaving metadata + the generic listing.
    payload["pageProps"]["ssrPayload"]["dehydratedState"]["queries"] = [
        q
        for q in queries
        if "recipeCollectionTags" not in json.dumps(q.get("queryKey"), default=str)
    ]

    rows = HelloFreshClient._extract_catalog_rows(payload, collection="indian-recipes")

    assert rows == []


def test_category_listing_includes_the_collections_own_recipe_list() -> None:
    """`collection.recipes` is the category's canonical listing and must be read.

    Reading only the react-query rails gave ~10 recipes for a category the website lists 30 for
    (Noodle: 10 vs 30; Chicken: 14 vs 30). Both sources are merged — the rails do contribute a
    few extras — and deduped by recipe id downstream.
    """
    payload = _catalog_page_payload()
    payload["pageProps"]["ssrPayload"]["collection"] = {
        "recipes": [
            {"recipeId": "c1", "name": "Szechuan Pork Noodle Stir-Fry"},
            {"recipeId": "c2", "name": "Chicken Ramen in a Shoyu-Style Broth"},
        ]
    }

    rows = HelloFreshClient._extract_catalog_rows(payload, collection="noodle-recipes")
    names = [row["name"] for row in rows]

    assert "Szechuan Pork Noodle Stir-Fry" in names
    assert "Chicken Ramen in a Shoyu-Style Broth" in names
    # The rails' own rows still contribute.
    assert "Tandoori Chicken" in names
    # ...and the generic best-rated list is still excluded.
    assert not any("Fondue" in name for name in names)


def test_nested_category_path_comes_from_breadcrumbs() -> None:
    """A child category is NOT reachable at its bare slug.

    /recipes/ramen-noodles 301-redirects away; the real page is
    /recipes/noodle-recipes/ramen-noodles. The breadcrumb trail carries that path, so `path`
    (not `slug`) is what a lookup must use.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeCollection

    child = HelloFreshRecipeCollection.from_api(
        {
            "id": "abc",
            "slug": "ramen-noodles",
            "name": "Ramen Noodle Recipes",
            "breadcrumbs": [
                {"url": "/recipes", "label": "Recipes"},
                {"url": "/recipes/noodle-recipes", "label": "Noodle Recipes"},
                {"url": "/recipes/noodle-recipes/ramen-noodles", "label": "Ramen"},
            ],
        }
    )

    assert child.slug == "ramen-noodles"
    assert child.path == "noodle-recipes/ramen-noodles"
    assert child.as_dict()["path"] == "noodle-recipes/ramen-noodles"


def test_collection_path_falls_back_to_the_slug() -> None:
    """A top-level category has no useful breadcrumb depth; its slug IS its path."""
    from custom_components.hellofresh.models import HelloFreshRecipeCollection

    top = HelloFreshRecipeCollection.from_api({"slug": "noodle-recipes", "name": "Noodle"})

    assert top.path == "noodle-recipes"
    assert top.as_dict()["path"] == "noodle-recipes"


def test_catalog_page_url_handles_a_nested_collection() -> None:
    """A nested path must produce a nested data URL, not a flattened one."""
    assert HelloFreshClient._catalog_page_params(None)[0] == "recipes.json"
    assert (
        HelloFreshClient._catalog_page_params("noodle-recipes")[0] == "recipes/noodle-recipes.json"
    )
    assert (
        HelloFreshClient._catalog_page_params("noodle-recipes/ramen-noodles")[0]
        == "recipes/noodle-recipes/ramen-noodles.json"
    )


def test_recipe_collections_are_not_truncated_or_filtered() -> None:
    """Every category HelloFresh publishes must survive parsing.

    The chips are the card's only way to reach a category, so silently dropping rows makes
    whole cuisines unreachable while the card still looks complete — the failure mode that
    prompted "I don't see Indian recipes in the list". The real US catalog returns ~60
    categories; this fixture mirrors its shape, including rows that must NOT be dropped
    (no image, extra unknown keys) alongside genuinely unusable ones.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeCollection

    docs = [
        {"slug": "chicken-recipes", "name": "Chicken Recipes", "imagePath": "/image/c.jpg"},
        {"slug": "indian-recipes", "name": "Indian Recipes", "imagePath": "/image/i.jpg"},
        # No image: still a perfectly navigable category.
        {"slug": "thai-recipes", "name": "Thai Recipes"},
        # Unknown extra keys must not disqualify a row.
        {"slug": "korean-recipes", "name": "Korean Recipes", "somethingNew": {"a": 1}},
        # Genuinely unusable — no slug to navigate to, no name to label.
        {"name": "Nameless"},
        {"slug": "no-name-recipes"},
        "not a dict",
    ]

    parsed = [
        HelloFreshRecipeCollection.from_api(row, image_base=HelloFreshClient._CATALOG_IMAGE_BASE)
        for row in docs
    ]
    kept = [row for row in parsed if row is not None]

    assert [row.slug for row in kept] == [
        "chicken-recipes",
        "indian-recipes",
        "thai-recipes",
        "korean-recipes",
    ]
    # An imageless category is navigable and must be kept, image or not.
    assert next(row for row in kept if row.slug == "thai-recipes").name == "Thai Recipes"


def test_catalog_image_path_resolves_against_the_cdn_host() -> None:
    """Catalog rows carry a bare `imagePath`; it must become a usable absolute URL.

    Verified against the live site rather than the HAR captures: the browser had these images
    cached, so no image request appears in any export. An earlier revision inferred a
    CloudFront host from the menus-service payload and shipped it — every URL it built 502'd,
    so the whole catalog rendered imageless while this test happily asserted the broken value.
    Hence the shape assertions below: the `hellofresh_s3` segment and the resize transform are
    both load-bearing, and pinning them is what makes this test able to fail again.
    """
    from custom_components.hellofresh.models import HelloFreshCatalogRecipe

    recipe = HelloFreshCatalogRecipe.from_api(
        {
            "recipeId": "61f051cc17c4db690168e112",
            "name": "Beef with Cheddar-Gouda Fondue",
            "imagePath": "/image/beef-with-cheddar-gouda-fondue-6aa5702d.jpg",
        },
        image_base=HelloFreshClient._CATALOG_IMAGE_BASE,
    )

    assert recipe.image_url == (
        "https://img.hellofresh.com/f_auto,fl_lossy,q_auto,w_640/hellofresh_s3"
        "/image/beef-with-cheddar-gouda-fondue-6aa5702d.jpg"
    )
    # The path segment Cloudinary needs; without it the CDN answers 404.
    assert "/hellofresh_s3/image/" in recipe.image_url
    # A width transform must be present: untransformed, this asset is ~1.7 MB versus ~73 KB.
    assert "w_640" in recipe.image_url


def test_catalog_absolute_image_url_is_left_alone() -> None:
    """A row that already carries an absolute URL must not get the CDN host prefixed onto it."""
    from custom_components.hellofresh.models import HelloFreshCatalogRecipe

    recipe = HelloFreshCatalogRecipe.from_api(
        {"recipeId": "abc", "name": "N", "imagePath": "https://cdn.example/image/x.jpg"},
        image_base=HelloFreshClient._CATALOG_IMAGE_BASE,
    )

    assert recipe.image_url == "https://cdn.example/image/x.jpg"


# ---------------------------------------------------------------------------
# Recipe detail, profile completion, secondary favorites store
# ---------------------------------------------------------------------------


def _recipe_detail_payload() -> dict:
    """Trimmed but structurally faithful copy of a real /gw/recipes/recipes/{id} response."""
    return {
        "id": "6819dfd55efe69a088447ef3",
        "uuid": "6bbbdb6a-1c15-4724-9d97-5dd46c317b66",
        "name": "Crispy Parmesan Chicken",
        "headline": "with Pearl Couscous & Lemony Carrots",
        "description": "Consider plain chicken a thing of the past.",
        "slug": "crispy-parmesan-chicken",
        # Real payloads carry BOTH, and the absolute one is the dead CloudFront host.
        "imagePath": "/image/chicken.jpeg",
        "imageLink": "https://d3hvwccx09j84u.cloudfront.net/0,0/image/chicken.jpeg",
        "videoLink": None,
        "cardLink": "https://www.hellofresh.com/recipecards/card/6bbbdb6a-en-US-auto.pdf",
        "websiteUrl": "https://www.hellofresh.com/recipes/crispy-parmesan-chicken-6819dfd5",
        "difficulty": 2,
        "prepTime": "PT40M",
        "totalTime": "PT10M",
        "averageRating": 3.6,
        "ratingsCount": 1411,
        "favoritesCount": 571,
        "category": {"name": "Poultry", "slug": "poultry"},
        "cuisines": [{"name": "North America", "slug": "american"}],
        # Only `displayLabel` tags are badged on the website; the rest are internal groupings.
        "tags": [
            {"name": "Protein Smart", "slug": "protein-smart", "displayLabel": True},
            {"name": "latin-american-faves", "slug": "latin-american-faves", "displayLabel": False},
        ],
        "allergens": [
            {"id": "57962a07b7e8697d4b3052fa", "name": "Milk", "slug": "milk", "tracesOf": False},
            {"id": "60368d89cdbdf450236ad8cd", "name": "Wheat", "slug": "wheat", "tracesOf": False},
        ],
        "utensils": [{"name": "Medium Pot"}, {"name": "Peeler"}],
        "nutrition": [
            {"name": "Calories", "amount": 720, "unit": "kcal"},
            {"name": "Fat", "amount": 33, "unit": "g"},
        ],
        "ingredients": [
            {
                "id": "ing-sour-cream",
                "name": "Sour Cream",
                # Same pair as the recipe photo: a bare path and a dead-CloudFront link.
                "imagePath": "/ingredient/sour-cream.png",
                "imageLink": "https://d3hvwccx09j84u.cloudfront.net/200,200/ingredient/sour-cream.png",
                "shipped": True,
                # Allergens by id, resolved against the recipe's own `allergens` list.
                "allergens": ["57962a07b7e8697d4b3052fa"],
            },
            {"id": "ing-salt", "name": "Salt", "shipped": False, "allergens": []},
        ],
        "yields": [
            {
                "yields": 2,
                "ingredients": [
                    {"id": "ing-sour-cream", "amount": 1.5, "unit": "tablespoon"},
                ],
            },
            {
                "yields": 4,
                "ingredients": [
                    {"id": "ing-sour-cream", "amount": 3, "unit": "tablespoon"},
                ],
            },
        ],
        "steps": [
            {
                "index": 1,
                "instructions": "\n\nPreheat oven to 425 degrees.\n\n\nWash produce.\n\n",
                "instructionsHTML": (
                    "<ul>\n<li>\n<p>Preheat oven to <strong>425 degrees</strong>.</p>\n</li>\n"
                    "<li>\n<p>Wash <strong>produce</strong>.</p>\n</li>\n</ul>"
                ),
                "images": [
                    {
                        "link": "https://d3hvwccx09j84u.cloudfront.net/0,0/6819dfd55efe69a088447ef3/step-1.jpg",
                        "path": "/6819dfd55efe69a088447ef3/step-1.jpg",
                        "caption": "Preheat ",
                    }
                ],
                # Zero-padded minutes, named after the step, temperature unused (always null).
                "timers": [
                    {
                        "name": "Preheat",
                        "duration": "PT05M",
                        "temperature": None,
                        "temperatureUnit": None,
                    }
                ],
                "ingredients": [],
                "utensils": [],
                "videos": [],
            },
            # An older/partial step: no HTML, photo or timers. Every field still has to exist.
            {"index": 2, "instructions": "Cook the chicken."},
        ],
    }


def test_recipe_detail_parses_steps_ingredients_and_metadata() -> None:
    """The /gw/ recipe API carries everything the website's detail page shows."""
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    detail = HelloFreshRecipeDetail.from_api(_recipe_detail_payload())

    assert detail.name == "Crispy Parmesan Chicken"
    assert detail.prep_time_minutes == 40
    assert detail.difficulty == 2
    assert detail.category == "Poultry"
    assert detail.allergens == ["Milk", "Wheat"]
    assert detail.utensils == ["Medium Pot", "Peeler"]
    assert detail.calories_kcal == 720
    assert detail.nutrition["Fat"] == "33g"
    assert detail.card_url.endswith(".pdf")
    # Blank-line padding in the raw instructions is collapsed, not passed through.
    assert detail.steps[0]["instructions"] == "Preheat oven to 425 degrees.\nWash produce."
    assert len(detail.steps) == 2
    # A step with no photo or timers still carries every key, empty rather than missing.
    assert detail.steps[1] == {
        "index": 2,
        "instructions": "Cook the chicken.",
        "paragraphs": [],
        "image_url": None,
        "caption": None,
        "timers": [],
    }


def test_recipe_detail_steps_keep_their_photo_caption_timers_and_bold_text() -> None:
    """Each step carries HelloFresh's photo, its caption, its timers and its bold emphasis.

    Shape per HAR 52 (2026-09-28). The step photo follows the recipe photo's rule — `path`
    joined to the verified host, the dead-CloudFront `link` only as a last resort — and the
    site itself loads these paths from the same `hellofresh_s3` bucket.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    detail = HelloFreshRecipeDetail.from_api(
        _recipe_detail_payload(), image_base=HelloFreshClient._CATALOG_IMAGE_BASE
    )

    step = detail.steps[0]
    assert step["image_url"] == (
        "https://img.hellofresh.com/f_auto,fl_lossy,q_auto,w_640/hellofresh_s3"
        "/6819dfd55efe69a088447ef3/step-1.jpg"
    )
    assert step["caption"] == "Preheat"
    assert step["timers"] == [{"name": "Preheat", "seconds": 300}]
    # Plain text stays for automations; the runs carry the same words plus the bold.
    assert step["instructions"] == "Preheat oven to 425 degrees.\nWash produce."
    assert step["paragraphs"] == [
        [
            {"text": "Preheat oven to ", "bold": False},
            {"text": "425 degrees", "bold": True},
            {"text": ".", "bold": False},
        ],
        [
            {"text": "Wash ", "bold": False},
            {"text": "produce", "bold": True},
            {"text": ".", "bold": False},
        ],
    ]


def test_recipe_detail_step_timers_keep_seconds_and_drop_what_they_cannot_read() -> None:
    """A short rest timer must not round away; an unreadable one is dropped, not zeroed."""
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    payload = _recipe_detail_payload()
    payload["steps"][0]["timers"] = [
        {"name": "Rest", "duration": "PT30S"},
        {"name": "Broken", "duration": "soon"},
        {"name": "  ", "duration": "PT1M30S"},
        "not-a-timer",
    ]
    # No path: the link is still better than no photo. A blank caption is None, not "".
    payload["steps"][0]["images"] = [{"link": "https://cdn.example/step-1.jpeg", "caption": ""}]

    step = HelloFreshRecipeDetail.from_api(payload).steps[0]

    assert step["timers"] == [{"name": "Rest", "seconds": 30}, {"name": None, "seconds": 90}]
    assert step["image_url"] == "https://cdn.example/step-1.jpeg"
    assert step["caption"] is None


def test_step_html_becomes_text_runs_never_markup() -> None:
    """HelloFresh's step HTML is reduced to {text, bold} runs; no markup survives.

    Mirrors the real markup (HAR 52): `<ul><li><p>` per sub-step, `<strong>` ingredient names
    (sometimes split around a bare space), and a colour `<span>` around 4-serving quantities.
    """
    from custom_components.hellofresh.models import _rich_paragraphs

    html = (
        "<ul>\n<li>\n<p>Heat a <strong>drizzle of oil </strong>in same pan. Add "
        "<strong>sliced</strong> <strong>steak</strong>.</p>\n</li>\n<li>\n<p>Add "
        '<strong>1¼ cups water</strong> <span style="color: rgb(0, 86, 44)">(2¼ cups for 4 '
        "servings)</span>&nbsp;&amp; stir<script>alert(1)</script>.</p>\n</li>\n</ul>"
    )
    assert _rich_paragraphs(html) == [
        [
            {"text": "Heat a ", "bold": False},
            {"text": "drizzle of oil ", "bold": True},
            {"text": "in same pan. Add ", "bold": False},
            {"text": "sliced steak", "bold": True},
            {"text": ".", "bold": False},
        ],
        [
            {"text": "Add ", "bold": False},
            {"text": "1¼ cups water ", "bold": True},
            {"text": "(2¼ cups for 4 servings) & stir.", "bold": False},
        ],
    ]
    assert _rich_paragraphs("") == []
    assert _rich_paragraphs(None) == []


def test_recipe_detail_ingredients_carry_a_working_photo_and_their_allergens() -> None:
    """Ingredient photos use the working host, and each ingredient names its own allergens.

    An ingredient's `imageLink` is the same dead CloudFront host as the recipe photo's (HTTP
    502, checked 2026-09-28), so the path is joined to the verified host. Allergens arrive as
    ids resolved against the recipe's allergen list; an id that list lacks is dropped.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    payload = _recipe_detail_payload()
    payload["ingredients"][1]["allergens"] = ["not-on-the-recipe", {"name": "Sesame"}]

    sour, salt = HelloFreshRecipeDetail.from_api(
        payload, image_base=HelloFreshClient._CATALOG_IMAGE_BASE
    ).ingredients

    assert sour["image_url"] == (
        "https://img.hellofresh.com/f_auto,fl_lossy,q_auto,w_640/hellofresh_s3"
        "/ingredient/sour-cream.png"
    )
    assert "cloudfront" not in sour["image_url"]
    assert sour["allergens"] == ["Milk"]
    assert salt["allergens"] == ["Sesame"]
    assert salt["image_url"] is None


def test_recipe_detail_labels_are_only_the_tags_hellofresh_badges() -> None:
    """`labels` is what the website badges; `tags` keeps every grouping for automations."""
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    detail = HelloFreshRecipeDetail.from_api(_recipe_detail_payload())

    assert detail.labels == ["Protein Smart"]
    assert detail.tags == ["Protein Smart", "latin-american-faves"]
    assert detail.as_dict()["labels"] == ["Protein Smart"]


def test_recipe_detail_image_uses_the_working_host_not_the_payloads_own_link() -> None:
    """The recipe photo must resolve, which means IGNORING the payload's own `imageLink`.

    The detail payload offers both a bare `imagePath` and a ready-made absolute `imageLink`,
    and the convenient one is dead: `imageLink` points at a CloudFront distribution that now
    answers 502 for every path. Taking it at face value is what left the detail sheet with no
    photo, so the path is joined to the verified host instead.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    detail = HelloFreshRecipeDetail.from_api(
        _recipe_detail_payload(), image_base=HelloFreshClient._CATALOG_IMAGE_BASE
    )

    assert detail.image_url == (
        "https://img.hellofresh.com/f_auto,fl_lossy,q_auto,w_640/hellofresh_s3/image/chicken.jpeg"
    )
    assert "cloudfront" not in detail.image_url


def test_recipe_detail_never_falls_back_to_the_dead_cloudfront_link() -> None:
    """Without `imagePath`, a live `imageLink` still helps — but the CloudFront one never does.

    The retired distribution answers 502 for every path, so rendering it only draws a broken
    image. No photo is the better answer.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    payload = _recipe_detail_payload()
    del payload["imagePath"]
    base = HelloFreshClient._CATALOG_IMAGE_BASE
    assert HelloFreshRecipeDetail.from_api(payload, image_base=base).image_url is None

    payload["imageLink"] = "https://img.example/live/chicken.jpeg"
    assert HelloFreshRecipeDetail.from_api(payload, image_base=base).image_url == (
        "https://img.example/live/chicken.jpeg"
    )


def test_usable_image_url_rules() -> None:
    """One rule for every payload image field: working URL as-is, bare path joined, dead dropped."""
    from custom_components.hellofresh.models import _usable_image_url

    base = HelloFreshClient._CATALOG_IMAGE_BASE
    dead = "https://d3hvwccx09j84u.cloudfront.net/0,0/image/x.jpg"
    live = "https://img.hellofresh.com/q_auto/recipes/image/x.jpg"
    assert _usable_image_url((live, "/image/y.jpg"), base) == live
    assert _usable_image_url((None, "", "/image/x.jpg", dead), base) == f"{base}/image/x.jpg"
    assert _usable_image_url((dead,), base) is None
    assert _usable_image_url((dead.replace("https", "HTTPS"),), base) is None
    # A bare path with no host to join is unusable, so the next candidate is tried.
    assert _usable_image_url(("/image/x.jpg", live), None) == live
    assert _usable_image_url(("/image/x.jpg",), None) is None
    assert _usable_image_url(("javascript:alert(1)", 5), base) is None


def test_every_menu_source_yields_a_loadable_photo() -> None:
    """Each weekly-menu source spells its photo differently (HAR 53, 2026-09-28).

    my-deliveries/menu has a full `image` URL on the working host; the menus-service fallback
    only a bare `imagePath` beside a dead-CloudFront `imageLink`; customer-complaints only a bare
    snake_case `image_path`. Copying the first field verbatim left the fallback weeks with bare
    paths the cards cannot load, and customer-complaints weeks with no photo at all.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]
    base = HelloFreshClient._CATALOG_IMAGE_BASE

    menu = client._recipe_from_raw_meal(
        {
            "recipe": {
                "id": "r1",
                "name": "A",
                "image": "https://img.hellofresh.com/q_auto/recipes/image/a.jpg",
            }
        }
    )
    fallback = client._recipe_from_raw_meal(
        {
            "recipe": {
                "id": "r2",
                "name": "B",
                "imagePath": "/image/b.jpg",
                "imageLink": "https://d3hvwccx09j84u.cloudfront.net/0,0/image/b.jpg",
            }
        }
    )
    complaints = client._recipe_from_raw_meal(
        {"id": "r3", "name": "C", "image_path": "/image/c.jpeg"}
    )

    assert menu.image_url == "https://img.hellofresh.com/q_auto/recipes/image/a.jpg"
    assert fallback.image_url == f"{base}/image/b.jpg"
    assert complaints.image_url == f"{base}/image/c.jpeg"


def test_recipe_detail_scales_ingredient_amounts_to_servings() -> None:
    """Ingredient amounts come from the matching `yields` entry, so servings must scale them."""
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    base = HelloFreshClient._CATALOG_IMAGE_BASE
    two = HelloFreshRecipeDetail.from_api(_recipe_detail_payload(), image_base=base)
    four = HelloFreshRecipeDetail.from_api(_recipe_detail_payload(), servings=4, image_base=base)

    assert two.available_yields == [2, 4]
    # Defaults to the smallest yield (the standard 2-person box), matching the website.
    assert two.servings == 2
    assert two.ingredients[0] == {
        "name": "Sour Cream",
        "amount": 1.5,
        "unit": "tablespoon",
        "image_url": f"{base}/ingredient/sour-cream.png",
        "shipped": True,
        "allergens": ["Milk"],
    }
    assert four.servings == 4
    assert four.ingredients[0]["amount"] == 3
    # A pantry staple with no per-yield amount still appears, flagged as not shipped.
    assert two.ingredients[1]["name"] == "Salt"
    assert two.ingredients[1]["amount"] is None
    assert two.ingredients[1]["shipped"] is False


def test_recipe_detail_falls_back_when_requested_servings_unavailable() -> None:
    """Asking for a serving count the recipe doesn't offer must not blank the ingredients."""
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    detail = HelloFreshRecipeDetail.from_api(_recipe_detail_payload(), servings=7)

    assert detail.servings == 2
    assert detail.ingredients[0]["amount"] == 1.5


def test_recipe_detail_request_uses_the_gw_api_not_the_website() -> None:
    """This endpoint must not depend on the scraped Next.js build id."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    called: dict[str, object] = {}

    async def fake_api_get(path, params=None, extra_headers=None):
        called["path"] = path
        called["params"] = params
        return _StubResponse(200)

    async def fake_response_json(_response):
        return _recipe_detail_payload()

    async def fake_search(_ids):
        return {}, True

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]
    client._async_search_favorites = fake_search  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    detail = loop.run_until_complete(client.async_get_recipe_detail("6819dfd55efe69a088447ef3"))

    assert called["path"] == "/gw/recipes/recipes/6819dfd55efe69a088447ef3"
    assert called["params"]["country"] == "US"
    assert client._build_id is None  # no build-id scraping happened
    assert detail.is_favorite is False


def test_recipe_detail_leaves_favorite_unknown_when_cookbook_fails() -> None:
    """A cookbook outage must not fail the recipe lookup or fake a not-favorited answer."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def fake_api_get(path, params=None, extra_headers=None):
        return _StubResponse(200)

    async def fake_response_json(_response):
        return _recipe_detail_payload()

    async def fake_search(_ids):
        return {}, False  # every batch failed

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]
    client._async_search_favorites = fake_search  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    detail = loop.run_until_complete(client.async_get_recipe_detail("abc123"))

    assert detail.is_favorite is None


def test_recipe_detail_raises_clear_error_on_404() -> None:
    """An unknown recipe id should say so rather than surfacing a generic failure.

    The 404 comes through the real request path, which raises for it: a check of the
    response's status after the request could never see one.
    """
    client, _session = _routed_client({})

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshError, match="no recipe with id"):
        loop.run_until_complete(client.async_get_recipe_detail("nope"))


def test_profile_completion_parses_tiers_and_incomplete_fields() -> None:
    """Completion flattens the p0/p1/p2 tiers and names what is still unanswered."""
    from custom_components.hellofresh.models import HelloFreshProfileCompletion

    completion = HelloFreshProfileCompletion.from_api(
        {
            "overall": {"rate": 0.8, "completed": 8, "total": 10},
            "p0": {
                "fields": [
                    {"field": "taste.dietaryPreferences", "completed": True},
                    {"field": "taste.exclusions", "completed": False},
                ]
            },
            "p2": {"fields": [{"field": "goals.goals", "completed": False}]},
        }
    )

    assert completion.completed == 8
    assert completion.total == 10
    assert completion.percent == 80
    assert completion.as_dict()["incomplete_fields"] == ["goals.goals", "taste.exclusions"]


def test_profile_completion_handles_zero_total_without_dividing_by_zero() -> None:
    """A profile reporting no fields must yield 0%, not raise."""
    from custom_components.hellofresh.models import HelloFreshProfileCompletion

    completion = HelloFreshProfileCompletion.from_api({"overall": {"completed": 0, "total": 0}})

    assert completion.rate == 0.0
    assert completion.percent == 0


def test_profile_completion_failure_is_non_fatal() -> None:
    """Completion decorates the profile card, so a failure must return None, not raise."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def failing_get(*_args, **_kwargs):
        raise HelloFreshError("profile-service down")

    client._async_api_get = failing_get  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    assert loop.run_until_complete(client.async_get_food_profile_completion()) is None


def test_cfs_favorites_reports_unavailable_rather_than_empty_on_failure() -> None:
    """The secondary store's "empty" and "unreachable" answers must stay distinguishable."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def failing_get(*_args, **_kwargs):
        raise HelloFreshError("cfs down")

    client._async_api_get = failing_get  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_cfs_favorites())

    assert result == {"total": 0, "count": 0, "items": [], "recipe_ids": [], "available": False}


def test_cfs_favorites_passes_through_rows_and_mirrors_the_ids_param() -> None:
    """Rows are ``{object_id: <recipe id>}`` (HelloFresh's Android app); ids are joined with "|"."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    captured: dict[str, object] = {}

    async def fake_api_get(path, params=None, extra_headers=None):
        captured["path"] = path
        captured["params"] = params
        return _StubResponse(200)

    async def fake_response_json(_response):
        return {"skip": 0, "take": 50, "total": 1, "count": 1, "data": [{"object_id": "abc"}]}

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    result = loop.run_until_complete(client.async_get_cfs_favorites(["abc-en-US", "def"]))

    assert captured["path"] == "/gw/cfs/v2/favorites/recipe"
    # The website always sends `ids`; locale suffixes are stripped to bare recipe ids.
    assert captured["params"]["ids"] == "abc|def"
    assert result["available"] is True
    assert result["items"] == [{"object_id": "abc"}]
    assert result["recipe_ids"] == ["abc"]


def test_past_delivery_meal_fields_survive_an_empty_recipe_dict() -> None:
    """Past-deliveries puts recipe fields on the MEAL and still emits `recipe: {}` beside them.

    Preferring any dict-valued `recipe` picked that empty dict and silently blanked the name,
    image and video for every delivered meal — so the nested node must only win when non-empty.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe = client._recipe_from_raw_meal(
        {
            "id": "6a0df034bff716338a6d6f90",
            "name": "Seared Steelhead Trout over Garden Salad",
            "headline": "with Lemon Vinaigrette",
            "image": "https://img.hellofresh.com/q_auto/recipes/image/trout.jpg",
            "videoLink": "https://media.hellofresh.com/dam/asset/791e35ee/clip.mp4",
            "recipe": {},
        }
    )

    assert recipe.name == "Seared Steelhead Trout over Garden Salad"
    assert recipe.image_url == "https://img.hellofresh.com/q_auto/recipes/image/trout.jpg"
    assert recipe.video_url == "https://media.hellofresh.com/dam/asset/791e35ee/clip.mp4"


def test_nested_recipe_node_still_wins_when_populated() -> None:
    """The normal nested shape must keep taking precedence over the meal wrapper."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe = client._recipe_from_raw_meal(
        {
            "name": "Wrapper name that must lose",
            "recipe": {"id": "r-2", "name": "Nested name", "image": "https://img/nested.jpg"},
        }
    )

    assert recipe.name == "Nested name"
    assert recipe.image_url == "https://img/nested.jpg"


def test_recipe_id_extraction_also_handles_the_empty_recipe_dict() -> None:
    """The id-only fast path shares the same node resolution, so it must agree."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe_id = client._extract_recipe_id_from_raw_meal(
        {"id": "6a0df034bff716338a6d6f90", "name": "Trout", "recipe": {}}
    )

    assert recipe_id == "6a0df034bff716338a6d6f90"


# ---------------------------------------------------------------------------
# Sold-out meals, per-meal pricing, delivery history / ratings, categories
# ---------------------------------------------------------------------------


def test_meal_price_is_parsed_from_units_and_nanos() -> None:
    """HelloFresh sends money as protobuf {units, nanos}; 17 + 0.98 must become $17.98.

    Distinct from `charge`, which the model already exposes as surcharge_* — that is only the
    premium uplift, while itemPrice is what the serving actually costs.
    """
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe = client._recipe_from_raw_meal(
        {
            "index": 1,
            "itemPrice": {
                "group": "premium",
                "pricePerUnit": {"currencyCode": "USD", "units": 17, "nanos": 980000000},
            },
            "charge": {"label": "+6.99/serving", "unitAmount": 699, "reason": "premium"},
            "relatedCategory": "appetizers",
            "recipe": {"id": "r1", "name": "Cajun Garlic Shrimp"},
        }
    )

    assert recipe.price_cents == 1798
    assert recipe.price == 17.98
    assert recipe.currency == "USD"
    assert recipe.price_group == "premium"
    assert recipe.related_category == "appetizers"
    # The pre-existing surcharge parse is untouched by the new price fields.
    assert recipe.surcharge_cents == 699


def test_meal_without_item_price_has_no_price_fields() -> None:
    """menus-service omits itemPrice entirely, so absence must stay None, not 0."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe = client._recipe_from_raw_meal({"recipe": {"id": "r1", "name": "No price"}})

    assert recipe.price_cents is None
    assert recipe.price is None
    assert recipe.price_group is None


def test_sold_out_and_hidden_flags_are_read_from_the_course_wrapper() -> None:
    """isSoldOut/isHidden sit on the course, not the recipe node (menus-service only)."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    sold_out = client._recipe_from_raw_meal(
        {
            "index": 39,
            "isSoldOut": True,
            "isHidden": True,
            "recipe": {"id": "r1", "name": "Black Garlic Chicken & Roasted Beets"},
        }
    )
    available = client._recipe_from_raw_meal(
        {"index": 40, "recipe": {"id": "r2", "name": "Jalapeño-Lime Cheddar Chicken"}}
    )

    assert sold_out.is_sold_out is True
    assert sold_out.is_hidden is True
    # Absent flags must read as available, not unknown.
    assert available.is_sold_out is False
    assert available.is_hidden is False


def test_selecting_a_sold_out_meal_warns_but_still_submits(caplog) -> None:
    """A sold-out pick must WARN and proceed, not block.

    The flag comes from the anonymous regional catalog, which is not confirmed to track
    per-customer availability. Blocking on it would make a selection HelloFresh might well
    accept impossible to build, so HelloFresh stays the authority on its own inventory.
    """
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="ok-1", name="Available", course_index=1),
            HelloFreshRecipe(
                recipe_id="gone-1", name="Black Garlic Chicken", course_index=2, is_sold_out=True
            ),
        ],
    )
    client._get_known_week_or_raise = lambda _week_id, _subscription_id=None: week  # type: ignore[method-assign]

    async def boom(*_args, **_kwargs):
        raise AssertionError("reached the write path, which is what we want to prove")

    client._async_get_subscription_for_week = boom  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with (
        caplog.at_level(logging.WARNING),
        pytest.raises(AssertionError, match="reached the write path"),
    ):
        loop.run_until_complete(client.async_select_meals("2026-W39", ["ok-1", "gone-1"]))
    assert "Black Garlic Chicken" in caplog.text
    assert "sold out" in caplog.text


def test_selecting_available_meals_is_not_blocked_by_the_sold_out_check() -> None:
    """The guard must only fire for meals positively known to be sold out."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]
    week = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        recipes=[
            HelloFreshRecipe(recipe_id="ok-1", name="Available", course_index=1),
            HelloFreshRecipe(recipe_id="ok-2", name="Also available", course_index=2),
            HelloFreshRecipe(recipe_id="gone-1", name="Sold out", course_index=3, is_sold_out=True),
        ],
    )
    client._get_known_week_or_raise = lambda _week_id, _subscription_id=None: week  # type: ignore[method-assign]

    async def boom(*_args, **_kwargs):
        raise AssertionError("reached the write path, which is what we want to prove")

    client._async_get_subscription_for_week = boom  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    # Selecting only available meals must get PAST the sold-out guard (and then hit our
    # sentinel), rather than being rejected for the sold-out sibling it didn't ask for.
    with pytest.raises(AssertionError, match="reached the write path"):
        loop.run_until_complete(client.async_select_meals("2026-W39", ["ok-1", "ok-2"]))


def _availability_client(payload, recorder=None):
    """Build a client whose menus-service call returns `payload`, recording its params."""
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def fake_get(path, params=None, **_kwargs):
        if recorder is not None:
            recorder.append((path, params))
        return _StubResponse(200)

    async def fake_json(_response):
        return payload

    client._async_api_get = fake_get  # type: ignore[method-assign]
    client._async_response_json = fake_json  # type: ignore[method-assign]
    return client


def _editable_week(week_id="2026-W39", recipes=None):
    return HelloFreshWeek(
        week_id=week_id,
        display_name=week_id,
        subscription_id="sub-1",
        allowed_actions={"mealSwap": True},
        recipes=recipes if recipes is not None else [],
    )


def _menus_service_payload(week_id, courses):
    return {"items": [{"id": week_id, "week": week_id, "courses": courses}]}


def test_past_weeks_never_keep_a_sold_out_flag() -> None:
    """A delivered week must never show "Sold out".

    Sold-out is meaningless once the box has shipped, but a past week's own menu payload can
    still carry a stale `isSoldOut`, and `is_editable` does not look at the delivery date — so
    a past week with no deadline and a lingering `mealSwap` flag still read as editable and
    kept the ribbon.
    """
    stale = HelloFreshRecipe(
        recipe_id="r-1", name="Delivered meal", course_index=1, is_sold_out=True, is_hidden=True
    )
    past = HelloFreshWeek(
        week_id="2026-W32",
        display_name="W32",
        subscription_id="sub-1",
        delivery_date=local_today() - timedelta(days=14),
        # Deliberately "editable"-looking: swaps allowed, no deadline recorded.
        allowed_actions={"mealSwap": True},
        recipes=[stale],
    )
    calls: list = []
    client = _availability_client({"items": []}, recorder=calls)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[past]
        )
    )

    assert stale.is_sold_out is False
    assert stale.is_hidden is False
    # ...and no request was spent on a week whose availability cannot matter.
    assert calls == []


def test_locked_undelivered_week_never_keeps_a_sold_out_flag() -> None:
    """A locked week (deadline passed, box not yet delivered) must not show "Sold out".

    When the per-week menu was served by the menus-service fallback, the week's own recipes
    already carry the catalog's native `isSoldOut`. The previous guard only cleared delivered
    weeks, so the current week — locked but still days from delivery — kept the ribbon even
    though nothing about its selection can change any more.
    """
    stale = HelloFreshRecipe(
        recipe_id="r-1", name="Locked meal", course_index=1, is_sold_out=True, is_hidden=True
    )
    locked = HelloFreshWeek(
        week_id="2026-W38",
        display_name="W38",
        subscription_id="sub-1",
        delivery_date=local_today() + timedelta(days=3),
        allowed_actions={"mealSwap": True},
        selection_deadline=datetime.now(UTC) - timedelta(days=1),
        recipes=[stale],
    )
    assert locked.is_editable is False
    calls: list = []
    client = _availability_client({"items": []}, recorder=calls)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[locked]
        )
    )

    assert stale.is_sold_out is False
    assert stale.is_hidden is False
    assert calls == []


def test_future_week_still_receives_sold_out_flags() -> None:
    """The past-week guard must not disable the feature for upcoming weeks."""
    recipe = HelloFreshRecipe(recipe_id="r-2", name="Gone", course_index=1)
    upcoming = HelloFreshWeek(
        week_id="2026-W39",
        display_name="W39",
        subscription_id="sub-1",
        delivery_date=local_today() + timedelta(days=7),
        allowed_actions={"mealSwap": True},
        recipes=[recipe],
    )
    payload = _menus_service_payload(
        "2026-W39",
        [{"id": "c1", "isSoldOut": True, "recipe": {"id": "r-2", "name": "Gone"}}],
    )
    client = _availability_client(payload)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[upcoming]
        )
    )

    assert recipe.is_sold_out is True


def test_menu_availability_overlays_sold_out_onto_the_editable_week() -> None:
    """The flags must reach recipes built by the primary endpoint, which never carries them."""
    recipes = [
        HelloFreshRecipe(recipe_id="r-1", name="Fine", course_index=1),
        HelloFreshRecipe(recipe_id="r-2", name="Gone", course_index=2),
    ]
    week = _editable_week(recipes=recipes)
    payload = _menus_service_payload(
        "2026-W39",
        [
            {"id": "c1", "isSoldOut": False, "recipe": {"id": "r-1", "name": "Fine"}},
            {
                "id": "c2",
                "isSoldOut": True,
                "isHidden": True,
                "recipe": {"id": "r-2", "name": "Gone"},
            },
        ],
    )
    client = _availability_client(payload)
    subscription = HelloFreshSubscription(subscription_id="sub-1")

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(subscriptions=[subscription], weeks=[week])
    )

    assert recipes[0].is_sold_out is False
    assert recipes[1].is_sold_out is True
    assert recipes[1].is_hidden is True


def test_menu_availability_never_clears_the_customers_own_sold_out_flag() -> None:
    """A meal the customer's own menu marks sold out stays sold out.

    HelloFresh's Android app reads ``meals[].isSoldOut`` from the customer menu; the regional
    catalog saying the meal is available must not overwrite it.
    """
    recipe = HelloFreshRecipe(recipe_id="r-1", name="Gone for you", course_index=1)
    recipe.is_sold_out = True
    week = _editable_week(recipes=[recipe])
    payload = _menus_service_payload(
        "2026-W39",
        [{"id": "c1", "isSoldOut": False, "recipe": {"id": "r-1", "name": "Gone for you"}}],
    )
    client = _availability_client(payload)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[week]
        )
    )

    assert recipe.is_sold_out is True


def test_a_meal_already_in_the_box_is_never_sold_out() -> None:
    """A meal the customer has chosen stays theirs once it sells out.

    HelloFresh holds it for them, and its website shows it as usual. Sold out means a meal
    can't be added, so a chosen meal must not carry the flag, whether it came from the
    regional catalog or from the customer's own menu (``meals[].isSoldOut``).
    """
    chosen = HelloFreshRecipe(recipe_id="r-1", name="In the box", course_index=1, is_selected=True)
    flagged = HelloFreshRecipe(
        recipe_id="r-2",
        name="Flagged, in the box",
        course_index=2,
        is_selected=True,
        is_sold_out=True,
    )
    other = HelloFreshRecipe(recipe_id="r-3", name="Not chosen", course_index=3)
    week = _editable_week(recipes=[chosen, flagged, other])
    payload = _menus_service_payload(
        "2026-W39",
        [
            {
                "id": "c1",
                "isSoldOut": True,
                "isHidden": True,
                "recipe": {"id": "r-1", "name": "In the box"},
            },
            {"id": "c3", "isSoldOut": True, "recipe": {"id": "r-3", "name": "Not chosen"}},
        ],
    )
    client = _availability_client(payload)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[week]
        )
    )

    assert (chosen.is_sold_out, chosen.is_hidden) == (False, False)  # flagged by the catalog
    assert flagged.is_sold_out is False  # flagged by the customer's menu, absent from the catalog
    assert other.is_sold_out is True


def test_menu_availability_preserves_the_primary_endpoints_fields() -> None:
    """The overlay must touch ONLY availability — never swap the recipe list wholesale.

    This is the bug the field-level merge exists to avoid: the fallback path replaces
    recipes outright, which would drop the price/history the catalog does not carry.
    """
    recipe = HelloFreshRecipe(
        recipe_id="r-1",
        name="Cajun Garlic Shrimp",
        course_index=1,
        price_cents=1798,
        is_selected=True,
        delivered_count=2,
    )
    other = HelloFreshRecipe(recipe_id="r-2", name="Pork Tacos", course_index=2, price_cents=1199)
    week = _editable_week(recipes=[recipe, other])
    payload = _menus_service_payload(
        "2026-W39",
        [
            {"id": "c1", "isSoldOut": True, "recipe": {"id": "r-1", "name": "Different Name"}},
            {"id": "c2", "isSoldOut": True, "recipe": {"id": "r-2", "name": "Another Name"}},
        ],
    )
    client = _availability_client(payload)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[week]
        )
    )

    assert week.recipes == [recipe, other]
    assert other.is_sold_out is True
    assert (other.name, other.price_cents) == ("Pork Tacos", 1199)
    # The chosen meal keeps everything the primary endpoint gave it, and, being in the box,
    # no sold-out flag.
    assert recipe.is_sold_out is False
    assert recipe.name == "Cajun Garlic Shrimp"
    assert recipe.price_cents == 1798
    assert recipe.delivered_count == 2
    assert recipe.is_selected is True


def test_menu_availability_skips_weeks_that_cannot_be_changed() -> None:
    """Locked/past weeks must not trigger the request — the flag can't change an outcome."""
    locked = HelloFreshWeek(
        week_id="2026-W30",
        display_name="W30",
        subscription_id="sub-1",
        allowed_actions={"mealSwap": False},
        recipes=[HelloFreshRecipe(recipe_id="r-1", name="Delivered", course_index=1)],
    )
    calls: list = []
    client = _availability_client({"items": []}, recorder=calls)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[locked]
        )
    )

    assert calls == []
    assert locked.recipes[0].is_sold_out is False


def test_menu_availability_requests_only_the_editable_weeks() -> None:
    """The `weeks` filter keeps the response to the week we care about, not the whole catalog."""
    editable = _editable_week(
        "2026-W39", [HelloFreshRecipe(recipe_id="r-1", name="A", course_index=1)]
    )
    locked = HelloFreshWeek(
        week_id="2026-W30",
        display_name="W30",
        subscription_id="sub-1",
        allowed_actions={"mealSwap": False},
        recipes=[HelloFreshRecipe(recipe_id="r-2", name="B", course_index=1)],
    )
    calls: list = []
    client = _availability_client({"items": []}, recorder=calls)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")],
            weeks=[editable, locked],
        )
    )

    assert len(calls) == 1
    assert calls[0][1]["weeks"] == "2026-W39"


def test_menu_availability_absence_from_the_catalog_is_not_sold_out() -> None:
    """The payloads can disagree on membership; a missing row must leave the recipe alone."""
    recipe = HelloFreshRecipe(recipe_id="only-in-primary", name="Mine", course_index=1)
    week = _editable_week(recipes=[recipe])
    payload = _menus_service_payload(
        "2026-W39",
        [{"id": "c1", "isSoldOut": True, "recipe": {"id": "someone-else", "name": "Other"}}],
    )
    client = _availability_client(payload)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[week]
        )
    )

    assert recipe.is_sold_out is False


def test_menu_availability_failure_leaves_the_menu_intact() -> None:
    """Best-effort: a failed catalog call must not degrade the week."""
    recipe = HelloFreshRecipe(recipe_id="r-1", name="Fine", course_index=1)
    week = _editable_week(recipes=[recipe])
    client = HelloFreshClient(session=object(), access_token="t")  # type: ignore[arg-type]

    async def fake_get(*_args, **_kwargs):
        raise HelloFreshError("menus-service unavailable")

    client._async_api_get = fake_get  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[week]
        )
    )

    assert week.recipes == [recipe]
    assert recipe.is_sold_out is False


def test_menu_availability_never_aborts_the_poll() -> None:
    """A transport-level failure must cost the flags and nothing else.

    This overlay is cosmetic enrichment on an already-complete menu, so an unexpected
    exception here must not propagate and take down the whole refresh.
    """
    recipe = HelloFreshRecipe(recipe_id="r-1", name="Fine", course_index=1)
    week = _editable_week(recipes=[recipe])
    client = HelloFreshClient(session=None, access_token="t")  # type: ignore[arg-type]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    # No session to talk to: the real transport raises AttributeError, standing in for any
    # unexpected failure mode. It must be swallowed.
    loop.run_until_complete(
        client._async_apply_menu_availability(
            subscriptions=[HelloFreshSubscription(subscription_id="sub-1")], weeks=[week]
        )
    )

    assert recipe.is_sold_out is False


def test_delivery_history_feedback_is_parsed() -> None:
    """`feedback` carries HelloFresh's own "you've had this before" counter."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe = client._recipe_from_raw_meal(
        {
            "recipe": {
                "id": "r1",
                "name": "Sweet Heat Shrimp Tempura Bowls",
                "feedback": {"productDeliveryCount": 2, "lastDeliveryWeek": "2026-W22"},
            }
        }
    )

    assert recipe.delivered_count == 2
    assert recipe.last_delivered_week == "2026-W22"
    assert recipe.rating is None


def test_rating_feedback_is_parsed_from_the_other_feedback_shape() -> None:
    """`feedback` carries EITHER delivery history OR a star rating — never both."""
    client = HelloFreshClient(session=None)  # type: ignore[arg-type]

    recipe = client._recipe_from_raw_meal(
        {
            "recipe": {
                "id": "r1",
                "name": "Spaghetti with Beef Bolognese",
                "feedback": {"rating": 5, "ratingScale": 5},
            }
        }
    )

    assert recipe.rating == 5
    assert recipe.rating_scale == 5
    assert recipe.delivered_count is None
    assert recipe.last_delivered_week is None


def test_history_auth_failure_propagates_for_reauth() -> None:
    """An expired token during history loading must reach the coordinator, not be swallowed.

    A plain HelloFreshError on past-deliveries means "ask the fallback". Auth is different:
    every request will fail the same way, so treating a dead token as a failed read silently
    produced EMPTY history with no reauth prompt.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]
    attempts: list[str] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        attempts.append(path)
        raise HelloFreshAuthError("token expired")

    client._async_api_get = fake_api_get  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    with pytest.raises(HelloFreshAuthError):
        loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))
    assert attempts == ["/gw/my-deliveries/past-deliveries"]


def test_history_non_auth_failure_still_tries_the_fallback() -> None:
    """Guards the over-correction: a plain transport error must NOT abort the whole history."""
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1", meals_required=3)]

    attempts: list[str] = []

    async def fake_api_get(path: str, params=None, extra_headers=None):
        attempts.append(path)
        raise HelloFreshError("endpoint unavailable")

    client._async_api_get = fake_api_get  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    weeks = loop.run_until_complete(client._async_get_past_delivery_weeks(subscriptions))

    assert weeks == []
    assert attempts == [
        "/gw/my-deliveries/past-deliveries",
        "/gw/customer-complaints/users/me/deliveries",
    ]


def _catalog_payload_with_children(children: list[dict]) -> dict:
    """A catalog page carrying both a recipe list and a `children` collection list."""
    return {
        "pageProps": {
            "ssrPayload": {
                "collection": {
                    "children": {"docs": children},
                    # `collection.recipes` is a flat list, not a {docs: [...]} wrapper.
                    "recipes": [
                        {
                            "id": "r1",
                            "name": "Top Rated Thing",
                            "slug": "top-rated-thing",
                            "imagePath": "/image/top.jpg",
                        }
                    ],
                }
            }
        }
    }


# The top-level page's `children` ARE the browsable categories that
# async_get_recipe_collections returns — not sub-categories of anything.
_TOP_LEVEL_CATEGORIES = [
    {"id": "c1", "name": "Chinese Recipes", "slug": "chinese-recipes"},
    {"id": "c2", "name": "Chicken Recipes", "slug": "chicken-recipes"},
]


def _catalog_page(client, collection):
    """Run async_get_catalog_page with favorites disabled (no extra request)."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    return loop.run_until_complete(
        client.async_get_catalog_page(collection, include_favorites=False)
    )


def test_top_level_listing_reports_no_subcollections() -> None:
    """The reported bug: selecting "Top rated" showed a Refine row duplicating the filters.

    The root page's `collection.children.docs` are the TOP-LEVEL categories themselves, so
    surfacing them as "subcollections" made the card render a second chip row identical to its
    main one — "Chinese Recipes" appeared in both, under a "Refine" label.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]

    async def fake_catalog_json(page, params=None):
        return _catalog_payload_with_children(_TOP_LEVEL_CATEGORIES)

    client._async_get_catalog_json = fake_catalog_json  # type: ignore[method-assign]

    result = _catalog_page(client, None)

    assert result["subcollections"] == [], (
        "the root listing has nothing to refine by; its children are the main filter list"
    )
    assert result["recipes"], "the recipe list itself must still be returned"


def test_a_real_category_still_reports_its_subcollections() -> None:
    """Guards the over-correction: Noodle -> Ramen/Udon must keep working.

    These children are absent from the top-level category list, so this row is the ONLY route
    to them — suppressing them everywhere would make sub-categories unreachable again.
    """
    client = HelloFreshClient(session=object())  # type: ignore[arg-type]
    children = [
        {"id": "s1", "name": "Ramen Noodles", "slug": "ramen-noodles"},
        {"id": "s2", "name": "Udon Noodles", "slug": "udon-noodles"},
    ]

    async def fake_catalog_json(page, params=None):
        return _catalog_payload_with_children(children)

    client._async_get_catalog_json = fake_catalog_json  # type: ignore[method-assign]

    result = _catalog_page(client, "noodle-recipes")

    assert [c.name for c in result["subcollections"]] == ["Ramen Noodles", "Udon Noodles"]


def test_customer_uuid_is_read_from_the_customer_object_first() -> None:
    """Payments are keyed by ``customer.uuid``; another object's ``uuid`` must not win."""
    client = _make_client()
    subscription = HelloFreshSubscription(
        subscription_id="sub-1",
        raw={"voucherInfo": {"uuid": "not-the-customer"}, "customer": {"uuid": "cust-uuid"}},
    )
    assert client._customer_uuid([subscription]) == "cust-uuid"

    fallback = HelloFreshSubscription(subscription_id="sub-2", raw={"owner": {"uuid": "deep"}})
    assert client._customer_uuid([fallback]) == "deep"
    assert client._customer_uuid([HelloFreshSubscription(subscription_id="sub-3")]) is None


def test_recipe_detail_calories_come_from_the_kcal_row_in_any_language() -> None:
    """German recipes call both energy rows "Energie"; calories are the ``kcal`` one.

    The English label "Calories" was the only match before, so non-English recipe detail had
    no calories, and the kJ and kcal rows overwrote each other.
    """
    from custom_components.hellofresh.models import HelloFreshRecipeDetail

    payload = _recipe_detail_payload()
    payload["nutrition"] = [
        {"type": "57b42a48b7e8697d4b30530d", "name": "Energie", "amount": 2870, "unit": "kJ"},
        {"type": "57b42a48b7e8697d4b305304", "name": "Energie", "amount": 686, "unit": "kcal"},
        {"type": "57b42a48b7e8697d4b305309", "name": "Eiweiß", "amount": 38, "unit": "g"},
    ]

    detail = HelloFreshRecipeDetail.from_api(payload)

    assert detail.calories_kcal == 686
    assert detail.nutrition == {"Energie": "2870kJ", "Energie (kcal)": "686kcal", "Eiweiß": "38g"}


def test_attributes_fallback_asks_for_this_customer() -> None:
    """When ``/info`` has no box count, the attributes service is asked with ``customer_id``.

    HelloFresh's Android app always sends it; the call went out without one.
    """
    client = _make_client()
    client._cached_subscriptions = [HelloFreshSubscription(subscription_id="s", account_id="42")]
    calls: list[tuple[str, dict | None]] = []

    async def fake_api_get(path, params=None, extra_headers=None):
        calls.append((path, params))
        return _StubResponse(200)

    async def fake_response_json(_response):
        if calls[-1][0].endswith("/info"):
            return {"id": 20000001}
        return {"boxes_received": 31}

    client._async_api_get = fake_api_get  # type: ignore[method-assign]
    client._async_response_json = fake_response_json  # type: ignore[method-assign]

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    assert loop.run_until_complete(client._async_get_boxes_received()) == 31
    assert calls[1] == (
        "/gw/customer-attributes-service/attributes",
        {"customer_id": "20000001", "country": "US", "locale": "en-US"},
    )


@pytest.mark.parametrize(
    ("payload", "email"),
    [
        ({"id": 1, "email": " someone@example.com "}, "someone@example.com"),
        ({"id": 1, "email": ""}, None),
        ({"id": 1}, None),
        ({"id": 1, "email": None}, None),
    ],
)
def test_account_email_is_read_from_the_customer_info(payload, email) -> None:
    """Setup reads the signed-in account's email as the web app asks for it."""
    calls: list[dict] = []
    client = HelloFreshClient(session=object(), country="ca", access_token="t")  # type: ignore[arg-type]

    async def fake_get_json(path, params=None, **kwargs):
        calls.append({"path": path, "params": params, **kwargs})
        return payload

    client._async_get_json = fake_get_json  # type: ignore[method-assign]
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

    assert loop.run_until_complete(client.async_account_email()) == email
    assert calls == [
        {
            "path": "/gw/api/customers/me/info",
            "params": {"country": "CA", "locale": "en-CA"},
            "trace_category": "profile_attempts",
            "extra_headers": {"x-requested-by": "client-platform"},
        }
    ]
