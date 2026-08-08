from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol, cast

import yaml
from pydantic import ValidationError

from app.registry_compiler import ManifestSkilla, Registry, RegistryError, compile_registry
from app.runtime_v2.contracts import (
    ApprovalGrant,
    AssertionRule,
    Blocker,
    CompletionCriterion,
    EvidenceAuthority,
    EvidencePromotionRequest,
    EvidenceRequirement,
    EvidenceSubmission,
    ExecutionEvent,
    ExecutionMode,
    FailureMode,
    GraphNode,
    JsonValue,
    MissionContext,
    MissionMemoryPatch,
    MissionRunResult,
    MissionState,
    Permission,
    Prerequisite,
    RankedCandidate,
    ResolveResult,
    RollbackExecutionReceipt,
    RollbackRequest,
    SkillContractV2,
    SkillGraph,
    SkillResult,
    SkillStatus,
    TokenUsage,
    TransitionContract,
    TransitionIntent,
    TransitionType,
    TriggerRule,
    TypedField,
    VerifiedEvidence,
)

PERMISSION_RANK = {
    Permission.GREEN: 0,
    Permission.YELLOW: 1,
    Permission.RED: 2,
    Permission.BLACK: 3,
}
AUTHORITY_RANK = {
    EvidenceAuthority.CLAIMED: 0,
    EvidenceAuthority.ARTIFACT_PRESENT: 1,
    EvidenceAuthority.MECHANICALLY_VERIFIED: 2,
    EvidenceAuthority.INDEPENDENTLY_VERIFIED: 3,
}
ZERO_HASH = "0" * 64
PATCH_PATHS = {
    "add_constraints",
    "add_requirements",
    "add_decisions",
    "merge_known_facts",
    "add_artifacts",
    "add_evidence_refs",
    "add_open_questions",
    "add_blockers",
    "resolve_questions",
    "resolve_blockers",
}
STOP_WORDS = {
    "a",
    "an",
    "and",
    "dla",
    "do",
    "i",
    "in",
    "na",
    "of",
    "or",
    "the",
    "to",
    "w",
    "with",
    "z",
}


class RuntimeV2Error(ValueError):
    """Błąd rygorystycznego kontraktu Runtime v2."""


class CapabilityError(RuntimeV2Error):
    pass


class ContractError(RuntimeV2Error):
    pass


class GraphCompileError(RuntimeV2Error):
    def __init__(self, code: str, details: str) -> None:
        super().__init__(f"{code}: {details}")
        self.code = code
        self.details = details


class MemoryPatchError(RuntimeV2Error):
    pass


class EvidenceError(RuntimeV2Error):
    pass


class StateTransitionError(RuntimeV2Error):
    pass


