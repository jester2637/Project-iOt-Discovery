from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel

from .camera_stream_readiness import current_gstreamer_backend_status


class StreamEngineStatus(BaseModel):
    backend_ready: bool
    appsink_available: bool
    videotestsrc_available: bool
    queue_available: bool
    h264_chain_available: bool
    h265_chain_available: bool
    jpeg_chain_available: bool
    safe_in_memory_credentials_required: bool = True
    tcp_only_enforced: bool = True
    bounded_sink_queue: bool = True
    camera_playback_surface_exposed: bool = False
    camera_playback_performed: bool = False
    stream_fetch_performed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False


class SyntheticStreamProbeResult(BaseModel):
    status: str
    requested_buffers: int
    received_buffers: int
    observed_bytes: int
    bounded_sink_queue: bool = True
    synthetic_source_only: bool = True
    network_contact_performed: bool = False
    credentials_used: bool = False
    camera_playback_performed: bool = False
    device_mutation_performed: bool = False


class CameraSessionSnapshot(BaseModel):
    state: str
    profile_token: str
    codec: str
    stream_path: str
    stream_port: int
    latency_ms: int
    tcp_only: bool
    media_buffers_received: int
    media_bytes_received: int
    credentials_configured: bool
    credentials_embedded_in_uri: bool = False
    credentials_exposed_in_process_args: bool = False
    raw_media_exposed: bool = False
    basic_auth_requests_blocked: int = 0
    pause_requests_blocked: int = 0


class StreamEngineUnavailable(RuntimeError):
    pass


class StreamProfileUnsupported(RuntimeError):
    pass


@dataclass(frozen=True)
class CameraStreamSessionSpec:
    profile_token: str
    codec: str
    stream_uri: str
    stream_path: str
    stream_port: int
    digest_auth_verified: bool
    latency_ms: int = 150

    def __repr__(self) -> str:
        return (
            "CameraStreamSessionSpec("
            f"profile_token={self.profile_token!r}, "
            f"codec={self.codec!r}, "
            f"stream_path={self.stream_path!r}, "
            f"stream_port={self.stream_port!r}, "
            "credentials=<external>, "
            f"digest_auth_verified={self.digest_auth_verified!r}, "
            f"latency_ms={self.latency_ms!r})"
        )


_VIDEO_CHAINS: dict[str, tuple[str, ...]] = {
    "H264": ("rtph264depay", "h264parse"),
    "H265": ("rtph265depay", "h265parse"),
    "HEVC": ("rtph265depay", "h265parse"),
    "JPEG": ("rtpjpegdepay",),
    "MJPEG": ("rtpjpegdepay",),
}


def _load_gstreamer() -> tuple[Any, Any]:
    try:
        import gi

        gi.require_version("Gst", "1.0")
        gi.require_version("GstRtsp", "1.0")
        from gi.repository import Gst, GstRtsp

        Gst.init(None)
        return Gst, GstRtsp
    except Exception as exc:
        raise StreamEngineUnavailable(
            "Python GStreamer/GstRtsp bindings are unavailable."
        ) from exc


def _factory_available(Gst: Any, name: str) -> bool:
    return Gst.ElementFactory.find(name) is not None


def current_stream_engine_status() -> StreamEngineStatus:
    backend = current_gstreamer_backend_status()
    if not backend.safe_in_memory_credentials_supported:
        return StreamEngineStatus(
            backend_ready=False,
            appsink_available=False,
            videotestsrc_available=False,
            queue_available=False,
            h264_chain_available=False,
            h265_chain_available=False,
            jpeg_chain_available=False,
        )

    try:
        Gst, _GstRtsp = _load_gstreamer()
    except StreamEngineUnavailable:
        return StreamEngineStatus(
            backend_ready=False,
            appsink_available=False,
            videotestsrc_available=False,
            queue_available=False,
            h264_chain_available=False,
            h265_chain_available=False,
            jpeg_chain_available=False,
        )

    appsink = _factory_available(Gst, "appsink")
    videotestsrc = _factory_available(Gst, "videotestsrc")
    queue = _factory_available(Gst, "queue")
    h264 = all(
        _factory_available(Gst, name)
        for name in ("rtspsrc", "rtph264depay", "h264parse", "appsink")
    )
    h265 = all(
        _factory_available(Gst, name)
        for name in ("rtspsrc", "rtph265depay", "h265parse", "appsink")
    )
    jpeg = all(
        _factory_available(Gst, name)
        for name in ("rtspsrc", "rtpjpegdepay", "appsink")
    )

    return StreamEngineStatus(
        backend_ready=all([
            appsink,
            queue,
            _factory_available(Gst, "rtspsrc"),
        ]),
        appsink_available=appsink,
        videotestsrc_available=videotestsrc,
        queue_available=queue,
        h264_chain_available=h264,
        h265_chain_available=h265,
        jpeg_chain_available=jpeg,
    )


