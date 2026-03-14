"""Capital state management — immutable state with pure transitions."""

from p500.capital.manager import (
    allocate,
    create_initial,
    deploy,
    get_deployment_pct,
    get_reserve_pct,
    realize_pnl,
    recall_from_trader,
)
from p500.capital.state import (
    AllocationExceeded,
    CapitalState,
    DeploymentCapExceeded,
    InsufficientReserve,
)

__all__ = [
    "AllocationExceeded",
    "CapitalState",
    "DeploymentCapExceeded",
    "InsufficientReserve",
    "allocate",
    "create_initial",
    "deploy",
    "get_deployment_pct",
    "get_reserve_pct",
    "realize_pnl",
    "recall_from_trader",
]
