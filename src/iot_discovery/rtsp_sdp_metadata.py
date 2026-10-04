from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import secrets
from typing import Literal
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from pydantic import BaseModel, Field

from .camera_access_verification import _local_ip_addresses
from .camera_credentials import (
    CameraCredentialsNotConfigured,
    CameraCredentialMaterial,
    camera_credentials,
)
from .models import DeviceRecord
from .onvif_media_metadata import (
    ONVIFMediaMetadata,
    discover_onvif_media_metadata,
)


RTSPDescribeStatus = Literal[
    "available",
    "credentials_not_configured",
    "media_metadata_unavailable",
    "no_rtsp_profiles",
    "unsupported_secure_stream",
    "unsupported_auth_scheme",
    "authentication_failed",
    "unreachable",
    "invalid_response",
    "unsafe_endpoint",
]


class SDPTrack(BaseModel):
    media: str
    port: int | None = None
    transport: str | None = None
    payload_types: list[int] = Field(default_factory=list)
    codec: str | None = None
    clock_rate: int | None = None
    channels: int | None = None
    control_path: str | None = None
    control_query_parameter_names: list[str] = Field(default_factory=list)
    control_target_bound: bool = True
    fmtp_parameter_names: list[str] = Field(default_factory=list)


class RTSPProfileDescription(BaseModel):
    profile_token: str
    profile_name: str | None = None
    status: RTSPDescribeStatus
    stream_path: str | None = None
    stream_port: int | None = None
    content_type: str | None = None
    session_name: str | None = None
    session_control_path: str | None = None
    session_control_query_parameter_names: list[str] = Field(default_factory=list)
    tracks: list[SDPTrack] = Field(default_factory=list)
    rtsp_credentials_used: bool = False
    digest_auth_used: bool = False
    username_transmitted_in_digest: bool = False
    raw_authorization_header_exposed: bool = False
    raw_sdp_exposed: bool = False
    setup_performed: bool = False
    play_performed: bool = False
    media_packets_received: bool = False
    stream_fetch_performed: bool = False
    error_type: str | None = None


class RTSPSDPMetadata(BaseModel):
    device_id: str
    name: str
    status: RTSPDescribeStatus
    profiles: list[RTSPProfileDescription] = Field(default_factory=list)
    onvif_credentials_used: bool = False
    rtsp_credentials_used: bool = False
    raw_credential_values_exposed: bool = False
    raw_authorization_header_exposed: bool = False
    raw_sdp_exposed: bool = False
    rtsp_setup_performed: bool = False
    rtsp_play_performed: bool = False
    media_packets_received: bool = False
    stream_fetch_performed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False
    error_type: str | None = None


_RTSP_STATUS_RE = re.compile(
    r"^RTSP/(?:1\.0|2\.0)\s+(\d{3})\b",
    re.IGNORECASE,
)
_MAX_RTSP_HEADER_BYTES = 16 * 1024
_MAX_SDP_BYTES = 256 * 1024
_SUPPORTED_DIGEST_ALGORITHMS = {
    "MD5": "md5",
    "MD5-SESS": "md5",
    "SHA-256": "sha256",
    "SHA-256-SESS": "sha256",
}


class _UnsupportedAuthScheme(RuntimeError):
    pass


class _AuthenticationFailed(RuntimeError):
    pass


class _UnsafeRTSPEndpoint(RuntimeError):
    pass


class _UnsupportedSecureStream(RuntimeError):
    pass


def _header_block(payload: bytes) -> tuple[str, dict[str, list[str]]]:
    text = payload.decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    status_line = lines[0].strip() if lines else ""
    headers: dict[str, list[str]] = {}
    for line in lines[1:]:
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        headers.setdefault(key.strip().lower(), []).append(value.strip())
    return status_line, headers


async def _read_rtsp_headers(
    reader: asyncio.StreamReader,
    timeout: float,
) -> bytes:
    payload = await asyncio.wait_for(
        reader.readuntil(b"\r\n\r\n"),
        timeout=timeout,
    )
    if len(payload) > _MAX_RTSP_HEADER_BYTES:
        raise ValueError("RTSP response headers exceed metadata limit.")
    return payload


async def _read_rtsp_body(
    reader: asyncio.StreamReader,
    headers: dict[str, list[str]],
    timeout: float,
) -> bytes:
    values = headers.get("content-length", [])
    if len(values) != 1:
        raise ValueError("RTSP DESCRIBE response must include one Content-Length.")

    try:
        length = int(values[0])
    except ValueError as exc:
        raise ValueError("RTSP Content-Length is invalid.") from exc

    if length < 0 or length > _MAX_SDP_BYTES:
        raise ValueError("RTSP SDP body exceeds metadata limit.")

    return await asyncio.wait_for(
        reader.readexactly(length),
        timeout=timeout,
    )


