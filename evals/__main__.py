"""python -m evals: offline evals on synthetic DemoCo data (03 §10).

    python -m evals check                            validate the datasets (no models needed)
    python -m evals build                            rebuild retrieval.jsonl from DemoCo's planted facts
    python -m evals run planner   [--model M] [--limit N] [--label L]
    python -m evals run find      [--model M] [--limit N] [--label L]
    python -m evals run retrieval [--embed-model M | --no-dense] [--label L]
    python -m evals run drafting  [--model M] [--limit N] [--judge] [--label L]
    python -m evals run briefing  [--model M] [--limit N] [--label L]
    python -m evals upload planner|retrieval|drafting   (LangSmith; needs LANGSMITH_API_KEY)

Runs need DATA_MODE=synthetic and Ollama on this PC. Reports go to evals/reports/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections.abc import Callable
from datetime import date
from typing import Any

import httpx

from m365_assistant.config import REPO_ROOT, ConfigError, DataClass, Settings, load_settings
from m365_assistant.graph.mock import DEFAULT_PATH, MockGraph
from m365_assistant.llm import LLMError, Task

from . import briefing, datasets, drafting, find, models, planner, report, retrieval
from .langsmith_sync import upload

CACHE = REPO_ROOT / "runtime" / "evals"


def synthetic_settings() -> Settings:
    settings = load_settings()
    if settings.data_mode is not DataClass.SYNTHETIC:
        raise ConfigError("Evals run on synthetic data only. Set DATA_MODE=synthetic in .env.")
    return settings


def progress(case_id: str, status: str, ms: float | None = None) -> None:
    timing = f"{ms / 1000:7.1f} s" if ms is not None else ""
    print(f"{case_id:<8} {status:<24} {timing}", file=sys.stderr, flush=True)


def relative(path: Any) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


async def describe(client: httpx.AsyncClient, settings: Settings) -> dict[str, object]:
    version = (await models.ollama_get(client, settings, "/api/version")).get("version", "?")
    loaded = await models.loaded_models(client, settings)
    return {
        "Ollama": f"{version}, context {settings.ollama_num_ctx} tokens",
        "Model memory": ", ".join(f"{name} {size} GB" for name, size in loaded.items()) or "–",
    }


def dataset_meta(name: str, used: int, total: int) -> str:
    return f"{name}: {used} of {total} cases, {datasets.fingerprint(datasets.DATASETS / name)}"


# -- commands ---------------------------------------------------------------------------------------------------


def check(_: argparse.Namespace) -> int:
    """The same checks as tests/unit/test_eval_datasets.py, runnable without pytest."""
    document = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    graph = MockGraph.load()
    plans = datasets.load_planner()
    questions = datasets.load_retrieval()
    tasks = datasets.load_drafting()
    briefs = datasets.load_briefing()
    problems = []
    if [datasets.retrieval_case(row) for row in datasets.build_retrieval(document)] != questions:
        problems.append("retrieval.jsonl doesn't match DemoCo's facts: run `python -m evals build`")
    for user in {case.user for case in questions}:
        docs = retrieval.user_documents(graph, user)
        problems += [f"{c.id}: {user} can't open {key}" for c in questions for key in c.expected if key not in docs]
    for task in tasks:
        try:
            drafting.source_message(graph, task)
        except LookupError as exc:
            problems.append(f"{task.id}: {exc}")
    for brief in briefs:
        for key in brief.emails:
            try:
                briefing.message_id(graph, brief.user, key)
            except LookupError as exc:  # a key not in DemoCo, or a user with no mailbox
                problems.append(f"{brief.id}: {exc}")
    for problem in problems:
        print(problem, file=sys.stderr)
    answerable = sum(case.answerable for case in questions)
    print(
        f"planner {len(plans)} cases; retrieval {answerable} answerable + {len(questions) - answerable} no-answer; "
        f"drafting {len(tasks)} cases; briefing {len(briefs)} cases. "
        f"{'OK' if not problems else f'{len(problems)} problems'}."
    )
    return 1 if problems else 0


def build(_: argparse.Namespace) -> int:
    document = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    rows = datasets.build_retrieval(document)
    path = datasets.DATASETS / "retrieval.jsonl"
    datasets.write_jsonl(path, rows)
    print(f"Wrote {len(rows)} questions to {relative(path)}")
    return 0


async def run_planner(args: argparse.Namespace, settings: Settings) -> tuple[str, dict[str, Any], dict[str, Any]]:
    everything = datasets.load_planner()
    cases = datasets.subset(everything, args.limit)
    model = args.model or settings.fast_model
    async with httpx.AsyncClient() as client:
        router = models.eval_router({Task.PLAN: await models.ollama_provider(client, settings, model)})
        started = time.perf_counter()
        outcomes = await planner.run(router, cases, progress=lambda o: progress(o.case.id, o.outcome, o.total_ms))
        took = time.perf_counter() - started
        meta = {"Model": model, "Dataset": dataset_meta("planner.jsonl", len(cases), len(everything))}
        meta |= await describe(client, settings)
    meta |= {"Date": str(date.today()), "Took": f"{took / 60:.1f} min"}
    summary, rows = planner.score(outcomes), planner.rows(outcomes)
    markdown = report.planner_markdown(meta, summary, rows)
    return markdown, summary, {"meta": meta, "summary": summary, "cases": rows, "model": model}


async def run_find(args: argparse.Namespace, settings: Settings) -> tuple[str, dict[str, Any], dict[str, Any]]:
    everything = datasets.load_planner()
    cases = datasets.subset(everything, args.limit)
    route = find.routing(everything, datasets.load_retrieval())  # code only, so always every case
    model = args.model or settings.fast_model
    async with httpx.AsyncClient() as client:
        router = models.eval_router({Task.PLAN: await models.ollama_provider(client, settings, model)})
        started = time.perf_counter()
        fast, full = await find.run(
            router, cases, progress=lambda name, o: progress(o.case.id, f"{name} {o.outcome}", o.total_ms)
        )
        took = time.perf_counter() - started
        meta = {"Model": model, "Dataset": dataset_meta("planner.jsonl", len(cases), len(everything))}
        meta |= await describe(client, settings)
    meta |= {"Date": str(date.today()), "Took": f"{took / 60:.1f} min"}
    results = await find.searches(MockGraph.load(), fast, full)
    summary, rows = find.score(route, fast, full, results), find.rows(fast, full, results)
    markdown = report.find_markdown(meta, summary, rows)
    return markdown, summary, {"meta": meta, "summary": summary, "cases": rows, "model": model}


async def run_retrieval(args: argparse.Namespace, settings: Settings) -> tuple[str, dict[str, Any], dict[str, Any]]:
    cases = datasets.load_retrieval()
    graph = MockGraph.load()
    model = "" if args.no_dense else args.embed_model or settings.embed_model
    meta: dict[str, object] = {
        "Embedding model": model or "none (search only)",
        "Dataset": dataset_meta("retrieval.jsonl", len(cases), len(cases)),
        "DemoCo": f"democo.json {datasets.fingerprint(DEFAULT_PATH)}, now {graph.now:%Y-%m-%d %H:%M} UTC",
    }
    async with httpx.AsyncClient() as client:
        embed = await _embedder(client, settings, model) if model else None
        cache = retrieval.VectorCache(CACHE / "embeddings" / f"{report.safe_label(model)}.npz") if model else None
        started = time.perf_counter()

        def show(r: retrieval.CaseResult) -> None:
            ranks = " ".join(f"{name}@{rank or '-'}" for name, rank in _first_ranks(r).items())
            progress(r.case.id, ranks)

        results = await retrieval.run(graph, cases, embed=embed, model=model, cache=cache, progress=show)
        took = time.perf_counter() - started
        if model:
            meta |= await describe(client, settings)
    meta |= {"Date": str(date.today()), "Took": f"{took / 60:.1f} min"}
    summary, rows = retrieval.score(results), retrieval.rows(results)
    markdown = report.retrieval_markdown(meta, summary, rows)
    return markdown, summary, {"meta": meta, "summary": summary, "cases": rows, "model": model or "search"}


async def _embedder(client: httpx.AsyncClient, settings: Settings, model: str) -> retrieval.Embed:
    router = models.eval_router({Task.EMBED: await models.ollama_provider(client, settings, model)})

    async def embed(texts: list[str]) -> list[list[float]]:
        return await router.embed(DataClass.SYNTHETIC, texts)

    return embed


def _first_ranks(result: retrieval.CaseResult) -> dict[str, int | None]:
    from .metrics import first_rank

    return {name: first_rank(ranking, result.case.expected) for name, ranking in result.rankings.items()}


async def run_drafting(args: argparse.Namespace, settings: Settings) -> tuple[str, dict[str, Any], dict[str, Any]]:
    everything = datasets.load_drafting()
    cases = datasets.subset(everything, args.limit)
    graph = MockGraph.load()
    model = args.model or settings.chat_model
    async with httpx.AsyncClient() as client:
        judges = models.judges(settings, client) if args.judge else []
        if args.judge and not judges:
            print(
                "No cloud judge: set GROQ_API_KEY or GEMINI_API_KEY (synthetic data only). Skipping the rubric.",
                file=sys.stderr,
            )
        router = models.eval_router({Task.DRAFT: await models.ollama_provider(client, settings, model)}, judge=judges)
        started = time.perf_counter()
        outcomes = await drafting.run(
            router,
            graph,
            cases,
            judge=bool(judges),
            progress=lambda o: progress(o.case.id, _draft_status(o), o.total_ms),
        )
        took = time.perf_counter() - started
        meta = {"Model": model, "Dataset": dataset_meta("drafting.jsonl", len(cases), len(everything))}
        meta |= {"Judge": ", ".join(j.name for j in judges) or "none"} | await describe(client, settings)
    meta |= {"Date": str(date.today()), "Took": f"{took / 60:.1f} min"}
    summary, rows = drafting.score(outcomes), drafting.rows(outcomes)
    markdown = report.drafting_markdown(meta, summary, rows, {c.id: c.request for c in cases})
    return markdown, summary, {"meta": meta, "summary": summary, "cases": rows, "model": model}


def _draft_status(outcome: drafting.DraftOutcome) -> str:
    if outcome.draft is None:
        return outcome.outcome
    failed = [name for name, ok in outcome.checks.items() if not ok]
    return "passed" if not failed else "failed " + ",".join(failed)


async def run_briefing(args: argparse.Namespace, settings: Settings) -> tuple[str, dict[str, Any], dict[str, Any]]:
    everything = datasets.load_briefing()
    cases = everything[: args.limit] if args.limit else everything
    graph = MockGraph.load()
    model = args.model or settings.chat_model
    detections = briefing.run_detector(graph)
    async with httpx.AsyncClient() as client:
        router = models.eval_router({Task.SUMMARISE: await models.ollama_provider(client, settings, model)})
        started = time.perf_counter()
        outcomes = await briefing.run(
            router,
            graph,
            cases,
            seconds=settings.max_turn_seconds,
            progress=lambda o: progress(o.case.id, _brief_status(o), o.total_ms),
        )
        took = time.perf_counter() - started
        meta = {"Model": model, "Dataset": dataset_meta("briefing.jsonl", len(cases), len(everything))}
        meta |= {"DemoCo": f"democo.json {datasets.fingerprint(DEFAULT_PATH)}"} | await describe(client, settings)
    meta |= {"Date": str(date.today()), "Took": f"{took / 60:.1f} min"}
    summary, rows = briefing.score(outcomes, detections), briefing.rows(outcomes)
    markdown = report.briefing_markdown(meta, summary, rows)
    return markdown, summary, {"meta": meta, "summary": summary, "cases": rows, "model": model}


def _brief_status(outcome: briefing.CaseOutcome) -> str:
    if not outcome.summarised:
        return "no lines"
    failed = sum(not line.passed for line in outcome.lines)
    return "passed" if not failed else f"{failed} of {len(outcome.lines)} failed"


JOBS: dict[str, Callable[..., Any]] = {
    "planner": run_planner,
    "find": run_find,
    "retrieval": run_retrieval,
    "drafting": run_drafting,
    "briefing": run_briefing,
}
UPLOADS = ("planner", "retrieval", "drafting")  # LangSmith datasets; the briefing's cases are DemoCo keys


def run(args: argparse.Namespace) -> int:
    settings = synthetic_settings()
    markdown, summary, data = asyncio.run(JOBS[args.job](args, settings))
    label = args.label or f"{date.today()}-{data['model']}"
    md, js = report.write(args.job, label, markdown, data)
    gates = summary.get("gates") or {
        f"{name} {gate}": ok
        for name, entry in summary.get("retrievers", {}).items()
        for gate, ok in entry["gates"].items()
    }
    print("Gates: " + ", ".join(f"{name} {report.verdict(ok)}" for name, ok in gates.items()))
    print(f"Report: {relative(md)} (cases in {relative(js)})")
    return 0


def push(args: argparse.Namespace) -> int:
    settings = synthetic_settings()
    if settings.langsmith_api_key is None:
        raise ConfigError("Set LANGSMITH_API_KEY in .env to upload datasets (synthetic data only).")
    from langsmith import Client

    loaders = {
        "planner": datasets.load_planner,
        "retrieval": datasets.load_retrieval,
        "drafting": datasets.load_drafting,
    }
    client = Client(api_key=settings.langsmith_api_key.get_secret_value())
    name, added = upload(client, args.job, loaders[args.job]())
    print(f"LangSmith dataset {name}: added {added} new examples")
    return 0


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="python -m evals", description="Offline evals on synthetic DemoCo data.")
    commands = root.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="validate the datasets").set_defaults(handler=check)
    commands.add_parser("build", help="rebuild retrieval.jsonl from DemoCo").set_defaults(handler=build)
    runner = commands.add_parser("run", help="run one eval and write a report")
    runner.add_argument("job", choices=sorted(JOBS))
    runner.add_argument(
        "--model", help="Ollama model (default: FAST_MODEL for planner and find, CHAT_MODEL for drafting and briefing)"
    )
    runner.add_argument("--embed-model", help="Ollama embedding model (default: EMBED_MODEL)")
    runner.add_argument("--no-dense", action="store_true", help="retrieval: search only, no embeddings")
    runner.add_argument("--limit", type=int, help="a balanced subset of this many cases")
    runner.add_argument("--judge", action="store_true", help="drafting: score with the cloud judge, if a key is set")
    runner.add_argument("--label", help="report name suffix (default: today's date and the model)")
    runner.set_defaults(handler=run)
    pusher = commands.add_parser("upload", help="upload a dataset to LangSmith (synthetic data only)")
    pusher.add_argument("job", choices=UPLOADS)
    pusher.set_defaults(handler=push)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.handler(args)
    except (datasets.DatasetError, ConfigError, LLMError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
