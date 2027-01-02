#!/usr/bin/env python3
"""Developer tool: draw the pictures shown on the phone. The results are committed, so users never run this.

  make_assets.py      (macOS, needs Google Chrome)

applelogo@2x.tga / @3x.tga replace Apple's logo in the restore ramdisks: 32-bit RLE TGA, top-left origin,
white on transparent, in the same place and at the same height as the logo they replace.
WIDTHxHEIGHT-NAME.bgra.gz are full screens for skscreen (the data step), one set per panel size.
"""
import gzip
import pathlib
import struct
import subprocess
import tempfile
import zlib

HERE = pathlib.Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
# the Skeuse logo of assets/icon_1024.png, in 1024 x 1024 space
LOGO = ("M430 287H595C690 287 737 334 737 430V594C737 690 690 737 595 737H430C335 737 288 690 288 594V430"
        "C288 334 335 287 430 287Z",
        "M481 410C468 403 455 400 440 400C407 400 385 420 385 449C385 478 405 491 436 503C469 516 486 532 486 562"
        "C486 596 461 618 427 618C408 618 391 613 376 604",
        "M645 404H546V615H650M546 503H640")
PANELS = [(640, 1136), (750, 1334), (1080, 1920)]   # iPhone SE, 6s, 6s Plus
SCREENS = [("storage", "Preparing storage"), ("data", "Copying your data"),
           ("fix", "Finishing touches"), ("restart", "Restarting")]


def logo(transform):
    paths = "".join(f'<path d="{d}"/>' for d in LOGO)
    return (f'<g transform="{transform}" fill="none" stroke="#fff" stroke-width="20" stroke-linecap="round" '
            f'stroke-linejoin="round">{paths}</g>')


def render(svg, w, h, tmp):
    """RGBA bytes of an SVG drawn by Chrome at w x h."""
    src, png = tmp / "a.svg", tmp / "a.png"
    src.write_text(svg)
    subprocess.run([CHROME, "--headless=new", f"--user-data-dir={tmp / 'chrome'}", f"--window-size={w},{h}",
                    "--force-device-scale-factor=1", "--default-background-color=00000000",
                    f"--screenshot={png}", src.as_uri()], check=True, capture_output=True, timeout=60)
    return read_png(png, w, h)


def read_png(path, want_w, want_h):
    d = pathlib.Path(path).read_bytes()
    pos, idat = 8, b""
    while pos < len(d):
        n, kind = struct.unpack_from(">I4s", d, pos)
        body = d[pos + 8: pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype = struct.unpack_from(">IIBB", body)
            assert (w, h, depth) == (want_w, want_h, 8) and ctype in (2, 6), (w, h, depth, ctype)
            ch = 3 if ctype == 2 else 4
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw, stride = zlib.decompress(idat), w * ch
    out, prev = bytearray(), bytearray(stride)
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1: (y + 1) * (stride + 1)])
        for i in range(stride if f else 0):
            a = line[i - ch] if i >= ch else 0
            b, c = prev[i], prev[i - ch] if i >= ch else 0
            if f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                add = a if pa <= pb and pa <= pc else b if pb <= pc else c
            else:
                add = a if f == 1 else b if f == 2 else (a + b) >> 1
            line[i] = (line[i] + add) & 255
        out += line
        prev = line
    if ch == 3:
        rgba = bytearray(b"\xff") * (w * h * 4)
        for c in range(3):
            rgba[c::4] = out[c::3]
        return bytes(rgba)
    return bytes(out)


def bgra(rgba):
    out = bytearray(rgba)
    out[0::4], out[2::4] = rgba[2::4], rgba[0::4]
    return bytes(out)


def tga_rle(w, h, pixels):
    """pixels: BGRA. Runs never cross a row: Apple's decoder drew nothing when they did."""
    px = [pixels[i:i + 4] for i in range(0, len(pixels), 4)]
    out = bytearray(struct.pack("<BBBHHBHHHHBB", 0, 0, 10, 0, 0, 0, 0, 0, w, h, 32, 0x28))
    i = 0
    while i < w * h:
        end = (i // w + 1) * w
        run = 1
        while i + run < end and run < 128 and px[i + run] == px[i]:
            run += 1
        if run >= 2:
            out += bytes((0x80 | (run - 1),)) + px[i]
            i += run
        else:
            j = i
            while j < end and j - i < 128 and not (j + 1 < end and px[j + 1] == px[j]):
                j += 1
            out += bytes((j - i - 1,)) + b"".join(px[i:j])
            i = j
    return bytes(out)


def main():
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        # Apple's logo spans x 128-321, y 50-287 of its 450 px square; ours gets the same centre and height
        s = 238 / 450
        where = f"translate({224.5 - 512.5 * s:.3f} {168.5 - 512 * s:.3f}) scale({s:.5f})"
        for scale, size in ((2, 300), (3, 450)):
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 450 450">'
                   f"{logo(where)}</svg>")
            (HERE / f"applelogo@{scale}x.tga").write_bytes(tga_rle(size, size, bgra(render(svg, size, size, tmp))))
        for w, h in PANELS:
            for name, hint in SCREENS:
                svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 270 480">'
                       f'<rect x="-100" y="-100" width="470" height="680" fill="#000"/>'
                       f'{logo("translate(33 58) scale(.2)")}'
                       f'<g text-anchor="middle" font-family="Helvetica Neue,Helvetica" fill="#fff">'
                       f'<text x="135" y="293" font-size="18" font-weight="600">Setting up your data</text>'
                       f'<text x="135" y="348" font-size="12" fill="#9a9aa0">{hint}</text>'
                       f'<text x="135" y="450" font-size="11" fill="#6c6c72">Keep the cable plugged in</text></g></svg>')
                data = gzip.compress(bgra(render(svg, w, h, tmp)), 9, mtime=0)
                (HERE / f"{w}x{h}-{name}.bgra.gz").write_bytes(data)
                print(w, h, name, len(data))


if __name__ == "__main__":
    main()
