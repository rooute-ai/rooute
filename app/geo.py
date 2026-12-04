"""Distance helpers for the municipality area check."""

from __future__ import annotations

import math

EARTH_RADIUS_KM = 6371.0088


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def inside_area(lat: float, lng: float, area: tuple[float, float, float]) -> bool:
    centre_lat, centre_lng, radius_km = area
    return distance_km(lat, lng, centre_lat, centre_lng) <= radius_km
