from typing import TypedDict

class DeviceInfo(TypedDict, total=False):
    identifiers: set[tuple[str, str]]
    name: str
    manufacturer: str
    configuration_url: str
