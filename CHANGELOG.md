# Changelog

All notable changes to Echo are recorded here. The format follows Keep a Changelog, and versions follow semantic versioning (0.x until the first public release).

## Keeping this up to date

Every change adds a line under the current version heading (the newest one, marked "in progress") in the same change, in the group that fits: Added, Changed, Fixed, Removed or Security. Write it for someone running Echo, not as a commit message.

Until the first public release the major version stays 0. Each feature gets its own minor version (0.6.0, 0.7.0), and a fix shipped on its own between features gets the next patch version (0.6.1). When a version is finished, replace "in progress" with the date, set `version` in `backend/pyproject.toml` and `web/package.json` to it, and open the next heading above it marked "in progress" when work on the next one starts.

## 0.26.2 (2026-12-22)

### Fixed
- A review that proposes changing a note, skill or `AGENTS.md` must give the new text, and is asked again when it does not. Small models often left it out, and the change was dropped.
- A standing rule you state while correcting the agent ("we never use print here") is proposed even when the agent has already followed it in that chat. Small models proposed nothing.
- A review that calls a new note, skill or `AGENTS.md` an update no longer has it dropped. It is proposed as new.

## 0.26.1 (2026-12-22)

### Fixed
- A chat open in two tabs shows a message sent from the other one, and follows its reply. It showed only after a reload.
- A reply's steps name files by their path in the workspace, not by their full path in the sandbox. Replies from before this keep the full path.
- Code text in Vietnamese and some Cyrillic letters uses its own font again. The page's security policy refused the font files that the build had put inside the stylesheet.

## 0.26.0 (2026-12-22)

### Added
- `GET /api/chats` lists your chats in every workspace, most recently used first, and searches their titles and workspace names (`q`). Each says whether it is running and whether it waits for your approval.
- `GET /api/agents/{id}/chats/{chat}/usage` gives what a chat's turns used and cost.
- A turn that changed files sends a `changed` event after its ending, with each file's lines added and removed. It is stored with the turn, and comes after the reply so it delays nothing. A turn's signals carry the same counts.
- The sidebar lists your chats from every workspace, with those working or waiting for approval at the top. It refreshes every 5 seconds while a chat runs and every 30 seconds otherwise, and not while the page is hidden.
- Search for chats and workspaces from any page, with Ctrl+K or Cmd+K.
- The home screen can start a chat in a workspace you already have.
- An Overview panel shows what the chat used and cost, changed files, storage, what is running, and switches for the workspace's connectors.
- A card under a reply lists the files it changed, with the lines added and removed.

### Changed
- Overview, Files, Preview and Learned open one at a time from a rail on the right edge of a chat. The terminal opens under any of them, or with none, and stays connected as panels open and close. Skills and notes are together in Learned.
- A server that starts listening puts a dot on the Preview button instead of opening a tab beside your files.
- The steps of a finished reply fold into one line. What the agent wrote, and calls that were denied or timed out, stay in view.
- On a phone, panels open over the chat, and Back returns to it.
- Unsent text is kept for each chat instead of each workspace.
- Credentials, Connectors and Usage moved from the sidebar to the account menu. Renaming and deleting a workspace moved to the menu at the top of a chat.
- New dark and light colors, in the app and the guide.

## 0.25.0 (2026-12-22)

### Added
- Held or missed: every change kept from a proposal (an add, update or merge) is watched after it goes live. When a later review finds you correcting the agent about the very thing the change was meant to fix, it marks the change missed, quoting your words; the miss is kept only if your words are in a turn under review that started after the change went live. A change goes held once 5 later turns of the workspace, in at least 2 chats, were reviewed with no miss. Outcomes never change once set; fixing a missed change makes a new ledger entry that is watched again. Reviews see the changes kept earlier (up to 20) and a missed one with your words, and propose updating or retiring it rather than adding another item. Ledger entries carry `outcome`, and `GET /ledger?outcome=` takes `watching`, `missed` or `held`. Run migration `0014`, which adds the ledger's `outcome` column; existing entries start as watched.

### Changed
- The reviewer is asked for proposals, checks and misses each time, told to name a miss even when it also updates the item, to draft a check when code can grade the correction, and to leave the one-off part of a message out of what is kept.

### Fixed
- A drafted check that names the message with your correction is made from the turn before it, the one you corrected, so replaying it no longer gives the agent the answer.
- `POST /chats/{chat_id}/review` right after a reply no longer leaves that reply out: it waits for the reply to be saved, and answers 409 `chat_busy` while one is still running.
- Stored turns carry their number `n`, which making a check by hand (`turn_n`) needs and nothing returned.
- Workspaces work again after the sandbox container is stopped and started, or restarted by Docker or a reboot. Leftover network namespace files made every command in an existing workspace fail until the container was recreated. Rebuild the runner image.
- The learning eval waits until a teaching chat's last turn is stored before asking for its review. It could ask too early, and the review then left out the user's correction and was skipped.
- The jail test for read-only user skills no longer fails on its own missing line break.

## 0.24.0 (2026-12-09)

### Added
- A workspace can have a gate setting (`gate` on `PATCH /api/agents/{id}`): the key, model and effort that check learned changes before they go live, one budget per gate run (`max_cost_usd` for a model with a known price, else `max_tokens`), the MCP servers gate trials may call, and `on_new_model`. A key that is not yours is refused (`gate_invalid`), as is a dollar budget for a model without a price (`price_unknown`). Run migration `0013`, which also adds the gate's columns on proposals, the ledger and check runs; existing check runs are recorded as started by hand.
- The promotion gate. Accepting a learned skill, `AGENTS.md` rule or anything in your own scope starts a gate run when the workspace has a gate setting and saved checks: every saved check runs 3 times on the current state and 3 times with the change. The accept answers 202 with the proposal, now `gating`. The change goes live only if every check finished, the share of checks passing all 3 trials is not lower with it, and no check that passed without it fails with it; the content, scope and load you accepted with are applied then, after the same stale, name and budget checks as an accept. Otherwise the proposal is `held` with the reason, naming the checks. A held proposal can be rejected, accepted again (another gate run) or accepted with `override_reason`. Rejecting a gating proposal stops its run. With no gate setting, no saved checks, or for a note in your scope that loads only after a failure, the change goes live at once marked ungated with the reason. Workspace notes are not gated. Each ledger entry records the gate's result (`passed`, `overridden` or `ungated`) with its reason, run and each arm's share of checks passing. New errors: `proposal_gating`, `gate_key_missing`.
- Check runs record what started them (`trigger`: `manual`, `gate` or `new_model`) and, for a gate run, its `proposal_id`. Gate and new-model runs queue behind a running one instead of being refused, and leave out MCP servers the gate setting does not name.
- Gate trials run on a frozen copy: both arms start from the workspace's current learned files, notes and your own skills, copied under the trial's id, and only the `with` arm has the change applied, through the same checks and code as an accept. Your real notes and skills are never touched by a trial. The runner's workspace delete also removes skills stored under a deleted copy's id; rebuild the runner image.
- New-model check runs: with `on_new_model` in the gate setting, the first turn on a model no check run of the workspace has used starts one run of every saved check on that model, with the turn's key and effort and the gate's budget and MCP servers. It is a report only and changes nothing. Two turns starting together make one run. A dollar budget for a model without a price stores the run as failed with the reason, so it is not tried again on every turn.

