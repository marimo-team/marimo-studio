---
title: Use Studio in marimohub
description: Add Studio to a marimohub notebook, open the Studio panel in the hub's editor, and build views beside the notebook.
---

# Use Studio in marimohub

[marimohub](https://marimohub.docs.marimo.io/) is a self-hosted platform that
stores marimo notebooks and runs each editor session in a sandbox. When a
notebook depends on `marimo-studio`, the hub installs it in the sandbox, and
the Studio icon appears on the right edge of the hub's editor. Preview and
the notebook share the sandbox's kernel, so moving a control in a view reruns
the notebook's cells.

The hub reaches each editor below `/proxy/<token>/` on its own address, or on
a separate kernel domain. Studio serves its panel and views on the editor's
address in both cases, as [Use Studio behind a proxy](hosted-editors.md)
describes.

## Add Studio to the notebook

Declare `marimo-studio` in the notebook's
[PEP 723](https://peps.python.org/pep-0723/) script block, which the hub
[installs](https://marimohub.docs.marimo.io/sandbox-image#inline-dependencies)
when the sandbox starts. Stop any running session, open the notebook's
**Browse files**, add this block at the top of `notebook.py`, and save:

```python
# /// script
# dependencies = ["marimo-studio"]
# ///
```

To keep view projects between sessions, set the hub's
`MARIMOHUB_PERSIST_WORKSPACE=workspace`, as the hub's
[marimo-studio steps](https://marimohub.docs.marimo.io/apps#use-marimo-studio)
describe.

## Build views in the hub's editor

Open the notebook, click the Studio icon on the right edge of the editor, and
click **Add view**. Studio creates the view, writes its settings under
`[tool.marimo-studio]` in the script block, and shows the shell beside the
notebook. The view shows a cell's results once you run the cell in the editor.
The editor keeps those settings when it saves the notebook.

To show a notebook of the hub in a view on your own machine, see
[Use a notebook on another server](other-hosts.md).

Everything in [Work in the Studio shell](work-in-studio.md) works the same
way: edit a view's source in **Code**, and Preview loads each new build.

## Exposure modes

| `MARIMOHUB_SANDBOX_EXPOSURE` | Studio in the hub's editor                                                            |
| ---------------------------- | ------------------------------------------------------------------------------------- |
| `proxy`                      | Works. Studio's pages share the hub's origin with the editor                          |
| `subdomain`                  | Works. Studio's pages share the kernel's domain with the editor, which the hub frames |

On the shared origin of `proxy` exposure, a view's page code can act as the
notebook's editor. Build views only from code you trust as much as the
notebook, as [Use Studio behind a proxy](hosted-editors.md#layouts) explains.

**Run as app** starts `marimo run`, which serves no editor, so Studio stays
out of it. To serve a view to readers, use
[`marimo-studio serve`](serve.md) or [export the view](export.md).
