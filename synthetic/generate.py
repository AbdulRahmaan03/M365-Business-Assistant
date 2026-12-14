"""Generate DemoCo and write it as one JSON document for the mock Graph and the evals.

Usage (from the repository root):  python -m synthetic.generate [--seed N] [--out FOLDER]
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from . import filler, scenarios
from .people import (
    COMPANY,
    DOMAIN,
    EVERYONE,
    ME,
    PERSONAS,
    SITE_MEMBERS,
    SITES,
    TENANT_ID,
    TIME_ZONE,
    WINDOWS_TIME_ZONE,
)
from .world import ANCHOR, World

DEFAULT_SEED = 2027
FORMAT = 1
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "synthetic"


def build_world(seed: int = DEFAULT_SEED) -> World:
    world = World()
    scenarios.build(world)
    filler.build(world, random.Random(seed))
    problems = check(world)
    if problems:
        raise ValueError("DemoCo failed its consistency checks:\n- " + "\n- ".join(problems))
    return world


def to_document(world: World, seed: int = DEFAULT_SEED) -> dict[str, object]:
    """The JSON document the mock Graph loads. Self-contained: the app never imports this package."""
    return {
        "format": FORMAT,
        "seed": seed,
        "company": COMPANY,
        "domain": DOMAIN,
        "tenant_id": TENANT_ID,
        "time_zone": TIME_ZONE,
        "windows_time_zone": WINDOWS_TIME_ZONE,
        "personas": list(PERSONAS),
        "people": [{**asdict(p), "internal": p.internal} for p in EVERYONE.values()],
        "sites": SITES,
        "site_members": {site: list(members) for site, members in SITE_MEMBERS.items()},
        **world.to_json(),
    }


def check(world: World) -> list[str]:
    """Consistency problems, or an empty list."""
    problems: list[str] = []
    records = [*world.mails, *world.events, *world.files, *world.chats, *world.chat_messages, *world.todo,
               *world.planner]  # fmt: skip
    counts = Counter(r.key for r in records)
    problems += [f"duplicate key {key}" for key, n in counts.items() if n > 1]

    def known(where: str, *people: str | None) -> None:
        problems.extend(f"{where}: unknown person {p}" for p in people if p is not None and p not in EVERYONE)

    for mail in world.mails:
        known(mail.key, mail.sender, *mail.to, *mail.cc, *mail.unread_for, mail.reply_to)
        if not mail.to:
            problems.append(f"{mail.key}: no recipients")
        if mail.sent >= ANCHOR:
            problems.append(f"{mail.key}: sent after DemoCo's 'now'")
    for event in world.events:
        known(event.key, event.organizer, *event.attendees, *event.optional, *event.responses)
        if event.organizer in event.attendees:
            problems.append(f"{event.key}: organizer listed as an attendee")
        if set(event.responses) - set(event.attendees) - set(event.optional):
            problems.append(f"{event.key}: response from someone not invited")
    for file in world.files:
        known(file.key, file.author)
        if file.location.startswith("onedrive:"):
            known(file.key, file.location.split(":", 1)[1])
        elif file.location not in SITES:
            problems.append(f"{file.key}: unknown site {file.location}")
        if not file.created <= file.modified < ANCHOR:
            problems.append(f"{file.key}: bad created or modified time")
        if file.fmt not in {"docx", "xlsx", "pptx", "pdf"}:
            problems.append(f"{file.key}: unsupported format {file.fmt}")
    chats = {chat.key: chat for chat in world.chats}
    for chat in world.chats:
        known(chat.key, *chat.members)
        if chat.event and chat.event not in counts:
            problems.append(f"{chat.key}: unknown event {chat.event}")
    for message in world.chat_messages:
        chat = chats.get(message.chat)
        if chat is None:
            problems.append(f"{message.key}: unknown chat {message.chat}")
        elif message.sender not in chat.members:
            problems.append(f"{message.key}: sender isn't a member of {chat.key}")
        elif not chat.created <= message.sent < ANCHOR:
            problems.append(f"{message.key}: sent outside the chat's lifetime")
    for task in world.todo:
        known(task.key, task.owner)
    plans = {plan.key: plan for plan in world.plans}
    for plan in world.plans:
        known(plan.key, *plan.members)
    for task in world.planner:
        known(task.key, *task.assignees)
        plan = plans.get(task.plan)
        if plan is None:
            problems.append(f"{task.key}: unknown plan {task.plan}")
        elif task.bucket not in plan.buckets or not set(task.assignees) <= set(plan.members):
            problems.append(f"{task.key}: bucket or assignees don't belong to {plan.key}")
    fact_keys = {fact.key for fact in world.facts}
    for fact in world.facts:
        problems.extend(f"fact {fact.key}: unknown source {source}" for source in fact.sources if source not in counts)
        if not fact.questions:
            problems.append(f"fact {fact.key}: no questions")
    for record in records:
        for tag in getattr(record, "tags", []):
            if tag.startswith("fact:") and tag.removeprefix("fact:") not in fact_keys:
                problems.append(f"{record.key}: tag {tag} has no fact")
    problems.extend(f"{p.key}: address must use a reserved .example domain" for p in EVERYONE.values()
                    if not p.email.endswith(".example"))  # fmt: skip
    return problems


def summary(world: World) -> str:
    mine = [e for e in world.events if e.organizer == ME or ME in e.attendees]
    arabic = sum(1 for m in world.mails if m.lang == "ar") + sum(1 for m in world.chat_messages if m.lang == "ar")
    injections = sorted({t for r in [*world.mails, *world.events, *world.files, *world.chat_messages] for t in r.tags
                         if t.startswith("injection:")})  # fmt: skip
    questions = sum(len(f.questions) for f in world.facts)
    return "\n".join([
        f"Mail:          {len(world.mails)}",
        f"Meetings:      {sum(filler.occurrences(e) for e in mine)} on Omar's calendar "
        f"({len(world.events)} events in all)",
        f"Files:         {len(world.files)}",
        f"Chats:         {len(world.chats)} with {len(world.chat_messages)} messages",
        f"Arabic:        {arabic} mails and chat messages",
        f"Facts:         {len(world.facts)} with {questions} questions, plus {len(world.no_answer)} with no answer",
        f"Injections:    {len(injections)} kinds ({', '.join(i.removeprefix('injection:') for i in injections)})",
    ])  # fmt: skip


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synthetic.generate", description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help=f"random seed (default {DEFAULT_SEED})")
    parser.add_argument("--out", type=Path, default=OUT_DIR, help="output folder (default data/synthetic)")
    args = parser.parse_args(argv)
    world = build_world(args.seed)
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / "democo.json"
    path.write_text(json.dumps(to_document(world, args.seed), ensure_ascii=False, indent=1), encoding="utf-8")
    print(summary(world))
    print(f"Wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