### Changed
- `GET /proposals?status=` also takes `gating` and `held`, and a held proposal reports whether it went stale.

## 0.23.0 (2026-12-08)

### Added
- The runner can fill a new workspace with a tree from another workspace's git (`POST /workspaces/{id}/copy`), with that workspace's current learned files or with none. Git reads the tree through a scratch repository inside the source's jail, so nothing the agent wrote in its git config or hooks runs.
- Check runs and their trials are stored (`check_runs`, `check_trials`). Run migration `0012`.
- Graders for check runs: commands and file rules run in the trial's copy, with file text compared by the api and never put in a shell command; `unchanged` compares with a hash taken before the agent started; forbidden tools are read from the trial's recorded calls, subagents included; a rubric is judged by a model, and a judge that does not answer makes the trial an error, not a fail.
- An agent can be built for a check run's trial: it works in the trial's copy, keeps no session, has no remember tool and asks no approvals. With the learned items it reads the workspace's and your notes read only and loads your skills; without them it loads no notes and no skills of yours.
- Check runs run in the api's background, so they continue with the page closed. Each trial gets a fresh copy that is deleted once the trial is graded, on every path. At most `ECHO_CHECK_RUN_CONCURRENCY` trials (default 2) run at once in an api process, counted apart from chat turns. The run's budget is checked after every model call: once it is reached the running trials are cut off and the rest are skipped. A check edited or deleted after its run started has its trials skipped, so a report never mixes two versions of a check. A deleted key fails the run. After a restart, trials that were running are marked interrupted, their copies are deleted and the run goes on. Trial usage is recorded in the usage ledger with kind `check_run`.
- `/api/agents/{id}/check-runs` starts, lists, reports, stops and deletes check runs. A run takes a key, a model and effort, optionally the checks to run, and exactly one budget: `max_cost_usd` (0.01 to 100) for a model with a known price, else `max_tokens` (10,000 to 100,000,000). Each check gets 3 trials with the workspace's learned items and 3 without, alternating, so a run cut short still has both arms of the checks it reached. The report gives, per check and arm, the trials passed, whether all 3 passed (`pass_k`, null when a trial errored, was skipped or has not run), why trials failed, and tokens and cost; per arm, the share of checks passing and what the arm cost. A run is refused with 409 when there are no saved checks to run (`no_checks`), when a check's starting state is gone from git (`snapshot_missing`), when a dollar budget is given for a model without a price (`price_unknown`), when the workspace has MCP servers that `mcp_confirmed` does not name (`mcp_not_confirmed`), or when a run is already going (`run_in_progress`). A running run cannot be deleted (`run_active`). A workspace keeps its last 50 runs.
- The guide describes check runs (Developers, and What Echo learns).

### Changed
- Shutdown waits up to 15 seconds for the review and check run loops to stop before closing the database, so a database call cut off mid-way cannot hang the stop.

## 0.22.0 (2026-12-07)

### Added
- Checks: a task taken from a turn you corrected, kept so it can later be replayed and graded the same way every time. A check holds the turn's prompt, what a correct result looks like, an optional setup command, and 1 to 5 graders: a command that must exit 0, a file that must exist, be missing, contain or not contain a text, or be unchanged, a tool the agent must not call (optionally only with a given text in its input), and a rubric for a judge model, for what code cannot check. Checks are kept by Echo, out of the agent's reach.
- The workspace as it was at the start of the turn is kept as the check's starting state: its git tree is pinned under `refs/echo/checks/<id>` in the workspace's repository, so git does not collect it. `GET /api/agents/{id}/checks/{check_id}` says whether it is still there (`snapshot`).
- The reviewer may draft up to two checks from a review that found a correction or your edit of the agent's file. A draft must quote your words and name the corrected turn; one that does not, or whose graders are malformed, is dropped and listed on the review with why, without costing the review's proposals. Drafts change nothing until you save them; rejecting one needs a reason, which later reviews read. A draft from a chat that read outside content is marked `tainted`.
- `/api/agents/{id}/checks` lists, makes (from any turn of the workspace's chats), saves, rejects, edits and deletes checks. A workspace keeps at most 100 saved checks and 20 waiting drafts. Checks are API only for now and are not run yet.
- Run migration `0011`.

## 0.21.0 (2026-12-07)

### Added
- Your own notes and skills, which load in every workspace you own, next to each workspace's. A reviewer proposal says which scope it is for, and you can accept a new note or skill into the other scope (`scope` on accept). `GET` and `DELETE /api/user/notes[/{name}]` and `/api/user/skills[/{name}]` list and remove yours. A chat that read outside content (a page, a tool result) can never propose anything for your own scope.
- Notes that load only after a failure: a note with load `after_failure` is offered only in a turn that follows a failed, timed out or stopped turn in the same chat, which is also told the last attempt went wrong. Accepting a proposed note can set its load (`load` on accept), and the turn's signals record `retry`.
- `POST /api/agents/{id}/learning/move` moves a note or skill between the workspace and your own scope, or changes how a note loads, and records it in the ledger as `move`.
- Budgets: each scope keeps at most 40 notes of 40,000 characters in all and 20 skills, and `AGENTS.md` at most 16,000 characters. `GET /api/agents/{id}/learning/budget` shows how full each is. A proposal that would go over is kept but flagged (`over_budget`) and cannot be accepted until you retire, merge or shorten something; `remember` refuses to save past a budget and says why. Retiring, merging and shortening always work, even over a limit. The reviewer sees each budget and is asked to merge or retire once one is 80% full.
- Run migration `0010`, and rebuild the runner image, which now stores your own skills and mounts them read-only in each of your workspaces.

### Changed
- Auto-accepted notes stay in the workspace: anything for your own scope or over a budget waits for you.

## 0.20.0 (2026-12-07)

### Added
- A reviewer that looks for what a workspace should keep after a chat goes quiet (10 minutes after its last reply, set with `ECHO_REVIEW_QUIET_SECONDS`, 0 to turn it off). Code first looks for a reason to review: a correction or confirmation after the agent used tools, an edit you made to a file the agent wrote, a fix after a failure, or a first message much like another chat's. A chat with none is skipped without a model call. Otherwise one model call with no tools reads the new turns, with earlier ones for context, and may propose up to three changes to notes, skills or `AGENTS.md`: add, update, merge or retire. A proposal is kept only if it quotes your own words from the chat, names a reason code found, fits the same limits as `remember`, and its targets exist (or, to add, do not). Proposals the checks drop are listed on the review with why.
- Proposals change nothing until accepted. `GET /api/agents/{id}/proposals` lists them, and accepting one (as it is, or with your edited content checked by the same rules) applies it and records it in the workspace's ledger. A proposal whose target was edited since it was made is refused as stale instead of overwriting the newer text. Skills and `AGENTS.md` are committed as "Echo learned: ..." and a note's earlier text is kept in the ledger entry. Rejecting one needs a reason, which every later review of the workspace reads; `GET /write-policy` lists the reasons and `DELETE` removes one. `GET /reviews` shows each review's state and `POST /chats/{chat_id}/review` reviews a chat now. Reviews and proposals are API only for now.
- A workspace's `reviewer` setting picks the key, model and effort reviews use; without it a review uses the key and model of the chat's last reply. `auto_accept_notes` keeps proposed notes (add, update, retire) without asking, never from a chat that read outside content.
- Reviews run in the api process, at most two at once and 30 a day per workspace, retried once 10 minutes after a provider error. A review that was running when the api stopped runs again at the next start. Each turn now records the key it used. Run migration `0009`.
- `evals.learning` reviews each teaching chat and accepts every proposal by default (`--no-review` to measure the agent alone), and reports proposals and review tokens per trial.

### Changed
- A review's model calls are in your usage under the workspace, model and key, with usage rows of kind `review`. They count toward cost and tokens but not toward replies (`turns`).

## 0.19.1 (2026-12-04)

### Security

- Once a turn has read something from outside the workspace (a web page, an MCP result), `remember` asks before every save even in Yolo mode. Its quote check only proves the quoted words are in your message, so content the agent read could otherwise steer it into saving something you never asked for. The card says why, does not offer "Allow for this chat", and switching to Yolo does not answer it. The turn event `approval_needed` gains `outside`.

## 0.19.0 (2026-12-04)

### Added
- A `remember` tool for when you ask the agent to remember something, make a skill or change `AGENTS.md`. It saves a note, a skill (its `SKILL.md` and up to nine more files) or the whole `AGENTS.md`, only when the agent quotes your request and those words are in your message of that turn, so the agent cannot save on its own initiative. In Ask mode you see each save before it happens. Subagents cannot use it, and in Ask mode you approve it like any other change. A skill is checked with the harness's own parser and refused with the reason when it would not load. Skills and `AGENTS.md` are committed on their own as "Remember skill <name> (asked in chat)" with hooks off, leaving anything you had staged as it was. The turn's `done` event lists what was remembered under `remembered`.
- When a turn starts with no `AGENTS.md`, or with `AGENTS.md` as a link, the read-only mount cannot cover it. If the agent creates or changes it there without being asked, Echo puts it back at the end of the turn (removed, or the link and its file restored) and keeps the agent's version in the turn's signals under `held_back`, with whether the restore worked. The `done` event lists it under `held_back`. A turn that ran alongside another turn of the workspace is left alone and marked skipped, since the change may be the other turn's. Run migration `0008`.
- The Learned line under a reply now also names remembered notes (by title) and `AGENTS.md`, and a line under the reply says when Echo put back an `AGENTS.md` the agent changed without being asked, or that it could not. A reloaded chat shows the same.
- The user guide's Teaching your agent page explains asking the agent to remember, the read-only learned files and the put-back line.

### Security
- The runner can run a command with the workspace's learned files read-only: `exec`, `processes` and `mcp` take `protect_learned`, which mounts `.agent/` and a root `AGENTS.md` (when it is a regular file) read-only in the jail. `.agent/skills/` is created when missing so the mount covers it. A workspace whose `.agent` or `.agent/skills` is a link answers 409 `learned_unprotectable`, and the jail checks that what it mounted is the folder the runner checked before running anything, so a link swapped in at the last moment stops the command instead of exposing another folder. Rebuild the sandbox image.
- Echo's own git commands that read the workspace (the probe at both ends of a turn, `remember`'s commit and the changes list in the files panel) also run with the learned files read-only, since the agent can write `.git/config` and a clean filter or fsmonitor command named there would otherwise run with them writable. The probe now hashes `AGENTS.md` without filters, after the tree.
- An agent's turn (its shell, file tools, subagents, the processes it starts and its local MCP servers) now runs with the learned files read-only. A write to `.agent/` or `AGENTS.md` from a turn fails with "read-only file system". Your own editor, uploads and terminal are unchanged.

