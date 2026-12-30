---
name: run
kind: verb
invocations: ["--suite filter --runs 3 --warmups 1", "--suite filter --queries ~/.local/state/wicket/benchmark/queries-20261230T120000Z.json"]
summary: "Time each query of a suite from a query file, or from one it picks and saves, and write the results."
pnode: [../README.md]
bearing: contract
---

# run

Time each query of a suite from a query file, or from one it picks and saves, and write the results.
It starts the run detached and returns at once, printing the run id, the pid, the results file
and the run's output file. The run writes the results file as it goes (`status` `running`, then
`done` or `failed`); stdout, the output file and the results hold labels, shapes, counts and
timings only. Real values live only in the query file (0600).
