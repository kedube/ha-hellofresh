# Entity reference

Every entity the HelloFresh integration creates, grouped by purpose. For installation, configuration, services, and the packaged dashboard cards, see the [README](../README.md#what-it-provides).

## Sensors

Sensors are grouped below by purpose. The **Name** column is the friendly label shown in Home Assistant; the **Entity** column is the entity ID suffix. Most expose extra detail (full order, week, subscription, and tracking objects) as entity attributes.

A few conventions used in the tables:

- **Entity ID prefix.** Because entities use `has_entity_name`, the real IDs are prefixed from your config-entry title — a "HelloFresh (US)" account produces `sensor.hellofresh_us_next_delivery_date`, etc. The tables show the suffix only; substitute your own prefix.
- **Device class.** Where noted (`Date`, `Timestamp`, monetary), Home Assistant formats and graphs the value accordingly. Sensors without a noted device class are plain strings or numbers.
- **`None` / unavailable.** Many sensors report `None` (shown as *Unknown* in the UI) when the underlying field isn't set for your account or region — e.g. no holiday shift, no tracked shipment. This is normal, not an error. A few sensors where "empty" is a definite *"there isn't one"* rather than missing data instead show the literal **`None`** so the dashboard reads clearly: **Next skipped week**, **Next delivery coupon**, and **Holiday delivery message**.
- **Several subscriptions.** Where a description says "the primary subscription", that is the
  account's main one, chosen as HelloFresh's apps choose it: a meal kit that isn't cancelled,
  never a seasonal box (a Thanksgiving or Christmas box is a subscription of its own) or a
  cancelled plan. The skip switch and the box size and delivery day selects act on it too.
- **Attributes vs. state.** The state is the single headline value; richer context (the full week, order, subscription, or tracking object) is exposed as entity **attributes**. Full per-week recipe lists are deliberately kept out of attributes (recorder size limit) and are read on demand via `hellofresh.get_weeks` — see [Recorder attribute sizes](../README.md#recorder-attribute-sizes). Personal and bulky attributes are not kept in the history — see [Privacy](#privacy).

**Deliveries & orders**

| Name | Entity | Description |
| --- | --- | --- |
| Next delivery date | `sensor.next_delivery_date` | Delivery date of the subscription's next delivery (API `nextDelivery`). `Date` device class. While HelloFresh has moved that box (delayed or early), the `revised_delivery_date` attribute is the day it now comes; the state stays the day it was scheduled for. |
| Next delivery week | `sensor.next_delivery_week` | **ISO week identifier** of the next delivery (e.g. `2026-W25`), from the API `nextDeliveryWeek` and normalized against the delivery date. A week label, deliberately distinct from `Next delivery date`. Plain string (no device class). |
| Next selectable delivery date | `sensor.next_selectable_delivery_date` | Date of the next delivery the customer can still modify (API `nextModifiableDeliveryDate`) — typically the week after the next delivery. `Date` device class. |
| Next selectable delivery week | `sensor.next_selectable_delivery_week` | **ISO week identifier** of the next modifiable delivery (API `nextModifiableDeliveryWeek`). Plain string (no device class). |
| Delivery Window | `sensor.next_delivery_slot` | Delivery time-slot label for the next order (e.g. `Mondays: 8AM - 8PM`); `None` when no preferred window is set. |
| Upcoming delivery count | `sensor.upcoming_delivery_count` | Number of non-skipped deliveries with a delivery date today or later. |
| Next delivery count | `sensor.delivery_count_this_week` | Number of deliveries scheduled within the current calendar week (Mon–Sun). |
| Next delivery blocked | `sensor.next_delivery_blocked` | `True`/`False` for whether **HelloFresh** has blocked delivery for the next configurable week (its `deliveryBlocked` flag) — e.g. your area is temporarily out of the delivery zone that week, a carrier/weather disruption, or a no-delivery holiday week. This is imposed by HelloFresh, distinct from *you* skipping a week; usually `False`. |
| Holiday delivery date | `sensor.next_holiday_delivery_date` | Rescheduled delivery date when the next week's box is shifted for a holiday; `None` when no holiday shift applies. `Date` device class. |
| Holiday delivery message | `sensor.next_holiday_message` | HelloFresh's holiday-shift notice for the next week (e.g. why the date moved); shows **`None`** when no holiday message is present. |

**Meal selection**

| Name | Entity | Description |
| --- | --- | --- |
| Weeks preselected by HelloFresh | `sensor.weeks_needing_selection` | Count of upcoming weeks whose meals HelloFresh **auto-picked** (preselected) for you rather than you choosing them — the weeks worth reviewing before the cutoff. Attributes (`weeks`) list each one. (The entity ID keeps the older `weeks_needing_selection` suffix for backward compatibility.) |
| Next delivery selection deadline | `sensor.next_selection_deadline` | Cutoff timestamp for the **next delivery** week (that week's `cutoffDate`, falling back to the subscription's `nextCutoffDate`) — the "Edit delivery by …" deadline. `Timestamp` device class. |
| Next selectable delivery selection deadline | `sensor.next_selectable_delivery_selection_deadline` | Cutoff timestamp for the **next modifiable** delivery week (`nextModifiableDeliveryWeek`'s `cutoffDate`) — the soonest box the customer can still change. `Timestamp` device class. |
| Next delivery meal count | `sensor.selected_meal_count` | Meals already chosen for the next pending/configurable week; `0` when none is pending. Excludes add-on and market items. |
| Next selectable delivery meal count | `sensor.next_selectable_delivery_meal_count` | Meals already chosen for the next modifiable delivery week (`nextModifiableDeliveryWeek`); `0` when no modifiable week is resolved. |
| Next delivery market count | `sensor.selected_market_count` | Number of distinct HelloFresh Market add-ons (extras) selected for the next configurable week; `0` when none. Counts market items only — meals are counted by *Next delivery meal count*. |
| Next selectable delivery market count | `sensor.next_selectable_delivery_market_count` | Number of distinct HelloFresh Market add-ons selected for the next modifiable delivery week; `0` when none or no modifiable week is resolved. |
| Next delivery preselected | `sensor.next_delivery_preselected` | `True`/`False` for whether HelloFresh **auto-picked** the meals for the next configurable week (the week's `mealsPreselected` flag) rather than you choosing them; `None` when no configurable week is resolved. A `True` here is the per-week signal behind *Weeks preselected by HelloFresh*. |
| Next selectable delivery preselected | `sensor.next_selectable_delivery_preselected` | `True`/`False` for whether HelloFresh auto-picked the meals for the next modifiable delivery week; `None` when no modifiable week is resolved. |
| Number of meals | `sensor.required_meal_count` | Meals that must be selected for the next pending week; falls back to the subscription's plan count when the week doesn't specify one. |

**Billing & payments**

| Name | Entity | Description |
| --- | --- | --- |
| Next delivery total price | `sensor.next_box_total_price` | Sum of all charges for the next upcoming delivery date, across every billing item for that date. Monetary device class; the unit reflects the subscription currency. Attributes carry a `price_breakdown` for that box (subtotal, shipping, discount, tax, coupon) from `/gw/calculate`. Its `billed_discount` attribute is what the billing ledger actually took off that delivery's charges (a wallet voucher realized as a coupon line), which the calculate split in `price_breakdown` never shows. |
| Next box discount | `sensor.next_box_discount` | The **weekly discount** HelloFresh's wallet will apply to the next box that ships — e.g. `10.00` for a "$10 off premium meals" voucher (`POST /gw/customer-wallet/v2/benefit-distribution`, the same call the deliveries page makes). A fixed amount uses the monetary device class, in the account currency; a percentage voucher (`amount_type` `percent`, e.g. "10% off your box") reads `10` with the unit `%` and no device class. Attributes: `label` ("$10 off premium meals"), `applies_to` (`premiumSurcharge`, `shipping`, …), `amount_type` (`fixed` or `percent`), `voucher_code`, `one_time`, `boxes` and `boxes_used` (for a discount on several boxes), `expires_at`, `week_id`, `status` (`applied` when it is the discount chosen for that box, else `available`), and `benefits` (every promise on the account with the upcoming weeks it covers). Unknown when no promise covers an upcoming box. The voucher code is redacted from diagnostics exports. |
| Account credit | `sensor.account_credit` | Spendable account credit, which applies automatically to the next order unless your account is in HelloFresh's "apply credit yourself" test (API `/gw/payments/customers/{uuid}/balance` → `amount`). Monetary device class; unit from `currencyCode`. Attributes: `currency`, `restricted_amount` (the restricted part of the balance) and `cancellable_credits` (credits that can still be cancelled), in the same currency. |
| HelloFresh Cash | `sensor.account_credit_cash` | The part of the credit that is HelloFresh Cash you bought (the balance's `cash`). Monetary device class, in the credit's currency. |
| Bonus credit | `sensor.account_credit_bonus` | The part of the credit that is bonus credit (the balance's `bonus`). Monetary device class, in the credit's currency. |
| Selected plan total price | `sensor.selected_plan_total_price` | Standing weekly plan price **including shipping** (the `grandTotal` from a recurring `/gw/calculate` for the primary subscription) — the price shown in plan settings, distinct from the next box's actual charge. Monetary device class; unit reflects the subscription currency. Attributes carry the same `price_breakdown` for the standing plan. |
| Recent payment date | `sensor.recent_payment_date` | Date of the most recent HelloFresh charge that has **already been billed** (the order's `createdAt`), from order history. Because HelloFresh bills a box a few days before it ships, this reflects your last actual charge even when that box's delivery is still upcoming. Charges dated in the future are ignored. `Date` device class. |
| Next delivery payment date | `sensor.next_payment_date` | Estimated date of the next charge — the upcoming order's delivery date, falling back to the subscription's next cutoff date. `Date` device class. |
| Next delivery order ID | `sensor.recent_order_id` | Order number for the next upcoming delivery, as shown in the HelloFresh UI (the `orderNr` field). |
| Next delivery coupon | `sensor.next_box_coupon` | Active promo/coupon code applied to the primary subscription; shows **`None`** when no coupon is on file. Apply one with [`hellofresh.apply_coupon`](services.md#hellofreshapply_coupon) or in the card's [Account](dashboard.md#account). |

**Account & subscription**

| Name | Entity | Description |
| --- | --- | --- |
| Selected plan | `sensor.selected_plan` | Plan name from the primary subscription (e.g. `Meat & Veggies`); shows the display name when a specific plan name isn't returned. |
| Number of people | `sensor.number_of_people` | How many people the plan is for, from the primary subscription (e.g. `2`). |
| Account subscription count | `sensor.subscription_count` | Number of subscriptions on the account. Most sensors report on the primary (first) subscription only, so a value above 1 means additional subscriptions aren't individually surfaced. |
| Subscription status | `sensor.subscription_status` | Plan-level status of the primary subscription (e.g. `active`, `paused`), lowercased from the API. This is the whole-plan state, distinct from per-week skip state; `None` when the account doesn't report it. |
| Delivery address | `sensor.delivery_address` | Single-line delivery address from the primary subscription; redacted in diagnostics exports. Diagnostic (see [Privacy](#privacy)). |
| Account ID | `sensor.account_id` | HelloFresh customer account ID. Diagnostic (see [Privacy](#privacy)). |
| Boxes received | `sensor.boxes_received` | Lifetime count of boxes delivered to the account, from the authenticated profile endpoint. |
| Boxes until a free box | `sensor.loyalty_boxes_until_free_box` | How many boxes are still to go before the loyalty programme's next free box, where HelloFresh reports it on the subscription. The API reference documents no such counter, so this is **Unknown** on most accounts. |
| Available menu recipe count | `sensor.public_menu_recipe_count` | Number of recipes on the current week's public menu; `0` when menu data is unavailable. |

**Shipment tracking**

| Name | Entity | Description |
| --- | --- | --- |
| Tracked shipment status | `sensor.shipment_tracking_status` | Carrier tracking status of the best-tracked shipment (in transit, out for delivery, delivered, exception), from the SCM tracking feed. The icon reflects the state; `None` when no tracked shipment exists. Attributes: `status_detail` (the carrier's finer step, e.g. `received_at_origin_facility` while the state is In transit), `tracking_events` (every scan, newest first, as `{time, status, detail}`), and `delivery_photo_urls` / `delivery_signed_by` (proof of delivery, when the carrier provides it — empty for Veho). |
| Next delivery status | `sensor.next_order_status` | Box lifecycle status of the next delivery (e.g. `preparing`, `running`, `on_the_way`, `delivered`). The icon reflects the current state. |
| Tracked shipment number | `sensor.shipment_tracking_number` | Parcel/tracking number for the tracked shipment; shares attributes with the tracking-status sensor. |
| Tracked shipment carrier | `sensor.tracked_shipment_carrier` | Carrier for the tracked shipment (e.g. `Veho`, `UPS`, `FedEx`, `DoorDash`). Resolved from HelloFresh's shipment-tracking lookup — the delivery payload itself carries no carrier field — so it is `None` for weeks with no published tracking, and appears once a box is in transit. |
| Tracked shipment estimate | `sensor.tracked_shipment_estimate` | The **carrier's own** estimated delivery **day** for the tracked shipment, from the shipment-tracking lookup. It is a `date`, not a timestamp, because the carrier reports midnight-UTC of the estimated day rather than a real time — declaring it a timestamp made a US-Eastern viewer see "Aug 23 @ 8:00 PM" for a box estimated for Aug 24. It answers "which day does the carrier now think this arrives?", not "what time". **HelloFresh's API exposes no delivery time window** — the narrower window in HelloFresh's own push notifications (e.g. 6:25–9:25 PM) comes from the carrier's site and is not in any endpoint the integration can reach. In the Netherlands and Germany, where the box links to HelloFresh's own [live tracker](#live-delivery-tracking-netherlands-germany) rather than a carrier, there is no carrier estimate; the day of the live tracker's ETA (in Home Assistant's timezone) fills in while a delivery is live. `None` until a box has published tracking. |
| Tracked shipment date | `sensor.tracked_shipment_date` | When the most recent box **actually arrived** — the carrier's handover timestamp, not the day it was scheduled for. **Last delivery day** is this same arrival rendered as a calendar day in your Home Assistant timezone. `None` until a box has been delivered with carrier tracking attached; it never falls back to the scheduled date. |
| Tracked shipment URL | `sensor.next_delivery_tracking_url` | Direct carrier tracking link for the best-tracked order; `None` when no link is available. |

### Live delivery tracking (Netherlands, Germany)

**Created only for accounts in countries where HelloFresh runs its own delivery fleet — currently the Netherlands and Germany.** These sensors ride the unauthenticated Tracey tracker behind `hftrack.nl` (issue #6) and `status.hellofresh.de` (issue #12): the same live phase, driver GPS, stop count, and minute-precision ETA the official tracking page shows. Elsewhere the underlying data simply does not exist (third-party carriers expose only the coarser shipment status above), so the sensors are not created at all. All four poll on their own fast cadence while a delivery is live — configurable with the Netherlands/Germany-only **Delivery tracking refresh interval** option, default 300 seconds, range 60–3600 — and every 30 minutes when idle, independent of the account refresh interval. They read **Unknown** outside an active delivery window and feed the live tracking in the HelloFresh card's [Overview](dashboard.md#overview).

| Name | Entity | Description |
| --- | --- | --- |
| Delivery tracking phase | `sensor.delivery_tracking_phase` | Live phase of today's delivery, sentence-cased (`At depot`, `On the way`, `Delivered home`, `Delayed`, `Cancelled`). Attributes carry the raw phase constant for automations, plus the personal customer message, driver name/location, customer location, stop count, the tracking link, and the fetch time. |
| Delivery ETA | `sensor.delivery_tracking_eta` | Minute-precision estimated arrival time from the live tracker — an actual time, unlike the carrier day-estimate above. `Timestamp` device class. |
| Delivery stops before you | `sensor.delivery_tracking_stops_before` | How many other stops the driver makes before yours — the "almost there" signal (the community automation notifies below 4). |
| Delivery driver | `sensor.delivery_tracking_driver` | The driver's first name. While the van is on the road, the sensor carries bare `latitude`/`longitude` attributes with the driver's live position, so it can be dropped straight onto Home Assistant's built-in **map card**. |

**History & skipped weeks**

| Name | Entity | Description |
| --- | --- | --- |
| Last delivery day | `sensor.last_delivery_date` | The day your most recent box **actually arrived**, from the carrier's handover timestamp (`tracking.delivery_date`) converted to your Home Assistant timezone — never the scheduled day. A box scheduled for Wednesday that lands Thursday reports Thursday. While a new box is on the way the sensor keeps the previous week's arrival, and moves to the new box once the carrier marks it delivered. **Unknown** when no delivered box carries carrier tracking; the scheduled date is never substituted. `Date` device class. |
| Skipped week count | `sensor.skipped_week_count` | Number of upcoming weeks marked as skipped. |
| Next skipped week | `sensor.next_skipped_week` | Display name of the nearest upcoming skipped week (e.g. `2026-W24`); shows **`None`** when no weeks are skipped. |

**Diagnostic** (shown under the device's *Diagnostic* section)

| Name | Entity | Description |
| --- | --- | --- |
| Account delivery subscription ID | `sensor.next_delivery_subscription` | Internal HelloFresh subscription ID for the next order. Diagnostic. |
| Access token time remaining | `sensor.access_token_minutes_remaining` | Whole minutes until the current access token expires (unit `min`). Access tokens are short-lived (~30 min) and auto-refreshed. Counts down between account polls: it is rewritten whenever the token is renewed and each time the integration checks it, every few minutes. Attributes expose the exact `expires_at` timestamp and `seconds_remaining`. Diagnostic. |
| Refresh token time remaining | `sensor.refresh_token_days_remaining` | Whole days until the refresh token expires (unit `d`). When the refresh token expires the integration logs in again with your stored credentials; if that login fails you are prompted to reauthenticate. Attributes expose the exact `expires_at` timestamp and `seconds_remaining`. Diagnostic. |
| API base URL | `sensor.api_base_url` | Regional API base URL the integration is using. Diagnostic. |

## Binary sensors

| Entity | Notes |
| --- | --- |
| `binary_sensor.needs_meal_selection` | `True` when at least one upcoming week still needs your attention — HelloFresh auto-picked its meals (review them) or it has fewer than the minimum 2 meals. A week you deliberately resized to fewer meals than your plan (e.g. 2 on a 3-meal plan) counts as complete and does **not** trigger this. The primary signal for reminder automations. |
| `binary_sensor.tracked_shipment_available` | `True` when the most-recent order has active shipment tracking data (carrier, tracking number, or tracking URL) |
| `binary_sensor.payment_method_expiring` | Shown as **Payment method expiring**. `True` when HelloFresh reports the card on file as **expiring or already expired** (`POST /gw/payments/v1/checktokenstatus`, the same check the website runs) — the most common way a box silently fails to ship. Attributes: `expiring`, `expired`, `card_type`, `card_brand` (HelloFresh's code: `visa`, `mc` for Mastercard, `amex`, …; the card shows the brand's name), `card_last4` (the last four digits, the only part of the number HelloFresh returns), `card_provider`, `card_expiry` (`YYYY-MM`). The billing address in that response is dropped at parse time and never stored, and the digits are redacted from diagnostics exports. `Problem` device class; unavailable until the payments gateway has answered. Diagnostic, and the recorder keeps neither `card_last4` nor `card_expiry` (see [Privacy](#privacy)). |
| `binary_sensor.payment_problem` | Shown as **Payment problem**. `True` while HelloFresh could not charge a box: a week it marks `PAYMENT_FAILED`, or a charge the orders ledger reports as failed or charged back, for upcoming boxes and those delivered in the last 14 days (a week skipped since is left out: no box is coming). The `weeks` attribute lists each box, oldest first, as `{week_id, delivery_date, status, amount, currency}` (`status` is `payment_failed`, `failed` or `chargeback`; `amount` is what failed, else the box's price). A **Repairs** warning names the box and links to your HelloFresh website while the problem lasts, and clears itself once HelloFresh stops reporting it; it is about your account, so the data-quality option does not hide it. `Problem` device class; the recorder does not keep `weeks`. |

**Diagnostic** (shown under the device's *Diagnostic* section)

| Entity | Notes |
| --- | --- |
| `binary_sensor.write_actions_available` | `True` when the account advertises at least one supported write action (meal selection, skip/unskip, reschedule, delivery-weekday change, etc.) |
| `binary_sensor.payload_shape_changed` | `True` when HelloFresh returned authenticated data that the integration could not fully parse; signals that an API update may require integration changes; a matching Repairs issue is also raised |
| `calendar.delivery_schedule` | Calendar of all upcoming and recent HelloFresh deliveries (each event title includes the delivery week and order status). Skipped and paused weeks are left out, since no box comes on those days. Add it to a **Calendar** dashboard card to see the dates, or use it in calendar-trigger automations. Its own state is just `on`/`off` (`on` for the whole of a delivery day) — the standard for any calendar entity — so it's filed here under Diagnostic to keep it out of the main entities list. |

## Other

| Entity | Notes |
| --- | --- |
| `button.refresh_data` | Triggers an immediate coordinator refresh outside the normal polling interval |
| `event.delivery_events` | Shown as **Delivery events**. Fires once per lifecycle transition the integration detects — see [Delivery events](#delivery-events). |
| `select.box_size` | Shown as **Box size**. The recurring plan size (`3 meals for 2 people`, …) from the plan's product catalog; choosing another option writes it through the same call as `change_plan`. A **recurring** change affecting every future box and what you are billed. Unavailable until the catalog has loaded. |
| `select.delivery_day` | Shown as **Delivery day**. The recurring delivery day/slot (`Mondays: 8AM - 8PM`, …) from the plan's delivery options; choosing another writes it through the same call as `change_delivery_weekday` (affects all future deliveries). |
| `switch.skip_next_modifiable_week` | Shown as **Skip next selectable delivery week**. On = skip the next modifiable delivery week (no box ships); off = restore it. State reflects whether that week is currently skipped. |
| `todo.prep_list` | Shown as **Prep List (current week)**. The pantry staples HelloFresh does **not** ship for your **next delivery's** meals. See [Prep lists](#prep-lists). |
| `todo.prep_list_week_2` | Shown as **Prep List (next week)**. The same, for the delivery *after* the next one. See [Prep lists](#prep-lists). |

## Delivery events

`event.delivery_events` is an [event entity](https://www.home-assistant.io/integrations/event/): its state is the time of the last event and its `event_type` attribute says what happened, so an automation triggers on the entity instead of diffing sensor states between polls. Event types:

| `event_type` | Fires when | Extra attributes |
| --- | --- | --- |
| `box_shipped` | A week's lifecycle state turns to on-the-way, or its carrier status becomes in transit / out for delivery | `tracking_status`, `carrier`, `tracking_number`, `tracking_url`, `estimated_delivery` |
| `box_delivered` | The box arrives: the state turns `DELIVERED` (or `tracking.delivery_date` appears) and the carrier no longer has it on the road | `delivered_at`, `carrier` |
| `delivery_failed` | The week's state turns `FAILED` | |
| `week_skipped` / `week_unskipped` | A week is skipped, or restored | |
| `selection_deadline_approaching` | 24 hours before the selection deadline of a week you can still edit | `deadline`, `needs_selection`, `meals_selected`, `meals_required` |
| `selection_locked` | A week you could still edit reaches its deadline (at the deadline itself), or HelloFresh locks it earlier | `deadline` |
| `menu_published` | An upcoming week gains its menu (or appears in the window already carrying one) | |
| `box_delayed` / `box_early` | HelloFresh moves a box to a later or an earlier day (the week's `sub_status` turns `DELAYED` or `EARLY`) | `revised_delivery_date` |

Every event carries `week_id`, `subscription_id`, `display_name` and `delivery_date` (the day the box was scheduled for). Only transitions fire: a box already delivered when the integration first sees it is history, and nothing fires on the first poll after a restart. A poll that fails, or that comes back without your account (HelloFresh did not answer its first request), is not taken as the new state: the entities keep the last good data and show as unavailable, and the next good poll is compared with that data, so a recovery does not announce every upcoming week again.

**Deadlines on time, and only once.** `selection_deadline_approaching` and `selection_locked` fire from timers set to the moment itself, not from the next poll, and are set again whenever the data changes (a deadline HelloFresh moves is followed). `selection_deadline_approaching`, `selection_locked`, `box_delayed` and `box_early` fire at most once per week, even across a restart: what has fired is remembered in Home Assistant's storage (and forgotten with the week, or when the integration entry is removed). A deadline that passes while Home Assistant is not running is not announced afterwards.

```yaml
automation:
  - alias: HelloFresh box arrived
    triggers:
      - trigger: state
        entity_id: event.hellofresh_us_delivery_events
    conditions:
      - "{{ trigger.to_state.attributes.event_type == 'box_delivered' }}"
    actions:
      - action: notify.mobile_app
        data:
          message: "Your HelloFresh box for {{ trigger.to_state.attributes.display_name }} was delivered."
```

**Delivery-day watch.** On the day a box is due (and the day after, if the carrier still has not confirmed it) or while a tracked shipment is on the road, the integration re-reads just the deliveries payload and the carrier lookup every 15 minutes by default (the **Delivery-day watch interval** option, 0–60 minutes; 0 turns it off), independently of the multi-hour account poll. `box_shipped` / `box_delivered`, **Last delivery day**, **Tracked shipment date** and the shipment status sensors therefore update within minutes of the carrier, instead of up to `scan_interval_minutes` later. On every other day the timer sees nothing due and makes no request. A box that still reads as shipped more than three days after its delivery date (lost, or never given its last scan) no longer keeps the watch running. If HelloFresh rejects the sign-in, the watch stops and Home Assistant asks you to sign in again; it starts again once you have.

## Prep lists

`todo.prep_list` and `todo.prep_list_week_2` list the pantry staples HelloFresh does **not** put
in the box — salt, oil, butter, eggs — for the meals you have selected on your next two
deliveries, so you can have them on hand before each box lands instead of discovering them
mid-recipe. The [HelloFresh card](dashboard.md#hellofresh-card) shows them as a checklist with the
box they belong to; or add each to a **To-do list** card, one per week side by side, as the old
example dashboard's *Missing Ingredients* view did.

> **Optional.** Both entities are created by default, and the **Create pantry prep lists**
> option in the integration's **Configure** dialog turns them off. Disabling it removes both
> lists and skips the per-recipe ingredient lookups they need; no other entity is affected.

**Two entities, one per week.** Home Assistant's to-do card renders exactly one entity and has no
filtering, so a single entity spanning both weeks could only ever be one flat list. Two entities
give two cards — a real section per week — and keep each week's totals, deadline, and check-offs
independent. The slots are positional: `prep_list` always means the next delivery, and as a box
arrives the weeks shift up beneath it. Check-offs are keyed to the *week*, not the slot, so
anything already ticked on the following week stays ticked when it becomes the current box.

**What appears.** Only ingredients flagged as not shipped. The flag is tri-state in the API, and a
*missing* flag is treated as in-box — telling you to buy something HelloFresh is already sending
is the worse error. Skipped weeks ship nothing and are passed over, so the second list may land on
a week further out (or be empty until a second box is scheduled with meals selected).

**Quantities** are added up within a week, and converted between units of the same measurement
family where the conversion is exact:

| Recipes ask for | Shown as | Why |
| --- | --- | --- |
| `4 tablespoon (tbsp)` + `3 teaspoon (tsp)` | **5 tablespoon (tbsp)** | 3 tsp = 1 tbsp exactly |
| `2 tablespoon (tbsp)` + `2 tbsp` | **4 tablespoon (tbsp)** | Same unit, two spellings |
| `teaspoon (tsp)` (no number) | **1 teaspoon (tsp)** | A bare unit means one of it |
| `500 gram (g)` + `1 kilogram (kg)` | **1.5 kilogram (kg)** | Same family |
| `1 cup (c)` + `1 teaspoon (tsp)` | `1 cup (c) + 1 teaspoon (tsp)` | 1.02 cup is not measurable |
| `100 gram (g)` + `1 cup (c)` | `100 gram (g) + 1 cup (c)` | Weight ≠ volume |

HelloFresh spells units as *name plus a parenthetical abbreviation* (`tablespoon (tbsp)`), and
both halves are recognized, so the compound, bare and abbreviated forms are all one unit.
Conversion never crosses between weight and volume or metric and imperial (1 tsp is 4.929 ml, so
any combined total would be an unreadable fraction), never promotes into a unit the recipes did
not use, and stops entirely when the result would not land on a fraction you can measure.
Unrecognized units — `clove`, `pinch` — still total up on their own, they simply never join a
family. Amounts that are not numbers (a range like `1-2`) are passed through verbatim.

Quantities are **never** merged across the two weeks: each box is its own shopping trip, and
combining them would lose which trip an amount belongs to.

**Limits.** The lists are a projection of your meal selection, so items appear and vanish as you
swap meals — they can be checked off but not added to or deleted from. Each entity exposes
`week_id` and `delivery_date` attributes for dashboard headings or automations.

**Fetching.** Each selected meal's recipe is read once per serving count and remembered, so
swapping one meal reads one recipe. The lists fill in the background after Home Assistant starts.
When HelloFresh does not answer for a recipe, the list shows what it has and asks for the missing
recipe again ten minutes later.

## Week tab

The card's [Week tab](dashboard.md#week) plans which day each meal gets made. The plan is kept in
Home Assistant and becomes these entities, which update the moment it changes (they never wait on
a HelloFresh poll, and stay available while HelloFresh is down):

| Name | Entity | Description |
| --- | --- | --- |
| Meals | `calendar.meals` | One timed event per planned meal: "Dinner: Creamy Tuscan Chicken", "Breakfast: Pancake kit", "Dinner: Pizza night". A dinner's appetizer, dessert and cooking time go in the event's description. Events start at the meal's time from the options (or the day's own time, set in the Week tab) and last its length — or, for dinner with **Use HelloFresh's cooking time** on, the main's cooking time plus the appetizer's plus the extra time. Read-only here; the plan is edited in the Week tab or with the [plan services](services.md#week-tab). |
| Tonight's dinner | `sensor.tonights_dinner` | What's planned for dinner today (a meal, a Market item or a note), or **`None`**. Attributes: `date`, `start`, `end`, `kind` (`meal`, `market` or `note`), `recipe_id` or `market_item_id`, `image_url`, `cooking_minutes`, `appetizer`, `dessert`, and `tomorrow` — tomorrow's dinner, for a "take the chicken out of the freezer" reminder. |
| Today's breakfast | `sensor.todays_breakfast` | The same for breakfast (without appetizer and dessert). **Disabled by default**; enable it in the entity's settings. |
| Today's lunch | `sensor.todays_lunch` | The same for lunch. **Disabled by default**. |

The sensors move to the next day's plan at midnight. Nothing is stored until something is planned,
and days older than **Past delivery history** are forgotten. The plan is deleted when the
integration entry is removed.

```yaml
automation:
  - alias: Tonight's HelloFresh dinner
    triggers:
      - trigger: time
        at: "16:00:00"
    conditions:
      - condition: not
        conditions:
          - condition: state
            entity_id: sensor.hellofresh_us_tonights_dinner
            state: "None"
    actions:
      - action: notify.mobile_app_phone
        data:
          message: >-
            Tonight: {{ states('sensor.hellofresh_us_tonights_dinner') }} at
            {{ as_timestamp(state_attr('sensor.hellofresh_us_tonights_dinner', 'start'))
               | timestamp_custom('%-I:%M %p') }}
```

## Privacy

Some entities carry personal details. They stay where dashboards and automations need them, but
are kept out of two places they would otherwise spread to.

**Not kept in the history.** These attributes are on the live state, where templates and
automations read them as before, but Home Assistant's recorder does not store them:

- personal: `tracking_url`, `tracking_events`, `delivery_photo_urls`, `delivery_signed_by`,
  `voucher_code`, `card_last4`, `card_expiry`, and on the live-tracking sensors `driver_name`,
  `driver_location`, `customer_location` (your home's coordinates), `latitude`, `longitude` and
  `personal_customer_message`. A map card still shows where the van is now, but not the path it
  took;
- bulky or rewritten on every poll: `order`, `week`, `weeks`, `benefits`, `price_breakdown`,
  `last_delivery_week`, `next_selection_week`, `seconds_remaining` and `last_fetched`. One of these
  alone could pass the recorder's 16 KB limit, and the recorder then stores no attributes at all
  for that state.

The scan history is exposed once, as `tracking_events` on the two shipment sensors; it is no
longer repeated inside every embedded `order`.

**Diagnostic.** `sensor.delivery_address`, `sensor.account_id` and
`binary_sensor.payment_method_expiring` are diagnostic entities: Home Assistant leaves them out of
generated dashboards and does not offer them to voice assistants by default. Their entity IDs are
unchanged and they stay enabled.

Diagnostics exports redact the address, the account and card details and the voucher code.

## Notes

Order, week, menu, subscription, capability, and tracking details are exposed as entity attributes. Full per-week recipe lists are deliberately kept out of attributes (recorder size limit — see [Recorder attribute sizes](../README.md#recorder-attribute-sizes)) and read on demand via `hellofresh.get_weeks`.

Some entity IDs keep an older suffix that no longer matches the displayed name (e.g. `sensor.weeks_needing_selection` shows as **Weeks preselected by HelloFresh**, `sensor.required_meal_count` as **Number of meals**). The **Name** and **Entity** columns above are authoritative — match on the entity ID, not the label.