def _canonical(value: Any) -> bytes:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _sha(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _normalise(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(re.findall(r"[a-z0-9]+", without_marks))


def _tokens(value: str) -> set[str]:
    return {item for item in _normalise(value).split() if item not in STOP_WORDS and len(item) > 1}


def _context_value(context: MissionContext, path: str) -> Any:
    current: Any = context.model_dump(mode="python")
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return None
        current = current[part]
    return current


@dataclass(frozen=True)
class CapabilityIndex:
    aliases_by_path: dict[str, tuple[str, ...]]
    skills_by_path: dict[str, tuple[str, ...]]
    paths_by_skill: dict[str, tuple[str, ...]]

    @classmethod
    def load(cls, path: Path, skill_ids: set[str]) -> CapabilityIndex:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError) as exc:
            raise CapabilityError(f"Nie można odczytać capability tree: {exc}") from exc
        if not isinstance(source, dict) or source.get("schema_version") != "2.0":
            raise CapabilityError("Capability tree wymaga schema_version 2.0")
        root = source.get("root")
        if not isinstance(root, dict):
            raise CapabilityError("Capability tree nie ma korzenia")

        aliases: dict[str, tuple[str, ...]] = {}
        skills: dict[str, tuple[str, ...]] = {}
        paths: dict[str, list[str]] = {skill_id: [] for skill_id in skill_ids}

        def walk(node: dict[str, Any], prefix: tuple[str, ...]) -> None:
            node_id = node.get("id")
            if not isinstance(node_id, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", node_id):
                raise CapabilityError("Niepoprawne ID capability")
            current = (*prefix, node_id)
            capability_path = ".".join(current)
            if capability_path in aliases:
                raise CapabilityError(f"Zduplikowana capability: {capability_path}")
            raw_aliases = node.get("aliases", [])
            raw_skills = node.get("skills", [])
            if not isinstance(raw_aliases, list) or not all(isinstance(item, str) for item in raw_aliases):
                raise CapabilityError(f"Niepoprawne aliasy capability: {capability_path}")
            if not isinstance(raw_skills, list) or not all(isinstance(item, str) for item in raw_skills):
                raise CapabilityError(f"Niepoprawne skills capability: {capability_path}")
            unknown = sorted(set(raw_skills) - skill_ids)
            if unknown:
                raise CapabilityError(f"Nieznane skills capability {capability_path}: {unknown}")
            aliases[capability_path] = tuple(raw_aliases)
            skills[capability_path] = tuple(raw_skills)
            for skill_id in raw_skills:
                paths[skill_id].append(capability_path)
            children = node.get("children", [])
            if not isinstance(children, list) or not all(isinstance(child, dict) for child in children):
                raise CapabilityError(f"Niepoprawne dzieci capability: {capability_path}")
            for child in children:
                walk(child, current)

        walk(root, ())
        missing = sorted(skill_id for skill_id, values in paths.items() if not values)
        if missing:
            raise CapabilityError(f"Aktywne skills bez capability: {missing}")
        return cls(
            aliases_by_path=aliases,
            skills_by_path=skills,
            paths_by_skill={key: tuple(value) for key, value in paths.items()},
        )


class ContractCatalog:
    def __init__(
        self,
        registry: Registry,
        capabilities: CapabilityIndex,
        skills_directory: Path = Path("skills"),
    ) -> None:
        self.registry = registry
        self.capabilities = capabilities
        self.contracts: dict[str, SkillContractV2] = {}
        for skill_id, package in sorted(registry.pakiety.items()):
            contract_path = skills_directory / skill_id / "contract.v2.yaml"
            if contract_path.is_file():
                contract = self._load_native(contract_path)
            else:
                contract = self._legacy_contract(package.manifest)
            self._check_manifest_compatibility(contract, package.manifest)
            self.contracts[skill_id] = self._with_hash(contract)
        self._check_references()

    def __getitem__(self, skill_id: str) -> SkillContractV2:
        try:
            return self.contracts[skill_id]
        except KeyError as exc:
            raise ContractError(f"Nieznany SkillContractV2: {skill_id}") from exc

    def _load_native(self, path: Path) -> SkillContractV2:
        try:
            source = yaml.safe_load(path.read_text(encoding="utf-8"))
            return SkillContractV2.model_validate(source)
        except (OSError, UnicodeError, yaml.YAMLError, ValidationError) as exc:
            raise ContractError(f"Niepoprawny kontrakt v2 {path}: {exc}") from exc

    def _legacy_contract(self, manifest: ManifestSkilla) -> SkillContractV2:
        capability_paths = list(self.capabilities.paths_by_skill[manifest.id])
        phrases = [manifest.nazwa, manifest.id.replace(".", " ")]
        for capability_path in capability_paths:
            phrases.extend(self.capabilities.aliases_by_path[capability_path])
        return SkillContractV2(
            schema_version="2.0",
            skill_id=manifest.id,
            version=manifest.wersja,
            execution_mode=ExecutionMode.LEGACY_DESCRIPTOR,
            capabilities=capability_paths,
            positive_triggers=[TriggerRule(id="legacy-capability-aliases", phrases=sorted(set(phrases)))],
            required_context=["goal"],
            inputs=[
                TypedField(
                    name="repository",
                    type="string",
                    required=True,
                    description="Repozytorium z manifestu v1.",
                )
            ],
            outputs=[
                TypedField(
                    name="validation_report",
                    type="object",
                    description="Legacy validation report; nie jest behavioral proof.",
                )
            ],
            allowed_tools=manifest.narzedzia,
            permission=Permission(manifest.uprawnienie),
            dependencies=manifest.zaleznosci,
            invariants=[
                AssertionRule(
                    id="legacy-no-behavioral-claim",
                    description="Legacy descriptor nie może deklarować behavioral integration.",
                )
            ],
            stop_conditions=[
                AssertionRule(
                    id="legacy-missing-executor",
                    description="Brak executora v2 zatrzymuje wykonanie.",
                )
            ],
            failure_modes=[
                FailureMode(
                    code="LEGACY_DESCRIPTOR_ONLY",
                    description="Skill ma wyłącznie kontrakt dystrybucyjny v1.",
                    transition=TransitionType.ABORT,
                    recoverable=False,
                )
            ],
            evidence_requirements=[
                EvidenceRequirement(
                    check_id="legacy.descriptor.present",
                    exact_assertion="Manifest i SKILL.md są obecne; zachowanie pozostaje UNKNOWN.",
                    minimum_authority=EvidenceAuthority.ARTIFACT_PRESENT,
                )
            ],
            allowed_transitions=[TransitionType.ASK_USER, TransitionType.ABORT],
            completion_criteria=[
                CompletionCriterion(
                    check_id="legacy.behavioral.integration",
                    exact_assertion="Behavioral integration została zweryfikowana.",
                    minimum_authority=EvidenceAuthority.INDEPENDENTLY_VERIFIED,
                )
            ],
        )

    def _check_manifest_compatibility(self, contract: SkillContractV2, manifest: ManifestSkilla) -> None:
        mismatches = []
        if contract.skill_id != manifest.id:
            mismatches.append("skill_id")
        if contract.version != manifest.wersja:
            mismatches.append("version")
        if set(contract.allowed_tools) != set(manifest.narzedzia):
            mismatches.append("allowed_tools")
        if contract.permission.value != manifest.uprawnienie:
            mismatches.append("permission")
        if mismatches:
            raise ContractError(f"DRIFT manifest/contract {manifest.id}: {sorted(mismatches)}")

    def _with_hash(self, contract: SkillContractV2) -> SkillContractV2:
        payload = contract.model_dump(mode="json")
        supplied = payload["contract_hash"]
        payload["contract_hash"] = ZERO_HASH
        calculated = _sha(payload)
        if supplied not in {"AUTO", calculated}:
            raise ContractError(f"Błędny contract_hash: {contract.skill_id}")
        return contract.model_copy(update={"contract_hash": calculated})

    def _check_references(self) -> None:
        skill_ids = set(self.contracts)
        for contract in self.contracts.values():
            references = (
                set(contract.dependencies)
                | set(contract.conflicts)
                | set(contract.required_companion_skills)
                | set(contract.optional_companion_skills)
                | {rule.target_skill for rule in contract.precedence}
            )
            unknown = sorted(references - skill_ids)
            if unknown:
                raise ContractError(f"Nieznane referencje {contract.skill_id}: {unknown}")
            unknown_capabilities = sorted(
                set(contract.capabilities) - self.capabilities.aliases_by_path.keys()
            )
            if unknown_capabilities:
                raise ContractError(f"Nieznane capabilities {contract.skill_id}: {unknown_capabilities}")
            invalid_paths = sorted(set(contract.context_write_paths) - PATCH_PATHS)
            if invalid_paths:
                raise ContractError(f"Niedozwolone context_write_paths: {invalid_paths}")


def _matches_rule(
    rule: TriggerRule,
    normal_task: str,
    task_tokens: set[str],
    environment: str,
    requested_operation: str | None,
) -> bool:
    if rule.environments and environment not in rule.environments:
        return False
    if rule.requested_operations and requested_operation not in rule.requested_operations:
        return False
    padded_task = f" {normal_task} "
    phrase_match = any(
        f" {_normalise(phrase)} " in padded_task for phrase in rule.phrases if _normalise(phrase)
    )
    all_match = bool(rule.all_terms) and _tokens(" ".join(rule.all_terms)) <= task_tokens
    any_match = bool(rule.any_terms) and bool(_tokens(" ".join(rule.any_terms)) & task_tokens)
    operation_match = bool(rule.requested_operations) and requested_operation in rule.requested_operations
    return phrase_match or all_match or any_match or operation_match


class SkillResolver:
    def __init__(self, catalog: ContractCatalog) -> None:
        self.catalog = catalog

    def resolve(
        self,
        task: str,
        context: MissionContext,
        environment: str = "development",
        requested_operation: str | None = None,
    ) -> ResolveResult:
        normal_task = _normalise(task)
        task_tokens = _tokens(task)
        ranked: list[RankedCandidate] = []
        exact_matches: dict[str, bool] = {}
        for skill_id, contract in self.catalog.contracts.items():
            positive = [
                rule.id
                for rule in contract.positive_triggers
                if _matches_rule(rule, normal_task, task_tokens, environment, requested_operation)
            ]
            negative = [
                rule.id
                for rule in contract.negative_triggers
                if _matches_rule(rule, normal_task, task_tokens, environment, requested_operation)
            ]
            positive_weight = sum(rule.weight for rule in contract.positive_triggers if rule.id in positive)
            negative_weight = sum(rule.weight for rule in contract.negative_triggers if rule.id in negative)
            alias_score = 0.0
            exact_alias = False
            for capability_path in contract.capabilities:
                for alias in self.catalog.capabilities.aliases_by_path[capability_path]:
                    normal_alias = _normalise(alias)
                    alias_tokens = _tokens(alias)
                    if normal_alias and f" {normal_alias} " in f" {normal_task} ":
                        alias_score = max(alias_score, 4.0)
                        exact_alias = True
                    elif alias_tokens:
                        overlap = len(alias_tokens & task_tokens) / len(alias_tokens)
                        alias_score = max(alias_score, overlap * 1.2)
            manifest = self.catalog.registry.pakiety[skill_id].manifest
            lexical_tokens = _tokens(f"{skill_id} {manifest.nazwa} {manifest.opis}")
            lexical_score = len(lexical_tokens & task_tokens) * 0.35
            missing_context = sum(
                1 for path in contract.required_context if not _context_value(context, path)
            )
            raw_score = (
                positive_weight * 2.0
                + alias_score
                + lexical_score
                - negative_weight * 3.0
                - missing_context * 0.15
            )
            confidence = max(0.0, min(1.0, raw_score / 8.0))
            precedence = [f"{rule.relation}:{rule.target_skill}" for rule in contract.precedence]
            ranked.append(
                RankedCandidate(
                    skill_id=skill_id,
                    score=round(raw_score, 6),
                    confidence=round(confidence, 6),
                    matched_positive=positive,
                    matched_negative=negative,
                    capability_paths=contract.capabilities,
                    dependencies=contract.dependencies,
                    conflicts=contract.conflicts,
                    precedence=precedence,
                    effective_permission=contract.permission,
                    execution_mode=contract.execution_mode,
                )
            )
            exact_matches[skill_id] = bool(positive or exact_alias)
        ranked.sort(key=lambda item: (-item.score, item.skill_id))
        top = ranked[0]
        second = ranked[1] if len(ranked) > 1 else None
        ambiguous = bool(
            second
            and top.confidence >= 0.45
            and second.confidence >= 0.45
            and top.confidence - second.confidence < 0.08
            and not (exact_matches[top.skill_id] and not exact_matches[second.skill_id])
        )
        contradicted = bool(top.matched_negative and not top.matched_positive)
        abstain = top.confidence < 0.45 or ambiguous or contradicted
        selected: list[str] = []
        if not abstain:
            selected = [
                item.skill_id
                for item in ranked
                if item.confidence >= 0.55
                and item.confidence >= top.confidence - 0.12
                and not item.matched_negative
            ]
            if not selected:
                selected = [top.skill_id]
            selected = self._remove_conflicts(selected, ranked)
        selected_candidates = [item for item in ranked if item.skill_id in selected]
        effective_permission = max(
            (item.effective_permission for item in selected_candidates),
            key=PERMISSION_RANK.__getitem__,
            default=Permission.GREEN,
        )
        reason = (
            "ABSTAIN / UNKNOWN: niski lub nierozstrzygnięty confidence"
            if abstain
            else ("Wybrano deterministyczny ranking triggerów, capability i kontekstu.")
        )
        return ResolveResult(
            ranked_candidates=ranked,
            selected_starting_skills=selected,
            capability_paths=sorted({path for item in selected_candidates for path in item.capability_paths}),
            dependencies=sorted({value for item in selected_candidates for value in item.dependencies}),
            conflicts=sorted({value for item in selected_candidates for value in item.conflicts}),
            precedence=sorted({value for item in selected_candidates for value in item.precedence}),
            effective_permission=effective_permission,
            abstain=abstain,
            reason=reason,
            routing_evidence=[
                f"{item.skill_id}:score={item.score}:confidence={item.confidence}" for item in ranked[:5]
            ],
        )

    def _remove_conflicts(self, selected: list[str], ranked: list[RankedCandidate]) -> list[str]:
        rank = {item.skill_id: index for index, item in enumerate(ranked)}
        result: list[str] = []
        for skill_id in sorted(selected, key=rank.__getitem__):
            contract = self.catalog[skill_id]
            if any(
                existing in contract.conflicts or skill_id in self.catalog[existing].conflicts
                for existing in result
            ):
                continue
            result.append(skill_id)
        return result


class SkillGraphCompiler:
    def __init__(self, catalog: ContractCatalog) -> None:
        self.catalog = catalog

    def compile(self, selected: Iterable[str], context: MissionContext) -> SkillGraph:
        included: set[str] = set()

        def include(skill_id: str) -> None:
            if skill_id not in self.catalog.contracts:
                raise GraphCompileError("MISSING_DEPENDENCY", skill_id)
            if skill_id in included:
                return
            included.add(skill_id)
            contract = self.catalog[skill_id]
            for dependency in (*contract.dependencies, *contract.required_companion_skills):
                include(dependency)

        for skill_id in selected:
            include(skill_id)
        if not included:
            raise GraphCompileError("EMPTY_GRAPH", "Resolver nie wybrał skilla")
        for skill_id in sorted(included):
            contract = self.catalog[skill_id]
            for other in sorted(included - {skill_id}):
                if other in contract.conflicts or skill_id in self.catalog[other].conflicts:
                    raise GraphCompileError("CONTRADICTORY_SKILLS", f"{skill_id} <-> {other}")
            if contract.permission == Permission.BLACK:
                raise GraphCompileError("CONTRADICTORY_PERMISSION", skill_id)

        edges: set[tuple[str, str]] = set()
        for skill_id in sorted(included):
            contract = self.catalog[skill_id]
            edges.update((dependency, skill_id) for dependency in contract.dependencies)
            for rule in contract.precedence:
                if rule.target_skill not in included:
                    continue
                edge = (
                    (skill_id, rule.target_skill)
                    if rule.relation == "before"
                    else (rule.target_skill, skill_id)
                )
                edges.add(edge)
        order = self._topological_order(included, edges)
        outgoing = {skill_id: 0 for skill_id in included}
        for source, _ in edges:
            outgoing[source] += 1
        impossible = sorted(
            skill_id
            for skill_id, count in outgoing.items()
            if count and TransitionType.NEXT_SKILL not in self.catalog[skill_id].allowed_transitions
        )
        if impossible:
            raise GraphCompileError("IMPOSSIBLE_TRANSITION", ", ".join(impossible))
        unresolved = []
        nodes: dict[str, GraphNode] = {}
        for skill_id in order:
            contract = self.catalog[skill_id]
            for prerequisite in contract.prerequisites:
                if not self._prerequisite_met(prerequisite, context):
                    unresolved.append(f"{skill_id}:{prerequisite.context_path}:{prerequisite.reason}")
            dependencies = sorted(source for source, target in edges if target == skill_id)
            nodes[skill_id] = GraphNode(
                skill_id=skill_id,
                dependencies=dependencies,
                permission=contract.permission,
                evidence_gates=[item.check_id for item in contract.evidence_requirements],
                completion_criteria=[item.check_id for item in contract.completion_criteria],
            )
        return SkillGraph(
            nodes=nodes,
            edges=sorted(edges),
            topological_order=order,
            unresolved_prerequisites=sorted(unresolved),
        )

    def _topological_order(self, nodes: set[str], edges: set[tuple[str, str]]) -> list[str]:
        incoming = {node: 0 for node in nodes}
        followers: dict[str, set[str]] = {node: set() for node in nodes}
        for source, target in edges:
            if source not in nodes or target not in nodes:
                raise GraphCompileError("MISSING_DEPENDENCY", f"{source} -> {target}")
            incoming[target] += 1
            followers[source].add(target)
        ready = sorted(node for node, count in incoming.items() if count == 0)
        result = []
        while ready:
            current = ready.pop(0)
            result.append(current)
            for target in sorted(followers[current]):
                incoming[target] -= 1
                if incoming[target] == 0:
                    ready.append(target)
                    ready.sort()
        if len(result) != len(nodes):
            cycle_nodes = sorted(node for node, count in incoming.items() if count)
            raise GraphCompileError("CYCLE", " -> ".join(cycle_nodes))
        return result

    @staticmethod
    def _prerequisite_met(prerequisite: Prerequisite, context: MissionContext) -> bool:
        value = _context_value(context, prerequisite.context_path)
        if prerequisite.operator == "exists":
            return value is not None
        if prerequisite.operator == "non_empty":
            return bool(value)
        return value == prerequisite.value


class MemoryManager:
    def apply(
        self,
        context: MissionContext,
        patch: MissionMemoryPatch,
        contract: SkillContractV2,
    ) -> MissionContext:
        changed = patch.changed_paths()
        disallowed = changed - set(contract.context_write_paths)
        if disallowed:
            raise MemoryPatchError(f"Skill nie może patchować: {sorted(disallowed)}")
        updated = context.model_copy(deep=True)
        self._append_unique(updated.constraints, patch.add_constraints)
        self._append_unique(updated.requirements, patch.add_requirements)
        self._append_unique(updated.decisions, patch.add_decisions)
        for key, value in patch.merge_known_facts.items():
            if key in updated.known_facts and updated.known_facts[key] != value:
                raise MemoryPatchError(f"Konflikt known_fact: {key}")
            updated.known_facts[key] = value
        known_artifacts = {item.id for item in updated.artifacts}
        updated.artifacts.extend(item for item in patch.add_artifacts if item.id not in known_artifacts)
        self._append_unique(updated.evidence_refs, patch.add_evidence_refs)
        question_ids = {item.id for item in updated.open_questions}
        updated.open_questions.extend(
            item for item in patch.add_open_questions if item.id not in question_ids
        )
        blocker_ids = {item.id for item in updated.blockers}
        updated.blockers.extend(item for item in patch.add_blockers if item.id not in blocker_ids)
        missing_questions = set(patch.resolve_questions) - question_ids
        missing_blockers = set(patch.resolve_blockers) - blocker_ids
        if missing_questions or missing_blockers:
            raise MemoryPatchError(
                f"Nie można rozwiązać nieznanych wpisów: {sorted(missing_questions | missing_blockers)}"
            )
        updated.open_questions = [
            item for item in updated.open_questions if item.id not in patch.resolve_questions
        ]
        updated.blockers = [item for item in updated.blockers if item.id not in patch.resolve_blockers]
        return updated

    @staticmethod
    def _append_unique(target: list[str], values: Iterable[str]) -> None:
        for value in values:
            if value not in target:
                target.append(value)


class EvidenceVerifier:
    @staticmethod
    def _testing_strategy_postcondition(
        outputs: dict[str, JsonValue],
        context: MissionContext,
    ) -> bool:
        plan = outputs.get("test_strategy")
        if not isinstance(plan, dict):
            return False
        layers = plan.get("layers")
        checks = plan.get("deterministic_checks")
        negative_paths = plan.get("negative_paths")
        stop_rule = plan.get("stop_rule")
        requirements = plan.get("requirements")
        if (
            not isinstance(layers, list)
            or not all(isinstance(item, str) for item in layers)
            or not {"unit", "contract", "integration"} <= set(layers)
        ):
            return False
        if requirements != context.requirements or not context.requirements:
            return False
        if not isinstance(checks, list) or len(checks) != len(context.requirements):
            return False
        mapped = [item.get("requirement") for item in checks if isinstance(item, dict)]
        if mapped != context.requirements:
            return False
        return (
            isinstance(negative_paths, list)
            and all(isinstance(item, str) for item in negative_paths)
            and {"missing_context", "permission_denied", "verification_failed"} <= set(negative_paths)
            and isinstance(stop_rule, str)
            and bool(stop_rule.strip())
        )

    @classmethod
    def _mechanical_postcondition(
        cls,
        check_id: str,
        outputs: dict[str, JsonValue],
        context: MissionContext,
    ) -> bool:
        if check_id == "testing.strategy.complete":
            return cls._testing_strategy_postcondition(outputs, context)
        if check_id == "audit.anti-shortcut.complete":
            audit = outputs.get("anti_shortcut_audit")
            plan = context.known_facts.get("testing.strategy.plan")
            if not isinstance(audit, dict):
                return False
            checked_fields = audit.get("checked_fields")
            if not isinstance(checked_fields, list) or not all(
                isinstance(item, str) for item in checked_fields
            ):
                return False
            return (
                audit.get("red_flags") == []
                and audit.get("verdict") == "PASS"
                and {"layers", "deterministic_checks", "negative_paths", "stop_rule"} <= set(checked_fields)
                and cls._testing_strategy_postcondition({"test_strategy": plan}, context)
            )
        return False

    def verify(
        self,
        submission: EvidenceSubmission,
        outputs: dict[str, JsonValue],
        context: MissionContext,
        contract: SkillContractV2,
        executor_identity: str,
    ) -> VerifiedEvidence:
        requirements = {item.check_id: item for item in contract.evidence_requirements}
        requirement = requirements.get(submission.check_id)
        if requirement is None:
            raise EvidenceError(f"Nieznany check_id: {submission.check_id}")
        if submission.exact_assertion != requirement.exact_assertion:
            raise EvidenceError(f"Assertion nie zgadza się z kontraktem: {submission.check_id}")
        missing_outputs = [key for key in requirement.required_outputs if not outputs.get(key)]
        if missing_outputs:
            raise EvidenceError(f"Brak wymaganych outputs: {missing_outputs}")
        raw = submission.model_dump(mode="python")
        missing_fields = [field for field in requirement.required_fields if raw.get(field) is None]
        if missing_fields:
            raise EvidenceError(f"Brak wymaganych pól evidence: {missing_fields}")

        authority = EvidenceAuthority.CLAIMED
        method = "executor_claim"
        if submission.artifact and submission.artifact_sha256:
            if submission.artifact == "inline://outputs" and submission.artifact_sha256 == _sha(outputs):
                authority = EvidenceAuthority.ARTIFACT_PRESENT
                method = "canonical_output_sha256"
        if authority == EvidenceAuthority.ARTIFACT_PRESENT and self._mechanical_postcondition(
            submission.check_id,
            outputs,
            context,
        ):
            authority = EvidenceAuthority.MECHANICALLY_VERIFIED
            method = f"builtin_postcondition:{submission.check_id}"
        if AUTHORITY_RANK[authority] < AUTHORITY_RANK[requirement.minimum_authority]:
            raise EvidenceError(
                f"Evidence {submission.check_id} ma {authority.value}, wymaga "
                f"{requirement.minimum_authority.value}"
            )
        return VerifiedEvidence(
            execution_id=context.execution_id,
            mission_id=context.mission_id,
            skill_id=contract.skill_id,
            skill_version=contract.version,
            contract_hash=contract.contract_hash,
            commit_sha=context.commit_sha,
            check_id=submission.check_id,
            exact_assertion=submission.exact_assertion,
            artifact=submission.artifact,
            artifact_sha256=submission.artifact_sha256,
            command=submission.command,
            cwd=submission.cwd,
            exit_code=submission.exit_code,
            executor_identity=executor_identity,
            verifier_identity="osa-engine:evidence-verifier-v2",
            verification_method=method,
            authority=authority,
        )

    def promote_independent(
        self,
        evidence: VerifiedEvidence,
        verifier_identity: str,
        verification_method: str,
    ) -> VerifiedEvidence:
        if verifier_identity in {evidence.executor_identity, evidence.verifier_identity}:
            raise EvidenceError("Independent verifier musi mieć odrębną tożsamość")
        if not verification_method.strip():
            raise EvidenceError("Independent verification wymaga metody")
        payload = evidence.model_dump(mode="python", exclude={"evidence_id", "created_at"})
        return VerifiedEvidence.model_validate(
            payload
            | {
                "source_evidence_id": evidence.evidence_id,
                "verifier_identity": verifier_identity,
                "verification_method": verification_method,
                "authority": EvidenceAuthority.INDEPENDENTLY_VERIFIED,
            }
        )


class SkillExecutor(Protocol):
    identity: str

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult: ...


class ExecutorRegistry:
    def __init__(self) -> None:
        self._executors: dict[str, SkillExecutor] = {}

    def register(self, skill_id: str, executor: SkillExecutor) -> None:
        if skill_id in self._executors:
            raise RuntimeV2Error(f"Executor już istnieje: {skill_id}")
        self._executors[skill_id] = executor

    def get(self, skill_id: str) -> SkillExecutor | None:
        return self._executors.get(skill_id)


class TestingStrategyExecutor:
    identity = "osa-native:testing.strategy:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        requirements = context.get("requirements") or []
        if not requirements:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="testing-requirements",
                text="Jakie dokładne wymagania i kryteria akceptacji mają zostać przetestowane?",
                required_context_path="requirements",
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                transition_intent=TransitionIntent(
                    kind=TransitionType.ASK_USER,
                    reason="Brak testowalnych wymagań; strategia byłaby zgadywaniem.",
                ),
                questions_for_user=[question],
            )
        layers = ["unit", "contract", "integration"]
        joined = _normalise(" ".join(str(item) for item in requirements))
        if any(term in joined for term in ("api", "runtime", "workflow", "dag", "router")):
            layers.append("end_to_end")
        strategy: dict[str, Any] = {
            "goal": context["goal"],
            "requirements": list(requirements),
            "layers": layers,
            "deterministic_checks": [
                {"requirement": item, "assertion": f"verify:{index + 1}"}
                for index, item in enumerate(requirements)
            ],
            "negative_paths": ["missing_context", "permission_denied", "verification_failed"],
            "stop_rule": "Nie deklaruj PASS bez osobnego check_id i mechanicznego dowodu.",
        }
        outputs: dict[str, JsonValue] = {"test_strategy": cast(JsonValue, strategy)}
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "testing.strategy.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="testing.strategy.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                    claimed_authority=EvidenceAuthority.INDEPENDENTLY_VERIFIED,
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Strategia testów została związana z jawnymi wymaganiami."],
                merge_known_facts={"testing.strategy.plan": cast(JsonValue, strategy)},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.NEXT_SKILL,
                reason="Strategia wymaga niezależnego audytu anty-skrótowego.",
                preferred_capability="mission.quality.audit",
            ),
        )


