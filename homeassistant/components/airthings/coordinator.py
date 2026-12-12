"""The Airthings integration."""

from datetime import datetime, timedelta
import logging

from airthings import (
    Airthings,
    AirthingsDevice,
    AirthingsError,
    AirthingsRateLimitError,
)

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
SCAN_INTERVAL = timedelta(minutes=6)
MIN_SCAN_INTERVAL = timedelta(seconds=45)
DEFAULT_SAMPLE_INTERVAL = timedelta(minutes=5)
# Time a sample needs to become available in the cloud after it is recorded
UPLOAD_MARGIN = timedelta(seconds=45)
# Share of the hourly request limit below which polling slows down
LOW_RATE_LIMIT = 0.2

type AirthingsConfigEntry = ConfigEntry[AirthingsDataUpdateCoordinator]


class AirthingsDataUpdateCoordinator(DataUpdateCoordinator[dict[str, AirthingsDevice]]):
    """Coordinator for Airthings data updates."""

    def __init__(
        self,
        hass: HomeAssistant,
        airthings: Airthings,
        config_entry: AirthingsConfigEntry,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=DOMAIN,
            update_method=self._update_method,
            update_interval=SCAN_INTERVAL,
        )
        self.airthings = airthings
        self._recorded: dict[str, datetime] = {}
        self._sample_intervals: dict[str, timedelta] = {}

    async def _update_method(self) -> dict[str, AirthingsDevice]:
        """Get the latest data from Airthings."""
        try:
            devices: dict[str, AirthingsDevice] = await self.airthings.update_devices()
        except AirthingsRateLimitError as err:
            self.update_interval = SCAN_INTERVAL
            raise UpdateFailed(
                f"Unable to fetch data: {err}", retry_after=err.retry_after
            ) from err
        except AirthingsError as err:
            self.update_interval = SCAN_INTERVAL
            raise UpdateFailed(f"Unable to fetch data: {err}") from err
        self.update_interval = self._next_update_interval(devices)
        return devices

    def _next_update_interval(self, devices: dict[str, AirthingsDevice]) -> timedelta:
        """Return the time until the next sample of a device is expected."""
        rate_limit = self.airthings.rate_limit
        if (
            rate_limit is not None
            and rate_limit.remaining < rate_limit.limit * LOW_RATE_LIMIT
        ):
            return SCAN_INTERVAL
        now = dt_util.utcnow()
        delays: list[timedelta] = []
        for device_id, device in devices.items():
            if (recorded := device.recorded) is None:
                continue
            previous = self._recorded.get(device_id)
            if previous is not None and recorded - previous >= MIN_SCAN_INTERVAL:
                self._sample_intervals[device_id] = recorded - previous
            self._recorded[device_id] = recorded
            interval = self._sample_intervals.get(device_id, DEFAULT_SAMPLE_INTERVAL)
            if (delay := recorded + interval + UPLOAD_MARGIN - now) > timedelta(0):
                delays.append(delay)
            elif now - recorded < 2 * interval:
                # The sample is late, look for it again soon
                delays.append(MIN_SCAN_INTERVAL)
        if not delays:
            return SCAN_INTERVAL
        return min(max(min(delays), MIN_SCAN_INTERVAL), SCAN_INTERVAL)
