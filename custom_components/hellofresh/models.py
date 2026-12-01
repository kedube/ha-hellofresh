"""Pure data models for the HelloFresh integration.

No HTTP, no aiohttp, no BeautifulSoup — just dataclasses and exceptions.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser
import re
from typing import Any
from urllib.parse import urlsplit

from .parsers import (
    as_utc,
    coerce_float,
    coerce_int,
    dict_or_empty,
    http_url_or_none,
    iso_week_label,
    local_today,
    parse_date,
    parse_datetime,
)

# Smallest valid box HelloFresh sells: a week with fewer meals than this has no valid
# box, so it genuinely still needs a selection. Mirrors the client's MIN_MEALS_PER_WEEK; kept as
# a plain module constant here so models.py stays dependency-free (no import from client).
MIN_MEALS_PER_WEEK = 2

# A payment problem is reported for boxes still to come and for boxes delivered at most this
# many days ago: long enough to cover a charge HelloFresh retries after delivery.
PAYMENT_PROBLEM_LOOKBACK_DAYS = 14
# The status of a box whose week HelloFresh marks PAYMENT_FAILED. The ledger's own statuses
# (``failed``, ``chargeback``) are reported as they are.
PAYMENT_PROBLEM_WEEK_FLAGGED = "payment_failed"
# Which status a box shows when both sources name it: a chargeback (money taken back) says
# more than a failed charge, which says more than the week's flag.
_PAYMENT_PROBLEM_RANK = {PAYMENT_PROBLEM_WEEK_FLAGGED: 0, "failed": 1, "chargeback": 2}

# The wallet statuses of a weekly discount that counts for a week: applied to it, else
# available to it, in that order (see next_box_discount_for).
ACTIVE_BENEFIT_STATUSES = ("applied", "available")

# How HelloFresh's apps name their seasonal boxes, in their texts for each
# ("seasonal.<handle>"): seasonal-thanksgiving-turkey-2023, seasonal-christmas-box,
# thanksgiving-menu, mothersday-brunch, grilling-surfturf, brunch-box.
_SEASONAL_HANDLE_RE = re.compile(
    r"^(?:(?:seasonal|thanksgiving|christmas|holiday|mothersday|grilling)(?:-|$)|brunch-box$)",
    re.IGNORECASE,
)


def _coerce_number(value: Any) -> float | None:
    """Return a float for numeric input, else None. Bools are rejected (bool is an int)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _iso_duration_to_seconds(value: Any) -> int | None:
    """Convert an ISO-8601 duration like ``PT45M`` / ``PT1H30M`` / ``PT30S`` to seconds.

    Anything unparseable, or a zero duration, yields None rather than a misleading zero.
    Recipe-step timers need the seconds; recipe-level times go through the minutes wrapper.
    """
    if not isinstance(value, str):
        return None
    match = re.fullmatch(
        r"P(?:(?P<days>\d+)D)?"
        r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?",
        value.strip(),
        re.IGNORECASE,
    )
    if match is None:
        return None
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    total = ((days * 24 + hours) * 60 + minutes) * 60 + seconds
    return total or None


