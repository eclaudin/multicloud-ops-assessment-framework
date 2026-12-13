from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .azure_common import INVENTORY_QUERY, inventory_record, new_client, query_rows


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del region, profile, period_days
    client = new_client()
    for row, error in query_rows(
        client,
        scope or "",
        INVENTORY_QUERY,
        "ResourceGraph:Inventory",
    ):
        if error:
            yield error
        elif row is not None:
            yield inventory_record(scope or "", row)
