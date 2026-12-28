"""Диспетчерская, планы, списки заявок и публичная доска."""

from . import access
from .common import hidden
from .tasks_board import before_delivery, board, board_count, can_board, revoke, tick, watch

__all__ = [
    "before_delivery",
    "board_count",
    "can_board",
    "command",
    "gate",
    "query",
    "read",
    "revoke",
    "tick",
]


def gate(parts, b):
    return "member" if parts == ["board"] else "admin"


def read(c, parts):
    access.allow(c, gate(parts, {}), conceal=True)
    match parts:
        case ["board"]:
            return board(c)
        case ["overview"]:
            from .tasks_plan import overview

            return overview(c)
        case ["desk"]:
            from .tasks_desk import desk

            return desk(c)
        case ["state"]:
            from .tasks_state import state

            return state(c)
        case ["person", uid]:
            from .tasks_state import person_card

            return person_card(c, uid)
        case ["meta"]:
            from .tasks_orders import metadata

            return metadata(c)
    hidden()


def query(c, b):
    access.allow(c, "admin", conceal=True)
    match b.get("view"):
        case "applicants":
            from .tasks_orders import applicants

            return applicants(c, b)
        case "orders" | "search":
            from .tasks_orders import orders

            return orders(c, b)
        case "day" | "week" | "tasks" | "digest":
            from .tasks_plan import plan

            return plan(c, b)
        case "assignment":
            from .tasks_desk import proposed_assignment

            return proposed_assignment(c, b)
        case "desk":
            from .tasks_desk import preview

            return preview(c, b)
    hidden()


def command(c, method, parts, b):
    access.allow(c, gate(parts, b))
    match method, parts:
        case "POST", ["board"]:
            return watch(c, b)
        case "POST", ["desk"]:
            from .tasks_desk import change

            return change(c, b)
        case "POST", ["take"]:
            from .tasks_desk import take

            return take(c, b)
        case "POST", ["preferences"]:
            from .tasks_orders import preferences

            return preferences(c, b)
    hidden()
