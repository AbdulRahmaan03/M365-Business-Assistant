"""G39–G42: To Do lists and tasks, Planner plans and tasks. Creating a task is a write."""

from __future__ import annotations

from ..types import GraphError, Json
from .base import Call, MockBase, etag, graph_time, iso, only_fields, parse_graph_time, parse_item_body, parse_when
from .state import PlanTask, TodoItem, TodoList, planner_id, short_hash

_STATUSES = {"notStarted", "inProgress", "completed", "waitingOnOthers", "deferred"}
_ASSIGNMENT = "#microsoft.graph.plannerAssignment"
_ORDER_HINT = "8585269235419181245"


class TasksMixin(MockBase):
    @staticmethod
    def todo_list_json(todo_list: TodoList) -> Json:
        return {
            "@odata.etag": etag(todo_list.id),
            "displayName": todo_list.name,
            "isOwner": True,
            "isShared": False,
            "wellknownListName": todo_list.wellknown,
            "id": todo_list.id,
        }

    @staticmethod
    def todo_task_json(task: TodoItem) -> Json:
        return {
            "@odata.etag": etag(task.id, iso(task.modified)),
            "importance": task.importance,
            "isReminderOn": False,
            "status": task.status,
            "title": task.title,
            "createdDateTime": iso(task.created),
            "lastModifiedDateTime": iso(task.modified),
            "hasAttachments": False,
            "categories": [],
            "id": task.id,
            "body": {"content": task.body, "contentType": "text"},
            **({"dueDateTime": graph_time(task.due, "UTC")} if task.due else {}),
        }

    # G39
    def list_todo_lists(self, call: Call) -> Json:
        lists = [self.todo_list_json(t) for t in self.todo_lists.values() if t.owner == call.me.key]
        return {"@odata.context": self.context(f"users('{call.me.id}')/todo/lists"), "value": lists}

    # G40
    def create_todo_task(self, call: Call) -> Json:
        todo_list = self.todo_lists.get(call.ids["list"])
        if todo_list is None or todo_list.owner != call.me.key:
            raise GraphError(404, "ErrorItemNotFound", "The specified object was not found in the store.")
        body = only_fields(call.body, {"title", "body", "dueDateTime", "importance", "status"}, "a To Do task")
        title = body.get("title")
        if not isinstance(title, str) or not title.strip():
            raise GraphError(400, "invalidRequest", "Mock: a task needs a title.")
        importance = body.get("importance", "normal")
        status = body.get("status", "notStarted")
        if importance not in {"low", "normal", "high"} or status not in _STATUSES:
            raise GraphError(400, "invalidRequest", "importance or status has a value To Do doesn't accept.")
        content, _ = parse_item_body(body.get("body"), "body")
        due = parse_graph_time(body["dueDateTime"], "dueDateTime") if "dueDateTime" in body else None
        ref, now = self.next_ref(), self.tick()
        task = TodoItem(
            "AAMkTK" + short_hash("todotask", ref), todo_list.id, title, status, importance, now, now, due, content
        )
        self.todo_items[task.id] = task
        return {"@odata.context": self.context("todoTask/$entity"), **self.todo_task_json(task)}

    # G41
    def list_plans(self, call: Call) -> Json:
        plans = [p for p in self.plans.values() if call.me.key in p.members]
        value = [
            {
                "@odata.etag": etag(plan.id),
                "createdDateTime": iso(plan.created),
                "owner": plan.group_id,
                "title": plan.title,
                "id": plan.id,
                "createdBy": {"user": {"displayName": None, "id": self.person(plan.created_by).id}},
                "container": {
                    "containerId": plan.group_id,
                    "type": "group",
                    "url": f"https://graph.microsoft.com/v1.0/groups/{plan.group_id}",
                },
            }
            for plan in plans
        ]
        return {"@odata.context": self.context("Collection(microsoft.graph.plannerPlan)"), "value": value}

    def planner_task_json(self, task: PlanTask) -> Json:
        creator = self.person(task.created_by).id
        return {
            "@odata.etag": etag(task.id),
            "planId": task.plan_id,
            "bucketId": task.bucket_id,
            "title": task.title,
            "orderHint": _ORDER_HINT,
            "assigneePriority": "",
            "percentComplete": task.percent_complete,
            "startDateTime": None,
            "createdDateTime": iso(task.created),
            "dueDateTime": iso(task.due) if task.due else None,
            "hasDescription": False,
            "previewType": "automatic",
            "completedDateTime": None,
            "completedBy": None,
            "referenceCount": 0,
            "checklistItemCount": 0,
            "activeChecklistItemCount": 0,
            "conversationThreadId": None,
            "priority": 5,
            "id": task.id,
            "createdBy": {"user": {"displayName": None, "id": creator}},
            "appliedCategories": {},
            "assignments": {
                self.person(key).id: {
                    "@odata.type": _ASSIGNMENT,
                    "assignedDateTime": iso(task.created),
                    "orderHint": _ORDER_HINT,
                    "assignedBy": {"user": {"displayName": None, "id": creator}},
                }
                for key in task.assignees
            },
        }

    # G42
    def create_planner_task(self, call: Call) -> Json:
        body = only_fields(call.body, {"planId", "bucketId", "title", "assignments", "dueDateTime"}, "a Planner task")
        plan = self.plans.get(str(body.get("planId")))
        if plan is None:
            raise GraphError(404, "NotFound", "Mock: there's no plan with this ID.")
        if call.me.key not in plan.members:
            raise GraphError(403, "Forbidden", "Mock: the user isn't a member of this plan's group.")
        title = body.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 255:
            raise GraphError(400, "BadRequest", "Mock: a Planner task needs a title of up to 255 characters.")
        bucket = body.get("bucketId", "")
        if bucket and bucket not in plan.buckets:
            raise GraphError(400, "BadRequest", "Mock: the bucket isn't in this plan.")
        assignments = body.get("assignments") or {}
        if not isinstance(assignments, dict):
            raise GraphError(400, "BadRequest", "assignments must map user IDs to plannerAssignment objects.")
        assignees = []
        for user_id, value in assignments.items():
            person = self._by_oid.get(user_id)
            if person is None or person.key not in plan.members:
                raise GraphError(400, "BadRequest", "Mock: tasks can be assigned to members of the plan's group only.")
            if not isinstance(value, dict) or value.get("@odata.type") != _ASSIGNMENT:
                raise GraphError(400, "BadRequest", f"Each assignment needs @odata.type {_ASSIGNMENT}.")
            assignees.append(person.key)
        due = parse_when(str(body["dueDateTime"]), "dueDateTime") if body.get("dueDateTime") else None
        ref, now = self.next_ref(), self.tick()
        task = PlanTask(planner_id("task", ref), plan.id, str(bucket), title, now, call.me.key, assignees, due, 0)
        self.plan_tasks[task.id] = task
        return {"@odata.context": self.context("planner/tasks/$entity"), **self.planner_task_json(task)}