### Changed
- The agent no longer decides on its own what to learn. Its instructions no longer tell it to turn corrections into skills or to say what it learned in each summary; they say the learned files are kept by Echo and read-only to it. Broken skills are now reported to you instead of fixed by the agent.

### Fixed
- The workspace probe could miss a file changed in the same second as git's index was written, so a turn's changes could leave out a small edit. The probe now keeps the index's time when it copies it.
- The api's whole-turn stack test waited out the approval timeout since approvals arrived in 0.15, because its agent was in Ask mode; it now runs in Yolo mode. Tests that need git on the machine skip in the api image, which has none.

### Removed
- Automatic note extraction after every few turns. Existing notes are still searched and shown to the agent as before.

## 0.18.0 (2026-12-04)

### Added
- Turn signals: the api records what each turn did, out of the agent's reach. Two new tables (migration `0007`) keep, per turn, the skills it was offered and the ones it activated, the memory notes it was shown (including by subagents), the version of `AGENTS.md` it saw, how it ended (done, failed, timeout, stopped, interrupted), its tool calls, tool errors, failed shell commands and subagent calls, shell commands it ran again, and whether content from outside the workspace reached it (web fetch, web search or an MCP tool). Each tool call is kept with its input (up to 4 KB) and output (up to 16 KB, head and tail), at most 500 calls and 2 MB per turn. Rows go with the chat.
- Each turn also records what changed in the workspace from git: the files the turn changed, and the files changed between the workspace's previous turn and this one, marking the ones the agent had changed last time. Trees are written through a temporary index, so your own staging is untouched. Turns of one workspace that run at the same time are marked overlapped, since their changes cannot be told apart.
- `GET /api/agents/{id}/chats/{chat}/turns/{turn}/signals` returns a finished turn's record and tool calls to its owner. A running turn answers 409 `turn_running`, and a turn from before this version 404 `signals_not_recorded`.
- The learning evals read each turn's signals: results show the probe chat's tool calls and whether any turn of the trial was tainted, and probe checks can read the probe's tool calls.

### Changed
- The test-command learning scenario counts the lesson as applied only when the probe ran no failing test command on the way, so an agent that found the command again no longer passes.
- The workspace probe before and after each turn now reads the skills, the `AGENTS.md` version and the git tree in one sandbox call.

## 0.17.0 (2026-12-04)

### Added
- Learning evals (`python -m evals.learning`): nine scenarios that teach a new agent something over one or more chats, then check in a fresh chat whether it applies the lessons and avoids what should not stick, with a judge agent reporting which lessons and noise its skills, notes and `AGENTS.md` hold. Runs by hand on your own key, with repeat trials, a token cap and a JSON results file.

### Changed
- The `learns` eval task moved into the learning evals as the `report-format` scenario.

### Fixed
- The evals' agents are created in Yolo mode, so their tool calls no longer wait for an approval nobody gives.

## 0.16.0 (2026-11-27)

### Added
- Usage and cost. Every model call a turn makes is counted and priced as it happens: the turn's model, its subagents, and the side model's page summaries, memory extraction and workspace naming. Prices come from a copy of LiteLLM's public price list shipped with Echo (`backend/apps/usage/prices.json`, refreshed with `scripts/update_prices.py`), with cache and long prompt rates. Models it does not list, including every OpenAI-compatible endpoint, are counted without a price.
- Each turn's usage is kept in a new `usage` table, one row per model, with its workspace, chat, key, tokens, calls and estimated cost. Rows stay when the workspace or key is deleted and go with the user.
- `GET /api/usage?start&end&tz` reports your usage over whole days in your time zone (up to 366): totals, a cost per day, and splits by workspace, model and key, with deleted ones named `null`. Money is in integer millionths of a dollar (`cost_micros`).
- Usage, a new page in the sidebar at `/usage`, shows the estimated cost, tokens and replies for the last 7 or 30 days, this month or last month, a chart of cost per day and the split by workspace, model and key, with notes on unpriced models, when counting started and how the estimate differs from the provider's bill. The chart's code loads only when the page is opened.
- The line under a finished reply shows its estimated cost.
- OpenTelemetry traces for operators. With `OTEL_TRACES_EXPORTER=otlp` and the standard `OTEL_EXPORTER_OTLP_*` settings, each turn's model calls, tool calls and subagents are sent as spans named for the `echo` service and tagged with the user id, chat id (`session.id`) and workspace id. Message content, prompts, tool inputs and results and memory are redacted unless `ECHO_TRACE_CONTENT=true`.
- Each turn ends with one log line giving its status, model, tokens, estimated cost and duration.