def _parse_auth_parameters(value: str) -> dict[str, str]:
    params: dict[str, str] = {}
    current = []
    quoted = False
    escaped = False
    parts: list[str] = []

    for char in value:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\" and quoted:
            escaped = True
            current.append(char)
            continue
        if char == '"':
            quoted = not quoted
            current.append(char)
            continue
        if char == "," and not quoted:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)

    if current:
        parts.append("".join(current).strip())

    for part in parts:
        if "=" not in part:
            continue
        key, raw = part.split("=", 1)
        key = key.strip().lower()
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] == '"':
            raw = raw[1:-1]
            raw = raw.replace("\\\"", '"').replace("\\\\", "\\")
        params[key] = raw
    return params


def _digest_challenge(
    headers: dict[str, list[str]],
) -> dict[str, str]:
    challenges = headers.get("www-authenticate", [])
    for challenge in challenges:
        if challenge.lower().startswith("digest "):
            params = _parse_auth_parameters(challenge[7:].strip())
            if not params.get("realm") or not params.get("nonce"):
                raise ValueError("RTSP Digest challenge is incomplete.")
            return params

    if any(value.lower().startswith("basic ") for value in challenges):
        raise _UnsupportedAuthScheme(
            "RTSP Basic authentication is not permitted by v31."
        )

    raise _UnsupportedAuthScheme(
        "RTSP server did not offer a supported Digest authentication scheme."
    )


def _digest_hash(algorithm: str, value: str) -> str:
    normalized = algorithm.upper()
    name = _SUPPORTED_DIGEST_ALGORITHMS.get(normalized)
    if name is None:
        raise _UnsupportedAuthScheme(
            f"RTSP Digest algorithm is not supported: {algorithm}"
        )
    return hashlib.new(name, value.encode("utf-8")).hexdigest()


