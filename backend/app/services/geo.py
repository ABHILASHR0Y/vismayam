"""Shared geospatial helpers for SafeRoute."""

import math
from typing import Iterable, Sequence

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in meters between two WGS84 points."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_M * c


def _point_to_segment_projection(
    p_lat: float,
    p_lng: float,
    a_lat: float,
    a_lng: float,
    b_lat: float,
    b_lng: float,
) -> tuple[float, float]:
    """Return (distance_m, t in [0, 1]) from point P onto segment AB."""
    if a_lat == b_lat and a_lng == b_lng:
        return haversine_m(p_lat, p_lng, a_lat, a_lng), 0.0

    ref_lat = math.radians((a_lat + b_lat) * 0.5)
    cos_lat = max(0.05, math.cos(ref_lat))
    m_per_deg_lat = 111_320.0
    m_per_deg_lng = 111_320.0 * cos_lat

    ax, ay = a_lng * m_per_deg_lng, a_lat * m_per_deg_lat
    bx, by = b_lng * m_per_deg_lng, b_lat * m_per_deg_lat
    px, py = p_lng * m_per_deg_lng, p_lat * m_per_deg_lat

    dx = bx - ax
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return math.hypot(px - ax, py - ay), 0.0

    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y), t


def project_point_onto_polyline(
    lat: float,
    lng: float,
    geometry: Sequence[Sequence[float]],
) -> tuple[float, float]:
    """Return (min_distance_m, progress_fraction in [0, 1]) onto a [[lng, lat], ...] line."""
    if not geometry:
        return float("inf"), 0.0
    if len(geometry) == 1:
        return haversine_m(lat, lng, geometry[0][1], geometry[0][0]), 0.0

    seg_lengths: list[float] = []
    total_len = 0.0
    for idx in range(len(geometry) - 1):
        seg_len = haversine_m(
            geometry[idx][1],
            geometry[idx][0],
            geometry[idx + 1][1],
            geometry[idx + 1][0],
        )
        seg_lengths.append(seg_len)
        total_len += seg_len

    best_dist = float("inf")
    traversed_at_best = 0.0
    running = 0.0

    for idx in range(len(geometry) - 1):
        a_lng, a_lat = geometry[idx][0], geometry[idx][1]
        b_lng, b_lat = geometry[idx + 1][0], geometry[idx + 1][1]
        dist, t = _point_to_segment_projection(lat, lng, a_lat, a_lng, b_lat, b_lng)
        if dist < best_dist:
            best_dist = dist
            traversed_at_best = running + t * seg_lengths[idx]
        running += seg_lengths[idx]

    fraction = (traversed_at_best / total_len) if total_len > 0 else 0.0
    return best_dist, max(0.0, min(1.0, fraction))


def min_distance_to_polyline_m(
    lat: float,
    lng: float,
    geometry: Sequence[Sequence[float]],
) -> float:
    """Return minimum distance in meters from (lat, lng) to a [[lng, lat], ...] polyline."""
    dist, _ = project_point_onto_polyline(lat, lng, geometry)
    return dist


def bounding_box_for_geometries(
    geometries: Iterable[Sequence[Sequence[float]]],
    padding_deg: float = 0.004,
) -> tuple[float, float, float, float] | None:
    """Compute (south, west, north, east) bbox around one or more [[lng, lat], ...] lines."""
    min_lat = float("inf")
    min_lng = float("inf")
    max_lat = float("-inf")
    max_lng = float("-inf")
    has_point = False

    for geom in geometries:
        for coord in geom:
            if len(coord) < 2:
                continue
            has_point = True
            lng, lat = coord[0], coord[1]
            min_lat = min(min_lat, lat)
            max_lat = max(max_lat, lat)
            min_lng = min(min_lng, lng)
            max_lng = max(max_lng, lng)

    if not has_point:
        return None
    return (
        max(-90.0, min_lat - padding_deg),
        max(-180.0, min_lng - padding_deg),
        min(90.0, max_lat + padding_deg),
        min(180.0, max_lng + padding_deg),
    )
