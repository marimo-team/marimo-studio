"""Marimo Studio's installed command-line workflows.

The command line opens Studio, serves and exports views, creates and changes
them, and checks them. Its commands, options, and output follow marimo's. Each
command uses the same Studio services as the Python API and the browser.

Human-facing commands produce readable terminal output and recovery guidance.
Automation can request stable JSON results, JSON Lines diagnostics, and exit
codes that identify usage errors, expected Studio failures, and interrupts.
"""
