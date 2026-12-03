"""Tests for weather_feed.py (marvin#673)."""
from unittest.mock import patch, MagicMock
import json
from pathlib import Path
from datetime import datetime, timezone
import weather_feed as wf


def test_fetch_today_raises_on_missing_location():
	"""fetch_today() raises OSError when location not configured."""
	with patch("weather_feed.OVERRIDES", Path("/nonexistent/.claude/catalog/overrides.json")):
		try:
			wf.fetch_today()
			assert False, "Should have raised OSError"
		except OSError as e:
			assert "not configured" in str(e)


def test_fetch_today_returns_list_of_dicts():
	"""fetch_today() returns list of dicts with type, temperature, condition."""
	overrides = {"weather": {"latitude": 40.1672, "longitude": -105.1019}}
	with patch("weather_feed.OVERRIDES") as mock_overrides, \
	     patch("weather_feed.CACHE_PATH") as mock_cache_path, \
	     patch("weather_feed.stamped") as mock_stamped, \
	     patch("urllib.request.urlopen") as mock_urlopen:

		mock_overrides.exists.return_value = True
		mock_overrides.read_text.return_value = json.dumps(overrides)

		mock_cache = MagicMock()
		mock_cache.value = None
		mock_cache.stale = True
		mock_stamped.read.return_value = mock_cache

		mock_response = MagicMock()
		mock_response.read.return_value = json.dumps({
			"current": {"temperature_2m": 15.0, "weather_code": 1},
			"hourly": {
				"time": ["2026-12-02T00:00", "2026-12-02T01:00"],
				"temperature_2m": [14.5, 13.0],
				"weather_code": [0, 1]
			}
		}).encode()
		mock_urlopen.return_value.__enter__.return_value = mock_response

		forecast = wf.fetch_today()

		assert isinstance(forecast, list)
		assert any(item["type"] == "current" for item in forecast)


def test_get_coordinates_returns_none_on_missing_config():
	"""_get_coordinates() returns None when overrides file doesn't exist."""
	with patch("weather_feed.OVERRIDES", Path("/nonexistent/.claude/catalog/overrides.json")):
		coords = wf._get_coordinates()
		assert coords is None


def test_get_coordinates_parses_valid_location():
	"""_get_coordinates() parses latitude/longitude from overrides."""
	overrides = {"weather": {"latitude": 40.1672, "longitude": -105.1019}}
	with patch("weather_feed.OVERRIDES") as mock_overrides:
		mock_overrides.exists.return_value = True
		mock_overrides.read_text.return_value = json.dumps(overrides)

		coords = wf._get_coordinates()

		assert coords == (40.1672, -105.1019)


def test_get_coordinates_returns_none_on_malformed_json():
	"""_get_coordinates() returns None on malformed JSON."""
	with patch("weather_feed.OVERRIDES") as mock_overrides:
		mock_overrides.exists.return_value = True
		mock_overrides.read_text.return_value = "invalid json"

		coords = wf._get_coordinates()

		assert coords is None


def test_weather_code_to_text_maps_common_codes():
	"""_weather_code_to_text() maps WMO codes to readable text."""
	assert wf._weather_code_to_text(0) == "Clear"
	assert wf._weather_code_to_text(2) == "Partly cloudy"
	assert wf._weather_code_to_text(61) == "Light rain"
	assert wf._weather_code_to_text(99) == "Thunderstorm with hail"
	assert wf._weather_code_to_text(999) == "Unknown"


def test_fetch_today_uses_cache_when_fresh():
	"""fetch_today() returns cached data when cache is fresh."""
	cached_forecast = [{"type": "current", "temperature": 15.0, "condition": "Clear"}]

	with patch("weather_feed._get_coordinates", return_value=(40.1, -105.1)), \
	     patch("weather_feed.stamped") as mock_stamped:

		mock_cache = MagicMock()
		mock_cache.value = {"forecast": cached_forecast}
		mock_cache.stale = False
		mock_stamped.read.return_value = mock_cache

		forecast = wf.fetch_today()

		assert forecast == cached_forecast
		# Should not have called write since cache was fresh
		mock_stamped.write.assert_not_called()
