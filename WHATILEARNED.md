# What I Learned — FL Studio MCP

## 2026-11-09 — Universal project export cannot imply native FLP reconstruction

- **Issue / PR:** Universal Musical Project Engine, feature branch
  `feature/dawproject-universal-reconstruction`; PR pending review.
- **Symptom/gap:** Our native FLP parser can inspect structures but has no
  qualified writer. Standard MIDI can restore notes but not complete FL Studio
  clip instances, audio warps, automation, proprietary instruments and buses.
- **Root cause:** Reading an undocumented binary event stream is not the
  inverse of safely serializing/reopening that application version's format;
  standalone MIDI carries only a subset of project semantics.
- **Solution:** Implement a bounded, versioned DAWproject graph with explicit
  track/clip/media/device relationships, preserve referenced embedded resources
  byte-for-byte, create importable per-track MIDI and a receipt that declares
  which semantics are unmapped. Always report `native_flp_created: false`
  and `fl_studio_open_verified: false`.
- **Changed files:** `src/fl_studio_mcp/utils/universal_project.py`,
  `src/fl_studio_mcp/utils/reconstruction_bundle.py`,
  `src/fl_studio_mcp/tools/universal_project.py`, registrations and tests.
- **Verification:** Synthetic source-to-bundle E2E tests; actual published
  Bitwig 5.1.6 `canon.dawproject` produced 27 of 27 notes with 1 preserved
  audio sample and no file errors. Source SHA-256:
  `ca106382d181b88268a4ae39d1e524a11167facd8b69d147125f8fd736a57f89`.
  No FL Studio live app or native saved FLP has been tested.
- **Remaining:** Actual source-format-to-native-FLP roundtrip and editable
  clip/effects/automation reconstruction are open and require proper runtime
  qualification; a successful package export is not completion.
- **Regression guard:** Tests assert source and media hashes, MIDI event
  positions, limitation flags, malformed input rejection, missing resources,
  unsupported clip time, loops and unsafe ZIP paths.
- **Commit/merge evidence:** Tracked in linked feature branch; do not call
  merged until final review and normal two-parent merge receipt exist.

## 2026-11-09 — Orphaned clip notes lost from attempted export count

- **Issue:** Discovered while implementing universal reconstruction receipt.
- **Symptom/gap:** Source clips referencing a missing track could be ignored
  entirely when summing only notes of enumerated destination tracks, yielding
  a false `source_notes=0` and apparent success despite source notes existing.
- **Root cause:** Source-note accounting occurred inside the per-known-track
  exporter loop rather than over the complete source clip graph.
- **Solution:** Count source notes globally from all clips; separately count
  exported events, detect unresolved clip track references and issue explicit
  lossy status and diagnostic.
- **Changed files:** `src/fl_studio_mcp/utils/reconstruction_bundle.py`,
  `src/fl_studio_mcp/utils/universal_project.py`,
  `tests/test_universal_project.py`.
- **Verification:** Dedicated `test_orphan_clip_notes_are_counted_as_unconverted`
  checks 3 source notes, 0 exported notes, missing-track diagnostic and loss
  receipt. Full Windows and WSL suites both passed 264 tests at the source state
  before commit; final-head smoke and Git diff checks remain required.
- **Remaining:** An operator must resolve missing track links before automatic
  native DAW reconstruction.
- **Regression guard:** Preserve this as a mandatory source-vs-export cardinality
  test; never derive source cardinality solely from successful exports.
- **Commit/merge evidence:** Feature branch pending PR/review.

## 2026-11-09 — WSL CI missing MIDI package while Windows passed

- **Issue:** Initial new-source qualification WSL import failed.
- **Symptom/gap:** WSL pytest collection raised `ModuleNotFoundError: mido`
  although the Windows project virtualenv had the dependency.
- **Root cause:** Existing shared/global WSL pytest interpreter did not include
  project's runtime MIDI dependency. Reusing shared Windows `.venv` in WSL is
  explicitly prohibited because it can replace its interpreter/packages.
- **Solution:** Create a reusable, independent WSL environment at
  `~/.venvs/flstudio-mcp-ci` with `uv venv` and install `pytest`,
  `mido` and `ruff`. Execute WSL source via canonical
  `/mnt/d/GitHub/AI/FLStudioMCP` path (no duplicate repo/worktree).
- **Changed files:** No product source change required for environment;
  targeted CI uses the reusable WSL toolchain.
- **Verification:** Targeted WSL suite passed 11 tests after environment
  restoration; subsequently Windows and WSL full suites each passed
  264 tests at the source state before commit.
- **Remaining:** Full WSL tests may require additional runtime packages;
  do not silently suppress them.
- **Regression guard:** Keep WSL CI executable isolated from Windows `.venv`;
  check interpreter package coverage before concluding source regression.
- **Commit/merge evidence:** Environment-only corrective action, not a source PR.

## 2026-11-09 — CodeRabbit PR #8: nested notes exported at incorrect outer-clip timestamps

