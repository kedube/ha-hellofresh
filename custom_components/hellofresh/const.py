"""Constants for the HelloFresh integration."""

from __future__ import annotations

from homeassistant.const import Platform

DOMAIN = "hellofresh"

CONF_ACCESS_TOKEN = "access_token"
CONF_COUNTRY = "country"
CONF_ENABLE_PUBLIC_MENU_FALLBACK = "enable_public_menu_fallback"
# Use curl_cffi's built-in Chrome headers on API requests instead of the integration's
# complete XHR header set. Off by default: curl_cffi's defaults describe a page navigation.
CONF_USE_CURL_CFFI_HEADERS = "use_curl_cffi_headers"
DEFAULT_USE_CURL_CFFI_HEADERS = False
CONF_LOG_AUTH_DIAGNOSTICS = "log_auth_diagnostics"
DEFAULT_LOG_AUTH_DIAGNOSTICS = True
CONF_EXPIRES_IN = "expires_in"
CONF_ISSUED_AT = "issued_at"
CONF_PASSWORD = "password"
CONF_REFRESH_EXPIRES_IN = "refresh_expires_in"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_REFRESH_TOKEN_ISSUED_AT = "refresh_token_issued_at"
CONF_SCAN_INTERVAL_MINUTES = "scan_interval_minutes"
CONF_TOKEN_TYPE = "token_type"
CONF_USERNAME = "username"
# Config-flow-only field: the raw apiV2Auth blob (or bare access token) pasted in the
# token setup step. It is parsed into the CONF_ACCESS_TOKEN/CONF_REFRESH_TOKEN/timing keys
# and is never itself persisted to the config entry.
CONF_TOKEN = "token"

# Public web-client id used by the HelloFresh frontend for the /gw/auth/token and
# /gw/login calls (observed as ``client_id=senf`` / ``NEXT_PUBLIC_GW_CLIENT_ID``).
GW_CLIENT_ID = "senf"

DEFAULT_COUNTRY = "us"
DEFAULT_SCAN_INTERVAL_MINUTES = 180
DEFAULT_ENABLE_PUBLIC_MENU_FALLBACK = True
MIN_SCAN_INTERVAL_MINUTES = 5
MAX_SCAN_INTERVAL_MINUTES = 1440

# How many weeks of past delivery history to fetch and make browsable. Default is ~6 months,
# which keeps the per-poll deliveries/past-deliveries payload modest; users who want a full year
# or more can raise it (up to ~2 years). Lowering it shrinks the payload further; the minimum
# still keeps the current + a couple of recent weeks. Used for BOTH the ranged display window and
# the past-deliveries pagination floor.
CONF_HISTORY_WEEKS = "history_weeks"
DEFAULT_HISTORY_WEEKS = 26
MIN_HISTORY_WEEKS = 1
MAX_HISTORY_WEEKS = 104

# How many weeks after its delivery date a week keeps its full browsable menu instead of
# collapsing to delivered-meals-only (whole weeks — HelloFresh's natural unit). HelloFresh
# still publishes the real menu for the current and immediately previous weeks, so within
# this window the validated per-week menu stays visible (with the delivered meals overlaid
# as the selection); older weeks show only what shipped, since their "menu" from the API is
# an unusable multi-week aggregate. User option like history_weeks; 0 disables the grace
# entirely (past weeks always delivered-only). The card's Menu reads the configured
# value from the get_weeks account payload. Values past ~2 weeks buy little: HelloFresh
# stops serving a real menu for older weeks, whose fetch then fails validation and the week
# falls back to delivered-only anyway.
CONF_MENU_GRACE_WEEKS = "menu_grace_weeks"
DEFAULT_MENU_GRACE_WEEKS = 2

# HelloFresh's working recipe-image host (Cloudinary). Several payloads carry only a bare path
# ("/image/x.jpg", "/ingredient/y.png") and are joined to this; the `hellofresh_s3` segment is
# required. w_640 keeps the default affordable; the cards rewrite the width they display.
RECIPE_IMAGE_BASE = "https://img.hellofresh.com/f_auto,fl_lossy,q_auto,w_640/hellofresh_s3"
MIN_MENU_GRACE_WEEKS = 0
MAX_MENU_GRACE_WEEKS = 3

# Whether to raise Home Assistant Repairs warnings when HelloFresh data quality degrades
# (public-menu fallback active, unrecognized payload shape, account data unavailable,
# blocked write actions). These are advisory — data keeps flowing either way — so users
# who find them noisy can turn them off; any existing warnings are cleared on the next
# refresh. A single warning can also be silenced with "Ignore" on the Repairs screen.
CONF_SHOW_DATA_QUALITY_ISSUES = "show_data_quality_issues"
DEFAULT_SHOW_DATA_QUALITY_ISSUES = True

