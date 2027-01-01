"""AirPlay sessions with muted audio for the Windows preview.

Based on the audio negotiation in ShawnPana's Mac preview (PR #1, bdd0df4).
pylibairplay 0.2.0 advertises audio but answers type 96 SETUP with dataPort=0.
Keep this adaptation local to the preview. Recheck the response and the
private _write hook whenever the receiver dependency changes.
"""
import asyncio
import plistlib

from pylibairplay import Receiver
from pylibairplay.discovery import Advertiser, ReceiverInfo


PUBLISH_TIMEOUT = 8
WITHDRAW_TIMEOUT = 2


class DiscardAudio(asyncio.DatagramProtocol):
    """Count packets from the expected sender without retaining any payload."""

    def __init__(self, host, notice, count_packet=None):
        self.host = host
        self.notice = notice
        self.count_packet = count_packet
        self.received = False

    def datagram_received(self, data, addr):
        if addr[0] != self.host:
            return
        if self.count_packet:
            self.count_packet()
        if not self.received:
            self.received = True
            self.notice("AirPlay audio data received.")


class PreviewReceiver(Receiver):
    def __init__(self, *, notice, count_packet=None, published=None, **kwargs):
        super().__init__(**kwargs)
        self.notice = notice
        self.count_packet = count_packet
        self.published = published
        self._writers = set()
        self._probes = set()
        self._controls = set()
        self._lifecycle = asyncio.Lock()
        self._audio_lock = asyncio.Lock()
        self._audio_closed = False
        self._audio_ports = None
        self._audio_host = None

    async def serve(self):
        # Keep audio advertised in Bonjour and /info. We discard the packets
        # because some phones disconnect from a video-only receiver.
        # pylibairplay 0.2.0 calls on_end in the finally block of *every*
        # control connection, including an OPTIONS or /info probe. Associate
        # SETUP with its own handler, never with the last connection to arrive.
        end = self.on_end

        def connection_ended(reason):
            task = asyncio.current_task()
            if self._audio_closed or task in self._probes:
                return
            end("control_lost" if task in self._controls else "video_lost")

        self.on_end = connection_ended
        async with self._lifecycle, asyncio.timeout(PUBLISH_TIMEOUT):
            if self._audio_closed:
                return
            self._event_server = await asyncio.start_server(self._handle_event, self.bind, 0)
            self._event_port = self._event_server.sockets[0].getsockname()[1]
            self._timing_transport, self._timing_port = await self._open_timing_udp()
            self._server = await asyncio.start_server(self._handle_control, self.bind, self.port)
            self.port = self._server.sockets[0].getsockname()[1]
            details = self.info_plist()
            info = ReceiverInfo(name=self.name, device_id=self.device_id, public_key=details["pk"],
                                port=self.port, features=details["features"], legacy=self.legacy)
            self._advertiser = Advertiser(info, address=self.bind)
            await self._advertiser.start()
            if self.published is not None and not self._audio_closed:
                self.published.set()
        await self._server.serve_forever()

    async def _connection(self, handler, reader, writer):
        # Stop Session must close accepted connections too. The process
        # stays alive between sessions, so loop shutdown won't do this.
        if self._audio_closed:
            writer.close()
            return
        self._writers.add(writer)
        try:
            await handler(reader, writer)
        finally:
            self._writers.discard(writer)

    async def _handle_control(self, reader, writer):
        task = asyncio.current_task()
        self._controls.add(task)
        self._probes.add(task)
        try:
            await self._connection(super()._handle_control, reader, writer)
        finally:
            self._probes.discard(task)
            self._controls.discard(task)

    async def _handle_event(self, reader, writer):
        await self._connection(super()._handle_event, reader, writer)

    async def _handle_screen_data(self, reader, writer):
        await self._connection(super()._handle_screen_data, reader, writer)

    async def _open_audio(self, host):
        loop = asyncio.get_running_loop()
        endpoint = (self.bind, 0)
        data, _ = await loop.create_datagram_endpoint(
            lambda: DiscardAudio(host, self.notice, self.count_packet), local_addr=endpoint)
        try:
            control, _ = await loop.create_datagram_endpoint(
                asyncio.DatagramProtocol, local_addr=endpoint)
        except BaseException:
            data.close()
            raise
        self._audio_ports = data, control
        self._audio_host = host
        self.notice("AirPlay audio ports ready.")

    async def _audio_setup(self, response, host):
        # Adapt only the library's own successful response. Leave video,
        # buffered audio and any future native audio implementation alone.
        reply = plistlib.loads(response.body)
        missing = [s for s in reply.get("streams", ())
                   if s.get("type") == 96 and s.get("dataPort") == 0 and not s.get("controlPort")]
        if not missing:
            return
        async with self._audio_lock:
            if self._audio_closed or self._audio_host not in (None, host):
                return
            if self._audio_ports is None:
                try:
                    await self._open_audio(host)
                except OSError:
                    # Preserve the original video-only behavior on bind failure.
                    self.notice("AirPlay audio ports unavailable.")
                    return
            data, control = self._audio_ports
            for stream in missing:
                stream["dataPort"] = data.get_extra_info("sockname")[1]
                stream["controlPort"] = control.get_extra_info("sockname")[1]
            response.body = plistlib.dumps(reply, fmt=plistlib.FMT_BINARY)

    async def _write(self, writer, resp, req, secure):
        if req.method.upper() == "SETUP" and resp.status == 200:
            self._probes.discard(asyncio.current_task())
            if resp.body.startswith(b"bplist"):
                peer = writer.get_extra_info("peername")
                if peer:
                    await self._audio_setup(resp, peer[0])
        await super()._write(writer, resp, req, secure)

    async def close(self):
        async with self._audio_lock:
            if self._audio_closed:
                return
            self._audio_closed = True
            if self._audio_ports:
                for transport in self._audio_ports:
                    transport.close()
                self._audio_ports = self._audio_host = None
        async with self._lifecycle:
            if self._screen_server:
                self._screen_server.close()
            if self._screen_task:
                self._screen_task.cancel()
            for writer in self._writers:
                writer.close()
            # The base class waits for Bonjour before closing its other
            # listeners. Close all session sockets first, even if Wi-Fi left.
            advertiser, self._advertiser = self._advertiser, None
            await super().close()
            if advertiser:
                try:
                    async with asyncio.timeout(WITHDRAW_TIMEOUT):
                        await advertiser.stop()
                except (TimeoutError, OSError):
                    self.notice("AirPlay discovery cleanup interrupted.")
