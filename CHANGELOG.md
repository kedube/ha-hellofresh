# Changelog

Notable changes for each tagged release. Versions correspond to git tags and to the
`version` field in `custom_components/hellofresh/manifest.json`. Add entries under
**Unreleased** as part of each change; the release workflow rotates that section into a
version heading and publishes it as the release's Highlights.

## Unreleased

## 4.31 — 2027-01-01
### New
- **Enter a coupon code from Home Assistant (#29).** The card's Account › Plan & billing has a
  **Coupon** field that says whether HelloFresh accepted the code, and the new
  `hellofresh.apply_coupon` service does the same for automations: it returns `accepted` and, for
  a refused code, the `reason`. A code HelloFresh doesn't know (`invalid_code`) is told apart from
  one it doesn't allow on your account right now (`not_allowed`), such as when you've reached your
  coupon limit for the month. HelloFresh keeps one coupon at a time, so an active one is only
  replaced when you confirm it in the card or set `replace: true`.

### Fixed
- **Weekly discounts with a coupon.** The weekly-discount lookup now names the subscription's
  active coupon and how many boxes it has discounted, as HelloFresh's website does. It always
  said there was none. Diagnostics leave the code out.

## 4.30 — 2026-12-09
### Sign-in and connection
- **Signing in tries harder where HelloFresh's bot protection steps in (#26).** Signing in with
  your email and password now loads HelloFresh's sign-in page first, as a browser does, so the
  requests after it carry that page's cookies. When Cloudflare challenges the anonymous
  "app token" request, the sign-in goes on without it, since HelloFresh doesn't need it to sign
  in: only a challenge on the sign-in itself stops it and pauses requests. A challenge on the
  page or the app token is logged, and so is a sign-in that succeeds past one.
- **A blocked sign-in can be finished with a token from your browser.** When bot protection
  blocks your email and password during setup, reauthentication or reconfiguring, you choose
  between trying again and pasting an access token from your browser. The token must be the
  same account's as the email you entered. It connects the entry at once, and your email and
  password are saved with it, so the integration signs in by itself when the token runs out.
  Before, setup only said to start over with the "Access token (advanced)" option, which keeps
  no password and asks for a new token every time one runs out.
- **Requests claim Chrome 151 instead of 150.** curl_cffi 0.16.3 sends Chrome 150's TLS and
  HTTP/2 fingerprint, and Chrome 151 sends exactly the same one, so the User-Agent and
  `sec-ch-ua` now name the newer release without contradicting the connection. Chrome 152 and
  later send a new TLS extension that only curl_cffi 0.17 can produce, and Home Assistant's pin
  of cffi 2.0.0 keeps curl_cffi 0.17 from installing, so the requirement stays at 0.16.3.

## 4.29 — 2026-12-01
### Your box and the card
- **A smaller box no longer raises a Home Assistant notification.** When you pick fewer meals
  than your plan has, say 2 on a 3-meal plan, HelloFresh saves that week as a smaller box with
  every meal you picked. The card still shows a notice on that week, now saying just that rather
  than that fewer items were saved than you picked, and `select_meals` / `select_market_items`
  still return `{"downgraded": true}`. No persistent notification is created and nothing is
  logged as a warning, since the change follows from your own edit. Such a save now offers Undo
  like any other, which it used to leave out, and the notice goes once the week is saved back to
  your plan's size, by Undo too.
- **With two subscriptions, a change reaches the box you made it on.** Two subscriptions have a
  box in the same week, under the same week id, and every change to a week went to the first
  subscription's box: skipping the second subscription's box skipped the first one's delivery.
  The card now sends each change with its box's subscription, and `select_meals`,
  `select_market_items`, `preview_meal_price`, `change_week_servings`, `skip_week`,
  `unskip_week` and `reschedule_week` take an optional `subscription_id`.
- **Changing the number of people back right away is saved.** HelloFresh's read can show the old
  box for a moment after a change, so changing 2 people to 4 and straight back to 2 answered
  "already 2" and left the box for 4. A meal change made in that moment put the old number of
  people back too. The box just written now counts over a read that doesn't show it yet, and
  only until a read does: a box changed in the HelloFresh app after that is kept.
- **One meal at 2 can be saved as a box.** A meal at 2 fills two of the box's meals, as
  HelloFresh counts it, so one meal doubled is the smallest box. The card counted distinct meals
  and refused to save or undo it; its "2 of 3 meals" line and resize notes now count the same
  way.
- **A Market save never drops a meal.** A chosen meal HelloFresh gave without its course index
  was left out of a Market-only save, which removed it and made the box smaller. The save is
  refused instead.
- **More than one box on one account: a switcher in the header.** With two or more
  subscriptions to switch between, the card names each box by its plan and size and shows one
  at a time, as HelloFresh's apps do. It counts them the way the apps do: no seasonal box, nothing
  cancelled or blocked, and a delivery coming. A seasonal box shows with whichever box is shown,
  and is known by its tag or by a name like the apps' seasonal boxes (`seasonal-…`,
  `thanksgiving-…`). The next delivery, its billed total and the weekly discount are the shown
  box's own. It opens on the main box; your choice is kept in the browser, and the other
  HelloFresh cards on the page follow it, except one holding unsaved changes, which keeps its
  box and the changes. `subscription_id` in a card's YAML pins it to one box. For a box other
  than the main one, Plan settings says to change its size and delivery day at HelloFresh, since
  the select entities change the main box. `get_weeks`, `get_account_summary` and
  `get_delivery_options` take an optional `subscription_id`.
- **Two Market add-ons without a recipe id stay apart.** Both took their group's code as their
  id, so choosing the second ordered the first. One without a recipe id is now keyed by its own
  index. Planning a meal with the old id, as an automation written before might, still finds the
  add-on.

### Your data
- **The main subscription is the one HelloFresh's apps would show.** The first subscription
  HelloFresh listed was taken as the main one, so a seasonal box listed first became what the
  sensors, the skip switch and the plan selects followed. A Thanksgiving or Christmas box is a
  subscription of its own. A cancelled plan listed first did the same. The main subscription is
  now a meal kit that isn't cancelled.
- **A payment's date is the day where you are.** HelloFresh stamps a charge in its own time
  zone, and its date was read there, so a charge near midnight could show on the neighbouring
  day.
- **A delivery seen while a change is saved still shows.** When the delivery-day check marked a
  box delivered while a change was being saved, the last delivery and tracked box could stay as
  they were until the next update.

### Home Assistant
- **The delivery events entity goes unavailable with the rest.** When updates failed, every
  other entity became unavailable while it stayed available.
- **A call that can't work as asked is reported as a mistake in the call.** An unknown week,
  fewer than 2 meals, an unknown recipe or Market item, a quantity over an item's limit, a
  missing delivery option or plan, an unknown subscription or a malformed menu filter is now a
  validation error, as an unknown number of people already was, instead of a general error.
- **A subscription id can be written as a number.** Unquoted in YAML, `subscription_id` is a
  number, which the services refused. It is now taken as the same id.

## 4.28 — 2026-11-22
### Sign-in and connection
- **Signing in works when Home Assistant has loaded an older curl_cffi.** Home Assistant keeps
  one copy of curl_cffi for every integration, so another integration can leave one older than
  HelloFresh asks for (0.16.3). Every sign-in, token refresh and update then failed before
  anything was sent, logged as `transport error: ClientError (AttributeError)`. Requests are
  now sent with the curl_cffi that is loaded, without Chrome's header order, and a warning
  names its version.

## 4.27 — 2026-11-16
### Your box and the card
- **Lowering a doubled meal to one is saved.** The card left out every meal at one when it
  saved, and a meal left out keeps the count it has in the box, so lowering a doubled meal, or
  undoing a doubling, saved it doubled again. The card now sends every count, and the price
  preview prices a meal left out the way the save does.
- **Saving keeps the box HelloFresh has now.** A save took the box's size from the last update,
  so a change of people or meals made in the HelloFresh app since then, or a resize just
  before, was written back over, and the save could replace your meals with the box's default
  picks. The week's box is read from HelloFresh first.
- **A Market add-on is ordered as picked.** An add-on sharing its group's code with the one
  listed before it ordered that one instead. A code that names several add-ons is now refused,
  as is an item given twice.
- **A week changed to more or fewer people is priced for them,** not for the plan's number.

### Sign-in and connection
- **A pasted token's refresh token is checked during setup.** One HelloFresh had already used
  up was stored anyway, and Home Assistant asked you to sign in again within minutes; it is now
  refused at once. Trying the same token again after a failed attempt uses the token it was
  renewed to, instead of the spent one.

### Home Assistant
- **A HelloFresh outage on one read no longer empties your weeks.** A server error or timeout
  while reading your deliveries made a successful update with no weeks: every week vanished
  until the next update, and a box delivered meanwhile was never announced. The last good data
  is kept now.
- **Skips made in Home Assistant fire `week_skipped` and `week_unskipped` again.** Since 4.26 a
  skip from the switch, an action or the card fired nothing; only one seen by an update did.
- **A change saved during an update is no longer undone by it.** The update put back what it
  had read before the change, and when it ran past the refresh cooldown nothing read your
  account again until the next scheduled update.
- **An update HelloFresh answered without your account stays out of view.** The next change,
  such as a favourite, published that empty account on every entity.
- **The delivery-day watch follows a delayed or early box** on the day it now comes, so
  `box_shipped` and `box_delivered` are not hours late.
- **Prep lists** are for the number of people the week's box is for, list a doubled meal's
  staples twice, and update when a meal is doubled.
- **`set_planned_meal` plans the same meal from two subscriptions' boxes in one week.** The
  second box's copy counted as already planned.
- **Changing your box and an update no longer cancel each other.** When an automation was
  stopped or restarted in the middle of a change to your box, an update running at the same
  moment could fail with it and leave the HelloFresh entities unavailable until the next update.
  The other way round, an update stopped by a HelloFresh rate limit could cancel a change to
  your box instead of reporting why it failed.
- **`get_food_profile` and `get_favorites` stop their other requests when one fails,** instead
  of leaving them running after the action has already failed.

### Your data
- **A box moved in New Zealand shows its new day,** not the day after.
- **A malformed price or week status no longer fails every update;** only that price or week
  is left out.

## 4.26 — 2026-11-15
### New
- **Undo.** After you save your box, skip or unskip a week, move a week's delivery day, change
  a week's number of people, or change your plan's box size or delivery day, the confirmation
  offers **Undo** for about ten seconds (as long as that week's meal deadline hasn't passed).
- **Change one week's number of people.** The Menu shows how many people each week you can still
  change is for, with **Change** to switch just that week's box to another size HelloFresh
  offers, with its price and a confirmation. Also available as the new
  `hellofresh.change_week_servings` action. HelloFresh's website hasn't been seen using the
  request it relies on, so it is marked experimental: if HelloFresh refuses it, the action says
  so.
- **Payment problems.** A new **Payment problem** binary sensor and a repair tell you when
  HelloFresh couldn't collect a payment for a box, and the Overview and Account show a warning
  with the box, the amount and a link to update your payment details on HelloFresh.
- **Credit and rewards.** New **HelloFresh Cash**, **Bonus credit** and **Boxes until a free
  box** sensors, also shown in the Account tab.
- **Delayed or early boxes.** A box HelloFresh delayed or moved earlier says when it now arrives,
  on the Overview, its week and the Menu, and the event entity fires `box_delayed` or
  `box_early`.
- **Meal deadline events.** The event entity fires `selection_deadline_approaching` a day before
  each week's meal deadline, and `selection_locked` now fires at the deadline itself instead of
  at the next update. Neither fires twice for a week, even across a restart.
- **Recipes: Load more.** Categories and searches page on past the first results, and the list
  says how many of how many recipes are shown. `hellofresh.get_catalog_recipes` takes an
  `offset` for the same.

### Your box and the card
- **Saving no longer undoes a change made elsewhere.** Saving meals and then Market add-ons, or
  saving after changing your box in the HelloFresh app or on another device, could put back
  what had just been changed, because each save rebuilt the rest of the box from data up to
  hours old. Each save now reads your box from HelloFresh first. If your saved box changed
  while you were editing, the card says so and offers **Keep mine** or **Use saved**.
- **Changes show at once.** A save, a skip, a new delivery day or a favourite now updates the
  entities and the card straight away, and the rest of the account is re-read in the
  background. Before, every change waited for a whole account update, and a second change made
  within a few seconds showed the state from before the first.
- **A doubled meal counts as two.** A 2-meal box with one doubled meal is complete (2/2) and no
  longer "needs a selection". Doubled meals and extra add-ons keep their quantities after the
  box arrives, so the Week tab still lets you plan the second portion, and saving meals without
  portion counts keeps a doubled meal doubled instead of shrinking the box.
- **"Ingredients to avoid" fails safe.** While HelloFresh's filter check was slow or down, the
  menu showed every meal, including the ones you asked to avoid. It now shows only the meals
  already in your box, with a note and a Retry button.
