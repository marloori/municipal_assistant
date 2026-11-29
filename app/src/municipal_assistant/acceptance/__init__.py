"""Acceptance runner: versioned HTTP test cases run against a deployed app.

Requirements: docs/technical-documentation.md §2.4.

The runner is a black-box client. It talks to the app and to the case service over HTTP only,
and never imports the app's internals, so it tests what the graders will test.
"""
