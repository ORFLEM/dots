#!/usr/bin/env python3
"""Package generated Telegram colors and a matching solid wallpaper."""
import argparse, fcntl, io, os, re, stat, struct, zipfile, zlib
from pathlib import Path

def png(rgb,width=1920,height=1080):
    def chunk(tag,data):
        return struct.pack(">I",len(data))+tag+data+struct.pack(">I",zlib.crc32(tag+data))
    return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",struct.pack(">IIBBBBB",width,height,8,2,0,0,0))+
            chunk(b"IDAT",zlib.compress((b"\x00"+rgb*width)*height,6))+chunk(b"IEND",b""))


def contrast(first, second):
    def luminance(value):
        def linear(v):
            v /= 255.0
            return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
        return sum(w * linear(v) for w, v in zip((.2126, .7152, .0722), value))
    x, y = sorted((luminance(first), luminance(second)))
    return (y + .05) / (x + .05)

def code_ink(ink, bubble, dark, minimum=5.5):
    """Match the code-body background in Telegram Desktop ChatStyle."""
    def body(candidate):
        if dark:
            # The code body gets a black layer with alpha 192/255.
            return tuple(round(v * 63 / 255) for v in bubble)
        # In Light the same mono color is used as a 12% tint.
        return tuple(round(b + (c - b) * 30 / 255) for b, c in zip(bubble, candidate))

    if contrast(ink, body(ink)) >= minimum:
        return ink
    endpoints = ((0, 0, 0), (255, 255, 255))
    anchor = max(endpoints, key=lambda rgb: contrast(rgb, body(rgb)))
    target = min(minimum, contrast(anchor, body(anchor)))
    for step in range(1, 101):
        rgb = tuple(round(v + (a - v) * step / 100) for v, a in zip(ink, anchor))
        if contrast(rgb, body(rgb)) >= target:
            return rgb
    return anchor


