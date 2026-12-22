"""Weekly discounts: wallet promises (``benefit-distribution``) and realized coupon lines."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from types import SimpleNamespace

from homeassistant.components.diagnostics import async_redact_data

from custom_components.hellofresh.api import (
    HelloFreshAccountData,
    HelloFreshClient,
    HelloFreshError,
    HelloFreshOrder,
    HelloFreshSubscription,
    HelloFreshWeek,
)
from custom_components.hellofresh.diagnostics import TO_REDACT
from custom_components.hellofresh.parsers import local_today
from custom_components.hellofresh.sensor_helpers import (
    sensor_extra_state_attributes,
    sensor_native_value,
)

TODAY = local_today()
NEXT_WEEK = TODAY + timedelta(days=5)
WEEK_AFTER = TODAY + timedelta(days=12)
PROMISE_ID = "5bd74469-69cd-55d6-8217-e24e25df8839"

# Verbatim shape from capture 51 (ids changed): one $10-off-premium-meals voucher, available on
# the next box only.
WALLET_RESPONSE = {
    "deliveries": [
        {
            "hfWeek": "2026-W38",
            "units": [
                {"promiseId": PROMISE_ID, "status": "available", "box": None, "alternatives": []}
            ],
        },
        {"hfWeek": "2026-W39", "units": []},
    ],
    "promises": [
        {
            "id": PROMISE_ID,
            "voucherCode": "RX-9BNR6",
            "source": "unspecified",
            "expirationDateTime": "2026-09-09T23:59:59-0700",
            "units": [
                {
                    "box": None,
                    "benefits": [
                        {
                            "id": "398285ec-ba2a-4473-bdcb-eec97a2eb693",
                            "applicableTo": "premiumSurcharge",
                            "budget": {"type": "fixed", "value": 1000},
                        }
                    ],
                    "used": None,
                }
            ],
            "unlimited": True,
            "type": "premiumSurcharge",
            "campaign": {"type": "default"},
            "storeSlug": None,
            "attachmentDateTime": "2026-08-09T13:34:00Z",
        }
    ],
}


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _client() -> HelloFreshClient:
    return HelloFreshClient(session=object(), access_token="token")  # type: ignore[arg-type]


def _weeks() -> list[HelloFreshWeek]:
    def week(week_id: str, delivery: date, skipped: bool = False) -> HelloFreshWeek:
        return HelloFreshWeek(
            week_id=week_id,
            display_name=week_id,
            subscription_id="1000001",
            delivery_date=delivery,
            is_skipped=skipped,
            raw={
                "id": week_id,
                "state": "RUNNING",
                "status": "RUNNING",
                "cutoffDate": "2026-09-09T23:59:59-0700",
                "product": {"handle": "US-CBU-3-2-0"},
            },
        )

    return [
        week("2026-W37", TODAY - timedelta(days=2)),  # delivered: not sent
        week("2026-W38", NEXT_WEEK),
        week("2026-W39", WEEK_AFTER),
    ]


def test_wallet_benefits_land_on_weeks_and_the_next_box() -> None:
    client = _client()
    calls: list[tuple] = []

    async def fake_request(method, path, params=None, json_payload=None, extra_headers=None, **_):
        calls.append((method, path, params, json_payload, extra_headers))
        return SimpleNamespace(status=200)

    async def fake_json(_response):
        return WALLET_RESPONSE

    client._async_api_request = fake_request  # type: ignore[method-assign]
    client._async_response_json = fake_json  # type: ignore[method-assign]
    data = HelloFreshAccountData(next_delivery_total_currency="USD")
    weeks = _weeks()
    subscription = HelloFreshSubscription(
        subscription_id="1000001", locale="en-US", raw={"customerPlanId": "plan-uuid"}
    )
    _run(client._async_enrich_wallet_benefits(data, [subscription], weeks))

    # The request mirrors the site (capture 62): upcoming weeks only, with state, cutoff and box
    # handle, and the plan, country and locale at the top.
    assert len(calls) == 1
    method, path, params, body, headers = calls[0]
    assert (method, path) == ("POST", "/gw/customer-wallet/v2/benefit-distribution")
    assert params == {"externalPartnerBenefits": "true", "subscription": "1000001"}
    assert headers == {"x-requested-by": "deliveries"}
    assert {key: value for key, value in body.items() if key != "deliveries"} == {
        "planId": "plan-uuid",
        "legacyVoucherCode": None,
        "legacyVoucherShippedDiscountedBoxes": None,
        "systemCountry": "US",
        "locale": "en-US",
    }
    assert [d["delivery"]["hfWeek"] for d in body["deliveries"]] == ["2026-W38", "2026-W39"]
    assert body["deliveries"][0] == {
        "delivery": {
            "hfWeek": "2026-W38",
            "state": "RUNNING",
            "cutoffDateTime": "2026-09-09T23:59:59-0700",
        },
        "selections": {"mealboxHandle": "US-CBU-3-2-0"},
        "subscriptionId": 1000001,
    }

    # The promise is attached to the week it is available for, and nowhere else.
    by_id = {week.week_id: week for week in weeks}
    assert by_id["2026-W39"].benefits == []
    assert by_id["2026-W37"].benefits == []
    (benefit,) = by_id["2026-W38"].benefits
    assert benefit["label"] == "$10 off premium meals"
    assert benefit["status"] == "available"
    assert benefit["amount"] == 10.0
    assert benefit["amount_type"] == "fixed"
    assert benefit["applies_to"] == "premiumSurcharge"
    assert benefit["voucher_code"] == "RX-9BNR6"
    assert benefit["one_time"] is False
    assert benefit["expires_at"].startswith("2026-09-09T23:59:59")
    assert "weeks" not in benefit
    # The week summary (what get_weeks and the cards read) carries it.
    assert by_id["2026-W38"].as_summary_dict()["benefits"] == [benefit]
    # A shared diagnostics export carries neither the code nor the promise's per-account id.
    exported = repr(async_redact_data(by_id["2026-W38"].as_dict(), TO_REDACT))
    assert "RX-9BNR6" not in exported and PROMISE_ID not in exported
    assert "$10 off premium meals" in exported

    # Account-level: every promise with its available weeks, and the next box's discount.
    assert [p["weeks"] for p in data.wallet_benefits] == [["2026-W38"]]
    assert data.next_box_discount == {**benefit, "week_id": "2026-W38"}

    # The debug trace counts things but never carries the code.
    (attempt,) = client._debug_trace["wallet_attempts"]
    assert attempt["promises"] == 1 and attempt["weeks_with_benefits"] == 1
    assert "RX-9BNR6" not in repr(attempt)


def test_wallet_skips_a_skipped_week_for_the_next_box_discount() -> None:
    client = _client()
    response = {
        "deliveries": [
            {"hfWeek": "2026-W38", "units": [{"promiseId": PROMISE_ID, "status": "available"}]},
            {"hfWeek": "2026-W39", "units": [{"promiseId": PROMISE_ID, "status": "available"}]},
        ],
        "promises": WALLET_RESPONSE["promises"],
    }

    async def fake_request(*_a, **_k):
        return SimpleNamespace(status=200)

    async def fake_json(_response):
        return response

    client._async_api_request = fake_request  # type: ignore[method-assign]
    client._async_response_json = fake_json  # type: ignore[method-assign]
    weeks = _weeks()
    weeks[1].is_skipped = True
    data = HelloFreshAccountData()
    _run(
        client._async_enrich_wallet_benefits(
            data, [HelloFreshSubscription(subscription_id="1000001", raw={})], weeks
        )
    )
    assert data.next_box_discount["week_id"] == "2026-W39"
    assert data.wallet_benefits[0]["weeks"] == ["2026-W38", "2026-W39"]


def _enrich(response: dict) -> tuple[HelloFreshAccountData, list[HelloFreshWeek]]:
    client = _client()

    async def fake_request(*_a, **_k):
        return SimpleNamespace(status=200)

    async def fake_json(_response):
        return response

    client._async_api_request = fake_request  # type: ignore[method-assign]
    client._async_response_json = fake_json  # type: ignore[method-assign]
    weeks = _weeks()
    data = HelloFreshAccountData(next_delivery_total_currency="USD")
    _run(
        client._async_enrich_wallet_benefits(
            data, [HelloFreshSubscription(subscription_id="1000001", raw={})], weeks
        )
    )
    return data, weeks


def _promise(promise_id: str, units: list[dict], *, unlimited: bool = False) -> dict:
    return {"id": promise_id, "type": "mealbox", "unlimited": unlimited, "units": units}


def _unit(box: int | None, budget_type: str, value: int, used: bool | None = None) -> dict:
    return {
        "box": box,
        "used": used,
        "benefits": [{"applicableTo": "mealbox", "budget": {"type": budget_type, "value": value}}],
    }


def test_an_applied_discount_is_the_next_boxs_discount() -> None:
    """``applied`` is the discount on the week (HelloFresh's app); it beats an ``available`` one."""
    response = {
        "deliveries": [
            {
                "hfWeek": "2026-W38",
                "units": [
                    {"promiseId": "p-available", "status": "available"},
                    {"promiseId": "p-applied", "status": "applied"},
                    {"promiseId": "p-inactive", "status": "inactive"},
                ],
            }
        ],
        "promises": [
            _promise("p-available", [_unit(None, "fixed", 500)]),
            _promise("p-applied", [_unit(None, "fixed", 2000)]),
            _promise("p-inactive", [_unit(None, "fixed", 900)]),
        ],
    }

    data, _weeks_ = _enrich(response)

    assert data.next_box_discount["promise_id"] == "p-applied"
    assert data.next_box_discount["label"] == "$20 off your box"
    weeks = {p["promise_id"]: p["weeks"] for p in data.wallet_benefits}
    assert weeks == {"p-available": ["2026-W38"], "p-applied": ["2026-W38"], "p-inactive": []}


def test_percent_budgets_are_hundredths_of_a_percent() -> None:
    """1500 is 15%, as HelloFresh's app formats it (``value / 100``), not 1500%."""
    response = {
        "deliveries": [
            {"hfWeek": "2026-W38", "units": [{"promiseId": "p", "status": "available"}]}
        ],
        "promises": [_promise("p", [_unit(None, "percent", 1500)])],
    }

    data, _weeks_ = _enrich(response)

    assert data.next_box_discount["amount"] == 15.0
    assert data.next_box_discount["label"] == "15% off your box"


def test_each_box_of_a_multi_box_promise_has_its_own_amount() -> None:
    """A "3 boxes" promise: each week gets its own box's budget; used boxes are skipped."""
    response = {
        "deliveries": [
            {"hfWeek": "2026-W38", "units": [{"promiseId": "p", "status": "available", "box": 2}]},
            {"hfWeek": "2026-W39", "units": [{"promiseId": "p", "status": "available", "box": 3}]},
        ],
        "promises": [
            _promise(
                "p",
                [
                    _unit(1, "percent", 5000, used=True),
                    _unit(2, "percent", 3000),
                    _unit(3, "percent", 2000),
                ],
            )
        ],
    }

    data, weeks = _enrich(response)

    by_id = {week.week_id: week for week in weeks}
    assert by_id["2026-W38"].benefits[0]["label"] == "30% off your box"
    assert by_id["2026-W39"].benefits[0]["label"] == "20% off your box"
    (promise,) = data.wallet_benefits
    assert promise["amount"] == 30.0  # the first box not yet used
    assert (promise["one_time"], promise["boxes"], promise["boxes_used"]) == (False, 3, 1)
    assert not any(key.startswith("_") for key in promise)


def test_wallet_failure_leaves_the_discount_unknown() -> None:
    client = _client()

    async def fake_request(*_a, **_k):
        raise HelloFreshError("wallet down")

    client._async_api_request = fake_request  # type: ignore[method-assign]
    data = HelloFreshAccountData()
    _run(
        client._async_enrich_wallet_benefits(
            data, [HelloFreshSubscription(subscription_id="1000001", raw={})], _weeks()
        )
    )
    assert data.next_box_discount is None
    assert data.wallet_benefits == []
    assert client._debug_trace["wallet_attempts"][0]["error"] == "wallet down"


def test_wallet_sends_every_upcoming_week_with_a_cutoff_and_a_box() -> None:
    """Weeks past the last published menu go too, as the website sends them (capture 62).

    Only a week without a cutoff or a box stays out.
    """
    client = _client()
    bodies: list[dict] = []

    async def fake_request(method, path, params=None, json_payload=None, **_):
        bodies.append(json_payload)
        return SimpleNamespace(status=200)

    async def fake_json(_response):
        return {"deliveries": [], "promises": []}

    client._async_api_request = fake_request  # type: ignore[method-assign]
    client._async_response_json = fake_json  # type: ignore[method-assign]
    weeks = _weeks()
    no_cutoff = HelloFreshWeek(
        week_id="2026-W40",
        display_name="W40",
        subscription_id="1000001",
        delivery_date=WEEK_AFTER,
        raw={"state": "RUNNING", "product": {"handle": "US-CBU-3-2-0"}},
    )
    no_box = HelloFreshWeek(
        week_id="2026-W41",
        display_name="W41",
        subscription_id="1000001",
        delivery_date=WEEK_AFTER,
        raw={"state": "RUNNING", "cutoffDate": "2026-09-30T23:59:59-0700"},
    )
    subscription = HelloFreshSubscription(
        subscription_id="1000001", raw={"weekWithLatestMenu": "2026-W38"}
    )
    _run(
        client._async_enrich_wallet_benefits(
            HelloFreshAccountData(), [subscription], [*weeks, no_cutoff, no_box]
        )
    )
    assert [d["delivery"]["hfWeek"] for d in bodies[0]["deliveries"]] == ["2026-W38", "2026-W39"]

    # Nothing left to ask about (only a delivered week): no request at all.
    bodies.clear()
    _run(client._async_enrich_wallet_benefits(HelloFreshAccountData(), [subscription], weeks[:1]))
    assert bodies == []


def test_wallet_names_the_subscriptions_coupon_as_the_website_does() -> None:
    """The coupon and the boxes it has discounted so far come from the subscription."""
    client = _client()
    bodies: list[dict] = []

    async def fake_request(_method, _path, json_payload=None, **_):
        bodies.append(json_payload)
        return SimpleNamespace(status=200)

    async def fake_json(_response):
        return WALLET_RESPONSE

    client._async_api_request = fake_request  # type: ignore[method-assign]
    client._async_response_json = fake_json  # type: ignore[method-assign]
    subscription = HelloFreshSubscription(
        subscription_id="1000001",
        locale="en-US",
        raw={
            "customerPlanId": "plan-uuid",
            "couponCode": "SAVE20",
            "voucherInfo": {"shipped_discounted_boxes": 2},
        },
    )
    _run(client._async_enrich_wallet_benefits(HelloFreshAccountData(), [subscription], _weeks()))

    assert bodies[0]["legacyVoucherCode"] == "SAVE20"
    assert bodies[0]["legacyVoucherShippedDiscountedBoxes"] == 2


def test_a_refused_wallet_request_is_recorded_for_diagnostics() -> None:
    """Diagnostics show what was sent when HelloFresh refuses it, with the account's ids hidden."""
    client = _client()

    async def fake_request(*_a, **_k):
        raise HelloFreshError("HTTP 400 (error=validation failed)", status=400)

    client._async_api_request = fake_request  # type: ignore[method-assign]
    _run(
        client._async_enrich_wallet_benefits(
            HelloFreshAccountData(),
            [
                HelloFreshSubscription(
                    subscription_id="1000001", raw={"customerPlanId": "plan-uuid"}
                )
            ],
            _weeks(),
        )
    )
    attempt = client._debug_trace["wallet_attempts"][0]
    assert [d["delivery"]["hfWeek"] for d in attempt["json_payload"]["deliveries"]] == [
        "2026-W38",
        "2026-W39",
    ]
    redacted = async_redact_data(client._debug_trace, TO_REDACT)
    body = redacted["wallet_attempts"][0]["json_payload"]
    assert body["planId"] == "**REDACTED**"
    sent = body["deliveries"]
    assert {d["subscriptionId"] for d in sent} == {"**REDACTED**"}
    assert sent[0]["selections"] == {"mealboxHandle": "US-CBU-3-2-0"}


def test_benefit_labels_read_like_the_site() -> None:
    label = HelloFreshClient._benefit_label
    assert label("premiumSurcharge", 10.0, "fixed", "USD") == "$10 off premium meals"
    assert label("premiumSurcharge", 7.5, "fixed", "EUR") == "€7.50 off premium meals"
    assert label("shipping", 15.0, "percent", "USD") == "15% off shipping"
    assert label("mealbox", 20.0, "fixed", "SEK") == "20 SEK off your box"
    assert label("addOnSurcharge", 5.0, "fixed", "GBP") == "£5 off add on surcharge"
    assert label("premiumSurcharge", None, None, "USD") == "Voucher for premium meals"
    assert label(None, 5.0, "fixed", "USD") == "$5 off"


def test_next_box_discount_sensor_value_and_attributes() -> None:
    empty = HelloFreshAccountData().finalize()
    assert sensor_native_value("next_box_discount", empty, "https://example") is None
    assert sensor_extra_state_attributes("next_box_discount", empty)["benefits"] == []

    benefit = {
        "promise_id": PROMISE_ID,
        "voucher_code": "RX-9BNR6",
        "applies_to": "premiumSurcharge",
        "amount": 10.0,
        "amount_type": "fixed",
        "currency": "USD",
        "label": "$10 off premium meals",
        "one_time": False,
        "expires_at": "2026-09-09T23:59:59-07:00",
        "status": "available",
        "week_id": "2026-W38",
    }
    data = HelloFreshAccountData(
        next_box_discount=benefit, wallet_benefits=[{**benefit, "weeks": ["2026-W38"]}]
    ).finalize()
    assert sensor_native_value("next_box_discount", data, "https://example") == 10.0
    attributes = sensor_extra_state_attributes("next_box_discount", data)
    assert attributes["label"] == "$10 off premium meals"
    assert attributes["week_id"] == "2026-W38"
    assert attributes["voucher_code"] == "RX-9BNR6"
    assert attributes["benefits"][0]["weeks"] == ["2026-W38"]
    # A shared diagnostics export never carries the code, even nested in the benefits list.
    redacted = async_redact_data({"attributes": attributes}, TO_REDACT)
    assert "RX-9BNR6" not in repr(redacted)


def test_realized_discounts_from_the_billing_ledger() -> None:
    """Order lines' couponMoneyValue become per-delivery discounts, on orders and in spending."""
    client = _client()
    items = [
        {
            "createdAt": "2026-08-12T00:00:00-0700",
            "grandTotal": 29.96,
            "couponCode": "RX-9BNR6",
            "orderLines": [
                {
                    "deliveryDate": "2026-08-17T12:00:00-0700",
                    "subscription": {"id": "1000001"},
                    "couponMoneyValue": 10,
                    "unitPrice": 39.96,
                    "paidPrice": 29.96,
                }
            ],
        },
        {
            "createdAt": "2026-08-12T00:00:00-0700",
            "grandTotal": 76.93,
            "couponCode": None,
            "orderLines": [
                {
                    "deliveryDate": "2026-08-17T12:00:00-0700",
                    "subscription": {"id": "1000001"},
                    "couponMoneyValue": 0,
                }
            ],
        },
        {
            "createdAt": "2026-08-05T00:00:00-0700",
            "grandTotal": 76.93,
            "orderLines": [
                {"deliveryDate": "2026-08-10T12:00:00-0700", "subscription": {"id": "1000001"}}
            ],
        },
    ]
    _, _, _, price_by_key, discount_by_key = client._accumulate_order_prices(items)
    assert discount_by_key == {("1000001", date(2026, 8, 17)): (10.0, "RX-9BNR6")}
    assert round(price_by_key[("1000001", date(2026, 8, 17))][0], 2) == 106.89

    dataset = HelloFreshClient._build_spending_dataset(price_by_key, discount_by_key)
    weeks = {w["delivery_date"]: w for w in dataset["weeks"]}
    assert weeks["2026-08-17"]["discount"] == 10.0
    assert weeks["2026-08-17"]["coupon_code"] == "RX-9BNR6"
    assert weeks["2026-08-10"]["discount"] == 0.0
    assert weeks["2026-08-10"]["coupon_code"] is None
    assert dataset["months"][0]["discount"] == 10.0
    assert dataset["total"]["discount"] == 10.0

    order = HelloFreshOrder(
        order_id="1",
        week_id="2026-W34",
        status="x",
        subscription_id="1000001",
        delivery_date=date(2026, 8, 17),
    )
    client._apply_prices_to_orders([order], price_by_key, discount_by_key)
    assert order.discount_amount == 10.0
    assert order.coupon_code == "RX-9BNR6"
    assert order.as_dict()["discount_amount"] == 10.0

    data = HelloFreshAccountData()
    client._compute_next_delivery_total(
        data, {"1000001": (date(2026, 8, 17), None)}, {}, price_by_key, discount_by_key
    )
    assert data.next_delivery_discount == 10.0
    assert (
        sensor_extra_state_attributes("next_box_total_price", data.finalize())["billed_discount"]
        == 10.0
    )
