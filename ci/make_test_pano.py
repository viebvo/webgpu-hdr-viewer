"""A small synthetic 360 x 180 degree HDR panorama (sky, ground, a very bright sun) for the self test of the builds."""
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import convert  # noqa: E402

W, H = 2048, 1024
lon = (np.arange(W) + 0.5) / W * 2 * np.pi - np.pi
lat = np.pi / 2 - (np.arange(H) + 0.5) / H * np.pi
lon, lat = np.meshgrid(lon, lat)
rng = np.random.default_rng(1)

sky = np.stack([0.35 + 0.2 * np.cos(lat), 0.55 + 0.2 * np.cos(lat), np.full_like(lat, 1.1)], -1)
checker = ((np.floor(lon * 12 / np.pi) + np.floor(lat * 12 / np.pi)) % 2)[..., None]
ground = (0.05 + 0.12 * checker) * np.array([1.0, 0.85, 0.65])
img = np.where((lat > 0)[..., None], sky, ground)
sun = np.exp(-(((lon - 0.6) ** 2 + (lat - 0.5) ** 2) / 0.002))[..., None]
img = (img + 60.0 * sun * np.array([1.0, 0.9, 0.7])) * rng.uniform(0.98, 1.02, (H, W, 1))

convert.save_reference_hdr(img.astype(np.float32), sys.argv[1])
print("written", sys.argv[1])
