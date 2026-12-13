"""Zero-numpy / zero-PIL disk cache for processed pixel-art sprite frames.

Allows PeekPixel to start up and animate in the background by loading tiny cached PNGs
directly into Qt QPixmap without importing numpy or Pillow into RAM.
"""

from __future__ import annotations

import gc
import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from peekpixel.config import PixelizerSettings


@dataclass
class CachedSprite:
    """Lightweight disk-backed sprite reference (no PIL/numpy objects kept in RAM)."""

    frame_paths: list[Path]
    durations_ms: list[int]
    pixel_width: int
    pixel_height: int
    source_label: str = "Preset"


def compute_sprite_cache_key(settings: PixelizerSettings) -> str:
    """Hash settings + source file metadata to uniquely identify rendered frames."""
    payload = settings.model_dump()
    if settings.source_path:
        p = Path(settings.source_path)
        if p.exists():
            st = p.stat()
            payload["_src_size"] = st.st_size
            payload["_src_mtime"] = st.st_mtime_ns
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


def save_animation_to_cache(
    settings: PixelizerSettings, anim, cache_root: Path
) -> CachedSprite:
    """Persist processed SpriteAnimation frames as tiny lossless PNGs and prune stale caches."""
    key = compute_sprite_cache_key(settings)
    cache_root.mkdir(parents=True, exist_ok=True)
    target_dir = cache_root / key
    target_dir.mkdir(parents=True, exist_ok=True)

    frame_paths: list[Path] = []
    for idx, frame in enumerate(anim.frames):
        fp = target_dir / f"frame_{idx:03d}.png"
        frame.save(fp, format="PNG", optimize=True)
        frame_paths.append(fp)

    meta = {
        "frame_count": len(frame_paths),
        "durations_ms": list(anim.durations_ms),
        "pixel_width": int(anim.pixel_width),
        "pixel_height": int(anim.pixel_height),
        "source_label": str(anim.source_label),
    }
    (target_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8"
    )

    # Prune old cache directories to keep disk footprint minimal
    for child in cache_root.iterdir():
        if child.is_dir() and child.name != key:
            shutil.rmtree(child, ignore_errors=True)

    return CachedSprite(
        frame_paths=frame_paths,
        durations_ms=meta["durations_ms"],
        pixel_width=meta["pixel_width"],
        pixel_height=meta["pixel_height"],
        source_label=meta["source_label"],
    )


def load_or_build_sprite_cache(
    settings: PixelizerSettings, cache_root: Path
) -> CachedSprite:
    """Load cached sprite PNG paths with zero numpy/PIL imports, or build lazily once."""
    key = compute_sprite_cache_key(settings)
    target_dir = cache_root / key
    meta_file = target_dir / "meta.json"

    if meta_file.is_file():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            count = int(meta["frame_count"])
            paths = [target_dir / f"frame_{i:03d}.png" for i in range(count)]
            if count > 0 and all(p.is_file() for p in paths):
                return CachedSprite(
                    frame_paths=paths,
                    durations_ms=list(meta.get("durations_ms") or [300]),
                    pixel_width=int(meta["pixel_width"]),
                    pixel_height=int(meta["pixel_height"]),
                    source_label=str(meta.get("source_label") or "Preset"),
                )
        except Exception:
            pass

    # Cache miss -> lazily import pixelizer (numpy + Pillow) only for this build
    from peekpixel.pixelizer import process_character_sprite

    anim = process_character_sprite(settings)
    cached = save_animation_to_cache(settings, anim, cache_root)
    del anim
    gc.collect()
    return cached