def _iso_duration_to_minutes(value: Any) -> int | None:
    """Convert an ISO-8601 duration like ``PT45M`` / ``PT1H30M`` to whole minutes.

    Cookbook, catalog, AND (as of 2026-W35) the authenticated weekly-menu payloads all
    express times this way — normalizers coerces int-first, then falls back to this. Only
    hours and minutes appear in practice; a sub-minute remainder is dropped, and anything
    unparseable (or under a minute) yields None rather than a misleading zero.
    """
    seconds = _iso_duration_to_seconds(value)
    return (seconds // 60 or None) if seconds is not None else None


# The retired CloudFront distribution HelloFresh payloads still link to (`imageLink`, step
# `link`, ingredient `imageURL`, `iconLink`). It answers HTTP 502 for every path (re-checked
# 2026-09-28), so a URL on it is never worth rendering: no photo beats a broken one.
_DEAD_IMAGE_HOST = "d3hvwccx09j84u.cloudfront.net"


def _usable_image_url(candidates: Sequence[Any], image_base: str | None) -> str | None:
    """Return the first photo URL a card can load, trying a payload's image fields in order.

    Payloads disagree on which field holds a working photo. The menu's `image` is a full URL
    on the working host; the recipe service and menus-service offer a bare `imagePath` beside
    a dead-CloudFront `imageLink`; customer-complaints has only a bare `image_path`. So: an
    absolute http(s) URL is used as-is unless it is on the retired CloudFront host, and a bare
    path ("/image/x.jpg") is joined to ``image_base`` (skipped without one — no card can render
    it). None when nothing usable remains.
    """
    for value in candidates:
        if not isinstance(value, str) or not value.strip():
            continue
        value = value.strip()
        if http_url_or_none(value) is not None:
            if urlsplit(value).hostname != _DEAD_IMAGE_HOST:
                return value
        elif value.startswith("/") and image_base:
            return f"{image_base.rstrip('/')}{value}"
    return None


class _RichTextParser(HTMLParser):
    """Collect HelloFresh step HTML as paragraphs of ``(text, bold)`` pieces.

    `<p>` / `<li>` / `<br>` (and list containers) start a new paragraph; `<strong>` / `<b>` set
    bold. Every other tag — the colour spans HelloFresh wraps 4-serving quantities in — is
    dropped and its text kept, except `<script>`/`<style>`, whose content is dropped too.
    """

    _BLOCK = frozenset({"p", "li", "br", "div", "ul", "ol"})
    _BOLD = frozenset({"strong", "b"})
    _SKIP = frozenset({"script", "style"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[list[tuple[str, bool]]] = [[]]
        self._bold = 0
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif tag in self._BLOCK:
            self._break()
        elif tag in self._BOLD:
            self._bold += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCK:
            self._break()
        elif tag in self._BOLD and self._bold:
            self._bold -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.paragraphs[-1].append((data, self._bold > 0))

    def _break(self) -> None:
        if self.paragraphs[-1]:
            self.paragraphs.append([])


def _rich_paragraphs(html: Any) -> list[list[dict[str, Any]]]:
    """Reduce a step's ``instructionsHTML`` to paragraphs of ``{text, bold}`` runs.

    The cards never render HelloFresh's HTML: only text and a bold flag survive, and the card
    escapes the text like any other string. Whitespace is collapsed the way a browser would,
    and a whitespace-only run joins its neighbour, so "<strong>sliced</strong> <strong>steak"
    reads as one bold "sliced steak". An empty or unusable input yields [] and the caller falls
    back to the plain instructions.
    """
    if not isinstance(html, str) or not html.strip():
        return []
    parser = _RichTextParser()
    parser.feed(html)
    parser.close()
    paragraphs: list[list[dict[str, Any]]] = []
    for pieces in parser.paragraphs:
        runs: list[dict[str, Any]] = []
        for text, bold in pieces:
            text = re.sub(r"\s+", " ", text)
            if runs and runs[-1]["text"].endswith(" "):
                text = text.lstrip(" ")
            if not text:
                continue
            if runs and (runs[-1]["bold"] == bold or not text.strip()):
                runs[-1]["text"] += text
            else:
                runs.append({"text": text, "bold": bold})
        if runs:
            runs[0]["text"] = runs[0]["text"].lstrip()
            runs[-1]["text"] = runs[-1]["text"].rstrip()
        runs = [run for run in runs if run["text"]]
        if runs:
            paragraphs.append(runs)
    return paragraphs


class HelloFreshError(Exception):
    """Base error for HelloFresh integration.

    ``status`` is the HTTP status of HelloFresh's answer, when the error is one (429 for a rate
    limit); None otherwise. ``detail`` is the log-safe summary of that answer's error body
    (its machine fields only, see ``parsers.safe_error_summary``), when it had one.
    """

    def __init__(self, *args: object, status: int | None = None, detail: str | None = None) -> None:
        super().__init__(*args)
        self.status = status
        self.detail = detail


class HelloFreshAuthError(HelloFreshError):
    """Raised when authentication fails."""


class HelloFreshLoginRejectedError(HelloFreshAuthError):
    """Raised when /gw/login rejects the email/password (HTTP 401/403 from the login API).

    Handled everywhere as the auth failure it is; setup also uses it to tell an unknown email
    from a wrong password (see ``TokenManager.async_email_registered``).
    """


class HelloFreshPasswordResetRequiredError(HelloFreshLoginRejectedError):
    """Raised when /gw/login refuses the password because it has expired.

    HelloFresh answers ``401 {"error": "access_denied_password_must_be_rotated"}``; its Android
    app then says the password has expired and to follow the instructions emailed to update it.
    Setup shows the same advice instead of "wrong password".
    """


class HelloFreshNoMenuError(HelloFreshError):
    """Raised when HelloFresh has no menu for a week yet, so its meals can't be chosen.

    An ordinary state of a week far ahead, not a missing capability: unlike
    HelloFreshNotImplementedError it raises no "write actions unavailable" repair.
    """


class HelloFreshNoSubscriptionError(HelloFreshError):
    """Raised when a valid sign-in has no HelloFresh subscription to read.

    Not an authentication failure: the credentials worked, so asking for them again cannot
    help. Setup says so in its own words, and a poll treats it as an ordinary failed update.
    """


class HelloFreshRateLimitedError(HelloFreshError):
    """Raised when HelloFresh answers 429 Too Many Requests.

    For sign-in it is a temporary lockout after too many attempts, and the integration stops
    posting the password until it should be over, since each new attempt can extend it. For an
    account read it ends the poll (the last good data stays): every further request would only
    add to the load HelloFresh is refusing. Transient either way.
    """


class HelloFreshBotBlockedError(HelloFreshError):
    """Raised when HelloFresh's bot protection rejects a sign-in before it reaches the login API.

    Transient like any HelloFreshError (never a credential rejection), but distinct so setup
    can say so and point at the access-token path instead of a generic "could not connect".
    """


class HelloFreshNotImplementedError(HelloFreshError):
    """Raised when the underlying HelloFresh API call is not wired yet."""


class HelloFreshInvalidRequestError(HelloFreshError):
    """Raised when a change can't work as asked, before anything is sent to HelloFresh.

    An unknown week, a week that can no longer be changed, a box size HelloFresh doesn't sell:
    the caller's input is the problem, so the services report it as a ServiceValidationError
    rather than as an outage or a missing endpoint.
    """


@dataclass(slots=True)
class HelloFreshRecipe:
    """Recipe information for a menu week."""

    recipe_id: str
    name: str
    preference: str | None = None
    is_selected: bool = False
    # How many servings of this meal are currently selected (HelloFresh's per-recipe quantity).
    # 0/None when not selected; typically 1, or 2+ for a doubled portion.
    selected_quantity: int | None = None
    # Course index within the week's menu (the cart's ``recipeIndexes`` unit). HelloFresh
    # identifies a selection by this index, not the recipe id, and the same dish can appear
    # under several ids/indexes (portion variants), so the index is the robust key for
    # building meal-selection writes and for a dashboard card to round-trip selections.
    course_index: int | None = None
    image_url: str | None = None
    # Short promo clip for the dish, from the menu payload's `recipe.videoLink`. Only a handful
    # of meals per week carry one (~5-20 of 400+), and the field is absent — not null — on meals
    # without one. Past weeks CAN carry one: the past-deliveries payload puts the field on the
    # meal itself rather than under `recipe` (see _recipe_node), so delivered meals keep their
    # clip. The card must still always fall back to `image_url` — most meals have no video, and
    # formats are mixed (.mp4 and .mov), with .mov unplayable in Chrome/Firefox.
    video_url: str | None = None
    description: str | None = None
    ingredients: list[str] = field(default_factory=list)
    allergens: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    nutrition: dict[str, str] = field(default_factory=dict)
    cook_time_minutes: int | None = None
    prep_time_minutes: int | None = None
    total_time_minutes: int | None = None
    calories_kcal: float | None = None
    protein_g: float | None = None
    difficulty: str | None = None
    # Per-serving surcharge for premium/variant meals (e.g. "+$7.99/serving"), from the menu
    # item's `charge` object, plus the raw cents amount for comparisons. These distinguish
    # otherwise same-named portion/premium variants that the catalog lists separately.
    surcharge_label: str | None = None
    surcharge_cents: int | None = None
    # Menu badge text (e.g. "Premium Picks"), from `recipe.label.text`, plus HelloFresh's own
    # badge colors (`label.foregroundColor`/`backgroundColor`, "#RRGGBB") so cards can paint
    # the badge the way the website does instead of a one-size-fits-all pill.
    badge: str | None = None
    badge_foreground: str | None = None
    badge_background: str | None = None
    # Human-readable modifier that names how this variant differs from the base dish, from the
    # menu's `modularity` block (e.g. "2x Bacon", "Ground Turkey", "Added Broccoli"). This is the
    # clearest distinguisher for same-named variants whose price/nutrition look identical.
    variation_title: str | None = None
    # The `course_index` of the base dish this recipe is a variant of (the modularity group's
    # `defaultCourseIndex`). Every variant in a group — including the base itself and protein
    # swaps that carry a different NAME (Salmon vs. Cod) — shares this key, so the meal planner
    # card can group a dish's variants together even when their names differ. None when the meal
    # is not part of any variant group.
    variation_group: int | None = None
    # Where this option sits in the website's customization list for its dish (0-based, the
    # modularity `variations` order), so a card lists a dish's options the way the site does.
    # None on a base dish and on meals without options.
    variation_order: int | None = None
    # The option's ingredient photo (the swapped-in protein or vegetable) from the same
    # modularity entry, rebased off the retired CloudFront host onto the working one.
    variation_image_url: str | None = None
    # On a base dish that has options: what the website calls the unchanged version in its
    # customization list ("No Change", "No Protein", or the base protein, e.g. "Ground Beef").
    variation_default_title: str | None = None
    # Sold out for this week, so it cannot be chosen. Only the menus-service catalog carries
    # this (the delivery-menu endpoint omits it entirely), and HelloFresh sets `isHidden`
    # alongside it — the website drops such meals from the grid rather than showing them
    # greyed out. Surfaced rather than silently dropped so a card can explain why a meal it
    # previously showed has gone, and so a selection write can refuse it up front instead of
    # being rejected by the server. Neither flag is set on a meal already in the customer's
    # box, which HelloFresh holds for them.
    is_sold_out: bool = False
    is_hidden: bool = False
    # Actual per-serving price of the meal, from the delivery menu's `itemPrice` (distinct
    # from `surcharge_*`, which is only the premium *uplift* over a classic meal). HelloFresh
    # sends money as protobuf-style {units, nanos}; both a cents integer and a display float
    # are kept so callers don't have to reassemble it.
    price_cents: int | None = None
    price: float | None = None
    currency: str | None = None
    # "premium" / "classic" — HelloFresh's own pricing tier for the meal.
    price_group: str | None = None
    # Menu grouping for add-on style items ("appetizers", "desserts", ...).
    related_category: str | None = None
    # How many times this dish has previously been delivered to the customer, and the ISO week
    # of the most recent one — HelloFresh's own "you've had this before" signal, from
    # `recipe.feedback`. Absent for dishes never delivered.
    delivered_count: int | None = None
    last_delivered_week: str | None = None
    # The customer's own star rating for the dish, when they have rated it. `feedback` carries
    # EITHER the delivery-history pair above OR this rating pair, never both at once.
    rating: int | None = None
    rating_scale: int | None = None
    # Whether this dish is bookmarked in the customer's cookbook. Resolved by cross-referencing
    # the week's recipe ids against the cookbook search endpoint, which is a *filter* (you send
    # candidate ids, it returns the subset that is bookmarked) rather than a list endpoint —
    # so this is only populated when that lookup ran and succeeded. None means "not looked up",
    # which is deliberately distinct from False ("looked up, not a favorite") so the card can
    # hide the heart entirely rather than render a misleading empty one.
    is_favorite: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialize recipe data for Home Assistant state attributes."""
        return {
            "recipe_id": self.recipe_id,
            "name": self.name,
            "preference": self.preference,
            "is_selected": self.is_selected,
            "selected_quantity": self.selected_quantity,
            "course_index": self.course_index,
            "image_url": self.image_url,
            "video_url": self.video_url,
            "description": self.description,
            "ingredients": self.ingredients,
            "allergens": self.allergens,
            "tags": self.tags,
            "nutrition": self.nutrition,
            "cook_time_minutes": self.cook_time_minutes,
            "prep_time_minutes": self.prep_time_minutes,
            "total_time_minutes": self.total_time_minutes,
            "calories_kcal": self.calories_kcal,
            "protein_g": self.protein_g,
            "difficulty": self.difficulty,
            "surcharge_label": self.surcharge_label,
            "surcharge_cents": self.surcharge_cents,
            "badge": self.badge,
            "badge_foreground": self.badge_foreground,
            "badge_background": self.badge_background,
            "variation_title": self.variation_title,
            "variation_group": self.variation_group,
            "variation_order": self.variation_order,
            "variation_image_url": self.variation_image_url,
            "variation_default_title": self.variation_default_title,
            "is_favorite": self.is_favorite,
            "is_sold_out": self.is_sold_out,
            "is_hidden": self.is_hidden,
            "price_cents": self.price_cents,
            "price": self.price,
            "currency": self.currency,
            "price_group": self.price_group,
            "related_category": self.related_category,
            "delivered_count": self.delivered_count,
            "last_delivered_week": self.last_delivered_week,
            "rating": self.rating,
            "rating_scale": self.rating_scale,
        }


@dataclass(slots=True)
class HelloFreshMarketItem:
    """A HelloFresh Market add-on (appetizer, side, dessert, protein, etc.) for a week.

    Distinct from a meal recipe: market items are billed per-quantity extras, identified in the
    cart by their ``index``/``sku`` and ordered with a quantity up to ``max_quantity``.
    """

    item_id: str
    name: str
    # The underlying HelloFresh recipe id, when the add-on has one — market items DO carry a
    # normal 24-hex recipe id, so the full recipe (ingredients, steps) can be looked up like a
    # meal's. Distinct from `item_id`, which falls back to the index and therefore cannot be
    # handed to the recipe-detail API.
    recipe_id: str | None = None
    # Cart selection unit for extras (mirrors a meal's course_index).
    index: int | None = None
    sku: str | None = None
    group_type: str | None = None  # appetizer / breakfast / dessert / protein / ...
    image_url: str | None = None
    description: str | None = None
    category: str | None = None
    tags: list[str] = field(default_factory=list)
    nutrition: dict[str, str] = field(default_factory=dict)
    calories_kcal: float | None = None
    # Base (single-unit) price in cents and a derived display amount in major units.
    price_cents: int | None = None
    price: float | None = None
    # The Market catalog prices items in bare minor units, with no currency of its own, so this
    # is the currency the week's meals are priced in, else the market's (assigned by the
    # normalizer's _apply_market_items). None on a history item, which has no price either.
    currency: str | None = None
    max_quantity: int | None = None
    is_selected: bool = False
    # This week's quantity. preselected_quantity is the recurring quantity carried week to week;
    # a change for this week is written as `oneOffQuantity` (the week's whole quantity), with
    # the recurring quantity sent unchanged.
    selected_quantity: int | None = None
    preselected_quantity: int | None = None
    is_locked: bool = False
    is_sold_out: bool = False
    # Meal (course) indexes a pairing add-on is linked to, re-sent with its selection.
    courses: list[int] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        """Serialize market-item data for the get_weeks response / dashboard card."""
        return {
            "item_id": self.item_id,
            "recipe_id": self.recipe_id,
            "name": self.name,
            "index": self.index,
            "sku": self.sku,
            "group_type": self.group_type,
            "image_url": self.image_url,
            "description": self.description,
            "category": self.category,
            "tags": self.tags,
            "nutrition": self.nutrition,
            "calories_kcal": self.calories_kcal,
            "price_cents": self.price_cents,
            "price": self.price,
            "currency": self.currency,
            "max_quantity": self.max_quantity,
            "is_selected": self.is_selected,
            "selected_quantity": self.selected_quantity,
            "preselected_quantity": self.preselected_quantity,
            "is_locked": self.is_locked,
            "is_sold_out": self.is_sold_out,
            "courses": self.courses,
        }


@dataclass(slots=True)
class HelloFreshWeek:
    """Customer week/menu selection state."""

    week_id: str
    display_name: str
    subscription_id: str | None = None
    delivery_date: date | None = None
    # The moment the box was ACTUALLY delivered, from the deliveries payload's
    # ``tracking.delivery_date`` — a real carrier timestamp, unlike ``delivery_date`` which is
    # the scheduled day. Only set for DELIVERED weeks (before delivery the same field holds a
    # scheduled-noon placeholder). Full datetime (with offset) so the frontend can render the
    # date in the viewer's timezone — an evening ET delivery is already the next day in UTC.
    delivered_at: datetime | None = None
    selection_deadline: datetime | None = None
    status: str | None = None
    # HelloFresh could not take the payment for this box: the week's own ``status`` is
    # ``PAYMENT_FAILED``. Kept apart from ``status``, which prefers the box's live ``state``
    # and so would hide it.
    payment_failed: bool = False
    meals_required: int | None = None
    meals_selected: int | None = None
    is_skipped: bool = False
    # True when HelloFresh auto-selected this week's meals from the food profile (the menu's
    # week-level ``mealsPreselected`` flag) instead of the customer choosing them — the UI's
    # "We picked N meals we thought you'd like" state.
    meals_preselected: bool = False
    recipes: list[HelloFreshRecipe] = field(default_factory=list)
    market_items: list[HelloFreshMarketItem] = field(default_factory=list)
    # The website's menu sections, from the menu payload's `categories` block: each row is
    # {name, slug, recipe_ids} with the ids drawn from the section's own items plus its
    # subcategories' (a section like "Featured" lists ONLY subcategories). Menu-payload weeks
    # only; empty for history-sourced weeks. Lets the meal-planner card offer the same
    # section browsing the site's menu page grew, without re-deriving sections from tags.
    menu_categories: list[dict[str, Any]] = field(default_factory=list)
    # The website's filter panel definitions, from the menu payload's `filters` block: each
    # row is {name, slug, choice, options: [{name, slug, default}]} where `slug` is the query
    # param the server-side ``/gw/my-deliveries/courses`` filter accepts (`cuisine`,
    # `dish-type`, `exclude-allergens`, ...) and `choice` its combination rule (MULTI-OR,
    # MULTI-AND, SINGLE). Menu-payload weeks only. Lets the meal-planner card build the same
    # chips the site shows, and resolve them through `hellofresh.get_menu_courses`.
    menu_filters: list[dict[str, Any]] = field(default_factory=list)
    # Wallet promises HelloFresh will apply to this box (``/gw/customer-wallet/v2/
    # benefit-distribution``): the "weekly discount" — e.g. a $10-off-premium-meals voucher —
    # as ``{promise_id, voucher_code, applies_to, amount, amount_type, currency, label,
    # status, expires_at, one_time}``. Bounded (a handful at most), so it rides in the summary.
    benefits: list[dict[str, Any]] = field(default_factory=list)
    source: str = "account"
    menu_title: str | None = None
    slot_label: str | None = None
    shipping_method: str | None = None
    box_size: str | None = None
    # How many people this week's own box is for (its ``product.specs.size``, else the people
    # segment of its handle). A week can be resized apart from the plan, so this can differ
    # from the subscription's ``servings``.
    servings: int | None = None
    sub_status: str | None = None
    # The day HelloFresh moved the box to, while its ``subStatus`` is DELAYED or EARLY (the
    # new date is the week's ``tracking.delivery_date``). ``delivery_date`` stays the day it
    # was scheduled for.
    revised_delivery_date: date | None = None
    delivery_state: str | None = None
    actionable: bool = False
    prepaid: bool = False
    delivery_blocked: bool = False
    holiday_delivery_date: date | None = None
    holiday_message: str | None = None
    holiday_shift_visible: bool = False
    allowed_actions: dict[str, bool] = field(default_factory=dict)
    available_one_off_options: list[dict[str, str | None]] = field(default_factory=list)
    # Excluded from equality: the coordinator's always_update=False deep-compares each poll's
    # HelloFreshAccountData against the last, and this dict holds the full raw delivery payload
    # plus (for merged weeks) the menu's blocks under "_menu_payload" — the dish options,
    # the Market catalog, sections and filters, hundreds of KB of nested dicts. Comparing them
    # field-by-field every unchanged poll is pure cost; the normalized scalar fields above
    # already capture every change that should notify listeners.
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def is_paused(self) -> bool:
        """Return True when the week's subscription is paused — its box never ships.

        A paused week can still carry HelloFresh's auto-fill picks in the payload, but those
        are phantom selections (nothing ships), so paused weeks are excluded from the
        "needs selection" / "preselected" signals, matching the meal-planner card's
        ``_isPaused`` treatment.
        """
        return (self.status or "").strip().upper() == "PAUSED"

    @property
    def selection_deadline_passed(self) -> bool:
        """Return True when the week's selection deadline is known and already behind us."""
        if self.selection_deadline is None:
            return False
        return as_utc(self.selection_deadline) <= datetime.now(UTC)

    @property
    def is_editable(self) -> bool:
        """Return True while the customer can still change this week's meal selection.

        The same rule as the HelloFresh card's ``isWeekEditable`` (``www/hellofresh-card-logic.js``,
        which also counts a paused week as skipped): the API must allow meal swaps
        (``allowed_actions.mealSwap``), the week must not be skipped, and the selection
        deadline (when known) must not have passed. Keeping the two in lockstep is what
        guarantees the "Weeks preselected by HelloFresh" sensor and the card's "Needs your
        picks" list agree.
        """
        if self.is_skipped:
            return False
        if not self.allowed_actions.get("mealSwap"):
            return False
        return not self.selection_deadline_passed

    @property
    def needs_selection(self) -> bool:
        """Return True when the week still needs the customer's attention for meal choices.

        A week needs attention when it is still EDITABLE (see ``is_editable``) and either:
          * HelloFresh AUTO-PICKED the meals (``meals_preselected``) and the customer hasn't
            overridden them — the app's "we picked these, review them" state; or
          * the selection is below the smallest valid box (< ``MIN_MEALS_PER_WEEK``), e.g. an
            untouched week with 0 meals.

        Crucially it does NOT fire merely because ``meals_selected < meals_required``: a customer
        can deliberately RESIZE a week to fewer meals than their base plan (e.g. pick 2 on a
        3-meal plan). That is a complete, valid choice — flagging it would be a false "needs
        selection" (it wrongly kept ``binary_sensor.needs_meal_selection`` on).

        Once the week is locked (selection deadline passed, or the API disallows meal swaps)
        there is nothing actionable left — the box ships with whatever is on it — so it no
        longer "needs" anything. This keeps ``binary_sensor.needs_meal_selection`` and the
        meal-planner card's banner (which only prompts for editable weeks) in agreement.
        Past and paused weeks are never counted for the same reason: a shipped box can't be
        changed and a paused box never ships.
        """
        if not self.is_editable or self.is_paused:
            return False
        if self.delivery_date is not None and self.delivery_date < local_today():
            return False
        if self.meals_selected is None:
            return False
        if self.meals_selected < MIN_MEALS_PER_WEEK:
            return True
        return self.meals_preselected

    @property
    def auto_picked(self) -> bool:
        """Return True when HelloFresh auto-picked this week's meals AND that is still fixable.

        Driven by the menu's week-level ``mealsPreselected`` flag, gated on ``is_editable``:
        once the selection deadline passes the box ships with the auto-picks regardless, so
        the week stops counting toward "Weeks preselected by HelloFresh" — the sensor is a
        call to action, and matches the card's banner (which only prompts for editable
        weeks). The per-week informational flag remains available as ``meals_preselected``
        (and the "Next delivery preselected" sensor). Skipped, paused, and past weeks are
        never counted — no box ships (or it already shipped), so there is nothing to act on.
        """
        if not self.meals_preselected or self.is_paused or not self.is_editable:
            return False
        return not (self.delivery_date is not None and self.delivery_date < local_today())

    @property
    def selection_progress(self) -> str | None:
        """Return human-friendly meal selection progress."""
        if self.meals_required is None or self.meals_selected is None:
            return None
        return f"{self.meals_selected}/{self.meals_required}"

    @property
    def market_items_selected(self) -> int:
        """Return the number of distinct HelloFresh Market add-ons selected for this week."""
        return sum(1 for item in self.market_items if item.is_selected)

    def as_summary_dict(self) -> dict[str, Any]:
        """Serialize week metadata WITHOUT the heavy per-recipe / action lists.

        A week's ``recipes`` catalog (now populated from the authenticated menu API) is by
        far the largest part of ``as_dict`` and can exceed Home Assistant's 16 KB per-state
        recorder attribute cap on its own. Sensors that attach a single week as context only
        need its scalar metadata (dates, deadline, counts, slot), so they use this lighter
        form. The full recipe list remains available on the ``next_selection_deadline``
        sensor's ``weeks`` attribute for the per-week dashboard table.
        """
        return {
            "week_id": self.week_id,
            "display_name": self.display_name,
            "subscription_id": self.subscription_id,
            "delivery_date": self.delivery_date.isoformat() if self.delivery_date else None,
            "delivered_at": self.delivered_at.isoformat() if self.delivered_at else None,
            "selection_deadline": (
                self.selection_deadline.isoformat() if self.selection_deadline else None
            ),
            "status": self.status,
            "meals_required": self.meals_required,
            "meals_selected": self.meals_selected,
            "selection_progress": self.selection_progress,
            "is_skipped": self.is_skipped,
            "needs_selection": self.needs_selection,
            "meals_preselected": self.meals_preselected,
            "auto_picked": self.auto_picked,
            "is_editable": self.is_editable,
            "source": self.source,
            "menu_title": self.menu_title,
            "slot_label": self.slot_label,
            "shipping_method": self.shipping_method,
            "box_size": self.box_size,
            "servings": self.servings,
            "sub_status": self.sub_status,
            "revised_delivery_date": (
                self.revised_delivery_date.isoformat() if self.revised_delivery_date else None
            ),
            "delivery_state": self.delivery_state,
            "actionable": self.actionable,
            "prepaid": self.prepaid,
            "delivery_blocked": self.delivery_blocked,
            "holiday_delivery_date": (
                self.holiday_delivery_date.isoformat() if self.holiday_delivery_date else None
            ),
            "holiday_message": self.holiday_message,
            "holiday_shift_visible": self.holiday_shift_visible,
            # Small list of alternative delivery-date options (handle + date) for the week.
            # Kept in the summary because it is bounded and useful for "move my box" flows;
            # it is nowhere near the per-recipe payload that forced the recipe-free summary.
            "available_one_off_options": self.available_one_off_options,
            "benefits": self.benefits,
        }

    def as_dict(self) -> dict[str, Any]:
        """Serialize full week data (including recipes) for state attributes."""
        return {
            **self.as_summary_dict(),
            "allowed_actions": self.allowed_actions,
            "recipes": [recipe.as_dict() for recipe in self.recipes],
            "market_items": [item.as_dict() for item in self.market_items],
            "menu_categories": self.menu_categories,
            "menu_filters": self.menu_filters,
        }


@dataclass(slots=True)
class HelloFreshOrder:
    """Customer order information."""

    order_id: str
    week_id: str
    status: str
    subscription_id: str | None = None
    delivery_date: date | None = None
    tracking_url: str | None = None
    tracking_number: str | None = None
    tracking_status: str | None = None
    carrier: str | None = None
    # The carrier's own delivery estimate, from the SCM tracking lookup's status history
    # (``est_delivery_time``). Distinct from ``delivery_date``, which is HelloFresh's scheduled
    # noon anchor: the carrier reports midnight-of-the-estimated-day, so this is a date-precision
    # estimate despite being carried as a timestamp.
    estimated_delivery: datetime | None = None
    # The finer step behind ``tracking_status`` from the same lookup, e.g. ``label_created`` or
    # ``received_at_origin_facility`` while the status is still ``in_transit``.
    tracking_status_detail: str | None = None
    # The carrier's scan history, newest first: ``{time (ISO), status, detail}``.
    tracking_events: list[dict[str, str | None]] = field(default_factory=list)
    # Proof-of-delivery photos (http(s) only) and who signed. Empty for Veho even after
    # delivery; other carriers may fill them.
    delivery_photo_urls: list[str] = field(default_factory=list)
    delivery_signed_by: str | None = None
    total_price: float | None = None
    currency: str | None = None
    slot_label: str | None = None
    # Authoritative total of all billing charges for this delivery (summed per
    # subscription+delivery date from the billing API), the same figure the
    # ``next_box_total_price`` sensor reports. Kept separate from ``total_price`` (which a
    # later cart/calculate estimate may overwrite) so the billed amount is preserved.
    billed_total_price: float | None = None
    billed_total_currency: str | None = None
    # What the billing ledger says was taken off this delivery's charges (the order lines'
    # ``couponMoneyValue`` summed) and the voucher that did it — the realized weekly discount,
    # as opposed to the wallet promise that announces it beforehand.
    discount_amount: float | None = None
    coupon_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialize order data for Home Assistant state attributes."""
        return {
            "order_id": self.order_id,
            "week_id": self.week_id,
            "status": self.status,
            "subscription_id": self.subscription_id,
            "delivery_date": self.delivery_date.isoformat() if self.delivery_date else None,
            "tracking_url": self.tracking_url,
            "tracking_number": self.tracking_number,
            "tracking_status": self.tracking_status,
            "carrier": self.carrier,
            "estimated_delivery": (
                self.estimated_delivery.isoformat() if self.estimated_delivery else None
            ),
            "tracking_status_detail": self.tracking_status_detail,
            "tracking_events": self.tracking_events,
            "delivery_photo_urls": self.delivery_photo_urls,
            "delivery_signed_by": self.delivery_signed_by,
            "total_price": self.total_price,
            "currency": self.currency,
            "billed_total_price": self.billed_total_price,
            "billed_total_currency": self.billed_total_currency,
            "discount_amount": self.discount_amount,
            "coupon_code": self.coupon_code,
            "slot_label": self.slot_label,
        }


def same_box(
    week_id: str,
    subscription_id: str | None,
    other_week_id: str,
    other_subscription_id: str | None,
) -> bool:
    """Return True when two records are about one box: the same week and subscription.

    Week ids are ISO weeks, which two subscriptions on one account share, so the week alone
    does not name a box. A record without a subscription id (some history payloads leave it
    out) matches on the week alone; two records that both carry one must agree.
    """
    return week_id == other_week_id and (
        subscription_id is None
        or other_subscription_id is None
        or subscription_id == other_subscription_id
    )


class WeekLookup:
    """Find the week a record belongs to, by week id and subscription id.

    The one rule for pairing records up (see ``same_box``): an order with its week, a
    delivered-history week with its account week. The week of the same subscription wins;
    only when one side carries no subscription id does the week id alone decide. Among equal
    matches the last week given wins.
    """

    def __init__(self, weeks: Iterable[HelloFreshWeek]) -> None:
        self._by_week_id: dict[str, list[HelloFreshWeek]] = {}
        for week in weeks:
            self._by_week_id.setdefault(week.week_id, []).append(week)

    def find(self, week_id: str, subscription_id: str | None) -> HelloFreshWeek | None:
        """Return the week for ``week_id`` and ``subscription_id``, or None."""
        candidates = self._by_week_id.get(week_id, ())
        for week in reversed(candidates):
            if week.subscription_id == subscription_id:
                return week
        for week in reversed(candidates):
            if week.subscription_id is None or subscription_id is None:
                return week
        return None


@dataclass(slots=True)
class HelloFreshSubscription:
    """HelloFresh subscription/account plan metadata."""

    subscription_id: str
    account_id: str | None = None
    locale: str | None = None
    status: str | None = None
    display_name: str | None = None
    plan_name: str | None = None
    meals_required: int | None = None
    servings: int | None = None
    delivery_address: str | None = None
    box_size: str | None = None
    shipping_method: str | None = None
    delivery_weekday: int | None = None
    preset: str | None = None
    # The active plan preference (e.g. "quick", "veggie") HelloFresh uses to auto-preselect
    # meals — resolved from unified-preferences/profile-service and written back onto the raw
    # payload by the client, falling back to ``preset`` when the resolved value isn't available.
    plan_preference: str | None = None
    next_delivery: date | None = None
    next_delivery_week: str | None = None
    next_cutoff_date: datetime | None = None
    next_modifiable_delivery_date: date | None = None
    next_modifiable_delivery_week: str | None = None
    next_delivery_time: str | None = None
    payment_method: str | None = None
    payment_gateway: str | None = None
    recent_payment_date: date | None = None
    next_payment_date: date | None = None
    coupon_code: str | None = None
    loyalty_boxes_received: int | None = None
    loyalty_boxes_until_next_freebie: int | None = None
    # Excluded from equality (see HelloFreshWeek.raw): holds the raw subscription payload,
    # deep-compared each unchanged poll under the coordinator's always_update=False otherwise.
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    def as_dict(self) -> dict[str, Any]:
        """Serialize subscription metadata for attributes and diagnostics."""
        return {
            "subscription_id": self.subscription_id,
            "account_id": self.account_id,
            "locale": self.locale,
            "status": self.status,
            "display_name": self.display_name,
            "plan_name": self.plan_name,
            "meals_required": self.meals_required,
            "servings": self.servings,
            "delivery_address": self.delivery_address,
            "box_size": self.box_size,
            "shipping_method": self.shipping_method,
            "delivery_weekday": self.delivery_weekday,
            "preset": self.preset,
            "plan_preference": self.plan_preference,
            "next_delivery": self.next_delivery.isoformat() if self.next_delivery else None,
            "next_delivery_week": self.next_delivery_week,
            "next_cutoff_date": (
                self.next_cutoff_date.isoformat() if self.next_cutoff_date else None
            ),
            "next_modifiable_delivery_date": (
                self.next_modifiable_delivery_date.isoformat()
                if self.next_modifiable_delivery_date
                else None
            ),
            "next_modifiable_delivery_week": self.next_modifiable_delivery_week,
            "next_delivery_time": self.next_delivery_time,
            "payment_method": self.payment_method,
            "payment_gateway": self.payment_gateway,
            "recent_payment_date": (
                self.recent_payment_date.isoformat() if self.recent_payment_date else None
            ),
            "next_payment_date": (
                self.next_payment_date.isoformat() if self.next_payment_date else None
            ),
            "coupon_code": self.coupon_code,
            "loyalty_boxes_received": self.loyalty_boxes_received,
            "loyalty_boxes_until_next_freebie": self.loyalty_boxes_until_next_freebie,
        }

    # ---- several subscriptions on one account ------------------------------------------------
    #
    # As HelloFresh's own apps tell an account's subscriptions apart (Android
    # ``SubscriptionFilters`` and ``Subscription``; see the API findings, "Several subscriptions
    # on one account"). A seasonal box (Thanksgiving, Christmas) is a subscription of its own.

    @property
    def family_handle(self) -> str | None:
        """The product family's handle (``classic-box-unified``)."""
        handle = _product_family(self.raw).get("handle")
        return str(handle) if handle else None

    @property
    def family_tags(self) -> frozenset[str]:
        """The product family's tags as the app names them (``SEASONAL``, ``WINE_CLUB``).

        How the API spells them hasn't been seen: a tag is read from a string or from an object's
        ``type``, ``name`` or ``handle``, upper-cased, with dashes and spaces as underscores.
        """
        tags = _product_family(self.raw).get("tags")
        names: set[str] = set()
        for tag in tags if isinstance(tags, list) else []:
            if isinstance(tag, dict):
                tag = tag.get("type") or tag.get("name") or tag.get("handle")
            if isinstance(tag, str) and tag.strip():
                names.add(re.sub(r"[\s-]+", "_", tag.strip()).upper())
        return frozenset(names)

    @property
    def is_seasonal(self) -> bool:
        """A seasonal box (the app's ``isSeasonal``: its family is tagged ``SEASONAL``).

        That tag hasn't been seen in a payload, so a product family or product type whose
        handle names a seasonal box the way the apps do (``seasonal-thanksgiving-turkey-2023``,
        ``thanksgiving-menu``, ``mothersday-brunch``) counts as one too.
        """
        if "SEASONAL" in self.family_tags:
            return True
        product_type = self.raw.get("productType")
        handles = (
            self.family_handle,
            product_type.get("handle") if isinstance(product_type, dict) else None,
        )
        return any(
            isinstance(handle, str) and _SEASONAL_HANDLE_RE.match(handle.strip())
            for handle in handles
        )

    @property
    def is_canceled(self) -> bool:
        """The subscription was cancelled: ``canceledAt`` is set, or a status says so.

        The subscriptions read has no status (it is worked out from ``canceledAt``), but one a
        region sends is taken as it is, in either spelling and any case.
        """
        status = (self.status or "").strip().lower()
        return bool(self.raw.get("canceledAt")) or status in {"cancelled", "canceled"}

    @property
    def is_accessible(self) -> bool:
        """A delivery is coming and the subscription isn't blocked (the app's ``isAccessible``)."""
        coming = bool(self.raw.get("nextDelivery")) or self.next_delivery is not None
        return coming and not self.raw.get("isBlocked")

    @property
    def is_main_kind(self) -> bool:
        """A meal kit, not a seasonal box, wine or the ``vms`` family the apps set apart."""
        return (
            not self.is_seasonal
            and not self.family_tags & {"WINE", "WINE_CLUB"}
            and self.family_handle != "vms"
        )

    @property
    def is_switchable(self) -> bool:
        """One of the subscriptions the apps let the customer switch between.

        Their ``multiSubscriptionEligible``: not seasonal, accessible, not cancelled, and not the
        ``vms`` family. An account is shown one subscription at a time only with two of these.
        """
        return (
            not self.is_seasonal
            and self.is_accessible
            and not self.is_canceled
            and self.family_handle != "vms"
        )

    @property
    def main_rank(self) -> int:
        """Where the subscription goes in the account's list: the main subscription first.

        As the apps choose the current subscription when the customer hasn't: a meal kit that
        isn't cancelled (0), then one with a delivery coming (1), then the rest (2), and a
        cancelled one last (3).
        """
        if self.is_canceled:
            return 3
        if self.is_main_kind:
            return 0
        if self.is_accessible:
            return 1
        return 2


def _product_family(raw: dict[str, Any]) -> dict[str, Any]:
    """A raw subscription's ``productType.family``, or an empty dict."""
    product_type = raw.get("productType")
    family = product_type.get("family") if isinstance(product_type, dict) else None
    return family if isinstance(family, dict) else {}


def main_subscription_first(
    subscriptions: Sequence[HelloFreshSubscription],
) -> list[HelloFreshSubscription]:
    """The account's subscriptions with the main one first (see ``main_rank``).

    Everything that reads the primary subscription reads the first one. HelloFresh's order is
    kept within each rank, except that cancelled subscriptions go most recently cancelled first:
    by the moment, as two offsets make text sort wrong, and one without a date last.
    """
    no_date = datetime.min.replace(tzinfo=UTC)

    def _canceled_at(sub: HelloFreshSubscription) -> datetime:
        return parse_datetime(sub.raw.get("canceledAt"), naive_as_utc=True) or no_date

    by_cancellation = sorted(subscriptions, key=_canceled_at, reverse=True)
    order = {id(sub): index for index, sub in enumerate(subscriptions)}
    return sorted(
        by_cancellation,
        key=lambda sub: (sub.main_rank, 0 if sub.main_rank == 3 else order[id(sub)]),
    )


def next_box_discount_for(weeks: Iterable[HelloFreshWeek], today: date) -> dict[str, Any] | None:
    """The next box's weekly discount (``sensor.next_box_discount``), with its ``week_id``.

    The earliest week still to come that will ship and has a discount that counts for it (see
    ACTIVE_BENEFIT_STATUSES): the one applied to it, else the first available. None when no
    week has one.
    """
    candidates = [
        week
        for week in weeks
        if week.delivery_date is not None
        and week.delivery_date >= today
        and not week.is_skipped
        and any(benefit.get("status") in ACTIVE_BENEFIT_STATUSES for benefit in week.benefits)
    ]
    if not candidates:
        return None
    week = min(candidates, key=lambda candidate: (candidate.delivery_date, candidate.week_id))
    benefit = min(
        (b for b in week.benefits if b.get("status") in ACTIVE_BENEFIT_STATUSES),
        key=lambda b: ACTIVE_BENEFIT_STATUSES.index(b["status"]),
    )
    return {**benefit, "week_id": week.week_id}


def next_delivery_billing(
    by_subscription: dict[str, dict[str, Any]],
) -> tuple[float | None, str | None, float | None, str | None]:
    """The next delivery's billed total, its currency, its discount and its order number.

    From each subscription's next billed delivery (``next_delivery_by_subscription``): the
    earliest, with the charges of every subscription delivering that day added up as one
    delivery. All None when there is none.
    """
    if not by_subscription:
        return None, None, None, None
    first = min(by_subscription, key=lambda sub: by_subscription[sub]["delivery_date"])
    day = by_subscription[first]["delivery_date"]
    same_day = [entry for entry in by_subscription.values() if entry["delivery_date"] == day]
    total = sum(entry.get("total") or 0.0 for entry in same_day)
    discount = sum(entry.get("discount") or 0.0 for entry in same_day)
    currency = next((entry["currency"] for entry in same_day if entry.get("currency")), None)
    return (
        round(total, 2) if total else None,
        currency,
        round(discount, 2) if discount else None,
        by_subscription[first].get("order_id"),
    )


@dataclass(slots=True)
class HelloFreshCapabilities:
    """Runtime capabilities and fallbacks observed by the integration."""

    supports_meal_selection: bool = False
    supports_account_menu_api: bool = False
    supports_update_delivery_address: bool = False
    supports_update_delivery_weekday: bool = False
    supports_pause: bool = False
    supports_one_off_change: bool = False
    supports_update_payment_method: bool = False
    supports_donation: bool = False
    using_public_menu_fallback: bool = False
    payload_shape_changed: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def supports_write_actions(self) -> bool:
        """Return True when at least one write path is likely available."""
        return any(
            (
                self.supports_meal_selection,
                self.supports_update_delivery_address,
                self.supports_update_delivery_weekday,
                self.supports_pause,
                self.supports_one_off_change,
                self.supports_update_payment_method,
                self.supports_donation,
            )
        )

    def as_dict(self) -> dict[str, Any]:
        """Serialize capabilities for diagnostics and entity attributes."""
        return {
            "supports_write_actions": self.supports_write_actions,
            "supports_meal_selection": self.supports_meal_selection,
            "supports_account_menu_api": self.supports_account_menu_api,
            "supports_update_delivery_address": self.supports_update_delivery_address,
            "supports_update_delivery_weekday": self.supports_update_delivery_weekday,
            "supports_pause": self.supports_pause,
            "supports_one_off_change": self.supports_one_off_change,
            "supports_update_payment_method": self.supports_update_payment_method,
            "supports_donation": self.supports_donation,
            "using_public_menu_fallback": self.using_public_menu_fallback,
            "payload_shape_changed": self.payload_shape_changed,
            "notes": self.notes,
        }


# HelloFresh's food-profile "taste" section is split into two kinds of fields:
#   • list fields — a flat array of chosen slugs (e.g. exclusions, nutritions).
#   • weighted fields — a {slug: weight} map where weight is +100 (like) or -100 (dislike);
#     a slug absent from the map is "neutral". The web app only ever writes +100/-100.
# Only the weighted fields need naming: build_patch coerces those to the map form and passes
# every other taste field through as the list it is.
FOOD_PROFILE_TASTE_WEIGHTED_FIELDS = (
    "cuisines",
    "flavors",
    "dishTypes",
    "primaryProteins",
)
FOOD_PROFILE_LIKE = 100
FOOD_PROFILE_DISLIKE = -100


@dataclass(slots=True)
class HelloFreshFoodProfileOptions:
    """All selectable food-profile options (the API's ``/profile/options`` catalog).

    This is the universe of choices HelloFresh offers; the customer's actual picks live in
    :class:`HelloFreshFoodProfile`. Stored as the decoded JSON so new option groups appear
    in the dashboard automatically, with the ``_meta`` block (e.g. which fields support a
    "none" choice, the per-diet primary-protein groupings) preserved for the card.
    """

    taste: dict[str, list[Any]] = field(default_factory=dict)
    household: dict[str, list[Any]] = field(default_factory=dict)
    goals: dict[str, list[Any]] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> HelloFreshFoodProfileOptions:
        payload = payload or {}
        return cls(
            taste=dict(payload.get("taste") or {}),
            household=dict(payload.get("household") or {}),
            goals=dict(payload.get("goals") or {}),
            meta=dict(payload.get("_meta") or {}),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "taste": self.taste,
            "household": self.household,
            "goals": self.goals,
            "meta": self.meta,
        }


@dataclass(slots=True)
class HelloFreshDeliveryOption:
    """One selectable delivery day/slot for a plan (from ``/gw/api/delivery_dates_options``).

    Richer than the per-week ``availableOneOffOptions`` (which carries only ``{handle,
    delivery_date}``): this includes the human-readable weekday name, weekday number, price, and
    whether it is the plan's current default — enough to render a full delivery-day picker.
    """

    handle: str
    delivery_name: str | None = None
    delivery_day: int | None = None
    delivery_from: str | None = None
    delivery_to: str | None = None
    price_cents: int | None = None
    is_default: bool = False

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> HelloFreshDeliveryOption | None:
        if not isinstance(raw, dict):
            return None
        handle = raw.get("handle")
        if not handle:
            return None
        return cls(
            handle=str(handle),
            delivery_name=raw.get("deliveryName"),
            delivery_day=raw.get("deliveryDay"),
            delivery_from=raw.get("deliveryFrom"),
            delivery_to=raw.get("deliveryTo"),
            # A number in every capture, but a price sent as a string ("0") must not break
            # the delivery-day picker.
            price_cents=coerce_int(raw.get("priceInCents")),
            is_default=bool(raw.get("isDefault")),
        )

    def as_dict(self) -> dict[str, Any]:
        cents = coerce_float(self.price_cents)
        return {
            "handle": self.handle,
            "delivery_name": self.delivery_name,
            "delivery_day": self.delivery_day,
            "delivery_from": self.delivery_from,
            "delivery_to": self.delivery_to,
            "price_cents": self.price_cents,
            "price": (cents / 100) if cents is not None else None,
            "is_default": self.is_default,
        }


@dataclass(slots=True)
class HelloFreshFavorite:
    """A recipe bookmarked in the customer's cookbook (``/gw/cookbook/v1/internal-recipes``).

    HelloFresh keys bookmarks by ``bookmark_id``, which is the recipe id suffixed with the
    locale (``<recipeId>-en-US``) — the same 24-hex recipe id namespace the weekly menu uses,
    so a menu recipe can be matched to a bookmark by stripping the suffix. ``favorite_id`` is a
    separate server-assigned id returned when the bookmark is created; it identifies the
    bookmark row itself and is what a delete would target.
    """

    bookmark_id: str
    recipe_id: str
    # Server-assigned id of the bookmark row. The search (filter) endpoint returns it alongside
    # bookmark_id; the create endpoint returns it in a much richer body.
    favorite_id: str | None = None
    name: str | None = None
    headline: str | None = None
    description: str | None = None
    image_url: str | None = None
    url: str | None = None
    total_time_minutes: int | None = None
    prep_time_minutes: int | None = None
    calories_kcal: float | None = None
    protein_g: float | None = None
    created_at: datetime | None = None

    @staticmethod
    def recipe_id_from_bookmark(bookmark_id: Any) -> str | None:
        """Strip the ``-<locale>`` suffix off a bookmark id to get the bare recipe id.

        Bookmark ids look like ``694053fe353e00bd89ba2d3e-en-US``. Only the locale tail is
        removed: recipe ids are hex and never contain a hyphen, so splitting on the first
        hyphen is safe and keeps this correct for locales like ``en-US`` that contain one.
        """
        if not isinstance(bookmark_id, str) or not bookmark_id.strip():
            return None
        return bookmark_id.strip().split("-", 1)[0] or None

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> HelloFreshFavorite | None:
        if not isinstance(raw, dict):
            return None
        bookmark_id = raw.get("bookmark_id")
        if not isinstance(bookmark_id, str) or not bookmark_id.strip():
            return None
        recipe_id = cls.recipe_id_from_bookmark(bookmark_id)
        if recipe_id is None:
            return None
        nutrition = dict_or_empty(raw.get("nutrition"))
        return cls(
            bookmark_id=bookmark_id.strip(),
            recipe_id=recipe_id,
            favorite_id=raw.get("id") if isinstance(raw.get("id"), str) else None,
            name=raw.get("title") or raw.get("name"),
            headline=raw.get("headline"),
            description=raw.get("description"),
            # `thumbnail_url` is a full URL; there is no image host to join a bare path to here.
            image_url=_usable_image_url((raw.get("thumbnail_url"), raw.get("image_url")), None),
            url=http_url_or_none(raw.get("url")),
            total_time_minutes=_iso_duration_to_minutes(raw.get("total_time")),
            prep_time_minutes=_iso_duration_to_minutes(raw.get("prep_time")),
            calories_kcal=_coerce_number(nutrition.get("calories")),
            protein_g=_coerce_number(nutrition.get("protein")),
            created_at=parse_datetime(raw.get("created_at"), naive_as_utc=True),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "bookmark_id": self.bookmark_id,
            "recipe_id": self.recipe_id,
            "favorite_id": self.favorite_id,
            "name": self.name,
            "headline": self.headline,
            "description": self.description,
            "image_url": self.image_url,
            "url": self.url,
            "total_time_minutes": self.total_time_minutes,
            "prep_time_minutes": self.prep_time_minutes,
            "calories_kcal": self.calories_kcal,
            "protein_g": self.protein_g,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


@dataclass(slots=True)
class HelloFreshRecipeDetail:
    """A complete recipe from ``/gw/recipes/recipes/{id}`` — steps, ingredients, the lot.

    Distinct from :class:`HelloFreshRecipe` (a menu meal for one delivery week, carrying
    selection state) and :class:`HelloFreshCatalogRecipe` (a browse-listing row). This is the
    full cooking detail, and notably it comes from a plain ``/gw/`` API rather than the
    website's Next.js data URLs — so unlike the browse catalog it needs no build-id scraping.

    ``ingredients`` are merged with the amounts from the matching ``yields`` entry, so each
    line already reads "1.5 tablespoon Sour Cream" for the requested serving count instead of
    forcing every caller to join the two arrays itself.
    """

    recipe_id: str
    name: str
    headline: str | None = None
    description: str | None = None
    slug: str | None = None
    image_url: str | None = None
    video_url: str | None = None
    # Printable recipe-card PDF, when HelloFresh has generated one.
    card_url: str | None = None
    url: str | None = None
    difficulty: int | None = None
    prep_time_minutes: int | None = None
    total_time_minutes: int | None = None
    rating: float | None = None
    ratings_count: int | None = None
    favorites_count: int | None = None
    category: str | None = None
    cuisines: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    # The tags HelloFresh itself badges on the recipe ("Protein Smart"); the rest of `tags` are
    # internal groupings ("latin-american-faves") the website never shows.
    labels: list[str] = field(default_factory=list)
    allergens: list[str] = field(default_factory=list)
    utensils: list[str] = field(default_factory=list)
    # Per-serving values keyed by HelloFresh's label, e.g. {"Fat": "55g"}, in payload order.
    nutrition: dict[str, str] = field(default_factory=dict)
    calories_kcal: float | None = None
    # Serving counts this recipe can be scaled to (from the `yields` array), e.g. [2, 4].
    available_yields: list[int] = field(default_factory=list)
    # The serving count `ingredients` amounts were resolved for.
    servings: int | None = None
    # Each entry: {name, amount, unit, image_url, shipped, allergens: [names]}.
    ingredients: list[dict[str, Any]] = field(default_factory=list)
    # Each entry: {index, instructions, paragraphs, image_url, caption, timers: [{name,
    # seconds}]}. `instructions` is plain text, one line per sub-step; `paragraphs` is the same
    # text as [[{text, bold}]] runs keeping HelloFresh's bold ingredient names (never raw HTML),
    # or [] when the payload has no HTML. image_url/caption are None when the step has no
    # photo; timers is empty when it has none.
    steps: list[dict[str, Any]] = field(default_factory=list)
    is_favorite: bool | None = None

    @classmethod
    def from_api(
        cls,
        raw: dict[str, Any],
        *,
        servings: int | None = None,
        image_base: str | None = None,
    ) -> Any:
        if not isinstance(raw, dict):
            return None
        recipe_id = raw.get("id")
        name = raw.get("name")
        if not isinstance(recipe_id, str) or not isinstance(name, str) or not name.strip():
            return None

        # `imageLink` is the dead CloudFront host; see _usable_image_url.
        image_url = _usable_image_url((raw.get("imagePath"), raw.get("imageLink")), image_base)

        raw_yields = raw.get("yields")
        yields = raw_yields if isinstance(raw_yields, list) else []
        available = sorted(
            {
                int(entry["yields"])
                for entry in yields
                if isinstance(entry, dict) and isinstance(entry.get("yields"), (int, float))
            }
        )
        # Pick the requested serving count when offered, else the smallest available — which
        # is the standard 2-person box and matches what the website shows by default.
        chosen = servings if servings in available else (available[0] if available else None)
        amounts: dict[str, dict[str, Any]] = {}
        for entry in yields:
            if not isinstance(entry, dict) or entry.get("yields") != chosen:
                continue
            for line in entry.get("ingredients") or []:
                if isinstance(line, dict) and isinstance(line.get("id"), str):
                    amounts[line["id"]] = line

        # Ingredients reference allergens by id; the names live on the recipe's own list.
        allergen_names = {
            a["id"]: a["name"]
            for a in raw.get("allergens") or []
            if isinstance(a, dict)
            and isinstance(a.get("id"), str)
            and isinstance(a.get("name"), str)
        }
        ingredients: list[dict[str, Any]] = []
        for item in raw.get("ingredients") or []:
            if not isinstance(item, dict):
                continue
            amount_line = amounts.get(str(item.get("id")), {})
            contains = [
                allergen_names[ref] if isinstance(ref, str) else ref.get("name")
                for ref in item.get("allergens") or []
                if (isinstance(ref, str) and ref in allergen_names)
                or (isinstance(ref, dict) and isinstance(ref.get("name"), str))
            ]
            ingredients.append(
                {
                    "name": item.get("name"),
                    "amount": amount_line.get("amount"),
                    "unit": amount_line.get("unit"),
                    # Same dead-CloudFront `imageLink` as the recipe photo; see _usable_image_url.
                    "image_url": _usable_image_url(
                        (item.get("imagePath"), item.get("imageLink")), image_base
                    ),
                    # False marks a pantry staple you supply yourself (salt, oil, ...) rather
                    # than something that arrives in the box. Deliberately tri-state: a
                    # *missing* key stays None ("unknown"), because coercing it to False
                    # would claim HelloFresh isn't shipping an ingredient it is. Only the
                    # prep list depends on telling those apart, and it treats None as
                    # in-box; the recipe-detail card already tests `shipped === false`.
                    "shipped": (bool(item["shipped"]) if item.get("shipped") is not None else None),
                    "allergens": list(dict.fromkeys(contains)),
                }
            )

        steps: list[dict[str, Any]] = []
        for step in raw.get("steps") or []:
            if not isinstance(step, dict):
                continue
            text = step.get("instructions")
            if not isinstance(text, str) or not text.strip():
                continue
            # HelloFresh pads instructions with blank lines; collapse to tidy paragraphs.
            cleaned = "\n".join(line.strip() for line in text.split("\n") if line.strip())
            # One photo per step in practice; its caption is a short label ("Prep Dough").
            photo = next((i for i in step.get("images") or [] if isinstance(i, dict)), {})
            caption = photo.get("caption")
            timers: list[dict[str, Any]] = []
            for timer in step.get("timers") or []:
                if not isinstance(timer, dict):
                    continue
                # Seconds, not minutes: a "rest 30 seconds" timer would otherwise vanish.
                seconds = _iso_duration_to_seconds(timer.get("duration"))
                if seconds is None:
                    continue
                timer_name = timer.get("name")
                timers.append(
                    {
                        "name": (
                            timer_name.strip()
                            if isinstance(timer_name, str) and timer_name.strip()
                            else None
                        ),
                        "seconds": seconds,
                    }
                )
            steps.append(
                {
                    "index": step.get("index"),
                    "instructions": cleaned,
                    "paragraphs": _rich_paragraphs(step.get("instructionsHTML")),
                    "image_url": _usable_image_url(
                        (photo.get("path"), photo.get("link")), image_base
                    ),
                    "caption": (
                        caption.strip() if isinstance(caption, str) and caption.strip() else None
                    ),
                    "timers": timers,
                }
            )

        nutrition: dict[str, str] = {}
        calories: float | None = None
        for entry in raw.get("nutrition") or []:
            if not isinstance(entry, dict):
                continue
            label = entry.get("name")
            amount = entry.get("amount")
            if not isinstance(label, str) or amount is None:
                continue
            unit = entry.get("unit") or ""
            # ``name`` is a translated label, so two rows can share one (energy in kJ and kcal);
            # the second keeps its unit in the key instead of overwriting the first.
            key = f"{label} ({unit})" if label in nutrition and unit else label
            nutrition[key] = f"{amount}{unit}"
            # Calories are the ``kcal`` row, as in HelloFresh's Android app
            # (``DefaultRecipeMapper``); the English label is only a fallback, because outside
            # English markets it is "Energie", "Énergie" and so on.
            if str(unit).strip().lower() == "kcal" or (
                calories is None and label.lower() == "calories"
            ):
                value = _coerce_number(amount)
                if value is not None and (value > 0 or calories is None):
                    calories = value

        category = raw.get("category")
        return cls(
            recipe_id=recipe_id,
            name=name.strip(),
            headline=raw.get("headline"),
            description=raw.get("description"),
            slug=raw.get("slug"),
            image_url=image_url,
            # Links are http(s) or nothing: they land in entity attributes and service
            # responses, which anything may put in an href.
            video_url=http_url_or_none(raw.get("videoLink")),
            card_url=http_url_or_none(raw.get("cardLink")),
            url=http_url_or_none(raw.get("websiteUrl"))
            or http_url_or_none(raw.get("canonicalLink")),
            difficulty=raw.get("difficulty") if isinstance(raw.get("difficulty"), int) else None,
            prep_time_minutes=_iso_duration_to_minutes(raw.get("prepTime")),
            total_time_minutes=_iso_duration_to_minutes(raw.get("totalTime")),
            rating=_coerce_number(raw.get("averageRating")),
            ratings_count=(
                int(raw["ratingsCount"]) if isinstance(raw.get("ratingsCount"), int) else None
            ),
            favorites_count=(
                int(raw["favoritesCount"]) if isinstance(raw.get("favoritesCount"), int) else None
            ),
            category=category.get("name") if isinstance(category, dict) else None,
            cuisines=[
                c["name"]
                for c in raw.get("cuisines") or []
                if isinstance(c, dict) and isinstance(c.get("name"), str)
            ],
            tags=[
                t["name"]
                for t in raw.get("tags") or []
                if isinstance(t, dict) and isinstance(t.get("name"), str)
            ],
            labels=[
                t["name"]
                for t in raw.get("tags") or []
                if isinstance(t, dict)
                and t.get("displayLabel") is True
                and isinstance(t.get("name"), str)
            ],
            allergens=[
                a["name"]
                for a in raw.get("allergens") or []
                if isinstance(a, dict) and isinstance(a.get("name"), str)
            ],
            utensils=[
                u["name"]
                for u in raw.get("utensils") or []
                if isinstance(u, dict) and isinstance(u.get("name"), str)
            ],
            nutrition=nutrition,
            calories_kcal=calories,
            available_yields=available,
            servings=chosen,
            ingredients=ingredients,
            steps=steps,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "recipe_id": self.recipe_id,
            "name": self.name,
            "headline": self.headline,
            "description": self.description,
            "slug": self.slug,
            "image_url": self.image_url,
            "video_url": self.video_url,
            "card_url": self.card_url,
            "url": self.url,
            "difficulty": self.difficulty,
            "prep_time_minutes": self.prep_time_minutes,
            "total_time_minutes": self.total_time_minutes,
            "rating": self.rating,
            "ratings_count": self.ratings_count,
            "favorites_count": self.favorites_count,
            "category": self.category,
            "cuisines": self.cuisines,
            "tags": self.tags,
            "labels": self.labels,
            "allergens": self.allergens,
            "utensils": self.utensils,
            "nutrition": self.nutrition,
            "calories_kcal": self.calories_kcal,
            "available_yields": self.available_yields,
            "servings": self.servings,
            "ingredients": self.ingredients,
            "steps": self.steps,
            "is_favorite": self.is_favorite,
        }


@dataclass(slots=True)
class HelloFreshProfileCompletion:
    """How complete the customer's food profile is (``/profile/completion``).

    HelloFresh groups the fields into priority tiers (p0 = the ones it most wants answered),
    each with its own rate; ``overall`` is the headline figure the card shows.
    """

    completed: int = 0
    total: int = 0
    # Field name -> whether it has been answered, flattened across all priority tiers.
    fields: dict[str, bool] = field(default_factory=dict)

    @property
    def rate(self) -> float:
        """Completion as a 0.0-1.0 fraction (0.0 when the profile reports no fields)."""
        return (self.completed / self.total) if self.total else 0.0

    @property
    def percent(self) -> int:
        return round(self.rate * 100)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> Any:
        if not isinstance(raw, dict):
            return None
        overall = raw.get("overall")
        if not isinstance(overall, dict):
            return None
        fields: dict[str, bool] = {}
        for key, section in raw.items():
            if key == "overall" or not isinstance(section, dict):
                continue
            for entry in section.get("fields") or []:
                if isinstance(entry, dict) and isinstance(entry.get("field"), str):
                    fields[entry["field"]] = bool(entry.get("completed"))
        completed = overall.get("completed")
        total = overall.get("total")
        return cls(
            completed=completed if isinstance(completed, int) else 0,
            total=total if isinstance(total, int) else 0,
            fields=fields,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "completed": self.completed,
            "total": self.total,
            "rate": self.rate,
            "percent": self.percent,
            # The fields still worth prompting the user about.
            "incomplete_fields": sorted(k for k, done in self.fields.items() if not done),
            "fields": self.fields,
        }


@dataclass(slots=True)
class HelloFreshCatalogRecipe:
    """A recipe from the public ``/recipes`` browse catalog (~10k recipes, all customers).

    Distinct from :class:`HelloFreshRecipe`, which is a *menu* meal for a specific delivery week
    and carries selection state. A catalog recipe is subscription-independent browse content, so
    it has ratings and a canonical URL but no course index, selection, or surcharge.
    """

    recipe_id: str
    name: str
    headline: str | None = None
    slug: str | None = None
    image_url: str | None = None
    url: str | None = None
    rating: float | None = None
    ratings_count: int | None = None
    prep_time_minutes: int | None = None
    is_favorite: bool | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any], *, image_base: str | None = None) -> Any:
        if not isinstance(raw, dict):
            return None
        recipe_id = raw.get("recipeId") or raw.get("id")
        name = raw.get("name")
        if not isinstance(recipe_id, str) or not isinstance(name, str) or not name.strip():
            return None
        return cls(
            recipe_id=recipe_id.split("-", 1)[0],
            name=name.strip(),
            headline=raw.get("headline"),
            slug=raw.get("slug"),
            # Catalog rows carry `imagePath` (a bare path like "/image/foo.jpg"), not a full
            # URL; the CDN host has to be prefixed for it to be usable in an <img src>.
            image_url=_usable_image_url((raw.get("imagePath"),), image_base),
            url=http_url_or_none(raw.get("websiteUrl")),
            rating=_coerce_number(raw.get("aggregateRating") or raw.get("averageRating")),
            # Website catalog rows spell it `aggregateRatingsCount`; the /gw recipes-service
            # search rows spell it `ratingsCount`.
            ratings_count=(
                int(raw["aggregateRatingsCount"])
                if isinstance(raw.get("aggregateRatingsCount"), (int, float))
                else int(raw["ratingsCount"])
                if isinstance(raw.get("ratingsCount"), (int, float))
                else None
            ),
            prep_time_minutes=_iso_duration_to_minutes(raw.get("prepTime")),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "recipe_id": self.recipe_id,
            "name": self.name,
            "headline": self.headline,
            "slug": self.slug,
            "image_url": self.image_url,
            "url": self.url,
            "rating": self.rating,
            "ratings_count": self.ratings_count,
            "prep_time_minutes": self.prep_time_minutes,
            "is_favorite": self.is_favorite,
        }


@dataclass(slots=True)
class HelloFreshRecipeCollection:
    """A browsable category in the recipe catalog (e.g. "Chicken Recipes", "Hall of Fame")."""

    slug: str
    name: str
    collection_id: str | None = None
    thumbnail_url: str | None = None
    # Catalog path relative to /recipes/, WITHOUT a leading slash: "noodle-recipes" for a
    # top-level category, "noodle-recipes/ramen-noodles" for a child. A nested category is NOT
    # reachable at its bare slug — /recipes/ramen-noodles 301-redirects away — so this, not
    # `slug`, is what a lookup must use.
    path: str | None = None

    @classmethod
    def from_api(cls, raw: dict[str, Any], *, image_base: str | None = None) -> Any:
        if not isinstance(raw, dict):
            return None
        slug = raw.get("slug")
        name = raw.get("name")
        if not isinstance(slug, str) or not isinstance(name, str):
            return None
        return cls(
            slug=slug,
            name=name,
            collection_id=raw.get("id") if isinstance(raw.get("id"), str) else None,
            # A bare path, joined to the image host like a catalog recipe's `imagePath`.
            thumbnail_url=_usable_image_url((raw.get("thumbnail"),), image_base),
            path=cls._path_from_breadcrumbs(raw.get("breadcrumbs")) or slug,
        )

    @staticmethod
    def _path_from_breadcrumbs(breadcrumbs: Any) -> str | None:
        """Derive the catalog path from a row's breadcrumb trail.

        The last crumb's ``url`` is the category's real page ("/recipes/noodle-recipes/
        ramen-noodles"); everything after "/recipes/" is the path a lookup needs.
        """
        if not isinstance(breadcrumbs, list) or not breadcrumbs:
            return None
        last = breadcrumbs[-1]
        url = last.get("url") if isinstance(last, dict) else None
        if not isinstance(url, str):
            return None
        prefix = "/recipes/"
        if not url.startswith(prefix):
            return None
        return url[len(prefix) :].strip("/") or None

    def as_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "name": self.name,
            "collection_id": self.collection_id,
            "thumbnail_url": self.thumbnail_url,
            # What a lookup must pass back as `collection` — differs from `slug` for a nested
            # category, which is not reachable at its bare slug.
            "path": self.path or self.slug,
        }


@dataclass(slots=True)
class HelloFreshFoodProfile:
    """A customer's food profile — the preferences HelloFresh uses to auto-pick future meals.

    Mirrors the ``/customers/me/profile`` shape (``taste`` / ``household`` / ``goals``). The
    raw decoded payload is kept verbatim so read-only extras the card doesn't model (e.g.
    ``plans``, ``legacySinglePreference``, ``ingredients``) survive a round-trip.
    """

    taste: dict[str, Any] = field(default_factory=dict)
    household: dict[str, Any] = field(default_factory=dict)
    goals: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, payload: dict[str, Any]) -> HelloFreshFoodProfile:
        payload = payload or {}
        return cls(
            taste=dict(payload.get("taste") or {}),
            household=dict(payload.get("household") or {}),
            goals=dict(payload.get("goals") or {}),
            raw=dict(payload),
        )

    def as_dict(self) -> dict[str, Any]:
        """Serialize for the get_food_profile response service (consumed by the card)."""
        return {
            "taste": self.taste,
            "household": self.household,
            "goals": self.goals,
        }

    @staticmethod
    def build_patch(changes: dict[str, Any]) -> dict[str, Any]:
        """Normalize a partial ``{taste, household, goals}`` update into a PATCH payload.

        Accepts the same nested shape the card edits and coerces weighted taste fields to the
        canonical ``{slug: +/-100}`` map form (a bare list of slugs is treated as all-liked,
        and any non-zero weight is snapped to +/-100). Only the sections present in ``changes``
        are included, so callers can PATCH just ``household`` without touching ``taste``.
        """
        patch: dict[str, Any] = {}

        taste = changes.get("taste")
        if isinstance(taste, dict):
            out_taste: dict[str, Any] = {}
            for key, value in taste.items():
                if key in FOOD_PROFILE_TASTE_WEIGHTED_FIELDS:
                    out_taste[key] = HelloFreshFoodProfile._coerce_weighted(value)
                else:
                    out_taste[key] = list(value) if isinstance(value, (list, tuple)) else value
            patch["taste"] = out_taste

        household = changes.get("household")
        if isinstance(household, dict):
            patch["household"] = {k: v for k, v in household.items()}

        goals = changes.get("goals")
        if isinstance(goals, dict):
            patch["goals"] = {
                k: (list(v) if isinstance(v, (list, tuple)) else v) for k, v in goals.items()
            }

        return patch

    @staticmethod
    def _coerce_weighted(value: Any) -> dict[str, int]:
        """Coerce a weighted taste field to ``{slug: +/-100}``.

        A list/tuple of slugs becomes all-liked; a mapping snaps each weight to LIKE/DISLIKE
        by its sign (0 / falsy is dropped, i.e. treated as neutral/unset).
        """
        if isinstance(value, (list, tuple)):
            return {str(slug): FOOD_PROFILE_LIKE for slug in value}
        if isinstance(value, dict):
            out: dict[str, int] = {}
            for slug, weight in value.items():
                try:
                    num = int(weight)
                except (TypeError, ValueError):
                    continue
                if not num:
                    continue
                out[str(slug)] = FOOD_PROFILE_LIKE if num > 0 else FOOD_PROFILE_DISLIKE
            return out
        return {}