# Whether each poll should resolve which meals are bookmarked in the customer's cookbook, so
# the card's Menu can show a favorite heart. Costs one extra batched request per refresh
# (HelloFresh has no "list my favorites" endpoint — the ids on the menu must be sent to a
# filter endpoint to learn which are bookmarked). Turn off to skip that request entirely; the
# add/remove favorite services keep working either way.
CONF_ENABLE_FAVORITES = "enable_favorites"
DEFAULT_ENABLE_FAVORITES = True

# Whether to create the per-week pantry-prep to-do lists (the ingredients a box's meals need
# that HelloFresh does NOT ship — salt, oil, butter). On by default. Turning it off removes
# both list entities and skips their recipe-detail lookups, which are the only requests the
# to-do platform makes; everything else about the integration is unaffected. Changing it
# reloads the entry, so the lists appear/disappear immediately.
CONF_ENABLE_PREP_LISTS = "enable_prep_lists"
DEFAULT_ENABLE_PREP_LISTS = True

# A "HelloFresh" entry in Home Assistant's sidebar that opens the HelloFresh card full screen
# (frontend.py registers it), so the whole experience needs no dashboard. On by default; with
# several accounts each gets its own entry. Changing it reloads the entry, which re-syncs the
# sidebar.
CONF_SHOW_SIDEBAR_PANEL = "show_sidebar_panel"
DEFAULT_SHOW_SIDEBAR_PANEL = True

# The Week tab: plan which day each meal in the box (and each Market item bought) gets cooked,
# shown as timed events on a Meals calendar and as today's-meal sensors. Always there; nothing
# is stored until something is planned. These settings time the calendar's events. Changing
# any of them reloads the entry. The options form groups them in one collapsible section
# (OPTIONS_SECTION_WEEK_TAB); they are stored flat in entry.options like the rest.
OPTIONS_SECTION_WEEK_TAB = "week_tab"
# Breakfast and lunch appear in a week only when it has Market breakfast/lunch items (or
# something already planned for them); these show them every week, for free-text plans.
CONF_ALWAYS_SHOW_BREAKFAST = "always_show_breakfast"
CONF_ALWAYS_SHOW_LUNCH = "always_show_lunch"
# When each meal's calendar event starts ("HH:MM:SS", the TimeSelector's format) and how long
# it lasts. Dinner can instead last the main's HelloFresh cooking time plus the extra time.
CONF_BREAKFAST_START = "breakfast_start"
CONF_BREAKFAST_MINUTES = "breakfast_minutes"
CONF_LUNCH_START = "lunch_start"
CONF_LUNCH_MINUTES = "lunch_minutes"
CONF_DINNER_START = "dinner_start"
CONF_DINNER_MINUTES = "dinner_minutes"
CONF_DINNER_USE_COOKING_TIME = "dinner_use_cooking_time"
CONF_DINNER_EXTRA_MINUTES = "dinner_extra_minutes"
DEFAULT_BREAKFAST_START = "07:30:00"
DEFAULT_BREAKFAST_MINUTES = 30
DEFAULT_LUNCH_START = "12:00:00"
DEFAULT_LUNCH_MINUTES = 45
DEFAULT_DINNER_START = "17:30:00"
DEFAULT_DINNER_MINUTES = 90
DEFAULT_DINNER_EXTRA_MINUTES = 45
MIN_MEAL_MINUTES = 5
MAX_MEAL_MINUTES = 480
MAX_EXTRA_MINUTES = 240

# Platforms set up for every entry. The to-do platform is conditional (see
# CONF_ENABLE_PREP_LISTS) and is appended by `_entry_platforms` at setup/unload time rather
# than living here, so both paths derive the same list from the same option.
PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CALENDAR,
    Platform.EVENT,
    Platform.SELECT,
    Platform.SWITCH,
]

