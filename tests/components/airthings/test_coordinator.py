"""Test the Airthings coordinator."""

from dataclasses import replace
from datetime import datetime, timedelta

from airthings import (
    Airthings,
    AirthingsDevice,
    AirthingsError,
    AirthingsRateLimit,
    AirthingsRateLimitError,
)
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from . import setup_integration

pytestmark = pytest.mark.parametrize("airthings_fixture", ["wave_plus"])

NOW = datetime(2026, 10, 22, 12, 0, 0, tzinfo=dt_util.UTC)


def _set_recorded(
    client: Airthings, device: AirthingsDevice, *recorded: datetime | None
) -> None:
    client.update_devices.return_value = {
        f"{device.device_id}_{index}": replace(
            device, device_id=f"{device.device_id}_{index}", recorded=value
        )
        for index, value in enumerate(recorded)
    }


async def _polled_after(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    client: Airthings,
    seconds: float,
) -> bool:
    """Return if the cloud was polled within the given time, but not before."""
    client.update_devices.reset_mock()
    freezer.tick(seconds - 2)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    early = client.update_devices.call_count
    freezer.tick(4)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    return (early, client.update_devices.call_count) == (0, 1)


@pytest.mark.parametrize(
    ("ages", "delay"),
    [
        pytest.param([120], 225, id="next_sample_of_device"),
        pytest.param([120, 60, 200], 145, id="earliest_next_sample_of_devices"),
        pytest.param([120, None], 225, id="device_without_recorded_time_is_ignored"),
        pytest.param([300], 45, id="not_faster_than_minimum"),
        pytest.param([400], 45, id="late_sample_is_looked_for_again"),
        pytest.param([700], 360, id="missing_sample_is_not_waited_for"),
        pytest.param([-120], 360, id="not_slower_than_fixed_interval"),
        pytest.param([None], 360, id="fixed_interval_without_recorded_time"),
    ],
)
async def test_polls_when_next_sample_is_expected(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_airthings_client: Airthings,
    mock_airthings_device: AirthingsDevice,
    freezer: FrozenDateTimeFactory,
    ages: list[int | None],
    delay: int,
) -> None:
    """Test the next poll is 45 seconds after the next 5 minute sample is expected."""
    freezer.move_to(NOW)
    _set_recorded(
        mock_airthings_client,
        mock_airthings_device,
        *(age if age is None else NOW - timedelta(seconds=age) for age in ages),
    )
    await setup_integration(hass, mock_config_entry)

    assert await _polled_after(hass, freezer, mock_airthings_client, delay)


async def test_sample_interval_is_inferred_from_recorded_times(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_airthings_client: Airthings,
    mock_airthings_device: AirthingsDevice,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test the time between two samples of a device sets when it is polled next."""
    freezer.move_to(NOW)
    recorded = NOW - timedelta(seconds=45)
    _set_recorded(mock_airthings_client, mock_airthings_device, recorded)
    await setup_integration(hass, mock_config_entry)

    # Recorded 2 minutes after the first sample, so the next one is already late
    recorded += timedelta(minutes=2)
    _set_recorded(mock_airthings_client, mock_airthings_device, recorded)
    assert await _polled_after(hass, freezer, mock_airthings_client, 300)

    # Recorded 4 minutes after the second sample, 34 seconds before it is fetched
    recorded += timedelta(minutes=4)
    _set_recorded(mock_airthings_client, mock_airthings_device, recorded)
    assert await _polled_after(hass, freezer, mock_airthings_client, 45)

    recorded += timedelta(minutes=4)
    _set_recorded(mock_airthings_client, mock_airthings_device, recorded)
    assert await _polled_after(hass, freezer, mock_airthings_client, 251)

    # A second part of a sample, recorded shortly after, does not set the interval
    recorded += timedelta(seconds=30)
    _set_recorded(mock_airthings_client, mock_airthings_device, recorded)
    assert await _polled_after(hass, freezer, mock_airthings_client, 238)

    assert await _polled_after(hass, freezer, mock_airthings_client, 45)


async def test_polls_at_fixed_interval_after_update_failure(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_airthings_client: Airthings,
    mock_airthings_device: AirthingsDevice,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Test a failed update is retried at the fixed interval."""
    freezer.move_to(NOW)
    _set_recorded(
        mock_airthings_client, mock_airthings_device, NOW - timedelta(seconds=120)
    )
    await setup_integration(hass, mock_config_entry)

    mock_airthings_client.update_devices.side_effect = AirthingsError("boom")
    assert await _polled_after(hass, freezer, mock_airthings_client, 225)

    assert await _polled_after(hass, freezer, mock_airthings_client, 360)


@pytest.mark.parametrize(
    ("remaining", "delay"),
    [
        pytest.param(24, 225, id="enough_requests_remaining"),
        pytest.param(23, 360, id="few_requests_remaining"),
    ],
)
async def test_polls_at_fixed_interval_when_rate_limit_is_low(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_airthings_client: Airthings,
    mock_airthings_device: AirthingsDevice,
    freezer: FrozenDateTimeFactory,
    remaining: int,
    delay: int,
) -> None:
    """Test polling slows down below a fifth of the request limit."""
    freezer.move_to(NOW)
    _set_recorded(
        mock_airthings_client, mock_airthings_device, NOW - timedelta(seconds=120)
    )
    mock_airthings_client.rate_limit = AirthingsRateLimit(
        limit=120, remaining=remaining, reset=NOW + timedelta(hours=1)
    )
    await setup_integration(hass, mock_config_entry)

    assert await _polled_after(hass, freezer, mock_airthings_client, delay)


@pytest.mark.parametrize(
    ("retry_after", "delay"),
    [
        pytest.param(600, 600, id="retry_after"),
        pytest.param(None, 360, id="no_retry_after"),
    ],
)
async def test_waits_after_rate_limit_is_exceeded(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_airthings_client: Airthings,
    mock_airthings_device: AirthingsDevice,
    freezer: FrozenDateTimeFactory,
    retry_after: int | None,
    delay: int,
) -> None:
    """Test the next poll waits as long as the cloud asks for."""
    freezer.move_to(NOW)
    _set_recorded(
        mock_airthings_client, mock_airthings_device, NOW - timedelta(seconds=120)
    )
    await setup_integration(hass, mock_config_entry)

    mock_airthings_client.update_devices.side_effect = AirthingsRateLimitError(
        retry_after
    )
    assert await _polled_after(hass, freezer, mock_airthings_client, 225)

    assert await _polled_after(hass, freezer, mock_airthings_client, delay)
