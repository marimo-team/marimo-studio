---
title: Reference
description: Exact contracts for the marimo-studio CLI, configuration files, page hosts, Page API, Python API, view providers, errors, limits, Studio API, compatibility, and glossary.
---

# Reference

| Reference                                        | Defines                                                                                                      |
| ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| [CLI](cli.md)                                    | Every `marimo-studio` command, argument, option, default, output, and exit status                            |
| [Configuration](configuration.md)                | `[tool.marimo-studio]`, `view.toml` schema 2, `states.yaml`, file locations, and environment variables       |
| [Hosts, states, and events](projections.md)      | Page hosts, value names and selectors, value codecs, host states, DOM events, and codes                      |
| [Page API](page-api.md)                          | The `marimo-studio` module imported by page code (`connect()`, `Notebook`, `StudioError`, record types)      |
| [Python API](python-api.md)                      | `marimo_studio` and `marimo_studio.authoring`                                                                |
| [View provider API](provider-api.md)             | `marimo_studio.view_providers` and `check_provider()` for third-party provider packages                      |
| [Built-in view providers](built-in-providers.md) | Built-in provider keys, starter IDs, default capabilities, options, and format helpers                       |
| [Errors and JSON](errors-and-json.md)            | CLI `--json` output, JSON Lines events, exit statuses, error codes, diagnostics, and HTTP problem types      |
| [Limits](limits.md)                              | Size, count, and timeout limits across names, files, hosts, values, renders, exports, servers, and providers |
| [Studio API](studio-api.md)                      | Narrowed host protocol surface, experimental operations, workspace API, and exported view recordings         |
| [Compatibility and support](compatibility.md)    | Supported marimo, Python, tool, browser, and storage versions, plus provider compatibility and support       |
| [Glossary](glossary.md)                          | Single definition for every term across the Studio documentation                                             |
