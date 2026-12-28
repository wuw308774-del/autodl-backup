from dataclasses import dataclass

from .detector import cgroup_limits, effective_cpu
from .scanner import Inventory


@dataclass(frozen=True)
class Plan:
    mode: str
    files: int
    bytes: int
    small_files: int
    parallel: int
    load: int


def make_plan(inventory: Inventory) -> Plan:
    quota, memory = cgroup_limits()
    cpu = min(effective_cpu(), quota) if quota is not None else effective_cpu()
    if memory is None or cpu <= 1 or memory <= 2 * 1024**3:
        load = 4
    else:
        load = 8
    return Plan(
        "direct",
        len(inventory.files),
        inventory.bytes,
        inventory.sizes.get("小于 1 MiB", 0),
        2,
        load,
    )
