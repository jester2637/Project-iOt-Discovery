from collections import Counter

from iot_discovery.persistence import SQLiteStore
from iot_discovery.registry import DeviceRegistry

store = SQLiteStore("data/iot_discovery.db")
registry = DeviceRegistry(store=store)
devices = registry._devices.values()
counts = Counter(item.category for item in devices)
print("CATEGORY_COUNTS")
for category, count in counts.most_common():
    print(f"{category}: {count}")
print("\nCLASSIFIED_SAMPLES")
for item in sorted(devices, key=lambda d: (d.category, d.display_name.lower())):
    if item.category == "unknown":
        continue
    evidence = ", ".join(item.category_evidence)
    print(f"{item.category:12} {item.category_confidence:.2f} {item.display_name} | {item.vendor or '-'} | {evidence}")
