from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

OUTPUT = Path("tests/fixtures/router_corpus_v2.json")

SKILL_ALIASES = {
    "god-layer.mission-command": "mission command",
    "product.execution-design": "product flow",
    "legacy.codebase-cartography": "mapowanie kodu",
    "prompt.contract-engineering": "kontrakt promptu",
    "systems.architecture": "system architecture",
    "distributed-systems.design": "distributed systems",
    "database.data-architecture": "schema danych",
    "backend.platform-engineering": "fastapi",
    "frontend.system-engineering": "react",
    "migration.zero-downtime": "zero downtime",
    "testing.strategy": "test strategy",
    "audit.anti-shortcut": "anti shortcut audit",
    "ci.quality-gates": "quality gates",
    "security.application-defense": "appsec",
    "agents.orchestration": "agent orchestration",
    "agents.sandbox-execution": "sandbox",
    "model.reasoning-router": "reasoning budget",
    "tools.capability-broker": "capability broker",
    "cost.token-governance": "finops",
    "observability.execution-tracing": "tracing",
    "sre.reliability-engineering": "reliability",
    "incident.command": "outage",
    "git.source-of-truth": "historia repo",
    "documentation.operational-truth": "runbook",
    "release.preview": "staging",
    "release.production": "prod deploy",
    "professional.handover": "handoff",
}

POSITIVE_TEMPLATES = [
    "Please handle {alias} for this repository.",
    "Need verified {alias} with evidence.",
    "Zadanie: {alias} dla istniejącego projektu.",
    "Analyze and execute {alias} safely.",
    "Prepare a concrete {alias} result.",
    "Uruchom capability {alias} i pokaż wynik.",
]


def main() -> int:
    cases = []

    def add(
        case_id: str,
        intent: str,
        expected_skills: list[str],
        expect_abstain: bool,
        kind: str,
    ) -> None:
        cases.append(
            {
                "case_id": case_id,
                "intent": intent,
                "expected_skills": expected_skills,
                "expect_abstain": expect_abstain,
                "kind": kind,
            }
        )

    for skill_id, alias in SKILL_ALIASES.items():
        for index, template in enumerate(POSITIVE_TEMPLATES, 1):
            add(
                f"positive-{skill_id}-{index}",
                template.format(alias=alias),
                [skill_id],
                False,
                "positive",
            )

    no_skill = [
        "Write a birthday poem about a blue bicycle.",
        "What is the weather in Amsterdam tomorrow?",
        "Translate this sentence into Japanese.",
        "Plan a vegetarian dinner for four people.",
        "Tell me a joke about penguins.",
        "Create a gym workout for Sunday.",
        "Which guitar chord sounds melancholic?",
        "Summarize the plot of a public-domain novel.",
        "Suggest a color for my bedroom wall.",
        "How long should pasta cook?",
        "Napisz życzenia urodzinowe dla kolegi.",
        "Podaj przepis na naleśniki.",
        "Ułóż trasę rowerową po parku.",
        "Wyjaśnij zasady gry w szachy.",
        "Jaki film obejrzeć dziś wieczorem?",
        "Pomóż dobrać rozmiar butów.",
        "Zaproponuj nazwę dla kota.",
        "Oblicz pole koła o promieniu pięć.",
        "Jak pielęgnować roślinę doniczkową?",
        "Napisz krótką zagadkę dla dziecka.",
    ]
    for index, intent in enumerate(no_skill, 1):
        add(f"no-skill-{index}", intent, [], True, "no_skill")

    ambiguous = [
        "Improve the system somehow.",
        "Make the project better.",
        "Handle the technical work.",
        "Do the engineering task.",
        "Fix whatever is wrong.",
        "Zrób porządek w projekcie.",
        "Ogarnij warstwę techniczną.",
        "Popraw jakość rozwiązania.",
        "Zajmij się systemem.",
        "Wykonaj potrzebne prace.",
    ]
    for index, intent in enumerate(ambiguous, 1):
        add(f"ambiguous-{index}", intent, [], True, "ambiguous")

    insufficient = [
        "Do it.",
        "Continue.",
        "Fix this.",
        "Build it.",
        "Run the thing.",
        "Dalej.",
        "Napraw.",
        "Zbuduj to.",
        "Kontynuuj zadanie.",
        "Zrób jak trzeba.",
    ]
    for index, intent in enumerate(insufficient, 1):
        add(f"insufficient-{index}", intent, [], True, "insufficient_context")

    multi_aliases = [
        "fastapi",
        "react",
        "schema danych",
        "quality gates",
        "appsec",
        "tracing",
        "reliability",
        "staging",
        "runbook",
        "handoff",
    ]
    for index, alias in enumerate(multi_aliases, 1):
        add(
            f"multiple-{index}",
            f"Create a test strategy and then cover {alias} with exact evidence.",
            ["testing.strategy"],
            False,
            "multiple_skill",
        )

    for index in range(1, 11):
        add(
            f"negative-{index}",
            f"Deploy production only; exclude test planning. Request {index}.",
            ["release.production"],
            False,
            "negative",
        )

    for index in range(1, 11):
        add(
            f"conflict-{index}",
            f"Create a test strategy but deploy production only; production wins {index}.",
            ["release.production"],
            False,
            "conflict",
        )

    if len(cases) < 200 or len({item["case_id"] for item in cases}) != len(cases):
        raise RuntimeError("Corpus musi mieć co najmniej 200 unikalnych przypadków")
    required_kinds = {
        "positive",
        "ambiguous",
        "multiple_skill",
        "negative",
        "no_skill",
        "conflict",
        "insufficient_context",
    }
    counts = Counter(item["kind"] for item in cases)
    if set(counts) != required_kinds:
        raise RuntimeError(f"Brak wymaganych klas corpus: {sorted(required_kinds - set(counts))}")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"total": len(cases), "kinds": counts}, ensure_ascii=False, default=dict))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
