# 07 – Rust architecture

**State: deferred.** ADR-002 keeps a Rust module only if a measurement shows at least twice the speed. Rust programs
cannot run on the development PC (Windows Smart App Control), so that measurement is not possible there. It will be
done in GitHub Actions or on another PC.

| Candidate | Evidence | Verdict |
|---|---|---|
| Signature search | About half of Deep Scan time, one core used of 12 | First module |
| Allocation maps | 0.7 s for 8.4 million clusters after the bulk version in Python (1.8 s before) | Not needed |
| Hashing | `hashlib` reaches about 1.3 GiB/s | Not needed |
| Format walkers, filesystem parsers | Small share of the time | Stay in Python |

- **Crates:** start with one crate, `rx-scan`, plus its PyO3 binding. The six crates of the directive are split out
  only when there is code for them.
- **Interface:** input is a chunk of bytes and the list of formats; output is a sorted list of `(offset, format)`.
  The interpreter lock is released while scanning.
- **Rules:** `#![forbid(unsafe_code)]` in our crates; panics become Python exceptions; memory use depends on the chunk
  size and thread count only.
- **Tests:** `cargo test`, and equality with the Python search on random data, on hits at chunk borders and on the
  existing image fixtures.
- **Condition for keeping it:** ADR-002.
