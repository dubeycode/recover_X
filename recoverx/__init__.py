"""RecoverX - authorized Android data access and removable-storage recovery.

The package is split so that recovery algorithms never import the UI:

- ``recoverx.sources``     read-only byte sources (disk images, in-memory, slices)
- ``recoverx.engines``     allocation maps, FAT/exFAT/ext4 parsers, carving, recovery engines (Quick/Deep Scan)
- ``recoverx.validation``  per-format validators and validation statuses
- ``recoverx.analysis``    evidence-based recovery feasibility assessment
- ``recoverx.adb``         ADB device detection and restricted shared-storage export
- ``recoverx.database``    SQLite schema, migrations and repository
- ``recoverx.services``    orchestration used by the UI (cases, scans, exports)
- ``recoverx.security``    authorization checks and the audit trail
- ``recoverx.ui``          PySide6 desktop interface
"""

__version__ = "0.6.1"

#: Recorded with every scan so results can be traced to the exact engine logic.
ENGINE_VERSION = "recovery-0.5.0"
