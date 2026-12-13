from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from multicloud_assessment.schema import make_error

from .oci_common import (
    backup_record,
    model_dict,
    new_config,
    page_items,
    region_configs,
    search_resources,
)


def _compartments(config: dict[str, Any], scope: str) -> Iterator[tuple[str, dict[str, Any] | None]]:
    import oci

    tenancy = config["tenancy"]
    yield tenancy, None
    client = oci.identity.IdentityClient(config)
    try:
        page = None
        while True:
            response = client.list_compartments(
                compartment_id=tenancy,
                compartment_id_in_subtree=True,
                access_level="ACCESSIBLE",
                page=page,
            )
            for compartment in response.data:
                if compartment.lifecycle_state == "ACTIVE":
                    yield compartment.id, None
            page = response.headers.get("opc-next-page")
            if not page:
                return
    except Exception as error:
        yield "", make_error(
            provider="oci",
            scope=scope,
            operation="Identity:ListCompartments",
            error=error,
        )


def _backup_item_record(
    scope: str,
    item: Any,
    record_type: str,
    source: str,
    resource_type: str,
) -> dict[str, Any]:
    data = model_dict(item)
    return backup_record(
        scope=scope,
        record_type=record_type,
        source=source,
        item=item,
        resource_type=resource_type,
        backup_fields={
            "source_resource_id": data.get("volume_id")
            or data.get("boot_volume_id")
            or data.get("database_id"),
            "status": data.get("lifecycle_state"),
            "backup_type": data.get("type"),
            "size_gib": data.get("size_in_gbs"),
            "created_at": data.get("time_created"),
            "expiration_time": data.get("expiration_time")
            or data.get("time_expiry_scheduled"),
            "source_type": data.get("source_type"),
            "kms_key_id": data.get("kms_key_id"),
            "is_incremental": data.get("is_incremental"),
        },
        region=data.get("region"),
    )


def collect(
    *,
    scope: str | None,
    region: str | None,
    profile: str | None,
    period_days: int,
) -> Iterator[dict[str, Any]]:
    del period_days
    import oci

    config = new_config(profile, region)
    tenancy = scope or config["tenancy"]
    if tenancy != config["tenancy"]:
        raise ValueError("--scope must match the tenancy OCID in the OCI config profile.")
    for _, regional_config, region_error in region_configs(config, region, tenancy):
        if region_error:
            yield region_error
            continue
        yield from _collect_region(regional_config, tenancy)


def _collect_region(
    config: dict[str, Any],
    tenancy: str,
) -> Iterator[dict[str, Any]]:
    search_client = oci.resource_search.ResourceSearchClient(config)
    block_client = oci.core.BlockstorageClient(config)
    database_client = oci.database.DatabaseClient(config)

    volumes: list[dict[str, Any]] = []
    for item, error in search_resources(search_client, tenancy):
        if error:
            yield error
            continue
        if item is None:
            continue
        data = model_dict(item)
        resource_type = str(data.get("resource_type") or "").lower()
        if resource_type.endswith("volume") or resource_type.endswith("bootvolume"):
            volumes.append(data)

    compartments: list[str] = []
    for compartment, error in _compartments(config, tenancy):
        if error:
            yield error
        elif compartment:
            compartments.append(compartment)

    for compartment in compartments:
        for item, error in page_items(
            client=block_client,
            method_name="list_volume_backups",
            operation="BlockStorage:ListVolumeBackups",
            scope=tenancy,
            compartment_id=compartment,
        ):
            if error:
                yield error
            elif item is not None:
                yield _backup_item_record(
                    tenancy,
                    item,
                    "recovery_point",
                    "BlockStorage:ListVolumeBackups",
                    "oci:block-volume-backup",
                )
        for item, error in page_items(
            client=block_client,
            method_name="list_boot_volume_backups",
            operation="BlockStorage:ListBootVolumeBackups",
            scope=tenancy,
            compartment_id=compartment,
        ):
            if error:
                yield error
            elif item is not None:
                yield _backup_item_record(
                    tenancy,
                    item,
                    "recovery_point",
                    "BlockStorage:ListBootVolumeBackups",
                    "oci:boot-volume-backup",
                )
        for item, error in page_items(
            client=block_client,
            method_name="list_volume_backup_policies",
            operation="BlockStorage:ListVolumeBackupPolicies",
            scope=tenancy,
            compartment_id=compartment,
        ):
            if error:
                yield error
            elif item is not None:
                data = model_dict(item)
                yield backup_record(
                    scope=tenancy,
                    record_type="backup_policy",
                    source="BlockStorage:ListVolumeBackupPolicies",
                    item=item,
                    resource_type="oci:volume-backup-policy",
                    backup_fields={
                        "schedules": data.get("schedules", []),
                        "defined_tags": data.get("defined_tags", {}),
                        "freeform_tags": data.get("freeform_tags", {}),
                    },
                    region=config.get("region"),
                )

        for asset in volumes:
            if asset.get("compartment_id") != compartment:
                continue
            try:
                assignment = block_client.get_volume_backup_policy_asset_assignment(
                    asset_id=asset["identifier"]
                ).data
                data = model_dict(assignment)
                yield backup_record(
                    scope=tenancy,
                    record_type="protection",
                    source="BlockStorage:GetVolumeBackupPolicyAssetAssignment",
                    item={
                        "id": asset.get("identifier"),
                        "display_name": asset.get("display_name"),
                        "resource_type": asset.get("resource_type"),
                        "compartment_id": asset.get("compartment_id"),
                        "region": asset.get("region"),
                        "lifecycle_state": asset.get("lifecycle_state"),
                        "freeform_tags": asset.get("freeform_tags"),
                        "defined_tags": asset.get("defined_tags"),
                    },
                    resource_type=asset.get("resource_type") or "oci:volume",
                    backup_fields={
                        "protected": bool(data.get("policy_id")),
                        "policy_id": data.get("policy_id"),
                        "asset_id": data.get("asset_id"),
                    },
                    region=asset.get("region"),
                )
            except Exception as error:
                yield make_error(
                    provider="oci",
                    scope=tenancy,
                    operation=f"BlockStorage:GetVolumeBackupPolicyAssetAssignment:{asset.get('identifier')}",
                    error=error,
                )

        for item, error in page_items(
            client=database_client,
            method_name="list_backups",
            operation="Database:ListBackups",
            scope=tenancy,
            compartment_id=compartment,
        ):
            if error:
                yield error
            elif item is not None:
                yield _backup_item_record(
                    tenancy,
                    item,
                    "recovery_point",
                    "Database:ListBackups",
                    "oci:database-backup",
                )
