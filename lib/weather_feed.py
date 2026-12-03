#!/usr/bin/env python3
"""Fetch current and today's forecast from Open-Meteo (no auth required) (marvin#673)."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import stamped

CACHE_DIR = Path.home() / ".claude" / "cache"
CACHE_PATH = CACHE_DIR / "weather.json"
OVERRIDES = Path.home() / ".claude" / "catalog" / "overrides.json"
TOLERANCE_S = 3600  # Cache weather for 1 hour


def _get_coordinates() -> tuple[float, float] | None:
	"""Get latitude, longitude from ~/.claude/catalog/overrides.json under 'weather' key.

	Expected format: {"weather": {"latitude": -104.9, "longitude": 40.2}} or
	{"weather": "Longmont, CO"} (location string, not supported yet).

	Returns (lat, lon) or None if not configured/malformed.
	"""
	if not OVERRIDES.exists():
		return None

	try:
		data = json.loads(OVERRIDES.read_text())
		weather_config = data.get("weather")
		if not weather_config:
			return None

		if isinstance(weather_config, dict):
			lat = weather_config.get("latitude")
			lon = weather_config.get("longitude")
			if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
				return (float(lat), float(lon))
	except (json.JSONDecodeError, ValueError, TypeError):
		pass

	return None


def fetch_today() -> list[dict]:
	"""Fetch current and today's forecast from Open-Meteo.

	Returns list of dicts with keys: type (current|forecast), temperature, condition, hour (for forecast).
	Raises OSError on network failure, permission error, or missing location config.
	"""
	coords = _get_coordinates()
	if not coords:
		raise OSError("weather location not configured in ~/.claude/catalog/overrides.json")

	lat, lon = coords
	now = datetime.now(timezone.utc)

	# Check cache
	cache = stamped.read(CACHE_PATH, now=now, default_tolerance_s=TOLERANCE_S)
	if cache.value and not cache.stale:
		return cache.value.get("forecast", [])

	# Fetch from Open-Meteo
	import urllib.request
	url = f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,weather_code&hourly=temperature_2m,weather_code&timezone=auto&start_date={now.date()}&end_date={now.date()}"

	try:
		with urllib.request.urlopen(url, timeout=10) as response:
			data = json.loads(response.read())
	except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, TimeoutError) as e:
		raise OSError(f"Weather fetch failed: {str(e)[:80]}")

	# Parse current and today's forecast
	forecast = []
	current = data.get("current", {})
	if current:
		forecast.append({
			"type": "current",
			"temperature": current.get("temperature_2m"),
			"condition": _weather_code_to_text(current.get("weather_code", 0))
		})

	hourly = data.get("hourly", {})
	if hourly and hourly.get("time"):
		for i, time_str in enumerate(hourly["time"]):
			dt = datetime.fromisoformat(time_str.replace("Z", "+00:00"))
			if dt.date() == now.date():
				temps = hourly.get("temperature_2m", [])
				codes = hourly.get("weather_code", [])
				if i < len(temps) and i < len(codes):
					forecast.append({
						"type": "forecast",
						"hour": dt.hour,
						"temperature": temps[i],
						"condition": _weather_code_to_text(codes[i])
					})

	# Cache the result
	CACHE_DIR.mkdir(parents=True, exist_ok=True)
	stamped.write(CACHE_PATH, {"forecast": forecast}, tolerance_s=TOLERANCE_S, now=now)

	return forecast


def _weather_code_to_text(code: int) -> str:
	"""Map WMO weather code to readable text."""
	codes = {
		0: "Clear",
		1: "Mostly clear",
		2: "Partly cloudy",
		3: "Overcast",
		45: "Foggy",
		48: "Foggy (rime)",
		51: "Light drizzle",
		53: "Moderate drizzle",
		55: "Heavy drizzle",
		61: "Light rain",
		63: "Moderate rain",
		65: "Heavy rain",
		71: "Light snow",
		73: "Moderate snow",
		75: "Heavy snow",
		77: "Snow grains",
		80: "Light showers",
		81: "Moderate showers",
		82: "Heavy showers",
		85: "Light snow showers",
		86: "Heavy snow showers",
		95: "Thunderstorm",
		96: "Thunderstorm with hail",
		99: "Thunderstorm with hail"
	}
	return codes.get(code, "Unknown")
