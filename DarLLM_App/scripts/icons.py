"""Draws the icons of Windows, Android and the setup from src/logo.json, which the page draws too.

    pip install resvg-py pillow
    python scripts/icons.py
"""

import io
import json
from pathlib import Path

import resvg_py
from PIL import Image, ImageDraw

APP = Path(__file__).resolve().parent.parent
ICONS = APP / "src-tauri" / "icons"
RES = APP / "src-tauri" / "gen" / "android" / "app" / "src" / "main" / "res"
INSTALLER = APP.parent / "installer"
LOGO = json.loads((APP / "src" / "logo.json").read_text(encoding="utf-8"))
FIRST = "night"  # The icon of a new copy. The same name is in theme.ts, app_icon.rs and AppIcon.kt.
SIZES = [16, 24, 32, 48, 64, 256]


def strokes(colour: dict) -> list[tuple[str, str]]:
    return [(path, colour["alef" if name == "alef" else "letters"]) for name, path in LOGO["strokes"].items()]


def svg(colour: dict, scale: float, *, bold: int = 0, tile: float | None = None, inset: float = 0) -> str:
    """The logo at `scale` of a square of 256. `tile` is the corner radius of the tile behind it, none for no tile."""
    at, size = 128 * (1 - scale), 256 - 2 * inset
    back = ""
    if tile is not None:
        # Without an edge a light tile is lost on a light screen.
        edge = "" if int(colour["tile"][1:3], 16) < 0xC0 else ' stroke="#c3cdd8" stroke-width="4"'
        back = f'<rect x="{inset + 2}" y="{inset + 2}" width="{size - 4}" height="{size - 4}" rx="{tile}" fill="{colour["tile"]}"{edge}/>'
    marks = "".join(f'<path d="{path}" fill="{fill}" stroke="{fill}"/>' for path, fill in strokes(colour))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">{back}'
        f'<g transform="translate({at} {at}) scale({scale})" stroke-width="{bold}" stroke-linejoin="round">{marks}</g></svg>'
    )


def draw(text: str, size: int) -> Image.Image:
    png = bytes(resvg_py.svg_to_bytes(svg_string=text, width=size, height=size))
    return Image.open(io.BytesIO(png)).convert("RGBA")


def windows(colour: dict, size: int) -> Image.Image:
    if size <= 32:  # The taskbar and the title bar: bigger and bolder, and the tile reaches the edge.
        return draw(svg(colour, 0.84, bold=7, tile=52), size)
    return draw(svg(colour, 0.7, tile=57, inset=7), size)


def ico(colour: dict, path: Path) -> None:
    pictures = [windows(colour, size) for size in SIZES]
    pictures[-1].save(path, sizes=[(s, s) for s in SIZES], append_images=pictures[:-1])


def android(name: str, colour: dict) -> None:
    """The launcher cuts its own shape out of 108 units and always shows the middle circle of 66."""
    scale = 0.52
    end = "" if name == FIRST else f"_{name}"
    space = 'xmlns:android="http://schemas.android.com/apk/res/android"'
    marks = "".join(f'\n        <path android:fillColor="{fill}"\n            android:pathData="{path}" />' for path, fill in strokes(colour))
    at = 128 * (1 - scale)
    (RES / "drawable" / f"ic_logo_{name}.xml").write_text(
        f'<!-- Made by scripts/icons.py. -->\n<vector {space}\n    android:width="108dp" android:height="108dp" android:viewportWidth="256" android:viewportHeight="256">\n'
        f'    <group android:scaleX="{scale}" android:scaleY="{scale}" android:translateX="{at:.2f}" android:translateY="{at:.2f}">{marks}\n    </group>\n</vector>\n',
        encoding="utf-8", newline="\n")
    (RES / "mipmap-anydpi-v26" / f"ic_launcher{end}.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?>\n<!-- Made by scripts/icons.py. -->\n<adaptive-icon {space}>\n'
        f'  <background android:drawable="@color/ic_logo_{name}"/>\n  <foreground android:drawable="@drawable/ic_logo_{name}"/>\n'
        f'  <monochrome android:drawable="@drawable/ic_logo_{name}"/>\n</adaptive-icon>\n',
        encoding="utf-8", newline="\n")


def notification() -> None:
    """The small picture of a notification. Android takes only its shape, and shows it tiny: so it is big and bold."""
    scale, bold = 0.92, 7
    at = 128 * (1 - scale)
    marks = "".join(
        f'\n        <path android:fillColor="#ffffff" android:strokeColor="#ffffff" android:strokeWidth="{bold}" android:strokeLineJoin="round"'
        f'\n            android:pathData="{path}" />' for path in LOGO["strokes"].values())
    (RES / "drawable" / "ic_work.xml").write_text(
        '<!-- Made by scripts/icons.py. -->\n<vector xmlns:android="http://schemas.android.com/apk/res/android"\n'
        '    android:width="24dp" android:height="24dp" android:viewportWidth="256" android:viewportHeight="256">\n'
        f'    <group android:scaleX="{scale}" android:scaleY="{scale}" android:translateX="{at:.2f}" android:translateY="{at:.2f}">{marks}\n    </group>\n</vector>\n',
        encoding="utf-8", newline="\n")


def behind(colour: dict) -> str:
    """The colour behind that white shape: the tile, or the alef where the tile is light."""
    return colour["alef" if int(colour["tile"][1:3], 16) >= 0xC0 else "tile"]


def main() -> None:
    first = LOGO["colours"][FIRST]
    for path in sorted(ICONS.glob("*.png")):
        with Image.open(path) as old:
            size = old.width
        windows(first, size).save(path)
    windows(first, 1024).save(ICONS / "icon.icns")
    ico(first, ICONS / "icon.ico")
    (ICONS / "colours").mkdir(exist_ok=True)
    for name, colour in LOGO["colours"].items():
        ico(colour, ICONS / "colours" / f"{name}.ico")
        android(name, colour)
    notification()
    tiles = "".join(f'  <color name="ic_logo_{name}">{colour["tile"]}</color>\n' for name, colour in LOGO["colours"].items())
    tiles += "".join(f'  <color name="ic_work_{name}">{behind(colour)}</color>\n' for name, colour in LOGO["colours"].items())
    (RES / "values" / "ic_logo.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?>\n<!-- Made by scripts/icons.py. -->\n<resources>\n{tiles}</resources>\n', encoding="utf-8", newline="\n")

    side = Image.new("RGB", (328, 628))
    pen = ImageDraw.Draw(side)
    top, bottom = (0x46, 0x37, 0x55), (0x1E, 0x15, 0x28)
    for y in range(628):
        pen.line([(0, y), (328, y)], fill=tuple(round(a + (b - a) * y / 627) for a, b in zip(top, bottom)))
    mark = draw(svg(first, 1), 240)
    side.paste(mark, (44, 150), mark)
    side.save(INSTALLER / "side.bmp")


if __name__ == "__main__":
    main()
