"""Dispatch Assistant - its own software, no longer part of DMDsuite.

It hosts the dmdagent plugin inside a throw-away synthetic engine and serves a
workbench page on its own port (default 8110). DMDsuite no longer imports any
of this; the only link is that both live in the same repository.
"""