def run_synthetic_stream_probe(
    *,
    buffer_count: int = 5,
    timeout_seconds: float = 2.0,
) -> SyntheticStreamProbeResult:
    if buffer_count < 1 or buffer_count > 60:
        raise ValueError("buffer_count must be between 1 and 60")
    if timeout_seconds < 0.2 or timeout_seconds > 10.0:
        raise ValueError("timeout_seconds must be between 0.2 and 10.0")

    Gst, _GstRtsp = _load_gstreamer()

    source = Gst.ElementFactory.make("videotestsrc", "source")
    sink = Gst.ElementFactory.make("appsink", "sink")
    pipeline = Gst.Pipeline.new("project-iot-synthetic-probe")

    if source is None or sink is None or pipeline is None:
        raise StreamEngineUnavailable(
            "Synthetic GStreamer elements could not be created."
        )

    source.set_property("num-buffers", buffer_count)
    source.set_property("is-live", True)

    _configure_appsink(sink, emit_signals=False)

    pipeline.add(source)
    pipeline.add(sink)

    if not source.link(sink):
        pipeline.set_state(Gst.State.NULL)
        raise StreamEngineUnavailable(
            "Synthetic source could not link to appsink."
        )

    received = 0
    observed_bytes = 0
    timeout_ns = int(timeout_seconds * Gst.SECOND)

    try:
        state_change = pipeline.set_state(Gst.State.PLAYING)
        if state_change == Gst.StateChangeReturn.FAILURE:
            raise StreamEngineUnavailable(
                "Synthetic GStreamer pipeline failed to start."
            )

        while received < buffer_count:
            sample = sink.emit("try-pull-sample", timeout_ns)
            if sample is None:
                break

            buffer = sample.get_buffer()
            if buffer is not None:
                observed_bytes += int(buffer.get_size())
            received += 1
    finally:
        pipeline.set_state(Gst.State.NULL)

    return SyntheticStreamProbeResult(
        status="complete" if received == buffer_count else "incomplete",
        requested_buffers=buffer_count,
        received_buffers=received,
        observed_bytes=observed_bytes,
    )


def _validate_session_spec(spec: CameraStreamSessionSpec) -> None:
    parsed = urlsplit(spec.stream_uri)

    if parsed.scheme.lower() != "rtsp":
        raise StreamProfileUnsupported(
            "v33 accepts only plain RTSP profiles already approved by v31."
        )
    if parsed.username or parsed.password:
        raise StreamProfileUnsupported(
            "Camera stream URI must not contain embedded credentials."
        )
    if not parsed.hostname:
        raise StreamProfileUnsupported(
            "Camera stream URI must contain a host."
        )

    port = parsed.port or 554
    if port != spec.stream_port:
        raise StreamProfileUnsupported(
            "Camera stream URI port does not match the prepared profile."
        )

    path = parsed.path or "/"
    if path != spec.stream_path:
        raise StreamProfileUnsupported(
            "Camera stream URI path does not match the prepared profile."
        )

    if parsed.query or parsed.fragment:
        raise StreamProfileUnsupported(
            "v33 requires a sanitized RTSP URI without query or fragment data."
        )


