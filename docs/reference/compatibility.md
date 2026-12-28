---
title: Compatibility and support
description: Supported marimo, Python, tool, browser, and workspace storage versions, plus third-party view provider compatibility and support channels.
---

# Compatibility and support

Before 1.0, CLI, Python, provider, and configuration contracts may change
between minor releases.

## marimo {#marimo}

Studio connects to marimo through its
[host protocol](https://github.com/marimo-team/marimo/tree/main/protocols/host)
at `/api/marimo/v1`. You can install Studio and marimo in separate
environments. Use `--marimo` with `open`, `serve`, `validate`,
`notebook inspect`, or `view export` to choose the environment for the kernel.

For example, use [uv](https://docs.astral.sh/uv/) to run marimo with Polars
if your notebook imports it.

```sh
# analysis.py  Notebook to open
# --marimo     Include Polars in the kernel

marimo-studio open \
  analysis.py \
  --marimo \
    "uv run --no-project --with marimo>=0.26.0 --with polars marimo"
```

If your project already provides `marimo` on `PATH`, you can omit `--marimo`.
The examples request `marimo>=0.26.0`, the first release that serves the host
protocol.

If `--marimo` publishes no usable discovery record, Studio exits with
`no-host-record`. If the host publishes a record but rejects or fails to answer
the catalog request, Studio exits with `host-startup-error` carrying the host's
error code and HTTP status when available.

## Supported environment

| Component                                           | Requirement                                                                                       |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| Python                                              | 3.10 through 3.14                                                                                 |
| marimo                                              | 0.26.0 or newer                                                                                   |
| [uv](https://docs.astral.sh/uv/)                    | Required when Studio prepares or reruns inside a notebook's environment                           |
| [Deno](https://docs.deno.com/)                      | 2.9.5 or newer (from `marimo-studio[deno]`), for React, Reveal.js, Svelte, and Notebook Kit views |
| [Quarto](https://quarto.org/)                       | 1.9.38 or newer, for Quarto views                                                                 |
| [Typst](https://typst.app/)                         | Python `typst` package 0.15 or newer (from `marimo-studio[typst]`), for Typst views               |
| [Tectonic](https://tectonic-typesetting.github.io/) | 0.15 or newer, for LaTeX views                                                                    |
| [pixi](https://pixi.prefix.dev/)                    | Optional, 0.80 or newer, for notebooks in a pixi workspace or using `# /// script` pixi metadata  |
| Browsers                                            | Current Chromium. Serve recorded and browser exports over HTTPS or on `localhost`                 |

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

In your provider package, declare the range of Studio versions you test
against, such as `marimo-studio>=0.4,<0.5`.

`BuildRequest.cache_root` is the shared
[provider cache](provider-api.md#provider-caches). Key entries by inputs and
tool versions, and tolerate concurrent inspections and builds across views.

See [Present a starter in the New view dialog](provider-api.md#present-a-starter-in-the-new-view-dialog)
and [Offer starter settings](provider-api.md#offer-starter-settings) for
optional starter presentation and settings fields. Verify providers against
each supported Studio minor release with
[`check_provider()`](provider-api.md#check-provider).

See [View provider API](provider-api.md) for process execution, cancellation,
build inputs, output validation, and conformance limits. Provider code and
child commands run with the current user's filesystem, environment, and network
authority.

## Support and security

Security fixes target the latest published release and the `main` branch.

- File bug reports and support requests in
  [GitHub Issues](https://github.com/marimo-team/marimo-studio/issues).
- Follow the [troubleshooting guide](../guide/troubleshooting.md) to collect
  redacted diagnostic output.
- Report suspected vulnerabilities privately through the
  [security policy](https://github.com/marimo-team/marimo-studio/blob/main/SECURITY.md).