class AntiShortcutExecutor:
    identity = "osa-native:audit.anti-shortcut:v2"

    def execute(self, context: dict[str, Any], contract: SkillContractV2) -> SkillResult:
        plan = (context.get("known_facts") or {}).get("testing.strategy.plan")
        if not isinstance(plan, dict):
            blocker = Blocker(
                id="missing-testing-strategy",
                reason="Brak strategii testów do niezależnego audytu.",
                source_skill=contract.skill_id,
            )
            return SkillResult(
                status=SkillStatus.BLOCKED,
                memory_patch=MissionMemoryPatch(add_blockers=[blocker]),
                transition_intent=TransitionIntent(
                    kind=TransitionType.REPLAN,
                    reason="Należy ponownie zaplanować brakujący producer evidence.",
                ),
            )
        red_flags = []
        source_evidence_refs = context.get("evidence_refs") or []
        if len(plan.get("layers", [])) < 3:
            red_flags.append("insufficient_test_layers")
        if not plan.get("deterministic_checks"):
            red_flags.append("missing_deterministic_checks")
        if not plan.get("negative_paths"):
            red_flags.append("missing_negative_paths")
        if not source_evidence_refs:
            red_flags.append("missing_producer_evidence")
        audit: dict[str, Any] = {
            "red_flags": red_flags,
            "checked_fields": ["layers", "deterministic_checks", "negative_paths", "stop_rule"],
            "verdict": "PASS" if not red_flags else "FAILED",
        }
        outputs: dict[str, JsonValue] = {"anti_shortcut_audit": cast(JsonValue, audit)}
        if red_flags:
            return SkillResult(
                status=SkillStatus.FAILED,
                outputs=outputs,
                transition_intent=TransitionIntent(
                    kind=TransitionType.DEBUG,
                    reason="Strategia zawiera skróty wymagające diagnozy.",
                ),
            )
        assertion = next(
            item.exact_assertion
            for item in contract.evidence_requirements
            if item.check_id == "audit.anti-shortcut.complete"
        )
        return SkillResult(
            status=SkillStatus.PASS,
            outputs=outputs,
            evidence=[
                EvidenceSubmission(
                    check_id="audit.anti-shortcut.complete",
                    exact_assertion=assertion,
                    artifact="inline://outputs",
                    artifact_sha256=_sha(outputs),
                )
            ],
            evidence_promotions=[
                EvidencePromotionRequest(
                    source_evidence_id=str(source_evidence_refs[-1]),
                    verification_method="anti_shortcut_dependency_replay",
                )
            ],
            memory_patch=MissionMemoryPatch(
                add_decisions=["Audyt anty-skrótowy potwierdził kompletność strategii."],
                merge_known_facts={"audit.anti-shortcut.verdict": "PASS"},
            ),
            transition_intent=TransitionIntent(
                kind=TransitionType.COMPLETE,
                reason="Wszystkie wymagane bramy vertical slice są zweryfikowane.",
            ),
        )


