"""Event platform for HelloFresh: delivery lifecycle transitions."""

from __future__ import annotations

from homeassistant.components.event import (
    ENTITY_ID_FORMAT,
    EventEntity,
    EventEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import (
    DELIVERY_EVENT_TYPES,
    HelloFreshConfigEntry,
    HelloFreshDataUpdateCoordinator,
)
from .entity import HelloFreshCoordinatorEntity

EVENTS: tuple[EventEntityDescription, ...] = (
    EventEntityDescription(
        key="delivery_events",
        translation_key="delivery_events",
        event_types=DELIVERY_EVENT_TYPES,
        icon="mdi:package-variant-closed",
    ),
)


# Coordinator-based: entities never poll on their own, so entity-update parallelism is
# irrelevant — declared 0 (unlimited) per the integration quality scale's convention.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HelloFreshConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the HelloFresh delivery event entity."""
    coordinator = entry.runtime_data
    async_add_entities(HelloFreshDeliveryEvent(coordinator, description) for description in EVENTS)


class HelloFreshDeliveryEvent(HelloFreshCoordinatorEntity, EventEntity):
    """Fires once per lifecycle transition the coordinator detects between polls.

    Event types: ``box_shipped``, ``box_delivered``, ``delivery_failed``, ``week_skipped``,
    ``week_unskipped``, ``selection_locked``, ``menu_published``, ``box_delayed``,
    ``box_early`` and ``selection_deadline_approaching``, each carrying the week id,
    subscription id, display name and delivery date (plus carrier details, the revised date or
    the deadline where relevant). Automations trigger on the entity's event type instead of
    diffing sensor states. The coordinator's delivery-day watch makes ``box_shipped`` /
    ``box_delivered`` land within minutes of the carrier reporting them, and timers fire
    ``selection_deadline_approaching`` a day before a week's deadline and ``selection_locked``
    at the deadline itself.
    """

    def __init__(
        self,
        coordinator: HelloFreshDataUpdateCoordinator,
        description: EventEntityDescription,
    ) -> None:
        """Initialize the event entity."""
        super().__init__(coordinator, ENTITY_ID_FORMAT, description.key, description)
        # Events recorded before this entity existed are history, not news: start consuming
        # from the coordinator's current serial.
        self._consumed_serial = coordinator.event_serial

    @callback
    def _handle_coordinator_update(self) -> None:
        """Fire every event recorded since the last one this entity emitted.

        An update without a new event still writes the state, so the entity goes unavailable
        with a failed poll and back with a good one, like every other entity.
        """
        emitted = False
        for serial, event_type, attributes in self.coordinator.delivery_events:
            if serial <= self._consumed_serial:
                continue
            self._consumed_serial = serial
            self._trigger_event(event_type, attributes)
            # Write after each event so back-to-back transitions each reach the state
            # machine (an event entity's state is only ever its latest event).
            self.async_write_ha_state()
            emitted = True
        if not emitted:
            self.async_write_ha_state()
