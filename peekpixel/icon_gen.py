"""Generate crisp multi-size Windows .ico with rounded badge + nearest-neighbor pixel cat."""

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

    # Subtle radial-like vertical gradient squircle mask
    grad = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    g_px = grad.load()
    for y in range(size):
        t = y / max(1, size - 1)
        # Indigo -> deep violet-slate gradient that pops on both dark & light Windows themes
        r = int(round(108 * (1 - t) + 56 * t))
        g = int(round(118 * (1 - t) + 64 * t))
        b = int(round(245 * (1 - t) + 178 * t))
        for x in range(size):
            g_px[x, y] = (r, g, b, 255)

    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle(box, radius=radius, fill=255)
    canvas.paste(grad, (0, 0), mask)

    # Crisp subtle border highlight so icon stays sharp on dark desktop/taskbar
    border_w = max(1, int(round(size * 0.03)))
    draw.rounded_rectangle(
        box, radius=radius, outline=(199, 210, 254, 210), width=border_w
    )

    # Place crisp nearest-neighbor Midnight Cat centered inside the badge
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


def generate_ico_file(output_path: Path) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    rendered = [render_badge_icon(s) for s in sizes]
    # Save largest first and embed every explicit nearest-neighbor size cleanly
    rendered[-1].save(
        output_path,
        format="ICO",
        append_images=rendered[:-1],
    )


if __name__ == "__main__":
    generate_ico_file(Path("assets/peekpixel.ico"))
    print("Generated assets/peekpixel.ico")