### Changed
- The `done` event's and the stored turn's `usage` now include the side model's work and carry `costMicros` and `unpriced`. The stored `usage` is final and can be slightly higher than `done`'s, because memory extraction and naming finish after it.

### Removed
- The subagent token tally in the delegation hook, replaced by the usage meter.

## 0.15.1 (2026-11-27)

### Fixed
- MCP connections now refuse any request that is not https, including the OAuth metadata, registration and token addresses a server names and every redirect hop. Before, a server could name a plain http token endpoint and Echo would send the authorization code, code verifier and client secret over it. A sign-in stopped this way comes back to Connectors saying why.
- Connecting OAuth to a server that publishes no OAuth metadata now says so (`oauth_no_metadata`) and suggests headers, instead of reporting that the sign-in failed.

## 0.15.0 (2026-11-27)

### Added

- Tool approvals. An agent now asks before it runs a tool that changes something or reaches outside its workspace (shell commands, file writes and edits, web fetches, background processes). The call waits on a card in the chat until you allow it once, allow that tool for the rest of the chat, or deny it; a denied call tells the agent to ask you instead of retrying. Reading files, skills, notes and the plan never asks. Subagents ask through the same card, which names the task they were given.
- Each agent has an approval mode, `ask` (the default) or `yolo` (every call runs without asking), set when the agent is created or changed later. Switching a running turn's agent to yolo lets the call it is waiting on run.
- `POST /api/agents/{agent_id}/approvals/{approval_id}` answers a waiting call with `allow`, `deny` or `always`. The turn's stream sends `approval_needed` when a call waits and `approval_done` when it is answered; both are replayed to a page that opens the chat later, so a card can be answered from any tab.
- MCP servers. `POST /api/mcp-servers` adds a remote server (an https address, with no sign-in, fixed headers or OAuth) or a local one (a command run in the workspace), and `GET`, `PATCH /{server_id}` (replace its headers or environment variables) and `DELETE /{server_id}` manage them. Header, environment and OAuth client values are stored encrypted and only their names are ever returned. A user has at most 20 servers, each with a unique name.
- `POST /api/mcp-servers/{server_id}/tools/review` accepts a server's changed tools by the hash of the list waiting for review.
- `GET` and `PUT /api/agents/{agent_id}/mcp-servers` show and choose the servers an agent uses, at most 10.
- Remote MCP servers in a turn. Adding a server with no sign-in or with headers connects to it and lists its tools, and a refused sign-in, a local or private address or a server that does not answer is refused with its own message. Each turn connects to the agent's remote servers in parallel (20 seconds each, without holding up other users) and offers their tools as `<server>_<tool>`, each asking before it runs like any other tool, with the card naming the server and the hints it gives about the tool. A server that fails, needs connecting, or whose tools changed since they were reviewed is left out of the turn; the stream sends `mcp_unavailable` with the reason and the agent is told, so it can say so. A tool call gets 120 seconds, a result is cut at 100,000 characters, and a server's error result reaches the agent as an error. The headers go to the server only. Calls are logged without their input or result, and Echo declares no client capabilities, so a server cannot ask the agent or the user for anything. A server's first tool list in a turn counts as reviewed.
- OAuth for remote MCP servers. `POST /api/mcp-servers/{server_id}/oauth` starts connecting and returns the provider's address; after approval the provider returns to `GET /api/mcp/oauth/callback`, which stores the tokens encrypted, lists the server's tools and goes back to the MCP page with the outcome. Echo identifies itself with its client metadata document at `GET /api/mcp/oauth/client` when the provider supports it and Echo is served over https, uses a pre-registered client when one was given, and registers itself otherwise. A provider without PKCE (S256) or an https authorization address is refused. A connection waits 10 minutes for approval, at most 3 at once per user, and a sign-in link works once, for the user who started it. Turns refresh expired tokens and keep the new ones; a server whose sign-in is refused is marked to be connected again, and one that asks for more access fails the call and is marked to be reconnected, which then asks for both the old and the new access.
- The runner runs local MCP servers. `POST /workspaces/{id}/mcp` starts a command with its arguments and environment in the workspace's jail, run directly with no shell, and returns a session id; `POST .../mcp/{session}/messages` writes one JSON message (at most 4 MB) to the server's stdin, and `GET .../mcp/{session}/messages` streams its stdout messages, then its exit code and the end of its stderr. The stream has one reader, and when it closes the server is stopped. A server that writes a line that is not a JSON object, or one over 4 MB, is stopped. A workspace runs at most 5 servers, they count against the sandbox-wide process limit with background processes, and deleting the workspace stops them. HOME, PATH and the other names the jail sets cannot be overridden.
- Turns start an agent's local MCP servers in its workspace through the runner, with their environment variables sent only to the runner. The first turn's tool list becomes the reviewed one. A server that exits while starting is reported in `mcp_unavailable` with the end of its error output in a new `detail` field, which the model never sees; a server the sandbox refuses (too many servers or processes) says so the same way. A stopped turn cancels the call on the server and stops it.
- The approval card in the chat shows the tool, the subagent that asked, and what the call will run with, with Allow, Allow for this chat and Deny. It then says how the call was answered, or that the turn ended before anyone did.
- The `/approvals` command switches a workspace between "Ask before tools" and "Yolo", and Name and purpose has the same setting. The settings label under the message box shows "yolo" when it is on.
- Connectors, a new page in the sidebar at `/mcp`, lists your MCP servers with where they run, how they sign in (header and variable names only), their status and their tools. Each status that needs you has its action: Connect or Reconnect opens the provider's sign-in and comes back with the outcome, and Review tools shows the new, changed and removed tools before you accept them. Servers are added there (remote by URL with no sign-in, headers or OAuth with an optional client id of your own; local by command, arguments one per line and environment variables, showing the exact command line and what a local server can reach), their headers or variables replaced, and deleted.
- The `/mcp` command lists your servers with the ones the workspace uses ticked and the ones that need connecting or a review marked. Picking one turns it on or off and leaves the menu open for the next; a refused save puts the old set back and says why. With no servers it offers to add one. Name and purpose has the same list.
- A server a turn could not use shows as a line in the reply with the reason, and what the server printed folds out under it when it exited.

### Changed

- Existing agents start in `ask` mode after the upgrade.
- A call waits at most 10 minutes for an answer and is then refused, and the time spent waiting does not count against the turn's time limit. Stopping a turn refuses every call still waiting; closing the page does not.
- The guarded HTTP client that refuses loopback, private and cloud metadata addresses now also comes as an httpx2 client for the MCP SDK, and a refused address is recognised when the error arrives inside an exception group. `mcp`, `httpx2` and `httpcore2` are now direct dependencies.

