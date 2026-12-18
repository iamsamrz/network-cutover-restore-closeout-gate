# Two-site network restore walkthrough

A fictional network cutover needs a baseline restore. The operator must show that the restore was approved, that the resulting baseline matches what was approved, and that both sites stayed healthy long enough to close the ticket. In this replay, Site A tracks routing neighbor state and Site B tracks optics.

The walkthrough runs offline once the tools and fixtures are available. All site names, observations, and approvals are fictional.

## From approval to closeout

| Step | Operator decision | Code and evidence |
| --- | --- | --- |
| Verify the archive | Check the archived and active report fingerprints against the promotion receipt before preparing a restore copy. | [Baseline Restore Guard](https://github.com/iamsamrz/network-cutover-baseline-restore-guard/tree/v1.0.0) |
| Review impact and approve | Review the rollback slack and handoff checks, then record an approval bound to the exact impact. | [Restore Impact Analyzer](https://github.com/iamsamrz/network-cutover-restore-impact-analyzer/tree/v1.0.0) · [Example approval verdict](https://github.com/iamsamrz/network-cutover-restore-closeout-gate/blob/v1.0.0/examples/recovered/approval.json) · [Restore Approval Gate](https://github.com/iamsamrz/network-cutover-restore-approval-gate/tree/v1.0.0) |
| Check the restored state | Compare the active reports with the approved fingerprint and evaluate fresh observations from both sites. | [Restore Reconciler](https://github.com/iamsamrz/network-cutover-restore-reconciler/tree/v1.0.0) · [Example reconciliation verdict](https://github.com/iamsamrz/network-cutover-restore-closeout-gate/blob/v1.0.0/examples/recovered/reconciliation.json) |
| Preserve and compare evidence | Verify the saved approval and reconciliation reports, then compare successive snapshots to see what recovered or regressed. | [Restore Evidence Pack](https://github.com/iamsamrz/network-cutover-restore-evidence-pack/tree/v1.0.0) · [Restore Follow-up Tracker](https://github.com/iamsamrz/network-cutover-restore-follow-up-tracker/tree/v1.0.0) |
| Establish stability | Require three passing snapshots across five minutes with gaps no longer than three minutes. | [Restore Stability Gate](https://github.com/iamsamrz/network-cutover-restore-stability-gate/tree/v1.0.0) |
| Close against current evidence | Require the latest verified evidence pack to match the exact pack used in the stability evaluation. | [Closeout Gate quick start](../../README.md#quick-start) · [Ready receipt](ready/receipt.md) · [Ready JSON](ready/verdict.json) |

## What changes the decision

| Latest evidence | Decision | Saved output |
| --- | --- | --- |
| Both sites pass at 04:05, 04:07:30, and 04:10 UTC, and the final pack matches the evaluated manifest. | **Ready to close.** Three passing snapshots cover 300 seconds. | [Markdown](ready/receipt.md) · [JSON](ready/verdict.json) |
| A healthy pack arrives at 04:12 UTC after the 04:10 stability evaluation. | **Recheck stability.** Include the new pack in the evaluation before closing. | [Markdown](recheck/receipt.md) · [JSON](recheck/verdict.json) |
| Site B has an optics observation from 04:08 UTC when checked at 04:12 UTC. | **Keep open.** Site B’s evidence exceeds the 120-second freshness limit. | [Markdown](stale/receipt.md) · [JSON](stale/verdict.json) |
| At 04:12 UTC, Site A’s routing neighbor is idle when it should be established. | **Keep open.** Site A failed its routing check. | [Markdown](failed/receipt.md) · [JSON](failed/verdict.json) |
| The latest pack belongs to a different restore. | **Invalid evidence.** The restore identity differs. | [JSON rejection report](mixed/verdict.json) |

The saved reports came from the [GitHub Actions run](https://github.com/iamsamrz/network-cutover-restore-closeout-gate/actions/runs/50196980068). To reproduce the ready case locally, follow the [quick start](../../README.md#quick-start). The [demo script](../../examples/two_site.py) generates all five cases for CI.