def _quote_digest(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _digest_authorization(
    credentials: CameraCredentialMaterial,
    *,
    method: str,
    request_uri: str,
    challenge: dict[str, str],
) -> str:
    realm = challenge["realm"]
    nonce = challenge["nonce"]
    algorithm = challenge.get("algorithm", "MD5")
    normalized_algorithm = algorithm.upper()
    if normalized_algorithm not in _SUPPORTED_DIGEST_ALGORITHMS:
        raise _UnsupportedAuthScheme(
            f"RTSP Digest algorithm is not supported: {algorithm}"
        )

    qop_options = {
        value.strip().lower()
        for value in challenge.get("qop", "").split(",")
        if value.strip()
    }
    qop = "auth" if "auth" in qop_options else None
    if qop_options and qop is None:
        raise _UnsupportedAuthScheme(
            "RTSP Digest challenge does not permit qop=auth."
        )

    cnonce = secrets.token_hex(12)
    nc = "00000001"

    ha1 = _digest_hash(
        algorithm,
        f"{credentials.username}:{realm}:{credentials.password}",
    )
    if normalized_algorithm.endswith("-SESS"):
        ha1 = _digest_hash(
            algorithm,
            f"{ha1}:{nonce}:{cnonce}",
        )

    ha2 = _digest_hash(
        algorithm,
        f"{method}:{request_uri}",
    )

    if qop:
        response = _digest_hash(
            algorithm,
            f"{ha1}:{nonce}:{nc}:{cnonce}:{qop}:{ha2}",
        )
    else:
        response = _digest_hash(
            algorithm,
            f"{ha1}:{nonce}:{ha2}",
        )

    fields = [
        f'username="{_quote_digest(credentials.username)}"',
        f'realm="{_quote_digest(realm)}"',
        f'nonce="{_quote_digest(nonce)}"',
        f'uri="{_quote_digest(request_uri)}"',
        f'response="{response}"',
        f"algorithm={algorithm}",
    ]

    opaque = challenge.get("opaque")
    if opaque:
        fields.append(f'opaque="{_quote_digest(opaque)}"')

    if qop:
        fields.extend([
            f"qop={qop}",
            f"nc={nc}",
            f'cnonce="{cnonce}"',
        ])

    return "Digest " + ", ".join(fields)


def _bound_rtsp_uri(
    raw_uri: str,
    *,
    registry_ips: set[str],
) -> tuple[str, str, int, str]:
    parsed = urlsplit(raw_uri)
    scheme = parsed.scheme.lower()

    if scheme == "rtsps":
        raise _UnsupportedSecureStream(
            "RTSPS requires certificate pinning before use."
        )
    if scheme != "rtsp":
        raise _UnsafeRTSPEndpoint("RTSP metadata target must use rtsp://.")

    hostname = parsed.hostname
    if not hostname:
        raise _UnsafeRTSPEndpoint("RTSP metadata target has no host.")

    try:
        normalized_host = str(ipaddress.ip_address(hostname))
    except ValueError as exc:
        raise _UnsafeRTSPEndpoint(
            "RTSP metadata target must use a registry-bound IP literal."
        ) from exc

    if normalized_host not in registry_ips:
        raise _UnsafeRTSPEndpoint(
            "RTSP metadata target does not match camera registry IP."
        )

    port = parsed.port or 554
    if port < 1 or port > 65535:
        raise _UnsafeRTSPEndpoint("RTSP metadata target has an invalid port.")

    if parsed.username or parsed.password:
        raise _UnsafeRTSPEndpoint(
            "RTSP metadata target must not contain embedded credentials."
        )

    path = parsed.path or "/"
    query = parsed.query
    safe_uri = urlunsplit(
        (
            "rtsp",
            f"{normalized_host}:{port}",
            path,
            query,
            "",
        )
    )
    return safe_uri, normalized_host, port, path


def _rtsp_request(
    method: str,
    uri: str,
    *,
    cseq: int,
    authorization: str | None = None,
) -> bytes:
    lines = [
        f"{method} {uri} RTSP/1.0",
        f"CSeq: {cseq}",
        "Accept: application/sdp",
        "User-Agent: Project-iOt-Discovery",
        "Connection: close",
    ]
    if authorization:
        lines.append(f"Authorization: {authorization}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8")


async def _send_describe(
    uri: str,
    host: str,
    port: int,
    *,
    timeout: float,
    authorization: str | None = None,
    cseq: int = 1,
) -> tuple[int, dict[str, list[str]], bytes]:
    writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port),
            timeout=timeout,
        )
        writer.write(
            _rtsp_request(
                "DESCRIBE",
                uri,
                cseq=cseq,
                authorization=authorization,
            )
        )
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        header_payload = await _read_rtsp_headers(reader, timeout)
        status_line, headers = _header_block(header_payload)
        match = _RTSP_STATUS_RE.match(status_line)
        if match is None:
            raise ValueError("RTSP response has an invalid status line.")

        status_code = int(match.group(1))

        if 300 <= status_code < 400:
            raise _UnsafeRTSPEndpoint(
                "RTSP redirects are not followed by v31."
            )

        body = b""
        if status_code != 401:
            body = await _read_rtsp_body(reader, headers, timeout)

        return status_code, headers, body
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass


def _sanitize_control_reference(
    raw: str,
    *,
    registry_ips: set[str],
) -> tuple[str | None, list[str], bool]:
    value = raw.strip()
    if not value:
        return None, [], True

    if value == "*":
        return "*", [], True

    parsed = urlsplit(value)
    query_names = sorted({
        key
        for key, _value in parse_qsl(parsed.query, keep_blank_values=True)
        if key
    })

    if parsed.scheme:
        if parsed.scheme.lower() not in {"rtsp", "rtsps"}:
            return None, query_names, False
        hostname = parsed.hostname
        if not hostname:
            return None, query_names, False
        try:
            normalized_host = str(ipaddress.ip_address(hostname))
        except ValueError:
            return None, query_names, False
        if normalized_host not in registry_ips:
            return None, query_names, False
        return parsed.path or "/", query_names, True

    return parsed.path or value.split("?", 1)[0], query_names, True


def _parse_fmtp_parameter_names(raw: str) -> list[str]:
    names: set[str] = set()
    for part in raw.split(";"):
        item = part.strip()
        if not item:
            continue
        name = item.split("=", 1)[0].strip()
        if name:
            names.add(name)
    return sorted(names)


