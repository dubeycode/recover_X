# Contributing to RecoverX

Thank you for helping. RecoverX is used on other people's data, so two things matter more than features: it must
never change a source, and it must never claim more than it knows.

## Set up

Windows 10 or 11 with Python 3.12 or newer:

```powershell
git clone https://github.com/dubeycode/recover_X.git
cd recover_X
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe main.py
```

The C++ module is optional: `python -m tools.build_native` (see [docs/08-native-bridge-design.md](docs/08-native-bridge-design.md)).

## Before you open a pull request

1. For anything larger than a small fix, open an issue first.
2. Work on a branch. Keep one topic per pull request.
3. `python -m ruff check recoverx tools tests main.py` reports nothing and `python -m pytest` passes.
4. A bug fix comes with a test that failed before the fix.
5. Update the documents your change affects, and add a line to [docs/CHANGELOG.md](docs/CHANGELOG.md).

## Rules for the code

- **Sources are read-only.** `ByteSource` has no write method; keep it that way. Results never go to the source.
- **Say what is known.** Statuses are decided only in `recoverx/engines/recovery/model.py`. "Complete" needs a matching
  checksum. No recovery percentages, no promises.
- **Everything read from a card or phone is hostile.** Compare sizes with the volume before allocating memory, limit
  recursion, and let one damaged record be skipped instead of ending the scan.
- **Speed claims need a measurement** (`python -m tools.benchmark_baseline`).
- Released database migrations are never edited; add a new one.
- Long work runs in a worker and calls `cancel.raise_if_cancelled()` often.

## What is not accepted

Code that guesses credentials, bypasses screen locks, encryption or factory reset protection, exploits device
vulnerabilities, reads private application storage without authorization, or changes a device silently.

## Test data

**Never attach real customer data, card images, photos or phone serial numbers** to an issue, a pull request or a test.
All tests use generated data (`tests/conftest.py`, `tools/rx_images.py`).

## Licence of contributions

RecoverX is public under the [PolyForm Noncommercial License 1.0.0](LICENSE), and the maintainer also offers commercial
licences. By submitting a contribution you confirm that:

1. you have the right to submit it;
2. it may be published under the PolyForm Noncommercial License 1.0.0; and
3. you grant the maintainer (@dubeycode) a permanent, worldwide, non-exclusive, royalty-free right to use, change and
   distribute it, and to license it to others under any terms, including commercial ones.

You keep the copyright to your work. If you do not agree with point 3, please open an issue instead of a pull request.