# While a box is due (its scheduled day, or the day after when the carrier still hasn't
# confirmed it) or a tracked shipment is on the road, the deliveries payload and the carrier
# lookup are re-read on this cadence instead of waiting for the multi-hour account poll. It is
# a light refresh — two or three GETs, no menus — so the arrival lands on the dashboard within
# minutes rather than up to scan_interval_minutes later. Idle days cost nothing: the timer
# ticks, sees no delivery in progress, and returns without a request. User option; 0 turns
# the watch off entirely (delivery state then only moves on the regular poll).
CONF_DELIVERY_WATCH_INTERVAL_MINUTES = "delivery_watch_interval_minutes"
CONF_DELIVERY_TRACKING_REFRESH_INTERVAL_SECONDS = "delivery_tracking_refresh_interval_seconds"
DEFAULT_DELIVERY_WATCH_INTERVAL_MINUTES = 15
MIN_DELIVERY_WATCH_INTERVAL_MINUTES = 0
MAX_DELIVERY_WATCH_INTERVAL_MINUTES = 60

# Tracey live-tracking poll interval (TRACEY_COUNTRIES only). This controls the unauthenticated
# c_hf_getTraceyData endpoint used by the live delivery-tracking sensors while a delivery
# is active. The service/card path has its own one-minute floor for burst protection, so
# exposing lower values would be misleading.
DEFAULT_DELIVERY_TRACKING_REFRESH_INTERVAL_SECONDS = 300
MIN_DELIVERY_TRACKING_REFRESH_INTERVAL_SECONDS = 60
MAX_DELIVERY_TRACKING_REFRESH_INTERVAL_SECONDS = 3600

SERVICE_REFRESH_DATA = "refresh_data"
SERVICE_GET_WEEKS = "get_weeks"
SERVICE_SELECT_MEALS = "select_meals"
SERVICE_SELECT_MARKET_ITEMS = "select_market_items"
SERVICE_SKIP_WEEK = "skip_week"
SERVICE_UNSKIP_WEEK = "unskip_week"
SERVICE_RESCHEDULE_WEEK = "reschedule_week"
SERVICE_CHANGE_DELIVERY_WEEKDAY = "change_delivery_weekday"
SERVICE_CHANGE_PLAN = "change_plan"
SERVICE_APPLY_COUPON = "apply_coupon"
SERVICE_GET_PLAN_OPTIONS = "get_plan_options"
SERVICE_GET_FOOD_PROFILE = "get_food_profile"
SERVICE_SET_FOOD_PROFILE = "set_food_profile"
SERVICE_GET_ACCOUNT_SUMMARY = "get_account_summary"
SERVICE_GET_DELIVERY_OPTIONS = "get_delivery_options"
SERVICE_GET_PLANS = "get_plans"
SERVICE_GET_PRESETS = "get_presets"
SERVICE_GET_SPENDING = "get_spending"
SERVICE_ADD_FAVORITE = "add_favorite"
SERVICE_REMOVE_FAVORITE = "remove_favorite"
SERVICE_GET_FAVORITES = "get_favorites"
SERVICE_GET_RECIPE_COLLECTIONS = "get_recipe_collections"
SERVICE_GET_CATALOG_RECIPES = "get_catalog_recipes"
SERVICE_PREVIEW_MEAL_PRICE = "preview_meal_price"
SERVICE_GET_RECIPE_DETAIL = "get_recipe_detail"
SERVICE_GET_DELIVERY_TRACKING = "get_delivery_tracking"
SERVICE_GET_MENU_COURSES = "get_menu_courses"
SERVICE_GET_MEAL_PLAN = "get_meal_plan"
SERVICE_SET_PLANNED_MEAL = "set_planned_meal"
SERVICE_CLEAR_PLANNED_MEAL = "clear_planned_meal"
SERVICE_CHANGE_WEEK_SERVINGS = "change_week_servings"

ATTR_WEEK_ID = "week_id"
ATTR_TASTE = "taste"
ATTR_HOUSEHOLD = "household"
ATTR_GOALS = "goals"
ATTR_RECIPE_IDS = "recipe_ids"
ATTR_QUANTITIES = "quantities"
ATTR_MARKET_QUANTITIES = "market_quantities"
ATTR_CONFIG_ENTRY_ID = "config_entry_id"
ATTR_RECIPE_ID = "recipe_id"
ATTR_COLLECTION = "collection"
ATTR_LIMIT = "limit"
ATTR_OFFSET = "offset"
ATTR_SEARCH = "search"
ATTR_SERVINGS = "servings"
ATTR_DELIVERY_OPTION = "delivery_option"
ATTR_DELIVERY_INTERVAL = "delivery_interval"
ATTR_PRODUCT_HANDLE = "product_handle"
ATTR_COUPON_CODE = "coupon_code"
ATTR_REPLACE = "replace"
ATTR_SUBSCRIPTION_ID = "subscription_id"
ATTR_FILTERS = "filters"
ATTR_DATE = "date"
ATTR_MEAL = "meal"
ATTR_COURSE = "course"
ATTR_MARKET_ITEM_ID = "market_item_id"
ATTR_TEXT = "text"
ATTR_START_TIME = "start_time"