- **Issue/PR:** #8, review thread `PRRT_kwDOVW6CJs61d1x5`; initial source `c8c8154`.
- **Symptom:** Notes found under nested `Clip` nodes were flattened onto the outer clip using the wrong starting position, despite a positive conversion-fidelity receipt.
- **Root cause:** The reader's recursive `_descendants(..., "Note")` collected inner notes, while the MIDI writer had no nested clip offset/play-window translation.
- **Solution:** The writer now excludes note-bearing clips with nested `Clip` descendants from MIDI export and records `nested_clip_timing_not_resolved`; it counts every original note as unconverted. This repairs the **false exact-fidelity claim**. Correctly rebuilding nested-clip playback remains a separate open implementation, not claimed fixed.
- **Changed files:** `src/fl_studio_mcp/utils/reconstruction_bundle.py`, `tests/test_universal_project.py`.
- **Verification:** `test_nested_note_clip_does_not_emit_wrong_midi_ticks` confirms inner clip notes are not emitted at false ticks and that the receipt reports loss; both full WSL and Windows suites passed 267 tests on the corrected source before commit.
- **Remaining:** Actual nested clip/timing reconstruction is open.
- **Prevention:** Preserve source-count vs exported-count invariant and explicit nested-timing test on every writer update.

## 2026-11-09 — CodeRabbit PR #8: malformed DAWproject archive escaped MCP handler

- **Issue/PR:** #8, review thread `PRRT_kwDOVW6CJs61d1x0`.
- **Symptom:** A corrupt `.dawproject` ZIP caused raw `BadZipFile` (and related deflate errors) to escape the inspection MCP tool; build and inspect tools handled failures inconsistently.
- **Root cause:** The two tool boundaries used different, incomplete exception tuples.
- **Solution:** One shared `_EXPECTED_ARCHIVE_ERRORS` tuple now handles relevant malformed ZIP and decompression errors in both MCP entrypoints, returning structured failures without treating invalid files as successful.
- **Changed files:** `src/fl_studio_mcp/tools/universal_project.py`, `tests/test_universal_project.py`.
- **Verification:** `test_corrupt_archive_returns_structured_error_from_both_tools` checks both return structured `BadZipFile` errors and do not create an output directory.
- **Remaining:** The underlying malformed source remains rejected, not silently repaired.
- **Prevention:** Regression test both wrappers whenever archive parsing behavior changes.

## 2026-11-09 — CodeRabbit PR #8: external audio path rejected entire source graph

- **Issue/PR:** #8, review thread `PRRT_kwDOVW6CJs61d1yF`.
- **Symptom:** A valid DAWproject with `File external="true"` and an absolute sample path failed the whole import due to the embedded-ZIP path sanitizer.
- **Root cause:** Embedded resource discovery did not distinguish **external references** from archive members.
- **Solution:** Preserve the `external` metadata, skip host-path I/O for external refs, add an `external_resource_not_read` diagnostic and an explicit unavailable/missing source-resource count in the fidelity receipt. Embedded resources are independently preserved.
- **Changed files:** `src/fl_studio_mcp/utils/universal_project.py`, `src/fl_studio_mcp/utils/reconstruction_bundle.py`, `tests/test_universal_project.py`.
- **Verification:** `test_external_dawproject_resource_is_not_read_from_host` confirms the graph loads, excludes host paths from read/copy, and still copies embedded plugin state.
- **Remaining:** Restoring external samples requires separate owner-approved asset resolution, not a filesystem guess.
- **Prevention:** Keep ZIP and host-resource classes distinct and reject host-file access by default.

## 2026-11-09 — CodeRabbit PR #8: track-hierarchy test was a no-op

- **Issue/PR:** #8 review nitpick and premerge Docstring Coverage check.
- **Symptom:** A test claimed to exercise nested track parentage, but its XML string replacement changed nothing; new functions also lacked descriptive docstrings.
- **Root cause:** The fixture never constructed a nested `Track`, and the code lacked explicit documentation coverage for changed functions.
- **Solution:** Insert a real nested child track in the fixture, assert parent ID and root parent absence, and document the helper/tool/test function contracts.
- **Changed files:** `tests/test_universal_project.py` and new universal project modules.
- **Verification:** Full WSL and Windows suites each passed 267 tests on corrected source, Ruff lint and format clean; independent exact-head rereview still required.
- **Remaining:** No claim of FL Studio-native interpretation until actual application reopen qualification.
- **Prevention:** Assert behavior exercised by each test name; prefer meaningful docstrings, not suppression of review checks.

## 2026-11-09 — PR #8 re-review: XSD boolean whitespace broke external-resource isolation

- **Symptom:** XML Schema allows surrounding XML whitespace in an external=true boolean. The parser compared exact strings and treated external=" true " as an internal ZIP path, eventually rejecting the entire source.
- **Root cause:** An XML boolean attribute was compared without applying the schema's whitespace-collapse semantics.
- **Solution:** Strip XML spaces, tabs, carriage returns and line feeds before recognizing canonical XSD true/1. External references remain graph-only; no host-path I/O.
- **Tests:** Parameterized external resource regression for true, surrounding spaces, tabs/1, and line breaks/true. WSL targeted test group 21/21 before native backend expansion.
- **Remaining:** External audio resolution itself still requires separate explicit authorization; do not interpret host paths as permitted input.
- **Prevention:** Convert typed XML schema values before branch decisions, test legal lexical variants.

