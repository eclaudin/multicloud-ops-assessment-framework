from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from multicloud_assessment.schema import make_error, make_record


def normalize_scope(scope: str) -> str:
    if scope.startswith(("projects/", "folders/", "organizations/")):
        return scope
    return f"projects/{scope}"


def new_asset_client() -> Any:
    try:
        from google.cloud import asset_v1
    except ImportError as error:
        raise RuntimeError("Install GCP dependencies with `pip install '.[gcp]'`.") from error
    return asset_v1.AssetServiceClient()


def iter_assets(
    client: Any,
    scope: str,
    content_type: Any = None,
    source: str = "CloudAssetInventory:ListAssets",
) -> Iterator[tuple[Any | None, dict[str, Any] | None]]:
    try:
        from google.cloud import asset_v1

        selected_content_type = content_type or asset_v1.ContentType.RESOURCE
        request = {
            "parent": normalize_scope(scope),
            "content_type": selected_content_type,
            "page_size": 1000,
        }
        for asset in client.list_assets(request=request):
            yield asset, None
    except Exception as error:
        yield None, make_error(
            provider="gcp",
            scope=scope,
            operation=source,
            error=error,
        )


def asset_data(asset: Any) -> dict[str, Any]:
    data = getattr(getattr(asset, "resource", None), "data", None)
    if isinstance(data, dict):
        return data
    try:
        from google.protobuf.json_format import MessageToDict
    except ImportError as error:
        raise RuntimeError(
            "Install GCP dependencies with `pip install '.[gcp]'`."
        ) from error
    if data is None:
        return {}
    return MessageToDict(data)


def asset_tags(data: dict[str, Any]) -> dict[str, str]:
    labels = data.get("labels") or {}
    if not isinstance(labels, dict):
        return {}
    return {str(key): str(value) for key, value in labels.items()}


def inventory_record(scope: str, asset: Any) -> dict[str, Any]:
    data = asset_data(asset)
    resource = getattr(asset, "resource", None)
    resource_name = getattr(resource, "name", None) or getattr(asset, "name", None)
    evidence: dict[str, Any] = {}
    for key in (
        "machineType",
        "status",
        "state",
        "diskSizeGb",
        "diskType",
        "engine",
        "databaseVersion",
        "version",
        "nodeCount",
        "location",
        "selfLink",
    ):
        if key in data:
            evidence[key] = data[key]
    asset_type = str(getattr(asset, "asset_type", "") or "").lower()
    if "compute.googleapis.com/instance" in asset_type:
        network_tags = data.get("tags") or {}
        evidence["network_interfaces"] = [
            {
                "network_ip": network.get("networkIP"),
                "external_ips": [
                    access.get("natIP")
                    for access in network.get("accessConfigs", [])
                    if access.get("natIP")
                ],
            }
            for network in (data.get("networkInterfaces") or [])
        ]
        evidence["network_tags"] = network_tags.get("items", [])
        evidence["os_images"] = [
            license_name
            for disk in (data.get("disks") or [])
            for license_name in disk.get("licenses", [])
        ]
    if "compute.googleapis.com/firewall" in asset_type:
        evidence["firewall"] = {
            key: data.get(key)
            for key in (
                "direction",
                "sourceRanges",
                "targetTags",
                "allowed",
                "denied",
                "disabled",
                "priority",
            )
            if key in data
        }
    if "sqladmin.googleapis.com/instance" in asset_type:
        settings = data.get("settings") or {}
        backup_configuration = settings.get("backupConfiguration") or {}
        evidence["backup_configuration"] = {
            key: backup_configuration.get(key)
            for key in (
                "enabled",
                "startTime",
                "pointInTimeRecoveryEnabled",
                "transactionLogRetentionDays",
                "backupRetentionSettings",
            )
            if key in backup_configuration
        }
    if "storage.googleapis.com/bucket" in asset_type:
        iam_configuration = data.get("iamConfiguration") or {}
        evidence["bucket_governance"] = {
            "uniform_bucket_level_access": (
                iam_configuration.get("uniformBucketLevelAccess") or {}
            ).get("enabled"),
            "public_access_prevention": iam_configuration.get(
                "publicAccessPrevention"
            ),
            "retention_policy": data.get("retentionPolicy"),
            "versioning_enabled": (data.get("versioning") or {}).get("enabled"),
        }
    if "secretmanager.googleapis.com/secret" in asset_type:
        evidence["rotation"] = data.get("rotation")
    if "container.googleapis.com/cluster" in asset_type:
        evidence["cluster"] = {
            key: data.get(key)
            for key in (
                "currentMasterVersion",
                "currentNodeVersion",
                "initialNodeCount",
                "nodeConfig",
                "status",
            )
            if key in data
        }
    return make_record(
        provider="gcp",
        scope=scope,
        record_type="asset",
        source="CloudAssetInventory:ListAssets",
        resource={
            "id": resource_name,
            "name": data.get("name") or data.get("displayName"),
            "type": getattr(asset, "asset_type", None),
            "region": getattr(resource, "location", None),
            "state": data.get("status") or data.get("state"),
            "created_at": data.get("creationTimestamp") or data.get("createTime"),
            "tags": asset_tags(data),
        },
        evidence=evidence,
    )


def iam_policy_record(scope: str, asset: Any) -> dict[str, Any]:
    policy = getattr(asset, "iam_policy", None)
    if isinstance(policy, dict):
        policy_data = policy
    elif policy is None:
        policy_data = {}
    else:
        try:
            from google.protobuf.json_format import MessageToDict
        except ImportError as error:
            raise RuntimeError(
                "Install GCP dependencies with `pip install '.[gcp]'`."
            ) from error
        policy_data = MessageToDict(policy)
    return make_record(
        provider="gcp",
        scope=scope,
        record_type="iam_policy",
        source="CloudAssetInventory:ListIamPolicies",
        resource={
            "id": getattr(asset, "name", None),
            "type": getattr(asset, "asset_type", None),
        },
        evidence={
            "bindings": policy_data.get("bindings", []),
            "etag": policy_data.get("etag"),
            "version": policy_data.get("version"),
        },
    )


def backup_fields(data: dict[str, Any]) -> dict[str, Any]:
    aliases = {
        "backupPlan": "plan",
        "backupPlanAssociation": "association",
        "backupPlanId": "plan_id",
        "backupVault": "vault",
        "backupVaultId": "vault_id",
        "backupRules": "backup_rules",
        "backupType": "backup_type",
        "createTime": "created_at",
        "creationTimestamp": "created_at",
        "deletionProtection": "deletion_protection",
        "diskSizeGb": "disk_size_gb",
        "endTime": "completed_at",
        "enforcedRetentionEndTime": "enforced_retention_end_time",
        "expirationTime": "expiration_time",
        "expireTime": "expiration_time",
        "lifecycleState": "lifecycle_state",
        "location": "location",
        "name": "name",
        "retentionDays": "retention_days",
        "retentionPolicy": "retention_policy",
        "retentionSettings": "retention_settings",
        "sourceDisk": "source_resource_id",
        "sourceDiskId": "source_disk_id",
        "sourceInstance": "source_instance",
        "sourceResource": "source_resource",
        "startTime": "started_at",
        "status": "status",
        "storageBytes": "backup_size_bytes",
        "type": "backup_type",
    }
    result = {
        normalized: data[source]
        for source, normalized in aliases.items()
        if source in data
    }
    source_disk = result.get("source_resource_id")
    if isinstance(source_disk, str):
        result["source_resource_id"] = source_disk.replace(
            "https://www.googleapis.com/compute/v1/",
            "//compute.googleapis.com/",
        )
    return result
