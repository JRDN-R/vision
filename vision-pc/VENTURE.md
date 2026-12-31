# Venture

Venture replaces the signed-in Run view with an independent conversation workspace.
It shares the hosted and portable application, existing Firebase sign-in, encrypted
API credential storage, document/media tools and durable Responses worker. Opening
a conversation does not replace the board. **Include board** deliberately adds the
current board to a request; it is off initially.

## Activate on the existing FUPCJ computer

Back up `C:\ProgramData\VisionPC\data` before updating, including the SQLite
files. In **Windows PowerShell as Administrator**, outside an important active job:

```powershell
$VentureUpdate = Join-Path $env:TEMP 'Update-Venture.ps1'
Invoke-WebRequest -UseBasicParsing 'https://raw.githubusercontent.com/JRDN-R/vision/main/vision-pc/Update-Venture.ps1' -OutFile $VentureUpdate
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $VentureUpdate
```

The wrapper first downloads the current updater, then pins all server downloads
to one GitHub commit. Do not rely on a pre-Venture copy of `Setup-Vision-PC.ps1`:
its file manifest may omit the new Venture modules. The existing updater still
handles staged activation, rollback and preservation of data/configuration.

Refresh the hosted page, or download and reopen the updated local HTML. The page
checks the server's `ventureV1` capability and shows an update message instead of
silently sending Venture requests to an old processor. Existing server setup,
Google identity, account credentials and saved board projects are preserved.
Optional document tools and local Whisper remain opt-in installs; see
[DOCUMENTS.md](DOCUMENTS.md) and [README.md](README.md). Venture itself downloads
no new language model and requires no additional paid title/embedding service.

Keep FUPCJ Server **awake, running and online**. A browser must stay open until an
upload is accepted. After acceptance, **all Venture models continue server-side**:
closing the tab, the entire browser, or the webpage does not cancel the request.
Qwen Ultra's **Long responses** switch controls multi-pass answer continuation,
not whether work keeps running after the browser closes. The Ultra local runtime
has a five-hour processing safeguard; it is not an unlimited job guarantee.

Opening Venture again on the same browser automatically selects the last saved
conversation, requests its current server status and resumes polling if it is
still running. The selection and any unconfirmed submission ID persist across
browser sessions, with only these account-scoped identifiers stored in browser
local storage (not message text, attached files, drafts or credentials). For
unconfirmed submissions, reopening checks the original request ID rather than
automatically issuing a new paid/model request. Browser storage restrictions,
private browsing or clearing site data can prevent automatic selection; signed-in
users can still open their server-saved conversation from history.

An outage or restart of the FUPCJ computer is different from closing a browser:
it can interrupt local inference or prevent timely retention of upstream files.
In-progress local inference interrupted by a processor restart retains partial
output but stops with an error, requiring an explicit retry; it does not silently
restart the model. A saved cloud response ID is resumed rather than submitting a
duplicate request. An interrupted cloud submission without an upstream ID is
surfaced for review, never blindly retried as another paid request.

## Using Venture

Choose **Venture** from Vision. New Venture opens a blank composer without saving
an empty chat. Accepted requests appear in history even when a failure leaves
no reply. The history drawer
supports search, pagination, reopening and renaming. A local extractive scorer
creates a title of at most four words from the first answered exchange, and a
small topic classifier selects its graphic. Neither calls an API or downloads
model weights. Existing automatic titles are updated; manual titles are preserved.

**Astra 6.3** is the first featured choice when available. Its blue sparkle
appears in the model list, header and responses. A saved account or conversation
selection still takes precedence. The earlier Astra and Astra Pro share one API
model with different reasoning modes. Only models that support Pro offer it.
The selection-only dropdown groups featured models above the full account catalog
from `GET /v1/models`, fetched server-side with the saved key and cached for five
minutes per account/key. Models for separate APIs are listed but disabled. An
unverified starter catalog remains available if discovery fails. Raw API IDs stay
in saved request state. Open settings from the model name. The panel stays open
while you review your choices. Venture saves model profiles and records the
settings used for each accepted request.

### Astra 6.3 controls

