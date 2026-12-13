# Multicloud Operational Assessment & Backup Governance Framework

Reference documentation and methodology for **Read-Only** technical assessments across **AWS, Microsoft Azure, Google Cloud (GCP), and Oracle Cloud (OCI)** environments—covering Linux and Windows Server workloads with zero impact on production.

---

### Assessment Flow (Read-Only)

```mermaid
flowchart LR
    A["1. Discovery (IAM Read-Only / Exports)"] --> B["2. Technical Audit (Inventory, Lifecycle, Backup)"]
    B --> C["3. Risk Prioritization (Severity & Impact Matrix)"]
    C --> D["4. Actionable Roadmap (30 / 90 / 180 Days)"]
```

---

### Assessment Examples

The dashboard images below are **synthetic examples**. The collectors produce
read-only JSONL evidence; they do not generate dashboards.

#### Backup Governance & Audit Observability

Illustrative dashboard for multicloud backup coverage, governance, and audit reporting.

<p align="center">
  <a href="assets/Backup-Audit.png">
    <img src="assets/Backup-Audit.png" alt="Multicloud backup governance and audit dashboard" width="600">
  </a>
</p>

#### Modernization & Operational Governance

Examples of patch and cloud inventory evidence used in read-only operational assessments.
SSM patch collection is intentionally out of scope for the current toolkit.

<table>
  <tr>
    <td align="center">
      <a href="assets/SSM-Patch.png">
        <img src="assets/SSM-Patch.png" alt="AWS Systems Manager patching and compliance dashboard" width="300">
      </a>
      <br><strong>Patch Compliance</strong>
    </td>
    <td align="center">
      <a href="assets/Inventory.png">
        <img src="assets/Inventory.png" alt="Google Cloud inventory and governance dashboard" width="300">
      </a>
      <br><strong>Cloud Inventory</strong>
    </td>
  </tr>
</table>

---

## Read-only inventory and backup collectors

The Python package contains eight provider/domain collectors: inventory and backup
for AWS, Azure, GCP, and OCI. Provider-specific API responses are mapped into one
versioned JSONL envelope while retaining the source operation and selected
provider evidence. Collection errors are written as `collection_error` records;
the command exits non-zero if any collection step fails, so a partial run is not
reported as complete.

### Install

Python 3.10 or later is required. Install only the SDK for the provider(s) you
will query, or install all provider SDKs:

```bash
python -m pip install '.[aws]'
python -m pip install '.[azure]'
python -m pip install '.[gcp]'
python -m pip install '.[oci]'
python -m pip install '.[all]'
```

### Collect

```bash
cloud-assessment --provider aws --domain inventory --profile audit --output aws-inventory.jsonl
cloud-assessment --provider aws --domain backup --profile audit --period-days 30 --output aws-backup.jsonl
cloud-assessment --provider azure --domain inventory --scope <subscription-id> --output azure-inventory.jsonl
cloud-assessment --provider azure --domain backup --scope <subscription-id> --period-days 30 --output azure-backup.jsonl
cloud-assessment --provider gcp --domain inventory --scope <project-id> --output gcp-inventory.jsonl
cloud-assessment --provider gcp --domain backup --scope <project-id> --period-days 30 --output gcp-backup.jsonl
cloud-assessment --provider oci --domain inventory --scope <tenancy-ocid> --profile audit --output oci-inventory.jsonl
cloud-assessment --provider oci --domain backup --scope <tenancy-ocid> --profile audit --output oci-backup.jsonl
```

Omit `--output` or use `--output -` to write JSONL to stdout. AWS and OCI use
their standard SDK credential/configuration chains; Azure uses
`DefaultAzureCredential`; GCP uses Application Default Credentials. AWS and OCI
collect across regions by default; `--region` limits those providers to one
region. Azure currently accepts one subscription per run. GCP accepts a project,
folder, or organization scope.

### Collected evidence

| Provider | Inventory sources | Backup sources |
| --- | --- | --- |
| AWS | EC2 compute, networking, volumes/snapshots, RDS, Lambda, S3, Secrets Manager, DynamoDB | AWS Backup vaults/plans/selections/protected resources/recovery points/jobs, EBS snapshots, RDS snapshots, DynamoDB PITR and backups |
| Azure | Azure Resource Graph resources, including type, location, state, tags, and selected VM OS/size metadata | Resource Graph backup resources and snapshots; Recovery Services and Data Protection vault policies, protected items/instances, and jobs through read-only ARM list APIs |
| GCP | Cloud Asset Inventory resources and IAM policies, including resource type, location, labels, and selected service metadata | Cloud Asset backup/snapshot resources and Cloud SQL backup runs |
| OCI | Resource Search across the configured tenancy, including type, region, lifecycle state, compartment, and tags | Block Volume and Boot Volume backups/policies/assignments, plus database backups |

Records use types such as `asset`, `backup_policy`, `backup_vault`,
`protection`, `recovery_point`, `backup_job`, and `collection_error`.
`resource.id` is intended to correlate with `backup.source_resource_id` where
the provider exposes a stable identifier. `--period-days` limits job/backup
history where implemented; it does not truncate policy or retention configuration.

The package performs no cloud writes, patching, restore tests, or SSM calls.
Access errors and API coverage gaps remain visible in the output; do not treat
an absent record as proof that a resource is unprotected unless the corresponding
inventory and backup APIs completed successfully. Output contains operational
metadata, so store it with appropriate access controls and retention.

Use an assessment identity scoped to the target account/subscription/project/
tenancy with only the list, inspect, and read permissions required by the
services in the table. GCP IAM-policy records include principal names; do not
publish collected JSONL as sample data without sanitizing it first.
