"""Reusable immutable MPI dependency topology with fresh scheduling state.

Only static edges and MPI call identities are compiled. Costs, arrivals and
receiver progress opportunities are evaluated again for every invocation.
"""
from collections import deque
from heapq import heappop, heappush
import math


class CompiledSchedule:
    def __init__(self, nodes, calls=(), gated_transfers=None):
        self.dependencies = tuple(tuple(n['deps']) for n in nodes)
        self.default_costs = tuple(n['cost'] for n in nodes)
        self.size = len(nodes)
        successors = [[] for _ in nodes]
        for node, deps in enumerate(self.dependencies):
            for before in deps:
                if not 0 <= before < self.size:
                    raise ValueError('Missing dependency node')
                successors[before].append(node)
        self.successors = tuple(tuple(row) for row in successors)
        self.degrees = tuple(map(len, self.dependencies))
        self.gates = [-1] * self.size
        for node, rank in (gated_transfers or {}).items():
            if not 0 <= node < self.size or rank < 0:
                raise ValueError('Invalid receiver progress gate')
            self.gates[node] = rank
        self.entry_rank = [-1] * self.size
        self.exit_rank = [-1] * self.size
        self.exit_work = [-1] * self.size
        ranks = list((gated_transfers or {}).values())
        for rank, work, api, event in calls:
            if event['function'] in ('MPI_Wait', 'MPI_Waitall', 'MPI_Waitany') and not event.get('completed_requests', []):
                continue
            self.entry_rank[work] = rank
            self.exit_rank[api] = rank
            self.exit_work[api] = work
            ranks.append(rank)
        self.ranks = max(ranks, default=-1) + 1
        self.has_gates = bool(gated_transfers)

    def solve(self, costs=None, trace=True):
        costs = self.default_costs if costs is None else costs
        if len(costs) != self.size or any(not math.isfinite(v) or v < 0 for v in costs):
            raise ValueError('Node cost must be finite and nonnegative')
        if self.has_gates:
            return self._progress(costs, trace)
        return self._plain(costs, trace)

    @staticmethod
    def _result(starts, finishes, predecessors):
        result = dict(start=starts, finish=finishes)
        if predecessors is not None:
            end = max(range(len(finishes)), key=finishes.__getitem__) if finishes else None
            path = []
            cursor = end
            while cursor is not None:
                path.append(cursor)
                cursor = predecessors[cursor]
            result.update(critical_path=path[::-1], program_s=finishes[end] if end is not None else 0.)
        return result

    def _plain(self, costs, trace):
        degrees = list(self.degrees)
        starts = [0.] * self.size
        finishes = [0.] * self.size
        predecessors = [None] * self.size if trace else None
        ready = deque(i for i, degree in enumerate(degrees) if not degree)
        visited = 0
        while ready:
            node = ready.popleft()
            deps = self.dependencies[node]
            if deps:
                before = max(deps, key=finishes.__getitem__)
                starts[node] = finishes[before]
                if trace:
                    predecessors[node] = before
            finishes[node] = starts[node] + costs[node]
            visited += 1
            for after in self.successors[node]:
                degrees[after] -= 1
                if not degrees[after]:
                    ready.append(after)
        if visited != self.size:
            raise ValueError('Dependency cycle: invalid trace or transport assumptions')
        return self._result(starts, finishes, predecessors)

    def _progress(self, costs, trace):
        degrees = list(self.degrees)
        starts = [0.] * self.size
        finishes = [0.] * self.size
        predecessors = [None] * self.size if trace else None
        active = [-1] * self.ranks
        pending = [set() for _ in range(self.ranks)]
        ready = []
        visited = 0
        progress_edges = [] if trace else None
        gates = self.gates
        dependencies = self.dependencies
        successors = self.successors
        entry_rank = self.entry_rank
        exit_rank = self.exit_rank
        exit_work = self.exit_work
        finish_at = finishes.__getitem__
        push, pop = heappush, heappop

        def schedule(node):
            receiver = gates[node]
            opportunity = -1
            if receiver >= 0:
                opportunity = active[receiver]
                if opportunity < 0:
                    pending[receiver].add(node)
                    return
                if trace:
                    progress_edges.append((node, opportunity))
            deps = dependencies[node]
            before = (deps[0] if len(deps) == 1 else max(deps, key=finish_at)) if deps else None
            if opportunity >= 0 and (before is None or finishes[opportunity] > finishes[before]):
                before = opportunity
            if before is not None:
                starts[node] = finishes[before]
                if trace:
                    predecessors[node] = before
            finishes[node] = starts[node] + costs[node]
            push(ready, (finishes[node], node))

        for node, degree in enumerate(degrees):
            if not degree:
                schedule(node)
        while ready:
            _, node = pop(ready)
            visited += 1
            rank = exit_rank[node]
            if rank >= 0 and active[rank] == exit_work[node]:
                active[rank] = -1
            rank = entry_rank[node]
            if rank >= 0:
                if active[rank] >= 0:
                    raise ValueError('Overlapping MPI calls on one rank')
                active[rank] = node
                for transfer in sorted(pending[rank]):
                    schedule(transfer)
                pending[rank].clear()
            for after in successors[node]:
                degrees[after] -= 1
                if not degrees[after]:
                    schedule(after)
        if visited != self.size:
            raise ValueError('MPI progress deadlock or dependency cycle')
        result = self._result(starts, finishes, predecessors)
        if trace:
            result['progress_edges'] = progress_edges
        return result
