# HelloFresh card

![The HelloFresh card in Home Assistant's sidebar: the next box on a desktop, and this week's menu on a phone in dark mode](../images/hero.png)

**`custom:hellofresh-card`** is the whole HelloFresh experience in one card, organised the way
hellofresh.com is: **Overview**, **Menu**, **Market**, **Recipes**, **Week** and **Account** tabs
over one shared set of data. The pieces work together — a week you open from the Overview is the week Menu and
Market show, meals and add-ons for that week are one box with one Save, and the pantry list sits
with the box it belongs to.

You don't have to build anything to use it: the integration puts it in Home Assistant's
[sidebar](#in-the-sidebar). It is also an ordinary Lovelace card for
[any dashboard](#adding-the-card-to-a-dashboard). Everything it shows is read on demand from the
integration's services, not from entity attributes, so it can show what would never fit in a
sensor: whole menus with photos, per-item prices, recipes, tracking scans.

*Every account detail in the screenshots on this page is made up.*

- [In the sidebar](#in-the-sidebar)
- [Adding the card to a dashboard](#adding-the-card-to-a-dashboard)
- [Overview](#overview) · [Menu](#menu) · [Market](#market) ·
  [Your box](#your-box-the-box-bar-and-saving) · [Recipes](#recipes) · [Week](#week) ·
  [Account](#account)
- [Phones, tablets and themes](#phones-tablets-and-themes) · [Stays current](#stays-current)
- [Moving from the classic cards](#moving-from-the-classic-cards)

## In the sidebar

Once the integration is set up, **HelloFresh** appears in Home Assistant's sidebar
(<code>/hellofresh-app</code>) and opens the card full screen — no dashboard, no YAML. On a phone
it runs edge to edge, and its header carries the usual button for opening the sidebar. It is there
for every user of your Home Assistant, like any dashboard.

- **More than one HelloFresh account?** Each gets its own sidebar entry, named after its
  integration entry (rename the entry to rename it) and pinned to that account.
- **More than one box on one account?** With two or more subscriptions to switch between, the
  header has a switcher naming each box by its plan and size ("Classic · 3 meals for 2 people"),
  and the card shows one box at a time, as HelloFresh's apps do. It opens on the main box. Your
  choice is kept in the browser, and the other HelloFresh cards on the page follow it, except one
  holding unsaved changes, which keeps its box. Save or discard a box's changes before switching.
  A seasonal box (Thanksgiving, Christmas) isn't one to switch between, as in the apps: its
  deliveries show alongside whichever box is shown, and count in its next delivery.
- **Don't want it?** Turn off **Show HelloFresh in the sidebar** in the integration's
  [options](../README.md#options); the entry disappears straight away. You can still put the card
  on any dashboard.
- It is the same card and the same code as on a dashboard, and it shares its remembered tab, week
  and filters with a HelloFresh card on a dashboard (with one account).
- **Links to a section.** The address follows the section you're on — `/hellofresh-app/menu`,
  `/hellofresh-app/recipes` — so a bookmark or reload comes back to it, and a link can open one
  directly, even a particular week: `/hellofresh-app/menu/2026-W42`. That's handy in a
  notification (see the reminder under [Automation ideas](../README.md#automation-ideas)).

## Adding the card to a dashboard

The card is registered with Home Assistant automatically (no resource to add, no HACS frontend
add-on), so on any dashboard it is one line — or pick **HelloFresh** in the card picker:

```yaml
type: custom:hellofresh-card
```

It works in a narrow column or on a phone but shines full width. For a dashboard of its own rather
than the sidebar entry, give it a view to itself with the **Panel** layout:

```yaml
views:
  - title: HelloFresh
    type: panel
    cards:
      - type: custom:hellofresh-card
```

| Option | Default | Description |
|---|---|---|
| `views` | all six | The sections to show, in order: `overview`, `menu`, `market`, `recipes`, `week`, `account`. One section gives a focused card with no tab bar. |
| `default_view` | the last one used | The section the card opens on. |
| `accent` | `brand` | `brand` is HelloFresh green; `theme` uses your Home Assistant theme's primary colour. |
| `title` | `HelloFresh` | Header title; `""` hides it. |
| `logo` | `true` | `false` hides the bundled HelloFresh logo, or give a URL for your own image. |
| `image_width` | `400` | Width in pixels recipe images are resized to. Larger looks sharper on big screens and costs more data. |
| `recipes_limit` | `50` | Recipes loaded at a time in Recipes, per category or search (1–200); **Load more** adds the next ones. |
| `recipes_collection` | Top rated | The category slug Recipes opens on, e.g. `chicken-recipes`. |
| `spending_months` | `12` | Months in the spending chart (1–24). |
| `config_entry_id` | — | **Only with more than one HelloFresh account**: which one the card shows. |
| `subscription_id` | — | **Only with several subscriptions to switch between**: which box the card always shows, with no switcher. In YAML only. |

Every option except `subscription_id` is also in the card's visual editor.

**Focused ("breakout") cards.** With a single entry in `views` the tab bar disappears and the card
is just that section — a recipe browser on a kitchen tablet, say:

```yaml
type: custom:hellofresh-card
views: [recipes]
title: Recipes
```

> **YAML-mode dashboards only.** Storage-mode dashboards (the default) get the card registered
> automatically. In **YAML mode**, add it once under **Settings → Dashboards → Resources** as a
> *JavaScript module*: `/hellofresh/hellofresh-card.js?v=<integration version>` (for example
> `?v=4.00`). The `?v=` must match your installed version, and must be updated after each upgrade
> or browsers keep serving the cached card; the startup log prints the exact URL. The card's own
> `hellofresh-card-*.js` modules, `hellofresh-shared.js` and `hellofresh-recipe-detail.js` are
> imported by the card itself — they are not resources to register. The sidebar entry needs none
> of this.

## Overview

![The Overview: the next box with its deadline countdown, meals, price and discount, a notice that HelloFresh picked the meals, another week needing picks, and the pantry checklist](../images/card-overview.png)

- **Tonight** — when a meal is planned for today on the [Week](#week) tab, a line at the top names
  it and when it starts (or, with breakfast or lunch planned too, today's meals still to come). It
  opens the Week tab.
- **Next box** — the nearest box that ships (or, with everything skipped, the next skipped week;
  with nothing upcoming, the last box). Its date, how far off it is, the delivery window, the box
  name and any holiday change; a **Make changes by** line with a live countdown (red under 24
  hours); the price, charge date, discount, coupon and voucher; and up to five of the chosen meals
  as photos, with the option you picked (tap one for its recipe). **Review meals** / **Edit
  meals** / **Choose meals** and **Add extras** go straight to that week in Menu and Market;
  **Change delivery day** and **Skip this week** sit underneath. When HelloFresh picked the meals,
  it says so; when you have unsaved changes to this box, it offers to finish them. When HelloFresh
  moves the box after the fact, it says when it now comes ("Delayed — now arriving Tuesday,
  October 6", or "Early — …").
- **Delivery tracking** — once a box has a carrier, a four-step tracker (Preparing → Shipped → Out
  for delivery → Delivered) with the carrier's latest step, its estimate, the linked tracking
  number, a **History (N)** list of every scan, and the delivery photo and signer when the carrier
  provides them.

![Live tracking on delivery day in the Netherlands: a Live badge, "On the way to you", a three-step progress bar, arrival at 6:18 PM in 38 minutes, 3 stops before yours, the driver's name, the delivery window, the driver's message, and a Live map link](../images/card-live.png)

- **Live tracking (the Netherlands, Germany)** — where HelloFresh delivers with its own vans,
  the integration follows its live tracker (the same one behind `hftrack.nl` and
  `status.hellofresh.de`, as [sensors](entities.md#live-delivery-tracking-netherlands-germany)), and the box on the road shows it in
  place of the carrier's tracker: the phase as a three-step bar (packed, on the way, delivered;
  "Running late" when HelloFresh says so), the arrival time to the minute with a countdown, how many
  stops the driver makes before yours ("You're next"), the driver's first name, the delivery
  window, HelloFresh's message, and a link to its live map. It updates whenever the sensors do —
  every 5 minutes while a delivery is live by default (the **Delivery tracking refresh interval**
  [option](../README.md#options)). The box's delivery details show it too. Carriers elsewhere
  don't offer this, so outside the Netherlands and Germany it never appears.
- **Needs your picks** — every other editable week still waiting on you, each a tap away, with its
  own countdown.
- **Before it arrives** — the pantry staples the next box doesn't include (the integration's
  [prep list](entities.md#prep-lists)), as a checklist you can tick right here, each amount right
  after its name in short form ("Black Pepper 3 tsp"). Ticks are the same to-do items the
  prep-list entities hold, so they sync with the companion app and voice.
- **Coming up** — the following weeks as cards (meal photos, state, price, deadline, and
  Edit / Change day / Skip or Unskip), or switch to **Calendar**. A box HelloFresh moved says
  when it now arrives, here and in the calendar's list.

![The delivery calendar: September as rounded day tiles under a weekday header, each delivery day filled green with "Delivered", today circled, and the month's four boxes with their photos, prices and carrier listed beside it](../images/card-calendar.png)

- **Calendar** — a month of rounded day tiles under a weekday header, today circled, each delivery
  day filled in its state's colour with its icon and, where there's room, its state ("Delivered",
  "Open", "Pick meals", "Skipped"; a legend explains the icons on narrow screens). A month roll-up
  (boxes, skipped weeks, cost) and the month's weeks are listed beside it, and the calendar grows to
  the list's height rather than leaving a gap. Tapping a day opens that week in Menu, or a shipped
  or delivered box's delivery details. ‹ › stop at the edges of the loaded data.
- **Recent deliveries** — delivered boxes, newest first: when each actually arrived, what was in
  it, its bill and carrier (a camera marks a box with a delivery photo). **Show more** reaches back
  through the [Past delivery history](../README.md#options) window.

![Delivery details for a box: the carrier's delivery photo, who signed, the linked tracking number and every tracking scan](../images/card-delivery.png)

- **Delivery details** — tap a delivered or shipped box for the carrier's delivery photo and who
  signed (when the carrier provides them — Veho, HelloFresh's main US carrier, doesn't, and the
  details say so; a photo shows only from a secure https address), the linked tracking number
  and every scan, newest first, the meals (tap for the recipe) and extras that were in it, and
  what it cost with any discount.

## Menu

![The Menu: a strip of delivery weeks, the week's header with its deadline, search and filters, and a grid of meal tiles — three in the box with serving steppers, one showing its chosen "2x Chicken Cutlets" option — above the sticky box bar](../images/card-menu.png)

- **Week strip** — every browsable week as a chip (day, date, and state: Open, Review, Pick meals,
  On its way, Delivered, Skipped, Locked). The next box is tagged **Next**, weeks with unsaved
  changes carry a dot, and ‹ › step through them. The card opens on the next box.
- **Week header** — the date, state, voucher and holiday badges, the deadline countdown, and the
  week's own actions: **Pantry**, **Change day**, **Skip week** / **Unskip week**. Notices explain
  a skipped, auto-picked, locked, downsized or moved box; a settled box (locked, shipped,
  delivered) shows its order details or tracker.
- **For 2 people · Change** — while the box can still change, how many people it is for. **Change**
  lists the sizes HelloFresh offers with the same meals in the same plan family, each with its
  price; pick one and confirm, and only that week's box changes (your plan and every other box stay
  as they are). HelloFresh may not offer this for every box: then the card shows HelloFresh's own
  message.
- **One tile per dish** — HelloFresh's menu has a separate meal for each way to have a dish (2×
  protein, a protein or vegetable swap, "Added Bacon"), so a week of ~460 meals is really ~85
  dishes. Like the website, the card shows each dish once, as written, in the website's order with
  your box's meals first, and a filter can pick out one of its options (below).
- **+ Add** puts a meal in the box; its tile then becomes a **− N servings +** stepper (the bin at
  one serving removes it). Tapping a tile opens the full recipe, whose footer has the same Add /
  servings controls.

![The customization drawer for Crispy Cheddar Chicken: every option with its ingredient photo and surcharge — No Change, 2x Broccoli, 2x Chicken Cutlets (chosen), Salmon, 2x Salmon, Green Beans, Asparagus, and a sold-out option greyed out](../images/card-customize.png)

- **Customize** — a dish with options has a selector reading "Customize · 8 options" while it is
  as written, and the chosen option ("2x Chicken Cutlets") once it isn't. It opens a drawer of
  every option in the website's order — its ingredient photo, name and surcharge, the unchanged
  version first under the site's own label ("No Change", "No Protein", or the base protein).
  **Update box** switches a dish in your box to the chosen option, keeping its servings; **Add to
  box** adds a dish as chosen. The cart stores the option's own meal, exactly as the website does.
  If two versions of one dish are in the box, each gets its own tile. A sold-out option says so and
  can still be picked, like a sold-out meal (see below).

![The menu filtered to Seafood: a removable Seafood chip, "13 of 40 meals", and a chicken dish shown as its "Added Shrimp" version](../images/card-filters.png)

- **Search** — narrows the week's menu by name, description, option or tag (every word must
  match).
- **Filters** — the website's filter panel, group for group: Categories (the site's menu sections,
  Double Protein among them), Main protein, Dietary preference (ANDed, as on the site), Cuisine
  type, Dish type, Ingredients to avoid, Total cooking time, and Highlights — New, Bestsellers,
  Cooked Before and **Favorites** (meals in your cookbook). Active filters show as removable chips
  when the panel is closed, and meals in your box always stay visible.
  - As on the website, a dish shows **its first option that fits** when the dish itself doesn't —
    the Salmon version of a chicken dish under Seafood, the 2× version under Double Protein.
  - Cuisine type, Dish type and Ingredients to avoid are answered by HelloFresh's own filter
    service (menu recipes carry no allergen data), and so is Main protein: the service places the
    few meals the menu leaves without a protein, such as a beef dish's "2x Tofu" swap under Veggie.
    Lamb, which the site doesn't offer, matches on the menu data alone. Answers are cached per week
    and filter, and a "Filtering…" note shows while one is on its way. If the service fails, a
    note above the meals says so and offers **Retry**, and the card filters on the menu data
    meanwhile rather than blanking the week.
  - **Ingredients to avoid** is the exception: the menu data says nothing about ingredients, so
    until HelloFresh has answered (or when it can't) only the meals already in your box are shown,
    with a note saying why, rather than meals you asked to avoid.
- **In my box** — just what's in the box, still with its servings steppers.
- **Meal tiles** — photo, HelloFresh's own badge in its colours, favourite heart, promo-video play
  button, premium surcharge, protein dot, time / calories / protein, up to two dietary chips (the
  rest on hover), "Ordered 2× · last 2026-W34", your rating, and the per-serving price. Large menus
  show 100 dishes at a time with **Show more**. Past weeks outside the
  [Full menu history](../README.md#options) window show just what was delivered.

> **Sold-out meals are advisory.** A meal HelloFresh marks sold out is greyed with a ribbon but
> stays choosable, and so does a sold-out option in the customize drawer, marked "Sold out". The
> flag comes from HelloFresh's anonymous regional catalog, which hasn't been
> shown to track what *your* subscription can order, so greying out a meal you could actually pick,
> with no way past it, would be worse than letting HelloFresh itself decide on save.

> Meal-selection writes are confirmed on the US and UK sites; other regions use the same endpoints
> and fall back to best-effort guesses (see [Current Scope](../README.md#current-scope)). Browsing
> works everywhere the menu loads.

## Market

![Market: the same week strip and header, a Meals | Extras switch, shelf chips, and add-ons grouped by shelf, one sold out](../images/card-market.png)

The same week strip and header as Menu (a **Meals | Extras** switch moves between the two), then
the week's add-ons grouped by shelf with a shelf rail, search and **In my box**. **+ Add**, then a
**− N +** stepper per item (capped at the item's maximum; sold-out items can only be reduced). Tap
an item for its recipe; the recipe footer adds it too. Past weeks show only what was ordered.

## Your box: the box bar and saving

Menu and Market edit **one pending box per week**. A bar pinned to the bottom of the card shows it:
meal slots against your plan (amber when you've resized the box), meals, servings and extras, and
the price —

- unchanged: the box's bill (or your plan price, labelled as such);
- after changing meals: an **estimated total** from HelloFresh's own price calculation for exactly
  those meals (`hellofresh.preview_meal_price`, asked once you pause) plus your extras, or
  "Estimate unavailable" when HelloFresh can't price them (your next change asks again); below the
  two-meal minimum there is no estimate;
- after changing only extras: what the change adds or takes off (−$5.99 for an extra removed).

**Save box** writes everything in one go: meals only through `hellofresh.select_meals`, extras only
through `hellofresh.select_market_items`, and both together through `select_meals` with
[`market_quantities`](services.md#hellofreshselect_meals) — one cart write, so a meal change can
never be undone by the Market write that follows it. **Review** opens the whole box: every meal and
extra with what's new, changed or removed, the price breakdown, and Save / Discard. Choosing more
or fewer meals than your plan resizes that week's box (minimum two; a meal at 2 counts as two),
and the bar says so. When a save (or its Undo) leaves the week with fewer meals than your plan
has, a notice on the week says its box is smaller, until you dismiss it, open another week, or
save the week back to your plan's size. The save offers Undo either way.

Pending changes survive switching tabs and weeks, and the card's own background refreshes — they are
only dropped when saved, discarded, or no longer possible (the deadline passed).

**Undo.** After a save, the confirmation at the bottom of the card offers **Undo** for about ten
seconds: it writes the box back as it was saved before (its meals, servings and extras, in one
write). Skipping or unskipping a week, a new delivery day, a week's number of people and a plan
change (box size or delivery day) offer it too. A change to a week can be undone only until that
week's selection deadline, and an undo can't itself be undone. The confirmation stays while the
pointer or the keyboard is on it; **Undo** comes after the card's own controls in the Tab order
(it never takes the keyboard by itself), and Escape dismisses it.

If the saved box changes somewhere else while you edit (another device, hellofresh.com), saving
your draft as it stands would undo that change, so the bar says **Your saved box changed since you
started** and Save waits for you to choose: **Keep mine** puts what you added, removed and changed
on top of the box as it is saved now (then review and save as usual), and **Use saved** drops your
changes. The same goes for extras.

## Recipes

![Recipes: a search box for 10,000+ recipes, category chips (Top rated, Cookbook, All categories, Chicken Recipes, Hall of Fame, …) and a grid of recipes with ratings, times and favourite hearts](../images/card-recipes.png)

HelloFresh's public catalog (~10,000 recipes) and your cookbook: **Top rated**, **Cookbook** (every
bookmark, including the ones HelloFresh's own cookbook page hides), every category HelloFresh
publishes in one scrollable rail (**All categories** expands it), a **Refine** row of
sub-categories (Noodle → Ramen / Udon / …), catalog-wide search (the cookbook filters locally),
favourite hearts, and the full recipe: ingredients with photos, amounts and allergens, a servings
switcher, step-by-step instructions with their photos and timers, utensils, nutrition and the
printable recipe card. Favouriting also refreshes the hearts on the Menu. None of this is tied to
your subscription. A category or a search comes `recipes_limit` recipes at a time (50 unless you
set it, at most 200): the line above the recipes says how many of how many are shown, and **Load
more** below them adds the next ones (a screen reader hears how many came).

> The recipe listing and categories come from HelloFresh's website rather than a stable API, so
> they are less robust than the rest of the card; they recover by themselves when HelloFresh
> deploys a new site build. Search and recipe detail use plain APIs and are unaffected.

## Week

![The Week tab: the week's chips counting what's planned, the one meal not planned yet, and each day's dinner with its photo, cooking time and start and end times — one with an appetizer and a dessert, one a "Pizza night" note](../images/card-week.png)

Which day each meal gets made. The tab shows the seven days a box covers, starting on its delivery
day, for the box you're eating now and each one after it.

- **Not planned yet** — the box's meals (and any Market breakfast or lunch) that don't have a day
  yet. Tap one to pick its day.
- **Each day** — its dinner, with the meal's photo (tap it for the recipe), cooking time, and when
  it starts and ends. Tap the day to plan it: a meal from the box, a Market item bought that week,
  or **Something else** — a note such as "Leftovers" or "Pizza night" (typing one picks it).
  Dinner can add an **appetizer** and a **dessert** from that week's Market items, and a day's meal
  can start at its own time.
- **Breakfast and lunch** show in a week only when you bought Market breakfast or lunch items for
  it, or already planned one; otherwise each day offers a small **+ Breakfast** / **+ Lunch**. The
  integration's options can show them every week.
- A meal can be planned as many times as it's in the box (a double portion twice), and a Market
  item as many times as you bought it. If you swap a meal on the Menu after planning it, its day
  says **No longer in your box**. Skipped weeks stay listed, for notes and Market items.

![Planning a dinner: the week's meals with one already planned on Monday, a protein from the Market, a "Something else" note field, the appetizer and dessert from that week's Market items, and the start time](../images/card-week-plan.png)

The plan is kept in Home Assistant, not at HelloFresh, so every device shows the same one and a
change on your phone appears on the kitchen tablet straight away. It is also the **Meals**
calendar, with a timed event for each planned meal, and the **Tonight's dinner** sensor (see
[Week tab entities](entities.md#week-tab)). When those events start and how long they last are
set in the integration's options, under **Week tab**: dinner at 5:30 PM for 90 minutes by default,
or the meal's HelloFresh cooking time plus extra time for eating and clean-up. Days and times are
Home Assistant's, in its time zone: a phone set to another zone still shows and plans dinner on
your home's clock.

## Account

![Account › Plan & billing: your plan with its price, credit, card on file and address, upcoming counters, and plan settings for box size and delivery day](../images/card-account.png)

- **Plan & billing** — your plan, meal preference (its full preset name), number of people, meals
  per box, plan price with its shipping and discount split, credit (with how much of it is
  HelloFresh Cash and how much bonus credit), how many boxes until a free one, card on file (with
  its expiry state), boxes received, account ID and address; **Upcoming** counters, where "Need
  picks" and "Next skipped" open their week; **Plan settings** to change your **box size** and
  **delivery day** (this integration's [select entities](entities.md), behind a confirmation —
  they change every future box and the bill; while a change is on its way the control shows it
  and neither takes another; the change offers [Undo](#your-box-the-box-bar-and-saving));
  **Coupon**, the active coupon and a field for a new code, which says whether HelloFresh accepted
  it and asks before replacing an active one; the **Meal presets** reference; and **Integration status** (token health, write actions, payload
  checks, and a **Refresh from HelloFresh** button). The select entities change the main box's
  plan, so for any other box Plan settings says to change its size and delivery day in the
  HelloFresh app or on the website.
- **Food preferences** — the food profile HelloFresh uses to pick meals for you, with the site's
  own rules: proteins follow the diet, Like / Dislike weights, up to three personal goals, at least
  one cooking style, "None" where allowed, household size, completion prompts, and Save / Reset.
  Save sends only the parts you changed. The save bar pins to the bottom only while there are
  changes.
- **Spending** — lifetime total, box count, average box and what vouchers saved; a monthly cost
  chart with a trend line (empty months keep their slot); the by-month roll-up; and recent boxes
  with their vouchers. Upcoming boxes are shown but never counted as spent.

Banners across the top of every section warn about an expiring or expired payment card, announce a
holiday delivery change, and report a failed refresh with **Retry**. The Overview and Account also
say when HelloFresh couldn't collect a payment: which boxes (their delivery dates and amounts),
with a link to update your payment details on your HelloFresh site (the one the integration's
**API base URL** sensor names).

## Phones, tablets and themes

<img src="../images/card-phone.png" alt="The HelloFresh card on a phone: the tab bar as icons over labels, the next box, and its meals" width="300" align="right">

The calendar starts its weeks on the first day of the week set in your Home Assistant profile
(left on "language", the language decides — Monday in most of Europe, Sunday in the US).

The card adapts to its own width, not the screen's: a phone or a narrow sections column gets a
compact icon tab bar, two-column grids, a slimmer box bar and icon-only calendar days; a wide screen
spreads the menu across as many columns as fit.

It follows Home Assistant's dark mode (the theme's own flag, so a pinned theme wins over the device
setting) and keeps the theme's surfaces and text colours. Only the accent is HelloFresh green, and
`accent: theme` swaps that for your theme's primary colour.

Everything is keyboard-accessible: a tile, row or week card is opened by its one button (the
dish's name, the date) with its other buttons beside it, calendar days take Tab and Enter, the
Account sections are tabs the arrow keys move between, + and − keep focus where they are, and
dialogs take focus when they open, keep Tab inside them, close with Escape and hand focus back.
Focus stays put when the card redraws (a tab switch, a price arriving, a refresh).

<br clear="right">

## Language

The card speaks the language of your Home Assistant profile: Danish, Dutch, English, French,
German, Norwegian (Bokmål) or Swedish, like the rest of the integration. It writes dates, times and
prices the way that language does, and follows the profile's number format and 12/24-hour clock.
Change the language in your profile and the card follows without a reload. Any other language
shows the card in English.

What HelloFresh itself writes (dish names and descriptions, menu categories, delivery windows,
voucher names, carrier scans) comes in your HelloFresh account's language, whatever the card's.

## Stays current

The card reads `hellofresh.get_weeks` once for Overview, Menu, Market and Week, plus
`get_account_summary` for the header and Account and `get_meal_plan` for Week. A card without
those sections (just Recipes, say) skips what it doesn't show, and HelloFresh cards on one page
share each read. It re-reads on the integration's [Refresh interval](../README.md#options) (or
the **Delivery-day watch interval** while a box is on the road), when the browser tab comes back
after the data has aged, and right after any HelloFresh card saves a change; after a box save, a
skip, a new delivery day or a week's number of people (or the undo of one), only that week is read
again. A read that fails (Home Assistant
restarting, say) is tried again after 15 seconds, a minute and five minutes, then on the usual
interval, and straight away when Home Assistant reconnects or the integration's entities come
back. Countdowns tick every minute without re-rendering. Everything else (recipes, food profile,
spending, presets, delivery-day names) loads when you open it.

## Moving from the classic cards

The HelloFresh card grew out of seven single-purpose cards — Meal planner, Market, Recipes, Food
Profile, Schedule, Subscription and Cost. They were deprecated in 4.00 and have since been
removed: a dashboard that still has one shows an error in its place. Everything they did is in the
HelloFresh card, and working together.

To switch:

1. Open **HelloFresh** in the sidebar ([above](#in-the-sidebar)) — or put
   `type: custom:hellofresh-card` on a dashboard ([above](#adding-the-card-to-a-dashboard)).
2. Remove the classic cards from your dashboards, or delete the dashboard you made from the old
   example dashboard (it was built from them).

While any dashboard still uses a classic card, Home Assistant's **Repairs** screen says which cards
and which dashboards. The integration checks at startup and whenever a dashboard is saved, so the
notice clears itself once they're gone. It also removes the classic cards' entries from your
dashboard resources; in YAML mode, the log names the ones to delete from `resources:`.

Your filters, "In my box" and the week you were on carried over: the HelloFresh card stores them
under the same keys. Nothing changes on the integration side — entities, services and automations
are untouched.

| Classic | In the HelloFresh card |
|---|---|
| Meal planner (`custom:hellofresh-meal-planner-card`) | [Menu](#menu) (plus search, a Favorites highlight, editing in "In my box", and one tile per dish with a customization drawer in place of separate variant tiles and **Hide variants**) |
| Market (`custom:hellofresh-market-card`) | [Market](#market), saving together with Menu |
| Recipes (`custom:hellofresh-recipes-card`) | [Recipes](#recipes) |
| Food Profile (`custom:hellofresh-food-profile-card`) | [Account › Food preferences](#account) |
| Schedule (`custom:hellofresh-schedule-card`) | [Overview](#overview): next box, tracking, Coming up (cards or calendar), Recent deliveries with delivery details; skip and change day on every week |
| Subscription (`custom:hellofresh-subscription-card`) | [Account › Plan & billing](#account); the payment and holiday notices are banners on every section |
| Cost (`custom:hellofresh-cost-card`) | [Account › Spending](#account) |
| Missing Ingredients view (two to-do list cards) | [Overview › Before it arrives](#overview), and **Pantry** on each covered week. The [prep lists](entities.md#prep-lists) are still ordinary to-do entities for a **To-do list** card of your own. |
| Plan controls (entities card) | Account › Plan settings |
| Diagnostics view | Account › Integration status |
| Delivery activity (logbook) | Each box's delivery details, with the carrier's own timestamps. The delivery-events entity still fires for automations. |

**Keeping a single-purpose card.** Give the HelloFresh card one section and it drops its tab bar
([focused cards](#adding-the-card-to-a-dashboard)): `views: [menu]` in place of the Meal planner,
`[market]`, `[recipes]`, `[overview]` for the Schedule, and `[account]` for Food Profile,
Subscription and Cost. `title`, `logo`, `image_width` and `config_entry_id` work as they did; the
Recipes card's `collection` and `limit` are now `recipes_collection` and `recipes_limit`, and the
Cost card's `chart_months` is `spending_months`.

**Deliberate differences.** A *paused* week is treated as skipped everywhere (the classic planner
offered meal edits on one); the week list keeps skipped future weeks visible so they can be
unskipped; and a shipped box has its own **On its way** state rather than reading as "Locked".
