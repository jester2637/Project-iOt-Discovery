from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import Literal

from pydantic import BaseModel, Field

from .camera_access import build_camera_access_inventory
from .models import DeviceRecord


ProviderMaturity = Literal[
    "experimental",
    "supported",
]

LiveViewState = Literal[
    "unavailable",
    "experimental_blocked",
    "supported",
]


class VendorCloudProviderStatus(BaseModel):
    provider_id: str
    title: str
    access_kind: Literal["vendor_cloud"] = "vendor_cloud"
    maturity: ProviderMaturity

    dependency_name: str | None = None
    dependency_present: bool = False
    dependency_version: str | None = None

    candidate_inventory_implemented: bool = True
    provider_auth_implemented: bool = False
    provider_account_inventory_implemented: bool = False

    live_view_state: LiveViewState = "unavailable"
    live_view_implemented: bool = False
    live_view_validated: bool = False
    execution_surface_exposed: bool = False

    control_supported: bool = False
    raw_media_exposed: bool = False

    notes: list[str] = Field(default_factory=list)


class VendorCloudDeviceCandidate(BaseModel):
    device_id: str
    name: str
    vendor: str | None = None
    model: str | None = None
    area: str | None = None

    provider_id: str
    protocol: str

    credentials_required: bool | None = None
    provider_maturity: ProviderMaturity
    live_view_state: LiveViewState

    local_standard_advertised: bool = False
    live_feed_candidate: bool = False

    authentication_performed: bool = False
    live_view_performed: bool = False
    control_supported: bool = False


class VendorCloudInventory(BaseModel):
    provider_count: int
    candidate_count: int

    providers: list[VendorCloudProviderStatus] = Field(
        default_factory=list
    )

    devices: list[VendorCloudDeviceCandidate] = Field(
        default_factory=list
    )

    read_only: bool = True

    provider_authentication_performed: bool = False
    live_view_performed: bool = False
    raw_media_exposed: bool = False
    control_supported: bool = False
    device_mutation_performed: bool = False


def _dependency_state(
    package_name: str,
) -> tuple[bool, str | None]:
    try:
        installed = version(package_name)
    except PackageNotFoundError:
        return False, None

    return True, installed


def _blink_provider() -> VendorCloudProviderStatus:
    dependency_present, dependency_version = (
        _dependency_state("blinkpy")
    )

    return VendorCloudProviderStatus(
        provider_id="blink",
        title="Blink",
        maturity="experimental",
        dependency_name="blinkpy",
        dependency_present=dependency_present,
        dependency_version=dependency_version,
        candidate_inventory_implemented=True,
        provider_auth_implemented=False,
        provider_account_inventory_implemented=False,
        live_view_state="experimental_blocked",
        live_view_implemented=False,
        live_view_validated=False,
        execution_surface_exposed=False,
        control_supported=False,
        raw_media_exposed=False,
        notes=[
            (
                "Blink device identification and vendor-cloud "
                "candidate discovery are supported."
            ),
            (
                "Blink account authentication is not exposed "
                "through Project iOt."
            ),
            (
                "Blink Live View remains experimental and has "
                "no production execution surface."
            ),
            (
                "Generic RTSP/ONVIF execution is not inferred "
                "for Blink vendor-cloud devices."
            ),
        ],
    )


def vendor_cloud_provider_catalog(
) -> list[VendorCloudProviderStatus]:
    return [
        _blink_provider(),
    ]


def build_vendor_cloud_inventory(
    devices: list[DeviceRecord],
) -> VendorCloudInventory:
    provider_list = vendor_cloud_provider_catalog()

    providers = {
        provider.provider_id: provider
        for provider in provider_list
    }

    camera_access = build_camera_access_inventory(
        devices
    )

    candidates: list[VendorCloudDeviceCandidate] = []

    for camera in camera_access.cameras:
        for path in camera.access_paths:
            if path.access_kind != "vendor_cloud":
                continue

            provider_id = str(
                path.provider or ""
            ).strip()

            if not provider_id:
                continue

            provider = providers.get(provider_id)

            if provider is None:
                continue

            candidates.append(
                VendorCloudDeviceCandidate(
                    device_id=camera.device_id,
                    name=camera.name,
                    vendor=camera.vendor,
                    model=camera.model,
                    area=camera.area,
                    provider_id=provider_id,
                    protocol=path.protocol,
                    credentials_required=(
                        path.credentials_required
                    ),
                    provider_maturity=provider.maturity,
                    live_view_state=(
                        provider.live_view_state
                    ),
                    local_standard_advertised=(
                        camera.local_standard_advertised
                    ),
                    live_feed_candidate=(
                        camera.live_feed_candidate
                    ),
                )
            )

    candidates.sort(
        key=lambda item: (
            item.provider_id,
            item.name.lower(),
            item.device_id,
        )
    )

    return VendorCloudInventory(
        provider_count=len(provider_list),
        candidate_count=len(candidates),
        providers=provider_list,
        devices=candidates,
    )