def _parse_sdp(
    payload: bytes,
    *,
    registry_ips: set[str],
) -> tuple[str | None, str | None, list[str], list[SDPTrack]]:
    text = payload.decode("utf-8", errors="replace")
    lines = [
        line.strip()
        for line in text.replace("\r\n", "\n").split("\n")
        if line.strip()
    ]

    if not any(line == "v=0" for line in lines):
        raise ValueError("RTSP DESCRIBE body is not recognized as SDP.")

    session_name: str | None = None
    session_control: str | None = None
    session_query_names: list[str] = []
    tracks: list[SDPTrack] = []
    track_rtpmap: list[dict[int, tuple[str, int | None, int | None]]] = []
    track_fmtp: list[dict[int, list[str]]] = []
    current: SDPTrack | None = None
    current_index: int | None = None

    for line in lines:
        if line.startswith("s=") and session_name is None:
            session_name = line[2:].strip() or None
            continue

        if line.startswith("m="):
            parts = line[2:].split()
            if len(parts) < 3:
                continue
            try:
                port = int(parts[1].split("/", 1)[0])
            except ValueError:
                port = None
            payload_types: list[int] = []
            for value in parts[3:]:
                try:
                    payload_types.append(int(value))
                except ValueError:
                    continue
            current = SDPTrack(
                media=parts[0],
                port=port,
                transport=parts[2],
                payload_types=payload_types,
            )
            tracks.append(current)
            track_rtpmap.append({})
            track_fmtp.append({})
            current_index = len(tracks) - 1
            continue

        if line.startswith("a=control:"):
            raw_control = line.split(":", 1)[1]
            path, query_names, bound = _sanitize_control_reference(
                raw_control,
                registry_ips=registry_ips,
            )
            if current is None:
                session_control = path
                session_query_names = query_names
            else:
                current.control_path = path
                current.control_query_parameter_names = query_names
                current.control_target_bound = bound
            continue

        if line.startswith("a=rtpmap:"):
            raw = line[len("a=rtpmap:"):]
            if " " not in raw:
                continue
            pt_raw, encoding_raw = raw.split(" ", 1)
            try:
                pt = int(pt_raw)
            except ValueError:
                continue
            parts = encoding_raw.strip().split("/")
            codec = parts[0].strip() or None
            clock = None
            channels = None
            if len(parts) > 1:
                try:
                    clock = int(parts[1])
                except ValueError:
                    clock = None
            if len(parts) > 2:
                try:
                    channels = int(parts[2])
                except ValueError:
                    channels = None
            if current_index is not None:
                track_rtpmap[current_index][pt] = (
                    codec or "",
                    clock,
                    channels,
                )
            continue

        if line.startswith("a=fmtp:"):
            raw = line[len("a=fmtp:"):]
            if " " not in raw:
                continue
            pt_raw, params = raw.split(" ", 1)
            try:
                pt = int(pt_raw)
            except ValueError:
                continue
            if current_index is not None:
                track_fmtp[current_index][pt] = (
                    _parse_fmtp_parameter_names(params)
                )

    for index, track in enumerate(tracks):
        mapping = track_rtpmap[index]
        selected = next(
            (
                payload
                for payload in track.payload_types
                if payload in mapping
            ),
            None,
        )
        if selected is not None:
            codec, clock, channels = mapping[selected]
            track.codec = codec or None
            track.clock_rate = clock
            track.channels = channels
            track.fmtp_parameter_names = (
                track_fmtp[index].get(selected, [])
            )

    return (
        session_name,
        session_control,
        session_query_names,
        tracks,
    )


async def _describe_profile(
    *,
    profile_token: str,
    profile_name: str | None,
    stream_uri: str,
    registry_ips: set[str],
    credentials: CameraCredentialMaterial,
    timeout: float,
) -> RTSPProfileDescription:
    try:
        uri, host, port, path = _bound_rtsp_uri(
            stream_uri,
            registry_ips=registry_ips,
        )
    except _UnsupportedSecureStream as exc:
        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="unsupported_secure_stream",
            error_type=type(exc).__name__,
        )
    except _UnsafeRTSPEndpoint as exc:
        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="unsafe_endpoint",
            error_type=type(exc).__name__,
        )

    try:
        status_code, headers, body = await _send_describe(
            uri,
            host,
            port,
            timeout=timeout,
            cseq=1,
        )

        credentials_used = False
        digest_used = False

        if status_code == 401:
            challenge = _digest_challenge(headers)
            authorization = _digest_authorization(
                credentials,
                method="DESCRIBE",
                request_uri=uri,
                challenge=challenge,
            )
            credentials_used = True
            digest_used = True
            status_code, headers, body = await _send_describe(
                uri,
                host,
                port,
                timeout=timeout,
                authorization=authorization,
                cseq=2,
            )

        if status_code == 401:
            raise _AuthenticationFailed(
                "RTSP Digest authentication failed."
            )
        if status_code != 200:
            raise ValueError(
                f"RTSP DESCRIBE returned status {status_code}."
            )

        content_type_values = headers.get("content-type", [])
        content_type = content_type_values[0] if content_type_values else None
        if content_type and "application/sdp" not in content_type.lower():
            raise ValueError(
                "RTSP DESCRIBE response is not application/sdp."
            )

        (
            session_name,
            session_control,
            session_query_names,
            tracks,
        ) = _parse_sdp(
            body,
            registry_ips=registry_ips,
        )

        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="available",
            stream_path=path,
            stream_port=port,
            content_type=content_type,
            session_name=session_name,
            session_control_path=session_control,
            session_control_query_parameter_names=session_query_names,
            tracks=tracks,
            rtsp_credentials_used=credentials_used,
            digest_auth_used=digest_used,
            username_transmitted_in_digest=credentials_used,
        )
    except _UnsupportedAuthScheme as exc:
        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="unsupported_auth_scheme",
            stream_path=path,
            stream_port=port,
            error_type=type(exc).__name__,
        )
    except _AuthenticationFailed as exc:
        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="authentication_failed",
            stream_path=path,
            stream_port=port,
            rtsp_credentials_used=True,
            digest_auth_used=True,
            username_transmitted_in_digest=True,
            error_type=type(exc).__name__,
        )
    except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as exc:
        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="unreachable",
            stream_path=path,
            stream_port=port,
            error_type=type(exc).__name__,
        )
    except ValueError as exc:
        return RTSPProfileDescription(
            profile_token=profile_token,
            profile_name=profile_name,
            status="invalid_response",
            stream_path=path,
            stream_port=port,
            error_type=type(exc).__name__,
        )


