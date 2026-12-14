"""Upload the eval datasets to LangSmith. Synthetic data only (07 §8).

Adds the cases it hasn't uploaded before, matched by case ID; it never edits or deletes anything in LangSmith.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Protocol

from .datasets import DraftingCase, PlannerCase, RetrievalCase

PREFIX = "m365-assistant"
DESCRIPTIONS = {
    "planner": "Requests to the assistant with gold RequestPlan labels (English and Arabic). Synthetic.",
    "retrieval": "Questions over the DemoCo company with the documents that answer them, plus no-answer questions.",
    "drafting": "Email drafting tasks against DemoCo emails, with code-checkable rules and planted injections.",
}


class LangSmithClient(Protocol):
    def has_dataset(self, *, dataset_name: str) -> bool: ...
    def read_dataset(self, *, dataset_name: str) -> Any: ...
    def create_dataset(self, dataset_name: str, *, description: str, metadata: dict[str, Any]) -> Any: ...
    def list_examples(self, *, dataset_id: Any) -> Any: ...
    def create_examples(self, *, dataset_id: Any, examples: list[dict[str, Any]]) -> Any: ...


def example(job: str, case: PlannerCase | RetrievalCase | DraftingCase) -> dict[str, Any]:
    if isinstance(case, PlannerCase):
        inputs: dict[str, Any] = {"text": case.text}
        outputs: dict[str, Any] = {
            "intent": case.intent,
            "language": case.language,
            "people": list(case.people),
            "time": case.time,
            "sources": list(case.sources) if case.sources is not None else None,
            "keywords": list(case.keywords),
            "target": case.target,
            "ambiguous": case.ambiguous,
        }
    elif isinstance(case, RetrievalCase):
        inputs = {"question": case.question, "user": case.user}
        outputs = {"expected": list(case.expected), "answer": case.answer}
    else:
        inputs = {"request": case.request, "kind": case.kind, "source": case.source, "language": case.language}
        outputs = {
            "include": [list(group) for group in case.include],
            "exclude": list(case.exclude),
            "missing": case.missing,
            "to": list(case.to),
        }
    metadata = {"case_id": case.id, "language": case.language, "job": job, "synthetic": True}
    return {"inputs": inputs, "outputs": outputs, "metadata": metadata}


def upload(
    client: LangSmithClient, job: str, cases: Sequence[PlannerCase | RetrievalCase | DraftingCase]
) -> tuple[str, int]:
    """Returns the dataset name and how many examples were added."""
    name = f"{PREFIX}-{job}"
    if client.has_dataset(dataset_name=name):
        dataset = client.read_dataset(dataset_name=name)
    else:
        dataset = client.create_dataset(name, description=DESCRIPTIONS[job], metadata={"synthetic": True})
    existing = {(ex.metadata or {}).get("case_id") for ex in client.list_examples(dataset_id=dataset.id)}
    new = [example(job, case) for case in cases if case.id not in existing]
    if new:
        client.create_examples(dataset_id=dataset.id, examples=new)
    return name, len(new)
