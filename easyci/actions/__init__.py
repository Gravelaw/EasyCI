"""EasyCI's action runtime (docs/spec/RUNTIME.md).

Slice R0 provides the foundations: reading `uses:` references (`refs`), resolving remote actions
to a commit and keeping them in the action cache (`resolve`), loading `action.yml` (`metadata`),
and the Node runtime that JavaScript actions run on (`node`). Running actions comes in later
slices.
"""
