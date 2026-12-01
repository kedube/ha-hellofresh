"""A payment's date is the day where the household is, not HelloFresh's own.

``createdAt`` carries HelloFresh's market offset (``2026-11-04T00:13:06-0800``: just after
midnight Pacific). Its date was read in that offset, so a household elsewhere could see a charge
on the day after (or before) the one it happened on locally; ``today``, which it is compared with,
was already the household's. A timestamp without an offset keeps its own date.
"""

from __future__ import annotations

from datetime import timedelta
from zoneinfo import ZoneInfo

from homeassistant.util import dt as dt_util
import pytest

from custom_components.hellofresh.models import HelloFreshSubscription
from custom_components.hellofresh.parsers import local_today
from test_api import _billing_item, _make_client


@pytest.fixture
def honolulu_time():
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(ZoneInfo("Pacific/Honolulu"))
    yield
    dt_util.set_default_time_zone(previous)


def test_a_charge_just_after_midnight_pacific_is_the_evening_before_in_honolulu(
    honolulu_time,
) -> None:
    client = _make_client()
    charged = local_today() - timedelta(days=3)
    items = [
        _billing_item(
            "sub-1",
            (local_today() + timedelta(days=4)).isoformat(),
            97.50,
            created_at=f"{charged.isoformat()}T00:13:06-0800",
        )
    ]
    latest, future, _, _, _ = client._accumulate_order_prices(items)
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1")]

    client._apply_recent_payment_dates(subscriptions, latest, future)

    # 00:13 Pacific (UTC-8) is 22:13 the day before in Honolulu (UTC-10).
    assert subscriptions[0].recent_payment_date == charged - timedelta(days=1)


async def test_a_credit_payment_is_dated_where_the_household_is(honolulu_time) -> None:
    client = _make_client()
    charged = local_today() - timedelta(days=3)

    async def transactions(path, params=None, **_kwargs):
        return [{"transactionType": "DEBIT", "createdAt": f"{charged.isoformat()}T00:13:06-0800"}]

    client._async_get_json = transactions  # type: ignore[method-assign]
    client._customer_uuid = lambda _subscriptions: "customer-uuid"  # type: ignore[method-assign]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1")]

    await client._async_enrich_recent_payment_from_balance_transactions(subscriptions)

    assert subscriptions[0].recent_payment_date == charged - timedelta(days=1)


@pytest.fixture
def new_york_time():
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(ZoneInfo("America/New_York"))
    yield
    dt_util.set_default_time_zone(previous)


async def test_a_credit_payment_stamped_without_an_offset_keeps_its_date(new_york_time) -> None:
    """How the credit history stamps a charge hasn't been seen. One without an offset doesn't
    say where it was written: read as UTC, 02:30 was 21:30 the evening before in New York."""
    client = _make_client()
    charged = local_today() - timedelta(days=3)

    async def transactions(path, params=None, **_kwargs):
        return [{"transactionType": "DEBIT", "createdAt": f"{charged.isoformat()}T02:30:00"}]

    client._async_get_json = transactions  # type: ignore[method-assign]
    client._customer_uuid = lambda _subscriptions: "customer-uuid"  # type: ignore[method-assign]
    subscriptions = [HelloFreshSubscription(subscription_id="sub-1")]

    await client._async_enrich_recent_payment_from_balance_transactions(subscriptions)

    assert subscriptions[0].recent_payment_date == charged
