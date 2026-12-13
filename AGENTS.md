# Hard Rule: Maximum File Length (1,000–1,200 LOC)

- **Hard limit:** Keep every non-vendored source file at or below **1,000–1,200 lines of code (LOC)** (prefer < 800 LOC when authoring or splitting modules; treat 1,200 LOC as a hard ceiling).
- **No silent exceptions:** Do not exceed 1,200 LOC unless it is strictly unavoidable (for example, vendored third-party code or generated data that cannot cleanly be split). If an exception is truly required, explicitly call it out and justify it before crossing the limit.
- **When growing existing files:** Before an edit pushes a file past 1,000–1,200 LOC, split cohesive responsibilities into focused sibling modules while preserving backwards-compatible re-exports.
