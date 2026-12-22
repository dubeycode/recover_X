"""Recovery engines built on the storage, filesystem, carving and validation layers.

- ``logical``          Logical File Discovery: files that still exist (never "recovered")
- ``metadata_engine``  Filesystem Metadata Recovery: deleted FAT/exFAT/ext records (Quick Scan)
- ``deep_engine``      Unallocated Space Recovery: carving of free/unmapped regions (Deep Scan)
- ``content``          File Validation of reconstructed content
- ``model``            candidate fields and the confidence/status rules
- ``analysis``         recovery modes and Device Analysis
"""
