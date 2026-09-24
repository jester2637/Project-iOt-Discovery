from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import DeviceRegistry

registry = DeviceRegistry(store=SQLiteStore("data/iot_discovery.db"))
unknowns = [d for d in registry._devices.values() if d.category == "unknown"]
print(f"UNKNOWN_COUNT={len(unknowns)}")
for d in sorted(unknowns, key=lambda x: x.display_name.lower()):
    caps = ",".join(sorted(d.capabilities)) or "-"
    services = ",".join(sorted({s.service_type for s in d.services})) or "-"
    print(f"{d.display_name} | vendor={d.vendor or '-'} | model={d.model or '-'} | type={d.device_type or '-'} | caps={caps} | services={services}")
