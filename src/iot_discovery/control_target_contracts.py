from __future__ import annotations

from pydantic import BaseModel, Field

from .control_catalog import ControlParameterDescriptor, build_device_control_catalog
from .control_profile_proposals import ReviewedProfileProposalSet
from .models import DeviceRecord


class ProposalTargetContract(BaseModel):
    proposal_id: str
    device_id: str
    device_name: str
    adapter_id: str
    operation: str
    parameters: list[ControlParameterDescriptor] = Field(default_factory=list)
    exact_parameter_keys: list[str] = Field(default_factory=list)
    validation_ready: bool = False
    blockers: list[str] = Field(default_factory=list)
    target_selection_performed: bool = False
    target_persisted: bool = False
    profile_registered: bool = False
    control_authority_granted: bool = False


class ProposalTargetContractSet(BaseModel):
    contract_count: int = 0
    validation_ready_count: int = 0
    contracts: list[ProposalTargetContract] = Field(default_factory=list)
    read_only_contracts: bool = True
    target_selection_performed: bool = False
    target_persistence_performed: bool = False
    profile_creation_performed: bool = False
    control_authority_granted: bool = False


def build_proposal_target_contracts(
    proposals: ReviewedProfileProposalSet,
    devices: list[DeviceRecord],
) -> ProposalTargetContractSet:
    device_by_id = {item.id: item for item in devices}
    contracts: list[ProposalTargetContract] = []
    for proposal in proposals.proposals:
        blockers: list[str] = []
        parameters: list[ControlParameterDescriptor] = []
        device = device_by_id.get(proposal.device_id)
        if device is None:
            blockers.append("Proposal device is no longer present in the registry.")
        else:
            matches = [
                item for item in build_device_control_catalog(device).operations
                if item.adapter_id == proposal.adapter_id and item.operation == proposal.operation
            ]
            if len(matches) != 1:
                blockers.append("Exactly one current control-catalog operation is required.")
            else:
                parameters = [item.model_copy(deep=True) for item in matches[0].parameters]
                catalog_keys = sorted(item.name for item in parameters)
                proposal_keys = sorted(proposal.target_parameter_keys)
                if catalog_keys != proposal_keys:
                    blockers.append(
                        "Target parameter shape no longer matches the current control catalog."
                    )

        contracts.append(ProposalTargetContract(
            proposal_id=proposal.proposal_id,
            device_id=proposal.device_id,
            device_name=proposal.device_name,
            adapter_id=proposal.adapter_id,
            operation=proposal.operation,
            parameters=parameters,
            exact_parameter_keys=sorted(item.name for item in parameters),
            validation_ready=not blockers,
            blockers=blockers,
        ))

    contracts.sort(key=lambda item: (
        item.device_name.lower(), item.adapter_id, item.operation, item.proposal_id
    ))
    return ProposalTargetContractSet(
        contract_count=len(contracts),
        validation_ready_count=sum(item.validation_ready for item in contracts),
        contracts=contracts,
    )


class ProposalTargetValidation(BaseModel):
    proposal_id: str
    valid: bool = False
    canonical_parameters: dict[str, object] = Field(default_factory=dict)
    errors: list[str] = Field(default_factory=list)
    validation_only: bool = True
    target_selection_performed: bool = False
    target_persisted: bool = False
    command_planned: bool = False
    profile_registered: bool = False
    control_authority_granted: bool = False
    device_mutation_performed: bool = False


def validate_proposal_target(
    contract: ProposalTargetContract, parameters: dict[str, object],
) -> ProposalTargetValidation:
    errors: list[str] = list(contract.blockers) if not contract.validation_ready else []
    supplied = set(parameters)
    expected = set(contract.exact_parameter_keys)
    unknown = sorted(supplied - expected)
    if unknown:
        errors.append(f"Unknown target parameter(s): {', '.join(unknown)}.")
    canonical: dict[str, object] = {}
    for descriptor in contract.parameters:
        if descriptor.name not in parameters:
            if descriptor.required:
                errors.append(f"Missing required target parameter: {descriptor.name}.")
            continue
        value = parameters[descriptor.name]
        if descriptor.value_type == "boolean":
            if not isinstance(value, bool):
                errors.append(f"{descriptor.name} must be a boolean.")
                continue
        elif descriptor.value_type == "integer":
            if not isinstance(value, int) or isinstance(value, bool):
                errors.append(f"{descriptor.name} must be an integer.")
                continue
            if descriptor.minimum is not None and value < descriptor.minimum:
                errors.append(f"{descriptor.name} must be at least {descriptor.minimum}.")
                continue
            if descriptor.maximum is not None and value > descriptor.maximum:
                errors.append(f"{descriptor.name} must be at most {descriptor.maximum}.")
                continue
            if descriptor.step is not None and descriptor.minimum is not None:
                if (value - descriptor.minimum) % descriptor.step != 0:
                    errors.append(f"{descriptor.name} must align to step {descriptor.step}.")
                    continue
        else:
            errors.append(f"Unsupported target parameter type for {descriptor.name}: {descriptor.value_type}.")
            continue
        canonical[descriptor.name] = value
    if errors:
        canonical = {}
    return ProposalTargetValidation(
        proposal_id=contract.proposal_id, valid=not errors,
        canonical_parameters=canonical, errors=errors,
    )