ALLOWED_STATE_TRANSITIONS: dict[MissionState, set[MissionState]] = {
    MissionState.PLANNED: {MissionState.RESOLVING},
    MissionState.RESOLVING: {
        MissionState.READY,
        MissionState.WAITING_FOR_USER,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.READY: {
        MissionState.RUNNING_SKILL,
        MissionState.WAITING_FOR_APPROVAL,
        MissionState.BLOCKED,
        MissionState.COMPLETED,
    },
    MissionState.RUNNING_SKILL: {MissionState.VERIFYING, MissionState.FAILED},
    MissionState.VERIFYING: {
        MissionState.TRANSITIONING,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.TRANSITIONING: {
        MissionState.RUNNING_SKILL,
        MissionState.WAITING_FOR_USER,
        MissionState.WAITING_FOR_APPROVAL,
        MissionState.ROLLING_BACK,
        MissionState.RESOLVING,
        MissionState.BLOCKED,
        MissionState.FAILED,
        MissionState.COMPLETED,
    },
    MissionState.ROLLING_BACK: {
        MissionState.TRANSITIONING,
        MissionState.BLOCKED,
        MissionState.FAILED,
    },
    MissionState.WAITING_FOR_USER: set(),
    MissionState.WAITING_FOR_APPROVAL: set(),
    MissionState.BLOCKED: set(),
    MissionState.FAILED: set(),
    MissionState.COMPLETED: set(),
}


class RuntimeV2:
    def __init__(
        self,
        registry: Registry | None = None,
        capability_path: Path = Path("registry/capabilities.v2.yaml"),
        skills_directory: Path = Path("skills"),
        executors: ExecutorRegistry | None = None,
        rollback_executor: (
            Callable[[RollbackRequest, MissionContext], RollbackExecutionReceipt] | None
        ) = None,
    ) -> None:
        self.registry = registry or compile_registry()
        self.capabilities = CapabilityIndex.load(capability_path, set(self.registry.skills))
        self.catalog = ContractCatalog(self.registry, self.capabilities, skills_directory)
        self.resolver = SkillResolver(self.catalog)
        self.graph_compiler = SkillGraphCompiler(self.catalog)
        self.memory = MemoryManager()
        self.evidence_verifier = EvidenceVerifier()
        self.executors = executors or ExecutorRegistry()
        if executors is None:
            self.executors.register("testing.strategy", TestingStrategyExecutor())
            self.executors.register("audit.anti-shortcut", AntiShortcutExecutor())
        self.rollback_executor = rollback_executor

    def resolve(
        self,
        task: str,
        context: MissionContext,
        environment: str = "development",
        requested_operation: str | None = None,
    ) -> ResolveResult:
        return self.resolver.resolve(task, context, environment, requested_operation)

    def run(
        self,
        context: MissionContext,
        environment: str = "development",
        requested_operation: str | None = None,
        max_steps: int = 20,
    ) -> MissionRunResult:
        state = MissionState.PLANNED
        events: list[ExecutionEvent] = []
        transitions: list[TransitionContract] = []
        evidence: list[VerifiedEvidence] = []
        completion_checks: dict[str, bool] = {}

        def move(new_state: MissionState, event_type: str, payload: dict[str, Any]) -> None:
            nonlocal state
            if new_state not in ALLOWED_STATE_TRANSITIONS[state]:
                raise StateTransitionError(f"Niedozwolony stan: {state.value} -> {new_state.value}")
            state = new_state
            previous_hash = events[-1].event_hash if events else ZERO_HASH
            created_at = datetime.now(UTC)
            event_payload = {
                "mission_id": context.mission_id,
                "execution_id": context.execution_id,
                "sequence": len(events) + 1,
                "event_type": event_type,
                "state": state.value,
                "payload": payload,
                "previous_hash": previous_hash,
                "created_at": created_at.isoformat(),
            }
            events.append(
                ExecutionEvent(
                    mission_id=context.mission_id,
                    execution_id=context.execution_id,
                    sequence=len(events) + 1,
                    event_type=event_type,
                    state=state,
                    payload=payload,
                    previous_hash=previous_hash,
                    event_hash=_sha(event_payload),
                    created_at=created_at,
                )
            )

        move(MissionState.RESOLVING, "MISSION_RESOLVING", {"intent": context.original_intent})
        resolution = self.resolve(
            context.original_intent,
            context,
            environment,
            requested_operation,
        )
        context.next_candidates = [item.skill_id for item in resolution.ranked_candidates[:5]]
        if resolution.abstain:
            from app.runtime_v2.contracts import Question

            question = Question(
                id="resolver-abstain",
                text="Nie potrafię wiarygodnie wybrać skilla. Jaki rezultat i obszar ma być wykonany?",
                required_context_path="original_intent",
            )
            context.open_questions.append(question)
            transition = TransitionContract(
                kind=TransitionType.ASK_USER,
                reason=resolution.reason,
                source_skill=None,
                permission_impact=Permission.GREEN,
            )
            transitions.append(transition)
            move(
                MissionState.WAITING_FOR_USER,
                "ROUTER_ABSTAINED",
                {"transition_id": transition.transition_id, "reason": resolution.reason},
            )
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=None,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks=completion_checks,
            )
        try:
            graph = self.graph_compiler.compile(resolution.selected_starting_skills, context)
        except GraphCompileError as exc:
            context.blockers.append(Blocker(id=f"graph-{exc.code.lower()}", reason=exc.details))
            move(MissionState.BLOCKED, "GRAPH_REJECTED", {"code": exc.code, "details": exc.details})
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=None,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks=completion_checks,
            )
        if graph.unresolved_prerequisites:
            from app.runtime_v2.contracts import Question

            for index, item in enumerate(graph.unresolved_prerequisites, 1):
                context.open_questions.append(
                    Question(id=f"prerequisite-{index}", text=f"Uzupełnij prerequisite: {item}")
                )
            transition = TransitionContract(
                kind=TransitionType.ASK_USER,
                reason="Graph ma nierozwiązane prerequisites.",
                source_skill=None,
            )
            transitions.append(transition)
            move(
                MissionState.WAITING_FOR_USER,
                "PREREQUISITES_UNRESOLVED",
                {"count": len(graph.unresolved_prerequisites)},
            )
            return MissionRunResult(
                state=state,
                context=context,
                resolution=resolution,
                graph=graph,
                transitions=transitions,
                evidence=evidence,
                events=events,
                completion_checks=completion_checks,
            )
        move(
            MissionState.READY,
            "GRAPH_READY",
            {"nodes": graph.topological_order, "edges": [list(edge) for edge in graph.edges]},
        )
        retries: dict[str, int] = {}
        for _ in range(max_steps):
            ready = [
                skill_id
                for skill_id in graph.topological_order
                if skill_id not in context.completed_skills
                and skill_id not in context.failed_skills
                and set(graph.nodes[skill_id].dependencies) <= set(context.completed_skills)
            ]
            if not ready:
                completion_checks = self._completion_checks(graph, evidence, context)
                target = (
                    MissionState.COMPLETED
                    if completion_checks and all(completion_checks.values()) and not context.blockers
                    else MissionState.BLOCKED
                )
                move(target, "MISSION_COMPLETION_CHECKED", completion_checks)
                break
            skill_id = ready[0]
            contract = self.catalog[skill_id]
            if contract.permission in {Permission.YELLOW, Permission.RED} and not self._has_approval(
                context.approvals, skill_id, contract.permission
            ):
                transition = TransitionContract(
                    kind=TransitionType.REQUIRE_APPROVAL,
                    reason=f"{skill_id} wymaga permission {contract.permission.value}.",
                    source_skill=context.previous_skill,
                    candidate_destinations=[skill_id],
                    selected_destination=skill_id,
                    permission_impact=contract.permission,
                )
                transitions.append(transition)
                move(
                    MissionState.WAITING_FOR_APPROVAL,
                    "PERMISSION_GATE",
                    {"skill_id": skill_id, "permission": contract.permission.value},
                )
                break
            executor = self.executors.get(skill_id)
            if executor is None or contract.execution_mode == ExecutionMode.LEGACY_DESCRIPTOR:
                context.blockers.append(
                    Blocker(
                        id=f"executor-{skill_id}",
                        reason=f"Brak zweryfikowanego executora v2 dla {skill_id}.",
                        source_skill=skill_id,
                    )
                )
                move(MissionState.BLOCKED, "EXECUTOR_MISSING", {"skill_id": skill_id})
                break
            context.previous_skill = context.current_skill
            context.current_skill = skill_id
            move(MissionState.RUNNING_SKILL, "SKILL_STARTED", {"skill_id": skill_id})
            projection = self._project_context(context, contract)
            try:
                result = executor.execute(projection, contract)
            except Exception as exc:  # executor boundary is intentionally fail-closed
                context.failed_skills.append(skill_id)
                move(
                    MissionState.FAILED,
                    "EXECUTOR_EXCEPTION",
                    {"skill_id": skill_id, "error_type": type(exc).__name__},
                )
                break
            move(
                MissionState.VERIFYING,
                "SKILL_RESULT_RECEIVED",
                {"skill_id": skill_id, "status": result.status.value},
            )
            verified_for_skill: list[VerifiedEvidence] = []
            promoted_for_skill: list[VerifiedEvidence] = []
            try:
                for submission in result.evidence:
                    verified_for_skill.append(
                        self.evidence_verifier.verify(
                            submission,
                            result.outputs,
                            context,
                            contract,
                            executor.identity,
                        )
                    )
                if result.status == SkillStatus.PASS:
                    required = {item.check_id for item in contract.evidence_requirements}
                    produced = {item.check_id for item in verified_for_skill}
                    if required - produced:
                        raise EvidenceError(f"Brak evidence gates: {sorted(required - produced)}")
                if result.evidence_promotions and result.status != SkillStatus.PASS:
                    raise EvidenceError("Tylko PASS może żądać independent evidence promotion")
                promotion_ids = [item.source_evidence_id for item in result.evidence_promotions]
                if len(promotion_ids) != len(set(promotion_ids)):
                    raise EvidenceError("Zduplikowane evidence promotion request")
                for promotion in result.evidence_promotions:
                    source = next(
                        (item for item in evidence if item.evidence_id == promotion.source_evidence_id),
                        None,
                    )
                    if source is None:
                        raise EvidenceError(f"Nieznane source_evidence_id: {promotion.source_evidence_id}")
                    if source.skill_id not in contract.dependencies:
                        raise EvidenceError(
                            f"{contract.skill_id} nie może promować evidence {source.skill_id}"
                        )
                    promoted_for_skill.append(
                        self.evidence_verifier.promote_independent(
                            source,
                            verifier_identity=executor.identity,
                            verification_method=promotion.verification_method,
                        )
                    )
                context = self.memory.apply(context, result.memory_patch, contract)
            except (EvidenceError, MemoryPatchError) as exc:
                context.failed_skills.append(skill_id)
                move(
                    MissionState.FAILED,
                    "RESULT_REJECTED",
                    {"skill_id": skill_id, "reason": str(exc)},
                )
                break
            evidence.extend([*verified_for_skill, *promoted_for_skill])
            context.evidence_refs.extend(
                item.evidence_id
                for item in [*verified_for_skill, *promoted_for_skill]
                if item.evidence_id not in context.evidence_refs
            )
            context.token_usage = self._add_usage(context.token_usage, result.token_usage)
            if context.token_usage.total_tokens > context.budget.maximum_tokens:
                context.blockers.append(
                    Blocker(id="token-budget", reason="Przekroczono budżet tokenów", source_skill=skill_id)
                )
                move(MissionState.BLOCKED, "BUDGET_EXCEEDED", {"skill_id": skill_id})
                break
            move(
                MissionState.TRANSITIONING,
                "RESULT_VERIFIED",
                {
                    "skill_id": skill_id,
                    "evidence": [item.evidence_id for item in [*verified_for_skill, *promoted_for_skill]],
                },
            )
            if result.status == SkillStatus.PASS:
                if skill_id not in context.completed_skills:
                    context.completed_skills.append(skill_id)
            elif result.status == SkillStatus.BLOCKED:
                context.open_questions.extend(
                    item
                    for item in result.questions_for_user
                    if item.id not in {question.id for question in context.open_questions}
                )
            else:
                if skill_id not in context.failed_skills:
                    context.failed_skills.append(skill_id)

            intent = result.transition_intent
            if intent.kind not in contract.allowed_transitions:
                move(
                    MissionState.FAILED,
                    "TRANSITION_REJECTED",
                    {"skill_id": skill_id, "transition": intent.kind.value},
                )
                break
            next_ready = [
                candidate
                for candidate in graph.topological_order
                if candidate not in context.completed_skills
                and candidate not in context.failed_skills
                and set(graph.nodes[candidate].dependencies) <= set(context.completed_skills)
            ]
            selected_destination = self._select_destination(intent, next_ready)
            transition = TransitionContract(
                kind=intent.kind,
                reason=intent.reason,
                source_skill=skill_id,
                candidate_destinations=next_ready,
                selected_destination=selected_destination,
                required_evidence=[item.check_id for item in contract.evidence_requirements],
                permission_impact=(
                    graph.nodes[selected_destination].permission
                    if selected_destination is not None
                    else Permission.GREEN
                ),
            )
            transitions.append(transition)
            if intent.kind == TransitionType.ASK_USER:
                move(
                    MissionState.WAITING_FOR_USER,
                    "WAITING_FOR_USER",
                    {"skill_id": skill_id, "transition_id": transition.transition_id},
                )
                break
            if result.status == SkillStatus.BLOCKED and intent.kind not in {
                TransitionType.REQUIRE_APPROVAL,
                TransitionType.DEBUG,
                TransitionType.ROLLBACK,
                TransitionType.RETRY,
                TransitionType.REPLAN,
            }:
                move(
                    MissionState.BLOCKED,
                    "SKILL_BLOCKED",
                    {"skill_id": skill_id, "transition_id": transition.transition_id},
                )
                break
            if intent.kind == TransitionType.REQUIRE_APPROVAL:
                move(
                    MissionState.WAITING_FOR_APPROVAL,
                    "WAITING_FOR_APPROVAL",
                    {"skill_id": skill_id, "transition_id": transition.transition_id},
                )
                break
            if intent.kind == TransitionType.RETRY:
                retries[skill_id] = retries.get(skill_id, 0) + 1
                if retries[skill_id] > 1:
                    move(MissionState.FAILED, "RETRY_EXHAUSTED", {"skill_id": skill_id})
                    break
                context.failed_skills = [item for item in context.failed_skills if item != skill_id]
                context.completed_skills = [item for item in context.completed_skills if item != skill_id]
                continue
            if intent.kind == TransitionType.REPLAN:
                move(MissionState.RESOLVING, "REPLAN_REQUESTED", {"skill_id": skill_id})
                move(MissionState.BLOCKED, "REPLAN_REQUIRES_NEW_INPUT", {"skill_id": skill_id})
                break
            if intent.kind == TransitionType.ROLLBACK:
                move(MissionState.ROLLING_BACK, "ROLLBACK_REQUESTED", {"skill_id": skill_id})
                if result.rollback_request is None or self.rollback_executor is None:
                    move(MissionState.BLOCKED, "ROLLBACK_UNSUPPORTED", {"skill_id": skill_id})
                    break
                try:
                    receipt = self.rollback_executor(
                        result.rollback_request,
                        context.model_copy(deep=True),
                    )
                except Exception as exc:  # typed adapter boundary is fail-closed
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_EXECUTOR_FAILED",
                        {"skill_id": skill_id, "error_type": type(exc).__name__},
                    )
                    break
                if not receipt.execution_performed:
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_NOT_PERFORMED",
                        {"skill_id": skill_id, "reason": receipt.failure_reason},
                    )
                    break
                if not receipt.postcondition_verified:
                    move(
                        MissionState.FAILED,
                        "ROLLBACK_POSTCONDITION_UNVERIFIED",
                        {"skill_id": skill_id, "reason": receipt.failure_reason},
                    )
                    break
                assert receipt.verifier_identity is not None
                assert receipt.verification_method is not None
                assert receipt.exact_assertion is not None
                assert receipt.artifact is not None
                assert receipt.artifact_sha256 is not None
                rollback_evidence = VerifiedEvidence(
                    execution_id=context.execution_id,
                    mission_id=context.mission_id,
                    skill_id=skill_id,
                    skill_version=contract.version,
                    contract_hash=contract.contract_hash,
                    commit_sha=context.commit_sha,
                    check_id=f"rollback.{result.rollback_request.rollback_type}.postcondition",
                    exact_assertion=receipt.exact_assertion,
                    artifact=receipt.artifact,
                    artifact_sha256=receipt.artifact_sha256,
                    command=receipt.command,
                    cwd=receipt.cwd,
                    exit_code=receipt.exit_code,
                    executor_identity=receipt.executor_identity,
                    verifier_identity=receipt.verifier_identity,
                    verification_method=receipt.verification_method,
                    authority=EvidenceAuthority.INDEPENDENTLY_VERIFIED,
                )
                evidence.append(rollback_evidence)
                context.evidence_refs.append(rollback_evidence.evidence_id)
                move(
                    MissionState.TRANSITIONING,
                    "ROLLBACK_COMPLETED_VERIFIED",
                    {"skill_id": skill_id, "evidence_id": rollback_evidence.evidence_id},
                )
                continue
            if intent.kind == TransitionType.DEBUG:
                if selected_destination is None:
                    move(MissionState.BLOCKED, "DEBUG_DESTINATION_MISSING", {"skill_id": skill_id})
                    break
                continue
            if intent.kind == TransitionType.ABORT:
                move(MissionState.FAILED, "MISSION_ABORTED", {"skill_id": skill_id})
                break
            if intent.kind == TransitionType.COMPLETE:
                completion_checks = self._completion_checks(graph, evidence, context)
                if (
                    all(item in context.completed_skills for item in graph.nodes)
                    and all(completion_checks.values())
                    and not context.open_questions
                    and not context.blockers
                ):
                    move(
                        MissionState.COMPLETED,
                        "MISSION_COMPLETED",
                        {key: value for key, value in completion_checks.items()},
                    )
                else:
                    move(
                        MissionState.BLOCKED,
                        "COMPLETION_REJECTED",
                        {key: value for key, value in completion_checks.items()},
                    )
                break
            if intent.kind == TransitionType.NEXT_SKILL:
                if selected_destination is None:
                    move(MissionState.BLOCKED, "NEXT_SKILL_MISSING", {"skill_id": skill_id})
                    break
                continue
        else:
            if state == MissionState.TRANSITIONING:
                move(MissionState.BLOCKED, "STEP_LIMIT", {"max_steps": max_steps})
        return MissionRunResult(
            state=state,
            context=context,
            resolution=resolution,
            graph=graph,
            transitions=transitions,
            evidence=evidence,
            events=events,
            completion_checks=completion_checks,
        )

    @staticmethod
    def _project_context(context: MissionContext, contract: SkillContractV2) -> dict[str, Any]:
        paths = {"mission_id", "execution_id", "goal", "original_intent", *contract.required_context}
        return {path: _context_value(context, path) for path in sorted(paths)}

    def _select_destination(self, intent: TransitionIntent, ready: list[str]) -> str | None:
        allowed = [item for item in intent.candidate_destinations if item in ready]
        if allowed:
            return allowed[0]
        if intent.preferred_capability:
            for skill_id in ready:
                if intent.preferred_capability in self.catalog[skill_id].capabilities:
                    return skill_id
        return ready[0] if ready else None

    @staticmethod
    def _has_approval(approvals: list[ApprovalGrant], skill_id: str, permission: Permission) -> bool:
        return any(
            item.skill_id == skill_id and item.permission == permission and item.verified_by_engine
            for item in approvals
        )

    @staticmethod
    def _add_usage(current: TokenUsage, delta: TokenUsage) -> TokenUsage:
        return TokenUsage(
            prompt_tokens=current.prompt_tokens + delta.prompt_tokens,
            completion_tokens=current.completion_tokens + delta.completion_tokens,
            total_tokens=current.total_tokens + delta.total_tokens,
        )

    def _completion_checks(
        self,
        graph: SkillGraph,
        evidence: list[VerifiedEvidence],
        context: MissionContext,
    ) -> dict[str, bool]:
        checks: dict[str, bool] = {}
        for skill_id in graph.topological_order:
            contract = self.catalog[skill_id]
            for criterion in contract.completion_criteria:
                matching = [
                    item
                    for item in evidence
                    if item.skill_id == skill_id and item.check_id == criterion.check_id
                ]
                checks[f"{skill_id}:{criterion.check_id}"] = any(
                    item.exact_assertion == criterion.exact_assertion
                    and AUTHORITY_RANK[item.authority] >= AUTHORITY_RANK[criterion.minimum_authority]
                    for item in matching
                )
        checks["mission:no_open_questions"] = not context.open_questions
        checks["mission:no_blockers"] = not context.blockers
        return checks


def build_runtime_v2() -> RuntimeV2:
    try:
        return RuntimeV2()
    except RegistryError as exc:
        raise RuntimeV2Error(f"Registry v1 blokuje Runtime v2: {exc}") from exc
