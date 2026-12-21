# Run analysis

This file is a template for your last step. Once the portal's model runs finish, read each attempt's trajectory (**Download logs** in each model's box on your task's **Agent runs** tab), then write here what the models did and where they failed. Paste it into the **Run analysis** box at the end of that tab, or load it with **Load from .md** (README section 6). This file isn't uploaded: keep it at the top of your repo, outside your task folder.

Keep it to about a page, grounded in the portal's run logs (**Download logs** in each model's box). Quote short commands, log lines, or outputs that support each point.

**GPT-6.3 Astra, attempts passed:** of 5

Add a line like this one for every other model the portal ran.

## Where the models fail

Add one row per failed attempt.

| Model | Attempt | How far it got | Where it went wrong | Check that failed / key output |
|---|---|---|---|---|
| | | | | |

## Why they fail

What actually caused each failure? Look past "the fix was wrong" to the root cause: it sampled the logs instead of reading them in full, chased a red herring, took the loudest error for the cause, matched lines by time when it needed the request ID (or the other way around), missed a source, a time zone or a log rotation, patched the symptom (caught the error, restarted the service, turned the feature off) instead of the cause, or stopped before it reproduced the issue and checked its fix.

Do the failures share one cause or several? Do the models fail the same way?

## The capability gap

In 1 or 2 sentences, what specific log-inspection or debugging capability are the models missing? What would an experienced engineer on call have done at that step?

Does this match what you predicted under "Why it's hard" in `SUBMISSION.md`?

## Attempts that passed

If any attempt passed, what did it do differently from the ones that failed? Did that model solve it legitimately or find a shortcut?

## Non-capability failures

Did any attempt fail due to a refusal, a timeout, running out of memory or disk, a crash, a tool error that had nothing to do with the logs, or an ambiguous instruction? Fix any task issue that caused it, upload the fix, run the models again, and note what you changed.
