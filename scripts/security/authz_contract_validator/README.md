# scripts/security/authz_contract_validator

## Purpose

Folder for `scripts/security/authz_contract_validator` implementation assets.

## Contents

- `__init__.py`
- `capability_catalog.py`
- `cli.py`
- `contract_manifest.py`
- `discovery.py`
- `frontend_local_gates.py`
- `frontend_routes.py`
- `git_inputs.py`
- `markdown_validation.py`
- `models.py`
- `runner.py`

## Notes

Keep this README updated when responsibilities or structure in this folder change.

## Public validation and review metadata (#268 companion)

Run `python scripts/security/validate_authz_capability_contract.py --base-ref <ref>`
to obtain findings for a real comparison base. `--skip-doc-touch` skips only the
paired-file change requirement; structural, catalog and review-date checks still run.
The exact Markdown `> Last reviewed:` declaration and top-level JSON
`last_reviewed` must each appear once, contain a valid ISO calendar date, and agree.
Duplicate equal declarations are errors. Prose dates and the separate architecture
review date do not replace these fields. Markdown remains canonical and JSON remains
its mirror; matrix, actor scope, findings, attestation and expiry ratchets remain
hand-maintained. The owner declined #269 (generating the Markdown matrix from the
JSON) on 2026-12-14
([decision](https://github.com/W1z4rd1c4/RiskHub/issues/269#issuecomment-7698232385)),
so this authority stays as it is and the doc-touch gate keeps requiring both files.

## Catalog coverage (RID-08 criterion reconciliation)

The catalog is opt-in per surface. For registered schema surfaces, the current
source comparison recognizes boolean fields and boolean maps, plus string arrays
explicitly declared with `string_array_fields`. The latter preserve the reviewed
identity field-ownership metadata; describing current coverage as boolean-only
would be incorrect. Backend `list[str]` and frontend `z.array(z.string())` must
agree for opted-in arrays. Existing explicitly registered interface entries check
class/method presence. The catalog is not an exhaustive validator of every response
field, every unregistered surface or runtime authorization. This companion changes
none of those supported types or opt-in boundaries.

Historical note, written for the first #268 companion: new review-date tests invoke
the real public CLI against synthetic git repositories,
including both modes, paired updates, duplicate/malformed dates and typed-array
negative controls. Only shim aliases with no repository references were retired;
existing supported/test-used compatibility exports remain. Broader legacy test
interface migration, catalog-lock restatement removal and structure-count tooling
remained separate #268 criteria, so that companion did not close the whole issue
on its own; the sections below record the later cleanup.


## Subsequent compatibility cleanup and retained evidence (#268)

After the public-fixture migration, a full tracked-readable token inventory found
13 more adapter bridges with no callers. Only those shim bindings are retired;
the same-name deep catalog, discovery and manifest implementations remain. The
frontend parser test continues importing its extractor from the deep catalog owner.
`validate`, `main`, runner-used adapters and the defensive no-diff seam are retained.
The last unused re-exports, `ContractPathReference` and `DiscoveredAuthzPath`, are
also retired from the CLI adapter; `models.py` is their only home. The adapter keeps
`Finding`, which is the return type of its public `validate`.

Public CLI tests now cover synthetic base-ref findings, paired dates, typed catalog
failures, the broad frontend doc-touch scope for a newly added page, and the
supported entrypoints after retirement. They share the synthetic repository and its
`run_cli`/`commit_all` helpers in `tests/backend/pytest/_authz_cli_test_support.py`.
No test calls the adapter's private `_validate_doc_touch` any more. The real
catalog check in `test_w3_authz_validator_documents_capabilities_red.py` also runs
through the public CLI (`--skip-doc-touch`) instead of importing
`validate_capability_catalog`.

The authz contract gate reads changed paths NUL-terminated from git and decodes
C-quoted patch headers, so files whose names git would quote (non-ASCII, quotes,
backslashes, control characters) stay subject to the doc-touch gate; a patch
section that cannot be attributed to a changed path fails validation.

`git_inputs.py` reads git output as bytes, decodes each record as UTF-8 with
`surrogateescape` and splits patches on `\n` only, so a lone `\r` in file
content can neither forge a `diff --git` header nor move an authorization token
off its `+`/`-` line. Every `git diff` runs with `--no-renames --text
--no-textconv --no-ext-diff`: a file moved out of a sensitive directory is
classified under its old path too, and `.gitattributes` (`-diff`, `binary`,
`diff=<driver>`) cannot replace a patch with "Binary files differ" or a
textconv rendering. A patch header must name the same path on both sides
(`a/X b/X`), several sections for one path (a type change) are merged, and a
changed path without a section fails validation. Untracked files are checked
against their full content. `contract_manifest.changed_diff_lines` skips
`---`/`+++` only in a section header, so a content line such as `++i` still
counts. `tests/backend/pytest/test_authz_contract_git_inputs.py` reproduces
each bypass through the public CLI.

The base reference is data, never a git option or a range. A value that starts
with `-` is refused (exit 2); the runner resolves any other value once per run
with `git -c core.warnAmbiguousRefs=true rev-parse --verify --end-of-options
<ref>^{commit}`, in the C locale, to exactly one commit id. A name that git
reports as ambiguous, such as a tag and a branch with the same name, is refused
(exit 2) instead of resolving silently to the tag. `changed_files` and
`changed_file_diffs` accept only that resolved id, and only it is passed to
`git diff`, after `--end-of-options` and before `--`. Without this,
`--base-ref=--output=<path>` made `git diff` write a file, and `--cached`, `--`,
`A..B`, `A^!` or a same-named tag at the tip silently changed what the gate
compared, so a sensitive change passed unseen. The same test module seeds each
of those values (the tag-and-branch case also with `core.warnAmbiguousRefs=false`
in the repository), asserts rejection and that no file is written, and counts
`rev-parse --verify` calls through a git shim to show one resolution per run.

## Documented exception to the "public interface only" criterion (#268)

#268 asks that validator tests use synthetic fixtures and call only the public
interface (a base reference in, findings out). The tests below are the
deliberate, reviewed exception. Each checks a fact that a synthetic public fixture
cannot establish, so moving it onto the CLI would remove the control.

In `tests/backend/pytest/test_authz_capability_contract_validator.py`:

- actual policy and sensitive-path registration: the real manifest's
  `sensitive_change_paths`, frontend local-gate classifications and business-route
  expectations, plus the omission mutants;
- canonical import identity and adapter ownership: the deep modules import directly,
  the adapter re-exports the canonical objects it keeps, and it holds no
  implementation;
- directory authority: the directory admin lifecycle stays split from the users
  directory in the real contract;
- the real contract passes `validate("HEAD", skip_doc_touch=True)`;
- defensive no-diff behavior: `contract_manifest.validate_doc_touch` fails closed
  when no diff context is supplied. The public CLI always supplies real git diffs, so
  this fallback is reachable only through the owning module;
- installed hook and CI wiring: pre-commit, Makefile and workflow inputs.

In `tests/backend/pytest/test_authz_contract_public_dates.py`:

- retirement inventory: the retired shim and bridge names are absent from the
  adapter's namespace (loaded with `runpy`) and from tracked sources. Absence of a
  name is a fact about module namespaces that no CLI output can show;
- deep-owner availability: the backend and frontend capability-field extractors in
  `capability_catalog.py` and the endpoint and frontend authorization token patterns
  in `discovery.py` and `contract_manifest.py` stay defined after their adapter
  bridges were retired. The frontend parser test
  (`tests/frontend/unit/src/services/api/schemas/__tests__/crudCapabilitySchema.parser.test.ts`)
  imports the frontend extractor by name, which is itself a lower-level consumer
  outside the CLI.

Structure inventory markers retain strict coverage, date and malformed/duplicate
checks, and any retained numeric claims must match measured Git-index facts. These
markers are observed inventory declarations, not acceptance budgets. Whole-issue
acceptance must acknowledge these retained implementation-only controls and the
explicit opt-in string-array criterion correction; it must not claim all tests are
public-only or change Markdown's documentation authority. Acceptance status itself
is recorded on #268, not here.
