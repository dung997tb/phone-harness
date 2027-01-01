"""Keyboard input and visually checked app launches via Spotlight."""
import asyncio
import re
import time

from PIL import ImageChops, ImageStat

from airplay import recognize
from reports import IDLE, KEYBOARD, connected, keys, strokes


def marker(rows):
    # Home can already show a small Search button. That alone is not a result.
    labels = [row["text"].lower() for row in rows]
    if any(re.search(r"\b(siri suggestions|recent searches|suggested apps)\b", s)
           for s in labels):
        return "suggestions"
    if any(re.search(r"\bsearch\b", s) for s in labels):
        return "search"
    return "none"


def sample(screen):
    if not screen.usable():
        raise RuntimeError("Waiting for live video.")
    image = screen.frame.to_image()
    return screen.count, image, image.convert("L").resize((32, 64))


def diff(a, b):
    return ImageStat.Stat(ImageChops.difference(a, b)).mean[0]


async def send(device, screen, reports, *, delay=.055):
    if not connected(device) or not screen.usable():
        raise RuntimeError("Check Bluetooth and Screen Mirroring.")
    released = False
    try:
        for report in reports:
            if not screen.usable():
                raise RuntimeError("Video interrupted.")
            await device.send(KEYBOARD, report)
            released = report == IDLE
            await asyncio.sleep(delay)
    finally:
        if not released and device.active_id:
            # Keyboard.send checks the original peer before every report.
            await device.send(KEYBOARD, IDLE)


async def open_search(device, screen, timeout=5):
    count, image, baseline = sample(screen)
    before = marker(await recognize(image))
    if before == "suggestions":
        raise RuntimeError("Search is already open.")
    if diff(baseline, sample(screen)[2]) > 5:
        raise RuntimeError("Wait for a steady Home Screen.")
    await send(device, screen, keys("cmd+space"))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(.18)
        if screen.count <= count:
            continue
        count, image, thumb = sample(screen)
        if diff(baseline, thumb) < 10:
            continue
        after = marker(await recognize(image))
        if after == "suggestions" or (after == "search" and before == "none"):
            return
    raise RuntimeError("Could not verify Search.")


async def observe(screen, since, accept, message, timeout=5):
    """No transition can pass on a frame from before the keystroke."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await asyncio.sleep(.16)
        count, image, _ = sample(screen)
        if count > since:
            since = count
            if await accept(image):
                return
    raise RuntimeError(message)


def overlay(rows):
    labels = " ".join(row["text"].casefold() for row in rows)
    return ("stop mirroring" in labels or "phone harness " in labels and "mirroring" in labels
            or "not playing" in labels and "focus" in labels)


async def launch(device, screen, app):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 .'-]{0,31}", app):
        raise ValueError("Use the app's name in English.")

    async def match(image):
        labels = await recognize(image)
        # Exclude the typed query at the bottom and unrelated suggestions.
        return any(row["text"].strip().casefold() == app.casefold()
                   and .06 < row["y"]/image.height < .4 and row["x"] < image.width*.65
                   for row in labels)

    for _ in range(2):
        count, image, previous = sample(screen)
        rows = await recognize(image)
        if not overlay(rows):
            break
        await send(device, screen, keys("escape"))
        await asyncio.sleep(.75)
        if screen.count <= count or diff(previous, sample(screen)[2]) < 3:
            raise RuntimeError("Control Center is still open.")
    _, image, _ = sample(screen)
    rows = await recognize(image)
    if overlay(rows):
        raise RuntimeError("Control Center is still open.")
    # A Home Screen icon by itself is never permission to press Return.
    top_hit = any("top hit" in row["text"].lower() for row in rows)
    if not (top_hit and await match(image)):
        if marker(rows) != "suggestions":
            await open_search(device, screen)
        await asyncio.sleep(.35)
        if marker(await screen.text()) == "none":
            raise RuntimeError("Search is no longer visible.")
        count = screen.count
        await send(device, screen, strokes(app.lower()))
        await observe(screen, count, match, f"Could not identify {app} in Search.")
    await asyncio.sleep(.45)
    count, image, before = sample(screen)
    if not await match(image):
        raise RuntimeError(f"{app} is no longer selected.")
    await send(device, screen, keys("return"))
    await asyncio.sleep(1)
    if screen.count <= count or diff(before, sample(screen)[2]) < 8:
        raise RuntimeError(f"No change after selecting {app}.")