## 2026-11-09 — Native FLP reconstruction had no qualified MIT writer or safe scaffold

- **Symptom:** The universal DAWproject engine could export accurate position-aware MIDI and opaque original resources, but no native FL Studio project, playlist clips or offline FLP readback existed.
- **Root cause:** An FLP writer was unqualified and the existing source parser is read-only; leading available writer candidates DawVert and PyFLP are GPLv3, not suitable as imported code in the public MIT fork. Creating FLP playlist events without observed format templates risks invalid projects.
- **Solution:** Qualified a scoped, external MIT flpkit 0.9.0 package and implemented a template-based, copy-only FLP backend that requires a blank FL-authored scaffold. Map source note clips to existing pattern/track/channel slots, patch static tempo, then independently parse and compare native notes/playlist to source mapping. Receipt explicitly records loss and marks FL Studio application open/save/reopen as unverified. No GPL source imported, installed FL Studio not touched.
- **Tests:** Public MIT binary fixtures provide synthetic composite FLP scaffold; a DAWproject fixture is converted to a native FLP offline. Exact FLP parser readback confirmed three keys/durations/positions, two playlist clips, and tempo. Source/template SHA-256 unchanged. Automated regressions cover existing destinations, invalid templates, partial nested-clip loss and structured MCP failures.
- **Remaining:** Synthetic composite scaffold is parser-qualified only; a real deliberately FL-authored blank scaffold and native FL Studio open/save/reopen semantic comparison require owner permission. Audio, effect, plugin-state, automation, buses and most DAW features remain unsupported by this backend.
- **Prevention:** Never equate a valid FLP event stream or parser readback with actual app acceptance; require independent native-app reopen evidence and per-feature fidelity receipts for completion.

## 2026-11-09 — Native FLP verification needed independent source/receipt/FLP reconciliation

- Symptom: Offline native writer checked FLP note pitch/time but omitted velocity; previous set comparisons could conceal duplicate events. A fidelity receipt could become stale or misrepresent content after published files changed. Source graph and unsupported media/effects/automation were not re-audited.
- Root cause: Readback relied on writer-local plans, and receipt success was the writer's own statement rather than independently compared source-to-FLP evidence.
- Solution: Native note readback now verifies quantized velocity plus Counter multiplicity of full note/clip tuples. New fl_audit_native_reconstruction reads the original DAWproject again, validates source/graph/FLP hashes, resolves stable source clip/note indices, checks skipped source content and tempo, and independently recomputes source vs mapped feature inventories (audio, devices, routing, sends, automation, warps, missing/external media). Writer must pass this second audit BEFORE publishing output. Both tools disclaim actual FL Studio app acceptance.
- Tests: Successful independent semantic audit preserves all input/output bytes; changed source/graph, forged app-success flags, altered mappings, tampered source inventory, modified FLP, and false matching FLP hash with a musically different velocity are rejected. Source fixture contains unconverted plugin, external audio and automation to check receipt completeness.
- Remaining: Parser readback cannot prove actual FL Studio app load/save/reopen. That still requires owner's permission with a disposable test. No installed DAW, original project or plugin was touched.
- Prevention: Keep hash integrity, independently checked source-to-output structural equivalence and real native-app acceptance as three distinct qualification gates.

## 2026-11-09 — XML attribute test normalized away its own whitespace cases

