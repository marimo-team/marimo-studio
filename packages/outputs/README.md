# @marimo-studio/outputs

The [output renderer](src/Routed.ts) chooses how to display each cell
output or variable value by its media type. It renders plain text, images,
and JSON [directly in the page](src/Static.ts) and loads
[marimo’s renderer](src/Marimo.ts) for other formats.

Controls from the same notebook share widget state. Controls from different
notebooks stay independent, even when their IDs match.
