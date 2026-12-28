---
title: Limits
description: Every size, count, and timeout limit marimo Studio enforces across names, files, elements, values, renders, recorded states, servers, and view providers.
---

# Limits

Check these limits when you configure a view, serve readers, or record
an export. The last column describes what happens at each limit. See
[Errors and JSON](errors-and-json.md) for error codes.

## Names and files {#names-and-files}

| Limit                                             | Value                                                    | When exceeded                     |
| ------------------------------------------------- | -------------------------------------------------------- | --------------------------------- |
| View name                                         | `[a-z][a-z0-9-]*`, at most 238 UTF-8 bytes, not reserved | `invalid-view-name`               |
| Starter title                                     | 200 characters, single line                              | Rejected by `view create`         |
| Path component                                    | 255 UTF-8 bytes                                          | `configuration-error`             |
| Source document                                   | 64 MiB                                                   | `source-too-large`                |
| Build inputs of a view                            | 4,096 files, 64 MiB each, 512 MiB total                  | `configuration-error`             |
| Built page                                        | 4,096 files, 128 MiB each, 1 GiB total                   | `configuration-error`             |
| Browser export configuration (including notebook) | 16 MiB                                                   | `browser-configuration-too-large` |

A notebook has no fixed limit on the number of views.

## Elements and selectors

| Limit                                 | Value                               | When exceeded                 |
| ------------------------------------- | ----------------------------------- | ----------------------------- |
| Selector                              | 4,096 UTF-8 bytes, 64 steps         | `projection-target-too-large` |
| Targets of one element                | 256 cells, or 100 values or outputs | `projection-site-invalid`     |
| Distinct output selectors in one view | 100                                 | `view-project-error`          |
| Media types in an `accept` list       | 32                                  | `projection-accept-invalid`   |

## Values and outputs

| Limit                                           | Value                                         | When exceeded                        |
| ----------------------------------------------- | --------------------------------------------- | ------------------------------------ |
| Declared `[values.NAME]` entries in `view.toml` | 256                                           | `view-values-invalid`                |
| Declared value name                             | `[A-Za-z_][A-Za-z0-9_-]{0,127}` (128 chars)   | `view-values-invalid`                |
| Transform or rules `.py` file                   | 1 MiB UTF-8                                   | `view-values-invalid`                |
| JSON value                                      | 1,000,000 bytes, 100,000 values and keys      | `value-too-large`                    |
| Arrow table on a page                           | 64 MiB                                        | `value-too-large`                    |
| Output on a page                                | 5,000,000 bytes                               | `output-too-large`                   |
| Held media store for value reads                | 256 MiB and 1,024 items, oldest evicted first | `conflict` for one item over 256 MiB |
| File behind an output's `@file/` URL            | 256 MiB                                       | `404` or `file-too-large`            |
| Value read, including queued runs               | 300 seconds                                   | `internal` problem                   |

## Renders

| Limit                          | Value                                        | When exceeded              |
| ------------------------------ | -------------------------------------------- | -------------------------- |
| Renders per view               | 32                                           | Build rejected             |
| Files per render               | 1,024 files, 512 MiB each, 1 GiB total       | `render-too-large`         |
| Values a render reads, as JSON | 8 MiB                                        | `render-values-too-large`  |
| Outputs a render reads         | 16 MiB                                       | `render-outputs-too-large` |
| Render regions per render      | 4,096 regions, 64 reads each, 256-char label | `render-regions-limited`   |
| One render execution           | 300 seconds                                  | `render-failed`            |
| Rendered files cache           | 2 GiB and 4,096 input sets                   | Oldest evicted             |

## Recorded states

| Limit                                  | Value                                           | When exceeded                    |
| -------------------------------------- | ----------------------------------------------- | -------------------------------- |
| States (including matrix rows)         | 10,000                                          | `recorded-states-invalid`        |
| State name                             | 255 UTF-8 bytes                                 | `recorded-states-invalid`        |
| Integer value                          | ±(2^53 − 1)                                     | `recorded-states-invalid`        |
| State document, recorded value or file | 64 MiB (`limits.member_bytes`)                  | `export-error`, `too-large`      |
| Recording manifest                     | 16 MiB (`limits.manifest_bytes`)                | `export-error`                   |
| Renders of recorded states             | 10,000 per page, 512 MiB (`limits.total_bytes`) | `export-error`                   |
| Recording total                        | 512 MiB (`limits.total_bytes`)                  | `export-error`                   |
| Recording time per state               | `--record-timeout`, default 30 seconds          | `export-error`, `record-timeout` |

## Commands and servers

| Limit                                        | Value                                          | When exceeded                                         |
| -------------------------------------------- | ---------------------------------------------- | ----------------------------------------------------- |
| `--runtime-timeout`                          | Above 0, at most 300 seconds, default 60       | `usage-error`, or `runtime-timeout` when exceeded     |
| `view hold --ttl`                            | Above 0, at most 3,600 seconds, default 300    | `usage-error`                                         |
| `view hold --owner`                          | 1 to 256 non-blank characters                  | `usage-error`                                         |
| marimo startup discovery                     | 60 seconds                                     | `no-host-record` or `host-startup-error`              |
| Upstream request to marimo                   | 30 seconds to answer, 30 between chunks        | `internal` problem                                    |
| Repeats of a request a host is not ready for | Same key after `503` or a timeout, 300 seconds | `internal` problem, or the host's `503` problem       |
| Upstream event stream idle timeout           | 45 seconds                                     | `internal` problem                                    |
| `Idempotency-Key` receipt retention          | 300 seconds                                    | Subsequent calls execute again                        |
| `serve --max-readers`                        | At least 1, default 4                          | `503` page for browsers, `500 internal` for API calls |
| `serve --session-ttl`                        | At least 1 second, default 120                 | Reader marimo process stops                           |
| `serve --max-copy-size`                      | At least 0 MB, default 1000                    | `serve` refuses to start, or reader gets `internal`   |
| Workspace API request body                   | 64 KiB (384 MiB for document writes)           | `invalid-request`                                     |
| Widget message body                          | 32 MiB                                         | `invalid-request`                                     |
| Sign-in body, launch key                     | 4 KiB, 1 KiB                                   | Refused                                               |

## Provider records {#provider-records}

Studio bounds provider records to protect the host process:

| Limit                            | Value                                                                                                             |
| -------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Text field                       | 64 KiB                                                                                                            |
| Projection sites                 | 512 sites, 1 MiB each                                                                                             |
| Diagnostics                      | 512 diagnostics, 1 MiB total                                                                                      |
| Options                          | 256                                                                                                               |
| Provider process result, request | 16 MiB, 128 MiB                                                                                                   |
| Starters                         | 256 starters, up to 4,096 cell targets, 32 settings of up to 64 choices, 1 MiB preview (6 MiB total), 16 KiB icon |
| Provider command                 | 120 seconds                                                                                                       |
| Provider downloads               | 600 seconds                                                                                                       |
| Inspection                       | 120 seconds                                                                                                       |
| Tool install                     | 600 seconds                                                                                                       |

Exceeding a provider record limit fails the inspection or build with a contract
error.