- Symptom: external attribute test flags containing literal tabs/newlines passed even though an XML 1.0 parser normalizes such attribute whitespace to spaces.
- Root cause: Constructed XML lexical input didn't preserve the characters the regression intended to exercise.
- Solution: Use XML numeric references (&#9; tab, &#10; LF, &#13; CR) and assert the decoded raw parser value contains those characters.
- Tests: Regression covers true, surrounding spaces, tab, LF, CR; external references remain excluded from host/ZIP read paths.
- Prevention: Test the post-parser representation, not just input XML text.

## 2026-11-09 — DAWproject source meter was silently left as the FLP template's 4/4

- **Issue:** PR #8, native source-to-FLP project meter. The previous native builder wrote notes, playlist clips and BPM but left the copied scaffold's existing project time signature unchanged even when DAWproject specified e.g. 3/4 or 7/8; the receipt explicitly reported meter as not written.
- **Root cause:** flpkit 0.9.0 provides a tempo writer but does not expose a project-meter writer. The native reconstruction path therefore never touched the FLP's two project-global time-signature events.
- **Solution:** Added native_flp_meter.py to use flpkit's event-stream walker to locate exactly one existing single-byte FLP event 0x11 (numerator) and 0x12 (denominator), validate legal meter values, patch only those two bytes in the copied staged FLP and reread them. The builder refuses templates with missing/ambiguous meter events rather than fabricating proprietary FLP event placement. Its independent audit re-reads the generated native signature against the original parsed DAWproject, and the receipt now marks source static meter genuinely written.
- **Files/commits:** src/fl_studio_mcp/utils/native_flp_meter.py (6f48af7), native_flp_template.py (c00a8a7), native_flp_audit.py (53048ed), tests/test_native_flp_template.py (a5ad225), source documentation updated in subsequent commits on PR #8.
- **Verification:** Inspected exact committed MIT FL Studio 25 synthetic scaffold bytes with FLP event-frame parsing: the file contains precisely one each of events 0x11/0x12 with 4/4 values and valid event-stream framing. Added regression tests for 3/4, 7/8, 5/16 reconstruction and independent readback; two-byte-only change on a copied scaffold; rejection of absent meter; and forged-output-hash meter tampering. **Important: WSL and Windows suites have NOT been run on this new remote-only commit series because the authorized Remote Desktop device was offline; do not repeat earlier 287/287 passing results as verification of this head.** Actual FL Studio application open/save/reopen remains unverified. The PR is DRAFT.
- **Prevention:** Every mapped static source property requires a native binary write, independent source-based readback, and a loss status, not merely copying it into the source graph or claiming it was preserved.

## 2026-11-09 — Full CI caught the stale native time-signature receipt assertion (PR #8)

- **Symptom:** New GitHub Actions Python 3.12 Linux and Windows full-suite jobs initially failed at tests/test_native_flp_template.py:100: the pre-existing fixture test still expected native_time_signature_written to be false after the actual writer began preserving the meter. At first exact head e60a899, 292 tests passed and one failed on Linux; Windows reported the same full-suite step failure.
- **Root cause:** The behavioral contract changed from source-meter *not written* to source-meter *written*, but the older acceptance regression was not updated alongside the source and newer positive tests.
- **Solution:** Corrected that assertion to true and retained the separate native-meter readback and tamper tests; also simplified the two-byte binary-patch regression into a direct changed-byte count assertion.
- **Files/commits:** tests/test_native_flp_template.py (f473d2a, 7935251) and this WHATILEARNED.md case on draft PR #8.
- **Verification:** Initial Linux GitHub Actions Python 3.12 run 42750780290 failed with 292 passed, 1 failed before the correction; Windows full suite also failed. Corrected executable-source commit fb4f4e0 **passed 293/293 on Windows and 293/293 on Ubuntu**, plus Ruff lint and exact-file formatting, on cross-platform GitHub Actions run 42751111588. No claim of local WSL CI or real FL Studio app acceptance (the owner's laptop remained offline).
- **Prevention:** Every change from a previously declared unsupported feature to a now-mapped native feature must update old loss/receipt tests as well as adding new positive reconstruction coverage, and both OS CI runners must qualify the exact new commit before declaring success.

## 2026-11-09 — Ruff formatting exposed two incorrectly split regression comprehensions (PR #8)

- **Symptom:** After the meter receipt assertion was repaired, GitHub Actions Linux runner 42750973759 passed all 293 tests but failed the separate Ruff formatting check for tests/test_native_flp_template.py at the new changed-byte list comprehension and existing-meter numerator locator comprehension.
- **Root cause:** Manually authored multiline comprehension expressions did not match Ruff's canonical compact formatting, and the earlier failure at the test step had prevented the later formatter step from running.
- **Solution:** Rewrote exactly the two flagged list comprehensions to the Ruff-proposed single-condition-line form in commit fb4f4e0. No behavior, assertions, production source or test inputs were weakened or bypassed.
- **Files/commits:** tests/test_native_flp_template.py at fb4f4e049e2074eac13e6b165b6cd9419a0abd03; reusable GitHub Actions cross-platform workflow at .github/workflows/universal-project-ci.yml (e60a899).
- **Verification:** On exact executable-source commit fb4f4e0, GitHub Actions run 42751111588: **Windows 293 tests passed**, **Ubuntu 293 tests passed**, Ruff lint clean on both, Ruff formatting clean on both. No claim of WSL local CI or FL Studio application open/save/reopen.
- **Prevention:** Keep a separate, always-executed formatter step after functional tests on both Windows and Linux, and use the output's explicit recommended edit rather than suppressing the check.


## 2026-12-02 — DAWproject note-clip offset and loop playback were not reconstructed (#14)

- **Symptom / gap:** The native FLP template exporter on merged PR #8 rejected every nonzero `playStart` and looped note clip, so musically relevant arrangements could be missing entire patterns even when their event timing could be mapped conservatively. Notes were previously treated as content-local without a model for played windows.
- **Root cause:** `_note_clips` only selected straightforward clips and had no source-content-to-arrangement playback-window transformation. It could not prove which note occurrences should play after an offset or across loop boundaries. The writer also lacked a guard against positive beat durations rounding to a zero-tick native note or Playlist clip.
- **Solution:** Introduced `src/fl_studio_mcp/utils/clip_playback.py` with bounded beat-time playback windows for simple, non-nested note clips; convert source `playStart` offsets and `loopStart`/`loopEnd` repetitions into source-index-traceable, pattern-local note events. Preserve one original Playlist clip per source clip, unrolling audible note repetitions in its pattern. Reject invalid/incomplete loops and excessive expansions; **never pretend notes sustaining across a clip entry/exit or loop seam have been retriggered accurately**—skip those occurrences with an explicit source-index loss diagnostic. Account for entirely unplayed source notes. Refuse native PPQ output when any positive mapped duration becomes zero ticks or a mapped note spills beyond its quantized clip.
- **Files:** `src/fl_studio_mcp/utils/clip_playback.py`, `native_flp_template.py`, `native_flp_audit.py`, `tests/test_native_clip_playback.py`, `README.md`, `docs/NATIVE_FL_TEMPLATE_BACKEND.md`. PR/commit to be attached from published feature branch.
- **Verification:** On the locally modified feature branch, exact staged implementation run on Windows Python 3.12: **303 pytest cases passed**, Ruff lint clean and new module formatting clean. Added ten tests for true offset mapping, repeat/combined-offset loop mapping, boundary loss accounting, outside-window omission, invalid/missing loop endpoints, explosion limits, and zero-tick note/clip refusal. GitHub Windows/Linux exact-head qualification remains pending publication, as does actual FL Studio application open/save/reopen.
- **Remaining limitation:** Nested/referenced clips, source note sustain crossing playback seams, audio stretch and audio clips, plugin state, mixer and automation remain unimplemented. Issue #14 remains open for nested and referenced clip behavior. No installed FL Studio or original user project was accessed.
- **Prevention:** For every new clip semantic, derive audible source windows and independently verify native pattern/Playlist events against the original source; do not treat mere source metadata preservation as native playback reconstruction or an offline parser as native DAW acceptance.


## 2026-12-02 — WSL Python 3.13 native MIDI dependency lacked ALSA development headers (PR #18)

- **Symptom:** A fresh isolated WSL Python 3.13 environment failed installing declared `python-rtmidi==1.5.8` because its Meson source build could not find `alsa` in pkg-config; `libasound2-dev` was not installed. Initial local WSL suite therefore did NOT run.
- **Root cause:** On the available WSL distribution the installed Python 3.13 resolved the native MIDI dependency to a source build, which requires ALSA development headers; the system-level installation command is explicitly blocked by Desktop Commander permissions, and must not be bypassed.
- **Solution:** Reused an **already installed** uv-managed CPython 3.12.16 interpreter, created an isolated `/home/justin/.venvs/flstudio-mcp-ci-312` test environment and installed the complete declared project `.[dev,native-flp]` dependencies, including the matching supported prebuilt `python-rtmidi` wheel. No system packages, controls, global Python, source clone or existing project install were changed.
- **Verification:** WSL exact source SHA `7b876ef7b407a9e8e73b72bd2d6873e805978723`: **303/303 pytest passed**, Ruff lint clean, four changed code/test files formatted, git diff check clean, process exit 0. Native Windows Python 3.12.14 previously passed 303/303 on that same SHA. This is genuine WSL validation, not a reused Windows receipt.
- **Prevention:** For Linux native Python dependencies, use an already installed, wheel-supported Python matching the CI matrix and document missing external SDK headers rather than suppressing dependency failures or bypassing explicit machine command restrictions.

## 2026-12-02 — GitHub Actions Universal Musical Project Engine workflow was manually disabled (PR #18)

- **Symptom:** No GitHub Actions workflow runs appeared for ready-for-review PR #18 despite changes to `src/**` and `tests/**`, while GitHub status contexts for CodeRabbit/Devin existed.
- **Root cause:** `gh workflow list --all` shows workflow ID `412853178` (`Universal Musical Project Engine`) as **`disabled_manually`**. It is NOT a green run; the reason and authority for the disabling decision were not established.
- **Solution:** Respect the manual disable: **do not re-enable, replace or bypass the workflow** without Justin's authorization. This PR merely expands the existing workflow's future Ruff formatting file list to cover new `clip_playback.py` and `test_native_clip_playback.py`; triggers and enablement remain unchanged.
- **Verification:** `gh run list` on the PR head returned no runs, while exact-head native Windows and local WSL full suites each passed 303/303. GitHub Actions remains **DISABLED / UNVERIFIED**, not equivalent to local validation.
- **Prevention:** Investigate workflow enabled/disabled state before assuming a PR triggered remote CI, and preserve explicit STOP/resource-ownership controls.


## 2026-12-02 — PR #18 CodeRabbit major: clip expansion could exhaust memory across clips

- **Issue/PR:** #14, PR #18; CodeRabbit inline thread `PRRT_kwDOVW6CJs6-4zVz`.
- **Symptom:** Thousands of individually acceptable clips could each expand notes up to the per-clip ceiling, retaining millions of note dictionaries before the FLP builder checked template capacity.
- **Root cause:** `MAX_NOTE_WINDOW_CHECKS` and `MAX_EXPANDED_NOTES` were scoped to each source clip, not the entire `qualified_note_clips` call. Skipped note occurrences also had no aggregate retention budget.
- **Solution:** The same shared playback mapper used by construction and independent audit now counts expansion scan work and retained native notes across **all** source clips. Each candidate clip pays its window×note scan cost before expansion; every native note checks the call-wide note ceiling before allocating its copied dictionary; all skipped source occurrences, including multiple notes grouped into one rejected clip, consume a call-wide occurrence budget. Overflow raises an explicit `ValueError` rather than silently truncating or publishing partial native output. The existing per-clip invalid/too-large window behavior remains explicit.
- **Files:** `src/fl_studio_mcp/utils/clip_playback.py`; `tests/test_native_clip_playback.py`. Published source/test correction commit `2538f6e6375789df2d5ebf7a2661bbad4106868b`.
- **Verification:** Local Windows Python 3.12 full **311/311 PASS**, WSL Python 3.12 native full **311/311 PASS**, and WSL Python 3.10 core full **280 passed/31 optional-backend skips**, Ruff lint + updated file formatting passed. Dedicated pure-source regression tests cover cross-clip scan, mapped-event, individual loss and grouped rejected-clip occurrence budgets; native writer regression verifies refusal before output creation. Actual FL Studio GUI is not qualified.
- **Prevention:** Expansion budgets must be tied to the *whole conversion operation*, not a repeated source element; gate allocation before retaining each copy and test multi-clip adversarial source inputs, not only single-clip cases.

## 2026-12-02 — PR #18 CodeRabbit major: optional native backend tests broke core installs

- **Issue/PR:** #14, PR #18; CodeRabbit inline thread `PRRT_kwDOVW6CJs6-4zWB`.
- **Symptom:** Four native-writer refusal tests called `build_native_flp_from_template` without checking for the optional `flpkit` dependency; core-only installations raised `RuntimeError` instead of the expected rejection `ValueError`.
- **Root cause:** The initial feature tests guarded only the common `_export` helper; direct native writer calls bypassed `pytest.importorskip('flpkit')`.
- **Solution:** All four native-writer refusal tests now use `pytest.importorskip('flpkit')`. Added backend-free pure-mapping tests for invalid/missing loop boundaries and playback window cap so core installations still verify those validations; cumulative expansion budgets are also exercised directly without importing flpkit.
- **Files:** `tests/test_native_clip_playback.py`. Published source/test correction commit `2538f6e6375789df2d5ebf7a2661bbad4106868b`.
- **Verification:** Fresh isolated Python 3.10.22 WSL core environment installed declared `.[dev]` dependencies **without flpkit**, and the full suite passed **280**, with **31 explicit optional skips**. Full native-backend suites on Windows/WSL 3.12 both passed **311/311**, demonstrating no lost native coverage. Ruff lint + formatter passed. No unapproved system package installation or CI workflow re-enablement.
- **Prevention:** Backend-only tests must guard optional imports at each direct call site; pair tests of the native writer with backend-independent pure-source validation tests that continue running on the supported core matrix.


## 2026-12-02 — Issue #14: linked Notes timeline aliases silently absent from FLP reconstruction

- **Issue/PR:** GitHub issue #14, active non-draft PR #18.
- **Symptom:** Valid DAWproject `Clip reference="..."` entries targeting an existing `Notes id="..."` timeline had no descendant notes of their own. The original source graph preserved the opaque reference string but the native selector rejected it, leaving audible linked MIDI clips out of the generated Playlist.
- **Root cause:** The XML source reader had no document-wide, ambiguity-checked IDREF resolver for musical timeline contents, and the native mapper could not distinguish a uniquely resolvable Notes alias from unsupported references to other timeline kinds.
- **Solution:** Index bounded in-document XML IDs once before parsing arrangement clips. Resolve **only** unique `Notes` timeline targets, including forward references and targets in scenes, with strict refusal/diagnostic reporting for missing, multiply declared, wrong-kind and conflicting inline-content references. Preserve the source `reference` ID and explicitly identify successful resolution in the normalized clip graph. Materialize each linked clip's played notes into its own FLP pattern at the destination clip time, maintaining original note indices, offset/loop semantics, readback verification and unchanged source/template. Distinct receipt/inventory fields account for resolved versus unsupported aliases, and the independent native audit re-parses the original file to verify all emitted native notes/clip locations. Ordinary v1 bundles with no aliases retain their original inventory keys; when references are present the new counts are required rather than silently optional. No general nested timeline or vendor plugin guessing.
- **Files:** `src/fl_studio_mcp/utils/universal_project.py`, `clip_playback.py`, `native_flp_template.py`, `native_flp_audit.py`, `tests/test_native_linked_note_clips.py`, `README.md`, `docs/NATIVE_FL_TEMPLATE_BACKEND.md`, `docs/UNIVERSAL_PROJECT_RECONSTRUCTION.md`, and existing disabled Actions workflow's future Ruff formatting input list. GitHub PR #18 feature commit is published in this session.
- **Verification:** Full Windows Python3.12 native **324/324 PASS**, full WSL Python3.12 native **324/324 PASS**, and WSL Python3.10 core **287 passed / 37 expected optional skips**; Ruff lint/format and 13 focused linked-Notes tests passed, including legacy v1 inventory-shape preservation and tampered reference-count refusal. New synthetic source-based regression covers direct alias, original arrangement positioning and separate patterns, alias loop/playStart, forward reference, scene reference, missing/non-Notes/duplicate/conflicting targets, time-unit refusal and explicit incomplete fidelity. Native FL Studio app open/save/reopen remains unverified and requires owner authorization.
- **Remaining:** Full nested Clips timeline and non-Notes reference interpretation, sustained notes across loop boundaries, audio samples, plugins/routing/automation, and real app qualification remain open; issue #14 remains in progress.
- **Prevention:** Treat `reference` as an IDREF with an explicitly typed and unique target; never infer a playable clip from an unverified link or claim an opaque source reference was reconstructed natively.

## 2026-12-02 — Issue #14: direct Notes timeUnit could be mistaken for beat time

- **Issue/PR:** GitHub issue #14, PR #18.
- **Symptom:** A `Notes` timeline declaring `timeUnit="seconds"` inside a beat-based arrangement could previously inherit the lane's beat unit, causing an unsupported source timing representation to be interpreted as beat-based native MIDI notes.
- **Root cause:** Canonical `clip.content_time_unit` used only `Clip.contentTimeUnit` and parent lane `timeUnit` while ignoring the direct child `Notes.timeUnit` (and, before alias support, referenced Notes unit).
- **Solution:** Source reader now applies precedence: explicitly declared `Clip.contentTimeUnit`, then direct or resolved Notes timeline `timeUnit`, then parent lane unit. The native playback mapper continues to accept **beat-only** note content; unsupported seconds-based note events are represented in the source graph and explicitly skipped, not assigned invented PPQ ticks.
- **Files:** `src/fl_studio_mcp/utils/universal_project.py`; `tests/test_native_linked_note_clips.py`.
- **Verification:** The source test with shared `Notes timeUnit="seconds"` verifies both the direct clip and its alias report `unsupported_time_unit` and yield zero native note mapping; Windows/WSL full regression totals as above. No live DAW acceptance claimed.
- **Prevention:** Honor time units at the actual content timeline before projecting notes into musical beat ticks; do not implicitly flatten seconds to beats.

## 2026-12-02 — DAWproject nested note clips were lost despite containing supported MIDI content (PR #18, issue #14)

- **Observed gap:** The source graph retained descendant note events inside an outer `Clip` that contained a `Clips` timeline, but the native selector refused every envelope with a nested child. Musical phrases inside an otherwise simple nested MIDI arrangement vanished from native FLP reconstruction.
- **Root cause:** DAWproject's official `Clip` grammar permits a nested `Clips` timeline. The importer collected descendant notes without their immediate child playback envelopes, so it lacked verified child-to-parent content-time transformations. See official source: https://github.com/bitwig/dawproject/blob/main/Project.xsd (clip/clips/notes types).
- **Implemented subset:** The bounded source reader identifies exactly one level of child `Clip` elements each containing directly owned `Notes`, with a single beat-time timeline and source-index-mapped note events. The shared playback mapper translates child offsets, finite `playStart`/loop windows and audible note occurrences into the parent's content timeline; the outer clip then applies its own playback windows before writing one native pattern and one Playlist clip. Supported child & parent loop repetition is independently re-read from the generated native FLP. Crossings of either playback seam remain explicit losses, not fabricated sustain or retrigger. Unsupported deeper/mixed/audio structures, disabled/truncated children, rerouted child notes, non-beat timing and ambiguous content remain unconverted.
- **Availability hardening:** All child window scans, intermediate flattened note copies, final pattern note copies and skipped source-note occurrences share call-wide resource budgets. Native PPQ still refuses duration collapse or Playlist overrun; no partial native output is published on budget failure.
- **Fidelity and compatibility:** When nested source envelopes exist, the source receipt declares resolvable versus unsupported envelopes and the native receipt declares qualified `native_nested_note_clips`. The independent auditor requires exactly matching counts and rejects mutated receipts. Unnested v1 input preserves the previous receipt inventory shape. All source/template bytes remain unchanged.
- **Changed files:** `src/fl_studio_mcp/utils/universal_project.py`, `clip_playback.py`, `native_flp_template.py`, `native_flp_audit.py`, `tests/test_native_nested_note_clips.py`, README, native backend/universal reconstruction docs and the already-disabled workflow's future Ruff formatting list.
- **Verification:** Windows Python3.12 full **338/338 PASS**, WSL Python3.12 native full **338/338 PASS**, WSL Python3.10 core (no flpkit) **295 passed / 43 optional-native skips**. Ruff lint and touched-source format checks PASS. Synthetic tests cover multiple child clips, parent loops, child loops, nested playStart, child seam losses, unsafe child structures, disabled/truncated/rerouted child envelopes, resource-budget refusal before output and auditor rejection of forged nested capability count. Git diff whitespace check and YAML parse are publication gates. No actual FL Studio app was opened; app open/save/reopen remains unresolved and separate owner-authorized gate #9.
- **Remaining:** Deeper nested Clips, nested audio, unknown non-Notes refs, general automation, mixer, plugin state and notes that sustain across playback seams remain open. Real host application acceptance remains unverified. No test result here establishes audible DAW parity, and PR #18 is open non-draft, not automatically authorized for merge.
- **Prevention:** Treat nested musical timelines as explicit typed playback envelopes; never flatten child note positions into a parent without preserving each source timing transform, capability loss accounting and a second native semantic readback.

## 2026-12-03 — Recursive DAWproject MIDI clip support and generic bundle fidelity (issue #14, PR #18)

- **Gap:** A parent Clip holding a Clips timeline could previously map one Notes-bearing child level, but a child Clip owning its own Clips timeline was rejected, losing perfectly well-formed beat-time musical content from native output.
- **Cause:** The source reader built one flat nested-note list, and the playback writer modeled only one child-to-parent transformation. The official DAWproject 1.0 Project.xsd (source SHA ef4055976e0ea5615567c363a5c83a13e79b768c, https://github.com/bitwig/dawproject/blob/main/Project.xsd) permits recursive Clip / Clips nesting.
- **Fix:** Added a typed recursive source-tree decoder with MAX_NESTED_NOTE_DEPTH=4 child levels, exact leaf/source-note index coverage, refusal of mixed media/unknown child refs/disabled/truncated/faded children and mismatched track identity, and beat-time unit inheritance. The native mapper projects note windows bottom-up through every local start/playStart/finite loop, then applies outer clip windows and emits actual native FLP note and Playlist bytes. Original source note indices preserve loop repetition identities. Notes crossing any intermediate or parent playback seam remain explicit loss rather than fabricated sustain.
- **Resource constraints:** Recursive scans, intermediate note copies, final native notes and skipped source occurrences all share call-wide operation budgets. Invalid/deeper mixed structures remain preserved in source graph but cannot silently publish guessed playable notes. Independent audit reparses original ZIP and generated FLP, checking actual note/timing/receipt inventory.
- **Additional finding:** The separate generic positioned MIDI bundle does not inherit native loop/nested/reference reconstruction. It already marked those structures unsupported. It now also refuses disabled, playStop-truncated or faded clips, rather than generating MIDI that misrepresents the source clip playback. Docs explicitly state the difference between generic MIDI bundles and native FLP reconstruction.
- **Coverage:** Tests for multi-level note windows, child and outer loops, identity/positions, seam losses, malformed or overly deep nesting, mixed media, seconds units, disabled/truncated/faded controls, and global resource refusal; source files and scaffolds untouched. Full Windows/WSL/core test evidence and published source SHA in current handoff.
- **Unverified:** Actual installed FL Studio application open/save/reopen, audio clip placement, VST/plugin state, automation, mixer, and seamless sustaining notes across clip/loop seams. No native app was launched and no private user content accessed.
- **Prevention:** Derive every nested transformation from source schema; use bounded recursion, stable source event identities, source-to-native binary readback, and explicit unsupported semantics rather than assuming universal MIDI output is equivalent to native FLP.

## 2026-12-03 — A MIDI output port falsely counted as FL Studio (proof-gap repair)

- **Observed on the real development laptop:** FL Studio application/controller was not running and the only available MIDI outputs were `Midinous Clock Port 1` and `Microsoft GS Wavetable Synth 0`. The original `MIDIConnection.connect()` implementation fell back to the first available MIDI port if no FL/IAC/loopMIDI candidate matched, then set `_connected=True` as soon as that output opened. This could identify an unrelated MIDI device as FL Studio without any controller response. `fl_connection_status` previously only checked that port-open flag. The old UI unit test also injected a success/focus payload from a fake and asserted that same payload; it never demonstrated a real FL window action.
- **Root cause:** Port-open was conflated with FL-controller responsiveness; the server had no challenge-response handshake, allowing a test of canned transport data to masquerade as application reachability. Several tests were valid narrow parser/dispatch contracts but ineligible to prove user-visible behavior.
- **Source-level fix:** Only consider explicitly selected or uniquely identified dedicated virtual ports (FLStudioMCP, Windows loopMIDI, macOS IAC, Linux Midi Through). Never send a trigger to an arbitrary output. The running FL-side controller now implements read-only `mcp.ping` with a fresh 128-bit hexadecimal nonce. The client refuses to mark the connection verified until a response from the controller echoes that exact nonce with `success=True`. A missing, forged, stale, erroneous or mismatched response closes the MIDI port and records failure. Explicit status queries repeat the challenge and invalidate formerly verified connections whose controller has disappeared. The controller script must be updated alongside the MCP client; no user's installed scripts were silently changed.
- **Repaired evidence:** Added pure protocol tests with fake output devices to verify they are rejected, mismatched/canned `success=True` cannot authenticate, ambiguous ports require explicit selection, a newly generated nonce is different on each probe, stale connection gets revoked, and the actual controller source's dispatch branch validates nonce shape and returns echo. These tests are explicitly labeled transport contracts, *not* application acceptance. Updated UI dispatch test to propagate `focused=False` even if fake backend reports `success=True`, instead of asserting fabricated UI focus. Existing offline FLP tests already compare real binary note/Playlist structures and remain legitimately scoped offline; they do not prove the native app.
- **Independent observational outcome:** A read-only unmocked `get_connection().verify_live()` on the development laptop returned **FALSE** and exit code **2** with the two real non-FL output ports. That is the correct FAIL for *live application acceptance*; it is not waived by passing offline tests. Installed FL Studio creating/opening/saving projects remains unverified and blocked under issue #9.
- **Safety and compatibility:** No FL Studio installation, project, personal files, MIDI device settings, VST or session was opened or modified. Upgraded controller deployment is required before use, explicitly documented. No CI enablement, merge, worktree, unrelated-source modification or synthetic successful app claim.
- **Principle:** A test must substantiate its **exact claim** with an independently observable postcondition; mock dispatch is a unit contract only. A project cannot be declared product-complete using protocol simulations, screenshots only saved to disk, receipt booleans, or tests deriving expected and actual from the same mock. If the real end-to-end action is not demonstrated, the product acceptance gate is FAILED/BLOCKED, regardless of passing offline tests.
