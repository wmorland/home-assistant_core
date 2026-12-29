"""Test the Airthings coordinator."""

from airthings import Airthings, AirthingsRateLimitError
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from homeassistant.core import HomeAssistant

from . import setup_integration

pytestmark = pytest.mark.parametrize("airthings_fixture", ["wave_plus"])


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
    freezer: FrozenDateTimeFactory,
    retry_after: int | None,
    delay: int,
) -> None:
    """Test the next poll waits as long as the cloud asks for."""
    await setup_integration(hass, mock_config_entry)

    mock_airthings_client.update_devices.side_effect = AirthingsRateLimitError(
        retry_after
    )
    assert await _polled_after(hass, freezer, mock_airthings_client, 360)

    assert await _polled_after(hass, freezer, mock_airthings_client, delay)
