# 31 – Putting split photos together

A camera or phone writes a file to the free places of a card. When these are not next to each other, the file is stored in
several pieces. After deletion, the list of the pieces is gone (always on FAT, often on exFAT and ext4). Both scans then
read on at the wrong place and get a photo that is grey or mixed from some point on.

RecoverX looks for the missing pieces of **JPEG photos** in the free space nearby. It can find only pieces that still
exist: an overwritten piece is gone, and such a photo stays "corrupted" or "incomplete".

## How it works

1. **When:** a photo starts at a free cluster, but what follows is damaged. Quick Scan and Deep Scan both ask for it.
2. **Graph:** every free cluster is a node. An edge from A to B means "B can follow A".
3. **Hard rules:** the compressed data must make sense across the joint: known codes, values in range, restart markers in
   the right order. Text and empty clusters are left out from the start.
4. **Weight of an edge:** the first picture row after a joint is compared with the row above it. Data from a wrong place is
   a real picture too, smooth from left to right, but it does not match the row above. Each further joint costs extra.
5. **Search:** the A* algorithm with a binary heap always goes on with the most promising path. Foreign data can go
   unnoticed for a while, so joints are also tried some clusters before the place where the data stopped making sense.
6. **Accepted** only when every picture block is there, the end marker comes exactly then, a recorded file size matches, and
   the result passes the same strict check as every photo. When two *different* photos fit about equally well, there is
   no result: RecoverX does not guess.

The numbers behind the rules are at the top of `engines/recovery/jpeg_rebuild.py`, with their reasons.

## What the result says

Status *recoverable*, completeness *unknown*, with the advice to look at the picture. Confidence is *medium* when a deleted
record confirms the size, else *low*. It is also *low* when the time was used up before every other combination was compared.
It is never *high*: a good fit is no proof.

## Two versions of the same search

| | Compiled program `rx_rebuild` (C++) | Python version |
|---|---|---|
| Used when | It was built and Windows lets it run | Otherwise |
| Search area | 64 MiB of free space after the header, 16 MiB before it | The same, but at most 2,048 clusters after and 512 before |
| Isolation | Own process; a crash or a wrong answer cannot harm RecoverX | Inside RecoverX, memory-safe |

*About* shows which one is used. The program gets its job as text on standard input and answers on standard output. It
opens the image for reading only. RecoverX checks the answer: pieces that are not free clusters of the job are refused.
`RECOVERX_NO_NATIVE=1` switches it off.

## Limits

- Only baseline JPEG (what cameras and most phones write). Progressive photos, HEIC, videos and documents are not covered.
- At most 20 seconds per photo and 15 minutes per scan. Large photos, small clusters and many pieces need more time and
  may not be found; a busy or slow PC finds fewer. Notes in the scan result say how many photos were tried.
- The headers of the photo must be in one piece (usually the first cluster or clusters).
- Pieces far away from the header are not found.
- Measured with generated photos only: [22-performance-benchmarks.md](22-performance-benchmarks.md#split-photos).

Tests: `tests/test_photo_rebuild.py`, `native/cpp/tests/jpeg_rebuild_test.cpp`. Measurement:
`python -m tools.measure_photo_rebuild` (add `--program` for the compiled version).
