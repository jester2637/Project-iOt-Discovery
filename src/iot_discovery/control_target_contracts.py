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