async def discover_rtsp_sdp_metadata(
    device: DeviceRecord,
    *,
    timeout: float = 3.0,
) -> RTSPSDPMetadata:
    if timeout < 0.5 or timeout > 10.0:
        raise ValueError("timeout must be between 0.5 and 10.0 seconds")

    media: ONVIFMediaMetadata = await discover_onvif_media_metadata(
        device,
        timeout=timeout,
    )

    if media.status == "credentials_not_configured":
        return RTSPSDPMetadata(
            device_id=device.id,
            name=device.display_name,
            status="credentials_not_configured",
        )

    if media.status != "available":
        return RTSPSDPMetadata(
            device_id=device.id,
            name=device.display_name,
            status="media_metadata_unavailable",
            onvif_credentials_used=media.credentials_used,
            error_type=media.error_type or media.status,
        )

    try:
        credentials = camera_credentials(device)
    except CameraCredentialsNotConfigured:
        return RTSPSDPMetadata(
            device_id=device.id,
            name=device.display_name,
            status="credentials_not_configured",
            onvif_credentials_used=media.credentials_used,
        )

    registry_ips = set(_local_ip_addresses(device))
    eligible = [
        profile
        for profile in media.profiles
        if profile.stream_uri
        and profile.stream_target_bound
        and profile.stream_scheme in {"rtsp", "rtsps"}
    ]

    if not eligible:
        return RTSPSDPMetadata(
            device_id=device.id,
            name=device.display_name,
            status="no_rtsp_profiles",
            onvif_credentials_used=media.credentials_used,
        )

    profiles: list[RTSPProfileDescription] = []
    for profile in eligible:
        assert profile.stream_uri is not None
        profiles.append(
            await _describe_profile(
                profile_token=profile.token,
                profile_name=profile.name,
                stream_uri=profile.stream_uri,
                registry_ips=registry_ips,
                credentials=credentials,
                timeout=timeout,
            )
        )

    available = any(
        profile.status == "available"
        for profile in profiles
    )
    rtsp_credentials_used = any(
        profile.rtsp_credentials_used
        for profile in profiles
    )

    if available:
        status: RTSPDescribeStatus = "available"
    elif any(
        profile.status == "unsupported_secure_stream"
        for profile in profiles
    ):
        status = "unsupported_secure_stream"
    elif any(
        profile.status == "unsupported_auth_scheme"
        for profile in profiles
    ):
        status = "unsupported_auth_scheme"
    elif any(
        profile.status == "authentication_failed"
        for profile in profiles
    ):
        status = "authentication_failed"
    elif any(
        profile.status == "unsafe_endpoint"
        for profile in profiles
    ):
        status = "unsafe_endpoint"
    elif any(
        profile.status == "unreachable"
        for profile in profiles
    ):
        status = "unreachable"
    else:
        status = "invalid_response"

    return RTSPSDPMetadata(
        device_id=device.id,
        name=device.display_name,
        status=status,
        profiles=profiles,
        onvif_credentials_used=media.credentials_used,
        rtsp_credentials_used=rtsp_credentials_used,
    )
