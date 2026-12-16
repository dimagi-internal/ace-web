"""WebSocket consumer for the opp workbench.

Route: ``ws/w/<workspace>/opps/<slug>/[runs/<run_id>/]``. The workspace is
part of the URL because an opp slug is unique only within a workspace, and
the socket must answer "may THIS user see THIS workspace's opp?".

Relays group events to connected clients and accepts multi-player decision
editing frames:
  decision.edit   -> updates shared Redis buffer, broadcasts decision.edited
  decision.revert -> removes from buffer, broadcasts decision.reverted

Authorization (docs/architecture/realtime.md § OppConsumer):

1. Joining needs the ``read`` capability in the URL's workspace. A
   non-member — and a workspace that does not exist — is closed with
   ``CLOSE_FORBIDDEN`` before accept, the same code either way, so the
   socket never confirms which workspaces exist.
2. Every write frame needs ``decisions.write``, checked LIVE on that frame
   (never cached at connect): a viewer reads the edits but cannot write the
   buffer a later decisions commit treats as authoritative.
3. Membership is re-checked LIVE before each relayed broadcast, as presence
   does on every enter: a member removed mid-session stops receiving the
   opp's edits and is disconnected, instead of listening until they close
   the tab.
4. Both the Channels group and the Redis edit-buffer key carry the
   workspace, so two workspaces with the same opp slug share neither.
"""
from __future__ import annotations

import hashlib
import json

from asgiref.sync import sync_to_async
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from apps.workspaces import permissions as perms

#: Closed before accept: not signed in. The client treats it as "sign in again".
CLOSE_UNAUTHENTICATED = 4001
#: Closed before accept (or mid-session on lost membership): no ``read`` in
#: the workspace, or no such workspace. The client does not retry.
CLOSE_FORBIDDEN = 4003


def group_name(workspace_slug: str, slug: str, run_id: str) -> str:
    """The Channels group for one opp run in one workspace.

    Hashed, not concatenated: Channels group names allow only ASCII
    alphanumerics, ``-``, ``_`` and ``.`` (max 100 chars), and a sanitised
    concatenation would let distinct (workspace, slug, run) triples collide
    onto one group — the cross-workspace leak this scoping exists to close.
    """
    ident = json.dumps([workspace_slug, slug, run_id or "default"])
    return "opp." + hashlib.sha256(ident.encode("utf-8")).hexdigest()[:48]


class OppConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        # Set before any early close: Channels still dispatches disconnect().
        self.group: str | None = None

        user = self.scope.get("user")
        if user is None or not getattr(user, "is_authenticated", False):
            await self.close(code=CLOSE_UNAUTHENTICATED)
            return

        self.user = user
        kwargs = self.scope["url_route"]["kwargs"]
        self.workspace_slug = kwargs["workspace_slug"]
        self.slug = kwargs["slug"]
        self.run_id = kwargs.get("run_id", "") or ""

        if not await self._can(perms.READ):
            await self.close(code=CLOSE_FORBIDDEN)
            return

        self.group = group_name(self.workspace_slug, self.slug, self.run_id)
        await self.channel_layer.group_add(self.group, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        await self._leave()

    async def _leave(self):
        group = getattr(self, "group", None)
        if group is not None:
            await self.channel_layer.group_discard(group, self.channel_name)
            self.group = None

    @database_sync_to_async
    def _can_sync(self, capability: str) -> bool:
        return perms.can(self.user, self.workspace_slug, capability)

    async def _can(self, capability: str) -> bool:
        # Deliberately NOT cached per connection — see module docstring.
        return await self._can_sync(capability)

    async def _still_reader(self) -> bool:
        """Live ``read`` check; on loss, leave the group and close."""
        if self.group is None:
            return False
        if await self._can(perms.READ):
            return True
        await self._leave()
        await self.close(code=CLOSE_FORBIDDEN)
        return False

    async def receive_json(self, content, **kwargs):
        msg_type = content.get("type", "") if isinstance(content, dict) else ""
        if msg_type not in ("decision.edit", "decision.revert"):
            return
        if self.group is None:
            return
        if not await self._can(perms.DECISIONS_WRITE):
            # A viewer (or a member demoted mid-session) may not write the
            # buffer. Lost membership altogether also drops the socket.
            if await self._still_reader():
                await self.send_json({
                    "event": "decision.rejected",
                    "data": {"row_id": content.get("row_id", ""), "reason": "forbidden"},
                })
            return
        if msg_type == "decision.edit":
            await self._handle_decision_edit(content)
        else:
            await self._handle_decision_revert(content)

    async def _handle_decision_edit(self, content):
        row_id = content.get("row_id", "")
        new_answer = content.get("new_answer", "")
        override_reasoning = content.get("override_reasoning", "") or ""
        if not row_id or not new_answer:
            return

        user = self.user
        email = getattr(user, "email", "")
        name = getattr(user, "display_name", "") or email

        await sync_to_async(self._write_edit)(
            row_id, new_answer, email, name, override_reasoning,
        )

        await self.channel_layer.group_send(self.group, {
            "type": "decision.edited",
            "row_id": row_id,
            "new_answer": new_answer,
            "override_reasoning": override_reasoning,
            "editor_email": email,
            "editor_name": name,
        })

    async def _handle_decision_revert(self, content):
        row_id = content.get("row_id", "")
        if not row_id:
            return

        user = self.user
        email = getattr(user, "email", "")

        await sync_to_async(self._write_revert)(row_id)

        await self.channel_layer.group_send(self.group, {
            "type": "decision.reverted",
            "row_id": row_id,
            "editor_email": email,
        })

    def _write_edit(self, row_id, new_answer, email, name, override_reasoning=""):
        from apps.opps.decisions_buffer import set_edit
        set_edit(self.workspace_slug, self.slug, self.run_id, row_id=row_id,
                 new_answer=new_answer, editor_email=email, editor_name=name,
                 override_reasoning=override_reasoning)

    def _write_revert(self, row_id):
        from apps.opps.decisions_buffer import remove_edit
        remove_edit(self.workspace_slug, self.slug, self.run_id, row_id=row_id)

    async def opp_updated(self, event):
        if not await self._still_reader():
            return
        await self.send_json({
            "event": "opp.updated",
            "data": {
                "slug": event.get("opp_slug", getattr(self, "slug", "")),
                "run_id": event.get("run_id", "") or "",
            },
        })

    async def decision_edited(self, event):
        if not await self._still_reader():
            return
        await self.send_json({
            "event": "decision.edited",
            "data": {
                "row_id": event["row_id"],
                "new_answer": event["new_answer"],
                "override_reasoning": event.get("override_reasoning", ""),
                "editor_email": event["editor_email"],
                "editor_name": event["editor_name"],
            },
        })

    async def decision_reverted(self, event):
        if not await self._still_reader():
            return
        await self.send_json({
            "event": "decision.reverted",
            "data": {
                "row_id": event["row_id"],
                "editor_email": event["editor_email"],
            },
        })