INTENT_GET_NEXT_DELIVERY = "HelloFreshGetNextDeliveryIntent"
INTENT_GET_MEAL_SELECTION = "HelloFreshGetMealSelectionIntent"
INTENT_REFRESH = "HelloFreshRefreshDataIntent"

# One entry per market HelloFresh actively operates in. Spain (`hellofresh.es`) and Italy
# (`hellofresh.it`) are deliberately absent: both wound down in early 2026 and their sites now
# redirect `/plans` to `/pages/closure`, so an account there can no longer be served. Japan
# (2022) exited earlier and its domain no longer resolves.
COUNTRY_BASE_URLS: dict[str, str] = {
    "us": "https://www.hellofresh.com",
    "ca": "https://www.hellofresh.ca",
    "uk": "https://www.hellofresh.co.uk",
    "au": "https://www.hellofresh.com.au",
    "nz": "https://www.hellofresh.co.nz",
    "de": "https://www.hellofresh.de",
    "at": "https://www.hellofresh.at",
    "ch": "https://www.hellofresh.ch",
    "nl": "https://www.hellofresh.nl",
    "be": "https://www.hellofresh.be",
    "lu": "https://www.hellofresh.lu",
    "fr": "https://www.hellofresh.fr",
    "ie": "https://www.hellofresh.ie",
    "dk": "https://www.hellofresh.dk",
    "no": "https://www.hellofresh.no",
    "se": "https://www.hellofresh.se",
}

# Countries where HelloFresh runs its own last-mile delivery fleet AND the Tracey live
# tracking stack (a tracking site + its cloud function) is confirmed to exist, mapped to the
# tracking site whose page calls the cloud function (sent as Origin/Referer). The
# live-tracking sensors, the get_delivery_tracking service payload, and the HelloFresh card's
# live tracking exist only for these markets — elsewhere the underlying data simply does not
# exist (third party carriers expose only coarse shipment status).
#   nl: hftrack.nl, per the community capture in issue #6.
#   de: status.hellofresh.de/<tracking number>; a user confirmed the page calls the same
#       c_hf_getTraceyData with the URL's last segment as the token (issue #12).
# Belgium/Luxembourg likely also qualify but are unverified, so they stay off until a user
# there confirms.
TRACEY_SITES = {
    "nl": "https://www.hftrack.nl",
    "de": "https://status.hellofresh.de",
}
TRACEY_COUNTRIES = frozenset(TRACEY_SITES)

# The config-flow key is not always the ISO 3166 country code HelloFresh's API expects.
# Notably the UK site selects `uk` but the API uses `GB` (confirmed from a HAR:
# `/gw/auth/email/status` posts `{"country":"GB"}`). Sending the wrong code (e.g. `UK`)
# makes /gw/login and /gw/refresh fail, which is why the integration didn't work outside
# the US. Map each config key to the API country code; unlisted keys upper-case as-is.
COUNTRY_API_CODES: dict[str, str] = {
    "uk": "GB",
}

# Default API locale per config key. The frontends use the native locale (e.g. `de-DE`).
# A subscription's own `locale` from the account payload overrides this once loaded; this
# is only the value used for the initial pre-subscription calls (including login/refresh).
# Non-English locales were read from each market's own site rather than assumed, so the
# multilingual markets use what HelloFresh actually serves: Belgium is `nl-BE` (not fr-BE),
# Luxembourg `fr-LU`, Switzerland `de-CH`, and Norway the Bokmål tag `nb-NO` (not `no-NO`).
COUNTRY_API_LOCALES: dict[str, str] = {
    "us": "en-US",
    "ca": "en-CA",
    "uk": "en-GB",
    "au": "en-AU",
    "nz": "en-NZ",
    "de": "de-DE",
    "at": "de-AT",
    "ch": "de-CH",
    "nl": "nl-NL",
    "be": "nl-BE",
    "lu": "fr-LU",
    "fr": "fr-FR",
    "ie": "en-IE",
    "dk": "da-DK",
    "no": "nb-NO",
    "se": "sv-SE",
}


def api_country_code(country: str) -> str:
    """Return the ISO country code HelloFresh's API expects for a config-flow key."""
    return COUNTRY_API_CODES.get(country, country.upper())


def api_locale(country: str) -> str:
    """Return the default API locale for a config-flow key."""
    return COUNTRY_API_LOCALES.get(country, f"en-{api_country_code(country)}")
