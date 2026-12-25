# Public run summary

The partner-facing review page for one run: what ACE built, the decisions it made, and what it
needs a reviewer to answer. Anyone with the URL may read it; only signed-in workspace members with
write access may change, confirm or comment. Start in `apps/opps/summary.py::build_summary_payload`
(the payload), `apps/opps/api.py` (`public_summary_router`, `_summary_viewer`, `_member_reviewer`)
and `frontend/src/pages/OppSummaryPage.tsx`. The Workbench it summarises is in
[opp-workbench.md](opp-workbench.md).

## Serving

- `GET /api/opps/public/<ws>/<opp>/runs/<run>/summary` on `public_summary_router =
  Router(auth=None)`. No leak-prevention 404 differentiation: the URL is the secret, by design.
  Page: `/opps/:workspace/:slug/runs/:runId/summary`, with tabs on the same URL (`?tab=decisions`)
  so a partner still gets ONE link (`useUrlTab`).
- **The payload is a frozen external contract — change it deliberately.** Its consumers are
  `frontend/src/api/oppSummary.ts` and the ACE plugin's anonymous auditor; both sides are pinned
  by `apps/opps/tests/test_public_surface_contract.py`. A new value in an enum (e.g. a link access
  tag) updates both in the same commit.
- **Audit anonymously before sending anyone the URL** (`/ace:run-surface-audit`).
- **A run folder with no `run_state.yaml` is a 404**, not a 200 with an empty body:
  `build_summary_payload` returns None. "The fork failed" and "the run hasn't started" must be
  distinguishable. (This doesn't contradict "pre-run is a valid state", which is about an opp with
  no runs.)