def telegram_contrast(colors):
    literal = re.compile(rb"(?m)^(\w+):[ \t]*#([0-9a-fA-F]{6});")
    palette = {m[1].decode(): tuple(bytes.fromhex(m[2].decode())) for m in literal.finditer(colors)}
    patches = {}
    def adjust(names, background, minimum):
        bg = palette.get(background)
        if bg is None:
            return
        anchors = ((28,28,28), (245,245,245), (0,0,0), (255,255,255))
        tame = max(anchors[:2], key=lambda c: contrast(c,bg))
        anchor = tame if contrast(tame,bg) >= minimum else max(anchors[2:], key=lambda c: contrast(c,bg))
        for key in names.split():
            preferred = palette.get(key)
            if preferred is None or contrast(preferred,bg) >= minimum:
                continue
            for index in range(1,101):
                weight = index / 100
                rgb = tuple(round(v+(t-v)*weight) for v,t in zip(preferred,anchor))
                if contrast(rgb,bg) >= minimum:
                    patches[key.encode()] = bytes(rgb).hex().encode()
                    break
    adjust("historyTextOutFg historyFileNameOutFg historyLinkOutFg historyOutIconFg historySendingOutIconFg msgOutDateFg msgOutServiceFg msgOutReplyBarColor msgWaveformOutActive msgFileThumbLinkOutFg", "msgOutBg", 4.5)
    adjust("historyTextInFg historyFileNameInFg historyLinkInFg msgInDateFg msgInServiceFg msgInReplyBarColor", "msgInBg", 4.5)
    adjust("historyTextInFgSelected historyTextOutFgSelected", "msgInBgSelected", 4.5)
    window = palette.get("windowBg")
    if window is not None:
        dark = contrast(window, (0, 0, 0)) < contrast(window, (255, 255, 255))
        for side in ("In", "Out"):
            for state in ("", "Selected"):
                key, bg = f"msg{side}MonoFg{state}", f"msg{side}Bg{state}"
                if key in palette and bg in palette:
                    rgb = code_ink(palette[key], palette[bg], dark)
                    if rgb != palette[key]:
                        patches[key.encode()] = bytes(rgb).hex().encode()
    for active, track in (
        ("sliderBgActive", "sliderBgInactive"), ("scrollBarBg", "scrollBg"),
        ("scrollBarBgOver", "scrollBgOver"), ("historyScrollBarBg", "historyScrollBg"),
        ("historyScrollBarBgOver", "historyScrollBgOver"), ("mediaPlayerActiveFg", "mediaPlayerInactiveFg"),
        ("mediaviewPlaybackActive", "mediaviewPlaybackInactive"), ("mediaviewPlaybackActiveOver", "mediaviewPlaybackInactiveOver"),
        ("mediaviewPipPlaybackActive", "mediaviewPipPlaybackInactive"),
    ):
        adjust(active, track, 3.0)
    # Stickers and media use inverted status icons, not the colors on text bubbles.
    # Keep light media icons and give the sticker's service badge a dark backing.
    badge = palette.get("msgServiceBg")
    if window is not None and badge is not None:
        ink = palette.get("msgServiceFg" if dark else "windowFgActive", (245, 245, 245))
        if contrast(ink, (0, 0, 0)) < 10:
            ink = (245, 245, 245)
        accent_badge = palette.get("windowBgActive", (46, 46, 52))
        if contrast(ink, badge) < 4.5:
            badge = accent_badge if contrast(ink, accent_badge) >= 4.5 else (46, 46, 52)
        selected = palette.get("msgServiceBgSelected", badge)
        if contrast(ink, selected) < 4.5:
            variant = tuple(round(v*.85 + w*.15) for v, w in zip(badge, selected))
            selected = variant if contrast(ink, variant) >= 4.5 else badge
        for key, rgb in (
            ("msgServiceBg", badge), ("msgServiceBgSelected", selected),
            ("msgServiceFg", ink), ("historyIconFgInverted", ink),
            ("historySendingInvertedIconFg", ink),
        ):
            if palette.get(key) != rgb:
                patches[key.encode()] = bytes(rgb).hex().encode()
    rendered = literal.sub(
        lambda m: m[0] if m[1] not in patches else m[0].replace(m[2], patches[m[1]], 1), colors)
    known = {key.encode() for key in palette}
    additions = [key + b": #" + value + b";" for key, value in patches.items() if key not in known]
    return rendered.rstrip() + b"\n" + b"\n".join(additions) + b"\n" if additions else rendered


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--output", type=Path)
    args=parser.parse_args()
    source = (args.source or Path(os.environ.get("JES_THEME_FILE", "~/tg-theme/colors.tdesktop-theme"))).expanduser()
    dest=args.output.expanduser() if args.output else source.with_name("spectralium.tdesktop-theme")
    if source.resolve()==dest.resolve() or dest.is_symlink() or dest.suffix!=".tdesktop-theme":
        parser.error("output must be a separate regular .tdesktop-theme file")
    colors = telegram_contrast(source.read_bytes())
    color=re.search(rb"^\s*windowBg\s*:\s*#([0-9a-fA-F]{6})\s*;",colors,re.M)
    if not color: parser.error("colors must declare a six-digit windowBg")
    dest.parent.mkdir(parents=True,exist_ok=True)
    # Build and close the ZIP before exposing it to Telegram. On updates,
    # keep the file's inode: Qt watches the file, not just its pathname.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for name, data in (
            ("colors.tdesktop-theme", colors),
            ("background.png", png(bytes.fromhex(color[1].decode("ascii")))),
        ):
            z.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
    payload = buffer.getvalue()
    fd = os.open(dest, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, "r+b", buffering=0) as out:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            parser.error("output must be a regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        if out.read(len(payload) + 1) != payload:
            out.seek(0)
            written = out.write(payload)
            if written != len(payload):
                raise OSError("short write while updating Telegram theme")
            out.truncate(len(payload))
            os.fsync(fd)

if __name__=="__main__":
    main()
