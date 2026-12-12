"""Tests for the pixelizer, animated GIF/sprite-sheet loader, and built-in presets."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from peekpixel.config import PixelizerSettings
from peekpixel.pixelizer import (
    PALETTES,
    build_preset_animation,
    list_presets,
    process_character_sprite,
)


def _make_sample_character_png(path: Path) -> None:
    """Create a 200x200 RGB image with solid light-blue background and colorful circle character."""
    img = Image.new("RGB", (200, 200), (220, 235, 250))
    draw = ImageDraw.Draw(img)
    draw.ellipse((45, 45, 155, 155), fill=(240, 110, 60), outline=(30, 30, 45), width=6)
    draw.ellipse((72, 80, 90, 98), fill=(255, 255, 255))
    draw.ellipse((110, 80, 128, 98), fill=(255, 255, 255))
    draw.arc((75, 105, 125, 138), start=10, end=170, fill=(30, 30, 45), width=5)
    img.save(path, format="PNG")


def test_builtin_presets_render_multi_frame_rgba() -> None:
    for preset_id, _label in list_presets():
        anim = build_preset_animation(preset_id)
        assert len(anim.frames) >= 3
        assert anim.pixel_width == 20
        assert anim.pixel_height == 20
        for frame in anim.frames:
            assert frame.mode == "RGBA"
            arr = np.array(frame)
            assert arr[:, :, 3].max() == 255
            assert arr[:, :, 3].min() == 0  # transparent background


def test_pixelizer_downscale_bg_removal_quantization_and_outline(tmp_path: Path) -> None:
    src = tmp_path / "hero.png"
    _make_sample_character_png(src)

    settings = PixelizerSettings(
        source_path=str(src),
        raw_pixel_art=False,
        target_resolution=32,
        quantize_enabled=True,
        palette_preset="adaptive",
        palette_colors=8,
        dithering="bayer",
        remove_bg=True,
        bg_mode="auto_corners",
        bg_tolerance=40,
        outline_mode="dark",
        auto_crop=True,
    )
    anim = process_character_sprite(settings)
    assert len(anim.frames) == 1
    frame = anim.frames[0]
    # 32px + 2px for 1px outline on each side
    assert max(anim.pixel_width, anim.pixel_height) == 34
    arr = np.array(frame)
    # Corner must be transparent after background removal
    assert arr[0, 0, 3] == 0
    # Center must be opaque
    assert arr[anim.pixel_height // 2, anim.pixel_width // 2, 3] == 255
    # Unique opaque colors bounded (8 adaptive + 1 outline color max)
    opaque_rgb = arr[arr[:, :, 3] == 255][:, :3]
    unique_cols = np.unique(opaque_rgb, axis=0)
    assert len(unique_cols) <= 9


def test_pixelizer_fixed_palette_floyd_dither(tmp_path: Path) -> None:
    src = tmp_path / "hero.png"
    _make_sample_character_png(src)

    settings = PixelizerSettings(
        source_path=str(src),
        target_resolution=28,
        quantize_enabled=True,
        palette_preset="gameboy",
        dithering="floyd",
        remove_bg=True,
        outline_mode="none",
    )
    anim = process_character_sprite(settings)
    arr = np.array(anim.frames[0])
    opaque = arr[arr[:, :, 3] == 255][:, :3]
    allowed = {tuple(c) for c in PALETTES["gameboy"]}
    for px in np.unique(opaque, axis=0):
        assert tuple(int(v) for v in px) in allowed


def test_raw_pixel_art_mode_preserves_exact_pixels(tmp_path: Path) -> None:
    # Build a crisp 16x16 pixel-art sprite
    img = Image.new("RGBA", (16, 16), (0, 0, 0, 0))
    for y in range(4, 12):
        for x in range(4, 12):
            img.putpixel((x, y), (123, 45, 200, 255))
    src = tmp_path / "raw_sprite.png"
    img.save(src)

    settings = PixelizerSettings(
        source_path=str(src),
        raw_pixel_art=True,
        remove_bg=False,
        auto_crop=False,
        outline_mode="none",
    )
    anim = process_character_sprite(settings)
    assert (anim.pixel_width, anim.pixel_height) == (16, 16)
    assert anim.frames[0].getpixel((8, 8)) == (123, 45, 200, 255)
    assert anim.frames[0].getpixel((0, 0))[3] == 0


def test_animated_gif_and_spritesheet_slicing(tmp_path: Path) -> None:
    # 1. Animated GIF (3 frames)
    gif_frames = []
    for i, col in enumerate([(220, 60, 60), (60, 200, 90), (60, 120, 230)]):
        f = Image.new("RGBA", (64, 64), (255, 255, 255, 255))
        draw = ImageDraw.Draw(f)
        draw.rectangle((14 + i * 2, 14, 50 + i * 2, 50), fill=col)
        gif_frames.append(f)
    gif_path = tmp_path / "anim.gif"
    gif_frames[0].save(
        gif_path, save_all=True, append_images=gif_frames[1:], duration=120, loop=0
    )

    anim = process_character_sprite(
        PixelizerSettings(source_path=str(gif_path), target_resolution=24, remove_bg=True)
    )
    assert len(anim.frames) == 3
    assert all(f.size == anim.frames[0].size for f in anim.frames)

    # 2. Sprite sheet (4x1 horizontal strip)
    sheet = Image.new("RGBA", (128, 32), (0, 0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    for idx in range(4):
        x0 = idx * 32 + 6
        draw.ellipse((x0, 6, x0 + 20, 26), fill=(250, 180, 40, 255))
    sheet_path = tmp_path / "sheet.png"
    sheet.save(sheet_path)

    sheet_anim = process_character_sprite(
        PixelizerSettings(
            source_path=str(sheet_path),
            raw_pixel_art=True,
            is_spritesheet=True,
            sheet_cols=4,
            sheet_rows=1,
            remove_bg=False,
            outline_mode="none",
        )
    )
    assert len(sheet_anim.frames) == 4