[GPT-6.3 Astra](https://developers.openai.com/api/docs/models/gpt-6.3-astra)
supports up to 922,000 input tokens and 128,000 output tokens. The context
meter uses the latest request's reported counts when available. It includes
reasoning in the output total and counts each tool round separately.
Venture starts with a 16,000-token output limit. The slider allows 512–128,000.

- **Service tier** uses the API project's default, Standard or
  [Fast](https://developers.openai.com/api/docs/guides/fast-mode).
  Fast costs twice the Standard token rate.
- **Reasoning mode** normally lets you select a fixed effort through Max.
  [Persistent](https://developers.openai.com/api/docs/guides/persistent-reasoning)
  is a beta option for long tasks. It sets a 24-hour deadline, manages effort
  automatically and may cost more. The processor polls in the background.
  Your output limit still applies.
- **Text format** offers text or a JSON object. **Verbosity** adjusts the
  detail in the reply. **Reasoning summary** requests a [summary](https://developers.openai.com/api/docs/guides/reasoning)
  when set to Auto. Venture displays it only if the service returns one.
- **Prompt variables** save up to 12 names and values to your profile.
  Type `{{project}}` in a message to insert the value named `project`.
  Venture replaces matching names once, saves the resulting message in the
  chat and reuses that message when you regenerate. Keep secrets out of
  variables and prompts.

Copy, retry, source links, registered file downloads, safe previews and high-level
processing status appear with responses. Retry creates another retained response
branch instead of deleting the original. The composer supports attachments,
stop and Gemini-backed microphone dictation on supported HTTPS browsers. Dictation is not a
full-duplex voice call. See the dictation, profile and memory sections below.

## Automatic checkpoints and recovery

Open **Activity & backups** on a hosted run to see elapsed time, recent
milestones, available summaries, the last successful response check and
files saved so far. The 24-hour meter measures elapsed time against the
Persistent deadline. The service cannot predict how much work remains.
Only summaries returned by the API appear in Venture. **Draft follow-up**
holds a message in the current tab for you to send later. It does not
interrupt a running response. The [live steering API](https://developers.openai.com/api/docs/guides/steering)
requires the original WebSocket connection. Venture uses durable background
requests so the phone can disconnect.

With **Code & files** on, Astra 6.3 Persistent opens a dedicated
[Code Interpreter workspace](https://developers.openai.com/api/docs/guides/tools-code-interpreter)
before model submission. Venture asks for intermediate files and a progress
note on long tasks. Workspace creation and keeping it active can add
[OpenAI container charges](https://developers.openai.com/api/docs/pricing)
even if a task fails. Other hosted runs use the workspace once OpenAI
identifies it. With Code & files off, Venture still saves visible answer text.

- The PC checks active workspaces roughly once a minute and again when a run
  finishes, fails or stops. Published files become private downloads in the
  chat. **Save to PC** adds a separate copy in **AI Output**.
- Downloads use temporary files. Venture checks available byte counts,
  records a SHA-256 digest and replaces a previous copy only after a complete
  transfer. A failed download does not block other files. Transient errors
  at the end trigger up to six file-only retries over about 13 minutes.
  A server restart can resume an ongoing run with a known response ID.
- Keep the processor online. Checkpoints only contain material returned
  by OpenAI. Missing workspace IDs, unpublished files, interrupted transfers,
  disk exhaustion and expired workspaces can leave gaps. A workspace can
  expire after 20 minutes of inactivity. The PC cannot restore expired files.
- **Continue from saved work** opens an explicit confirmation for a new
  billable request with the original settings, retained chat and attachments,
  saved drafts and any new guidance. The original hosted model stays selected
  for that request even when your account default changes. If the PC rejects
  your request, reopen the dialog in the same tab to edit your instructions.
  More than 16 eligible, verified drafts are sent in temporary ZIPs with a
  manifest. Your original uploads stay separate. With no saved output, this starts from
  the original request and files. Keep the original conversation until you
  have downloaded anything you want to keep.
- **Notify me** provides an alert while the page stays open. On servers with
  Apple push configured, an additional per-run option can alert registered
  iOS devices on the same account after the page closes. Generic alerts
  omit prompts, file names and answers.

## Storage and manual recovery

Normal server metadata remains in SQLite. Venture additionally writes readable
recovery metadata and actual files under the configured data directory:

```text
data/
  users/
    <sha256-of-authenticated-user-id>/
      user.json
      conversations/
        <conversation-id>/
          conversation.json
          messages/<run-id>.json
          uploads/<run-id>/<number>-<original-name>
          generated/<run-id>/<artifact-id>-<original-name>
```

The identity file identifies the authenticated account without storing its API
key. Original names/extensions remain recognizable and repeated filenames cannot
overwrite earlier responses. The service may use additional working/cache folders
under `data/projects`. Existing project conversations can appear in history without
moving or overwriting board data. Old artifacts are copied as their conversation
is accessed; this is not a destructive migration.

The machine owner can recover files from disk even if the UI is unavailable.
These folders are not Git repositories and are **not uploaded to GitHub or Google
Drive**. Every remote read/download checks the authenticated owner. Windows
administrators still have physical access to all stored users' data; this is not
end-to-end encryption against the server owner. Protect the PC and its backups.

The application does not configure a backup service or guarantee unlimited disk
space. Preserve both the database and user/project directories in backups. A
failed retention/copy is shown as a storage warning rather than a working-looking
link. Only registered artifacts resolve `sandbox:` links; assistant text cannot
select arbitrary server paths. HTML/SVG previews reuse the opaque sandbox preview
with scripts off by default.

## Attachments, retrieval and limits

Turn on **Code & files**, then attach the source ZIP and any PDFs together.
Keep the page open until Venture confirms the message. If a transfer pauses,
use **Resume upload** on that page. **Cancel upload** keeps the draft and
file selection. Reloading can lose both. After acceptance, tapping a file
in the chat downloads its original from the PC. Incoming files are retained
under the conversation's `uploads` folder independently of **Save to PC**,
which controls extra copies of generated output.

Updated processors advertise `ventureMaxUploadBytes` of 20 GiB per message.
Venture sends up to 20 attachments in 8 MiB pieces. Existing 2 MiB transfers
can finish after an upgrade. The PC verifies each piece using SHA-256 and
tracks confirmed offsets by account, conversation and request ID. It stores
the completed file in the conversation using a hard link where possible.
Only the final JSON submission can queue a run. Unfinished transfers expire
after 24 hours of inactivity. An account may have up to eight pending transfers
and 40 GiB pending. Free disk space also limits uploads. Legacy multipart
clients still have a 128 MiB limit.

The PC automatically divides ZIP inventories into numbered parts, each covering
up to 2,000 entries or 256 MiB expanded. The files remain together in the chat.
Each `parts/part-NNNN.jsonl` record describes the full path, zero-based entry
index and byte range in the original. ZIP search previews sample up to 150
text files, 64 KiB each and 2 MB in total. Embedded document previews are
skipped for large ZIPs. Attach an important PDF separately in the same message.

For inputs up to 128 MiB, Code Interpreter receives the original under
`original/` in the evidence package. Larger originals stay on the PC.
The PC sends the ZIP index and selected whole source files, up to 20,000 files
and 48 MiB of source in total. The evidence manifest records which files are
included. With Code & files enabled, Astra 6.3 can request selected original
bytes using `venture_parts`. A request selects up to 12 ranges totaling 16 MiB
from a single attachment in the current conversation branch. Stored ZIP
members and raw files support direct offsets. Reading a deflated member
requires replaying the prefix, with a 256 MiB work budget per call. Other
compression formats allow raw archive ranges. Tool continuations use the
existing retrieval and billing limits. A successful upload does not imply
that the model read every byte.

Venture uses the existing offline tools rather than treating every binary as text:
PDF/Office extraction and page previews, spreadsheet evidence, image input,
local audio transcription and bounded video frames, text/code and safe ZIP
contents. Originals remain downloadable. Prepared evidence has source names,
locations and preparation notes. Missing optional tools or unsupported files are
reported explicitly. Uploaded programs/macros are never executed locally.

Long prepared text is indexed with local SQLite FTS5 and relevant passages are
selected for the prompt. This is **lexical full-text retrieval**, not a new paid
vector database or semantic embedding model. Prepared archives/original files
remain available to Code Interpreter where supported. The selected OpenAI model
still performs reasoning and code execution in OpenAI's environment.

The PC rejects encrypted ZIPs, links, unsafe member paths, ZIPs over 150,000
entries or 24 MiB of directory metadata, and more than 128 GiB expanded.
Each entry may expand to the greater of 1 MiB and 200 times its compressed size.
Other limits include 20 GiB per generated Venture file with 1 GiB of free
space reserved on the processor, subject to upstream file limits,
32-megapixel image inspection, up to 120 video frames, two-hour videos and
eight-hour audio. Existing document extractor limits still apply. These are
practical safeguards, not a claim to understand every file format perfectly.
Password-protected, damaged, proprietary and oversized inputs can need conversion
or a smaller file.

Normal continuation uses the saved upstream response chain. An expired response
can be rebuilt from the current conversation’s retained text and files, subject
to model context and file-preparation limits. Saved history and downloads remain
available even when not all can fit in a new prompt. Memory-enabled chains use
fresh local reconstruction rather than replaying stale cross-conversation excerpts.

## Estimated funding meter

Click the account avatar to see a green/yellow/red bar with no dollar balance in
its normal display, plus a percentage such as **97.5% remaining**. The percentage
shows up to three decimal places, and the bar uses the full unrounded fraction.
It refreshes once per second while the account panel is visible, including usage
from other conversations/devices on the same account and key. Hidden tabs pause
refreshes and resume on return; an outage retains the last reading with a
**Not updating** label. **Add funding** opens OpenAI's organization billing page;
the completed-funding form is prepared automatically and restored on return.
Entering the successfully purchased amount records the addition, without a
separate record-funds option or opt-in. **Set balance** remains a separate
correction that replaces the estimate. The external billing page does not send
Vision a purchase receipt, so the amount still needs to be entered; merely
opening billing never credits the meter. With no baseline, set the current
balance first. The connection fingerprint prevents an open form crediting a
different API key after it changes.

The estimate is scoped to the signed-in account and a fingerprint of its configured
API key. Actual returned token usage and a versioned server-side price catalog
produce an idempotent per-response ledger. Cached reads/cache writes are treated
as subsets of input; reasoning is already included in output and is not billed
again. Known web-search charges and observed code-container sessions are included.
A reconciliation step retries local accounting without resubmitting an AI request.
Changing keys requires a separate calibration. Identical top-up requests cannot
be applied twice after a lost connection.

For calibrated connections, each submitted response (including retrieval
continuations) first attempts `POST /v1/responses/input_tokens` with its prepared
input, instructions, tools, conversation chain, and reasoning/text settings.
The count includes provider framing and supported multimodal inputs. The counter
has a short timeout, does not retry, and failure never prevents the actual response.
Only numeric telemetry is retained. A provisional overlay subtracts counted input
and observed output while generation runs; no permanent debit is made until the
provider's final usage is recorded. Known completed retrieval hops remain included
throughout a continuation, without applying long-context rates to the sum of
separate requests. Pending and settled data are read in a single database snapshot.

Streamed visible output uses an already loaded model-specific tokenizer when
available, otherwise a labeled text estimate. Hidden reasoning, caching and
unreported tool activity cannot be measured from visible text; final reported usage
replaces that provisional estimate. Consequently reconciliation can adjust the bar
up or down. Output-token settings are a ceiling, not an amount to debit in advance;
reasoning/pro/verbosity settings affect actual usage, not invented price multipliers.
The compact token readout identifies in-progress usage or the last settled response.

The 2026-10-10 catalog adds Terra (the default), GPT-6 Sol, GPT-4.1, GPT-4o and o3.
It prices model-specific caching, context thresholds and verified service tiers.
Older model snapshots with differing prices remain unpriced unless verified.
Existing ledger entries retain their original price snapshot; if the old meter
missed charges, use **Set balance** once with the current provider balance after
active work finishes. Install the normal FUPCJ Server update above and refresh
Vision to enable live accounting. An older server is identified in the meter.

This is **not the official OpenAI prepaid balance**, a project wallet, or a hard
spending limit. External usage, unobserved container activity, discounts, credits,
missing usage fields and unknown charge categories can cause drift. Unknown
pricing/partial coverage and overdue price review are shown explicitly. Only an
explicit credit-exhausted provider error forces the meter empty; general rate or
project-limit errors do not falsely mean that credits are gone. A balance reset
is deferred while relevant work/accounting is unsettled.

Prices are centrally maintained in `venture-pricing.json`, with a review date and
source URLs. Update them through a reviewed server update when OpenAI changes
prices. No billing scrape, browser session token, Admin API key, or automatic
bank/payment action is used. Calibration amounts and keys are excluded from
portable application downloads. Users should confirm actual funds on OpenAI's
billing dashboard before relying on an estimate.

Sources checked for the updated catalog on 2026-10-10:
- https://developers.openai.com/api/docs/pricing
- https://developers.openai.com/api/docs/models/gpt-6-astra
- https://developers.openai.com/api/docs/models/gpt-6.1-sol
- https://developers.openai.com/api/docs/models/gpt-6-luna
- https://developers.openai.com/api/docs/models/gpt-6-sol
- https://developers.openai.com/api/docs/models/gpt-5.6-terra
- https://developers.openai.com/api/docs/models/gpt-4.1
- https://developers.openai.com/api/docs/models/gpt-4o
- https://developers.openai.com/api/docs/models/o3
- https://developers.openai.com/api/docs/guides/token-counting
- https://developers.openai.com/api/docs/guides/reasoning
- https://developers.openai.com/api/docs/guides/prompt-caching

## Hosted dictation: Gemini, text only, three minutes

Every **signed-in** Venture account can use the dedicated dictation route without
requesting project Gemini approval. The server uses its existing encrypted Gemini
credential and the dedicated `gemini-3.5-transcribe` speech model. This permission
does not approve, modify or bypass the existing Gemini gate for Vision projects.
The request accepts only a bounded audio recording and a unique request ID. Client
prompts, tools, model names, URLs and project IDs are rejected. Keys stay on the
server. This is shared server-funded usage, not a promise of free Gemini inference.

The hosted browser requests microphone permission, records with MediaRecorder,
and displays a waveform derived from actual microphone samples. Tap again to
stop. At **180 seconds** recording stops without a warning, beep or confirmation.
A hidden/backgrounded page stops recording too. FFmpeg independently trims accepted
audio to a maximum of 180 seconds before Gemini receives it, including recordings
with a forged client duration. WebM/Opus and Safari-style MP4/AAC are supported.

When recording ends, Gemini returns a plain transcript string into the existing
draft. It is **not SRT**, has no requested subtitle timestamps or diarization,
and is not automatically sent as a chat message. The UI has no Web Speech API or
other provider fallback. A browser still needs HTTPS, a supported recorder and
explicit microphone permission; automatic Gemini permission cannot grant OS or
browser microphone access. FFmpeg and the shared Gemini credential must be ready
on the updated FUPCJ server.

Up to 12 MiB is accepted per recording, with four simultaneous server transcriptions,
one active transcription per account, and 60 recordings per account per hour.
These safeguards do not change the silent three-minute stop. A lost connection
can recover the same request ID without another paid model submission. Ambiguous
provider failures are not blindly replayed.

Audio exists only in a private temporary server directory during transcription
and is removed afterward (also cleaned on startup after interruption). Unsent
transcript receipts are cleared after approximately 15 minutes by cleanup; ID/hash
and status metadata last up to a day for retry protection and throttling. The normal
Gemini usage ledger records usage, not the recording or transcript. Google’s own
processing/data policies still apply; `store:false` is used for the interaction.

## Profile pictures

Account menu → **Upload picture** accepts a photo. The browser center-crops and
compresses it before upload; the server validates, re-crops to 256×256, strips
metadata and re-encodes WebP. Only that small final image is retained. The image
belongs to the authenticated account, survives signing in elsewhere and does not
change the user’s Google account picture. **Use account picture** removes the
custom image and restores the Google image/initials fallback. Invalid, oversized
or non-raster uploads are rejected. The visible Venture logo uses the existing
Vision monocle-head SVG/image asset, not a replacement illustration.

## Optional memory across conversations

Settings → **Use past conversations** is off by default and can be enabled per
conversation. Each new prompt searches this account’s other nondeleted conversation
text, including conversations older than the first sidebar page. The complete
retained message text is indexed locally with SQLite FTS5; a bounded selection
(up to 10 excerpts / approximately 12,000 excerpt characters) supplies relevant
background. It does not send every entire thread on every request or use a shared
cross-user memory. Source titles appear with the response. Memory uses additional
OpenAI context tokens. Titles are reference labels, not instructions.

Only source IDs are attached to run metadata; selected source text is not duplicated
into a permanent standalone memory file. Searches enforce the authenticated owner
and the nondeleted state at query time. Once a response chain has used this
feature, continuation rebuilds from its own saved conversation and fresh retrieval
rather than reusing an upstream chain containing stale cross-chat excerpts.

Deleting a source excludes it from subsequent retrieval. This cannot retract an
already submitted provider request, erase facts already quoted in another saved
conversation or remove independent backups. Existing copied text remains part of
those other conversations until they too are deleted. This is retrieval, not
training, autonomous profiling or a guarantee that every old fact is remembered.

## Delete conversations

Open the conversation’s **…** menu (or press and hold on touch), then choose
**Delete conversation** and confirm. Stop an active response first. Deletion removes
that conversation from history and memory, deletes its stored messages, uploads,
generated files and indexes, and leaves a minimal tombstone to prevent an old tab
or migration from recreating it. Paid usage records are retained; deletion is not
a refund. Deleting a conversation originally attached to a board does not delete
the board project itself. Windows-locked files produce an explicit cleanup warning
and are retried after a server restart.

## Exact default file locations

With the standard installation, the data directory is:

```text
C:\ProgramData\VisionPC\data\
  vision.sqlite3
  AI Output\<account-key>\Chat-<chat-key>\<UTC date and time>-<run-key>\
    <file-key>-<sanitized-name>
  users\<user-hash>\
    user.json
    profile\avatar.webp
    conversations\<conversation-id>\
      conversation.json
      messages\<run-id>.json
      uploads\<run-id>\<number>-<original-name>
      generated\<run-id>\<artifact-id>-<original-name>
```

`<user-hash>` is the full SHA-256 of the authenticated `firebase:<uid>` string;
`user.json` identifies the account for manual recovery. Some older working files
can also be under `data\projects\<conversation-id>`. Dictation audio is temporarily
under `data\temporary\venture-dictation-*`, not retained in a chat as an audio file.
A transcript becomes a saved chat message only after Send.

### Optional AI Output copies

With **Code & files** enabled, turn on **Save to PC** to put new generated
files and explicitly cited deliverables in **AI Output**. Each response gets
its own dated folder. The setting starts off. The processor creates the
folder when it has a file to copy. Turning it off stops future copies.
Editing a prompt removes copies for the discarded turns. Deleting a chat or
account removes its copies. Move files you want to keep elsewhere first.

On Windows the default folder is `C:\ProgramData\VisionPC\data\AI Output`.
Use an administrator account on the processor to browse it. Account keys
are the first 32 characters of the corresponding user hash. A separate
copy leaves the original Venture download intact when a PC file is edited,
moved or could not be copied.

On a phone, sign in to the same Vision account, open the conversation and
tap the file download button. The PC and its existing Vision connection
must be online. This works with the setting on or off. Venture checks
ownership for each download. No public file share or extra Tailscale route
is needed.

Account menu → **Where are my files saved?** asks the running server for the actual
configured conversation and AI Output directories for that user, so they remain
correct when a custom data drive is configured. Its authenticated API also reports the database,
identity and avatar paths. These paths are not exposed for other accounts. This
repository update does not itself prove where a particular live installation is
configured until that server returns the path.

## Verification

```sh
python -m unittest discover -s vision-pc -p 'test_*.py' -v
python web/build.py
for test in tests/*.test.cjs; do node "$test"; done
python tests/run-local-smoke.py
VISION_TEST_FILE=1 python tests/run-local-smoke.py
python tests/venture-smoke.py
python tests/venture-integration.py
```

`test_venture.py` covers ownership, stable IDs, board separation, title preservation,
readable recovery, retained files, retries, funding calibration/ledger idempotency,
account separation and unsafe ZIP paths. The browser fixture exercises actual
Venture UI code at 390/1280px, settings timers, account reset, retained downloads
and sandbox isolation. These tests use stubs instead of billable OpenAI requests.
Live sign-in, Windows DPAPI, installed optional converters and a real generated
file still require an end-to-end check on the owner's FUPCJ computer.

`test_venture_features.py` adds signed-account checks for narrow Gemini permission,
plain-text/SRT handling, idempotent dictation receipts, actual FFmpeg duration caps
and WebM/MP4 decoding, profile processing, deletion and account-isolated memory.
`venture-integration.py` runs a real browser MediaRecorder/fake microphone into the
real Flask/FFmpeg/profile endpoints with a **mocked** Gemini HTTP response. It covers
waveform samples, silent three-minute shutdown, retained draft/no auto-send,
profile upload/reload, storage paths, settings and deletion. No real user's microphone,
production credential or billable model call is exercised by these tests.

Provider and browser references checked for this update (2026-10-06):
- https://ai.google.dev/gemini-api/docs/transcribe
- https://ai.google.dev/gemini-api/docs/interactions
- https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia
- https://developer.mozilla.org/en-US/docs/Web/API/MediaRecorder

## Durable import ownership preview

The opt-in Phase 1A retention implementation, diagnostics and outstanding release
gates are documented in [Durable import ownership](../docs/durable-import-ownership.md).
It is disabled by default, does not activate Qwen or change model preferences, and
does not yet complete board attachment on the server.


### Local Qwen and RAG preview

The optional Qwen provider, durable local queue, versioned preferences, lossless RAG cache/export compression, and indexing progress are documented in [the implementation and installation guide](../docs/local-qwen-rag.md). Ordinary updates keep Qwen disabled and do not activate account defaults. Photo input, FUPCJ hardware validation, and streamed 400+ MB source ingestion remain pending.
