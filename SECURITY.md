# Security policy

## Supported versions

Incident Intelligence is a self-hosted, open-source project. Security fixes go into the
latest release. Please upgrade to it before you report a problem.

## Reporting a vulnerability

Please **don't open a public issue** for a security problem. Use GitHub's
private reporting instead: on this repository, go to **Security → Report a
vulnerability**.

Please include:

- what an attacker could do, and what they would need (an account? a role?
  the ability to upload a file?);
- the steps to reproduce it, against the Docker Compose setup if you can;
- the version or commit you tested.

Use only fictional data in your report. Never send real customer data, logs
or credentials.

We'll confirm we received it, look into it, and keep you updated. Once a fix
is released, we'll credit you in the release notes, unless you'd rather we
didn't.

## How Incident Intelligence is secured

[docs/security.md](docs/security.md) covers the threat model, each security
rule, and the test that proves it.