def _configure_rtspsrc(
    source: Any,
    GstRtsp: Any,
    spec: CameraStreamSessionSpec,
    *,
    username: str,
    password: str,
) -> None:
    source.set_property("location", spec.stream_uri)
    source.set_property("user-id", username)
    source.set_property("user-pw", password)
    source.set_property(
        "protocols",
        GstRtsp.RTSPLowerTrans.TCP,
    )
    source.set_property("latency", spec.latency_ms)

    if source.find_property("drop-on-latency") is not None:
        source.set_property("drop-on-latency", True)
    if source.find_property("tcp-timeout") is not None:
        source.set_property("tcp-timeout", 5_000_000)

    source.set_property(
        "user-agent",
        "Project-iOt-Discovery",
    )


def _configure_queue(queue: Any) -> None:
    queue.set_property("max-size-buffers", 2)
    queue.set_property("max-size-bytes", 0)
    queue.set_property("max-size-time", 0)

    if queue.find_property("leaky") is not None:
        queue.set_property("leaky", 2)


def _configure_appsink(sink: Any, *, emit_signals: bool) -> None:
    sink.set_property("emit-signals", emit_signals)
    sink.set_property("max-buffers", 1)

    if sink.find_property("drop") is not None:
        sink.set_property("drop", True)

    sink.set_property("sync", False)
    sink.set_property("wait-on-eos", False)


