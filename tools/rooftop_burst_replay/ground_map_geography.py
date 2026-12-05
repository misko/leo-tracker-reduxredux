"""Offline Natural Earth geography and local orthographic coordinates on WGS84."""

from functools import lru_cache
from pathlib import Path

import numpy as np
from matplotlib.path import Path as PlotPath
from matplotlib.transforms import Bbox

A = 6378.137  # km
B = A * (1 - 1 / 298.257223563)
SCALE = np.array([A, A, B])


def surface(lon, lat):
    lon, lat = np.broadcast_arrays(np.deg2rad(lon), np.deg2rad(lat))
    normal = np.stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)), axis=-1)
    return normal * SCALE**2 / np.linalg.norm(normal * SCALE, axis=-1, keepdims=True)


class LocalMap:
    """Tangent-plane projection of zero-altitude geodetic subpoints in kilometres."""

    def __init__(self, lon_deg, lat_deg):
        lon, lat = np.deg2rad([lon_deg, lat_deg])
        self.origin = surface(lon_deg, lat_deg)
        self.east = np.array([-np.sin(lon), np.cos(lon), 0])
        self.up = np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
        self.north = np.cross(self.up, self.east)

    def project(self, lon, lat):
        xyz = surface(lon, lat)
        delta = xyz - self.origin
        xy = np.stack((delta @ self.east, delta @ self.north), axis=-1)
        # The far side of Earth projects onto the same plane; it is never in the map.
        return np.where(((xyz / SCALE**2) @ self.up > 0)[..., None], xy, np.nan)

    def inverse(self, east, north):
        east, north = np.broadcast_arrays(east, north)
        xyz = self.origin + east[..., None] * self.east + north[..., None] * self.north
        p, u = xyz / SCALE, self.up / SCALE
        b = p @ u
        c = np.sum(p * p, axis=-1) - 1
        discriminant = b * b - np.dot(u, u) * c
        dz = -c / (b + np.sqrt(np.maximum(0, discriminant)))
        q = xyz + dz[..., None] * self.up
        lon = np.rad2deg(np.arctan2(q[..., 1], q[..., 0]))
        lat = np.rad2deg(np.arctan2(q[..., 2], (B / A) ** 2 * np.hypot(q[..., 0], q[..., 1])))
        return np.where(discriminant >= 0, lon, np.nan), np.where(discriminant >= 0, lat, np.nan)


@lru_cache(maxsize=1)
def atlas():
    with np.load(Path(__file__).with_name("ground-track-geography.npz")) as data:
        return {k: data[k] for k in data}


def classify(lon, lat):
    """Resolve native land/lake rings in longitude strips across the date line and poles."""
    lon, lat = np.broadcast_arrays((np.asarray(lon) + 180) % 360 - 180, lat)
    shape = lon.shape
    x, y = lon.ravel(), lat.ravel()
    output = np.zeros(len(x), np.uint8)
    data = atlas()
    boxes, starts = data["bounds"], data["starts"]
    strips = np.floor((x + 180) / 5)
    for band in np.unique(strips):
        indices = np.flatnonzero(strips == band)
        if not len(indices):
            continue
        xx, yy = x[indices], y[indices]
        points = np.column_stack((xx, yy))
        rect = Bbox.from_extents(xx.min() - 1e-4, yy.min() - 1e-4, xx.max() + 1e-4, yy.max() + 1e-4)
        rings = np.flatnonzero(
            (boxes[:, 0] <= rect.xmax)
            & (boxes[:, 2] >= rect.xmin)
            & (boxes[:, 1] <= rect.ymax)
            & (boxes[:, 3] >= rect.ymin)
        )
        for r in rings:
            ring = np.cumsum(data["deltas"][starts[r] : starts[r + 1]], axis=0) / 100_000
            path = PlotPath(ring, closed=True).clip_to_bbox(rect)
            output[indices[path.contains_points(points)]] = data["colors"][r]
    return output.reshape(shape)


def local_background(frame, half_width_km=2.5, pixels=220, center_km=(0, 0)):
    step = 2 * half_width_km / pixels
    axis = np.linspace(-half_width_km + step / 2, half_width_km - step / 2, pixels)
    lon, lat = frame.inverse(*np.meshgrid(axis + center_km[0], axis + center_km[1]))
    return classify(lon, lat)