## 0.14.0 (2026-11-27)

### Added

- Upload files from your computer into a workspace: the Upload button in the explorer, or drop files onto the explorer or onto a folder. Up to 20 files and 25 MB at a time, 5 MB each. A name that is already there is never replaced without asking.
- New folder in the explorer, beside New file, and both on a folder's row when you point at it.
- A terminal in the workspace panel: the Terminal button or Ctrl+` opens a shell in the agent's sandbox, in the workspace folder, under the editor. Up to 4 shells per workspace, each in its own tab. A shell keeps running when the page closes or the connection drops; the page reconnects and shows the recent output again. A shell nobody is watching ends after 30 minutes, and any shell after 8 hours.
- Runner: interactive shells on a pseudo terminal inside the workspace's jail, with job control, resizing and a replay of the last 256 KB of output (`/workspaces/{id}/terminals`, REST plus a WebSocket). Limits are set with `RUNNER_TERMINAL_TIMEOUT`, `RUNNER_TERMINAL_IDLE`, `RUNNER_MAX_TERMINALS_PER_WORKSPACE` and `RUNNER_MAX_TERMINALS`.
- Api: `/api/agents/{id}/terminals` to open, list and end shells, and a WebSocket at `/api/agents/{id}/terminals/{terminal_id}` that checks the session cookie, the owner and the Origin header before passing frames to the runner.

### Changed

- Previews open as tabs beside your files, and only when there is something to show: when a server in the workspace starts listening on a port, its page opens in a tab of its own (behind the file you are on, if any). A preview tab has Reload, Open in a new tab and Full screen. A tab you close stays closed until that server stops and starts again; the Listening buttons in Processes open it any time. The Editor and Preview switch is gone.
- Processes, with their output and Stop, moved to a tab in the panel under the editor, beside the terminals.
- A server started from a terminal counts as listening too, not only one the agent started in the background.
- New file and New folder open a name box inside the tree, in the folder you are in, as in VS Code. It says as you type when a name is taken or cannot be used, and a name with slashes makes the folders on the way. Enter makes it, Escape cancels.

## 0.13.1 (2026-11-27)

### Changed

- The Credentials page is one tidy list of your keys, with Add key opening a short form instead of a panel beside them. It shows a spinner while loading and a Retry if the keys cannot be loaded.

### Fixed

- Browsers and password managers no longer fill your email into a new key's name or a saved password into its API key field.

## 0.13.0 (2026-11-27)

Stored chats: every chat is kept, listed and reopened, and a turn runs on whether or not its page stays open.

### Added

- Every chat is stored with its messages, tool rows, plans, subagent blocks, usage and how it ended. The Chats button in the workspace header lists a workspace's chats, newest first, with the ones still working marked; open one to read it and carry on where it left off. Long chats load their latest 30 turns first, with Show earlier messages for the rest.
- Each chat has its own address (`/w/<workspace>/c/<chat>`), so a reload, a bookmark or back and forward open the same chat.
- Delete a chat from the list. Its messages and the agent's memory of it are removed for good; files it changed and skills it learned stay.
- Chats from before this version are imported once at startup from the agent's own session records, so they show in the list too, without usage or duration.
- API: `GET /api/agents/{id}/chats`, `GET` and `DELETE /api/agents/{id}/chats/{chat}`, `GET .../turns/{turn}/events` to follow a running turn (or replay an ended one) and `POST .../turns/{turn}/stop`. A turn's stream now starts with a `turn` event carrying its id and can end with `stopped`.

### Changed

- A turn runs on the server whether or not anyone is reading it. Leaving the workspace, closing the tab or losing the connection no longer stops it, so the app no longer asks before you leave. Coming back to the chat shows what it did meanwhile and follows it to the end, and a dropped connection reconnects on its own.
- Stop now stops the turn on the server, from any tab showing it. What the agent already changed stays in its files.
- New chat is available while a turn runs; the running turn goes on and stays in the list.
- Chat history is written in the background, so storing it never slows a reply. A turn that was running when the api restarted is shown as interrupted.

### Removed

- The question "The agent is still working" when leaving a workspace during a turn.

## 0.12.0 (2026-11-27)

Slash commands in the message box.

### Added

- Commands in the message box: type `/` at the start of a line for a menu of commands, then the command name and a space for its choices. `/model` lists the models of every key, grouped by key, and `/effort` sets how hard the model thinks. Up and Down move, Enter or Tab picks, Escape closes the menu and keeps the text, and typing narrows the list. A message that is only a known command is never sent, while an unknown `/word` (a path such as `/etc/hosts`) is sent as ordinary text. The menu works with a keyboard alone and is read out by screen readers.
- The model and effort the next message uses show as a small label in the corner of the message box (the effort only when it is not auto). Clicking it opens the same choices with a search field, for touch screens and anyone who does not use `/`.
- A key whose models fail to load says why in the menu and can be retried on its own. Models are listed only once a menu first needs them.

### Changed

- The model and effort dropdowns under the message box are gone; use `/model`, `/effort` or the label. The message box hints at `/` in its placeholder, and a send without a model says "Choose a model with /model first."

### Fixed

- A key for an OpenAI-compatible service is only offered effort auto, and a higher effort remembered from another key is sent as auto, so its turns are no longer refused.

## 0.11.0 (2026-11-27)

Chat-first app shell.

### Added

- A workspace can be created without a name (`POST /api/agents` with `{}`). It is called "New workspace" until its first message, which names it at once from the start of the message and then by a short title the model writes, sent to the chat as a `title` event. A name the user sets first always wins. A title that fails or takes longer than 15 seconds leaves the first name and never fails the turn; the stream can stay open up to that long after `done` to deliver it.

- A sidebar on every signed-in page: New workspace, Credentials, the recent workspaces with Rename and Delete, and the account menu with the theme switch. It collapses to a rail on wide screens, remembered in the browser, and opens as a drawer on narrow ones.
- A rich text message box (Tiptap): bold, italic, code, code blocks, lists, quotes and links by Markdown shortcuts or Cmd/Ctrl with B, I and E, sent as Markdown. Only addresses typed with http, https, mailto or www become links by themselves, so a file name such as hello.py stays text. Enter sends; Shift+Enter starts a new paragraph or list item; inside a code block Enter adds a line and Cmd/Ctrl+Enter sends; Enter while an input method is composing never sends. Pasted Markdown becomes formatting and pasted web pages keep only that formatting. Unsent text is kept per workspace in the browser tab, a refused send puts the message back, and a counter shows near the 100,000 character limit.
- The home page is a message box: each message starts a new workspace (no name or job to fill in) and opens it with the message. A refused start, such as the workspace limit, says why and keeps the message; with no model key the box is off and links to Credentials.
- A new workspace page around the chat. The header shows the workspace's name, which updates live as the first message names it and again when the title arrives, and which can be renamed by clicking it; a count of changed files; New chat; a button for the files panel; and a menu with Rename, Name and purpose, and Delete. The browser tab shows the name too. Your own messages show their Markdown formatting.
- The files panel (files, skills, notes, editor and preview) opens beside the chat, remembered in the browser, and can be resized by dragging or with the arrow keys from 320 pixels to 60% of the window. It opens by itself when the chat links to a file or a learned skill, and keeps unsaved edits while hidden. On a narrow screen it covers the chat.
- Leaving a workspace while its agent is working asks first: Stay keeps the turn running, Leave and stop stops it. Closing or reloading the tab warns too. Signing out never asks.

### Changed

- Workspaces open at `/w/<id>`; old `/agents/<id>` links redirect there. The Agents page and the top bar are gone, since the sidebar is the list.
- The message from home is sent exactly once: a reload or Back never sends it again, and if it cannot be sent it stays in the box. A turn refused before it starts puts the message back; a connection lost mid-turn says the turn stopped and that what the agent already changed stays in its files.
- Chat errors show the message and the request id only, no longer the error code.
- When model keys fail to load, the model picker says so with Retry, instead of asking to add a key.
- Renaming from a menu keeps the name field open; before, the menu took focus back and ended the rename at once. Closing those menus returns focus to their button.
- Signing out clears unsent message drafts kept in the browser tab, including text typed just before signing out.
- Each user may now have 50 workspaces by default instead of 10 (`ECHO_MAX_AGENTS`), since every message from the home screen starts one. With the default 2 GB per workspace, size the disk for up to 100 GB per person, or lower either setting.
- Errors about a workspace's limit, a turn in progress and a missing workspace say "workspace" instead of "agent". The error codes are unchanged.
- The user guide describes the home screen, the sidebar and the workspace page: "Your first agent" is now "Your first workspace" (same address), and Chatting covers formatting, unsent messages and leaving during a reply.
- The sign-in page, agent pages, user guide and README describe Echo as a self-improving agent harness, and an agent's "Job" is now called its purpose. The API field is still `job`.

## 0.10.0 (2026-11-27)

Agent networks and live preview.

### Added

- The runner keeps long-running processes per workspace: `POST /workspaces/{id}/processes` starts a named command (a dev server, a watcher) that outlives the request, `GET` lists them with the ports listening in the workspace, `GET .../{name}/logs` returns the end of its log and `DELETE .../{name}` stops it. Each is a jail with the usual limits and a 2 hour time limit (`RUNNER_PROCESS_TIMEOUT`), at most 3 per workspace and 20 per sandbox (`RUNNER_MAX_PROCESSES_PER_WORKSPACE`, `RUNNER_MAX_PROCESSES`). Logs are kept to about 1 MB under `/data/processes`. Deleting a workspace stops its processes.
- The runner forwards HTTP to a server in a workspace: `/workspaces/{id}/ports/{port}/http/{path}` passes the request (any method, headers, body) to that port on the workspace's own loopback, IPv4 or IPv6, and streams the response back. It answers 404 `no_network` when nothing has run in the workspace and 502 `upstream_unreachable` when nothing listens on the port. It only ever reaches the named workspace's loopback. WebSocket upgrades are not forwarded.
- The agent has a `process` tool to start, stop, list and read the logs of dev servers and watchers in its workspace. Starting one waits two seconds and returns its first log lines and the listening ports, so a crash or a wrong port shows at once. Subagents have it too, and the chat shows the process name on its tool row.
- `GET /api/agents/{id}/processes`, `GET /api/agents/{id}/processes/{name}/logs` and `DELETE /api/agents/{id}/processes/{name}` list an agent's processes and listening ports, show a process's output and stop it.
- Previews of the agents' dev servers, turned on with `ECHO_PREVIEW_URL` (for example `http://preview.localhost:8000`). `POST /api/agents/{id}/preview` with a port returns a link to `<agent>-<port>.<preview domain>`, good for one minute, which signs the browser in to that one preview with an `echo_preview` cookie (HttpOnly, Secure, SameSite=None, Partitioned, 8 hours) and then shows the server's pages. A preview host only ever serves the preview: it never reaches the api or the app, the cookie is never passed to the agent's server, a server's own `echo_preview` cookie is dropped, the server sees `Host: localhost:<port>`, only Echo may frame it, and request bodies are capped at 10 MB. Each request checks the agent still belongs to the user. WebSockets are refused on preview hosts.
- A Preview view next to the editor on the agent page. It lists the agent's processes with their state, shows a process's output, stops a running one, and lists the ports listening in the workspace. Clicking a port shows its page in a sandboxed frame, with reload and open in a new tab. When previews are not set up, it says so. When nothing answers on a port, or nothing has run yet, the preview shows a short page instead of the runner's JSON error.

