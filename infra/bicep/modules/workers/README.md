# Worker infrastructure modules (Phase 2)

Reserved for VNet/subnet, hardened `workerVm.bicep`, worker registration and extension
modules. Use private networking and system identity. On-premises machines use Arc;
keep onboarding separate from Azure VM creation. No VMs are deployed in Phase 1.
See [the integration design](../../../../docs/phase-2-architecture.md).
