from datetime import datetime, timezone

from multicloud_assessment.schema import SCHEMA_VERSION, make_error, make_record


def test_make_record_has_stable_common_envelope():
    record = make_record(
        provider="aws",
        scope="123456789012",
        record_type="asset",
        source="ec2:DescribeInstances",
        resource={"id": "i-123", "type": "instance"},
    )

    assert record["schema_version"] == SCHEMA_VERSION
    assert record["record_type"] == "asset"
    assert record["provider"] == "aws"
    assert record["scope"] == "123456789012"
    assert record["source"]["read_only"] is True
    assert record["resource"]["id"] == "i-123"


def test_collection_errors_are_explicit_records():
    error = make_error(
        provider="azure",
        scope="subscription-id",
        operation="ResourceGraph:Resources",
        error=PermissionError("forbidden"),
    )

    assert error["record_type"] == "collection_error"
    assert error["source"]["service"] == "ResourceGraph:Resources"
    assert error["evidence"]["error_type"] == "PermissionError"
    assert error["evidence"]["message"] == "forbidden"


def test_datetime_fields_are_json_normalized():
    record = make_record(
        provider="aws",
        scope="123456789012",
        record_type="asset",
        source="ec2:DescribeInstances",
        resource={"created_at": datetime(2026, 1, 1, tzinfo=timezone.utc)},
    )

    assert record["resource"]["created_at"] == "2026-01-01T00:00:00+00:00"