### Changed

- Each agent's commands now run in a network of their own. A server started in a command answers on `localhost` to the rest of that command, and no other agent can reach it. The internet is reached as before, with the same addresses refused, and names are looked up through a resolver in the sandbox container.
- The sandbox image adds `iproute2` and `dnsmasq-base`.
- The agent is told it can use localhost within its workspace, to start servers with the `process` tool instead of `&` or `nohup`, and to tell the user which port to open.
- The app's Content-Security-Policy allows frames from the preview domain, and from nothing when previews are off.
- The user guide covers servers and previews (Chatting), turning previews on (Install), the process and preview endpoints (API) and what the sandbox volume now holds (Data).

### Security

- A preview's `Set-Cookie` headers lose their `Domain` attribute, so a page an agent wrote cannot set cookies on other preview hosts or on a parent domain it shares with Echo.

## 0.9.0 (2026-11-22)

Delegated work in chat.

### Added
- The agent can hand a self-contained part of a task to a subagent, with the same tools and workspace. Each one shows in the chat as a block with its task, its tool calls and whether it finished. Up to two run at once per reply, a subagent cannot start its own, and their tokens count in the reply's total.
- For multi-step tasks the agent keeps a plan, shown as a checklist that updates as it works.
- Tool rows show what each call acted on (the command, file, address or skill) and are marked when the call failed. The turn stream has new `tool_detail`, `tool_result`, `todos` and `delegate*` events.

### Changed
- The agent can no longer run a tool other than `subagent` in the background, where its result would be replaced by a "dispatched" note.

### Fixed
- The guide and the chat said Stop only stops watching a reply. It stops the reply and its running command.

## 0.8.0 (2026-11-22)

Quotas, so one user cannot take over the sandbox host.

### Added
- Agents can be deleted, with the bin next to each agent on the Agents page or `DELETE /api/agents/{id}`. It removes the agent's files, home, skills, notes and chats for good, and is refused with `agent_busy` while one of its chats is answering.
- Each agent may use 2 GB for its files and home (`ECHO_AGENT_DISK_MB`). The runner measures after each command; over the limit the agent can still read and delete but not write, and is told so on its next command. Saving from the editor answers `disk_quota_exceeded`. The Files tab shows how much the agent uses, and `GET /api/agents/{id}/usage` returns it.
- Each user may have 10 agents (`ECHO_MAX_AGENTS`, `agent_limit_reached`) and 2 replies running at once across their chats (`ECHO_MAX_RUNNING_TURNS`, 429 `too_many_turns`).

### Changed
- The stack tests delete the agents and workspaces they create.

## 0.7.1 (2026-11-22)

### Fixed
- Prompt caching now applies to OpenAI keys as well as Anthropic ones: each chat sends its own cache key, so long chats reread less at full price. Google caches on its own and is unchanged.

## 0.7.0 (2026-11-22)

