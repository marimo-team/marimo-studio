# @marimo-studio/notebook

The [notebook client](src/Notebook.ts) follows a notebook’s event stream
and keeps track of its cells, results, and available operations. Each source
on a page has its own client, so two notebooks can use the same cell names.

[Client](src/Client.ts) resumes interrupted streams.
[Freshness](src/Freshness.ts) checks whether a result still reflects the
current code and inputs. [Widgets](src/Widgets.ts) keeps controls in sync
with the runtime.
