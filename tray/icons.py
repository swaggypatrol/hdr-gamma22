"""Native-style tray icons built around a gamma sign (Cambria Bold γ: hooked top and looped tail stay readable at 16 px).

on     γ alone on a transparent background, in the taskbar's glyph colour
pending γ inside a broken ring (static even during a long wait)
off    γ knocked out of a grey disc     (the washed-out look of uncorrected Edge)
error  γ knocked out of a grey triangle (warning shape)

White glyph on a dark taskbar, black on a light one; every size is rendered
natively from a 4x supersample.
"""
import winreg
from pathlib import Path

FONT = r"C:\Windows\Fonts\cambriab.ttf"
GAMMA = "γ"
SIZES = (16, 20, 24, 32, 40, 48, 64)
SS = 4  # supersampling factor
STATES = ("on", "pending", "off", "error")


def taskbar_is_light() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "SystemUsesLightTheme")[0] == 1
    except OSError:
        return False


def asset_paths(assets_dir: Path, light: bool | None = None) -> dict[str, Path]:
    """Return the pre-generated .ico files for the current taskbar theme (no Pillow needed)."""
    light = taskbar_is_light() if light is None else light
    theme = "light" if light else "dark"
    paths = {}
    for state in STATES:
        path = assets_dir / f"gamma-{state}-{theme}.ico"
        if not path.is_file():
            raise FileNotFoundError(f"missing tray icon asset: {path}")
        paths[state] = path
    return paths


def gamma_mask(box: int, height: float, cx: float, cy: float):
    """γ whose ink is `height` px tall, ink centre at (cx, cy)."""
    from PIL import Image, ImageDraw, ImageFont

    mask = Image.new("L", (box, box), 0)
    d = ImageDraw.Draw(mask)
    probe = ImageFont.truetype(FONT, 100)
    l, t, r, b = d.textbbox((0, 0), GAMMA, font=probe)
    font = ImageFont.truetype(FONT, max(1, round(100 * height / (b - t))))
    l, t, r, b = d.textbbox((0, 0), GAMMA, font=font)
    d.text((cx - (r - l) / 2 - l, cy - (b - t) / 2 - t), GAMMA, font=font, fill=255)
    return mask


def draw(state: str, size: int, light: bool):
    from PIL import Image, ImageChops, ImageDraw

    n = size * SS
    glyph_rgb = (0, 0, 0) if light else (255, 255, 255)
    grey = (112, 112, 112) if light else (158, 158, 158)
    if state == "on":
        # Same size and position as the γ inside the disc, so only the background changes.
        mask, rgb = gamma_mask(n, n * 0.62, n / 2, n / 2), glyph_rgb
    elif state == "pending":
        mask, rgb = gamma_mask(n, n * 0.49, n / 2, n / 2), glyph_rgb
        pad = n / 20
        ImageDraw.Draw(mask).arc((pad, pad, n - pad, n - pad), -58, 232, fill=255, width=round(n * 0.09))
    else:
        shape = Image.new("L", (n, n), 0)
        d = ImageDraw.Draw(shape)
        pad = n / 16
        if state == "off":
            d.ellipse((pad, pad, n - pad, n - pad), fill=255)
            hole = gamma_mask(n, n * 0.62, n / 2, n / 2)
        else:
            # Rounded triangle: shrink about the incentre by r, then grow back by r.
            pts = [(n / 2, pad), (pad, n - pad), (n - pad, n - pad)]
            a = ((pts[1][0] - pts[2][0]) ** 2 + (pts[1][1] - pts[2][1]) ** 2) ** 0.5
            b = ((pts[0][0] - pts[2][0]) ** 2 + (pts[0][1] - pts[2][1]) ** 2) ** 0.5
            c = ((pts[0][0] - pts[1][0]) ** 2 + (pts[0][1] - pts[1][1]) ** 2) ** 0.5
            ix = (a * pts[0][0] + b * pts[1][0] + c * pts[2][0]) / (a + b + c)
            iy = (a * pts[0][1] + b * pts[1][1] + c * pts[2][1]) / (a + b + c)
            area = abs((pts[1][0] - pts[0][0]) * (pts[2][1] - pts[0][1]) - (pts[2][0] - pts[0][0]) * (pts[1][1] - pts[0][1])) / 2
            inradius = 2 * area / (a + b + c)
            r = n / 9
            k = (inradius - r) / inradius
            inner = [(ix + (x - ix) * k, iy + (y - iy) * k) for x, y in pts]
            d.polygon(inner, fill=255)
            for p, q in zip(inner, inner[1:] + inner[:1]):
                d.line((p, q), fill=255, width=round(2 * r))
            for x, y in inner:
                d.ellipse((x - r, y - r, x + r, y + r), fill=255)
            hole = gamma_mask(n, n * 0.42, n / 2, n * 0.67)
        mask, rgb = ImageChops.subtract(shape, hole), grey
    img = Image.new("RGBA", (n, n), rgb + (255,))
    img.putalpha(mask)
    return img.resize((size, size), Image.LANCZOS)


def build(out_dir: Path, light: bool | None = None) -> dict[str, Path]:
    light = taskbar_is_light() if light is None else light
    theme = "light" if light else "dark"
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for state in STATES:
        frames = [draw(state, s, light) for s in SIZES]
        path = out_dir / f"gamma-{state}-{theme}.ico"
        frames[-1].save(path, format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[:-1])
        paths[state] = path
    return paths


if __name__ == "__main__":
    from PIL import Image

    here = Path(__file__).resolve().parent
    build(here / "assets", False)
    build(here / "assets", True)
    sheet = Image.new("RGBA", (len(STATES) * 110, 90), (32, 32, 32, 255))
    sheet.paste((243, 243, 243, 255), (0, 45, sheet.width, 90))
    for i, state in enumerate(STATES):
        for row, light in ((0, False), (45, True)):
            x = i * 110 + 6
            for s in (16, 24, 32):
                sheet.alpha_composite(draw(state, s, light), (x, row + (45 - s) // 2))
                x += s + 8
    sheet.resize((sheet.width * 3, sheet.height * 3), Image.NEAREST).save(here / "assets" / "preview.png")
