from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .gcp_common import (
    iam_policy_record,
    inventory_record,
    iter_assets,
    new_asset_client,
)


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del region, profile, period_days
    client = new_asset_client()
    for asset, error in iter_assets(client, scope or ""):
        if error:
            yield error
        elif asset is not None:
            yield inventory_record(scope or "", asset)
    from google.cloud import asset_v1

    for asset, error in iter_assets(
        client,
        scope or "",
        content_type=asset_v1.ContentType.IAM_POLICY,
        source="CloudAssetInventory:ListIamPolicies",
    ):
        if error:
            yield error
        elif asset is not None:
            yield iam_policy_record(scope or "", asset)
