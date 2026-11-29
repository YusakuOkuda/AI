"""Shared collision dimensions for the fixed warehouse map."""

WORLD_BOUNDS = (-9.6, 9.6, -26.0, 26.0)

# center-x, center-y, half-x, half-y, center-z, half-z
SOLID_AABBS = (
    (-10.5, 0, 0.5, 27.5, 3.6, 3.6), (10.5, 0, 0.5, 27.5, 3.6, 3.6),
    (0, 27, 10, 0.5, 3.6, 3.6), (0, -27, 10, 0.5, 3.6, 3.6),
    (-6.5, -4, 2.2, 3.4, 2.4, 2.4), (6.5, 4, 2.2, 3.4, 2.4, 2.4),
    (-6.5, 10, 2.2, 3.4, 2.4, 2.4), (6.5, -10, 2.2, 3.4, 2.4, 2.4),
    (-3.2, 8, 1.4, 2.1, 1.5, 1.5), (3.2, -8, 1.4, 2.1, 1.5, 1.5),
    (0, 1.2, 1.1, 2.5, 1.5, 1.5), (-8.5, 15, 0.8, 1.4, 1.5, 1.5),
    (8.4, -16, 0.9, 1.5, 1.5, 1.5),
    (-8.7, -15, 0.45, 0.45, 1.8, 1.8), (8.7, 15, 0.45, 0.45, 1.8, 1.8),
    (-8.7, 0, 0.45, 0.45, 1.8, 1.8), (8.7, 0, 0.45, 0.45, 1.8, 1.8),
    (-2.2, -13, 0.85, 0.85, 0.72, 0.72), (2.2, 13, 0.85, 0.85, 0.72, 0.72),
    (-8.2, 7, 0.85, 0.85, 0.72, 0.72), (8.2, -7, 0.85, 0.85, 0.72, 0.72),
)


def position_blocked(x: float, y: float, eye_z: float, crouched: bool,
                     player_radius: float = 0.42) -> bool:
    left, right, back, front = WORLD_BOUNDS
    if x < left + player_radius or x > right - player_radius:
        return True
    if y < back + player_radius or y > front - player_radius:
        return True
    player_top = 1.12 if crouched else 1.88
    for cx, cy, sx, sy, cz, sz in SOLID_AABBS:
        if abs(x - cx) < sx + player_radius and abs(y - cy) < sy + player_radius:
            if cz - sz < player_top and cz + sz > 0.0:
                return True
    return False


def segment_intersects_box(start: tuple[float, float, float],
                           end: tuple[float, float, float],
                           box: tuple[float, float, float, float, float, float]) -> bool:
    """Slab intersection for a finite segment and an axis-aligned box."""
    cx, cy, sx, sy, cz, sz = box
    low = (cx - sx, cy - sy, cz - sz)
    high = (cx + sx, cy + sy, cz + sz)
    t_min, t_max = 0.0, 1.0
    for axis in range(3):
        origin = start[axis]
        delta = end[axis] - origin
        if abs(delta) < 1e-9:
            if origin < low[axis] or origin > high[axis]:
                return False
            continue
        first = (low[axis] - origin) / delta
        second = (high[axis] - origin) / delta
        if first > second:
            first, second = second, first
        t_min = max(t_min, first)
        t_max = min(t_max, second)
        if t_min > t_max:
            return False
    return t_max > 0.0 and t_min < 1.0
