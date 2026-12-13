from types import SimpleNamespace

from multicloud_assessment.collectors.aws_inventory import _asset, _service_inventory
from multicloud_assessment.collectors.azure_backup import (
    _record as azure_backup_record,
    _vault_api_url,
)
from multicloud_assessment.collectors.azure_common import inventory_record
from multicloud_assessment.collectors.gcp_backup import _record as gcp_backup_record
from multicloud_assessment.collectors.gcp_common import (
    iam_policy_record,
    inventory_record as gcp_inventory_record,
)
from multicloud_assessment.collectors.oci_common import inventory_record as oci_inventory_record


def test_aws_inventory_uses_backup_joinable_arn_and_normalizes_tags():
    record = _asset(
        "aws",
        "123456789012",
        "ec2:DescribeVolumes",
        "us-east-1",
        {"VolumeId": "vol-123"},
        resource_id="vol-123",
        name=None,
        resource_type="ec2:volume",
        tags=[{"Key": "owner", "Value": "ops"}],
    )

    assert record["resource"]["id"] == (
        "arn:aws:ec2:us-east-1:123456789012:volume/vol-123"
    )
    assert record["resource"]["tags"] == {"owner": "ops"}


def test_aws_inventory_supports_non_paginated_describe_operations():
    class Client:
        def can_paginate(self, operation):
            return False

        def describe_addresses(self):
            return {"Addresses": [{"AllocationId": "eipalloc-1", "PublicIp": "192.0.2.1"}]}

    records = list(
        _service_inventory(
            Client(),
            account="123456789012",
            region="us-east-1",
            operation="describe_addresses",
            result_key="Addresses",
            resource_type="ec2:elastic-ip",
            id_key="AllocationId",
            name_key=None,
            state_key=None,
            source="ec2:DescribeAddresses",
        )
    )

    assert len(records) == 1
    assert records[0]["resource"]["id"] == (
        "arn:aws:ec2:us-east-1:123456789012:elastic-ip/eipalloc-1"
    )


def test_azure_inventory_handles_partial_properties():
    record = inventory_record(
        "subscription-id",
        {
            "id": "/subscriptions/sub/resourceGroups/rg/providers/example",
            "name": "example",
            "type": "Example/resources",
            "location": "eastus",
            "tags": {"owner": "ops"},
            "properties": None,
        },
    )

    assert record["resource"]["region"] == "eastus"
    assert record["resource"]["tags"] == {"owner": "ops"}
    assert record["evidence"] == {}


def test_azure_backup_extracts_policy_retention_and_state():
    record = azure_backup_record(
        "subscription-id",
        {
            "id": "/vault/policies/policy",
            "name": "daily",
            "type": "Microsoft.RecoveryServices/vaults/backupPolicies",
            "properties": {
                "provisioningState": "Succeeded",
                "retentionPolicy": {"dailySchedule": {"retentionDuration": 30}},
            },
        },
    )

    assert record["record_type"] == "backup_policy"
    assert record["resource"]["state"] == "Succeeded"
    assert "retention_policy" in record["backup"]


def test_azure_vault_urls_use_provider_specific_api_versions():
    recovery_services = _vault_api_url(
        {
            "id": (
                "/subscriptions/sub/resourceGroups/rg/providers/"
                "Microsoft.RecoveryServices/vaults/rs-vault"
            ),
            "type": "Microsoft.RecoveryServices/vaults",
        }
    )
    data_protection = _vault_api_url(
        {
            "id": (
                "/subscriptions/sub/resourceGroups/rg/providers/"
                "Microsoft.DataProtection/BackupVaults/dp-vault"
            ),
            "type": "Microsoft.DataProtection/BackupVaults",
        }
    )

    assert recovery_services == (
        "https://management.azure.com/subscriptions/sub/resourceGroups/rg/"
        "providers/Microsoft.RecoveryServices/vaults/rs-vault",
        "2023-02-01",
    )
    assert data_protection == (
        "https://management.azure.com/subscriptions/sub/resourceGroups/rg/"
        "providers/Microsoft.DataProtection/backupVaults/dp-vault",
        "2023-05-01",
    )


def test_gcp_inventory_and_backup_records_keep_cloud_asset_ids():
    asset = SimpleNamespace(
        asset_type="compute.googleapis.com/Snapshot",
        name="//compute.googleapis.com/projects/p/global/snapshots/snap-1",
        resource=SimpleNamespace(
            name="//compute.googleapis.com/projects/p/global/snapshots/snap-1",
            location="us-central1",
            data={
                "name": "snap-1",
                "status": "READY",
                "diskSizeGb": "20",
                "sourceDisk": "https://www.googleapis.com/compute/v1/projects/p/zones/us-central1-a/disks/disk-1",
            },
        ),
    )

    inventory = gcp_inventory_record("projects/p", asset)
    backup = gcp_backup_record("projects/p", asset)

    assert inventory["resource"]["id"] == asset.resource.name
    assert backup["record_type"] == "recovery_point"
    assert backup["backup"]["disk_size_gb"] == "20"
    assert backup["backup"]["source_resource_id"] == (
        "//compute.googleapis.com/projects/p/zones/us-central1-a/disks/disk-1"
    )


def test_gcp_inventory_includes_iam_bindings_for_governance_views():
    asset = SimpleNamespace(
        asset_type="cloudresourcemanager.googleapis.com/Project",
        name="//cloudresourcemanager.googleapis.com/projects/p",
        iam_policy={
            "bindings": [
                {"role": "roles/owner", "members": ["user:admin@example.test"]}
            ],
            "etag": "etag",
        },
    )

    record = iam_policy_record("projects/p", asset)

    assert record["record_type"] == "iam_policy"
    assert record["evidence"]["bindings"][0]["role"] == "roles/owner"


def test_oci_inventory_maps_native_resource_fields():
    record = oci_inventory_record(
        "ocid1.tenancy.oc1..example",
        {
            "identifier": "ocid1.volume.oc1..volume",
            "display_name": "data-volume",
            "resource_type": "Volume",
            "region": "us-ashburn-1",
            "compartment_id": "ocid1.compartment.oc1..example",
            "lifecycle_state": "AVAILABLE",
            "freeform_tags": {"owner": "ops"},
            "defined_tags": {"Operations": {"CostCenter": 42}},
        },
    )

    assert record["resource"]["id"] == "ocid1.volume.oc1..volume"
    assert record["resource"]["state"] == "AVAILABLE"
    assert record["resource"]["tags"] == {
        "owner": "ops",
        "Operations.CostCenter": "42",
    }
