# Security policy

## Supported versions

Security fixes target the latest published Marimo Studio release and the main
branch. The project will publish a broader support policy when it maintains more
than one release line.

## Report a vulnerability

Do not open a public issue with vulnerability details.

Use GitHub private vulnerability reporting for this repository. If private
reporting is unavailable, open a minimal issue asking the maintainers for a
private contact path. Do not include technical details, reproduction steps,
credentials, hostnames, logs, screenshots, notebook source, or view source in
that issue.

Include these details in the private report:

- Affected version or commit
- The affected boundary, such as the gateway's grants and origins, source
  editing, provider execution, artifact delivery, reader serving, the browser
  host, static export, or runtime validation
- Impact and minimal reproduction steps
- Any known mitigation

Identify the credential type and location when a committed or logged credential
is involved. Rotate the credential before sharing additional evidence.

## Trust boundaries

Studio view source and installed view providers execute code. Review their
source and dependencies before use. The [frontend provider
reference](docs/reference/provider-api.md) defines provider execution, and
[Export a view](docs/guide/export.md) defines browser and static-export
boundaries.

`open`, `serve`, `view export`, runtime validation, and runtime inspection run
notebook code in a marimo process that Studio starts or attaches to. Studio
owns that process's lifecycle, timeouts, and cleanup. It provides no
operating-system security sandbox: the notebook inherits the user's
permissions, environment variables, filesystem access, and network access.
`serve` gives each reader a private copy of the notebook's folder, so a
reader's cells that write a file in it change their copy alone. Through an
absolute path, a link in the folder that points outside it, or the linked
Python environment, they reach and can write the author's files. Run these commands on trusted notebooks.
