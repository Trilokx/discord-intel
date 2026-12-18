"""Walk through fail-closed authorization and initiator-bound confirmation."""

from __future__ import annotations

import tempfile
from pathlib import Path

from discord_intel import (
    Actor,
    AuthorizationError,
    AuthorizationPolicy,
    Authorizer,
    ConfirmationService,
    SQLiteAuthorizationStore,
)


def synthetic_id(number: int) -> str:
    return str(10**16 + number)


def main() -> int:
    publisher_role = synthetic_id(101)
    initiator = synthetic_id(201)
    colleague = synthetic_id(202)
    outsider = synthetic_id(203)
    policy = AuthorizationPolicy(
        allowed_role_ids=frozenset({publisher_role}),
        allowed_commands=frozenset({"announce"}),
    )
    with tempfile.TemporaryDirectory(prefix="discord-intel-auth-example-") as temp_dir:
        store = SQLiteAuthorizationStore(Path(temp_dir) / "audit.sqlite3")
        with store:
            current_time = [1_800_000_000.0]
            service = ConfirmationService(
                Authorizer(policy),
                store,
                ttl_seconds=60,
                clock=lambda: current_time[0],
            )
            initiator_actor = Actor(user_id=initiator, role_ids=(publisher_role,))
            colleague_actor = Actor(user_id=colleague, role_ids=(publisher_role,))
            outsider_actor = Actor(user_id=outsider)

            print(
                "Unconfigured authorizer denies:",
                not Authorizer(None).authorize(initiator_actor, "announce").allowed,
            )
            print(
                "Outsider denied:",
                not Authorizer(policy).authorize(outsider_actor, "announce").allowed,
            )

            challenge = service.request_confirmation(
                initiator_actor,
                command="announce",
                action="publish-notice",
                summary="Publish a synthetic release notice",
            )

            try:
                service.execute(
                    colleague_actor,
                    challenge.token,
                    command="announce",
                    action="publish-notice",
                    action_fn=lambda _receipt: "must not run",
                )
            except AuthorizationError as error:
                print("Colleague rejected:", error.code.value, error.reason)

            result = service.execute(
                initiator_actor,
                challenge.token,
                command="announce",
                action="publish-notice",
                action_fn=lambda receipt: f"synthetic action for {receipt.action}",
            )
            print("Initiator executed:", result)

            try:
                service.confirm(
                    initiator_actor,
                    challenge.token,
                    command="announce",
                    action="publish-notice",
                )
            except AuthorizationError as error:
                print("Replay rejected:", error.code.value, error.reason)

            expired = service.request_confirmation(
                initiator_actor,
                command="announce",
                action="publish-notice",
            )
            current_time[0] += 61
            try:
                service.confirm(
                    initiator_actor,
                    expired.token,
                    command="announce",
                    action="publish-notice",
                )
            except AuthorizationError as error:
                print("Expired rejected:", error.code.value, error.reason)

            print("Audit events (newest first):")
            for event in store.recent_audit(limit=12):
                print(
                    f"  {event.event} outcome={event.outcome} "
                    f"reason={event.reason_code or 'none'} command={event.command or 'none'}"
                )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
