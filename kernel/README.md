# kernel

The part of Bob written in plain Rattle (`.rt`), with contracts that the compiler proves when it builds
the crate. Everything else in Bob is in `../src`, also plain Rattle; its proofs are not written yet.

| Function | Contract |
|---|---|
| `is_closed(tris, n)` | A yes means `specs.Closed n tris`. Every corner names one of the first `n` vertices, no directed edge appears twice, and every edge is matched by its reverse. This is the check behind "watertight: ok". |
| `edges(tris)` | The three directed edges of each triangle, in order. |
| `in_range(tris, n)` | Yes exactly when every corner is below `n`. |
| `text(bytes)` | The text that the bytes are, or `None` exactly when they are not UTF-8. |
| `glb(json, bin)` | The bytes of a GLB file, laid out as glTF 2.0's "Binary glTF Layout" says, or `None` past the format's 4 GB limit. |

The definitions behind these contracts are in `specs/Lib.antt`. The proofs go in `proofs/`.

## Status

Proved. `bazel build //kernel` exits with 0: every `ensures` above holds for every input, checked by
Rattle's prover. The proofs are in `proofs/Lib.antt` (lemmas and answers to goals) and
`proofs/Invariants.antt` (loop invariants).

How `is_closed` is proved: after sorting, the keys are the triangles' edges in another order. The first
scan saw no two equal neighbours, so with the order the keys strictly increase and have no repeats
(`strict-nodup`). The second scan saw each key's reverse among them, and no key that is its own reverse.
A permutation keeps members and repeats, so both carry over to the edges.
