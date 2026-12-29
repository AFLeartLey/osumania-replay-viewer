"""Draw the four-lane app icon, favicon and a native-size proof sheet with Pillow."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def icon(size):
    # Draw in a 256-unit square, then antialias each size independently.
    scale = 8 * size / 256
    image = Image.new("RGBA", (size * 8, size * 8))
    draw = ImageDraw.Draw(image)

    def box(x, y, w, h):
        return (round(x * scale), round(y * scale),
                round((x + w) * scale) - 1, round((y + h) * scale) - 1)

    def bar(x, y, w, h, radius, color):
        draw.rounded_rectangle(box(x, y, w, h), round(radius * scale), color)

    if size <= 24:
        # Too small for the ring: keep the lanes and snap everything to whole pixels.
        draw.ellipse(box(0, 0, 256, 256), "#fa478e")
        image = image.resize((size, size), Image.Resampling.LANCZOS)
        draw = ImageDraw.Draw(image)
        width, gap, top, bottom, note = {
            16: (2, 1, 3, 11, 2), 20: (3, 1, 4, 14, 2), 24: (3, 2, 5, 17, 3)}[size]
        left = (size - 4 * width - 3 * gap) // 2
        for i, at in enumerate((0.55, 0.1, 0.9, 0.35)):
            x = left + i * (width + gap)
            y = top + round(at * (bottom - top + 1 - note))
            draw.rectangle((x, top, x + width - 1, bottom), "#8f0f45")
            draw.rectangle((x, y, x + width - 1, y + note - 1), "white")
        draw.rectangle((left, bottom + 1, size - left - 1, bottom + (2 if size == 24 else 1)), "white")
        return image

    for inset, color in [(0, "#e72e79"), (6, "white"), (20, "#fa478e")]:
        draw.ellipse(box(inset, inset, 256 - 2 * inset, 256 - 2 * inset), color)
    for i, y in enumerate((116, 68, 142, 92)):
        x = 56 + i * 38
        top = 67 if i in (0, 3) else 48
        bar(x + 4, top, 22, 177 - top, 11, "#c71c64")
        bar(x, y, 30, 19, 7, "white")
    bar(63, 182, 130, 14 if size >= 32 else 16, 7, "white")
    return image.resize((size, size), Image.Resampling.LANCZOS)


def main():
    frames = [icon(size) for size in SIZES]
    frames[-1].save(ROOT / "assets/icon.ico", sizes=[im.size for im in frames],
                    append_images=frames[:-1])
    frames[SIZES.index(32)].save(ROOT / "web/favicon.png")

    sheet = Image.new("RGB", (48 + sum(max(72, s + 32) for s in SIZES), 656))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=15)
    for row, (bg, fg) in enumerate([("#faf9fc", "#493f53"), ("#211d2a", "#efe8fa")]):
        top = row * 328
        draw.rectangle((0, top, sheet.width, top + 327), bg)
        x = 24
        for im in frames:
            width = max(72, im.width + 32)
            center = x + width // 2
            sheet.paste(im, (center - im.width // 2, top + 148 - im.height // 2), im)
            draw.text((center, top + 299), f"{im.width} px", fg, font, anchor="mm")
            x += width
    (ROOT / "build").mkdir(exist_ok=True)
    sheet.save(ROOT / "build/icon-preview.png")


if __name__ == "__main__":
    main()
