# Egress policy note

A short sample document, used only to produce the documentation screenshots in
`docs/technical-report.md`. It contains no real or personal information.

## Two gates before any query leaves the host

Every proposed web search passes two independent checks.

**The necessity gate** asks whether the question can be answered from stable
knowledge the agent already holds. A question about the boiling point of water
does not need the web. A question about this month's figures does. When the
necessity gate declines, no query is formed at all and nothing leaves the
machine.

**The sensitivity gate** inspects the proposed query itself. It scans for
personal detail: names, addresses, account numbers, medical specifics, anything
that would identify the person asking. This check is not advisory. A query
carrying an identifier is rejected outright rather than rewritten and retried,
because a rewrite is a guess and a guess is not a guarantee.

## The minimal query

A query that clears both gates is reduced to the smallest form that can still
answer the question. The topic survives; the context around it does not. The
minimal form is what appears in the consent dialog, so the user approves the
exact text that will be sent, not a summary of it.

## What is recorded

Each decision is written to a local audit trail with its outcome and reason.
The trail records that a gate fired and why. It never records the content of a
conversation.
