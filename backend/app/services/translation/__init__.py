"""Keyless translation engine, inherited from the VModel project.

`edge_translate.py` is a verbatim copy of `vmodel/backend/ai/edge_translate.py`:
Google Translate via clients5 (batched) with auto language detection, a
source-language retry for texts Google echoes back untranslated, and
never-wipe semantics (a failed row keeps its original text). No API key.
"""
