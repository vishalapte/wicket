---
name: benchmark
kind: noun
summary: "Time a wicket suite on the stored mail and check its results; read-only."
pnode: [../README.md]
bearing: contract
---

# benchmark

Time a wicket suite on the stored mail and check its results; read-only. A standalone noun on
top of wicket: it calls `wicket filter` as a subprocess and `wicket.root.api.filter_root` as any
caller does, and writes only under `$XDG_STATE_HOME/wicket/benchmark/`.
