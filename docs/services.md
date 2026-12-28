# Service reference

Every action the integration exposes. All 31 are also listed in Home Assistant under
**Developer tools → Actions**, which renders each field with inline help and is usually the
fastest way to call one by hand — this page adds the response detail and cross-references that
the picker cannot show.

Services marked **returns a response** produce data. Call them with `response_variable` in a
script or automation, or tick *Return response* in Developer tools.

With more than one HelloFresh account configured, pass `config_entry_id` to pick which account a
call targets (Developer tools offers a picker of your HelloFresh accounts). With a single account
it can be omitted. Only an account that is loaded can be used: while one is reloading, or after
its setup failed, calls for it are refused.

An account with two subscriptions has two boxes for the same week, under the same `week_id`. The
services for one week (`select_meals`, `select_market_items`, `preview_meal_price`,
`change_week_servings`, `skip_week`, `unskip_week` and `reschedule_week`) take an optional
`subscription_id` saying whose box it is; every week from `get_weeks` carries its own. Without it
they act on the main subscription's box. The main subscription is chosen as HelloFresh's apps
choose it: a meal kit that isn't cancelled, never a seasonal box (a Thanksgiving or Christmas box
is a subscription of its own) or a cancelled plan.

An account with two or more subscriptions to switch between (again as the apps count them: not
seasonal, not cancelled or blocked, and with a delivery coming) is shown one at a time by the
[HelloFresh card](dashboard.md#in-the-sidebar). A seasonal box is one whose product family is
tagged seasonal, or whose handle names it the way the apps name their seasonal boxes
(`seasonal-thanksgiving-turkey-2023`, `thanksgiving-menu`, `mothersday-brunch`).
`get_weeks`, `get_account_summary` and `get_delivery_options` take an optional
`subscription_id` for that, and answer for the main one when it isn't one of them. The box's own
values answer for it: its next delivery and counts, the next delivery's billed total, discount
and order, and the next box's weekly discount, with a seasonal box's deliveries counted alongside,
as the card lists them. The plan's price and the next box's price breakdown are worked out for
the main subscription only, so they are `null` for another box. The account's own values (credit,
boxes received, the card on file and its payment problems) are the whole account's. The responses
say `subscription_id` (the one answered for, `null` on any other account), `subscriptions` (the
ones to switch between: `subscription_id`, `name`, `meals`, `servings`, `next_delivery` and
`main`, true for the account's main subscription; empty with fewer than two) and
`main_subscription_id`. A `subscription_id` written as a number in YAML is the same id.

Every Home Assistant user can call these services, not only administrators, and that includes the
ones that change what HelloFresh bills you (`change_plan`, `change_week_servings`, `select_meals`,
`select_market_items`, `skip_week`, `unskip_week`).

## Contents

- [Meals and Market](#meals-and-market)
- [Delivery schedule](#delivery-schedule)
- [Plan and account](#plan-and-account)
- [Food profile](#food-profile)
- [Recipes and favorites](#recipes-and-favorites)
- [Week tab](#week-tab)
- [Maintenance](#maintenance)

## Meals and Market

Change what is in a box.

### `hellofresh.get_weeks`

**Returns a response.** Delivery weeks with full recipe, selection, market, and order detail (none of which are exposed as entity attributes). Each recipe carries its name, image, description, tags, nutrition, `is_selected`, `selected_quantity`, `course_index`, any surcharge, the variant modifier (`variation_title`, e.g. "2x Bacon"), a `video_url` when HelloFresh published a promo clip for it (only a few meals per week, on past and upcoming weeks alike), `is_favorite` (`true`/`false`, or `null` when the cookbook lookup was skipped or failed), the meal's own per-serving `price`/`price_cents`/`currency` and `price_group` (`premium`/`classic`), `is_sold_out`, the menu `badge` (BESTSELLER, NEW, Premium Picks, …) with HelloFresh's own hex-gated `badge_foreground`/`badge_background` colors, and HelloFresh's `delivered_count`/`last_delivered_week` plus your own `rating` where it has them; each week also includes its `market_items` (HelloFresh Market add-ons), its `menu_categories` (the website's menu sections — This Week's Menu, Health Conscious Menu, Family Menu, … — as `{name, slug, recipe_ids}` rows, present only on weeks with a browsable menu payload), and its matching `order` (tracking, status, carrier, billed total; with two subscriptions, each week gets its own subscription's order). Optionally filter to one `week_id` (with two subscriptions, each subscription's week with that id). Pass `include_recipes: false` to leave each week's menu out (`recipes`, `market_items`, `menu_categories` and `menu_filters`): the weeks keep their schedule, selection counts, allowed actions and order, and the response is far smaller, since one week's menu can run to several hundred kilobytes. Powers the HelloFresh card's [Overview](dashboard.md#overview), [Menu](dashboard.md#menu) and [Market](dashboard.md#market) cards. Each week's summary now includes `benefits` — the wallet promises (weekly discounts such as "$10 off premium meals") HelloFresh will apply to that box — and the `account` payload carries `next_box_discount`, the promise that applies to the next box, as `sensor.next_box_discount` reports it. Each week also says how many people its own box is for (`servings`, which can differ from the plan's after [`change_week_servings`](#hellofreshchange_week_servings); `null` when the week has no box of its own, as on delivered history) and, while HelloFresh has moved the box (`sub_status` `DELAYED` or `EARLY`), the day it now comes (`revised_delivery_date`; `delivery_date` stays the day it was scheduled for).

### `hellofresh.get_menu_courses`

**Returns a response.** Resolves a delivery week's menu through HelloFresh's **own server-side filter service** — the same call the website's filter panel makes — and returns only the matching recipe ids (`{"week_id", "recipe_ids": [...], "count", "filters"}`) to intersect with that week's `recipes` from `get_weeks`. Pass `week_id` and a `filters` object mapping a filter **group slug** to one or more **option slugs**; both come from the week's `menu_filters` (the menu payload's own filter definitions: `cuisine`, `dish-type`, `exclude-allergens`, `diet`, `main-protein`, `total-cooking-time`, with each option's `slug`). Example: `{"cuisine": ["mediterranean", "world-flavors"], "exclude-allergens": ["nuts"]}`. This is what powers the card's Menu filters for Cuisine type, Dish type and Ingredients to avoid, which the integration cannot answer from recipe tags alone (menu recipes carry no allergen data). Read-only.

### `hellofresh.select_meals`

set the chosen recipes for a week (`week_id` + `recipe_ids`, with an optional `quantities` map of recipe id → servings for doubled portions; a recipe left out of it keeps the count it has in the box, one if it is new); writes to the website's own cart endpoint. Selecting more or fewer meals than your plan resizes the box for that week (minimum 2 meals); a meal at quantity 2 counts as two. An optional `market_quantities` map (Market item id/sku/index → quantity, exactly as in `select_market_items`; `0` or omitted removes an item) sets the week's add-ons **in the same cart write** — use it to change meals and extras together, because two separate writes each rebuild the cart from the last poll and the second can undo the first. Leave it out and the current add-ons are kept; pass `{}` to clear them. Optionally **returns a response** `{ "downgraded": <bool> }` — true when HelloFresh saved the week as a smaller box than your plan's, as when you pick 2 meals on a 3-meal plan (see [Seamless downgrades](#seamless-downgrades))

### `hellofresh.select_market_items`

set the HelloFresh Market add-on (extras) selection for a week (`week_id` + a `quantities` map of market item id/sku/index → the quantity for that week; 0 or leaving an item out removes it, which for an item you get every week removes it from that week only); writes the cart's `extras`, preserving the week's meal selection. Optionally **returns a response** `{ "downgraded": <bool> }` (as above)

### `hellofresh.preview_meal_price`

**Returns a response.** What a hypothetical meal selection *would* cost, without saving it — `grand_total`, `sub_total`, `shipping_amount`, `tax_amount`, `discount_amount`, and per-meal premium `surcharges`. Takes `week_id` + `recipe_ids` (plus an optional `quantities` map). Read-only: nothing is written to your account. Only works for weeks that are still bookable.

### `hellofresh.change_week_servings`

**Experimental.** Change how many people one week's box is for (`week_id` + `servings`); the plan
and every other week stay as they are, and the box keeps its number of meals. HelloFresh's own app
makes this change, but the website has not been seen making it, so it may not be offered here: if
HelloFresh doesn't accept it, the call fails and a Repairs issue says that changes cannot be made
this way (see [When a call fails](#when-a-call-fails)).

The new box is the week's box with its number of people replaced (`US-CBU-3-2-0` for 4 people is
`US-CBU-3-4-0`). Before anything is sent, the call is refused for a week the account doesn't have,
a skipped week, a week past its deadline, and a number of people your plan's box sizes (see
[`get_plan_options`](#hellofreshget_plan_options)) don't offer for that number of meals. The box
is read from HelloFresh first, so a meal change made just before keeps its meal count; it is then
priced the way HelloFresh's app prices it and changed. **Optionally returns a response**
`{week_id, servings, product_handle, price, currency}`, the price in major units (`null` when
HelloFresh didn't price it). The next `get_weeks` already shows the week's new `servings`. A box
already for that many people is left alone. Changes what HelloFresh bills you for that week.

```yaml
action: hellofresh.change_week_servings
data:
  week_id: "2026-W47"
  servings: 4
```

## Delivery schedule

Control when boxes arrive, or whether they arrive at all.

### `hellofresh.skip_week`

skip a chosen delivery week so no box ships

### `hellofresh.unskip_week`

restore a previously skipped week

### `hellofresh.reschedule_week`

move a single week's delivery to a different delivery option (one-off)

### `hellofresh.change_delivery_weekday`

change the recurring delivery day and time slot (`delivery_option`; affects all future deliveries). It cannot change how often boxes come: `delivery_interval` accepts only `1` (every week, the default), and any other value is refused before anything is sent. Earlier versions accepted another interval, reported success and kept delivering every week.

### `hellofresh.get_delivery_options`

**Returns a response.** The plan's selectable delivery days (weekday, name, price, and which is the current default) — the full delivery-day picker the website uses, a richer superset of the per-week reschedule options. Takes an optional `subscription_id` (the main subscription's otherwise). Read-only.

### `hellofresh.get_delivery_tracking`

**Returns a response.** The live last-mile tracking snapshot from HelloFresh's own delivery-fleet tracker (`hftrack.nl`, `status.hellofresh.de`): the delivery `phase`, `driver_name`, live `driver_location` and `customer_location` (latitude/longitude), `stops_before` you, a minute-precision `eta`, the personal customer `message`, and the `tracking_url` of the official live map, plus `next_delivery_date` for idle-day context and `delivery_tracking_refresh_interval_seconds` for the configured live cadence. Each call performs a live fetch of the tracking endpoint (throttled to once a minute), so it is always at least as fresh as the [tracking sensors](entities.md#live-delivery-tracking-netherlands-germany). **Only meaningful for accounts in supported own-fleet countries — currently the Netherlands and Germany**; elsewhere the response is `{"available": false, "reason": "unsupported_country"}`. Read-only. The HelloFresh card's [Overview](dashboard.md#overview) shows the same live tracking, from the sensors.

## Plan and account

Read or change the subscription itself.

### `hellofresh.get_account_summary`

**Returns a response.** The account/subscription headline values (status, plan and plan total with its `selected_plan_price_breakdown`, credit with its parts `account_credit_cash` and `account_credit_bonus`, number of people, boxes received, boxes until the loyalty programme's next free box (`loyalty_boxes_until_free_box`), address, upcoming/skipped counters, coupon, payment date, preselected flag, holiday notice) in one call — the same values the corresponding sensors report — plus the payment-method health behind `binary_sensor.payment_method_expiring` (`payment_method_expiring`, `payment_method_expired`, `payment_card_type`, `payment_card_provider`, `payment_card_brand`, `payment_card_last4`, `payment_card_expiry`; never the billing address), the payment problems behind `binary_sensor.payment_problem` (`payment_problem`, and `payment_problem_weeks`: each box HelloFresh could not charge as `{week_id, delivery_date, status, amount, currency}`, where `status` is `payment_failed`, `failed` or `chargeback`) and the refresh contract (`refresh_interval_minutes`, `delivery_watch_interval_minutes`, `delivery_in_progress`) the cards use to pace their re-fetches. Credit amounts are in `account_credit_currency`. Read-only. Powers the HelloFresh card's header and [Account › Plan & billing](dashboard.md#account).

### `hellofresh.get_plan_options`

**Returns a response.** The box sizes you can switch to (meals per week and number of people) with prices. Read-only; pairs with `change_plan`.

### `hellofresh.change_plan`

change the recurring box size (`product_handle` from `get_plan_options`). Affects all future boxes and what you are billed.

### `hellofresh.apply_coupon`

**Returns a response** when asked for one: `accepted` (true or false) and `reason`, which is `null` for an accepted code, `invalid_code` when HelloFresh doesn't take the code, `not_allowed` when it knows the code but doesn't allow it on your account right now (you reached your coupon limit for the month, for example), or `active_coupon` when another coupon is active. Applies `coupon_code` to the subscription, as the website's "Redeem code" page does. HelloFresh takes one coupon per order, so an active coupon is kept, and nothing changes, unless you set `replace: true`. Called without a `response_variable`, a refused code is an error instead, so it can't go unnoticed. The active coupon is on `sensor.next_box_coupon`. A gift card's PIN is not a coupon and isn't supported.

```yaml
actions:
  - action: hellofresh.apply_coupon
    data:
      coupon_code: "{{ states('input_text.hellofresh_coupon') }}"
      replace: true
    response_variable: coupon
  - if: "{{ not coupon.accepted }}"
    then:
      - action: notify.notify
        data:
          message: "HelloFresh didn't take the coupon: {{ coupon.reason }}"
```

### `hellofresh.get_plans`

**Returns a response.** The account's plan catalog (product handle, price, status). Read-only.

### `hellofresh.get_presets`

**Returns a response.** The region's menu presets (Chef's Choice, Veggie, Quick & Easy, …) with their handle, name, and description — the human-readable names behind a plan's preset. Read-only.

### `hellofresh.get_spending`

**Returns a response.** Your HelloFresh spending ledger built from the full billing history — `weeks` (per-box delivery date + amount, newest first), `months` (per-month rollup with box count and total), and a running `total` (lifetime spend across past deliveries, with box count). Each week also carries the **realized discount** (`discount`, the billing ledger's coupon lines for that delivery, and its `coupon_code`), months a `discount` rollup and the total a running `discount` — the amounts are already net. Upcoming boxes are flagged and excluded from the running total. Read-only. Powers the HelloFresh card's [Account › Spending](dashboard.md#account).

## Food profile

The preferences HelloFresh uses to auto-preselect meals.

### `hellofresh.get_food_profile`

**Returns a response.** The customer's food profile (the preferences HelloFresh uses to auto-preselect meals), a `completion` summary (how many profile fields HelloFresh considers answered, and which are still outstanding), plus the full catalog of selectable options (taste exclusions, dietary preference, liked/disliked cuisines/proteins/flavors/dish-types, nutrition goals, meal types, household size, and goals). Read-only; fetched live from the profile-service. Powers the HelloFresh card's [Account › Food preferences](dashboard.md#account).

### `hellofresh.set_food_profile`

update the food profile; provide any of `taste`, `household`, or `goals` (only the supplied sections change). Weighted taste fields accept either a list of liked slugs or a `{slug: +100/-100}` map. Returns the saved profile.

## Recipes and favorites

The public recipe catalog and your cookbook.

### `hellofresh.get_recipe_collections`

**Returns a response.** The browsable categories of HelloFresh's public recipe catalog (Chicken Recipes, Carb Smart, Hall of Fame, …), each with a slug, name, and thumbnail. Read-only. Powers the HelloFresh card's [Recipes](dashboard.md#recipes).

### `hellofresh.get_catalog_recipes`

**Returns a response.** Recipes from the public catalog (~10,000 recipes), optionally within one `collection`, with `limit` (1–200, default 50) from `offset` on (default 0). The response says where that page stands — `offset`, `total` (how many there are, or `null` when HelloFresh doesn't say) and `has_more` — so the next page is `offset` + `limit`. A category is one list HelloFresh sends whole, so its later pages come from the copy read for the first (kept for an hour); a search asks HelloFresh for each page. Pass `search` to **text-search the whole catalog** instead — every category at once, via HelloFresh's own recipes-service search API (`collection` is ignored then, and no `subcollections` are returned since results span categories). Each recipe carries its name, headline, image, rating, ratings count, prep time, canonical URL, and `is_favorite`. Also returns `subcollections` — that category's child categories (Noodle Recipes → Ramen / Udon / Rice / Soba / Yakisoba), which do **not** appear in `get_recipe_collections`. Pass a child's `path` (e.g. `noodle-recipes/ramen-noodles`), not its bare slug, as the `collection` to browse it. This is browse content shared by all customers — it is **not** tied to your subscription or delivery weeks. Read-only.

### `hellofresh.get_recipe_detail`

**Returns a response.** One recipe's full cooking detail — `ingredients` (each with an amount scaled to the requested `servings`, its photo, the `allergens` it contains, and flagged when it's a pantry staple you supply rather than something shipped in the box), step-by-step `steps` (each with plain `instructions`, the same text as `paragraphs` of `{text, bold}` runs keeping HelloFresh's bold ingredient names, the step photo's `image_url` and `caption`, and any cooking `timers` as `{name, seconds}`), `labels` (the badges HelloFresh shows, e.g. "Protein Smart"), `utensils`, `allergens`, `nutrition`, `video_url`, and `card_url` (the printable recipe-card PDF). Works for any recipe id, from a delivery week or the browse catalog. Unlike the catalog listing, this reads a plain HelloFresh API rather than the website, so it does **not** depend on the site's build id. Read-only. Powers the recipe sheet the HelloFresh card opens from any recipe (see [Recipes](dashboard.md#recipes)).

### `hellofresh.get_favorites`

**Returns a response.** Your HelloFresh cookbook. Called with no arguments it lists **every** bookmark with full detail (title, headline, image, times, nutrition) — including the ones HelloFresh's own website hides, since its cookbook page only ever renders a 3-item preview while the underlying endpoint reports the true total and pages the rest. Passing `recipe_ids` instead uses HelloFresh's cheaper filter endpoint to answer "which of *these* are bookmarked?", returning ids only — which is how the card's Menu decorates a week it already has in hand. Read-only. The listing also returns `secondary_favorites`: HelloFresh's separate favorites store, where its Android app keeps the heart you tap on a recipe (`recipe_ids` lists them). It is not synced with the cookbook, so a recipe hearted in the app may not be in your cookbook.

### `hellofresh.add_favorite`

bookmark a recipe in your cookbook (`recipe_id`). Returns the created favorite (title, image, times, nutrition).

### `hellofresh.remove_favorite`

remove a recipe bookmark (`recipe_id`).

## Week tab

The plan behind the card's [Week tab](dashboard.md#week): which day each meal gets made. It lives in
Home Assistant (nothing is sent to HelloFresh) and drives the [Meals calendar and meal
sensors](entities.md#week-tab). A day has up to three meals — `breakfast`, `lunch`, `dinner` — and
each meal a `main` course; dinner can also have an `appetizer` and a `dessert`.

### `hellofresh.get_meal_plan`

**Returns a response.** The settings (`meals` with each one's default `start` and `minutes`, dinner's `use_cooking_time` and `extra_minutes`, and `always_show` for breakfast and lunch) and every planned day: `{"days": {"2026-10-14": {"dinner": {"main": {...}, "appetizer": {...}, "start": "...", "end": "...", "custom_start": false}}}}`. Each course is a snapshot of what was planned — `kind` (`meal`, `market` or `note`), `id`, `week_id`, `name`, `image_url` and `minutes` — so it still shows after the menu changes. `start` and `end` are computed with the options' timing rules, so a consumer never re-implements them. Read-only.

### `hellofresh.set_planned_meal`

Plan one course of a day's meal: `date`, `meal` (default `dinner`), `course` (default `main`), and **one** of `recipe_id` (a meal chosen in one of your boxes), `market_item_id` (a Market item bought in one), or `text` (a note such as "Pizza night"). A meal can be planned only as many times as it was ordered, a Market item as many times as it was bought, and pet food and donations not at all; the call fails with the reason otherwise. `week_id` names the box when the date alone is ambiguous — by default the box whose seven days include the date, then the most recent one before it. `start_time` moves that meal's start for that day (setting it back to the default time removes the override), on its own or together with a course. **Optionally returns a response**: the updated plan, as `get_meal_plan`.

```yaml
action: hellofresh.set_planned_meal
data:
  date: "2026-10-16"
  text: Pizza night
  start_time: "18:30"
```

### `hellofresh.clear_planned_meal`

Clear one `course` of a day's `meal`, or the whole meal when `course` is left out. **Optionally returns a response**: the updated plan.

## Maintenance

### `hellofresh.refresh_data`

refresh account data immediately, outside the normal polling interval

## Seamless downgrades

When you pick fewer meals than your plan has, say 2 on a 3-meal plan, HelloFresh saves that
week as a smaller box (a "seamless downgrade"), with every meal you picked.
`select_meals` and `select_market_items` report it in their `{"downgraded": true}` response,
which the [HelloFresh card](dashboard.md#your-box-the-box-bar-and-saving) uses to show a
dismissable notice on the week. No Home Assistant notification is raised, since the smaller box
follows from your own edit.

## Calling these without YAML

Every write service has an interactive equivalent, which is usually easier than composing a call
by hand:

| Instead of calling | Use |
|---|---|
| `select_meals`, `select_market_items` | The HelloFresh card's [Menu](dashboard.md#menu) and [Market](dashboard.md#market) (one box, one save) |
| `skip_week`, `unskip_week`, `reschedule_week` | **Skip** / **Change day** on any week in the HelloFresh card's [Overview](dashboard.md#overview) or [Menu](dashboard.md#menu) |
| `get_food_profile`, `set_food_profile` | The HelloFresh card's [Account › Food preferences](dashboard.md#account) |
| `change_plan`, `change_delivery_weekday` | The HelloFresh card's [Account › Plan settings](dashboard.md#account) |
| `apply_coupon` | **Coupon** in the HelloFresh card's [Account › Plan & billing](dashboard.md#account) |
| `skip_week` for the next editable week | The **Skip next selectable delivery week** switch |

Write actions (meal/Market selection, skip/unskip) use the website's verified endpoints first and
stop with a clear error rather than guessing. See [Current Scope](../README.md#current-scope).

## When a call fails

Every service reports a failure as an ordinary Home Assistant error with HelloFresh's reason.
Two failures also do more, because they do not pass by themselves:

- **HelloFresh rejected the sign-in.** Home Assistant asks you to sign in again
  (**Settings → Devices & services**).
- **HelloFresh has no endpoint for that action on your account.** A Repairs issue says that
  changes cannot be made from Home Assistant (unless **Show data-quality repair warnings** is
  off); it clears itself after the next change that works.

A timeout, an outage or a rate limit is only reported: try again later. Input that cannot work —
an unknown or unloaded account, a `delivery_interval` other than 1, `set_food_profile` with
nothing to change, a `change_week_servings` for a skipped or locked week or a box size the plan
doesn't offer — is refused before anything is sent to HelloFresh. The **Skip next selectable
delivery week** switch and the **Box size** and **Delivery day** selects follow the same rules.
