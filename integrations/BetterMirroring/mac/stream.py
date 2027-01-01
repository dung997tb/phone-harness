"""AirPlay session lifecycle for the standalone Mac preview (pylibairplay 0.2.0)."""
import asyncio
from datetime import datetime, timezone
import plistlib
import socket

from pylibairplay import Receiver
from pylibairplay.discovery import ReceiverInfo
from zeroconf import ServiceInfo
from zeroconf.asyncio import AsyncZeroconf

AIRPLAY = "_airplay._tcp.local."
AUDIO = 96


class Announcement:
    """Wait for the DNS goodbye packets before closing the multicast socket."""

    def __init__(self, info, address):
        self.record = ServiceInfo(
            AIRPLAY, f"{info.name}.{AIRPLAY}", port=info.port,
            addresses=[socket.inet_aton(address)], properties=info.txt_records(),
            server=info.name.replace(" ", "-") + ".local.",
            host_ttl=30, other_ttl=30)
        self.network = AsyncZeroconf(interfaces=[address])
        self.registered = False

    async def start(self):
        # Each call returns a second awaitable for the actual multicast sends.
        sent = await self.network.async_register_service(self.record, ttl=30)
        self.registered = True
        await sent

    async def stop(self):
        try:
            if self.registered:
                sent = await self.network.async_unregister_service(self.record)
                await sent
        finally:
            await self.network.async_close()


class SilentAudio(asyncio.DatagramProtocol):
    """Accept the sender's real-time audio track without decoding or retaining it."""

    def __init__(self, host):
        self.host = host
        self.packets = 0

    def datagram_received(self, data, addr):
        if addr[0] == self.host:
            self.packets += 1


class PreviewReceiver(Receiver):
    """Use the library's video and control handlers with session-owned listeners.

    The pinned receiver advertises audio but returns dataPort=0 for audio SETUP.
    Its default advertiser also closes zeroconf before the withdrawal completes.
    Keep both adaptations here, away from Windows and the global library state.
    """
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.announcement = None
        self.audio = None
        self.audio_ports = None
        self.video_name = None
        self.end_reason = None
        self.ended_at = None
        self._control_tasks = {}
        self._video_owner = None
        self._lifecycle = asyncio.Lock()
        self._closing = False

    async def serve(self):
        # A sender may provide a display name, or the library may supply
        # "iPhone". Use it only to detect conflicts, never to identify a peer.
        on_session = self.on_session
        on_end = self.on_end

        def remember_source(info):
            if self._video_owner is not None and not self.end_reason:
                # The shared receiver ends this stream on a second session.
                self.end_reason = "AirPlay session changed"
                self.ended_at = datetime.now(timezone.utc)
            name = getattr(info, "device_name", None)
            self.video_name = name.strip() if isinstance(name, str) else None
            self._video_owner = asyncio.current_task()
            on_session(info)

        def ended(reason):
            task = asyncio.current_task()
            phase = self._control_tasks.get(task)
            # The library calls on_end for every closing control socket. A
            # discovery probe owns neither a live stream nor a waiting receiver.
            if task is not self._video_owner and phase == "probe":
                return
            if not self._closing and not self.end_reason:
                self.end_reason = ("AirPlay sent a teardown request" if phase == "teardown" else
                                   "AirPlay control connection closed" if phase else
                                   "AirPlay video connection closed")
                self.ended_at = datetime.now(timezone.utc)
            on_end(reason)

        self.on_session = remember_source
        self.on_end = ended
        async with self._lifecycle:
            if self._closing:
                return
            await self._publish()
        await self._server.serve_forever()

    async def _publish(self):
        self._event_server = await asyncio.start_server(self._handle_event, self.bind, 0)
        self._event_port = self._event_server.sockets[0].getsockname()[1]
        self._timing_transport, self._timing_port = await self._open_timing_udp()
        self._server = await asyncio.start_server(self._handle_control, self.bind, self.port)
        self.port = self._server.sockets[0].getsockname()[1]
        details = self.info_plist()
        info = ReceiverInfo(name=self.name, device_id=self.device_id, public_key=details["pk"],
                            port=self.port, features=details["features"], legacy=True)
        self.announcement = Announcement(info, self.bind)
        await self.announcement.start()

    async def audio_setup(self, response, host):
        # Inspect only the library's generated response. Other stream types
        # and the sender's original SETUP remain entirely library-owned.
        reply = plistlib.loads(response.body)
        streams = [s for s in reply.get("streams", []) if s.get("type") == AUDIO and not s.get("dataPort")]
        if not streams:
            return
        if self.audio_ports is None:
            self.audio = SilentAudio(host)
            loop = asyncio.get_running_loop()
            data, _ = await loop.create_datagram_endpoint(lambda: self.audio, local_addr=(self.bind, 0))
            try:
                control, _ = await loop.create_datagram_endpoint(
                    asyncio.DatagramProtocol, local_addr=(self.bind, 0))
            except BaseException:
                data.close()
                raise
            self.audio_ports = data, control
        if host != self.audio.host:
            return
        data, control = self.audio_ports
        for stream in streams:
            stream.update(dataPort=data.get_extra_info("sockname")[1],
                          controlPort=control.get_extra_info("sockname")[1])
        response.body = plistlib.dumps(reply, fmt=plistlib.FMT_BINARY)

    async def _handle_control(self, reader, writer):
        task = asyncio.current_task()
        self._control_tasks[task] = "probe"
        try:
            await super()._handle_control(reader, writer)
        finally:
            self._control_tasks.pop(task, None)

    async def _write(self, writer, resp, req, secure):
        task = asyncio.current_task()
        if task in self._control_tasks and req.method.upper() not in ("OPTIONS", "GET"):
            self._control_tasks[task] = "teardown" if req.method.upper() == "TEARDOWN" else "active"
        if req.method.upper() == "SETUP" and resp.status == 200 and resp.body.startswith(b"bplist"):
            async with self._lifecycle:
                if self._closing:
                    return
                await self.audio_setup(resp, writer.get_extra_info("peername")[0])
        await super()._write(writer, resp, req, secure)

    async def close(self):
        self._closing = True
        async with self._lifecycle:
            await self._shutdown()

    async def _shutdown(self):
        if self.audio_ports:
            for transport in self.audio_ports:
                transport.close()
            self.audio_ports = None
        if self._screen_server:
            self._screen_server.close()
        await super().close()
        if self.announcement:
            advert, self.announcement = self.announcement, None
            await advert.stop()