A redesigned user guide, written for the people who use Echo.

### Changed
- The user guide at `/docs` is reorganized by reader: Using Echo (Welcome, Your first agent, Teaching your agent, Chatting, Files and changes, Model keys), Running Echo (Install and set up, Data and backups) and Developers (Using the API, with every `curl` example). Pages that used to mix setup and API detail into everyday use no longer do.
- The guide now looks like the app: its colors, fonts and logo, dark and light themes that follow the app's theme choice, diagrams of how an agent learns and how its workspace is shut off, and pictures of the chat, Skills and Notes tabs. Code blocks have a copy button, and long pages list their sections.
- A failed sign-in now lands on `/docs/first-agent.html`, which explains the error, instead of `/docs/signing-in.html`.
- Guide files are sent with `Cache-Control: no-cache`, so a browser never shows a new page with an old stylesheet after an upgrade.
- Data and backups adds how to restore the two volumes, and that the secret key must be kept with a backup.

### Removed
- The guide pages `getting-started.html`, `signing-in.html`, `agents.html` and `chat.html`. Their content moved to the new pages; the old addresses show the guide's not-found page, which links home.

## 0.6.1 (2026-11-22)

### Fixed
- Opening `/docs` without a trailing slash showed the browser app instead of the user guide. It now redirects to `/docs/`.

## 0.6.0 (2026-11-22)

Workflow learning: the agent knows its job, saves what it learns as skills, and the app shows its skills and notes.

### Added
- The agent's skills and notes: `GET /api/agents/{id}/skills` lists its skills with their description and whether the harness loads them (`ok`, `warning` or `skipped`, with the reason), `GET /api/agents/{id}/notes` lists what it remembers, newest first, and `DELETE /api/agents/{id}/notes/{name}` makes it forget one. A missing note answers 404 `note_not_found`.
- The agent page has Files, Skills and Notes tabs. Skills open in the editor; notes can be forgotten.
- The chat shows learning: the `done` event lists the skills the turn added, changed or removed as `learned`, worked out from the skill files on disk, and the chat shows them as a "Learned" line that opens each skill. A `skill` event names the skill a `skills` tool call loaded, and its tool row says so.
- Evals: a `learns` task that corrects the agent in one chat and checks a new chat follows the correction and that a skill was saved. A task can send prompts in a second, new chat (`next_chat`), and checks get the agent's loaded skills.
- A README with what Echo is, how to run it and where its data lives, and a "Where your data is kept" section in the getting started guide with how to back up the volumes.

### Changed
- The agent's instructions now carry the agent's name and job, read at every turn, so a rename or a new job applies from the next message. They frame the agent as learning that one job: use its skills first, save corrections as skills in `.agent/skills/` with the exact `SKILL.md` front matter, say in one line what it learned, and say when a request falls outside its job. Without a job, it asks you to describe one.
- A skill the harness cannot load, or that breaks the format, is named in the agent's instructions on the next turn so it fixes it.
- The test services moved from the `test` profile in `compose.yml` to `compose.test.yml`, which includes it: run them with `docker compose -f compose.test.yml run --rm api-test` (or `sandbox-test`).

## 0.5.0 (2026-11-21)

Agents and the browser app.

### Added
- Agents have a name and the job they learn: `POST /api/agents` takes `name` (1 to 80 characters) and `job` (up to 500), `GET /api/agents/{id}` returns one agent, `PATCH /api/agents/{id}` renames it or changes its job, and the list shows when each agent was last used, most recently used first.
- The browser app (`web/`, React, MUI and a bundled Monaco editor), in dark and light themes that follow the system with a toggle: sign in with Microsoft; your agents with their name, job and when you last used them, with search, New agent and editing an agent; Credentials to add, list and delete model keys and see each key's models; and an agent's page with the file explorer and git status, an editor that saves with Ctrl or Cmd+S, a diff of each changed file against the last commit, and the chat with a key, model and effort picker, the reply as it streams, a row per tool, and the turn's tokens and time. Panels stack on a narrow window. The chat continues after a reload but does not show earlier messages, since chats are not stored.
- User guide: `agents.html` (was `workspaces.html`) describes agents and their page, `chat.html` the chat panel, `keys.html` the Credentials page and keys with their own model list, and every page says agent.
- The api serves the browser app at `/` from the same address as the API, built into the api image. Any page path that is not under `/api` or `/docs` loads the app.
- OpenAI-compatible keys can carry their own model list (`models` when adding the key), for endpoints that serve chat but no `/models`. Such a key is checked with one short chat request to the first model instead of listing models, and `GET /api/credentials/{id}/models` returns the list you gave. A model the endpoint does not serve answers 400 `model_not_available`; a model list on another provider answers 400 `models_not_supported`.

### Changed
- What a user creates is now an agent, not a workspace. Every route moved: `/api/workspaces` is `/api/agents`, and `/api/workspaces/{workspace_id}/...` (tree, file, git, chats and turns) is `/api/agents/{agent_id}/...`. `POST /api/agents` needs a `name`. The error codes `workspace_not_found` and `invalid_workspace_id` are now `agent_not_found` and `invalid_agent_id`. Existing workspaces become agents named "Untitled agent" at the first start, with their files, chats and memory kept.

### Fixed
- Times in API responses (`created_at`, `last_used_at`) now carry their UTC offset. They came back from the database without one, so a browser read them as local time.

### Security
- Pages outside `/api` (the browser app and the user guide) carry a Content Security Policy that allows scripts, styles, fonts and connections only from Echo itself and images only from Echo or `data:` URLs, and cannot be framed by another site; they also send `X-Content-Type-Options: nosniff` and `Referrer-Policy: same-origin`.

## 0.4.0 (2026-11-21)

The agent's tools and instructions, with evals.

### Added
- The `done` event carries the turn's token use on the chosen model (`usage`: input, output, cache read and cache write tokens).
- Evals in `backend/evals/`: five real tasks run by hand through the API on your own key, with a token cap, for tuning the agent's tools and instructions. They are never run by the test suite.
- `ECHO_COMMAND_TIMEOUT_MAX` (default 1800), the longest a single command may run; keep it equal to the sandbox's `RUNNER_TIMEOUT_MAX`. Startup fails when `ECHO_COMMAND_TIMEOUT` is above it.

### Changed
- The agent's instructions are rewritten: who Echo is, the sandbox's real limits, treating web pages, files and command output as data rather than instructions, git habits, and ending each turn with what changed, how it was checked and what was not done.
- Page summaries from web fetches and memory extraction after each turn run on the provider's small model (Claude Haiku 5.5, gpt-6-luna or Gemini 3.5 Flash Lite) with reasoning off, on the same key, instead of on the turn's model and effort. OpenAI-compatible keys still use the turn's model.

### Removed
- The agent's `subagent` tool, which ran a whole child agent on your key with nothing of it shown in the chat stream.

### Fixed
- The agent's commands now use `ECHO_COMMAND_TIMEOUT` as their default time limit. Before, the shell tool always sent its own 2 minute default, and the agent was not told it could ask for longer.

## 0.3.1 (2026-11-21)

### Fixed
- Moving a chat to another provider or model could fail the next turn, because the chat kept the earlier model's signed reasoning and citation blocks that the new provider rejects. Echo now records each chat's model and, when it changes, keeps the conversation but drops the earlier hidden reasoning.