- **A read that failed is not an absence.** If the path to the run or its `run_state.yaml` could not
  be read, the answer is a 503 (`drive_unreadable`), not a 404 and not a page of "Not created". A
  failed section is named in `unreadable` (a key that is absent when everything was read), the page
  shows one notice, and the payload is not cached. See
  [opp-workbench.md](opp-workbench.md#when-drive-does-not-answer).
- **Caching:** 60s in the Django cache, four variants under separate keys (`_SUMMARY_VARIANTS`,
  `_summary_cache_key`: `team` / `partner` / `partner-ro` / `public`). The variants differ in
  CONTENT, not just presentation, so `is_member` must stay in the key. Every write calls
  `_invalidate_summary_cache` (shared with the read path so they can't drift) — a change that takes
  a minute to appear reads as a lost one. `?force=1` bypasses the Drive TTL cache, for a
  signed-in caller only.
- **Anonymous reads are rate-limited** per IP (summary and lineage share
  `PUBLIC_READ_LIMIT` / `PUBLIC_READ_WINDOW`, `api.py::_public_read_caller`), generous enough for a
  room of reviewers behind one NAT; signed-in callers, PAT agents included, are never limited.
  The URL scheme is unchanged, so shared links keep working.
- **Forwarding to a released clone:** when a `RunRelease` forwards the source run
  (`clone_api.py::forwarded_summary_target`), the source summary answers **307 with
  `Cache-Control: no-store`** to the clone's summary, and the page moves its own address. Never a
  308: forwarding is switchable, and a browser may cache a 308 forever.

## Who is reading (`_summary_viewer`)

Three separate facts, decided by capability (`apps/workspaces/permissions.py`), never by role
name:

| | owner / admin | editor | viewer | non-member |
|---|---|---|---|---|
| `viewer.is_member` | yes | yes | yes | no |
| `viewer.can_write` (`decisions.write`) | yes | yes | no | no |
| `viewer.plain` (no `summary.team_view` → partner view) | no | yes | yes | yes |
| private review ledgers (`feedback`) | yes | yes | yes | **omitted** |
| claim audit `evidence` | yes | no | no | no |

Key presentation off `plain` and write controls off `can_write` — **never off `is_member`**.
Editors are how `/ace:release` invites reviewers, so they get the partner view.

- **Partner view** (`plain`): an orientation block at the top of the Overview
  (`components/opps/summary/SummaryOrientation.tsx` — who drafted it, what we need, how to respond,
  who reads replies, LLO/FLW/Connect defined); plain stage names, never phase numbers (decision
  groups use `stage_label`); the top bar drops the run id; plain deep QA; lineage in plain words.
- **Private ledgers follow MEMBERSHIP, claim evidence follows the team view.** A private review's
  ledger is removed for a non-member on confidentiality grounds (`summary._read_feedback`) — the
  one exception to "every link is served to everyone".

## Links: shown and tagged, never hidden

Every link is served to everyone, each declaring its own `access` in the payload; `viewer.plain`
only decides whether the page draws the tag. Hiding a gated link from an outsider understates the
run; letting it 404 makes it indistinguishable from "doesn't exist". Do not reintroduce a flag
that changes WHICH links are served.

Values (`summary.py`, the `ACCESS_*` constants and the comment block above them):

- **Non-Drive links are classified from the opp's tenancy** (`apps/opps/tenancy.py::TenancyAccess`):
  inside the opp's own tenancy ⇒ `reviewer` (no tag — `/ace:release` grants it); ACE's shared
  tenants, the OCS console and anything outside the tenancy ⇒ `admin`, meaning "a reviewer of this
  run will never get access". A published walkthrough is `public` unless it is a canopy-web
  operator URL (`_derive_walkthrough_access`).
- **Drive links are MEASURED from the file's ACL** (`LinkAccessReader`, one batched concurrent read
  per payload, primed before the section readers run): an `anyone` permission ⇒ `public`, anything
  else ⇒ `admin` on every tenancy (`/ace:release` shares no Drive file); an unreadable ACL ⇒
  `unknown`, rendered as "access unverified". Never `public` on a guess (an untagged link reads as
  "anyone can open this") and never `admin` on a guess. The check is on permission `type` alone
  (`commenter` counts).
- **Use `permissions.list`, not `files.get(fields="permissions")`** (`DriveClient.link_shared`):
  the latter returns an empty list for every file on the ACE shared drive.
- **Never fix a mislabelled link by changing the document's sharing** — disclosure is the
  operator's call; the page's job is to say what is true.
- Working artifacts nobody shares (`decisions.yaml`) are rendered as CONTENT, not linked: a tag on
  a link nobody can open is not a substitute for the information.

### The OCS `embed_key` is served anonymously — deliberately

The `assistant` block carries the chatbot's `embed_key` (`summary._read_assistant`). The OCS
widget (`components/opps/summary/OcsWidgetMount.tsx`) authenticates in the browser with it, so any
key the widget can use is readable by the page's reader; dropping it removes the "Need help?"
assistant, and "serve the key only when the widget renders" is a no-op. The key authorises starting
chat sessions against that one chatbot — not reading transcripts or other bots — but third-party
sessions land in the same session list QA reads, and OCS's rate limits on widget sessions are
unknown. The real fixes are OCS-side (a server-minted per-conversation token, or origin-locked keys
+ rate limits). Don't quietly delete the widget.

## What the page reads

`summary.py`'s module docstring maps every block it reads. It projects
`run_state.yaml`'s `phases.<phase>.products.*` plus `opp.yaml` identity, and never parses a markdown
body for structured data; older runs without a block render that section empty. Three things are
read from Drive by path because no pointer exists:

- **`decisions.yaml`** — its content is the review surface (decisions and open asks).
- **Deep QA** (`_read_deep_qa`) renders only when `/ace:qa-deep` actually ran, detected by its
  verdict files' presence — qa-deep writes nothing to `run_state.yaml` on purpose, so presence is
  the only honest signal.
- **Claims** (`_read_claims`): the run's frozen claim set, "What changed because you asked", with
  verdicts `MET` / `UNMET` / `NOT REACHED` / `INDETERMINATE` (plugin `lib/run-claims.ts`). An
  unknown verdict is carried as "no verdict", never coerced.

Phase state on the page is three-way (`_read_stage`): a `status: skipped` phase is neither started
nor pending — `stage.skipped[]` carries its sections with a plain reason and `stage.label` ignores
it; a phase that ran without a clean verdict lands in `stage.caveats[]`, one plain line per section
it owns (Phase 3 excluded — `build` already qualifies it); `stage.paused` replaces "In progress" on
a run that stopped by design.

## Decisions tab — the only place a reviewer is asked anything

- **Groups** (in order): "Confirm before launch" (`review_ask: recommended-confirmation`, always
  open, on top); "Answer before <stage>" (one per `needed_by`, `review_ask: required-before`; the
  inline `required-before: award` form is folded server-side by `apps/opps/parsers.py::decision_extras`);
  the choices ACE made, by phase (phases start open); a collapsed "Not needed for this pilot"
  (`status: deferred`, with `revisit_when`). `audience: internal` and superseded rows sit behind
  toggles; superseded rows are served (marked `superseded_by`) but never counted in `total` /
  `counts`. One decision, one home — a row in the confirm group is not repeated in its phase.
- Each ask shows `owner` and `answer_channel` plainly (`solicitation:<id>` = answered through the
  call for implementing organisations; the id is members-only).
- **What the reviewer must DO leads, not ACE's uncertainty.** `conflicting` is a quiet per-row note
  ("ACE's sources disagreed"), never a badge, jump list or count. The Overview headline counts
  outstanding confirmations; its "Questions for you" line and the orientation block count from the
  rows (`askCounts`) and point at the Decisions tab.
- **Open asks are a FILTER of the run's own `decisions.yaml`, never a second store.**
  `summary._open_asks` tallies unanswered `review_ask` rows and `deferred` rows; "answered" =
  `overridden` / `human-decided` or a saved ruling in `decision-overrides.yaml`. The legacy
  `open-questions.md` ledger and a generated `open-asks.yaml` are not read, rendered, cloned or
  forked — *enforced by* `apps/opps/tests/test_no_legacy_ask_ledger.py`.
- **Row display:** rows show `plain_question` / `plain_value` when ACE wrote them, with the exact
  question/option in the expanded detail; a row whose headline is ACE's `plain` sentence and has no
  `plain_value` shows no raw value line. Nothing in a row header truncates (question and answer
  wrap).
- **Phase labels come from the plugin registry but may not overrule the run**
  (`_registry_label_agrees`): the registry's display name is used only when every word of the row's
  own tag appears in it, and the ordinal always comes from the tag. After a pipeline re-order a
  by-ordinal projection would publish a confident, wrong provenance.
- **One row design everywhere:** the summary renders the Workbench's own components
  (`components/opps/decisions/DecisionRow.tsx`, `DecisionAnswerEditor.tsx`, `DecisionSection`,
  `OptionPills`) at the console type scale. The Workbench is the reference; the summary differs
  only in staging (write-through, no shared buffer), copy `voice` (`partner` vs `console` — copy is
  keyed by voice, independent of commit mode; `aria-label`s stay identical), and layout (single
  column of collapsible phase sections).

## Writes: change, confirm, comment

All three need **a signed-in workspace member with `decisions.write`**, gated server-side in
`api.py::_member_reviewer`: no session → 401 (the page shows "Sign in to edit"); a failed CSRF
check → 403 (the router is `csrf_exempt`, so the token is what stops a third-party page filing a
change under a member's name, `public_input.session_identity_is_trustworthy`); a non-member → 403;
a `viewer` → 403. The identity on every write is the session user, never a typed name
(`decided_by_verified: true`).

- **Change / confirm** (`POST …/decisions/{id}/edit`, `public_decision_edit`) writes the SAME
  `<opp>/inputs/decision-overrides.yaml` the Workbench writes, through the same merge, serializer
  and row builder (`apps/opps/decision_overrides.py::apply_decision_edit`). `confirm: true` is
  stored as `confirmed: true`, distinct from a change (a confirmed AI default is inert for the next
  run but survives the merge so the page can say "confirmed by"). The POST returns the merged row
  so the page re-renders at once. File rules (schema_version 1, additive fields, derived history,
  reverts kept as rows): [opp-workbench.md](opp-workbench.md#editing-decisions-in-the-workbench).
- **Comment** (`POST …/decisions/{id}/reactions`, `apps/opps/reactions.py`) is discussion, not an
  answer: it is written as a plugin `skills/feedback-ledger` record at
  `<opp>/feedback/<YYYYMMDD>-public-<reviewer>.yaml` — NOT a gate decision (wrong grain, and
  `run_state.yaml` belongs to the plugin) and NOT an override. The record must conform to the
  plugin's STRICT `FeedbackRecordSchema` (no extra keys), so everything is encoded in existing
  fields: `channel: other`, `anchor` = `decision:<id> · <question>`, item `id` = the decision id.
  **The `public` slug segment is load-bearing**: private reviews (email, meeting, gdoc) land in the
  same folder, and `read_reactions` republishes only `public` records
  (`test_reactions.py::test_a_privately_captured_review_is_never_republished`). Reactions ride the
  summary payload rather than a second fetch, so the page never renders a false empty state.
- Edits and comments coexist on every row: an edit asserts a value the next run builds from; a
  comment asks without asserting and renders as UNROUTED in the ledger until someone acts on it.

Refusals and abuse controls on both write paths:

- **A decision id the run's `decisions.yaml` doesn't carry is refused, not stored** — an override
  for an id no run raises is a silent no-op, and a comment ref would dangle.
- **HTML is rejected, not stripped**; control characters are stripped; lengths are capped twice
  (the schema before any Drive round-trip, then the writer) — `apps/opps/public_input.py`.
- One shared per-IP budget across both endpoints (`api.py::_enforce_public_write_budget`), burst +
  daily, **fail-open** on a cache blip; plus per-record and per-run item ceilings on comments and
  `MAX_HISTORY_PER_ROW` on edits, so a rotated address still hits a ceiling.
- Writes go through `CachedDriveClient(bypass=True)` and invalidate the summary cache.
