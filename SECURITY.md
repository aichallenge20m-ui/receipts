# Security policy

## Supported versions

The latest release on the `main` branch.

## Reporting a vulnerability

Please **don't open a public issue** for security problems. Use GitHub's private vulnerability reporting: the repository's **Security** tab → **Report a vulnerability**.

Include what you found, how to reproduce it and the impact. We aim to reply within 7 days.

## Scope

In scope: ways for an agent to make Receipts report DONE for work that isn't done (contract or lock tampering, Scope Guard bypasses, signature forgery), and anything that makes Receipts run code it shouldn't.

Receipts runs the check commands in your contract on your machine; treat a contract like any script you'd run. Scope Guard reduces what an agent can tamper with but isn't a sandbox; see "Honest limits" in the README.