## 0.3.0 (2026-11-21)

Reasoning effort per turn.

### Added
- A turn can choose how hard the model reasons: `effort` in the turn's body (`auto`, `off`, `minimal`, `low`, `medium`, `high`, `xhigh` or `max`, default `auto`, the level recommended for the model). A level the model does not take answers 400 `effort_not_supported` before the turn starts, naming the levels it does take. OpenAI-compatible keys take only `auto`.

## 0.2.1 (2026-11-21)

### Fixed
- Tools that use WebAssembly on Node 22, such as a Vite build, failed in jails with a WebAssembly memory error. Jails no longer cap address space; `RUNNER_JAIL_MEMORY_MB` (default 4096) now limits the memory a jail actually uses.

### Security
- Each jail runs in its own cgroup with a memory limit (`RUNNER_JAIL_MEMORY_MB`, no swap) and at most 1024 processes, so one workspace cannot use up the host's memory or fork without limit. A jail that goes over its memory has its largest process killed. The sandbox needs cgroup v2 with the memory and pids controllers, and refuses to start without them.

## 0.2.0 (2026-11-21)

Accounts and users' own model keys.

### Added
- The api keeps its own records in an SQLite database, `echo.db` in its data volume, and applies database migrations itself at startup.
- New required settings for accounts: `ECHO_PUBLIC_URL`, `ECHO_MS_TENANT_ID`, `ECHO_MS_CLIENT_ID`, `ECHO_MS_CLIENT_SECRET` and `ECHO_SECRET_KEY`. Startup fails when one is missing or malformed, without printing the secret values.
- Sign in with Microsoft: `GET /api/auth/login` signs in through your organization's Entra tenant and returns to the API reference with a session; `GET /api/auth/me` shows who is signed in and `POST /api/auth/logout` ends the session. Only accounts in the configured tenant are accepted, and a person is recognised by their Entra account, never by email. Sessions last 7 days.
- Workspaces belong to the user who created them: the list shows only your own, and someone else's workspace answers 404 `workspace_not_found`, the same as one that does not exist. Every workspace and chat route needs a signed-in user (401 `not_signed_in`).
- Your own model provider keys: `POST /api/credentials` adds an Anthropic, OpenAI, Google (AI Studio) or OpenAI-compatible key, `GET /api/credentials` lists them, `DELETE /api/credentials/{id}` removes one and `GET /api/credentials/{id}/models` lists the models it can use. A key is checked with the provider before it is stored, and only its last four characters are ever shown. A refused key answers `invalid_key`; other provider failures answer `provider_error` without the provider's text.
- A turn names the key and model it runs on: `credential_id` and `model` in the turn's body. A missing or someone else's key answers 404 `credential_not_found` before the turn starts.
- User guide: getting started covers registering Echo in Microsoft Entra, and new pages cover signing in (and using the session from `curl`) and keys (adding your own provider key). A failed sign-in lands on the signing in page with its error code.

### Removed
- The server-wide model list and provider keys: `ECHO_MODELS`, `ANTHROPIC_API_KEY` and the like are not read, `GET /api/models` is gone, and startup logs a warning when `ECHO_MODELS` is still set. The LiteLLM provider is no longer installed; models come from each user's own keys through the Anthropic, OpenAI and Gemini providers.

### Security
- A POST, PUT, PATCH or DELETE whose `Origin` (or `Referer`) is not `ECHO_PUBLIC_URL` is refused with 403 `bad_origin`, so another site's page cannot act with a signed-in user's cookie. Open Echo at exactly that address. Clients like `curl` that send neither header are not affected.
- Sign-in uses the authorization code flow with PKCE, and the ID token's signature, audience, expiry, nonce, issuer and tenant are all checked. The session cookie is HttpOnly, SameSite=Lax and Secure when Echo is served over https; the database keeps only a hash of it. A failed sign-in tells the browser only an error code.
- Provider keys are stored encrypted with `ECHO_SECRET_KEY` and never returned. Changing that key makes stored keys unreadable (`credential_unreadable`), so they must be added again.
- A custom endpoint must be https, with no user name in the address. Echo resolves its host when connecting and refuses loopback, private, link-local (cloud metadata), carrier-grade NAT, multicast and reserved addresses (`endpoint_not_allowed`), then connects to the address it checked. It ignores proxy settings and follows no redirects.

## 0.1.0 (2026-11-21)

The sandboxed agent core.

### Added
- Backend project with its dependency set: FastAPI, Strands harness, and Strands with the LiteLLM provider.
- api settings read once from the environment; startup fails when `ECHO_MODELS` is missing or malformed, or the data directory is not writable.
- One response shape for every JSON success and error, with a request id in the body, the `X-Request-ID` header and every log line. Unexpected errors return a generic message and are logged in full, with provider keys masked.
- `GET /api/health`, and the generated API reference at `/api/docs` and `/api/openapi.json`.
- Runner service in the sandbox container: creates workspaces (a git repo with `.agent/skills/`) and runs each command in its own nsjail jail, streaming output as NDJSON over a Unix socket only the api's user can open. A jail sees only its workspace and its own persistent home, runs as uid 1000 with a time limit, and is killed when the caller disconnects. Commands of any length up to 8 MB run, so large file writes work.
- The api runs every workspace command through the runner, streaming output back as it arrives; leaving a command early stops its jail. The api refuses to start when the runner does not answer.
- Workspaces API: create and list workspaces, list a workspace's files, read and save files (text, or base64 for binary, up to 5 MB), git status, and a file's last committed and current versions for a diff. Every operation runs inside the workspace's jail. Bad ids and paths are refused before anything runs.
- Chat with the agent: `GET /api/models`, start a chat in a workspace, and send a message that streams the agent's turn as server-sent events (`text`, `tool`, `done`, `error`). The agent's commands, file edits, skills and web fetches all run in the workspace's jail; a chat resumes its conversation on the next message, and the agent keeps notes per workspace. One turn at a time per chat (`chat_busy`), a turn stops at `ECHO_TURN_TIMEOUT`, and closing the request stops the turn and its running command. A failed turn reports a code and request id, never the provider's error text.
- The Anthropic, OpenAI and Google providers are installed alongside LiteLLM, and the api refuses to start when an `ECHO_MODELS` entry names a provider it cannot build.
- User guide in `docs/` as plain HTML, served at `/docs`: an overview, getting started (install, choosing models, checking it runs), workspaces (using them through the API) and chat (giving the agent a task with `curl`).
- api and sandbox images and `compose.yml`. The api runs unprivileged as a non-root user on 127.0.0.1; the sandbox image carries nsjail 3.4 and the toolchains jails use (Python 3.12, Node 22, uv, git, ripgrep, build tools).

### Security
- The agent's web fetches run with `curl` inside the jail, behind its firewall, never from the api. The harness tool that runs model-written Python inside the api process is turned off, so no agent-written code runs next to the provider keys.
- Jails reach the internet behind a firewall on the jail user that allows DNS to the configured resolvers and rejects loopback, private, carrier-grade NAT, link-local (cloud metadata), multicast and IPv4-mapped addresses. The sandbox refuses to start if the firewall cannot be installed.
- The api and sandbox containers are on separate networks and share only the runner's socket, so nothing in the sandbox container has a network path to the api.
