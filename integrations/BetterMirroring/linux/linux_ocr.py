"""In-memory English OCR using the CPU and language data installed by uv."""
import asyncio
from contextlib import contextmanager
from functools import cache
from importlib.metadata import files


@contextmanager
def session_ocr():
    """Select OCR only inside the standalone, single-session Linux CLI process."""
    import airplay
    import navigation

    async def recognize(image):
        return await asyncio.to_thread(read, image)

    # Screen.text resolves the hook in airplay. App search imports it by name.
    original = airplay.recognize, navigation.recognize
    try:
        airplay.recognize = navigation.recognize = recognize
        yield
    finally:
        airplay.recognize, navigation.recognize = original


@cache
def language_path():
    # uv can layer the wheel over another interpreter. sys.prefix then
    # points at the interpreter instead of the wheel's share directory.
    for item in files("tessdata.fast-eng") or ():
        if item.name == "eng.traineddata" and item.locate().is_file():
            return str(item.locate().resolve().parent)
    raise RuntimeError("Missing English OCR data. Start the receiver with uv run --script.")


def engine():
    try:
        from tesserocr import PSM, PyTessBaseAPI
    except ImportError as exc:
        raise RuntimeError("Linux CLI control requires Tesseract OCR. Start the receiver with uv.") from exc
    return PyTessBaseAPI(path=language_path(), lang="eng", psm=PSM.SPARSE_TEXT)


def check():
    with engine():
        pass


def read(image):
    from tesserocr import RIL

    # Use an independent engine per call. No phone pixels on disk or retained
    # by a shared engine after this request or a cancelled session.
    with engine() as api:
        api.SetImage(image.convert("L"))
        if not api.Recognize():
            raise RuntimeError("Linux OCR failed to read the mirrored image.")
        it = api.GetIterator()
        rows = []
        level = RIL.TEXTLINE
        while it and not it.Empty(level):
            text = it.GetUTF8Text(level).strip()
            if text:
                x0, y0, x1, y1 = it.BoundingBox(level)
                rows.append(dict(text=text, x=(x0+x1)/2, y=(y0+y1)/2,
                                 w=x1-x0, h=y1-y0, source="pixels",
                                 confidence=round(it.Confidence(level)/100, 3)))
            if not it.Next(level):
                break
        return rows
