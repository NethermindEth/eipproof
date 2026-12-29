# eipproof

The status of an EIP in a client is a chain of evidence, not a label:

    EIP revision  ->  EELS test release  ->  client run in hive

Each cell of the matrix shows the weakest link of that chain and the reason.
No status comes from PR titles or from a grep for the EIP number.

Scope today: execution layer, forks `bogota` and `glamsterdam`, simulator `eels/consume-engine`, every EIP with EELS tests in the newest release x 5 clients.

Live site: https://nethermindeth.github.io/eipproof/ (new here? open [Start here](https://nethermindeth.github.io/eipproof/start.html))

[![GitHub repo traffic, 14 days](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FNethermindEth%2Feipproof%2Fdata%2Ftraffic%2Fbadge.json)](https://github.com/NethermindEth/eipproof/blob/data/traffic/daily.json)
GitHub repo traffic, includes maintainers; not site visits. Recorded once a day by `python -m eipproof.traffic`, history in [`traffic/daily.json`](https://github.com/NethermindEth/eipproof/blob/data/traffic/daily.json) on the `data` branch.

## How a cell is decided

- **run**: the latest hive run of the client on the newest release of the fork's EELS tag lines (`tests-hegota-devnet@` for Bogotá), filtered to the tests of the EIP.
- **pin**: the EIP commit that the EELS release was built from, compared with the EIP head on `ethereum/EIPs` master.
- **delta**: when the pin is behind, each spec change since the pin needs a covering test. A proof in `proofs/` holds a mutant: a patch to EELS that undoes the change. `eipproof prove` fills the EIP's tests with and without the mutant. The cases that flip from pass to fail are the covering tests, and they must pass in the client run. If no case flips, the change stays open.
- Open spec PRs are shown as an overlay only. They are not spec yet.
- A cell that is not proven becomes an item in the work queue (`queue.html`).

The matrix reads `eels/consume-engine` only. `api/client/<client>.json` also lists, under `runs`, the newest hive run of the client in each simulator of `config.SIMULATORS` (engine, enginex, rlp, wirex): the release from the run's sim log, failed and total from the hive listing, and `complete` (tests ran and the run did not time out). The run the matrix uses also has its image and `failure_groups`, the failed tests counted by EIP and test function. When the hive result JSON records the command of the run (`runMetadata.hiveCommand` and `clientConfig`), that run also has `reproduce`: a hive command built from those recorded values, the release tag and a filter for the first failure group, shown on the client page. A real hive run checked this form of command for Geth only (`reproduce.CHECKED`); the page says so. The archive key leaves the recorded command out, so it alone does not add a snapshot. `api/eips.json` gives each EIP the commit of the fork's meta EIP (EIP-8081 for Bogotá, EIP-7773 for Glamsterdam) that last moved its stage (`stage_commit`) and the subjects of the spec commits that tests lack (`spec_commits`). `api/releases.json` dates each release by its GitHub `published_at` (`published`, null without a published GitHub release); an older API or snapshot without the field gets no release date in the digest, which says the publish dates are not in the site API, and the commit date, marked as such, on the releases page. `notes` has the devnet and tracker named in the newest release's notes, each link only if it answered at build time.

## Code and PRs (a hint, not a verdict)

Each EIP page also shows one line per client: what the client's own repo says about the EIP. EL EIPs list the 5 EL clients; CL EIPs list Lighthouse, Prysm, Lodestar, Nimbus and Grandine; EIPs on both layers list all 10. `api/code.json` has the same data.

- **code merged**: at least 2 files on the default branch name the EIP in their path or contents (`Eip8141`, `eip_8141`, `EIP-8141`, `IsEip8141Enabled`, `TestEIP8141_Execution`; not `seip8141`), or a PR whose title names the EIP was merged into the default branch. Contents are read with `git grep` on a shallow clone at the commit shown, so the count is reproducible and uses no API quota. A PR merged into a feature branch counts only after its merge commit reaches the default branch.
- **spec changed since**: a spec change, not attested editorial, was merged after the client's last merged PR.
- **PR open**: an open PR names the EIP, or a merged one has not reached the default branch yet.
- **no named code or PR**: no file path, no file content and no PR title in the window names the EIP. Code that names only the fork (`gloas`) is not counted, so this is weak evidence for CL clients. A few EIPs have a known alias (EIP-7732 is `ePBS`) in `config.EIP_ALIASES`.

A bare number is not enough: hex blobs, genesis and lock files contain it too. A match needs the `EIP` word next to the number, and lock files, `go.sum` and genesis files are skipped. This line never changes a cell of the matrix; only tests do.

## Run it

Needs Python 3.11+, git and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/NethermindEth/eipproof && cd eipproof
make site        # install, build site/ from the committed snapshot, serve http://localhost:8765
```

Other targets (`make help` lists them):

```bash
make test        # unit, golden and site tests
make golden      # rewrite tests/golden/ after an intended output change
make build       # fetch public data, write snapshots/ and site/
make offline     # rebuild site/ from the latest snapshot, no network
make check       # HTML balance and internal links of site/
make serve       # serve site/ without rebuilding
make venv        # install the pinned dependencies into .venv
.venv/bin/python -m eipproof.cli why 8141 nethermind   # explain one cell
.venv/bin/python -m eipproof.cli --help                # all commands
```

Data sources, all public: `ethereum/EIPs`, `ethereum/execution-specs` release tags, `https://hive.ethpandaops.io/hegota` and `https://hive.ethpandaops.io/glamsterdam-quick`.

When upstream renames a fork's release line, append the new prefix to that fork's `RELEASE_PREFIXES` in `eipproof/config.py`; keep the old ones, in order from oldest to newest, so old snapshots still render. When the hive group moves, set `HIVE` to the new group. Each build checks its sources and lists what looks wrong in `source_problems` of `api/status.json` and as a warning in the run: a hive group missing from `discovery.json`, no recent run, a new unconfigured `tests-*-devnet@` line with the fork's tests, or a release without test dirs. Network reads of these checks are retried briefly; a check that still cannot run is listed apart in `source_checks_skipped` of `api/status.json` and as its own warning, not as a source problem.

## CI and deploy

- `ci` runs on every PR and on `main`: tests, an offline build, `make check` and the smoke check on the built site. `main` is protected: changes land through a PR with a green `test` check on an up-to-date branch.
- `pages` deploys only after `ci` passes on the same commit of `main`, and every hour after `make test`.
- If the list of open `ethereum/EIPs` PRs, or the files of one of them, cannot be read after retries, the live build goes on: pending spec PRs for the affected EIPs come from the newest earlier snapshot of the fork (the `--data` archive when given, else `snapshots/`) if it was taken at most 7 days ago, or none otherwise, and one `spec-prs` item in `source_problems` gives the date of the reused list or says no pending PRs are shown.
- If the live build fails, the site is built from the committed snapshot. Every page then shows "data from snapshot <date>", `api/status.json` has `"source": "snapshot"`, and the run has a warning. After 3 failures in a row the run opens or updates the issue "pages: live build falls back to snapshot"; the next live build closes it.
- After each deploy, `python -m eipproof.smoke <url> <sha>` checks the live pages and JSON, and fails the run if they are wrong.
- Run `pages` by hand with `force_fallback` to test the snapshot path.

## Weekly digest

`hegota-digest` runs Mondays at 09:00 UTC and on manual dispatch. Set the repository secret `SLACK_WEBHOOK_URL` for the target channel. A `dry_run` needs no webhook: it writes the preview and payload to the job summary without posting or saving state.

```bash
make digest                       # published API, reset preview
make digest PREV=file             # compare with a saved digest state
make digest-local                 # site/api after make build
make digest-check API=site/api PREV=file
```

The first post, an old state format, or a change of fork, Hive group or release line resets the comparison. A reset covers 28 days of test releases and fork decisions. Spec commits after the spec version in the newest test release get their own heading, which names each EIP and its stage when that is neither Scheduled nor Considered; a weekly post lists only those not in the last post. Otherwise the baseline is the last delivered snapshot (`digest/bogota.json` on `data`). A missing branch or state file starts a first post. A failed state fetch is retried and stops delivery if it still fails. When current data is available, an equal or newer saved snapshot skips delivery and state updates with an `already-posted` notice. Previews (`--dry-run` and the Make targets) still work.

`api/eips.json` includes 60 days of stage moves across all of EIP-8081, including untracked EIPs. If history is unavailable the post says so and weekly comparisons fall back to saved stages.

Failures are compared on the same release. If test volume changes by more than 10% from the saved count, both totals are shown without classifying the change as better or worse. Missing runs stay distinct from increases in failures even in condensed summaries. Older results, missing runs and unknown counts stay visible. Each client line gives failures/total per simulator, flagging runs under 90% of the largest test count on the same simulator and release. Notifications name each failing client’s largest failure count and simulator. The short unchanged form still shows client lines and requires complete current results for every simulator.

Hive run ages are measured from `end` to the API snapshot. Runs older than three days or of unknown age are marked and prevent the short form. No matching simulators, or no run known to be recent, produces a `partial` warning and defers result changes until runs are fresh. The next comparison names the snapshot of the retained results separately from the last post. Without a compatible baseline, a Hive warning alone saves the other data with empty results. The first fresh runs establish the result baseline, and that post says client results are compared from the next post. Other partial posts without a compatible baseline write no state.

`eipproof.cli digest` prints the block preview. `--payload-out` and `--fallback-out` write Block Kit and plain text payloads. Both allow 1800 visible characters, plain text at most 3900 raw. Busy weeks shorten failure groups and spec detail, then summarize regressions and coverage changes by client or count. If the change list still cannot fit, the digest reports how many lines were omitted. The webhook retries once as text only after HTTP 400, 403, 404, 410 or 413. Other errors and timeouts fail without retry or state update.

The workflow checks the execution-specs tag (`--check-release`): a 404 produces a no-data notice. Any other failed lookup, or a skipped release line check in `status.json` `source_checks_skipped`, adds a line saying the newest test release could not be confirmed; no length limit removes it. Before delivery `digestcheck` checks the payload, links and claims against Hive, EIPs and execution-specs, with a five-minute limit. It uses public data without a GitHub login or token, comparing against snapshot commits where available. Link checks make up to three attempts with backoff on network errors and HTTP 408, 429 or 5xx. Failed checks (exit 1) turn the job red after delivery, including in dry runs. Incomplete checks (exit 2) and timeouts (exit 124) give a warning. Unavailable data also fails the job and never advances state. For local checks of such a notice use `eipproof.digestcheck --allow-unavailable`.

## Check a client PR

```bash
python -m eipproof.cli pr-impact NethermindEth/nethermind 12612 --json impact.json
```

It prints Markdown: the tracked EIPs that the PR names (title, body, commits, paths, code) or whose SNAKE_CASE spec constants appear in its changed lines. For each EIP it also shows the spec version, whether the EELS tests are behind it, and the matrix cell. A match says the PR touches the EIP, not that it is correct. A PR that names neither the EIP nor one of its constants is not found.

In a client repo, `.github/actions/pr-impact` writes the same report to the job summary. It posts no comments and needs only `pull-requests: read`:

```yaml
- uses: NethermindEth/eipproof/.github/actions/pr-impact@<sha>
```

`prs.html` and `api/prs.json` list the open Nethermind PRs that touch a tracked EIP. Each hourly build refreshes them.

## Prove a spec change

1. Check out `ethereum/execution-specs` at the newest release tag.
2. Write a patch to `src/ethereum/forks/bogota/` that undoes the EIP change.
3. Run:

```bash
python -m eipproof.cli prove 8141 dc5d5fa6 --eels ../execution-specs \
  --tests tests/bogota/eip8141_frame_transactions --mutant m.patch -n 8
```

This writes `proofs/<eip>-<commit>.yaml` and copies the patch next to it. Open a PR with both files.
For a change with no behaviour, use `--editorial "<reason>"` instead.

## Credits

The code and PR status rules (files on the default branch whose path or contents name the EIP, merged PRs including ones that landed through a feature branch, spec changes after the last PR) and the CL client list are ported from Łukasz Rozmej's core-dev-dashboard and re-implemented here in Python.
