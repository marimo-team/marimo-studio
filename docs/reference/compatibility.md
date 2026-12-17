---
title: Compatibility and support
description: Supported marimo, Python, tool, browser, and workspace storage versions, plus third-party view provider compatibility and support channels.
---

# Compatibility and support

Before 1.0, CLI, Python, provider, and configuration contracts may change
between minor releases.

## marimo {#marimo}

Studio connects to marimo over marimo's
[host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
v1 at `/api/marimo/v1`. The `marimo-studio` package imports nothing from
marimo and does not depend on it. Pass the marimo executable with `--marimo`
to `open`, `serve`, `validate`, `notebook inspect`, and `view export`.

Studio works with marimo `0.26.0`, the first release that serves the host
protocol, and newer. Run it with
[uv](https://docs.astral.sh/uv/), adding the packages your notebook imports:

```console
marimo-studio open analysis.py --marimo "uv run --no-project --with marimo --with polars marimo"
```

A project's own `marimo` installation works as well.

If `--marimo` publishes no usable discovery record, Studio exits with
`no-host-record`. If the host publishes a record but rejects or fails to answer
the catalog request, Studio exits with `host-startup-error` carrying the host's
error code and HTTP status when available.

## Supported environment

| Component                                           | Requirement                                                                                                           |
| --------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Python                                              | 3.10 through 3.14                                                                                                     |
| marimo                                              | 0.26.0 or newer                                                                                                       |
| [uv](https://docs.astral.sh/uv/)                    | Required when Studio prepares or reruns inside a notebook's environment                                               |
| [Deno](https://docs.deno.com/)                      | 2.9.5 or newer (from `marimo-studio[deno]`), for React, Reveal.js, Svelte, and Notebook Kit views                     |
| [Quarto](https://quarto.org/)                       | 1.9.38 or newer, for Quarto views                                                                                     |
| [Typst](https://typst.app/)                         | Python `typst` package 0.15 or newer (from `marimo-studio[typst]`), for Typst views                                   |
| [Tectonic](https://tectonic-typesetting.github.io/) | 0.15 or newer, for LaTeX views                                                                                        |
| [pixi](https://pixi.prefix.dev/)                    | Optional, 0.80 or newer, for notebooks in a pixi workspace or using `# /// script` pixi metadata                      |
| Browsers                                            | Current Chromium. Exported pages require an HTTP server, and `browser` result-host pages require HTTPS or `localhost` |

On Windows, builds and exports require
[Win32 long paths](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation)
(`LongPathsEnabled=1`, enabled as administrator, followed by restarting open
terminals and Studio). `marimo-studio serve` links each reader's copy to files
in the notebook directory, which on Windows requires symlink creation
privileges.

## Workspace storage

Studio publishes configuration and view edits atomically and checks stable file
identities. Keep notebook workspaces on filesystems that provide both:

| Platform        | Supported storage                                                                                               |
| --------------- | --------------------------------------------------------------------------------------------------------------- |
| Linux and macOS | Local ext4, XFS, Btrfs, or APFS disks, NFSv3 and NFSv4 shares, and [gVisor](https://gvisor.dev/) sandbox mounts |
| Windows         | NTFS, ReFS, SMB shares, and OneDrive or SharePoint-synced folders                                               |
| WSL 2           | Linux disk and NTFS drives mounted under `/mnt`                                                                 |

Windows cloud-sync folders use data reparse points for online files, which
Studio opens through the cloud filter. Symlinks and junctions stay outside the
workspace contract.

Object-storage mounts such as [s3fs](https://github.com/s3fs-fuse/s3fs-fuse)
and [rclone](https://rclone.org/commands/rclone_mount/) alter timestamps on
read or drop contents on directory rename, and exFAT and FAT32 renumber files
on rename. Studio treats those changes as concurrent edits and stops. Copy the
workspace onto supported local storage before opening it.

## Third-party view providers

Pin `marimo-studio` in a provider package to the minor line you test against,
such as `marimo-studio>=0.4,<0.5`.

`BuildRequest.cache_root` is the shared
[provider cache](provider-api.md#provider-caches). Key entries by inputs and
tool versions, and tolerate concurrent inspections and builds across views.

[Present a starter in the New view dialog](provider-api.md#present-a-starter-in-the-new-view-dialog)
and [Offer starter settings](provider-api.md#offer-starter-settings) specify
optional starter presentation and settings fields. Verify providers against
each supported Studio minor release with
[`check_provider()`](provider-api.md#check-provider).

The [View provider API](provider-api.md) defines process execution,
cancellation, build inputs, output validation, and conformance limits. Provider
code and child commands run with the current user's filesystem, environment,
and network authority.

## Support and security

Security fixes target the latest published release and the `main` branch.

- File bug reports and support requests in
  [GitHub Issues](https://github.com/marimo-team/marimo-studio/issues).
- Follow the [troubleshooting guide](../guide/troubleshooting.md) to collect
  redacted diagnostic output.
- Report suspected vulnerabilities privately through the
  [security policy](https://github.com/marimo-team/marimo-studio/blob/main/SECURITY.md).
