"""Check local session grants with the actual Phone Harness CLI and simulated BLE."""
import asyncio
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

from aiohttp import ClientSession
import av
from PIL import Image

from airplay import Screen
from gestures import position
from phone_ops import Phone
from reports import KEYBOARD, IDLE, connected, key_report
from tool_access import Access
from .test_reports import FakeDevice


class ToolTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.device = FakeDevice()
        connected(self.device)
        screen = Screen()
        screen.frame = av.VideoFrame.from_image(Image.new("RGB",(498,1080)))
        screen.updated = time.monotonic()
        self.service = Access(Phone(self.device,screen),
                              Path(self.tmp.name)/"phone-harness")
        await self.service.enable()
        self.addAsyncCleanup(self.service.close)

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "Local receiver CLI")
    async def test_cli(self):
        source = Path(__file__).resolve().parents[2]/"src"
        env = dict(os.environ, LOCALAPPDATA=self.tmp.name, XDG_STATE_HOME=self.tmp.name,
                   PH_AGENT_WORKSPACE=self.tmp.name, PHONE_HARNESS_HOME=self.tmp.name,
                   PYTHONPATH=str(source), PHONE_HARNESS_PLATFORM="wireless",
                   PHONE_HARNESS_NO_UPDATE_CHECK="1",DO_NOT_TRACK="1")
        p=await asyncio.create_subprocess_exec(
            sys.executable,"-m","phone_harness.run",env=env,cwd=self.tmp.name,
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        out,err = await p.communicate(
            b'from pathlib import Path\n'
            b'import os\n'
            b'print(ensure_device()["w"], connection_state())\n'
            b'screenshot(Path(os.environ["LOCALAPPDATA"]) / "screen.png")\n'
            b'press("a")')
        self.assertEqual(p.returncode,0,err.decode())
        self.assertIn(b"498 ready",out)
        with Image.open(Path(self.tmp.name)/"screen.png") as frame:
            self.assertEqual(frame.size, (498, 1080))
            self.assertEqual(frame.format, "PNG")
        self.assertEqual(self.device.events,[(KEYBOARD,key_report("a")),(KEYBOARD,IDLE)])

    async def test_grant(self):
        grant = self.service.endpoint
        url = f"http://127.0.0.1:{grant['port']}/sessions/{grant['id']}"
        auth = {"Authorization": "Bearer " + grant["token"]}
        async with ClientSession() as client:
            self.assertEqual((await client.get(url+"/ops")).status, 403)
            cross = {**auth, "Origin":"https://example.org"}
            self.assertEqual((await client.get(url+"/ops", headers=cross)).status, 403)
            self.assertEqual((await client.get(url+"/ops", headers=auth)).status, 200)
            data = {"op":"nav.home", "kw":{}}
            self.service.inflight = asyncio.create_task(asyncio.sleep(10))
            self.assertEqual((await client.post(url+"/op", headers=auth, json=data)).status, 409)
            self.assertFalse(self.device.events)
            await self.service.close()
            self.assertFalse(self.service.file.exists())
            self.service = Access(self.service.phone, self.service.file.parent)
            self.addAsyncCleanup(self.service.close)
            await self.service.enable()
            current = self.service.endpoint
            self.assertNotEqual(current["id"], grant["id"])
            root = f"http://127.0.0.1:{current['port']}/sessions/"
            self.assertEqual((await client.get(root + current['id'] + "/ops", headers=auth)).status, 403)
            self.assertEqual((await client.get(root + grant['id'] + "/ops", headers=auth)).status, 404)

    def test_visible_pointer_required(self):
        def frame(x):
            im=Image.new("L",(320,640))
            im.paste(255,(x,200,x+24,224))
            return im
        self.assertIsNone(position(frame(5),frame(5),frame(5)))
        self.assertEqual(position(frame(10),frame(60),frame(120)),(132,212))
        self.assertIsNone(position(frame(10),frame(60),Image.new("L",(320,640),255)))