# The carrier's coarse statuses for a box that has not reached the door yet.
_CARRIER_EN_ROUTE_STATUSES = frozenset({"pre_transit", "in_transit", "out_for_delivery"})


def _has_concrete_tracking(order: HelloFreshOrder) -> bool:
    """Return True when an order has a shipment to follow: a tracking number or a link."""
    return bool(
        (order.tracking_number and order.tracking_number.strip())
        or (order.tracking_url and order.tracking_url.strip())
    )


def _tracked_order_sort_key(
    order: HelloFreshOrder,
) -> tuple[bool, bool, bool, bool, bool, date]:
    """Prefer orders with concrete shipment details over generic state-only records."""
    has_tracking_number = bool(order.tracking_number and order.tracking_number.strip())
    has_tracking_url = bool(order.tracking_url and order.tracking_url.strip())
    has_carrier = bool(order.carrier and order.carrier.strip())
    has_tracking_status = bool(order.tracking_status and order.tracking_status.strip())
    has_concrete_tracking = _has_concrete_tracking(order)
    return (
        has_concrete_tracking,
        has_tracking_number,
        has_tracking_url,
        has_carrier,
        has_tracking_status,
        order.delivery_date or date.min,
    )


@dataclass(slots=True)
class HelloFreshAccountData:
    """Top-level account data consumed by Home Assistant."""

    weeks: list[HelloFreshWeek] = field(default_factory=list)
    orders: list[HelloFreshOrder] = field(default_factory=list)
    past_delivery_weeks: list[HelloFreshWeek] = field(default_factory=list)
    public_menu_weeks: list[HelloFreshWeek] = field(default_factory=list)
    subscriptions: list[HelloFreshSubscription] = field(default_factory=list)
    available_menu_labels: list[str] = field(default_factory=list)
    account_id: str | None = None
    subscription_id: str | None = None
    locale: str | None = None
    boxes_received: int | None = None
    account_data_available: bool = False
    capabilities: HelloFreshCapabilities = field(default_factory=HelloFreshCapabilities)
    # Excluded from equality: it records each request of the poll in the order it finished,
    # and the per-week menu fetches run concurrently, so two polls of identical data differ
    # here. Compared, it would notify every listener on every poll (always_update=False).
    debug_trace: dict[str, Any] = field(default_factory=dict, compare=False)
    next_delivery_total: float | None = None
    next_delivery_total_currency: str | None = None
    # Each subscription's next billed delivery, from the orders ledger, by subscription id:
    # {delivery_date (a date), total, currency, discount, order_id}. The account's next
    # delivery figures above are worked out from it (next_delivery_billing), and so are a
    # subscription's own (for_subscription).
    next_delivery_by_subscription: dict[str, dict[str, Any]] = field(default_factory=dict)
    account_credit: float | None = None
    account_credit_currency: str | None = None
    # The parts of the credit balance, in major units of ``account_credit_currency``: the
    # HelloFresh Cash the customer bought, the bonus credit, the restricted part and the
    # credits that can still be cancelled (the balance's ``cash``, ``bonus``,
    # ``restrictedAmount`` and ``cancellableCredits``).
    account_credit_cash: float | None = None
    account_credit_bonus: float | None = None
    account_credit_restricted: float | None = None
    account_credit_cancellable: float | None = None
    # Charges the orders ledger reports as failed or charged back, one per (subscription,
    # delivery date): {subscription_id, delivery_date (a date), status ("failed" or
    # "chargeback"), amount (major units or None), currency}. finalize() pairs them with their
    # weeks into ``payment_problem_weeks``.
    payment_failures: list[dict[str, Any]] = field(default_factory=list)
    selected_plan_total_price: float | None = None
    selected_plan_total_price_currency: str | None = None
    # Price breakdowns behind the two box-price sensors, from ``/gw/calculate``: the standing
    # plan (no week) and the next upcoming delivery week. Each is
    # {sub_total, shipping_amount, discount_amount, tax_amount, grand_total, coupon_code} in
    # major units, exposed as sensor attributes rather than separate entities.
    selected_plan_price_breakdown: dict[str, Any] | None = None
    next_delivery_price_breakdown: dict[str, Any] | None = None
    # Weekly discounts from the customer wallet (``POST /gw/customer-wallet/v2/
    # benefit-distribution``): every promise on the account, each with the upcoming weeks it
    # is available for, and the one that applies to the next box (plus its ``week_id``), which
    # backs ``sensor.next_box_discount``. The realized counterpart — what the billing ledger
    # actually took off the next delivery's charges — is ``next_delivery_discount``.
    wallet_benefits: list[dict[str, Any]] = field(default_factory=list)
    next_box_discount: dict[str, Any] | None = None
    next_delivery_discount: float | None = None
    # Payment-method health from ``POST /gw/payments/v1/checktokenstatus`` (HAR-verified):
    # whether HelloFresh considers the card on file expiring/expired, plus the card TYPE,
    # provider, expiry month and the last four digits (the only part of the number the
    # gateway returns, and the only part kept — the billing address is never stored).
    payment_method_expiring: bool | None = None
    payment_method_expired: bool | None = None
    payment_card_type: str | None = None
    payment_card_provider: str | None = None
    # The card brand (the response's ``method``: visa, mastercard, ...), which is what a
    # person calls the card; ``type`` is just "credit_card".
    payment_card_brand: str | None = None
    payment_card_expiry: str | None = None
    payment_card_last4: str | None = None
    recent_order_id: str | None = None
    # Lazily-memoized serializations MUST NOT participate in equality: entities populate
    # them on the OLD data object between polls while the fresh object has them reset, so
    # including them made every poll compare unequal and defeated always_update=False.
    _serialized_orders: list[dict[str, Any]] | None = field(default=None, compare=False)
    _serialized_weeks: list[dict[str, Any]] | None = field(default=None, compare=False)
    _serialized_weeks_needing_selection: list[dict[str, Any]] | None = field(
        default=None, compare=False
    )
    _summarized_weeks_needing_selection: list[dict[str, Any]] | None = field(
        default=None, compare=False
    )
    _serialized_subscriptions: list[dict[str, Any]] | None = field(default=None, compare=False)
    _next_order: HelloFreshOrder | None = None
    _upcoming_orders: list[HelloFreshOrder] = field(default_factory=list)
    _tracked_order: HelloFreshOrder | None = None
    _weeks_needing_selection: list[HelloFreshWeek] = field(default_factory=list)
    _weeks_auto_picked: list[HelloFreshWeek] = field(default_factory=list)
    _skipped_weeks: list[HelloFreshWeek] = field(default_factory=list)
    _next_selection_week: HelloFreshWeek | None = None
    _next_configurable_week: HelloFreshWeek | None = None
    _next_skipped_week: HelloFreshWeek | None = None
    _delivery_count_this_week: int = 0
    _current_public_menu: HelloFreshWeek | None = None
    _last_delivery_week: HelloFreshWeek | None = None
    _payment_problem_weeks: list[dict[str, Any]] = field(default_factory=list)
    _weeks_by_id: dict[str, HelloFreshWeek] = field(default_factory=dict)
    # The same weeks by (week id, subscription id), for pairing an order with its own week.
    # An index over ``weeks``, so it adds nothing to compare.
    _week_lookup: WeekLookup | None = field(default=None, compare=False, repr=False)

    @property
    def next_order(self) -> HelloFreshOrder | None:
        """Return the next order by delivery date."""
        return self._next_order

    @property
    def upcoming_orders(self) -> list[HelloFreshOrder]:
        """Return all upcoming orders sorted by delivery date."""
        return self._upcoming_orders

    @property
    def tracked_order(self) -> HelloFreshOrder | None:
        """Return the most relevant order with tracking information."""
        return self._tracked_order

    @property
    def weeks_needing_selection(self) -> list[HelloFreshWeek]:
        """Return weeks that still need meal selection."""
        return self._weeks_needing_selection

    @property
    def weeks_auto_picked(self) -> list[HelloFreshWeek]:
        """Return weeks where HelloFresh auto-picked the meals (menu ``mealsPreselected``)."""
        return self._weeks_auto_picked

    @property
    def summarized_weeks_auto_picked(self) -> list[dict[str, Any]]:
        """Recipe-free summaries of the auto-picked weeks (recorder-safe attribute payload)."""
        return [week.as_summary_dict() for week in self._weeks_auto_picked]

    @property
    def skipped_weeks(self) -> list[HelloFreshWeek]:
        """Return weeks that are currently skipped."""
        return self._skipped_weeks

    @property
    def next_selection_week(self) -> HelloFreshWeek | None:
        """Return the next week that still needs meal selection."""
        return self._next_selection_week

    @property
    def next_configurable_week(self) -> HelloFreshWeek | None:
        """Return the next non-skipped upcoming week with selection-related context."""
        return self._next_configurable_week

    @property
    def primary_subscription(self) -> HelloFreshSubscription | None:
        """Return the primary subscription when one is available.

        The first one: the client lists the main subscription first (main_subscription_first).
        """
        return self.subscriptions[0] if self.subscriptions else None

    @property
    def switchable_subscriptions(self) -> list[HelloFreshSubscription]:
        """The subscriptions the customer can switch between, the main one first.

        See ``HelloFreshSubscription.is_switchable``. An account with fewer than two is shown
        whole, as an account with one subscription always was.
        """
        return [sub for sub in self.subscriptions if sub.is_switchable]

    def for_subscription(self, subscription_id: str) -> HelloFreshAccountData:
        """The account as a card showing one of its subscriptions sees it.

        The other subscriptions the customer can switch between are left out, with their
        weeks, orders and charges: each is shown when it is the one chosen. Everything else
        stays, as in the card's list: a seasonal box, a cancelled plan's history. The chosen
        subscription comes first, so whatever is read from the primary subscription is its.

        So the next delivery, the counts, the weeks to choose for, the payment problems, the
        next delivery's billed total, discount and order, and the next box's weekly discount
        are worked out from what is kept. The plan's price and the next box's price breakdown
        are the main subscription's (one request each per poll), so another subscription has
        none. The account's own figures stay (credit, the card on file, the boxes received),
        and so do its currencies, which are the market's. An unknown id gives the account as
        it is.

        The weeks and orders are copies: working the view out (finalize) changes them, and
        the account's own are what the entities show.
        """
        selected = next(
            (sub for sub in self.subscriptions if sub.subscription_id == subscription_id), None
        )
        if selected is None:
            return self
        others = {
            sub.subscription_id for sub in self.switchable_subscriptions if sub is not selected
        }
        billed = {
            sub_id: entry
            for sub_id, entry in self.next_delivery_by_subscription.items()
            if sub_id not in others
        }
        total, currency, discount, order_id = next_delivery_billing(billed)
        weeks = [replace(week) for week in self.weeks if week.subscription_id not in others]
        scoped = replace(
            self,
            subscriptions=[selected, *(sub for sub in self.subscriptions if sub is not selected)],
            weeks=weeks,
            orders=[replace(order) for order in self.orders if order.subscription_id not in others],
            past_delivery_weeks=[
                replace(week)
                for week in self.past_delivery_weeks
                if week.subscription_id not in others
            ],
            payment_failures=[
                failure
                for failure in self.payment_failures
                if failure.get("subscription_id") not in others
            ],
            subscription_id=subscription_id,
            next_delivery_by_subscription=billed,
            next_delivery_total=total,
            next_delivery_total_currency=currency or self.next_delivery_total_currency,
            next_delivery_discount=discount,
            recent_order_id=order_id,
            next_box_discount=next_box_discount_for(weeks, local_today()),
        )
        if selected is not self.primary_subscription:
            scoped.selected_plan_total_price = None
            scoped.selected_plan_price_breakdown = None
            scoped.next_delivery_price_breakdown = None
        return scoped.finalize()

    @property
    def next_skipped_week(self) -> HelloFreshWeek | None:
        """Return the earliest skipped week."""
        return self._next_skipped_week

    @property
    def next_delivery_week_obj(self) -> HelloFreshWeek | None:
        """Return the week for the subscription's next delivery.

        Anchored to the subscription's ``next_delivery_week`` handle (``nextDeliveryWeek``,
        a ``YYYY-Www`` ISO week). Used to read that week's cutoff for the next-delivery
        selection deadline, distinct from the later modifiable week.
        """
        subscription = self.primary_subscription
        if subscription is None or not subscription.next_delivery_week:
            return None
        return self.get_week(subscription.next_delivery_week)

    @property
    def next_modifiable_week(self) -> HelloFreshWeek | None:
        """Return the next delivery week that can still be modified.

        Anchored to the subscription's ``next_modifiable_delivery_week`` handle (a
        ``YYYY-Www`` ISO week) rather than the next undelivered week, so skip/restore
        actions target the soonest week the customer is actually allowed to change.
        """
        subscription = self.primary_subscription
        if subscription is None or not subscription.next_modifiable_delivery_week:
            return None
        return self.get_week(subscription.next_modifiable_delivery_week)

    @property
    def delivery_count_this_week(self) -> int:
        """Return the number of deliveries in the current ISO week."""
        return self._delivery_count_this_week

    @property
    def current_public_menu(self) -> HelloFreshWeek | None:
        """Return the currently visible public menu week."""
        return self._current_public_menu

    @property
    def last_delivery_week(self) -> HelloFreshWeek | None:
        """Return the latest delivered week discovered from account history."""
        return self._last_delivery_week

    @property
    def payment_problem_weeks(self) -> list[dict[str, Any]]:
        """The boxes HelloFresh could not charge, oldest first.

        Weeks HelloFresh marks ``PAYMENT_FAILED`` and charges the orders ledger reports as
        ``failed`` or ``chargeback``, for upcoming boxes and those delivered in the last
        ``PAYMENT_PROBLEM_LOOKBACK_DAYS``. One entry per box:
        ``{week_id, delivery_date (ISO or None), status, amount, currency}``, where ``status``
        is ``payment_failed`` (the week's flag), ``failed`` or ``chargeback`` (the ledger's)
        and ``amount`` is in major units (the failed charge, else the box's price).
        """
        return self._payment_problem_weeks

    @property
    def payment_problem(self) -> bool:
        """True while any box has a payment problem (see ``payment_problem_weeks``)."""
        return bool(self._payment_problem_weeks)

    @property
    def subscription_count(self) -> int:
        """Return the number of subscriptions on the account."""
        return len(self.subscriptions)

    @property
    def serialized_orders(self) -> list[dict[str, Any]]:
        """Return serialized orders, computed once per finalize cycle."""
        if self._serialized_orders is None:
            self._serialized_orders = [order.as_dict() for order in self.orders]
        return self._serialized_orders

    @property
    def serialized_weeks(self) -> list[dict[str, Any]]:
        """Return serialized weeks, computed once per finalize cycle."""
        if self._serialized_weeks is None:
            self._serialized_weeks = [week.as_dict() for week in self.weeks]
        return self._serialized_weeks

    @property
    def serialized_weeks_needing_selection(self) -> list[dict[str, Any]]:
        """Return serialized weeks needing selection, computed once per finalize cycle."""
        if self._serialized_weeks_needing_selection is None:
            self._serialized_weeks_needing_selection = [
                week.as_dict() for week in self._weeks_needing_selection
            ]
        return self._serialized_weeks_needing_selection

    @property
    def summarized_weeks_needing_selection(self) -> list[dict[str, Any]]:
        """Return recipe-free week summaries for recorder-bound sensor attributes.

        Same weeks as ``serialized_weeks_needing_selection`` but without the per-recipe
        catalog, so the list stays under Home Assistant's 16 KB per-state attribute cap.
        The full form remains available for diagnostics. Memoized per finalize cycle because
        ``extra_state_attributes`` (which reads this) is called frequently by Home Assistant.
        """
        if self._summarized_weeks_needing_selection is None:
            self._summarized_weeks_needing_selection = [
                week.as_summary_dict() for week in self._weeks_needing_selection
            ]
        return self._summarized_weeks_needing_selection

    @property
    def serialized_subscriptions(self) -> list[dict[str, Any]]:
        """Return serialized subscriptions, computed once per finalize cycle."""
        if self._serialized_subscriptions is None:
            self._serialized_subscriptions = [s.as_dict() for s in self.subscriptions]
        return self._serialized_subscriptions

    def get_week(self, week_id: str, subscription_id: str | None = None) -> HelloFreshWeek | None:
        """Return a cached week by id.

        Two subscriptions share ISO week ids. With only the week id this is the primary
        subscription's week; with a ``subscription_id`` it is that subscription's week (or one
        that names no subscription), and never another subscription's.
        """
        if subscription_id is None:
            return self._weeks_by_id.get(week_id)
        if self._week_lookup is None:
            return None
        return self._week_lookup.find(week_id, subscription_id)

    def get_order_for_week(
        self, week_id: str, subscription_id: str | None = None
    ) -> HelloFreshOrder | None:
        """Return the best order for a week id.

        A week can have several order records (a generic state-only one plus a richer one with
        shipment tracking); prefer the one with concrete tracking/details via the same ranking
        used for the tracked-shipment sensor.

        Pass the week's ``subscription_id`` to get that subscription's order. With only the
        week id the answer is for the week ``get_week`` returns, the primary subscription's,
        so the two lookups agree when two subscriptions share the week.
        """
        if subscription_id is None:
            week = self._weeks_by_id.get(week_id)
            subscription_id = week.subscription_id if week is not None else None
        candidates = [
            order
            for order in self.orders
            if same_box(order.week_id, order.subscription_id, week_id, subscription_id)
        ]
        if not candidates:
            return None
        return max(candidates, key=_tracked_order_sort_key)

    def _week_delivered_on(self, subscription_id: str | None, day: date) -> HelloFreshWeek | None:
        """The week of ``subscription_id`` whose box is due on ``day``, or None.

        The orders ledger names a charge's box by its delivery date only. A box moved for a
        holiday is dated by its new day here but may keep its own ``deliveryDate`` in the
        ledger, so that date is tried as well.
        """
        candidates = [
            week
            for week in self.weeks
            if subscription_id is None
            or week.subscription_id is None
            or week.subscription_id == subscription_id
        ]
        for week in candidates:
            if week.delivery_date == day:
                return week
        for week in candidates:
            if parse_date(week.raw.get("deliveryDate")) == day:
                return week
        return None

    def _collect_payment_problems(self, today: date) -> list[dict[str, Any]]:
        """Build ``payment_problem_weeks`` from the weeks' flags and the ledger's failed charges.

        A box both sources name is reported once, with the ledger's charge (it says what
        failed and how much) and the more serious status. Boxes delivered longer ago than the
        window are left out, so a charge that failed long ago does not keep the warning up.
        """
        earliest = today - timedelta(days=PAYMENT_PROBLEM_LOOKBACK_DAYS)
        problems: dict[tuple[str | None, str], dict[str, Any]] = {}

        for week in self.weeks:
            # A week always has a date once it is in the window, so one without a date is not
            # history; it is kept rather than dropped.
            if not week.payment_failed or (
                week.delivery_date is not None and week.delivery_date < earliest
            ):
                continue
            order = self.get_order_for_week(week.week_id, week.subscription_id)
            amount: float | None = None
            currency: str | None = None
            if order is not None:
                if order.total_price is not None:
                    amount, currency = order.total_price, order.currency
                elif order.billed_total_price is not None:
                    amount, currency = order.billed_total_price, order.billed_total_currency
            problems[(week.subscription_id, week.week_id)] = {
                "week_id": week.week_id,
                "delivery_date": week.delivery_date.isoformat() if week.delivery_date else None,
                "status": PAYMENT_PROBLEM_WEEK_FLAGGED,
                "amount": amount,
                "currency": currency if amount is not None else None,
            }

        for failure in self.payment_failures:
            day = failure.get("delivery_date")
            if not isinstance(day, date) or day < earliest:
                continue
            subscription_id = failure.get("subscription_id")
            charged_week = self._week_delivered_on(subscription_id, day)
            if charged_week is not None and charged_week.is_skipped:
                # Skipped since the charge failed: no box is coming, so nothing is owed for it.
                continue
            if charged_week is not None:
                key = (charged_week.subscription_id, charged_week.week_id)
                week_id, delivery_date = charged_week.week_id, charged_week.delivery_date or day
            else:
                # A charge for a box outside the weeks read: named by the ISO week of its day,
                # the best guess there is.
                week_id = iso_week_label(None, day) or day.isoformat()
                key, delivery_date = (subscription_id, week_id), day
            amount = failure.get("amount")
            entry = {
                "week_id": week_id,
                "delivery_date": delivery_date.isoformat(),
                "status": failure.get("status"),
                "amount": amount,
                "currency": failure.get("currency") if amount is not None else None,
            }
            existing = problems.get(key)
            if existing is not None:
                entry["status"] = max(
                    existing["status"],
                    entry["status"],
                    key=lambda status: _PAYMENT_PROBLEM_RANK.get(status, 0),
                )
                if entry["amount"] is None:
                    entry["amount"], entry["currency"] = existing["amount"], existing["currency"]
            problems[key] = entry

        return sorted(
            problems.values(),
            key=lambda problem: (problem["delivery_date"] or "9999-12-31", problem["week_id"]),
        )

    def reconcile_premature_deliveries(self) -> None:
        """Take "delivered" back from a box that has not arrived yet.

        On delivery day HelloFresh can call a week DELIVERED before the box comes, while its
        ``tracking.delivery_date`` is still the scheduled-noon placeholder: a UK box out for
        delivery at 08:40 read "Delivered 13:00" (issue #18). Such a week and its order go back
        to the box's progress when the carrier says it is still coming, or when the arrival
        time is in the future. The carrier has that say until the day after the delivery day,
        so one that never posts its last scan can't hold a box back for good.
        """
        now = datetime.now(UTC)
        earliest = local_today() - timedelta(days=1)
        for week in self.weeks:
            delivered_at = week.delivered_at
            if delivered_at is None and (week.status or "").strip().upper() != "DELIVERED":
                continue
            orders = [
                order
                for order in self.orders
                if same_box(
                    order.week_id, order.subscription_id, week.week_id, week.subscription_id
                )
            ]
            tracked = max(orders, key=_tracked_order_sort_key, default=None)
            # The carrier's word only: ``tracking_status`` comes from tracking data, never from
            # the week's own lifecycle state (see ``extract_tracking_details``), so a week that
            # reads delivered too early cannot confirm itself here.
            carrier = (tracked.tracking_status or "").strip().lower() if tracked else ""
            if carrier == "delivered":
                continue
            en_route = (
                carrier in _CARRIER_EN_ROUTE_STATUSES
                and week.delivery_date is not None
                and week.delivery_date >= earliest
            )
            arrives_later = delivered_at is not None and as_utc(delivered_at) > now
            if not (en_route or arrives_later):
                continue
            progress = "PREPARING" if carrier == "pre_transit" else "ON_THE_WAY"
            week.delivered_at = None
            week.status = progress
            for order in orders:
                if (order.status or "").strip().upper() == "DELIVERED":
                    order.status = progress

    def finalize(self) -> HelloFreshAccountData:
        """Populate serialized views used by entities and diagnostics."""
        self.reconcile_premature_deliveries()
        self.orders.sort(key=lambda order: order.delivery_date or date.max)
        self.weeks.sort(
            key=lambda week: (
                week.delivery_date.isoformat() if week.delivery_date is not None else "9999-12-31",
                week.week_id,
            )
        )
        self.past_delivery_weeks.sort(
            key=lambda week: (
                week.delivery_date.isoformat() if week.delivery_date is not None else "0001-01-01",
                week.week_id,
            )
        )
        # Week ids are ISO weeks, which two subscriptions can share. Keyed by week_id alone
        # the last-sorted week silently won, so id-based lookups (get_week, the skip switch,
        # service writes) could act on the OTHER subscription's box. On collision the primary
        # subscription's week wins deterministically, matching next_modifiable_week, which is
        # anchored on the primary subscription's handles.
        primary_sub_id = self.subscriptions[0].subscription_id if self.subscriptions else None
        self._weeks_by_id = {}
        for week in self.weeks:
            existing = self._weeks_by_id.get(week.week_id)
            if (
                existing is not None
                and existing.subscription_id == primary_sub_id
                and week.subscription_id != primary_sub_id
            ):
                continue
            self._weeks_by_id[week.week_id] = week
        # An order is paired with its OWN subscription's week: by week id alone, the primary
        # subscription skipping a week hid the second subscription's box for that week.
        self._week_lookup = WeekLookup(self.weeks)

        def _order_is_skipped(order: HelloFreshOrder) -> bool:
            week = self.get_week(order.week_id, order.subscription_id)
            return week is not None and week.is_skipped

        # Only non-skipped deliveries today or later are "upcoming". The deliveries endpoint
        # returns a wide window (≈12 weeks back to 6 weeks ahead) including weeks the customer
        # skipped, where no box ships — those are excluded so the count and next_order reflect
        # real upcoming deliveries. Without the date filter, next_order would resolve to the
        # oldest historical delivery instead of the next one. Skip state is read from the
        # week (its is_skipped is computed robustly) rather than the order status string.
        today = local_today()
        self._upcoming_orders = [
            order
            for order in self.orders
            if order.delivery_date is not None
            and order.delivery_date >= today
            and not _order_is_skipped(order)
        ]
        self._next_order = self._upcoming_orders[0] if self._upcoming_orders else None
        # A tracked shipment has a tracking number or a link. An order with neither is every
        # week HelloFresh has scheduled, and the furthest of those is not "the tracked order".
        self._tracked_order = max(
            (order for order in self.orders if _has_concrete_tracking(order)),
            default=None,
            key=_tracked_order_sort_key,
        )
        self._weeks_needing_selection = [week for week in self.weeks if week.needs_selection]
        self._weeks_auto_picked = [week for week in self.weeks if week.auto_picked]
        self._skipped_weeks = [week for week in self.weeks if week.is_skipped]
        # Deadlines carry their market's offset, so they are ordered as moments in time: as
        # text, "23:00-08:00" sorted before the earlier "02:00+00:00" of the same day.
        no_deadline = datetime.max.replace(tzinfo=UTC)
        self._next_selection_week = min(
            self._weeks_needing_selection,
            default=None,
            key=lambda week: (
                as_utc(week.selection_deadline)
                if week.selection_deadline is not None
                else no_deadline,
                week.delivery_date or date.max,
                week.week_id,
            ),
        )
        if self._next_selection_week is not None:
            self._next_configurable_week = self._next_selection_week
        else:
            _today = today
            _candidates: list[HelloFreshWeek] = []
            _first_future: HelloFreshWeek | None = None
            for _week in self.weeks:
                if _week.is_skipped:
                    continue
                if not (
                    _week.meals_selected is not None
                    or _week.meals_required is not None
                    or _week.selection_deadline is not None
                ):
                    continue
                _candidates.append(_week)
                if _first_future is None and (
                    _week.delivery_date is None or _week.delivery_date >= _today
                ):
                    _first_future = _week
            self._next_configurable_week = (
                _first_future
                if _first_future is not None
                else (_candidates[0] if _candidates else None)
            )
        self._next_skipped_week = min(
            self._skipped_weeks,
            default=None,
            key=lambda week: (
                week.delivery_date.isoformat() if week.delivery_date is not None else "9999-12-31",
                week.week_id,
            ),
        )
        # Skipped weeks ship no box, so they are not deliveries here either (as above).
        current_iso = today.isocalendar()[:2]
        self._delivery_count_this_week = sum(
            1
            for order in self.orders
            if order.delivery_date is not None
            and order.delivery_date.isocalendar()[:2] == current_iso
            and not _order_is_skipped(order)
        )
        self._current_public_menu = self.public_menu_weeks[0] if self.public_menu_weeks else None
        self._payment_problem_weeks = self._collect_payment_problems(today)

        # The most recent DELIVERED box — its carrier arrival drives "Last delivery day" and
        # "Tracked shipment date".
        #
        # Selection is by the real carrier timestamp (``delivered_at``, from the ranged
        # deliveries payload's ``tracking.delivery_date``), never by the scheduled day:
        #   * the past-deliveries history endpoint carries no date at all, so its weeks are
        #     stamped with the ISO week's MONDAY (``date_from_iso_week``); picking by that date
        #     reported Aug 31 for a box scheduled for Wed Sep 2 (issue #6);
        #   * a box still in transit has no ``delivered_at`` (the extractor is gated on the
        #     DELIVERED status), so the previously delivered week keeps winning until the new
        #     box actually lands — no "newest week dated before today" guesswork;
        #   * with no carrier timestamp anywhere the sensors read Unknown rather than a
        #     scheduled or fabricated date.
        #
        # The history endpoint reports no carrier timestamp, so first back-fill each history
        # week's ``delivered_at`` from the matching account week. Match on week id, requiring
        # subscription ids to agree when BOTH sides carry one (with two subscriptions the same
        # ISO week is two different boxes). History weeks are considered first so that on a tie
        # the recipe-bearing history week is the one exposed.
        #
        # The same match also replaces the history week's ``delivery_date`` — the ISO-week
        # Monday placeholder — with the account week's real scheduled ``deliveryDate``, so the
        # ``delivery_date`` attribute on "Last delivery day" reports the day the box was
        # scheduled for rather than the start of its week.
        delivered_weeks = WeekLookup(week for week in self.weeks if week.delivered_at is not None)
        for history_week in self.past_delivery_weeks:
            if history_week.delivered_at is not None:
                continue
            account_week = delivered_weeks.find(history_week.week_id, history_week.subscription_id)
            if account_week is None:
                continue
            history_week.delivered_at = account_week.delivered_at
            if account_week.delivery_date is not None:
                history_week.delivery_date = account_week.delivery_date

        def _delivered_key(week: HelloFreshWeek) -> datetime:
            # A carrier timestamp without an offset is UTC; normalise so aware and naive
            # values compare instead of raising.
            delivered_at = week.delivered_at
            assert delivered_at is not None
            return as_utc(delivered_at)

        self._last_delivery_week = max(
            (
                week
                for week in (*self.past_delivery_weeks, *self.weeks)
                if week.delivered_at is not None and not week.is_skipped
            ),
            default=None,
            key=_delivered_key,
        )
        self._serialized_orders = None
        self._serialized_weeks = None
        self._serialized_weeks_needing_selection = None
        self._summarized_weeks_needing_selection = None
        self._serialized_subscriptions = None
        return self
