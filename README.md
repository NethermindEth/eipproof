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

The matrix reads `eels/consume-engine` only. `api/client/<client>.json` also lists, under `runs`, the newest hive run of the client in each simulator of `config.SIMULATORS` (engine, enginex, rlp, wirex): the release from the run's sim log, failed and total from the hive listing, and `complete` (tests ran and the run did not time out). The run the matrix uses also has its image and `failure_groups`, the failed tests counted by EIP and test function. When the hive result JSON records the command of the run (`runMetadata.hiveCommand` and `clientConfig`), that run also has `reproduce`: a hive command built from those recorded values, the release tag and a filter for the first failure group, shown on the client page. A real hive run checked this form of command for Geth only (`reproduce.CHECKED`); the page says so. The archive key leaves the recorded command out, so it alone does not add a snapshot. `api/eips.json` gives each EIP the commit of the fork's meta EIP (EIP-8081 for Bogotá, EIP-7773 for Glamsterdam) that last moved its stage (`stage_commit`) and the subjects of the spec commits that tests lack (`spec_commits`). `api/releases.json` `notes` has the devnet and tracker named in the newest release's notes, each link only if it answered at build time.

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

`hegota-digest` posts a Slack message every Monday from the published API. The text is made by `eipproof/digest.py` from the API alone, and the same input gives the same text. In order: the newest test release; what changed since the saved state (new release, stage moves linked to the EIP-8081 commit, client results that got worse then better, new spec commits); one line per client that is not clean with the failed tests of the newest hive run of each simulator, every nonzero count linked to its run and, if the client page has a hive command, a `reproduce` link at the end; under it at most 3 failure groups of the engine run; clean clients on one line; tests behind spec, as work for test authors; the Scheduled EIPs and the count of Considered ones; the devnet spec, the devnet named in the hive image tags and the test release tracker on one line; open spec PRs. With nothing new and no client worse it is three lines, failing clients linked to their pages.

The post is a Block Kit payload (`text`, `blocks`, `unfurl_links: false`, `unfurl_media: false`): a header `Hegotá weekly · <day>`, one mrkdwn section per topic with `expand: true` (release and changes; one per client that is not clean; the clean line; tests behind spec; scope and devnet), and a context block with the notes and the footer. A line is never split over two blocks; a section over 3000 characters is split at a line boundary; the header is at most 150 characters and the payload at most 50 blocks. `text` is the notification only: title, newest release, the failing clients with the count of their first failing simulator, or "all clients clean"; it has no URLs. Partial and unavailable posts use the same builder and show their warning in the blocks and in `text`.

Limits: at most 1800 visible characters (link labels, no URLs). Over it, detail is dropped in this order and the text says what was dropped: failure groups after the first, spec commits after 3, the per-EIP list of tests behind spec (one summary line stays), then other unprotected lines from the end. The release, stage moves, worse results, client result lines, the scope line and the devnet line are never dropped.

If the webhook answers the block payload with an HTTP error, `.github/scripts/slack-post.sh` posts the plain text form once. That form has the same lines with the title and snapshot time first, at most 3900 raw characters, and may also drop links: the commit link of each stage move (one link to the EIP-8081 history stays), the release links of a reset post, the reproduce links and the devnet links. No answer at all (a timeout) is not retried, as the post may have arrived; the job fails and saves no state. The script never prints the webhook URL. A dry run writes the text and the payload to the job summary.

The comparison resets, and says so, when there is no saved state, the state has an older format, or the fork, hive group or test release line changed. A missing or old state gives the line "First post in this format: client results are compared from the next post."; the other reasons are named. A reset post lists the dated facts of the last 28 days up to the snapshot instead: test releases, stage moves with the EIP-8081 commit, and spec commits the tests do not cover yet. Client results are compared only between runs on the same release. A run that did not finish or has no tests is "no complete run". Missing API fields shorten the text; they are never shown as zero.

`eipproof.cli digest` prints the text of the blocks (header, sections and context, one line each); `--payload-out` writes the Block Kit payload and `--fallback-out` the plain text payload. `make digest-check` checks the payload: the Slack limits, every link (HTTP 200) and every number against hive, EIP-8081 at master, execution-specs tags and releases, and the notification text. It fails on a line with a number it does not recognise.

```bash
make digest                    # text of the blocks from the published API
make digest-local              # the same from site/api after make build
make digest-check              # check the payload: Slack limits, every link (HTTP 200) and number against hive, EIPs and execution-specs
make digest-check API=site/api
```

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
