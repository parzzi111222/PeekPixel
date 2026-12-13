"""Generate crisp multi-size Windows .ico, macOS .icns, and PNG app icons."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from peekpixel.pixelizer import build_preset_animation


def render_badge_icon(size: int = 256) -> Image.Image:
    """Render a high-contrast squircle app icon containing the pixel cat mascot."""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    margin = max(1, int(round(size * 0.04)))
    radius = max(4, int(round(size * 0.24)))
    box = [margin, margin, size - margin - 1, size - margin - 1]

    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    g_px = grad.load()
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(round(108 * (1 - t) + 56 * t))
        g = int(round(118 * (1 - t) + 64 * t))
        b = int(round(245 * (1 - t) + 178 * t))
        for x in range(size):
            g_px[x, y] = (r, g, b, 255)

    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle(box, radius=radius, fill=255)
    canvas.paste(grad, (0, 0), mask)

    border_w = max(1, int(round(size * 0.03)))
    draw.rounded_rectangle(
        box, radius=radius, outline=(199, 210, 254, 210), width=border_w
    )

    anim = build_preset_animation("cat_wizard")
    sprite = anim.frames[0]
    bbox = sprite.getbbox()
    if bbox:
        sprite = sprite.crop(bbox)

    inner_max = int(round(size * 0.72))
    scale = min(inner_max / max(1, sprite.width), inner_max / max(1, sprite.height))
    if scale >= 2.0:
        scale = float(int(scale))
    sw = max(8, int(round(sprite.width * scale)))
    sh = max(8, int(round(sprite.height * scale)))
    sprite_resized = sprite.resize((sw, sh), Image.Resampling.NEAREST)

    sx = (size - sw) // 2
    sy = (size - sh) // 2 + max(0, int(round(size * 0.02)))
    canvas.alpha_composite(sprite_resized, (sx, sy))
    return canvas


def generate_all_icons(assets_dir: Path) -> None:
    assets_dir.mkdir(parents=True, exist_ok=True)
    ico_sizes = [16, 24, 32, 48, 64, 128, 256]
    rendered_ico = [render_badge_icon(s) for s in ico_sizes]
    rendered_ico[-1].save(
        assets_dir / "peekpixel.ico",
        format="ICO",
        append_images=rendered_ico[:-1],
    )

    # 256px crisp PNG for tray/fallback
    rendered_ico[-1].save(assets_dir / "peekpixel.png", format="PNG", optimize=True)

    # macOS .icns (supports 16..512px)
    icns_sizes = [16, 32, 64, 128, 256, 512]
    rendered_icns = [render_badge_icon(s) for s in icns_sizes]
    rendered_icns[-1].save(
        assets_dir / "peekpixel.icns",
        format="ICNS",
        append_images=rendered_icns[:-1],
    )


if __name__ == "__main__":
    generate_all_icons(Path("assets"))
    print("Generated assets/peekpixel.ico, peekpixel.icns, peekpixel.png")
