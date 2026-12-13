from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .oci_common import inventory_record, new_config, region_configs, search_resources


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del period_days
    import oci

    config = new_config(profile, None)
    tenancy = scope or config["tenancy"]
    if tenancy != config["tenancy"]:
        raise ValueError("--scope must match the tenancy OCID in the OCI config profile.")
    for _, regional_config, region_error in region_configs(config, region, tenancy):
        if region_error:
            yield region_error
            continue
        client = oci.resource_search.ResourceSearchClient(regional_config)
        for item, error in search_resources(client, tenancy):
            if error:
                yield error
            elif item is not None:
                yield inventory_record(tenancy, item)
