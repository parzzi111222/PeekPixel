"""Pixel-art image processor, animated GIF/sprite-sheet loader, and built-in pixel mascots."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np
from PIL import Image, ImageSequence

from peekpixel.config import PixelizerSettings

# Curated classic pixel-art palettes (RGB tuples)
PALETTES: dict[str, list[tuple[int, int, int]]] = {
    "pico8": [
        (0, 0, 0),
        (29, 43, 83),
        (126, 37, 83),
        (0, 135, 81),
        (171, 82, 54),
        (95, 87, 79),
        (194, 195, 199),
        (255, 241, 232),
        (255, 0, 77),
        (255, 163, 0),
        (255, 236, 39),
        (0, 228, 54),
        (41, 173, 255),
        (131, 118, 156),
        (255, 119, 168),
        (255, 204, 170),
    ],
    "sweetie16": [
        (26, 28, 44),
        (93, 39, 93),
        (177, 62, 83),
        (239, 125, 87),
        (255, 205, 117),
        (167, 240, 112),
        (56, 183, 100),
        (37, 113, 121),
        (41, 54, 111),
        (59, 93, 201),
        (65, 166, 246),
        (115, 239, 247),
        (244, 244, 244),
        (148, 176, 194),
        (86, 108, 134),
        (51, 60, 87),
    ],
    "gameboy": [
        (15, 56, 15),
        (48, 98, 48),
        (139, 172, 15),
        (155, 188, 15),
    ],
    "endesga32": [
        (190, 74, 47),
        (215, 118, 67),
        (234, 212, 170),
        (228, 166, 114),
        (184, 111, 80),
        (115, 62, 57),
        (62, 39, 49),
        (162, 38, 51),
        (228, 59, 68),
        (247, 118, 34),
        (254, 174, 52),
        (254, 231, 97),
        (99, 199, 77),
        (62, 137, 72),
        (38, 92, 66),
        (25, 60, 62),
        (24, 20, 37),
        (38, 43, 68),
        (58, 68, 102),
        (90, 105, 136),
        (139, 155, 180),
        (192, 203, 220),
        (255, 255, 255),
        (44, 232, 245),
        (0, 149, 233),
        (18, 78, 137),
        (104, 56, 108),
        (181, 80, 136),
        (246, 117, 122),
        (232, 183, 150),
        (194, 133, 105),
        (116, 63, 57),
    ],
    "pastel16": [
        (45, 42, 62),
        (82, 74, 104),
        (141, 134, 168),
        (244, 241, 250),
        (255, 179, 186),
        (255, 223, 186),
        (255, 255, 186),
        (186, 255, 201),
        (186, 225, 255),
        (215, 189, 255),
        (255, 140, 164),
        (255, 184, 112),
        (134, 227, 176),
        (114, 194, 247),
        (178, 138, 247),
        (98, 114, 164),
    ],
}

BAYER_4X4 = (
    np.array(
        [
            [0, 8, 2, 10],
            [12, 4, 14, 6],
            [3, 11, 1, 9],
            [15, 7, 13, 5],
        ],
        dtype=np.float32,
    )
    / 16.0
    - 0.5
)


@dataclass
class SpriteAnimation:
    """Processed pixel-art sprite frames ready for nearest-neighbor display."""

    frames: list[Image.Image]
    durations_ms: list[int]
    pixel_width: int
    pixel_height: int
    source_label: str = "Preset"


def _render_ascii_sprite(
    grid: list[str], color_map: dict[str, tuple[int, int, int, int]]
) -> Image.Image:
    height = len(grid)
    width = max(len(row) for row in grid)
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            if ch in color_map:
                arr[y, x] = color_map[ch]
    return Image.fromarray(arr, mode="RGBA")


def build_preset_animation(preset_id: str) -> SpriteAnimation:
    """Create crisp built-in hand-crafted multi-frame pixel-art mascots."""
    if preset_id == "pixel_fox":
        return _build_fox_preset()
    if preset_id == "cyber_owl":
        return _build_owl_preset()
    return _build_cat_wizard_preset()


def _build_cat_wizard_preset() -> SpriteAnimation:
    """Cozy 20x20 pixel-art midnight cat with golden eyes, star collar & tail animation."""
    cmap: dict[str, tuple[int, int, int, int]] = {
        ".": (0, 0, 0, 0),
        "O": (20, 22, 36, 255),      # dark outline
        "B": (46, 54, 86, 255),      # fur main
        "D": (32, 38, 64, 255),      # fur shadow
        "H": (76, 88, 132, 255),     # fur highlight
        "P": (244, 143, 177, 255),   # inner ear / blush
        "E": (255, 213, 79, 255),    # golden eyes
        "W": (255, 250, 235, 255),   # eye shine / paws
        "R": (239, 83, 80, 255),     # collar red
        "G": (255, 235, 110, 255),   # collar bell / star
        "C": (110, 225, 255, 255),   # subtle magic sparkle
    }
    frame1 = [
        "....................",
        "....OO........OO....",
        "...OBBO......OBBO...",
        "...OBPBOOOOOOBPBO...",
        "...OBBHHHHHHHHBBO...",
        "...OBBBBBBBBBBBBO...",
        "..OBBBHBBBBBBHBBBO..",
        "..OBBEWBBBBBBWEEBO..",
        "..OBBBEBBBBBBEEBBO..",
        "..OBBPPBBPPBBPPBBO..",
        "...OBBBBBBBBBBBBO...",
        "....OORRRGGRRROO....",
        "...OBBBBBBGBBBBBO...",
        "..OBDBBBBBBBBBBDBO..",
        "..OBDBBBBBBBBBBDDO..",
        "..OBDBBWWBBWWBBDDO..",
        "...ODDBWWBBWWBDDOO..",
        "....OODDDDDDDDO..OO.",
        ".....OOOOOOOOO..OBO.",
        ".................OO.",
    ]
    frame2 = [
        "....................",
        "....OO........OO....",
        "...OBBO......OBBO...",
        "...OBPBOOOOOOBPBO...",
        "...OBBHHHHHHHHBBO...",
        "...OBBBBBBBBBBBBO...",
        "..OBBBHBBBBBBHBBBO..",
        "..OBBEWBBBBBBWEEBO..",
        "..OBBBEBBBBBBEEBBO..",
        "..OBBPPBBPPBBPPBBO..",
        "...OBBBBBBBBBBBBO...",
        "....OORRRGGRRROO....",
        "...OBBBBBBGBBBBBO...",
        "..OBDBBBBBBBBBBDBO..",
        "..OBDBBBBBBBBBBDDO..",
        "..OBDBBWWBBWWBBDDO..",
        "...ODDBWWBBWWBDDO.O.",
        "....OODDDDDDDDO..OBO",
        ".....OOOOOOOOO...OO.",
        "....................",
    ]
    # Blink frame
    frame3 = [
        "....................",
        "....OO........OO....",
        "...OBBO......OBBO...",
        "...OBPBOOOOOOBPBO...",
        "...OBBHHHHHHHHBBO...",
        "...OBBBBBBBBBBBBO...",
        "..OBBBHBBBBBBHBBBO..",
        "..OBBBBBBBBBBBBBBO..",
        "..OBBOOOBBBBOOOBBO..",
        "..OBBPPBBPPBBPPBBO..",
        "...OBBBBBBBBBBBBO...",
        "....OORRRGGRRROO....",
        "...OBBBBBBGBBBBBO...",
        "..OBDBBBBBBBBBBDBO..",
        "..OBDBBBBBBBBBBDDO..",
        "..OBDBBWWBBWWBBDDO..",
        "...ODDBWWBBWWBDDOO..",
        "....OODDDDDDDDO..OO.",
        ".....OOOOOOOOO..OBO.",
        ".................OO.",
    ]
    # Sparkle curiosity frame
    frame4 = [
        "...............C....",
        "....OO........OO....",
        "...OBBO......OBBO...",
        "...OBPBOOOOOOBPBO...",
        "...OBBHHHHHHHHBBO...",
        "...OBBBBBBBBBBBBO...",
        "..OBBBHBBBBBBHBBBO..",
        "..OBBEWBBBBBBWEEBO..",
        "..OBBBEBBBBBBEEBBO..",
        "..OBBPPBBPPBBPPBBO..",
        "...OBBBBBBBBBBBBO...",
        "....OORRRGGRRROO....",
        "...OBBBBBBGBBBBBO...",
        "..OBDBBBBBBBBBBDBO..",
        "..OBDBBBBBBBBBBDDO..",
        "..OBDBBWWBBWWBBDDO..",
        "...ODDBWWBBWWBDDO.O.",
        "....OODDDDDDDDO..OBO",
        ".....OOOOOOOOO...OO.",
        "....................",
    ]
    frames = [_render_ascii_sprite(f, cmap) for f in (frame1, frame2, frame1, frame3, frame4)]
    return SpriteAnimation(
        frames=frames,
        durations_ms=[450, 450, 500, 150, 420],
        pixel_width=20,
        pixel_height=20,
        source_label="Preset: Midnight Cat",
    )


def _build_fox_preset() -> SpriteAnimation:
    """Warm 20x20 pixel-art fox companion."""
    cmap: dict[str, tuple[int, int, int, int]] = {
        ".": (0, 0, 0, 0),
        "O": (42, 24, 24, 255),
        "F": (239, 125, 58, 255),
        "D": (196, 84, 38, 255),
        "H": (255, 173, 96, 255),
        "W": (255, 244, 230, 255),
        "E": (28, 30, 44, 255),
        "S": (122, 224, 180, 255),
    }
    f1 = [
        "....................",
        "...OO..........OO...",
        "..OFOO........OOFO..",
        "..OFWFOOOOOOOOFWFO..",
        "..OFFHHHHHHHHHHFFO..",
        "..OFFFFFFFFFFFFFFO..",
        "..OFFHFFFFFFFFHFFO..",
        "..OFFEWFFFFFFWEFFO..",
        "..OFFEEFFFFFFEEFFO..",
        "..OWWWWFFOOFFWWWWO..",
        "...OWWWWWWWWWWWWO...",
        "....OSSSSSSSOOOO....",
        "...OFFFFWWWWFFFFO...",
        "..ODFFFFWWWWFFFFDO..",
        "..ODFFFFWWWWFFFFDO..",
        "..ODFFOOFFFFOOFFDO..",
        "...ODDOOFFFFOODDOOO.",
        "....OODDDDDDDDO.OWWO",
        ".....OOOOOOOOO..OFO.",
        ".................OO.",
    ]
    f2 = [
        "....................",
        "...OO..........OO...",
        "..OFOO........OOFO..",
        "..OFWFOOOOOOOOFWFO..",
        "..OFFHHHHHHHHHHFFO..",
        "..OFFFFFFFFFFFFFFO..",
        "..OFFHFFFFFFFFHFFO..",
        "..OFFEWFFFFFFWEFFO..",
        "..OFFEEFFFFFFEEFFO..",
        "..OWWWWFFOOFFWWWWO..",
        "...OWWWWWWWWWWWWO...",
        "....OSSSSSSSOOOO....",
        "...OFFFFWWWWFFFFO...",
        "..ODFFFFWWWWFFFFDO..",
        "..ODFFFFWWWWFFFFDO..",
        "..ODFFOOFFFFOOFFDO..",
        "...ODDOOFFFFOODDO.O.",
        "....OODDDDDDDDO..OWO",
        ".....OOOOOOOOO...OO.",
        "....................",
    ]
    f3 = [
        "....................",
        "...OO..........OO...",
        "..OFOO........OOFO..",
        "..OFWFOOOOOOOOFWFO..",
        "..OFFHHHHHHHHHHFFO..",
        "..OFFFFFFFFFFFFFFO..",
        "..OFFHFFFFFFFFHFFO..",
        "..OFFFFFFFFFFFFFFO..",
        "..OFFOOFFFFFFOOFFO..",
        "..OWWWWFFOOFFWWWWO..",
        "...OWWWWWWWWWWWWO...",
        "....OSSSSSSSOOOO....",
        "...OFFFFWWWWFFFFO...",
        "..ODFFFFWWWWFFFFDO..",
        "..ODFFFFWWWWFFFFDO..",
        "..ODFFOOFFFFOOFFDO..",
        "...ODDOOFFFFOODDOOO.",
        "....OODDDDDDDDO.OWWO",
        ".....OOOOOOOOO..OFO.",
        ".................OO.",
    ]
    frames = [_render_ascii_sprite(f, cmap) for f in (f1, f2, f1, f3)]
    return SpriteAnimation(
        frames=frames,
        durations_ms=[420, 420, 480, 150],
        pixel_width=20,
        pixel_height=20,
        source_label="Preset: Pixel Fox",
    )


def _build_owl_preset() -> SpriteAnimation:
    """Cozy 20x20 scholar pixel owl with glowing mint glasses."""
    cmap: dict[str, tuple[int, int, int, int]] = {
        ".": (0, 0, 0, 0),
        "O": (22, 26, 38, 255),
        "B": (92, 112, 146, 255),
        "D": (62, 76, 108, 255),
        "H": (140, 162, 198, 255),
        "C": (228, 236, 246, 255),
        "G": (94, 234, 212, 255),
        "Y": (251, 191, 36, 255),
        "E": (20, 24, 34, 255),
    }
    f1 = [
        "....................",
        "....OO........OO....",
        "...OHBOOOOOOOOBHO...",
        "...OBBHHHHHHHHBBO...",
        "..OBBBBBBBBBBBBBBO..",
        "..OBGGGGGGGGGGGGBO..",
        "..OBGCCEGBBGECCGBO..",
        "..OBGCCEGBBGECCGBO..",
        "..OBGGGGYGGYGGGGBO..",
        "..OBBBBBYYYYBBBBBO..",
        "..ODBBBBCCCCBBBBDO..",
        "..ODBBBCCCCCCBBBDO..",
        "..ODBBCCBCCBCCBBDO..",
        "..ODBBCCCCCCCCBBDO..",
        "..ODDBBCCCCCCBBDDO..",
        "...ODDBBCCCCBBDDO...",
        "....OODDDDDDDDOO....",
        ".....OOYYOOYYOO.....",
        "......OOOOOOOO......",
        "....................",
    ]
    f2 = [
        "....................",
        "....OO........OO....",
        "...OHBOOOOOOOOBHO...",
        "...OBBHHHHHHHHBBO...",
        "..OBBBBBBBBBBBBBBO..",
        "..OBGGGGGGGGGGGGBO..",
        "..OBGCCCGBBGCCCGBO..",
        "..OBGEEEGBBGEEEGBO..",
        "..OBGGGGYGGYGGGGBO..",
        "..OBBBBBYYYYBBBBBO..",
        "..ODBBBBCCCCBBBBDO..",
        "..ODBBBCCCCCCBBBDO..",
        "..ODBBCCBCCBCCBBDO..",
        "..ODBBCCCCCCCCBBDO..",
        "..ODDBBCCCCCCBBDDO..",
        "...ODDBBCCCCBBDDO...",
        "....OODDDDDDDDOO....",
        ".....OOYYOOYYOO.....",
        "......OOOOOOOO......",
        "....................",
    ]
    frames = [_render_ascii_sprite(f, cmap) for f in (f1, f1, f2)]
    return SpriteAnimation(
        frames=frames,
        durations_ms=[600, 600, 160],
        pixel_width=20,
        pixel_height=20,
        source_label="Preset: Scholar Owl",
    )


def list_presets() -> list[tuple[str, str]]:
    return [
        ("cat_wizard", "Midnight Cat (Default)"),
        ("pixel_fox", "Pixel Fox"),
        ("cyber_owl", "Scholar Owl"),
    ]


def load_raw_frames(
    source_path: str | Path, settings: PixelizerSettings
) -> tuple[list[Image.Image], list[int]]:
    """Load static image, animated GIF/WebP, or slice a sprite sheet into RGBA frames."""
    path = Path(source_path)
    if not path.exists():
        raise FileNotFoundError(f"Sprite source not found: {path}")

    img = Image.open(path)
    n_frames = getattr(img, "n_frames", 1)

    if n_frames > 1 and not settings.is_spritesheet:
        frames: list[Image.Image] = []
        durations: list[int] = []
        for frame in ImageSequence.Iterator(img):
            rgba = frame.convert("RGBA").copy()
            dur = int(frame.info.get("duration", int(1000 / max(1.0, settings.animation_fps))))
            frames.append(rgba)
            durations.append(max(40, min(2000, dur if dur > 0 else 150)))
        return frames, durations

    rgba = img.convert("RGBA")
    if settings.is_spritesheet:
        cols = max(1, int(settings.sheet_cols))
        rows = max(1, int(settings.sheet_rows))
        cell_w = max(1, rgba.width // cols)
        cell_h = max(1, rgba.height // rows)
        frames = []
        max_f = settings.sheet_max_frames if settings.sheet_max_frames > 0 else cols * rows
        for r in range(rows):
            for c in range(cols):
                if len(frames) >= max_f:
                    break
                box = (c * cell_w, r * cell_h, (c + 1) * cell_w, (r + 1) * cell_h)
                cell = rgba.crop(box)
                # Skip completely empty trailing sprite-sheet cells if others exist
                if np.array(cell)[:, :, 3].max() > 0 or not frames:
                    frames.append(cell)
        if not frames:
            frames = [rgba]
        dur = max(40, int(1000.0 / max(1.0, settings.animation_fps)))
        return frames, [dur] * len(frames)

    dur = max(40, int(1000.0 / max(1.0, settings.animation_fps)))
    return [rgba], [dur]


def remove_background_rgba(
    img: Image.Image,
    *,
    mode: str = "auto_corners",
    bg_color: tuple[int, int, int] = (255, 255, 255),
    tolerance: int = 38,
) -> Image.Image:
    """Remove solid/near-solid background via border flood-fill or chroma key."""
    arr = np.array(img.convert("RGBA"), dtype=np.uint8)
    h, w, _ = arr.shape
    if h == 0 or w == 0:
        return img.convert("RGBA")

    rgb = arr[:, :, :3].astype(np.int32)
    alpha = arr[:, :, 3]
    tol_sq = int(tolerance) ** 2

    if mode == "chroma_key":
        key = np.array(bg_color, dtype=np.int32)
        dist_sq = np.sum((rgb - key) ** 2, axis=2)
        mask = dist_sq <= tol_sq
        out = arr.copy()
        out[mask, 3] = 0
        return Image.fromarray(out, mode="RGBA")

    # Auto-corners flood fill: preserve images that already have strong transparency
    border_alpha = np.concatenate(
        [alpha[0, :], alpha[-1, :], alpha[:, 0], alpha[:, -1]]
    )
    if np.mean(border_alpha < 30) > 0.75:
        return Image.fromarray(arr, mode="RGBA")

    corners = [
        arr[0, 0],
        arr[0, w - 1],
        arr[h - 1, 0],
        arr[h - 1, w - 1],
    ]
    ref_colors = [c[:3].astype(np.int32) for c in corners if c[3] > 20]
    if not ref_colors:
        return Image.fromarray(arr, mode="RGBA")

    visited = np.zeros((h, w), dtype=bool)
    remove_mask = np.zeros((h, w), dtype=bool)
    queue: deque[tuple[int, int]] = deque()

    def matches_bg(y: int, x: int) -> bool:
        if alpha[y, x] < 20:
            return True
        px = rgb[y, x]
        for ref in ref_colors:
            diff = px - ref
            if int(diff[0] * diff[0] + diff[1] * diff[1] + diff[2] * diff[2]) <= tol_sq:
                return True
        return False

    # Seed from border pixels matching corner reference colors
    for x in range(w):
        for y in (0, h - 1):
            if not visited[y, x] and matches_bg(y, x):
                visited[y, x] = True
                queue.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if not visited[y, x] and matches_bg(y, x):
                visited[y, x] = True
                queue.append((y, x))

    while queue:
        cy, cx = queue.popleft()
        remove_mask[cy, cx] = True
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx]:
                if matches_bg(ny, nx):
                    visited[ny, nx] = True
                    queue.append((ny, nx))

    out = arr.copy()
    out[remove_mask, 3] = 0
    return Image.fromarray(out, mode="RGBA")


def compute_union_bbox(frames: Iterable[Image.Image]) -> tuple[int, int, int, int] | None:
    """Compute bounding box enclosing opaque pixels across all frames (prevents jitter)."""
    min_x, min_y = 10**9, 10**9
    max_x, max_y = -1, -1
    for frame in frames:
        bbox = frame.getbbox()
        if bbox:
            min_x = min(min_x, bbox[0])
            min_y = min(min_y, bbox[1])
            max_x = max(max_x, bbox[2])
            max_y = max(max_y, bbox[3])
    if max_x <= min_x or max_y <= min_y:
        return None
    return (min_x, min_y, max_x, max_y)


def _downscale_to_pixel_grid(img: Image.Image, target_resolution: int) -> Image.Image:
    """Downscale image to crisp pixel grid with sharp alpha silhouette."""
    rgba = img.convert("RGBA")
    w, h = rgba.size
    longest = max(w, h)
    if longest <= 0:
        return rgba
    scale = min(1.0, float(target_resolution) / float(longest))
    new_w = max(4, int(round(w * scale)))
    new_h = max(4, int(round(h * scale)))

    # Premultiply RGB by alpha before box downsampling so transparent pixels don't bleed black/white fringes
    arr = np.array(rgba, dtype=np.float32)
    alpha = arr[:, :, 3:4] / 255.0
    premult = np.concatenate([arr[:, :, :3] * alpha, arr[:, :, 3:4]], axis=2)

    rgb_pre_img = Image.fromarray(np.clip(premult[:, :, :3], 0, 255).astype(np.uint8), mode="RGB")
    alpha_img = Image.fromarray(arr[:, :, 3].astype(np.uint8), mode="L")

    rgb_small = np.array(
        rgb_pre_img.resize((new_w, new_h), Image.Resampling.BOX), dtype=np.float32
    )
    alpha_small = np.array(
        alpha_img.resize((new_w, new_h), Image.Resampling.BOX), dtype=np.float32
    )

    # Un-premultiply opaque pixels and snap alpha to clean pixel-art binary edge
    opaque = alpha_small >= 115.0
    out = np.zeros((new_h, new_w, 4), dtype=np.uint8)
    safe_a = np.where(opaque, np.maximum(alpha_small / 255.0, 1e-4), 1.0)
    rgb_unpre = rgb_small / safe_a[:, :, None]
    out[:, :, :3] = np.clip(np.round(rgb_unpre), 0, 255).astype(np.uint8)
    out[:, :, 3] = np.where(opaque, 255, 0).astype(np.uint8)
    return Image.fromarray(out, mode="RGBA")


def _build_adaptive_palette(frames: list[Image.Image], num_colors: int) -> np.ndarray:
    """Extract a shared adaptive palette across all animation frames so colors stay consistent."""
    pixels: list[np.ndarray] = []
    for f in frames:
        arr = np.array(f.convert("RGBA"))
        opaque = arr[arr[:, :, 3] >= 128][:, :3]
        if len(opaque) > 0:
            pixels.append(opaque)
    if not pixels:
        return np.array([[255, 255, 255]], dtype=np.uint8)

    all_px = np.concatenate(pixels, axis=0)
    unique_colors = np.unique(all_px, axis=0)
    if len(unique_colors) <= num_colors:
        return unique_colors.astype(np.uint8)

    # Pack opaque pixels into a 2D image and run Pillow Median Cut quantization
    side = int(np.ceil(np.sqrt(len(all_px))))
    padded = np.zeros((side * side, 3), dtype=np.uint8)
    padded[: len(all_px)] = all_px
    padded[len(all_px) :] = all_px[0]
    strip = Image.fromarray(padded.reshape((side, side, 3)), mode="RGB")
    quantized = strip.quantize(colors=max(2, int(num_colors)), method=Image.Quantize.MEDIANCUT)
    raw_pal = quantized.getpalette() or []
    pal = np.array(raw_pal[: num_colors * 3], dtype=np.uint8).reshape((-1, 3))
    return pal


def _quantize_frame(
    img: Image.Image, palette: np.ndarray, dithering: str = "none"
) -> Image.Image:
    """Map opaque pixels onto palette with optional ordered Bayer or Floyd-Steinberg dithering."""
    arr = np.array(img.convert("RGBA"), dtype=np.uint8)
    h, w, _ = arr.shape
    alpha = arr[:, :, 3]
    opaque = alpha >= 128
    if not np.any(opaque):
        return img.convert("RGBA")

    pal_f = palette.astype(np.float32)

    if dithering == "floyd":
        work = arr[:, :, :3].astype(np.float32)
        out_rgb = np.zeros((h, w, 3), dtype=np.uint8)
        for y in range(h):
            for x in range(w):
                if not opaque[y, x]:
                    continue
                old = np.clip(work[y, x], 0.0, 255.0)
                dists = np.sum((pal_f - old) ** 2, axis=1)
                idx = int(np.argmin(dists))
                new = pal_f[idx]
                out_rgb[y, x] = palette[idx]
                err = old - new
                if x + 1 < w and opaque[y, x + 1]:
                    work[y, x + 1] += err * (7.0 / 16.0)
                if y + 1 < h:
                    if x > 0 and opaque[y + 1, x - 1]:
                        work[y + 1, x - 1] += err * (3.0 / 16.0)
                    if opaque[y + 1, x]:
                        work[y + 1, x] += err * (5.0 / 16.0)
                    if x + 1 < w and opaque[y + 1, x + 1]:
                        work[y + 1, x + 1] += err * (1.0 / 16.0)
        out = arr.copy()
        out[:, :, :3] = out_rgb
        out[~opaque, 3] = 0
        out[opaque, 3] = 255
        return Image.fromarray(out, mode="RGBA")

    rgb_f = arr[:, :, :3].astype(np.float32)
    if dithering == "bayer":
        bayer_tiled = np.tile(BAYER_4X4, (h // 4 + 1, w // 4 + 1))[:h, :w]
        rgb_f = np.clip(rgb_f + bayer_tiled[:, :, None] * 28.0, 0.0, 255.0)

    flat = rgb_f.reshape((-1, 3))
    # Broadcast squared distance to palette colors
    dists = np.sum((flat[:, None, :] - pal_f[None, :, :]) ** 2, axis=2)
    nearest_idx = np.argmin(dists, axis=1)
    mapped = palette[nearest_idx].reshape((h, w, 3))

    out = arr.copy()
    out[:, :, :3] = mapped
    out[~opaque, 3] = 0
    out[opaque, 3] = 255
    return Image.fromarray(out, mode="RGBA")


def add_pixel_outline(img: Image.Image, outline_mode: str = "dark") -> Image.Image:
    """Add a crisp 1px pixel-art silhouette outline around opaque regions."""
    if outline_mode == "none":
        return img.convert("RGBA")

    rgba = img.convert("RGBA")
    arr = np.array(rgba, dtype=np.uint8)
    h, w, _ = arr.shape
    padded = np.zeros((h + 2, w + 2, 4), dtype=np.uint8)
    padded[1 : h + 1, 1 : w + 1] = arr

    opaque = padded[:, :, 3] >= 128
    dilated = opaque.copy()
    dilated[1:, :] |= opaque[:-1, :]
    dilated[:-1, :] |= opaque[1:, :]
    dilated[:, 1:] |= opaque[:, :-1]
    dilated[:, :-1] |= opaque[:, 1:]

    outline_mask = dilated & (~opaque)
    color = (22, 24, 36, 255) if outline_mode == "dark" else (248, 250, 252, 255)
    padded[outline_mask] = color
    return Image.fromarray(padded, mode="RGBA")


def process_character_sprite(settings: PixelizerSettings) -> SpriteAnimation:
    """Process either a user-uploaded image/GIF/sprite-sheet or a built-in preset."""
    if not settings.source_path or not Path(settings.source_path).exists():
        return build_preset_animation(settings.preset_id)

    raw_frames, durations = load_raw_frames(settings.source_path, settings)

    # Step 1: Optional background removal
    if settings.remove_bg:
        bg_rgb = (
            int(settings.bg_color[0]) if len(settings.bg_color) >= 3 else 255,
            int(settings.bg_color[1]) if len(settings.bg_color) >= 3 else 255,
            int(settings.bg_color[2]) if len(settings.bg_color) >= 3 else 255,
        )
        frames = [
            remove_background_rgba(
                f,
                mode=settings.bg_mode,
                bg_color=bg_rgb,
                tolerance=settings.bg_tolerance,
            )
            for f in raw_frames
        ]
    else:
        frames = [f.convert("RGBA") for f in raw_frames]

    # Step 2: Optional union auto-crop across all frames
    if settings.auto_crop:
        bbox = compute_union_bbox(frames)
        if bbox is not None:
            frames = [f.crop(bbox) for f in frames]

    # Step 3: Raw pixel art mode skips pixelization & quantization
    if not settings.raw_pixel_art:
        frames = [
            _downscale_to_pixel_grid(f, settings.target_resolution) for f in frames
        ]

        if settings.quantize_enabled:
            if settings.palette_preset in PALETTES:
                palette = np.array(PALETTES[settings.palette_preset], dtype=np.uint8)
            else:
                palette = _build_adaptive_palette(frames, settings.palette_colors)
            frames = [
                _quantize_frame(f, palette, dithering=settings.dithering)
                for f in frames
            ]

    # Step 4: Optional 1px silhouette outline
    if settings.outline_mode != "none":
        frames = [add_pixel_outline(f, settings.outline_mode) for f in frames]

    pw, ph = frames[0].size
    return SpriteAnimation(
        frames=frames,
        durations_ms=durations,
        pixel_width=pw,
        pixel_height=ph,
        source_label=Path(settings.source_path).name,
    )