- **Box prices stay right.** The price no longer gets stuck on "Updating price…" (it says
  "Estimate unavailable" when HelloFresh can't price the box), box prices refresh within six
  hours and right after a change, and removing an extra shows what it takes off.
- **The card recovers by itself.** A dashboard opened while Home Assistant restarted showed
  "Couldn't load" for up to three hours. It now tries again after 15 seconds, a minute and five
  minutes, and at once when Home Assistant reconnects.
- **Keyboard and screen readers.** Focus stays where you are when you switch tabs, refresh,
  press + or −, or a price arrives. Dialogs no longer flicker as they update, keep Tab inside
  them and hand focus back to what opened them. The recipe sheet keeps your place. Tiles have a
  real button, the Account sections are tabs, and coloured dots have text labels.
- **Week tab.** A note typed with the keyboard is saved (it was dropped), Save can't go out
  twice, a save that fails halfway says what was kept, and times and "today" follow Home
  Assistant's time zone, not the phone's.
- **Recipes.** No "No recipes found" while a search is still running, picking a category during
  a load works, `recipes_limit` stays between 1 and 200, and typing no longer redraws the grid.
- **Lighter on data.** A Recipes-only or Account-only card no longer downloads every week's menu,
  cards on one page share their requests, and a save, skip or day change re-reads only its week.
- **Smaller fixes.** Food preferences send only what you changed and never record an unanswered
  household as 0 adults and 0 kids. A box size or delivery day change shows your choice while
  HelloFresh processes it and blocks a second change. Switching a card to another account
  starts clean. Sold-out options in the customize drawer can be picked, like sold-out meals. A
  delivered box no longer reads "Arriving today". A failed skip or pantry tick shows one error,
  not two. Plurals read correctly in partly translated languages. The visual editor can clear
  the title. Delivery photos load only over https, without sending a referrer.

### Sign-in and connection
- **A server error is no longer taken for a block.** A HelloFresh error page such as "502 Bad
  Gateway" was mistaken for bot protection and paused every HelloFresh request for up to an
  hour. Only a real block pauses requests now, and a block on one country's site no longer
  pauses accounts in other countries.
- **A refused password is not sent again.** Once HelloFresh refuses your password, or says it
  has expired, the integration stops sending it until you sign in again. It used to retry every
  15 minutes on delivery days, which risked locking your HelloFresh account. HelloFresh's "too
  many attempts" lock, including the wait it asks for, is now respected after a setup retry or a
  reload too.
- **Fewer sign-in renewals.** The sign-in is renewed only while it is being used: about 16 times
  a day at the default refresh interval, down from 64–96, each of which rewrote Home
  Assistant's configuration file. A renewal is no longer lost if the integration reloads in
  the middle of it.
- **Setup, reauthentication and reconfigure.** An account without a HelloFresh subscription is
  now reported as that, not as "Invalid authentication". Reconfigure can change the country.
  Reauthentication and reconfigure refuse details for a different HelloFresh account, and
  reconfiguring with a pasted token replaces the old tokens instead of keeping a stale one.
- **Sign-in requests never follow redirects,** so your password or token can't be sent anywhere
  else.
- **Live tracking (Netherlands and Germany)** sends fewer duplicate requests, no longer fills the
  log when the tracker answers with a page instead of data, and keeps its tracking token out of
  the log.

### Home Assistant
- **Reloading no longer gets stuck in "Unload failed"** when prep lists are off and another to-do
  integration is installed.
- **A short HelloFresh outage no longer blanks your sensors.** A failed or rate-limited update
  replaced your data with an empty account for hours. The last good data is now kept, a start
  without network retries setup, and the recovery no longer fires a burst of "menu published"
  events. An expired sign-in noticed anywhere in an update asks you to sign in again.
- **The delivery calendar is on for the whole delivery day,** and skipped or paused weeks are no
  longer shown as deliveries.
- **Actions report failures properly.** A failure is a normal Home Assistant error, a rejected
  sign-in asks you to sign in again, and the "write actions unavailable" repair appears only
  when HelloFresh has no way to make the change, not after a timeout or for a week whose menu
  isn't out yet. `refresh_data` fails when the refresh does. `select_meals` names a recipe that
  isn't on the week's menu instead of trying unknown HelloFresh addresses, and skip, unskip and
  delivery-day changes use only the requests HelloFresh's own website uses.
  `change_delivery_weekday` refuses an interval it can't apply instead of ignoring it. The
  account field in every action is a picker.
- **New: `get_weeks` takes `include_recipes: false`** for a much smaller answer without the menus.
- **Voice answers** give dates and times in your time zone, say statuses in words, and no longer
  claim a refresh worked when it failed.
- **Prep lists** load in the background, re-read only the recipes that changed, and retry a
  recipe HelloFresh didn't answer for. With two subscriptions, each box in the same week gets
  its own list and its own check-offs.
- **The token "minutes remaining" sensor counts down** between updates.
- **Privacy.** Tracking links, voucher codes, card digits, driver and home locations, and other
  large attributes are no longer stored in Home Assistant's history. Delivery address, account
  ID and the payment-card sensor are now diagnostic entities.
- **Diagnostics downloads are about half the size:** each week's menu was written out twice.
  They also no longer include the ID of a wallet discount, which is tied to your account.
- **The delivery-day watch** stops for a box stuck "shipped" more than 3 days past its date, and
  pauses, asking you to sign in, when HelloFresh rejects the sign-in.
- **The meal plan** is no longer rewritten on every reload, and a mistake in a meal-plan action
  is reported as a validation error.

### Your data
- **Shipment sensors follow only a box with a tracking number or link,** so they no longer show
  "Running" for weeks that haven't shipped, and a box HelloFresh marks delivered too early stays
  "on the way" until the carrier confirms it.
- **Two subscriptions on one account.** One skipping a week no longer hides the other's box, and
  each keeps its own delivery history and tracking.
- **The plan sensor shows your plan's name** instead of your state. Past weeks no longer show a
  recipe tag as their delivery method or list Market add-ons as meals, and weeks where only
  add-ons were delivered appear in your delivery history.
- **A Market add-on paired with a meal keeps its own place in the cart,** and two add-ons paired
  with the same meal are both kept.
- **Next delivery total on delivery-day evenings.** In the Americas the next delivery's total
  disappeared every delivery-day evening, when the date in UTC had already moved on. Every
  "today" now uses Home Assistant's time zone.
- **A week resized for one delivery is no longer labelled with your plan.** The next week you can
  change took your plan's name, so a week cut to 2 meals on a 3-meal plan said "3 meals per week"
  on the card, in voice answers and in events.
- **A skipped week no longer counts as a delivery this week,** and when several weeks need meals
  picked, the one whose deadline comes first is shown.
- **Something HelloFresh sends that can't be read costs only that meal or week,** not the whole
  update, and only ordinary web links are passed on to attributes and actions.
- **Removing a favourite when HelloFresh's cookbook can't be reached reports an error** instead of
  silently doing nothing.
- **Fewer, smaller requests and less memory.** Delivery history, the recipe catalog, sold-out
  flags and spending reuse what was already downloaded, large responses are decoded without
  holding up Home Assistant, and each week keeps only the parts of its menu that are used.

### For contributors
- CI runs with a read-only token, enforces a coverage floor (90%), type-checks the integration
  with mypy, lints the card's JavaScript with ESLint, and runs the browser flows on Puppeteer 25. Dependabot also updates the browser
  tests' npm packages.
- The release workflow now gives every release a changelog section, written from the commit
  list when nothing was added under Unreleased (four releases had none).
- `hacs.json` declares Home Assistant 2025.8 as the minimum, the README says so, and a test
  keeps the documented service count right.
- Services live in `services.py` as one table. The 5,000-line `client.py` is split into typed
  modules by concern (`client_core.py`, `client_cart.py`, `client_menus.py`, …; CONTRIBUTING
  lists them), and the client reads every response through one helper that keeps sign-in
  failures, blocks and rate limits from being swallowed.
- Betas are numbered like `4.26.0b1`. Home Assistant and HACS rank `4.26b1` equal to `4.26`,
  so anyone on a beta spelled that way would never have been offered the release.

## 4.25 — 2026-11-03
- **A late or lost box no longer shows as delivered.** Once its delivery day had passed, the
  card called a box delivered by its date alone, even while the carrier had it delayed in
  transit and HelloFresh still had it as preparing. The date now stands in for delivery only
  when nothing live is left to say otherwise. While the carrier has a status, the carrier
  decides: a delayed box shows as on the way with its delay, and a damaged or lost one is not
  delivered.

## 4.24 — 2026-11-02
- **Percentage discounts read as a percentage.** A voucher such as "10% off your box" showed
  on the Next box discount sensor as £10.00, because the sensor always used your account's
  currency (issue #19). A percentage voucher now reads 10%, and a voucher for a fixed amount
  still shows as money.

## 4.23 — 2026-10-30
- **Ready for Home Assistant 2026.11 and 2026.12.** Saving options, reauthenticating or
  reconfiguring reloads the integration once instead of twice (Home Assistant rejects the
  double reload from 2026.12), the sidebar panel lets the theme's own panel background show
  through, and the card finds its account on Home Assistant 2026.8 and later, where a device
  has one `config_entry_id` instead of a list.

## 4.22 — 2026-10-20
- **Boxes don't show as delivered before they arrive.** On delivery day HelloFresh can mark a
  box delivered while the carrier still has it out for delivery, and the card then showed
  "Delivered" with the scheduled time (issue #18). The `box_delivered` event fired early too,
  and Last delivery day moved to that day. While the carrier says the box is still coming, it
  now shows as on the way, and it turns delivered when the carrier delivers it.

## 4.21 — 2026-10-17
- **Prices keep their currency.** When a delivery came without a currency of its own, the card
  showed its price in the wrong one. It now falls back to the plan's currency.

## 4.20 — 2026-10-16
- **Diagnostics leave out more personal information.** A downloaded diagnostics report now
  redacts personal details that could still appear inside the request log it includes.

## 4.19 — 2026-10-15
- **Meals in your box don't show as sold out.** A meal you'd already chosen could show "Sold
  out" in the Menu tab once it sold out, though HelloFresh keeps it for you and its website
  shows it as usual. Meals and Market add-ons in your saved box now look as usual, and ones you
  haven't chosen still show as sold out. A sold-out add-on you take out before saving can go
  back in, but no more can be added.

## 4.18 — 2026-10-14
- No user-facing changes (a re-release of 4.17).

## 4.17 — 2026-10-14
- **Week tiles keep their size.** Since 4.16 the week tiles at the top of the Menu, Market and
  Week tabs stretched to fill the row, so a wide window made them long and flat. They're back to
  their earlier width at any window size, all the same width. The row shows as many as fit, with
  a soft edge where more weeks wait, and the arrows turn that many at a time.
- **Diagnostics leave out your subscription number.** A diagnostics download listed your
  payment dates under your subscription's number, which the download's redaction missed because
  it hides values by name. The dates are now listed without it.

## 4.16 — 2026-10-14
- **Weekly discounts.** HelloFresh refused the weekly-discount lookup ("validation failed"), so
  the Next box discount sensor stayed unknown. The lookup was missing the plan, country and
  language that HelloFresh's website sends with it. It now sends them, and asks about every
  upcoming week, as the website does.
- **Older boxes show as delivered.** HelloFresh keeps a box's delivery details for about five
  weeks, and after that the card showed the week as "Locked". Like the website, a week whose
  delivery day has passed now reads as delivered, unless it was skipped, cancelled, late or still
  on its way.
- **A steadier week strip.** Choosing a week in the Menu, Market or Week tab made the row of
  weeks jump back to the oldest week and scroll all the way across again. Choosing a week you can
  see now leaves the row still. The row shows as many weeks as fit, up to seven, with your next box
  and the week before it in view, and its arrows turn a page of weeks at a time. Older weeks are
  still a swipe or an arrow away.
- **Browser tests wait longer for Chrome.** On the first CI run on GitHub's new Ubuntu image,
  Chrome didn't start within 30 seconds, so the browser tests failed before any test ran. Chrome
  now gets a minute, then one more try that logs its own output.

## 4.15 — 2026-10-14
- **No error after updating with Home Assistant open** ([#15](https://github.com/kedube/ha-hellofresh/issues/15)).
  Updating the integration and restarting Home Assistant while a browser tab had used the
  HelloFresh sidebar logged "the name "hellofresh-panel" has already been used with this
  registry". That tab now keeps the version it started with, without the error, until the page is
  reloaded. The card is guarded the same way, for a page that loads it from two addresses.
- **Fewer, larger releases.** Every change pushed to `main` used to go out as its own release,
  sometimes several a day. Releases are now published by hand, only from a commit that passed
  CI, so changes collect into one release.

## 4.14 — 2026-10-14
- **Exact box prices.** HelloFresh refused the exact price check for every week, so box totals
  still came from a rougher estimate without premium surcharges or Market extras, and the
  card's running price while you pick meals could fail. The integration sent your address's
  state in a form HelloFresh couldn't read; it now sends the state's code.
- **Favorite hearts.** Each refresh checked every recipe on every published menu, about 60
  requests, and HelloFresh refused a third of them, so some hearts were missing. The
  integration now reads your cookbook once (one request per 50 saved recipes) and marks
  favorites from it.
- **Weekly discounts.** HelloFresh refused the weekly-discount lookup ("validation failed"), so
  the Next box discount sensor stayed unknown. The lookup now leaves out weeks without a
  published menu, a deadline or a box. If HelloFresh still refuses it, a diagnostics download
  shows exactly what was sent.

## 4.13 — 2026-10-14
- **The HelloFresh card loads on iPads.** On an iPad the card and the sidebar panel could stop at
  "The HelloFresh card couldn't load", in Safari, Firefox and the Home Assistant app alike. All of
  them run Apple's WebKit, which could hand one part of the card to another before that part had
  finished loading. The card now loads its parts in order, and the sidebar panel waits until the
  card is ready.

## 4.12 — 2026-10-14
- **A new reference for HelloFresh's API.** [docs/hellofresh-api.md](docs/hellofresh-api.md)
  describes each endpoint, what it takes and what it returns, and what isn't known yet. It
  replaces `HELLOFRESH_API.md` and `ANDROID_APP_FINDINGS.md`.

## 4.11 — 2026-10-14
- **The plan's size says "people", as HelloFresh does.** The card called the number of people
  your plan is for "servings": **Servings** on the Account tab, box sizes such as "3 meals × 2
  servings", and a header that read just "3 meals for 2". It now says **Number of people** and
  "3 meals for 2 people" in every language, in HelloFresh's own words. A meal you double still
  shows as 2 servings, as on HelloFresh.
  - The **Box size** select's options read the same way. An automation that picks a box size by
    name needs the new wording, such as `3 meals for 2 people`.

## 4.10 — 2026-10-14
- **New: the Week tab — plan which day you'll make each meal.** The HelloFresh card has a **Week**
  tab after Recipes. It shows the seven days a box covers, from its delivery day: tap a day to
  give it a meal from the box, a Market item you bought that week, or a note such as "Pizza night".
  Each meal can be planned as many times as it's in the box, and what's left waits under **Not
  planned yet**. [The Week tab](docs/dashboard.md#week) has the details.
  - Dinner can add that week's Market **appetizer** and **dessert**. **Breakfast** and **lunch**
    appear in weeks where you bought Market breakfast or lunch items.
  - Every planned meal becomes a timed event on a new **Meals** calendar, and **Tonight's dinner**
    is a sensor for automations (today's breakfast and lunch sensors can be enabled). The Overview
    says what's for dinner tonight.
  - When the events start and how long they last are in the integration's options, under **Week
    tab**: dinner at 5:30 PM for 90 minutes by default, or the meal's HelloFresh cooking time plus
    extra time for eating and clean-up. A day's meal can also start at its own time.
  - The plan is kept in Home Assistant (nothing is sent to HelloFresh) and shared by every device.
    New services `get_meal_plan`, `set_planned_meal` and `clear_planned_meal` read and change it.
  - Dashboard cards with their own `views:` list show Week only once you add `week` to it.
- **Fixes from comparing the integration with HelloFresh's Android app.** HelloFresh's own app
  uses the same services, so reading it showed where the integration misread them.
  [docs/hellofresh-api.md](docs/hellofresh-api.md) describes the API.
  - **Skipped weeks are recognized as skipped.** HelloFresh marks a skipped week only as
    "paused", which the integration didn't read. The **Skip next selectable delivery week** switch
    showed off for a skipped week and couldn't unskip it, skipped weeks counted as upcoming
    deliveries, and the `week_skipped` and `week_unskipped` events never fired. The card was
    right all along.
  - **The integration signs in again when HelloFresh rejects a token renewal.** A renewal refused
    with HTTP 400 was treated as a passing problem, so the integration kept retrying the dead
    token for up to 60 days instead of signing in with your saved password.
  - **Clearer sign-in errors.** When your HelloFresh password has expired, setup now says so and
    points you to the instructions HelloFresh emailed, instead of "wrong password". When HelloFresh
    locks your account for a few minutes after too many sign-in attempts, setup says that, and the
    integration stops trying your password until the lock should be over, since each attempt can
    extend it.
  - **Doubled portions size the box correctly.** A meal at quantity 2 takes two of the box's
    meals, as on HelloFresh. The integration counted it once, so choosing a second portion on a
    full box asked for a box one size too small.
  - **Market items you get every week.** Their quantity for a week was read and written wrong:
    2 of an item you get 1 of every week showed as 3. Removing one for a single week now works
    the way HelloFresh's app does it.
  - **Exact box prices are used.** The exact price check never ran on real accounts, so box
    totals came from a rougher estimate. It now runs, includes your Market add-ons, and counts
    each portion. The plan price includes your active coupon.
  - **Weekly discounts.** A discount HelloFresh has applied to your next box now wins over one
    that is only available. Percentage discounts would have shown 100 times too large, and a
    discount spread over several boxes now shows each box's own amount.
  - **Holiday-shifted deliveries show their new date** in the calendar, the next order and the
    Week tab.
  - **Failed, cancelled or refunded charges are no longer counted as payments** in the last
    payment date, box totals or spending.
  - **Smaller fixes:**
    - Recipe calories show in every language.
    - A Mastercard reads "Mastercard", not "Mc".
    - The cookbook lists every bookmark when it also holds recipes you imported.
    - A meal sold out for you stays marked sold out.
    - A week whose box was changed for that week only keeps its box when you change meals.
    - Skipping still works when a week has no cutoff date.
    - No menu requests for weeks HelloFresh hasn't published yet. The two furthest weeks
      failed with "not found" on every refresh.
- **Translations use HelloFresh's own words.** Checked against HelloFresh's app in each language:
  - The **Market** tab is now **Markt** in German and Dutch, **Extras** in French, **Tilbehør**
    in Danish, **Tillbehör** in Swedish and **Tillegg** in Norwegian, as HelloFresh calls it there.
  - A skipped week is **pausiert**, **en pause** and **gepauzeerd** in German, French and Dutch,
    and the unskip buttons use HelloFresh's words in Dutch, Danish, Swedish and Norwegian.
  - The cookbook is the **Carnet de recettes** in French and the **Receptenboek** in Dutch, account
    credit is **kredit** or **kreditt** in Danish, Swedish and Norwegian, and a recipe's time is
    **Zubereitungszeit**, **temps de préparation** and **bereidingstijd**.
  - Swedish says **matkasse** throughout (no more "låda") and **dessert**.

## 4.08 — 2026-10-13
- **Veho deliveries no longer show "Package.Delivered".** Since late September, Veho's tracking
  feed sometimes reports a box's status as an internal code (`package.delivered`,
  `package.pickedUpFromVeho`) instead of the usual one. The integration now reads these as
  Delivered, Out for delivery and In transit. This fixes the Overview rows, the delivery details
  and the **Tracked shipment status** sensor, and the scan history no longer lists the same step
  twice. Out-for-delivery scans count as in progress again, so delivery-day polling and
  `box_shipped` events use them.

## 4.05 — 2026-10-08
- **Removed: the seven classic cards** (Meal planner, Market, Recipes, Food Profile, Schedule,
  Subscription and Cost), deprecated in 4.00. The HelloFresh card does everything they did: open
  **HelloFresh** in the sidebar, or put `type: custom:hellofresh-card` on a dashboard.
  [Moving from the classic cards](docs/dashboard.md#moving-from-the-classic-cards) shows where each
  feature went, and how to keep a single-purpose card (for example `views: [menu]`).
  - A dashboard that still has a classic card now shows an error in its place. A **Repairs** notice
    names the cards and the dashboards until they're replaced, even if you dismissed the
    deprecation notice.
  - The integration also deletes the classic cards' leftover dashboard resources, so browsers stop
    requesting files that no longer exist. In YAML mode, the log names the ones to remove from
    `resources:`.

## 4.04 — 2026-10-05
- **Successful sign-ins and token renewals no longer show up as warnings** ([#13](https://github.com/kedube/ha-hellofresh/issues/13)).
  With **Log authentication diagnostics** on (the default), every token renewal logged
  "HelloFresh authentication diagnostic: /gw/refresh returned HTTP 200" as a warning, several
  times an hour. Successful steps are now logged only at debug level. The option still adds
  Cloudflare details to failed sign-ins and renewals.

## 4.03 — 2026-10-02
- **Live delivery tracking now works in Germany** ([#12](https://github.com/kedube/ha-hellofresh/issues/12)).
  German boxes link to HelloFresh's own live tracker (`status.hellofresh.de`), the same one the
  Netherlands uses, so German accounts now get the live phase, ETA, stops-before-you and driver
  sensors, the live view in the HelloFresh card, and the delivery tracking refresh interval option.
- **The tracked shipment estimate no longer stays Unknown in the Netherlands and Germany.** It
  only read the carrier's estimate, which boxes delivered by HelloFresh's own vans don't have. It
  now falls back to the day of the live tracker's ETA while a delivery is live.

## 4.02 — 2026-10-01
- **Fixed the integration pausing itself as if it were bot-blocked.** 4.01 treated every
  HTML response as a Cloudflare block, including the website pages it loads on purpose. Opening
  All Recipes, or a poll that fell back to the public menu, logged "BLOCKED by bot protection
  (HTTP 200)" and paused every request — token renewal included — for all accounts, for 5
  minutes and up to an hour. Website pages now count as blocked only on a blocking status or
  Cloudflare's explicit challenge marker.
- **A brief token-renewal failure no longer fails the update.** When `/gw/refresh` answered
  with a server error or the connection dropped, the update failed even though the current
  access token still had time left. It now keeps using that token and retries renewal on the
  next timer tick.
- **One failed sign-in is no longer repeated by every pending request.** An update sends many
  requests at once; after a failed renewal each of them retried it in turn, which with a changed
  password meant a burst of password logins in a single update — the pattern that triggers rate
  limits and account lockouts. The failure is now shared for 60 seconds.
- **Setup signs in once.** Adding the integration, reauthenticating or reconfiguring with an
  email and password now keeps the tokens from the login that checked them, instead of logging
  in again seconds later (reauth also no longer retries the old, dead token first). A bot-protection
  block while checking a pasted token now says so, rather than "could not connect".
- **The public menu page now loads with Chrome's TLS fingerprint too.** It was the last request
  still sent from Python's own network stack, which a strict Cloudflare region rejects — and that
  block then paused the account's sign-in and data requests as well. It now loads the way Chrome
  loads a page: the same fingerprint as every other request, Chrome's page-load headers in
  Chrome's order, and the cookies the integration's other requests received.
- **Requests now carry exactly the headers Chrome sends for them, in Chrome's order.** Checked
  against a normal Chrome session's recording and against Chrome 154 itself:
  - The cache-busting `Cache-Control`/`Pragma` headers are gone; they came from a recording
    made with the browser's cache disabled, which a normal visit never sends.
  - `Origin` is only sent on requests that change something, never on reads.
  - Requests accept the same response types the website's own calls do: any type (`*/*`) for
    data and token renewal, and the sign-in page's own value for signing in, confirmed
    from a fresh recording of a real sign-in.
  - Every data request now carries the screen-size and request-tracing headers the website
    sends, which only sign-in requests had before.
  - Recipe pages and the catalog load like pages and the website's own data requests, not like
    API calls carrying your sign-in token.
  - Header order is copied from Chrome: sign-in, the most common data request and page loads
    match it exactly; other requests match its fixed beginning and end.
  - The sign-in priming request no longer claims to send a form.

  As a side effect, a recipe catalog address that went stale after a HelloFresh website update is
  now refreshed instead of falling back to the slower page every time until a restart.
- **Setup now says whether the email or the password was wrong.** When HelloFresh rejects a
  sign-in, setup (and reauthentication) asks HelloFresh whether the email has an account in the
  chosen country, the same check its own sign-in page makes, and says which it is. A wrong
  country choice now shows up as "no account with this email in the selected country". The
  wrong-password message also mentions that accounts using Google, Apple or Facebook sign-in may
  have no password. The check runs only after a rejected sign-in, never on a successful one.
- **A "not allowed" response no longer asks you to reauthenticate.** HTTP 403 on a token with
  time left means that request isn't permitted for the account, not that the sign-in expired. It
  used to spend a token renewal and then raise a reauthentication prompt.

## 4.01 — 2026-10-01
- **Backed off after bot-protection blocks.** Login, app-token, refresh, and data requests
  now share an event-loop-wide cooldown starting at 5 minutes and doubling to a 1-hour
  maximum after consecutive blocks. Successful authentication after the pause resets the delay.
- **Added authentication diagnostics, enabled by default.** The per-entry option logs login and token
  refresh HTTP results. Auth failure warnings can now include Cloudflare's challenge flag,
  error 1020 (firewall rule) or 1010 (browser signature block), and a validated Ray ID,
  without logging raw block pages.
- **Matched the captured `/gw/refresh` request more closely.** Refresh now sends
  `Accept: */*` and `Content-Type: text/plain;charset=UTF-8`; auth requests add viewport
  hints and fresh, consistent tracing IDs. `Accept-Language` follows the account locale.
  curl_cffi requests advertise and decode zstd through libcurl, while the aiohttp fallback
  keeps its decoder-safe encoding list.
- **Added a per-entry header-source option.** The default keeps the integration's ordered
  Chrome XHR headers; the experimental alternative lets curl_cffi add its built-in Chrome
  headers on login, refresh, and data calls while retaining API-required headers and
  correcting navigation fetch metadata to XHR values.
- **Isolated cookies and prevented duplicate writes.** Every entry now owns its aiohttp
  and curl_cffi cookie jars. A failed curl request is surfaced without replaying it through
  aiohttp, including POST and PATCH requests that may already have reached HelloFresh.
- **Hardened authentication responses and logs.** Unexpected JSON shapes now raise a
  controlled auth error; app-token timeouts stay nonfatal; auth logs retain only bounded
  machine error codes and never server-controlled messages that may echo credentials.
- **Stopped curl_cffi from adding page-navigation headers to API requests.** Login, refresh,
  and data XHRs now send only the integration's browser headers by default, with Chrome's XHR
  header order pinned explicitly. This removes the contradictory `Upgrade-Insecure-Requests`
  and `Sec-Fetch-User` headers in the default mode, including the access-token path.
- **Updated `curl_cffi` to 0.16.3** (from a 0.7.0 minimum), the library that gives the
  integration its Chrome TLS fingerprint to get past HelloFresh's Cloudflare protection, and
  **the request headers now claim the same Chrome as that fingerprint.** They had said Chrome
  138 since June while curl_cffi 0.16.3 impersonates Chrome 150, and inconsistencies like that
  are what bot protection scores against (issue #11). The User-Agent and `sec-ch-ua` now take
  their version from curl_cffi, so later curl_cffi updates keep them in step; `sec-ch-ua` lists
  its brands the way that Chrome version does; and `sec-ch-ua-platform-version`, which real
  Chrome doesn't send on these requests, is gone. Home Assistant keeps an already-installed
  `curl_cffi` that still meets the minimum, so raising it is what moves existing installs over.
- **Setup says when HelloFresh's bot protection blocked the sign-in** (issue #11). It showed
  "Could not connect"; it now explains that your email and password weren't checked, to try
  again in a few minutes, and if it keeps happening to add HelloFresh with the **Access token
  (advanced)** option instead. In all seven languages.

## 4.00 — 2026-10-01
- **New: the HelloFresh card — your whole account in one card.** `custom:hellofresh-card` brings
  the seven classic cards together the way hellofresh.com is organised, with tabs for
  **Overview**, **Menu**, **Market**, **Recipes** and **Account**:
  - **Overview** leads with the next box: its date, a live deadline countdown, the meals in it,
    a delivery tracker (Preparing → Shipped → Out for delivery → Delivered) with scan history and
    proof of delivery, and the pantry staples to buy before it arrives as a tickable checklist.
    Other weeks needing picks, the weeks coming up (as cards, or a month calendar whose day tiles
    wear each box's state) and recent deliveries follow; tap a delivery for its details — the
    carrier's delivery photo and signature when there is one, every tracking scan, what was in the
    box and what it cost.
  - **Menu and Market share one week strip and one box.** Build a week's meals and add-ons, watch
    a live price estimate in a sticky box bar (from HelloFresh's own price calculation), review
    what's new or removed, and save both with one tap. Unsaved changes survive switching tabs,
    weeks and background refreshes.
  - **One tile per dish, customized like on the website.** HelloFresh's menu has a separate meal
    for each version of a dish (2× protein, a protein or vegetable swap, "Added Bacon") — a
    week's ~460 meals are ~85 dishes. As on the website, each dish is one tile with a selector
    for its current choice, opening a drawer of every option with its ingredient photo and
    surcharge; a filter shows the option that fits when the dish itself doesn't (the Salmon
    version of a chicken dish under Seafood). Protein filters also ask HelloFresh's filter
    service, so a swap the menu leaves without a protein (a "2x Tofu" option) shows under Veggie
    as it does on the site.
  - The menu gains **search** and a **Favorites** highlight, meals can be edited in "In my box"
    view, and large menus load 100 tiles at a time.
  - **Account** holds plan & billing — now including the recurring **box size** and **delivery
    day** controls, behind a confirmation — food preferences, spending, and integration status.
  - It adapts to its width (phone, sections column or full-width panel), follows HA's dark mode,
    and can use your theme's accent colour (`accent: theme`). A single entry in `views` gives a
    focused card, e.g. just Recipes.

- **New: HelloFresh in the sidebar.** The integration adds a **HelloFresh** entry to Home
  Assistant's sidebar that opens the HelloFresh card full screen, so there's no dashboard to
  build. On a phone it runs edge to edge, with the usual button to open the sidebar. With more
  than one account, each gets its own entry, named after its integration entry. It's on by
  default; the new **Show HelloFresh in the sidebar** option removes it.
- **Removed: the example dashboards** (`dashboard/hellofresh.yaml` and the classic multi-view
  layout). The sidebar entry replaces them, and on a dashboard of your own the card is one line
  (see [Adding the card to a dashboard](docs/dashboard.md#adding-the-card-to-a-dashboard)). A
  dashboard you already made from one keeps working; if it uses the deprecated classic cards,
  **Repairs** says so. Its delivery-activity logbook view is replaced by each box's delivery
  details.
- **The HelloFresh card speaks your language.** Its text is now part of the integration's
  translations and follows the language in your Home Assistant profile: Danish, Dutch, French,
  German, Norwegian (Bokmål) and Swedish alongside English. Dates, times and prices follow the
  profile too (its language, number format and 12/24-hour clock). The Norwegian builds on
  @monsivar's translation of the classic cards (#10). A language without its own translation
  shows the card in English; menus, recipes and delivery windows come from HelloFresh in your
  account's own language, as before.
- **Deprecated: the seven classic cards** (Meal planner, Market, Recipes, Food Profile, Schedule,
  Subscription and Cost). The HelloFresh card does
  everything they do; they will be removed in a future release. They still work and still share
  filters and the selected week with the new card, but now say so: "(deprecated)" in the card
  picker, a **Deprecated** badge in the card's title linking to
  [Moving from the classic cards](docs/dashboard.md#moving-from-the-classic-cards), and one
  console warning. They now load only while a dashboard uses them (checked at startup and whenever
  a dashboard is saved), so everyone else stops downloading them with every dashboard, and a
  **Repairs** notice names the cards and dashboards still using them.
- **The README and `docs/dashboard.md` are rewritten around the HelloFresh card**, with new
  screenshots up front.
- **Links to a section of the sidebar panel.** The address follows the section you're on
  (`/hellofresh-app/menu`), so a reload or bookmark comes back to it, and a link — say, in a
  "pick your meals" notification — can open a section or even a week directly
  (`/hellofresh-app/menu/2026-W42`).
- The delivery calendar starts its weeks on your Home Assistant profile's first day of the week
  (Monday across most of Europe) instead of always on Sunday.
- Development: the card's browser tests (`tests/browser`) now live in the repository and run in
  CI; they also regenerate the README's screenshots (`npm run screenshots`).
- **New: live delivery tracking in the Netherlands** (issue #6). Where HelloFresh drives its own
  vans, its tracking page (`hftrack.nl`) is backed by a live service reporting the delivery
  phase, the driver's name and position, the stops left before yours and a minute-precision
  ETA — none of which the regular HelloFresh API has. For **Netherlands accounts only**, the
  integration now polls it on its own cadence (every 5 minutes while a delivery is live,
  adjustable with the new **Delivery tracking refresh interval** option; every 30 when idle) and
  adds four sensors — `delivery_tracking_phase` (the whole snapshot as attributes),
  `delivery_tracking_eta`, `delivery_tracking_stops_before` and `delivery_tracking_driver` (with
  the driver's `latitude`/`longitude`, so it plots on a map card) — plus the
  `hellofresh.get_delivery_tracking` service. The HelloFresh card's Overview shows it live with
  the next box. Belgium and Luxembourg likely qualify too but stay off until someone there
  confirms. (The standalone tracking card from the beta branch is folded into the HelloFresh
  card.)
- **`hellofresh.select_meals` accepts `market_quantities`** to set the week's Market add-ons in
  the same cart write as the meals. Saving meals and extras as two back-to-back writes could let
  the second one restore the first one's old selection (each rebuilds the cart from the last
  poll); one write can't. Omitting it keeps the current add-ons, as before.
- **`get_weeks` recipes describe a dish's customization options** the way the website's
  customization drawer does: `variation_order` (the option's place in the list),
  `variation_image_url` (its ingredient photo, moved off the retired CloudFront host, which
  answers every request with an error) and, on the base dish, `variation_default_title` ("No
  Change", "No Protein", "Ground Beef"). Also fixed: `variation_group` counted each dish's
  suggested Market add-ons as variants, so every dish looked like a variant set of itself and an
  option listed before its base could end up in a group of its own. It is now `null` for a dish
  without options.

## 3.07 — 2026-09-29
- **Fixed: the Norwegian translation never loaded** (#9). Home Assistant's code for Norwegian
  Bokmål is `nb`, but the translation shipped as `no.json`, so Home Assistant never read it and
  Norwegian users saw English. With your Home Assistant language set to Norsk Bokmål, the setup
  screens, entity names and services now appear in Norwegian. Entity IDs don't change, so
  automations keep working. The Norway country setting (`no`) is unchanged.

## 3.05 — 2026-09-28
- **Richer shipment tracking.** From the carrier tracking HelloFresh already provides:
  - **Finer status** — the carrier's current step alongside the coarse status, e.g. "In Transit ·
    Received at origin facility" instead of just "In Transit", in the Schedule card's next-box
    summary and timeline rows.
  - **Scan history** — a **History (N)** link on a shipped box's tracking line in the Schedule
    card opens every carrier scan, newest first ("Sep 28, 3:56 AM · Received at origin
    facility").
  - **Proof of delivery** — when the carrier provides a delivery photo or signer, the delivered
    box shows the photo (tap to open) and "Signed by …". Veho, HelloFresh's main US carrier,
    leaves both empty, so most boxes won't show one.

  `sensor.shipment_tracking_status` gains `status_detail`, `tracking_events`,
  `delivery_photo_urls` and `delivery_signed_by` attributes (also on each order in
  `get_weeks`). The sensor's state is unchanged, so existing automations keep working. The
  delivery photo and signer are redacted from diagnostics.

## 3.04 — 2026-09-28
- **Fixed: meal photos missing on some weeks.** When the integration falls back to HelloFresh's
  regional menu catalog, that source gives each meal's photo only as a path with no host, so
  those weeks showed no pictures; the host is now added. Recent delivered weeks read from the
  complaints endpoint now get photos too (it recently started including them). Every image
  field now follows one rule: never render a link to the retired CloudFront host.

## 3.03 — 2026-09-28
- **The full recipe view now shows everything HelloFresh's recipe page does.** In the recipe
  sheet (Recipes, Meal planner and Market cards):
  - each cooking step shows its **photo** as a thumbnail with its caption, any **cooking
    timers** as chips ("⏱ 15 min"), and HelloFresh's **bold ingredient names**;
  - **ingredients** show their photos and the allergens each one contains ("Contains Wheat,
    Soy");
  - the recipe's **badges** ("Protein Smart"), **description**, full **per-serving nutrition**
    table, and **recipe video** link (when there is one) appear alongside the printable PDF.

  `get_recipe_detail` returns the new data too: steps gain `paragraphs` (the instructions as
  plain `{text, bold}` runs; HelloFresh's HTML never reaches the card), `image_url`, `caption`
  and `timers` (`{name, seconds}`); ingredients gain `allergens`; the recipe gains `labels`.
- **Fixed: ingredient photos from `get_recipe_detail` were dead links.** They pointed at the
  retired CloudFront host (HTTP 502), like the recipe photo once did; they now use the working
  image host.

## 3.02 — 2026-09-23
- **Pantry prep lists are now optional.** A new **Create pantry prep lists** option in the
  integration's **Configure** dialog controls the two `todo.prep_list*` entities. It is **on by
  default**, so nothing changes unless you turn it off; disabling it removes both lists and
  skips the per-recipe ingredient lookups behind them, leaving every other entity untouched.
  Changing it reloads the integration, so the lists appear or disappear right away.

## 3.01 — 2026-09-23
- **Faster polls.** Three changes cut several seconds off every refresh, with no behavior
  change: the Chrome-impersonating transport now keeps **one pooled connection per event
  loop** instead of completing a fresh TCP+TLS handshake for every request (measured ~67 ms
  saved per call, ~2.4 s across a typical poll); the five independent account enrichments
  (payment dates, account credit, plan price, next-box breakdown, payment method) now run
  **concurrently** rather than one after another; and the cookbook "is this a favorite?"
  lookups, previously the last serialized network loop in the poll, are now **batched
  concurrently** (8 batches: ~800 ms → ~200 ms). Failure handling is unchanged — one endpoint
  failing still degrades only its own fields, and an auth failure still triggers reauth.
- **Internal cleanups.** The five copies of the `_menu_payload` block lookup collapse into one
  helper, the week-field block duplicated verbatim between the upcoming- and past-deliveries
  normalizers is now shared, and the service layer's coordinator-resolution logic moved to
  module level — removing six inline copies of the same "which account?" guard.

## 3.00 — 2026-09-21
- Meal planner: **"Sold out" ribbons now appear only on weeks you can still edit.** A locked
  week (selection deadline passed, box not yet delivered) could still show sold-out meals when
  its menu had been served by the catalog endpoint, which carries the flag natively. The
  integration now clears availability flags on every non-editable week and the card gates
  the ribbon on editability rather than on whether the week is in the past.

## 2.98 — 2026-09-05
- **Weekly discounts.** New monetary **`sensor.next_box_discount`**: the wallet promise
  HelloFresh will apply to the next box that ships ("$10 off premium meals"), with the voucher's
  target, expiry, one-time flag and every promise on the account as attributes — read from the
  same `customer-wallet` benefit-distribution call the deliveries page makes, which neither
  the cart-pricing split nor the subscription coupon ever reflected. Each week in `get_weeks`
  now carries its `benefits`; the schedule card badges those weeks and adds a **Voucher** row
  to the next-box summary, and the meal planner shows the label under the week title.
- **Realized discounts from the billing ledger.** Orders keep their `coupon_code` and
  `discount_amount` (the coupon lines HelloFresh actually took off), `sensor.next_box_total_price`
  gains a `billed_discount` attribute, and `get_spending` reports `discount` per week and month
  plus a running `total.discount` — the cost card shows the voucher taken off each box and a
  "saved with vouchers" total.
- **Docs:** the API reference's wallet note was wrong (it called benefit-distribution free-box
  credit machinery); it now documents the voucher system and the realized coupon lines.
- **Food profile card matches the HelloFresh page.** The protein list now follows the diet
  (seafood for pescatarian, meat-free proteins for vegetarian, the omnivore set otherwise —
  from the options catalog's `primaryProteinsGroups`), under the site's question for that
  diet, and switching to a diet with a different protein set starts it fully liked as the site
  does. The site's rules apply before Save: personal goals cap at three and at least one
  cooking style is required, with the reason shown inline. Sections HelloFresh's completion
  check still wants carry a **Tell us more** badge and open on first load. Every option is
  labelled as hellofresh.com labels it ("I eat everything", "GLP-1 friendly", "Soups or
  Stews", "Cook easier", …), cooking styles explain themselves on hover, household reads
  "Adults" / "Kids (under 12)", and two notices were added: the exclusions heads-up and a
  note that saved changes apply to future automatic selections only.

## 2.96 — 2026-09-05
- **Boxes land on the dashboard within minutes, not hours.** A delivery-day watch re-reads
  just the deliveries payload and the carrier lookup every 15 minutes on the day a box is due
  (and the day after, until the carrier confirms it) or while a shipment is on the road,
  independently of the multi-hour account poll. **Last delivery day**, **Tracked shipment
  date** and the shipment status sensors now follow the carrier promptly; on every other day
  the watch makes no request at all. The cadence is a new **Delivery-day watch interval**
  option (0–60 minutes, default 15; 0 turns the watch off).
- **New `event.delivery_events` entity** for automations: fires `box_shipped`,
  `box_delivered`, `delivery_failed`, `week_skipped`, `week_unskipped`, `selection_locked`
  and `menu_published` as the integration detects each transition (week id, delivery date
  and carrier details as attributes), so you no longer have to diff sensor states between
  polls. Only transitions fire — nothing replays after a restart.
- **New `binary_sensor.payment_method_expiring`** (Problem): on when HelloFresh reports the
  card on file as expiring or already expired — the same check the website runs, and the
  most common way a box silently fails to ship. Attributes carry the card type, brand, last
  four digits and expiry month; the billing address is never stored, and the digits are
  redacted from diagnostics exports.
- **New `select.box_size` and `select.delivery_day` entities**: change the recurring box
  size (meals × servings) and delivery day/slot from a dashboard, backed by the same writes
  as the `change_plan` / `change_delivery_weekday` services and HelloFresh's own option
  catalogs.
- **Meal planner card: Cuisine type, Dish type and Ingredients to avoid filters**, matching
  the HelloFresh website's filter panel. Menu recipes carry no allergen data and their tags
  don't match the site's cuisine/dish-type slugs, so these three groups are resolved through
  HelloFresh's own filter service via the new response-returning
  `hellofresh.get_menu_courses` service (one request per filter combination, cached), and
  each week now exposes the site's filter definitions as `menu_filters` in `get_weeks`.
- **Cards follow the delivery-day watch.** The schedule and subscription cards re-fetch on
  the watch cadence while a box is due or on the road (the `get_weeks` account payload and
  the account summary now carry `delivery_watch_interval_minutes` and
  `delivery_in_progress`), so a dashboard open on delivery day sees the box land within
  minutes instead of at the next multi-hour poll.
- **Subscription card**: a payment-method banner (amber when the card on file is expiring,
  red when expired, naming the card), a **Card on file** row ("Visa ending in 4242 · exp.
  May 2029"),
  and **Shipping** / **Discount** rows under the plan total. **Schedule card**: a
  **Discount** row in the next-box summary when one applies. The example dashboard gains a
  **Plan controls** entities card (box size, delivery day, payment check) and a **Delivery
  activity** logbook of the new event entity.
- **Price breakdowns as attributes**: `sensor.next_box_total_price` and
  `sensor.selected_plan_total_price` now carry a `price_breakdown` (subtotal, shipping,
  discount, tax, coupon) from `/gw/calculate` — figures the API always returned but the
  integration never surfaced.
- Docs: the API reference now documents the payments token-status endpoint, the
  server-side menu filter service, the delivery-day watch, and corrects the loyalty
  section (the `/gw/loyalty/*` endpoints exist but only return a finished pilot challenge),
  and records the payments-page calls (credit-application opt-in, benefit pass, communication
  preferences) that fire automatically on page load and are deliberately not exposed.

## 2.95 — 2026-09-04
- **Last delivery day now reports the day the box actually arrived** (#6). It was reporting
  the Monday of the ISO week for anyone whose box is delivered on another day: the delivery
  history endpoint carries no dates, so its weeks were stamped with the week's Monday, and that
  guess beat the real date. The sensor now follows the carrier's handover timestamp
  (`tracking.delivery_date`), converted to your Home Assistant timezone, so a box scheduled for
  Wednesday that lands Thursday reports Thursday. While a new box is in transit the sensor keeps
  the previous week's arrival until the carrier marks the new one delivered, and it reads
  **Unknown** instead of a scheduled date when no delivered box carries carrier tracking.
  **Tracked shipment date** now always refers to the same box, and the sensor's
  `last_delivery_week.delivery_date` attribute now carries the real scheduled day instead of
  the week's Monday placeholder.

## 2.93 — 2026-09-04
- Meal planner and market cards: the **+ Add** pill and the ± steppers are pinned to the
  bottom edge of each tile, so the selection controls line up across a row instead of
  landing at different heights under meals with longer descriptions or more chips. The
  planner's + Add pill is now filled (primary color, light text) and sits bottom-right.

## 2.92 — 2026-09-03
- **Dashboards load faster**: the card files are now served with browser caching enabled.
  The `?v=` version stamp already guarantees freshness (every upgrade registers a new
  URL), but caching was disabled, so browsers re-downloaded every card's JS on every
  dashboard load.
- **Prep-list check-offs survive a Home Assistant restart** (RestoreEntity), and now
  reliably travel with a week when a box lands and the weeks shift up — the tick set is
  shared between the two list entities instead of stranded per entity.
- One malformed week entry in a HelloFresh payload no longer fails the entire refresh:
  the bad week is dropped with a warning and every other week still lands.
- Recipe sheet: rapidly switching serving sizes can no longer show a stale response's
  amounts (per-request sequence guard).
- Sold-out overlay: reads the availability flags straight from the raw menus-service
  payload instead of running the full week normalizer per poll — same matching, a
  fraction of the work.
- Hardening: every dynamic id interpolated into an API path is percent-encoded, and the
  bearer token is no longer sent to HelloFresh's public website pages (catalog browse,
  build-id fetch) that never needed it.
- Housekeeping: platforms declare `PARALLEL_UPDATES`, the coordinator moved to HA's
  `entry.runtime_data`, and the cookbook-favorites and cart-pricing areas moved out of
  `client.py` into their own modules (no behavior change).
- **Privacy (logs)**: log lines and error messages no longer carry raw account
  identifiers or raw API response bodies. Request paths in errors and INFO logs now use
  the same `{id}` templating diagnostics already applied (subscription/plan/customer
  ids), and auth/login/write failures log a parsed error summary (`error=invalid_grant;
  error_description=…`) instead of a raw body slice — a rejected login body can echo the
  submitted email, and logs (unlike diagnostics exports) are not redacted before users
  attach them to GitHub issues. A full audit of every log call found no tokens,
  passwords, addresses, or emails logged anywhere; fingerprint-only token logging holds.
- Docs: corrected the `logo` card option (it works on every card, meal planner
  included), noted keyboard accessibility in the card reference, listed all six options
  in QUALITY_SCALE.md, mentioned both shared JS modules in the YAML-resources note, and
  added the `?v=` cache-bust to the example dashboard's YAML-mode instructions.
- Meal planner card: the recipe sheet now completes the "read it, then decide" flow — on
  editable weeks it carries a pinned footer with the same **+ Add** / **− N +** servings
  controls as the tiles, so you can add or resize a meal right from its ingredients and
  instructions. The footer drives the same pending selection as the grid (Save/Cancel as
  usual) and disappears on weeks you can't edit. Recipes and Market sheets are unchanged.
- **Privacy**: the cart-pricing debug trace's recorded request payloads are now redacted
  in diagnostics exports (`customerID`/`subscriptionID`/`planID` used a spelling missing
  from the redaction list), and the `api_base_url` diagnostic sensor no longer dumps the
  full serialized subscriptions (delivery address, payment descriptor, coupon code) into
  its recorder-stored attributes — it carries a capabilities summary and a subscription
  count instead.
- Meal planner, Market and Recipes cards: recipe tiles are now **keyboard-accessible** —
  tab to a tile and press Enter or Space to open its recipe (with a visible focus
  outline). Since the tile tap is the only way to open a recipe, it has to work without
  a pointer. The Schedule card's timeline rows (which drive the planner/market week sync)
  got the same treatment; every other control was already a real button.
- Subscription card: now registers in the dashboard card picker (`window.customCards`) —
  it was the only one of the seven cards missing, so "Add card" never offered it.
- Market card: fixed an item's price vanishing from its tile the moment its quantity was
  changed, when the item relies on the order's fallback currency (the in-place re-render
  dropped the fallback the full render passes).
- Meal planner card: skipping or unskipping a week now stays on that week after the
  resync instead of jumping back to the current week (saves already behaved this way).
- Meal planner card: **tapping a meal now opens its full recipe on every week** —
  ingredients, instructions, nutrition — matching the Market card. On editable weeks,
  selection moved off the tile onto an explicit **+ Add** pill (unselected meals) and the
  existing **− N +** servings stepper (**−** at one serving removes the meal), so reading
  a recipe can never accidentally change your box. The ⓘ button is gone — the whole tile
  is the recipe now.
- README: documented the **Show data-quality repair warnings** option (it was missing
  from the Options list) and aligned the Market card blurb with its renamed
  **Categories** filter bar.
- Docs: `docs/cards.md` is now **`docs/dashboard.md`** — it covers the dashboard's
  views, not just the packaged cards, including a new **Missing Ingredients view**
  section (the two prep-list to-do cards) with a screenshot. Also added a screenshot of
  the meal planner's full recipe view (ingredients and cooking instructions). All
  in-repo links updated; update any bookmarks pointing at the old path.
- Renamed the **Last delivery date** sensor's display name to **Last delivery day** (all
  languages): the value is the day your last box was *scheduled* for (HelloFresh's own
  `deliveryDate`), not the carrier's actual arrival — that's **Tracked shipment date**.
  Display-name only: the entity ID (`sensor.last_delivery_date`), dashboards, automations
  and recorded history are untouched. The entities doc now spells out the difference.
- Meal planner card: tiles now show the **total cooking time** after the calories
  (`53g protein · 780 kcal · 35 min`) — the same headline number the HelloFresh site
  shows on its tiles, and the number the Total Cooking Time filter matches.
- Meal planner card: dietary tile chips (Under 650 Calories, GLP-1 Support, …) are now
  styled as outlined pills — a deliberate second tier — so a solid-colored chip always
  means HelloFresh's own badge in its own colors (Premium Picks, Night Market Flavors,
  20 Min or Less, …) rather than looking like an inconsistency.
- Meal planner card: the **Highlights** chips (New / Bestsellers / Cooked Before) are now
  **single-select** like Total Cooking Time — they are mutually exclusive views of the
  menu (a meal can't be new *and* cooked before), so combining them only ever confused.
  Picking one replaces the other; tapping the active chip (or All) clears. A previously
  stored multi-selection keeps its first choice.
- **Fixed the meal planner's Total Cooking Time filter matching nothing.** Two stacked
  bugs: the weekly-menu payload sends times as ISO-8601 durations (`prepTime: "PT35M"`),
  which the week normalizer's integer coercion silently dropped — every menu recipe had
  no time data at all — and HelloFresh's field names are swapped (`prepTime` is the
  headline time the site shows; `totalTime` is the smaller hands-on number), so the
  filter now matches the headline time, exactly as the website's own filter does
  (HAR-verified by result counts). Times parse int-first then ISO, so payloads using
  plain minutes keep working.

## 2.91 — 2026-09-02
- Meal planner card: the filter bar is now a collapsible panel. Six chip groups flowing
  into one wrapped row had become confusing, so collapsed (the default) it shows a single
  "Filters · N active" row with each active selection as a removable ✕ chip, and expanded
  it lays out every group on its own aligned line (label column, wrapping chips). The
  expand/collapse state persists like the filters themselves.

## 2.90 — 2026-09-02
- Recipes card: the search field now searches the **whole ~10k-recipe catalog** across
  every category at once (previously it only filtered the loaded view). Backed by a newly
  verified recipes-service endpoint (`GET /gw/recipes/recipes/search`) exposed through
  `hellofresh.get_catalog_recipes`' new `search` field; debounced as you type, with
  stale-response guarding, and immune to the website build-id fragility of the browse
  catalog. The Cookbook view still filters your saved list locally.
- Meal planner card: filter bar aligned with the HelloFresh website's own filter panel —
  groups renamed to Categories (was Menu), Main Protein, Dietary Preference, and a new
  Total Cooking Time group (Under 15/20/30 Minutes, single-select as on the site) split
  out of Dietary. Dietary options now mirror the site's list exactly: Vegetarian and
  Organic Protein added, High Fiber renamed to Fiber Powered, Mediterranean removed
  (it is a cuisine on the site, not a dietary preference).
- Market card: renamed the filter bar's group label from "Section" to "Categories".

## 2.89 — 2026-09-02
- Meal planner card: two new filter groups — Highlights (New / Bestsellers / Cooked
  Before, combining as a union like the site's browse rows) and Menu (the website's own
  sections — This Week's Menu, Health Conscious, Family Menu, Your Top Recipes, … —
  single-select, from the newly parsed `categories` block in each week's menu payload).
- Meal planner card: tile dietary chips now share the filter bar's alias table, fixing
  GLP-1 chips silently vanishing after HelloFresh renamed the tag; menu badges
  (BESTSELLER, NEW, …) now render in HelloFresh's own per-badge colors (hex-gated in the
  integration and re-checked in the card).
- Market card: the internal "modularity" add-on shelf (dips, sides, dessert cups) is now
  labeled "Extras" instead of leaking its internal slug as a heading and filter chip.
- Meal planner card: added dietary filter chips matching HelloFresh's own menu categories
  — GLP-1 Support, Carb Conscious, High Protein, Under 650 Calories, Gluten-Free
  Friendly, Sodium Smart, Low Added Sugar, High Fiber, Mediterranean, and Under
  15/20/30 Minutes. Matched client-side against recipe tags under every HAR-observed
  spelling (GLP-1 alone ships as three different tags), with numeric fallbacks for the
  calorie/time categories; selected chips combine as constraints (AND, matching the menu
  payload's own MULTI-AND declaration), and chosen meals always stay visible.
- Docs: adjudicated the menu payload's `categories` block (the source of the website's
  new sectioned menu), the `filters` block (authoritative filter slugs and MULTI-AND/OR
  semantics), and the expanded `recipe.label` badge shape in HELLOFRESH_API.md.
- Market card: added a section filter bar (All / Appetizers / Breakfast / Desserts /
  Lunch / …) mirroring the meal planner's protein filter — chips built from the viewed
  week's own catalog sections, persisted across reloads, with cart items always visible.
- Recipes card: added a search field under the header that filters the loaded view
  (category, Cookbook, or Top rated) as you type, matching recipe names and headlines.
  Client-side only — HelloFresh exposes no catalog text-search endpoint.

## 2.88 — 2026-08-27
- Fixed the prep-list test suite failing from 2026-08-25 onward (16 CI failures, no
  runtime impact): the todo fixtures used fixed delivery-date literals that fell behind
  `_all_covered_weeks`' `delivery_date >= today` filter once the anchor date passed.
  Fixture dates are now anchored to the day the suite runs, the same convention
  `tests/test_entities.py` already used.

## 2.87 — 2026-08-24
- **Fixed `sensor.tracked_shipment_estimate` showing the wrong day.** The carrier reports its
  estimate as midnight *UTC* of the estimated day (`est_delivery_time: 2026-08-24T00:00:00Z`),
  but the entity was registered as a `TIMESTAMP`, so Home Assistant rendered it in the viewer's
  zone — a US-Eastern user saw **"Aug 23 @ 8:00 PM"** for a box the carrier estimated for
  **Aug 24**: the wrong day, and a time of day the carrier never promised. It is now a `DATE`
  entity reporting the estimated day, with the calendar day read in UTC (converting to local
  first would just relocate the same off-by-one). The result is now identical in every
  timezone — verified from Auckland to Honolulu — because HA serializes a `DATE` state as a
  bare ISO day with no viewer-side conversion. HelloFresh's own date fields were never
  affected: they use a scheduled **noon** anchor, which survives ±12h of shifting.
- Verified against a live out-for-delivery capture: `sensor.shipment_tracking_status` parses
  `out_for_delivery` correctly and humanizes to "Out for delivery". A status that lags the
  website is the **poll interval**, not a parse bug — the box flipped status at 17:55 UTC and
  the default `refresh_interval_minutes` is 180. Lower it, or call `hellofresh.refresh_data`,
  to tighten delivery-day tracking.

## 2.86 — 2026-08-21
- **Fixed blocking I/O on the event loop during setup** (HACS review). `frontend.py` checked for
  the card file with a synchronous `Path.is_file()` inside a coroutine, which stalls Home
  Assistant's event loop and trips its synchronous-I/O detection. The check now runs via
  `hass.async_add_executor_job`. Covered by tests that fail if the blocking call returns.

## 2.85 — 2026-08-21
- **Renamed the prep-list entities** to say which week they are for: **Prep List (current week)**
  and **Prep List (next week)**, replacing "Prep list" and "Prep list (following week)". Shown
  with the device name, these read as *HelloFresh (US) Prep List (current week)*. Translated in
  all six shipped locales. Entity IDs are pinned to a stable key and are **unchanged**
  (`todo.<prefix>_prep_list`, `todo.<prefix>_prep_list_week_2`), so dashboards and automations
  keep working.
- **Fixed the prep lists never combining quantities.** HelloFresh spells ingredient units as
  *name plus a parenthetical abbreviation* — `"tablespoon (tbsp)"`, `"teaspoon (tsp)"` — but the
  unit table matched only the bare `"tablespoon"` or `"tbsp"`. Every real unit therefore looked
  unrecognized, and no conversion ever ran: a list showed
  `Cooking Oil — 4 tablespoon (tbsp) + 3 teaspoon (tsp)` instead of
  `Cooking Oil — 5 tablespoon (tbsp)`. Units are now matched on either half of the compound
  spelling, so the compound, bare, and abbreviated forms are one unit. A side effect is that a
  unit whose abbreviation isn't in the table (`cup (c)`) still resolves via its name.
- The test fixtures in `tests/test_api.py` use the bare spelling, so they did not exercise the
  real format and every test passed while the feature was inert in production. The actual
  payload shape is now documented in
  [docs/hellofresh-api.md](docs/hellofresh-api.md#recipe), with
  regression tests using the live spelling.

## 2.79 — 2026-08-21
- **Added Prep lists (`todo.prep_list`, `todo.prep_list_week_2`).** New to-do entities listing
  the pantry staples that HelloFresh does **not** ship — salt, oil, butter, eggs — for the
  selected meals of your next two deliveries, so they can be on hand before each box arrives
  instead of being discovered mid-recipe. Add them to **To-do list** cards.
- It ships as **two entities**, one per delivery week — `todo.prep_list` for the box on its way
  and `todo.prep_list_week_2` for the one after it — so the dashboard gives each week its own
  card and heading. This is deliberate rather than one combined list: HA's to-do card renders a
  single entity, so two weeks in one entity could only ever be a flat list. Two entities give
  two real sections, each with its own totals, deadline, and check-offs.
- Amounts are added up *within* a week but never across weeks: each box is its own shopping
  trip, and merging both weeks' butter into one line would lose which trip it belongs to.
  Skipped weeks ship nothing and are passed over.
- **Quantities convert between units of the same family** where the conversion is exact, so
  `4 tablespoon (tbsp) + 3 teaspoon (tsp)` reads as **5 tablespoon (tbsp)** rather than two
  lines. HelloFresh spells units as *name plus parenthetical abbreviation*, so both halves are
  recognized (`tbsp`, `tbsp.`, `Tablespoon`, `tablespoon (tbsp)` are all one unit), and a unit
  with no number counts as one of it (`teaspoon (tsp)` → `1 teaspoon (tsp)`), so it adds up
  instead of trailing behind as a bare word. Three guards keep this honest: conversion never
  crosses families (grams never become cups, millilitres never become teaspoons), the total is
  only combined when it lands on a fraction a cook can measure (`1 cup (c) + 1 teaspoon (tsp)`
  stays as two amounts instead of becoming an unmeasurable `1.02 cup`), and the result is always
  expressed in a unit the recipes actually used — never promoted into one that only exists in
  the conversion table. Unrecognized units still total up on their own, and amounts that aren't
  numbers (a range like `1-2`) are kept verbatim rather than guessed at.
- As a box arrives the weeks shift up — `prep_list` always means the next delivery. Check-offs
  are keyed to `(week, ingredient)` rather than to the slot, so a week carries everything
  already ticked with it when it becomes the current box.
- Each entity exposes `week_id` and `delivery_date` attributes, so a dashboard heading or
  automation can name the delivery a list belongs to.
- Each list is a *projection* of that week's selection, so items appear and vanish as meals are
  swapped; it advertises check-off only (no adding or deleting rows), since user-authored edits
  would fight every refresh. Every item is due on its own box's delivery date.
- The list refreshes on every coordinator poll. `CoordinatorEntity` sets `should_poll = False`
  and its `_handle_coordinator_update` is synchronous, so neither hook can await the per-recipe
  detail fetch; the callback is overridden to schedule the rebuild as a task instead.
- **Fixed a latent `shipped` bug this depends on.** `HelloFreshRecipeDetail` coerced a *missing*
  `shipped` key to `False`, making it indistinguishable from a genuine pantry staple. The field
  is now tri-state (`None` = unknown), and the prep list treats only an explicit `False` as
  "you supply this" — otherwise, in any region that omits the field, the entire box would have
  been listed as things to go out and buy.
- **Added a Reconfigure flow.** The integration's entry can now be corrected in place from
  Settings → Devices & Services → Configure without deleting and re-adding it. Credential
  entries re-collect email/password, token-only entries re-collect an `apiV2Auth` token, and
  either can also correct the **country** — previously fixed at setup, so a wrong choice meant
  starting over.
- Reconfigure refuses to repoint an entry at a *different* HelloFresh account (`account_mismatch`):
  the entities, history, and unique ID on disk belong to the original account, so a different one
  is a new integration entry rather than an edit to this one.
- All six shipped locales (de, fr, nl, da, no, sv) were translated alongside English.
- **Declared `"quality_scale": "custom"` in the manifest.** This is the accurate value for a
  custom integration: Home Assistant's loader reports every custom integration as `custom` at
  runtime regardless of the manifest, so a tiered claim would be silently ignored. `QUALITY_SCALE.md`
  now records that the Silver *rules* remain the engineering target even though the badge is
  reserved for integrations merged into core.

## 2.73 — 2026-08-20
- **Fixed past-week browsing in the Market card**, which showed only the last couple of weeks
  while My Menu correctly spanned the configured **Past delivery history (weeks)** window
  (default 26, selectable 1–104). The Market card now honors that same option.
- Root cause: a week's market items were only ever parsed from the browsable `addOns` catalog
  published on its menu, and HelloFresh only serves that menu for about the **Full menu history
  (weeks)** window (default 2). Past that point a week had no market data at all, and the card
  lists a past week only when it carries some, so older weeks silently vanished from the strip.
- The delivered-history endpoint separately reports the add-ons a shipped week actually came
  with, in a distinct lowercase `addons` field that the integration had never read. That field is
  now parsed into each past week's market items, so history reflects **what you ordered** instead
  of depending on a catalog that no longer exists. Verified against a live capture: the week of
  Jun 15 again shows *Pork & Shiitake Gyoza* and *Steelhead Trout*.
- Items keep their categories wherever category data still exists (within the Full menu history
  window). Beyond it, delivered history records what was bought but not which Market shelf it came
  from, so those weeks render as a single ordered list — no invented headings — matching how My
  Menu presents an older week.
- Past weeks are unaffected in My Menu: purchased add-ons are recognized and kept out of the meal
  list even when no catalog survives, so they can't appear as delivered meals.
- Current and future weeks are untouched — a live week keeps its full browsable catalog and stays
  editable.
- **Past-delivery pagination now scales with the configured history window.** The page cap was a
  fixed 20, which stopped roughly 80 weeks back, so a history setting near the 104-week maximum
  silently lost its oldest weeks. It is now derived from the option.
- **HelloFresh is now listed for all 16 supported countries in HACS.** `hacs.json` advertised only
  6 (AU, CA, DE, GB, NL, US), so users in Austria, Belgium, Switzerland, Denmark, France, Ireland,
  Luxembourg, Norway, New Zealand and Sweden could not discover the integration in the HACS store
  even though it works in their market — including every country whose translations shipped in
  2.70. The UK is published as `GB`, its ISO code, rather than the `uk` config key.
- **CI now checks the Lovelace cards.** The ~8k lines of card JavaScript had no automated checks
  at all, which is how the past-week browsing regression reached users: every job in CI was
  Python-only. Two new gates run on each push — a syntax check over all 9 cards, and behavioural
  tests for the week-selection logic that require the Market and My Menu cards to expose the
  **same** past weeks. That parity test fails against the old code, reproducing the reported
  symptom exactly.
- **Documentation** — the README's history option now uses its real UI label (**Past delivery
  history (weeks)**, previously written as "Weeks of past history to load", which could not be
  found in the options dialog); the Market card section documents how far back it browses, where
  past-week data comes from, and why older weeks show no categories or prices; CONTRIBUTING gains
  a "Running the CI checks locally" section; and the API reference documents the `addons` history
  field alongside a comparison table against the similarly-named `addOns` catalog.
- **README restructured for browsability** — it had grown to 581 lines, with the seven card
  references (204 lines) and the service list sitting in the middle of the page everyone scrolls
  through. Those are now [`docs/dashboard.md`](docs/dashboard.md) and [`docs/services.md`](docs/services.md),
  leaving the README as the narrative path: install → configure → what you get → troubleshoot.
  **581 → 408 lines**, with no content lost.
- Card options shared by every card (`title`, `config_entry_id`, `logo`, `image_width`) were
  repeated in all seven YAML examples — `config_entry_id` was explained seven times. They now live
  in one **Common options** table, so each card's example is just its `type` plus anything genuinely
  card-specific.
- Services are grouped by purpose (meals and Market, delivery schedule, plan and account, food
  profile, recipes and favorites) with one heading each, so a service is linkable and findable
  instead of buried in a 24-item bullet list.
- The densest bullets were split into sub-lists — the Schedule card's timeline entry was a single
  242-word sentence; nothing now exceeds 140 words.
- `HELLOFRESH_API.md` moved to `docs/HELLOFRESH_API.md`. At 157 KB it was
  the largest file in the repo root and is contributor reference rather than user documentation, so
  it now sits with the other reference docs. `CHANGELOG.md`, `CONTRIBUTING.md` and `QUALITY_SCALE.md`
  stay at the root: the release workflow reads `CHANGELOG.md` by path, and GitHub only links
  contributing guidelines from the root or `.github/`.
- **New consistency tests** pin metadata that is edited by hand and drifts silently: the HACS
  country list against the supported countries, `strings.json` against `en.json`, all six shipped
  locales against the English keys, `services.yaml` against the actually-registered services, and
  every card named in `frontend.py` against the files on disk.

## 2.70 — 2026-08-18
- **Fixed `sensor.tracked_shipment_date` reading Unknown for a box the web UI showed as
  delivered.** The sensor resolves the most recent delivered week via `last_delivery_week`, which
  prefers the past-deliveries history endpoint — but that endpoint reports no carrier timestamp.
  Only the ranged deliveries payload carries `tracking.delivery_date`, so the winning week had
  `delivered_at` unset even though the same week's account entry knew exactly when the box
  arrived. The real arrival time is now back-filled from the matching account week.
- The back-fill matches on week id and requires subscription ids to agree when both sides carry
  one: with two subscriptions the same ISO week is two different boxes, so an unguarded match
  would stamp another subscription's arrival time onto this one.
- **Schedule card now shows when each delivered box arrived**, on the same meta line that already
  carried carrier and tracking number: `Delivered Aug 17, 6:53 PM · OnTrac · D100… · Order 123…`.
  Rendered in the viewer's timezone from the week's `delivered_at` offset, so a late-evening
  handover keeps its local day rather than jumping forward with UTC.
- Upcoming weeks are unaffected — only delivered weeks carry a carrier timestamp, so those rows
  render exactly as before.
- **Added translations for six languages: German, Dutch, French, Danish, Norwegian (Bokmål) and
  Swedish**, covering all 257 strings (entities, services, config/options flows and repair issues).
  Between them these cover 14 of the 16 supported markets; `us`/`uk`/`ca`/`au`/`nz`/`ie` already
  use `en.json`.
- Product terminology was taken from the live regional HelloFresh sites rather than translated
  generically, so the entity names match what the customer sees on their own HelloFresh website:
  **Kochbox** (de/at/ch), **Maaltijdbox** (nl/be), **Box Repas** (fr), **måltidskasse** (dk),
  **matkasse** (no), **matkasse/matkassar** (se). Dutch keeps the English loanword "deadline",
  which is what hellofresh.nl itself uses.
- Note on the browser walkthrough in the token setup step: the prose is translated, but the
  devtools menu labels it names (**Application**, **Storage**, **Cookies**) are localized by the
  browser itself and vary by vendor and version — treat those as best-effort and report
  corrections.

## 2.69 — 2026-08-18
- **New sensor: `sensor.tracked_shipment_date`** — when the most recent box **actually arrived**,
  as a `TIMESTAMP` entity. Sourced from the delivered week's carrier handover timestamp
  (`tracking.delivery_date`), which the integration already parsed into `HelloFreshWeek.delivered_at`
  but had never exposed as an entity.
- Note this is a third, distinct delivery time — the area has three similarly-named values, and they
  disagree on purpose: `last_delivery_date` is the **scheduled** day (a noon anchor),
  `tracked_shipment_estimate` is the carrier's **estimate**, and the new sensor is the **actual**
  arrival. A box handed over at 22:53 ET is already the next day in UTC.
- Gated on delivery: before a box arrives the same field holds a scheduled placeholder, so the
  sensor stays unknown rather than claiming an arrival that has not happened. It never falls back to
  the scheduled date, which would misreport a booking as a delivery.
- **New sensor: `sensor.tracked_shipment_estimate`** — the carrier's own estimated delivery time
  for the box currently in transit, as a `TIMESTAMP` entity.
- Worth knowing which field this is: the `estimated_delivery_time` on the week's `tracking` node is
  **not** usable — re-measured across all 17 captures, it is byte-identical to `delivery_date` in
  all **69** samples carrying both, and never appears without it. The sensor instead reads
  `est_delivery_time` from the SCM tracking lookup's status history, which is a different field
  from a different endpoint and carries a genuinely independent value.
- The estimate is **date precision**: the carrier reports midnight of the estimated day, where
  HelloFresh's `delivery_date` is a scheduled noon anchor — `2026-08-17T00:00:00Z` vs
  `2026-08-17T12:00:00Z` on the same box. So it answers "which day does the carrier now think this
  arrives?", not "which day was it booked for". Values are tz-aware, as `TIMESTAMP` requires.
- Absent estimates read as unknown rather than silently falling back to the scheduled date, and a
  later poll whose box omits the field does not clear an already-resolved value.

## 2.68 — 2026-08-18
- **Reworked the documentation.** `HELLOFRESH_API.md` read like an investigation log rather than a
  reference: a 635-line "Endpoint Matrix" held 20 unrelated subsections, and an "Evidence Gaps"
  section was organized around which HAR capture revealed what. Read endpoints are now split into
  four purpose-based sections (account/deliveries, catalogs/recipes, pricing, menus), the
  capture-organized material is reorganized as "Endpoints not implemented" (grouped by *why*), and a
  Contents table was added.
- Removed all real account data from `HELLOFRESH_API.md` — address, postcode, customer and
  subscription IDs, order number, and tracking codes are now consistent fake values. Removed all
  HAR/capture references, keeping the verified-vs-inferred distinction they carried.
- Corrected the API reference's weekday-change section, which still documented the superseded
  `POST …/changePlanDeliveryDetails` as the primary endpoint and marked it "HAR-verified"; added
  sections for the plan-change and food-profile endpoints, which backed shipped services but were
  undocumented.
- Tightened `README.md`: rewrote "Current Scope" from 21 bullets of implementation narrative into
  four short paragraphs plus a **Known limitations** list, documented the two previously missing
  services (`get_plan_options`, `change_plan`), fixed a stale card-version example, and removed
  implementation trivia from the user-facing card sections.
- Reordered the README's card sections to match the dashboard's actual render order (Recipes sits
  between Market and Food Profile, not last), along with the three other places that listed cards in
  sequence — including `dashboard/hellofresh.yaml`'s own header comment.
- **Audited every implemented write path against the captures; fixed three real defects.**
- `change_delivery_weekday` **swallowed `HelloFreshNotImplementedError`**. That type subclasses
  `HelloFreshError`, so the broad `except` driving the legacy fallback caught it — meaning when
  HelloFresh explicitly said an account cannot change its delivery weekday, the client retried a
  never-captured endpoint *and* suppressed the Repairs issue the service layer raises from that
  exact exception. The user saw a generic failure instead of "this account doesn't support write
  actions". Now re-raised alongside auth errors. Verified skip/unskip/one-off do not share the
  flaw.
- `get_plan_options` **crashed with `AttributeError` on a non-dict response body**. Every other
  read in the client type-guards the decoded payload before indexing it; this one did not, so an
  error envelope served as a bare list or string escaped as a Python error rather than something
  the service layer could report.
- `get_plan_options` **silently dropped a stringified price**. The isinstance check kept the raw
  value in `price_cents` while reporting `price` as `None`, so a plan would read as free. Prices
  are now coerced.
- Documented why `_sku_for_meal_count` has a floor but deliberately **no ceiling**: the
  `product_options` catalog is per-subscription and varies (capture 43 offers 2–6 meals, capture
  37 offers 1–12 for the same account), so a hardcoded upper bound would reject selections that
  are valid on other plans. Confirmed all in-range resizes land on SKUs that exist in the real
  catalog.
- **Confirmed the Rewards (loyalty) program is not yet callable, and found that two conflicting
  tier ladders ship side by side (HAR 44).** A capture of the `/achievements` page made **zero**
  authenticated requests — 52 requests to hellofresh.com, none with an `Authorization` header,
  despite the page holding a valid token — and no `/gw/` loyalty path appears anywhere in its
  760 KB payload. `/gw/configurations` carries `features.loyaltyProgram.enabled = false`.
- The unreleased scheme (`features.loyaltyBadges`: newbie 0, freshie 2, foodie 5, junior-cook 10,
  head-cook 25, master-cook 50) **contradicts** the live one (`loyalty.levels`: Apprentice 3,
  Sous Chef 10, Master Chef 20). Both key off box count, so both would read from
  `sensor.boxes_received`, but a 30-box account is "Master Chef" under one and "head-cook" under
  the other. No tier sensor was added: shipping either would mean guessing which scheme wins, and
  the flag says the new one is off.
- Noted for when it launches: the thresholds live in `GET /gw/configurations` (an endpoint the
  integration does not currently call), so the ladder can be read at runtime instead of hardcoded.

## 2.67 — 2026-08-18
- **New: change your box size from Home Assistant (HAR 43).** Capture 43 exposed the web app's
  "change plan" flow, which the integration did not implement at all. Two new services:
  `hellofresh.get_plan_options` lists every box you can switch to (2–6 meals × 2/3/4/6 servings,
  20 options, with prices), and `hellofresh.change_plan` switches to one via
  `PATCH /gw/api/plans/{planId}` → `204`. Verified against the capture, which switches
  3-meals/2-people → 3-meals/3-people and back, with the subscription SKU reflecting it on the
  next read. This is a recurring, billing-affecting change, deliberately kept separate from the
  per-week box resize that already happens during meal selection.
- Prices from the plan catalog are integer cents in the API (`6594`); the service returns both
  `price_cents` and a converted `price` (65.94), and sorts smallest box first — the API's own
  ordering starts at the largest and is not monotonic.
- Pinned a cross-endpoint inconsistency that would be easy to "clean up" wrongly: the plan PATCH
  sends uppercase `country=US`, while the delivery-weekday PATCH sends lowercase `country=us`.
  Both are exactly as captured.
- **Backfilled seven services that had no UI translations at all** — `get_account_summary`,
  `get_delivery_options`, `get_food_profile`, `get_plans`, `get_presets`, `get_spending` and
  `set_food_profile` were registered and documented in `services.yaml` but missing from
  `strings.json`/`en.json`, so Home Assistant rendered them as raw keys. Found by a new parity
  test that cross-checks service registrations against `services.yaml` and both translation files,
  including per-field coverage; this class of gap was previously invisible to the whole suite.
- Capture 43 re-confirms the capture-42 weekday change independently and shows zero response-shape
  drift against capture 40 across subscriptions, deliveries, menus, and profile.
- **Fixed the recurring delivery-weekday change: it was calling the wrong endpoint entirely
  (HAR 42).** `hellofresh.change_delivery_weekday` sent an inferred
  `POST /gw/api/plans/{planId}/changePlanDeliveryDetails` that appears in **none** of the 16
  retained captures. Capture 42 records the real web app making this change, and it uses
  `PATCH /gw/api/subscriptions/{id}` with a `{"subscription": {"id", "deliveryTime"}}` envelope.
  The service now sends the verified request; the old call is retained as a fallback only, since no
  capture proves the plans endpoint is dead. This supersedes the 2.66 note below, which documented
  the uncertainty rather than resolving it.
- Three details of that write are easy to get wrong and are now pinned by tests: the `country`
  param is lowercase `us` (every other endpoint sends uppercase); the request carries **no**
  `deliveryInterval`, so a non-default interval now logs a warning instead of being silently
  dropped; and the `200` response echoes the **pre-change** `deliveryTime` while a `GET` one second
  later already shows the new value — so the body is discarded rather than merged, which would
  otherwise revert the weekday in the UI until the next poll.
- **All evidence gaps are now closed.** Every endpoint the integration calls is backed by observed
  traffic. Retargeted the one pre-existing test that had pinned the inferred plans shape as though
  it were verified.

## 2.66 — 2026-08-18
- **Corrected a false verification claim.** `async_change_delivery_weekday`'s docstring said
  "HAR-verified", but the endpoint (`POST /gw/api/plans/{id}/changePlanDeliveryDetails`) appears in
  **none** of the 15 retained captures — the only observed `/gw/api/plans` traffic is `GET` reads.
  Re-audited every other `HAR-verified` claim in the source and the rest hold up. The docstring and
  the API reference now separate what is confirmed (`customerPlanId` is byte-identical to the id
  the plans path takes; `deliveryOption`/`deliveryInterval` are HelloFresh's own field names from
  the read payloads) from what is still guessed: the query params. The integration sends `country`
  only, while the sibling `/gw/api/subscriptions/*` writes send `country` **and** `locale` and the
  `/gw/api/plans` reads send neither — so the current choice matches no observed request and is the
  first thing to try if the call 400s.

## 2.65 — 2026-08-18
- **Closed the last major evidence gap: SCM shipment tracking is confirmed working (HAR 41).**
  `GET /gw/scm/tracking-ids/track/public-id/{public_id}` had never appeared in any capture, and
  since HelloFresh's delivery payload carries no carrier field at all, it was unclear whether
  `sensor.tracked_shipment_carrier` could ever populate. It can: the endpoint returns
  `{"boxes": [...]}` with a real `carrier` (`VEHO`), a carrier-hosted tracking URL, and a full
  status history (`pre_transit` → `in_transit` → `out_for_delivery` → `delivered`). Verified the
  whole chain end to end — the delivery payload's tracking link yields the public id that keys the
  request, the parser extracts all four fields, and the statuses render exactly as the README's
  "box on the way" automation expects.
- Added `Veho` to the carrier label map. It is the only carrier value observed in any capture, and
  the API shouts `VEHO` where the company brands itself `Veho`. Unmapped carriers still pass
  through unchanged rather than being guessed at.
- Corrected `docs/entities.md`, which (as of earlier today) said the carrier sensor was "often
  `None`" and steered automations away from it. It resolves whenever a box has published tracking.
- **Verified the two least-evidenced write paths against a fresh capture (HAR 40).** Skip/unskip
  had been confirmed only against a capture no longer on disk, and one-off reschedule had never
  been observed at all. Capture 40 exercises both — skip then unskip on one week, plus two
  reschedules — and the requests the integration builds match field for field, including the
  `source: "reschedule-delivery-feature"` literal that looks decorative. Both contracts are now
  pinned by tests using verbatim capture payloads.
- Documented that **both write endpoints return a stub week** that must not be adopted: every
  `allowedActions` flag comes back false/null, `cutoffDate` is null, and the reschedule response
  carries no status or delivery date at all. Merging any of it into state would leave the week
  looking permanently locked until the next poll. The client already discards these responses;
  there is now a regression test so a future "use the response we already have" optimization
  can't quietly break it.
- Recorded that `delivery_option` handles (e.g. `US-2-0800-2000`) come from the week's own
  `availableOneOffOptions` and are passed through unaltered rather than constructed.
- Capture 40 showed **zero response-shape drift** against captures 34–39 across every shared
  endpoint; capture 41 then closed the SCM tracking gap. The only remaining unobserved endpoint is
  the recurring delivery-weekday change
  (`POST /gw/api/plans/{id}/changePlanDeliveryDetails`).
- **Covered the two shipped platforms that had no tests at all.** `button.py` sat at 0% coverage
  and `intent.py` at 34% — both create user-facing surfaces (the refresh button, and the three
  voice/conversation intents), so a regression in either would have gone unnoticed by the entire
  suite. Now at 100% and 95%. The new tests pin the behaviours most likely to rot silently: the
  button dispatches on its description key rather than refreshing for any future button added to
  `BUTTONS`, and it goes through `async_request_refresh` so repeated presses stay debounced
  instead of fanning out concurrent polls; the next-delivery intent announces the *soonest* box
  across multiple accounts rather than whichever account was configured first, and the
  meal-selection intent survives a week with no `selection_deadline` instead of raising on the
  optional field.
- Added an **Evidence Gaps** section to the API reference: an audit of every endpoint the
  integration calls against every retained HAR capture, listing what no capture exercises and the
  exact UI action that would settle each one. (Skip/unskip and one-off reschedule were on that
  list and have since been closed by capture 40, above; the section now tracks only the SCM
  tracking lookup and the recurring delivery-weekday change.)
- Fixed a latent test-suite fault that produced teardown ERRORs depending on file ordering.
  `test_token_lifecycle_simulation.py` closed an event loop it had installed as the current one,
  and Home Assistant's autouse `verify_cleanup` fixture then hit
  `RuntimeError: Event loop is closed` while tearing down whichever module ran next. Present since
  the first commit; it only surfaced once a new test file happened to sort after it.
- Documented the **real shape of HelloFresh's shipment tracking payload**, surveyed across every
  HAR capture (59 non-null `tracking` nodes out of 409 weeks). A non-null node has exactly six
  keys and **no carrier field**, so `sensor.tracked_shipment_carrier` is often `None` by design
  rather than by fault — `docs/entities.md` previously implied it reliably reports `UPS`/`FedEx`.
  Also recorded that `tracking_id` is always empty (the usable value is `tracking_code`), that
  `tracking` is null for ~86% of weeks including delivered ones, and that
  `estimated_delivery_time` is byte-identical to `delivery_date` in all 45 samples that carry
  both — so it is deliberately not exposed as a separate entity. Added tests pinning the parser
  to verbatim capture payloads.
- Measured and documented the sold-out overlay's bandwidth cost: `/gw/menus-service/menus` returns
  **3.0–3.8 MB even when scoped to a single week**, so the advisory "Sold out" ribbon costs roughly
  3–7 MB per poll (~25–55 MB/day at the default interval). Narrowing the query further cannot help;
  the per-week floor is already over 3 MB.
- Surveyed API drift across all captures: 70 distinct `/gw/` paths, and only two additive changes
  over the whole period (`shippingAddress` on `/gw/calculate`, `mealsReady` on
  `/gw/my-deliveries/menu`) with **no removals or renames**. `mealsReady` is `true` in all 14
  observed responses, so what `false` means can't be inferred and nothing reads it — noted in the
  API reference so it reads as a deliberate omission rather than an oversight.

## 2.64 — 2026-08-17
- Fixed the **All Recipes** card showing a "Refine" row that duplicated its own filter list.
  Selecting "Top rated" fetches the root catalog page, whose child collections *are* the
  top-level categories, so they were offered a second time as sub-categories — pick "Top rated"
  and "Chinese Recipes" appeared in both rows. Only a real category has sub-categories to refine
  by, so the root listing now reports none.
- Fixed the per-serving meal price losing its currency formatting in the Meal planner. The card
  defined `_fmtPrice` **twice**; a class body can't hold two methods of the same name, so the
  later generic one silently replaced the per-serving one and Canadian/Australian users saw
  "CA$9.99"/"A$9.99" where "$9.99" was intended. The per-serving formatter is now named
  distinctly.
- **Extracted the shared card helpers into `hellofresh-shared.js`.** Escaping, URL safety, image
  resizing, local-date parsing, relative/absolute date formatting, status title-casing, money
  formatting, week editable/past state and the whole cross-card sync protocol had been
  hand-copied into up to seven card files. That duplication was the direct cause of most bugs
  fixed in 2.63 — each was one copy drifting from the others, with no error, just cards quietly
  disagreeing. There is now one definition of each.
- Added module-load smoke tests for all seven cards. `node --check` only *parses*, so it happily
  accepts a reference to an undefined variable — exactly the mistake made while migrating (a card
  whose version constant is `CARD_VERSION` got an import interpolating `MEAL_PLANNER_CARD_VERSION`).
  That parses fine and then throws `ReferenceError` in the browser, so the card silently fails to
  register and simply never appears. The new tests import each card as a real ES module and assert
  it registers its custom element.
- Added tests for the service dispatch layer (`__init__.py` 17% → 39%), covering account targeting
  for all 22 services: implicit single-account, explicit `config_entry_id`, unknown entry ids,
  no-account-loaded, refusal to guess between several accounts, and client errors surfacing as
  Home Assistant errors rather than vanishing.

## 2.63 — 2026-08-17
- Fixed the **Market card** treating locked and delivered weeks as editable. Its copy of the
  "can this week still be changed?" check omitted the `allowed_actions.mealSwap` test and returned
  true by default, so a week HelloFresh had closed — or one already delivered, which carries no
  `allowed_actions` at all — showed an "Editable" chip with live ± steppers, letting you build a
  cart the server would then reject. `HelloFreshWeek.is_editable` documents that the backend and
  all three cards stay in lockstep; the Market card was the only one out of step.
- Fixed delivery statuses rendering inconsistently between cards. HelloFresh sends
  SCREAMING_SNAKE (`DELIVERED`, `ON_THE_WAY`), and the Schedule card's title-caser was missing its
  `.toLowerCase()` — so the same week read "DELIVERED" there and "Delivered" in the Meal planner
  and Market cards. A missing status also rendered as the literal "Null" in two cards.
- Added parity tests that execute the real `_isEditable` and `_titleCase` from every card that has
  a copy and assert they agree, plus tests for the coordinator's token-refresh escalation (an
  unrecoverable auth failure must stop the refresh timer and start reauth; a transient one must do
  neither) — that path was the untested gap that let the history-endpoint auth bug hide.
- Fixed favoriting a recipe in the **Recipes card** never refreshing the Meal planner's hearts on
  a multi-account setup. The cross-card event was dispatched with an empty `detail`, and every
  listener drops an event whose `detail.accountKey || "default"` doesn't match its own key — so
  an empty detail didn't mean "all accounts", it meant "the single-account case only", and was
  silently discarded by any card configured with a `config_entry_id`. Nothing errored, which is
  why it went unnoticed.
- Added contract tests for the cross-card sync protocol (event names, the
  `hellofresh:selected-week:<accountKey>` storage key, and how `accountKey` is derived), asserted
  across all cards at once. The protocol is hand-copied into six card files and its correctness
  condition is exact agreement, so drift is now a test failure rather than silence.
- Fixed `image_width` doing **nothing** in the Meal planner and Market cards — the two cards that
  actually offer the option. Both carried a one-line copy of the image-resize helper that only
  rewrote a `/q_auto/` transform, but every image URL HelloFresh really serves is a
  `hellofresh_s3` form (`f_auto,fl_lossy,h_300,q_auto,w_450/hellofresh_s3/…`), which it returned
  untouched. So each tile downloaded the full-size hero JPEG (~1.7 MB) on a grid showing dozens,
  while the setting looked like it was working. The full implementation already existed in the
  Recipes card and the shared module; all four copies are now pinned to identical behaviour by
  test, so the next edit can't fix one and miss the others.
- Fixed the **Subscription card** showing stale data for up to 3 hours after a sibling card saved
  a change. It had the code to drain a queued follow-up fetch, but nothing ever set the flag —
  dead code — so a `hellofresh-data-changed` event arriving while a fetch was already in flight
  was dropped, and that in-flight response predated the write. Now queues like the Schedule and
  Cost cards. Added tests covering all three.
- Fixed an **expired token during history loading being swallowed instead of triggering reauth**.
  `_async_get_past_delivery_weeks` walks candidate endpoints and treats an error as "try the next
  one", but an auth failure fails every candidate identically — so a dead token silently produced
  empty past weeks with no reauth prompt, for the whole poll interval. Its sibling running in the
  same `asyncio.gather` had always re-raised. Fixed in the candidate walk and in the pagination
  loop underneath it, both of which could hide the expiry.
- Fixed the delivery **calendar** dropping deliveries. `async_get_events` returned only events
  that *started* inside the requested window, but Home Assistant's contract is overlap — and a
  delivery is an all-day event starting at midnight, so any window that didn't begin exactly at
  00:00 returned nothing for that day. Also fixed a latent `TypeError` from comparing the naive
  datetimes built out of all-day dates against Home Assistant's timezone-aware bounds, in both
  the event lookup and the next-event sort.
- The calendar platform had **no tests at all** (0% coverage, now 84%) — which is how both defects
  survived. Added nine covering overlap, half-open window boundaries, all-day handling, next-event
  selection, and undated orders.
- Documentation: the **All Recipes** view and the Recipes card are now covered in the README's
  dashboard and scope sections (the card shipped but was missing from both lists, which still
  said "five views" and "six packaged cards"). Added the catalog's two-row-source merge,
  collection-tag discrimination, sub-category `path` requirement and `__NEXT_DATA__` fallback to
  the API reference, along with the shared `hellofresh-recipe-detail.js` module and the two
  layout constraints (fixed positioning, identity-matched backdrop) that its overlay depends on.
- Corrected a long-standing documentation error: `.mov` clips were described as unplayable in
  Chrome and Firefox. They play fine — the CDN serves both `.mp4` and `.mov` as `video/mp4`, and
  declaring that type explicitly is what fixed the "broken" videos in 2.60.
- Corrected the past-history claim. Three places promised "a full calendar year of past boxes"
  while the **Weeks of past history** option has defaulted to 26 weeks (~6 months) since it
  became configurable — the README contradicted itself, since the options section documented 26
  correctly and even suggested ~56 for a year. All three now state the real default and range.
- Fixed the YAML-mode resource note, which listed only five of the seven cards to register (Cost
  and Recipes were missing), and refreshed the `?v=2.06` version examples to the current release.
- Corrected the API reference's `selected_meal_count` note: it claimed the sensor reads only weeks
  with `needs_selection = True`, but it reads `next_configurable_week`, which also covers the
  soonest non-skipped upcoming week carrying selection context.
- Reordered this changelog newest-first; 2.48 had been sitting above 2.58, and 2.61 above 2.62.

## 2.62 — 2026-08-17
- Fixed every meal on a **delivered** week opening the wrong recipe and playing the wrong
  video. Past-delivery meals carry no course index, so all of a delivered week's meals shared
  the same (null) tile key and every tap resolved to the week's *first* meal — tapping the
  Korean-Style Wing Feast opened the Grass-Fed Rib-Eye, and a meal whose neighbour had no clip
  appeared to have a broken video link. Tiles now fall back to the recipe id, which is always
  present and unique. Editable weeks, which do have course indexes, are unchanged.
- Recipe clips are also read from the meal wrapper, not just the recipe node: `videoLink` sits
  on the recipe in menu payloads but on the meal in delivery history, so one payload shape
  silently lost its ▶ button.

## 2.61 — 2026-08-17
- **Full recipe view in the Meal planner and Market cards** — the tap-through recipe sheet the
  Recipes card offers (ingredients with amounts, a servings switcher, step-by-step
  instructions, utensils, allergens, nutrition and the printable PDF) now works there too.
  In My Menu, tapping a meal on a week you can no longer change opens it; on an editable week
  the tap still changes your selection, so the recipe opens from a small **ⓘ** button instead.
  In Market, tapping any item opens it — quantities are changed with the ± steppers, so the
  tile itself is free. Market add-ons turn out to carry ordinary HelloFresh recipe ids, so they
  get the same detail as a meal. The sheet is now one shared module rather than three copies.
  (Fixed before release: the sheet was absolutely positioned, which needs a positioned ancestor
  that neither of the two new cards creates — so it escaped its card and was clipped away,
  showing a grey backdrop with no panel. It is fixed-positioned now, like the video lightbox.)

## 2.60 — 2026-08-17
- Fixed "Sold out" ribbons appearing on **past** weeks. Sold-out is meaningless once a box has
  shipped, but a delivered week's menu payload can still carry a stale flag, and the
  "can this week still be changed?" check never looked at the delivery date — so a past week
  with no recorded deadline still counted as editable. Delivered weeks now have the flag
  cleared, the card refuses to draw the ribbon on them, and no request is spent on them.
- Fixed some recipe videos not playing. HelloFresh's clip URLs end in both `.mp4` and `.mov`,
  and the player assumed `.mov` was unplayable — but the CDN serves both as `video/mp4`, so
  they play fine once the type is declared explicitly. A clip that genuinely fails now shows a
  message instead of a silent black box.

## 2.58 — 2026-08-16
- Fixed categories in the All Recipes card showing far fewer recipes than the website: Noodle
  Recipes listed 10 where the site shows 30, Chicken 14 where the site shows 30. The page
  carries the category's canonical recipe list *and* a couple of small "Quick & Easy" /
  "Most Recent" rails, and only the rails were being read. Both are now merged and deduped —
  Noodle goes 10 → 34, Chicken 14 → 42.
- The All Recipes card now loads **50** recipes per category by default (was 40), so the
  larger categories are no longer clipped — Chicken has 42. Still configurable via the card's
  `limit` option and the `get_catalog_recipes` service (1–200).
- **Sub-categories are now browsable** — selecting a category that has children (Noodle →
  Ramen / Udon / Rice / Soba / Yakisoba; Chicken → Breast / Thighs / Cutlets / …) shows a
  second "Refine" chip row. These children never appear in HelloFresh's top-level category
  list, so they were previously unreachable. They also cannot be fetched by their bare slug —
  `/recipes/ramen-noodles` redirects away — so `get_catalog_recipes` now reports each child's
  full `path` alongside its slug.

## 2.57 — 2026-08-16
- Fixed the All Recipes card reporting **"No recipes found"** for the entire catalog.
  HelloFresh began returning 404 for every `_next/data` catalog URL — on every build id,
  including ones that had just worked — while the corresponding pages kept rendering
  normally, so the build-id re-scrape that normally heals a deploy had nothing to recover.
  The same data is embedded in each page's `__NEXT_DATA__` blob, so the integration now falls
  back to reading it from the page when the JSON route fails. The cheap JSON URL is still
  tried first, and no extra request is made while it works.

## 2.56 — 2026-08-16
- Fixed every category in the All Recipes card showing the same recipes: picking **Indian
  Recipes** listed beef fondue and steak, and so did every other category. A category page
  embeds several recipe queries — some scoped to that category, plus a generic "best rated
  overall" list that is identical on every page — and the integration merged all of them, so
  the generic list (the largest, and last) swamped the real results. Two faults compounded:
  a filter meant to skip the category's *metadata* query matched on the whole serialized
  query key, and the category queries mention the collection inside their filter clause, so
  the correct rows were discarded before the merge even happened. Categories now read only
  their own recipes; the top-level listing still shows the best-rated selection.

## 2.53 — 2026-08-16
- Fixed the recipe detail sheet showing no photo. The payload offers both a bare image path
  and a ready-made absolute URL, and the convenient one is dead — it points at a CloudFront
  host that now answers 502 for every path, the same host behind the missing catalog
  thumbnails. The path is now joined to the verified host instead.
- Fixed the recipe detail sheet's ✕ not closing it — the same two faults as the video
  lightbox, in its twin: the overlay sits outside the element carrying the click handler, and
  a propagation guard meant to protect the panel was swallowing clicks on the ✕ inside it.
  Reading the recipe and using the servings switcher still don't dismiss it.
- **Your cookbook is now browsable** — the Recipes card could add and remove favorites but had
  no way to show them. A ♥ Cookbook chip now lists your saved recipes alongside the browse
  categories, and un-favoriting one removes it from the list rather than leaving a hollow
  heart behind.

## 2.51 — 2026-08-16
- Fixed the integration failing to load entirely (`ServiceRegistry.async_register() got
  multiple values for argument 'schema'`): a duplicated argument in the
  `get_recipe_collections` registration shifted its handler onto the `schema` parameter.
  Service registrations are now checked structurally, so a malformed one fails a test instead
  of setup.
- Fixed every read-only service (`get_spending`, `get_plans`, `get_presets`,
  `get_delivery_options`) raising `'HelloFreshDataUpdateCoordinator' object has no attribute
  'async_get_*'` — most visibly as "Could not load spending" on the cost card. A second helper
  with the same name shadowed the original and returned the coordinator instead of its client.
- Fixed missing images throughout the All Recipes card: catalog rows carry a bare image path,
  and the CDN host it was joined to was inferred rather than observed (the HAR captures never
  re-fetched these images, so none appear in the exports). Every URL it produced 502'd. The
  host is now verified against the live site, and thumbnails are requested at display width —
  the untransformed assets are ~1.7 MB each, versus ~20 KB for a grid tile.
- All Recipes now matches the other dashboard cards' header sizing, which was noticeably
  smaller than My Menu, Market and Food Profile.
- Fixed the recipe video lightbox being impossible to close: neither the ✕ button nor a
  backdrop click dismissed it (only Escape worked). The overlay sits outside the card element
  that carried the click handler, and a propagation guard meant to protect the player was also
  swallowing clicks on the ✕. Clicking the video's own controls still does not close it.

## 2.49 — 2026-08-16
- **Recipe videos in the meal planner** — meals that ship with a HelloFresh promo clip now
  show a ▶ button that opens the video in a lightbox. Coverage is sparse (a few meals out of
  several hundred per week), on past and upcoming weeks alike; the still image always stays
  the base layer, and a `.mov` (which Chrome/Firefox cannot play) falls back to an
  open-directly link.
- **New Recipes card** (`custom:hellofresh-recipes-card`) — browse HelloFresh's public
  ~10,000-recipe catalog by category, with ratings and prep times, and add/remove cookbook
  favorites. This is browse content shared by all customers, unrelated to your subscription,
  so it is fetched on demand rather than polled into entity state. The catalog comes from the
  website's Next.js data URLs, whose build id rotates on every HelloFresh deploy; the
  integration scrapes it on demand and re-scrapes automatically on a 404, so this self-heals.
- **Cookbook favorites** — meals bookmarked in your HelloFresh cookbook now show a ♥ in the
  meal-planner card, via new `get_favorites` / `add_favorite` / `remove_favorite` services.
  `get_favorites` lists the whole cookbook with full detail, or — given `recipe_ids` — uses
  HelloFresh's cheaper filter endpoint to answer which of those are bookmarked. The hearts on
  a week's menu use that filter, one extra batched request per refresh; turn it off with the
  new **Show favorite hearts** option. A failed lookup leaves tiles with no heart rather than
  a misleading empty one. HelloFresh's own collection naming is counter-intuitive and worth
  knowing if you read the code: bookmarks are *created* under `internal-recipes` but *listed
  and deleted* under `external-recipes`, keyed by a server-assigned row id.
- **Per-meal pricing, order history and sold-out state** — fields that were present in menu
  payloads the integration already fetched but never read:
  - Each meal's real per-serving `price` (HelloFresh sends money as `{units, nanos}`; 17 +
    0.98 → $17.98) plus its `premium`/`classic` price group, shown on the planner tile. This
    is distinct from the existing surcharge badge, which is only the premium *uplift*.
  - `delivered_count` / `last_delivered_week` — HelloFresh's own "you've ordered this N times,
    last in W22" signal — and your own star `rating` where you've given one.
  - `is_sold_out` / `is_hidden`: sold-out meals are greyed with a **Sold out** ribbon. The two
    menu sources are disjoint — the primary endpoint has the prices and history, the catalog
    has the availability flags — so the catalog is now fetched once per refresh for the weeks
    you can still change, and *only* its availability flags are overlaid onto the existing
    meals. Delivered and past-cutoff weeks are skipped, since the flag can't change an outcome
    there. Marking is **advisory**: the catalog is HelloFresh's anonymous regional menu and is
    not confirmed to track per-customer availability, so the tile stays tappable and
    `select_meals` still submits (with a warning) rather than blocking a selection HelloFresh
    might well accept.
  - `related_category` (appetizers / desserts / …) for menu grouping.
- **Full recipe detail** — new `get_recipe_detail` service and a tap-through view in the
  Recipes card: ingredients with amounts, a servings switcher that rescales them, step-by-step
  instructions, utensils, allergens, nutrition, and the printable recipe-card PDF. This reads
  a plain HelloFresh API rather than the website, so unlike the browse listing it does not
  depend on the site's Next.js build id and cannot break on a deploy.
- **Food profile completion** — `get_food_profile` now also returns how many profile fields
  HelloFresh considers answered (and which are outstanding), shown as a progress bar in the
  Food Profile card. Best-effort: omitted rather than fatal when the endpoint doesn't answer.
- **Secondary favorites store surfaced** — HelloFresh runs a second favorites service ("cfs")
  behind its /recipes/favorites page, separate from the cookbook and not synchronized with it.
  `get_favorites` now reports it alongside the cookbook under `secondary_favorites` rather
  than merging the two, so mismatched counts stay visible instead of silently disagreeing.
  Its rows are passed through unmodelled — no populated response has ever been observed.
- **Meal price preview** — new `preview_meal_price` service prices a hypothetical selection
  (grand total, subtotal, shipping, tax, discounts, and per-meal premium surcharges) without
  saving it, so a planner UI can show cost before committing. The box SKU is resized for the
  requested meal count, matching what a real save does, so previewing more meals than your
  current box holds is priced rather than rejected.
- Deep-audit fixes across the integration (17+ issues found by a full code review):
- Fixed a stale-data bug where dashboard cards could be served a previous poll's weeks
  for up to a full refresh interval (the get_weeks response cache was keyed by a
  reusable memory address).
- Token-only setup/reauth no longer stores a dead refresh token: validating a pasted
  token could rotate it server-side, and the pre-rotation pair was persisted — the
  root of "reauth successful, 401 minutes later" loops. Rotations are now captured
  and stored.
- Auth reliability: a mid-request transport failure no longer re-sends the one-time
  refresh token over the fallback transport (double-spend); after a credential
  failure the proactive token timer stops and triggers reauth instead of re-submitting
  a stale password every few minutes; network failures during auth now surface as
  "cannot connect" instead of "Unknown error"; concurrent-401 handling compares
  against the token the failed request actually used; bot-block detection now works
  on HTTP/2 lowercase headers.
- Two-subscription accounts: weeks sharing an ISO week id no longer cross-wire — id
  lookups prefer the primary subscription, and delivered-meal history never fills a
  week from the other subscription.
- A week with an explicit "0 meals selected" no longer shows a fabricated full
  selection; skip/select/meal writes are always submitted instead of being silently
  dropped when the previous poll's snapshot already matched; past weeks' billed totals
  are no longer overwritten by a current-plan estimate.
- Deadline sensors: offset-less cutoff timestamps are normalized to UTC so the
  timestamp sensors can't fail to update; very long text states are truncated to HA's
  255-char limit.
- Performance: entities no longer re-notify on every poll when nothing changed; the
  large ranged-deliveries payload is downloaded once per poll instead of N+1 times;
  per-week price enrichment skips past weeks and is concurrency-capped (was up to ~35
  simultaneous requests); plan-preference lookups are deduplicated; the public-menu
  fallback page is parsed off the event loop.
- Dashboard cards: a failed save keeps your unsaved meal/market picks so you can
  retry (they were wiped); a failed skip/reschedule keeps its error notice visible
  and no longer tells sibling cards the data changed; a data-changed event during an
  in-flight fetch now queues a follow-up instead of being dropped; food-profile edits
  made while a save is in flight are no longer reverted; protein/variant filters stay
  consistent when deselecting a filtered-out meal; toasts no longer stick forever or
  rebuild the whole recipe grid; undated weeks show "—" instead of "Invalid Date";
  duplicate Lovelace resource entries from old installs are cleaned up on upgrade.
- Hardening: payment method/gateway descriptors are redacted from diagnostics;
  image URLs are scheme-checked before reaching the DOM; a few integer fields are
  coerced before HTML interpolation (defense in depth); calling a service with no
  account loaded now says so instead of claiming multiple accounts exist.
- Date handling: all delivery-date past/future gating now uses local time
  consistently (was mixed local/UTC, which could misclassify weeks near midnight UTC).

## 2.48 — 2026-08-10
- Fixed a regression from the comma-decimal work: scientific-notation amount strings
  (e.g. "1.5e3") were silently mangled (1.53) instead of parsing as 1500; non-finite
  values (inf/nan) now coerce to None instead of reaching sensor states.

## 2.47 — 2026-08-09
- The "Show data-quality repair warnings" toggle now actually clears existing
  warnings in every case: cleanup runs at startup/reload (not only after a
  successful data refresh), warnings orphaned by previously removed config entries
  are swept away, and removing the integration now deletes its warnings instead of
  leaving them behind forever.

## 2.46 — 2026-08-09
- New "Show data-quality repair warnings" option (on by default): turn it off to
  suppress the advisory Repairs warnings (public menu fallback, unrecognized
  payloads, account data unavailable, blocked write actions) and clear any that are
  already showing. The menu-fallback warning text now also explains that it clears
  itself and how to silence it.

## 2.45 — 2026-08-06
- Fixed the account credit sensor reporting 100× the real balance (e.g. $8992.00
  instead of $89.92): the payments balance endpoint returns cents, now converted
  to major units.
- Comma-decimal markets (DE, NL, FR, ...): localized amount strings like "89,92",
  "1.234,56", or "€ 8,99" now parse correctly everywhere prices are read, so cost,
  credit, and price sensors (and the dashboard cards fed by them) no longer come up
  empty or wrong in those countries.

## 2.43 — 2026-08-05
- Release notes are now curated: Highlights come from this changelog's Unreleased
  section (rotated at release time), followed by the commit list and a compare link.

## 2.42 — 2026-08-04
- Food profile card: keyboard focus is preserved across re-renders, the Save button no
  longer sticks "enabled" after edits are undone, and the refresh button asks before
  discarding unsaved changes.
- Food profile card: saving now notifies the other HelloFresh cards (and the card
  refetches after their writes), so all cards stay in sync without manual refreshes.
- Food profile and meal planner cards can now be configured from the dashboard UI
  (the planner's editor previously rendered blank).
- Accessibility: linked labels, `aria-pressed` chips, and AA-contrast text on the
  brand-green buttons in the food profile card.
- Release process: GitHub releases include a commit list instead of an empty body.

## 2.41 — 2026-08-04
- Fixed a dark mode bug in the food profile card.

## 2.40 — 2026-08-01
- Broader country enablement.

## 2.39 — 2026-08-01
- Updated Netherlands status to "Verified" in the README.

Older releases predate this changelog; see the
[GitHub releases page](https://github.com/kedube/ha-hellofresh/releases).
