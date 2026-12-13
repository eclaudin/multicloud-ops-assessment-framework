from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from multicloud_assessment.schema import make_error, make_record


def new_config(profile: str | None, region: str | None) -> dict[str, Any]:
    try:
        import oci
    except ImportError as error:
        raise RuntimeError("Install OCI dependencies with `pip install '.[oci]'`.") from error
    config = oci.config.from_file(profile_name=profile or "DEFAULT")
    if region:
        config["region"] = region
    oci.config.validate_config(config)
    return config


def region_configs(
    config: dict[str, Any],
    requested_region: str | None,
    scope: str,
) -> Iterator[tuple[str | None, dict[str, Any] | None, dict[str, Any] | None]]:
    import oci

    if requested_region:
        regional_config = dict(config)
        regional_config["region"] = requested_region
        oci.config.validate_config(regional_config)
        yield requested_region, regional_config, None
        return

    try:
        identity = oci.identity.IdentityClient(config)
        page = None
        subscriptions = []
        while True:
            response = identity.list_region_subscriptions(
                tenancy_id=scope,
                page=page,
            )
            subscriptions.extend(response.data)
            page = response.headers.get("opc-next-page")
            if not page:
                break
    except Exception as error:
        yield None, None, make_error(
            provider="oci",
            scope=scope,
            operation="Identity:ListRegionSubscriptions",
            error=error,
        )
        return

    for subscription in subscriptions:
        region_name = subscription.region_name
        if subscription.status != "READY":
            yield region_name, None, make_error(
                provider="oci",
                scope=scope,
                operation=f"Identity:RegionSubscription:{region_name}",
                error=RuntimeError(
                    f"Region subscription status is {subscription.status}, not READY."
                ),
            )
            continue
        regional_config = dict(config)
        regional_config["region"] = region_name
        oci.config.validate_config(regional_config)
        yield region_name, regional_config, None


def model_dict(model: Any) -> dict[str, Any]:
    if model is None:
        return {}
    if hasattr(model, "to_dict"):
        return model.to_dict()
    if isinstance(model, dict):
        return model
    return {
        key: value
        for key, value in vars(model).items()
        if not key.startswith("_")
    }


def resource_tags(data: dict[str, Any]) -> dict[str, str]:
    tags = {
        str(key): str(value)
        for key, value in (data.get("freeform_tags") or {}).items()
    }
    for namespace, values in (data.get("defined_tags") or {}).items():
        if isinstance(values, dict):
            tags.update(
                {
                    f"{namespace}.{key}": str(value)
                    for key, value in values.items()
                }
            )
    return tags


def search_resources(
    client: Any,
    scope: str,
) -> Iterator[tuple[Any | None, dict[str, Any] | None]]:
    try:
        import oci

        request = oci.resource_search.models.SearchResourcesDetails(
            type="Structured",
            query="query all resources resources",
        )
        page = None
        while True:
            response = client.search_resources(request, page=page)
            for item in response.data.items:
                yield item, None
            page = response.headers.get("opc-next-page")
            if not page:
                return
    except Exception as error:
        yield None, make_error(
            provider="oci",
            scope=scope,
            operation="ResourceSearch:SearchResources",
            error=error,
        )


def inventory_record(scope: str, item: Any) -> dict[str, Any]:
    data = model_dict(item)
    return make_record(
        provider="oci",
        scope=scope,
        record_type="asset",
        source="ResourceSearch:SearchResources",
        resource={
            "id": data.get("identifier"),
            "name": data.get("display_name"),
            "type": data.get("resource_type"),
            "region": data.get("region"),
            "resource_group": data.get("compartment_id"),
            "state": data.get("lifecycle_state"),
            "created_at": data.get("time_created"),
            "tags": resource_tags(data),
        },
        evidence={
            "availability_domain": data.get("availability_domain"),
            "additional_details": data.get("additional_details") or {},
        },
    )


def page_items(
    *,
    client: Any,
    method_name: str,
    operation: str,
    scope: str,
    **kwargs: Any,
) -> Iterator[tuple[Any | None, dict[str, Any] | None]]:
    page = None
    try:
        method = getattr(client, method_name)
        while True:
            call_kwargs = dict(kwargs)
            if page:
                call_kwargs["page"] = page
            response = method(**call_kwargs)
            for item in response.data:
                yield item, None
            page = response.headers.get("opc-next-page")
            if not page:
                return
    except Exception as error:
        yield None, make_error(
            provider="oci",
            scope=scope,
            operation=operation,
            error=error,
        )


def backup_record(
    *,
    scope: str,
    record_type: str,
    source: str,
    item: Any,
    resource_type: str,
    backup_fields: dict[str, Any],
    region: str | None = None,
) -> dict[str, Any]:
    data = model_dict(item)
    return make_record(
        provider="oci",
        scope=scope,
        record_type=record_type,
        source=source,
        resource={
            "id": data.get("id"),
            "name": data.get("display_name") or data.get("name"),
            "type": resource_type,
            "region": data.get("region") or region,
            "resource_group": data.get("compartment_id"),
            "state": data.get("lifecycle_state"),
            "created_at": data.get("time_created"),
            "tags": resource_tags(data),
        },
        backup=backup_fields,
    )