class GStreamerCameraSession:
    def __init__(
        self,
        spec: CameraStreamSessionSpec,
        *,
        username: str,
        password: str,
    ) -> None:
        codec = spec.codec.upper()
        if codec not in _VIDEO_CHAINS:
            raise StreamProfileUnsupported(
                f"Unsupported v33 video codec: {spec.codec}"
            )
        if spec.latency_ms < 0 or spec.latency_ms > 2000:
            raise ValueError("latency_ms must be between 0 and 2000")
        if not spec.digest_auth_verified:
            raise StreamProfileUnsupported(
                "v33 requires a v31 Digest-verified RTSP profile."
            )

        _validate_session_spec(spec)

        self._spec = spec
        self._Gst, self._GstRtsp = _load_gstreamer()
        self._lock = threading.Lock()
        self._state = "prepared"
        self._media_buffers = 0
        self._media_bytes = 0
        self._basic_auth_requests_blocked = 0
        self._pause_requests_blocked = 0
        self._stopping = False
        self._pipeline = None
        self._source = None
        self._sink = None
        if not username or not password:
            raise StreamProfileUnsupported(
                "Camera stream session requires in-memory credentials."
            )

        self._username: str | None = username
        self._password: str | None = password
        self._build()

    def __repr__(self) -> str:
        return (
            "GStreamerCameraSession("
            f"profile_token={self._spec.profile_token!r}, "
            f"codec={self._spec.codec!r}, "
            f"stream_path={self._spec.stream_path!r}, "
            f"state={self._state!r}, credentials=<redacted>)"
        )

    def _make(self, factory: str, name: str) -> Any:
        element = self._Gst.ElementFactory.make(factory, name)
        if element is None:
            raise StreamEngineUnavailable(
                f"Required GStreamer element unavailable: {factory}"
            )
        return element

    def _build(self) -> None:
        Gst = self._Gst
        pipeline = Gst.Pipeline.new(
            f"project-iot-camera-{self._spec.profile_token}"
        )
        if pipeline is None:
            raise StreamEngineUnavailable(
                "GStreamer camera pipeline could not be created."
            )

        source = self._make("rtspsrc", "source")
        queue = self._make("queue", "video-queue")
        chain_names = _VIDEO_CHAINS[self._spec.codec.upper()]
        chain = [
            self._make(factory, f"video-{index}")
            for index, factory in enumerate(chain_names)
        ]
        sink = self._make("appsink", "sink")

        assert self._username is not None
        assert self._password is not None

        _configure_rtspsrc(
            source,
            self._GstRtsp,
            self._spec,
            username=self._username,
            password=self._password,
        )
        _configure_queue(queue)
        _configure_appsink(sink, emit_signals=True)

        for element in [source, queue, *chain, sink]:
            pipeline.add(element)

        previous = queue
        for element in [*chain, sink]:
            if not previous.link(element):
                pipeline.set_state(Gst.State.NULL)
                raise StreamEngineUnavailable(
                    "GStreamer media chain could not be linked."
                )
            previous = element

        source.connect("pad-added", self._on_pad_added)
        source.connect("before-send", self._on_before_send)
        sink.connect("new-sample", self._on_new_sample)

        self._pipeline = pipeline
        self._source = source
        self._sink = sink

    def _on_before_send(self, _source: Any, message: Any) -> bool:
        try:
            credentials = message.parse_auth_credentials(
                self._GstRtsp.RTSPHeaderField.AUTHORIZATION
            ) or []
        except Exception:
            credentials = []

        for credential in credentials:
            if credential.scheme == self._GstRtsp.RTSPAuthMethod.BASIC:
                with self._lock:
                    self._basic_auth_requests_blocked += 1
                return False

        if self._stopping:
            try:
                result, method, _uri, _version = message.parse_request()
                if (
                    result == self._GstRtsp.RTSPResult.OK
                    and method == self._GstRtsp.RTSPMethod.PAUSE
                ):
                    with self._lock:
                        self._pause_requests_blocked += 1
                    return False
            except Exception:
                pass

        return True

    def _on_pad_added(self, _source: Any, pad: Any) -> None:
        caps = pad.get_current_caps() or pad.query_caps(None)
        if caps is None or caps.get_size() < 1:
            return

        structure = caps.get_structure(0)
        media = structure.get_string("media")
        encoding = structure.get_string("encoding-name")

        if media != "video":
            return
        if not encoding:
            return
        if encoding.upper() != self._spec.codec.upper():
            aliases = {
                ("H265", "HEVC"),
                ("HEVC", "H265"),
                ("JPEG", "MJPEG"),
                ("MJPEG", "JPEG"),
            }
            if (
                self._spec.codec.upper(),
                encoding.upper(),
            ) not in aliases:
                return

        queue = self._pipeline.get_by_name("video-queue")
        sink_pad = queue.get_static_pad("sink")
        if sink_pad.is_linked():
            return
        pad.link(sink_pad)

    def _on_new_sample(self, sink: Any) -> Any:
        sample = sink.emit("pull-sample")
        if sample is None:
            return self._Gst.FlowReturn.EOS

        buffer = sample.get_buffer()
        with self._lock:
            self._media_buffers += 1
            if buffer is not None:
                self._media_bytes += int(buffer.get_size())

        return self._Gst.FlowReturn.OK

    def start(self) -> None:
        if self._pipeline is None:
            raise StreamEngineUnavailable("Camera pipeline is not prepared.")
        if self._state == "playing":
            return
        if self._state in {"stopped", "closed"}:
            raise StreamEngineUnavailable(
                "Camera stream sessions are one-shot after credentials are cleared."
            )
        if self._username is None or self._password is None:
            raise StreamEngineUnavailable(
                "Camera stream session credentials are no longer available."
            )
        self._stopping = False
        result = self._pipeline.set_state(self._Gst.State.PLAYING)
        if result == self._Gst.StateChangeReturn.FAILURE:
            self.stop()
            raise StreamEngineUnavailable(
                "Camera GStreamer pipeline failed to enter PLAYING."
            )
        self._state = "playing"

    def stop(self) -> None:
        self._stopping = True
        if self._pipeline is not None:
            self._pipeline.set_state(self._Gst.State.NULL)

        if self._source is not None:
            try:
                self._source.set_property("user-id", None)
                self._source.set_property("user-pw", None)
            except Exception:
                pass

        self._username = None
        self._password = None
        if self._state != "closed":
            self._state = "stopped"

    def close(self) -> None:
        self.stop()
        self._pipeline = None
        self._source = None
        self._sink = None
        self._state = "closed"

    def snapshot(self) -> CameraSessionSnapshot:
        with self._lock:
            buffers = self._media_buffers
            media_bytes = self._media_bytes

        return CameraSessionSnapshot(
            state=self._state,
            profile_token=self._spec.profile_token,
            codec=self._spec.codec.upper(),
            stream_path=self._spec.stream_path,
            stream_port=self._spec.stream_port,
            latency_ms=self._spec.latency_ms,
            tcp_only=True,
            media_buffers_received=buffers,
            media_bytes_received=media_bytes,
            basic_auth_requests_blocked=self._basic_auth_requests_blocked,
            pause_requests_blocked=self._pause_requests_blocked,
            credentials_configured=bool(
                self._username is not None
                and self._password is not None
            ),
        )
