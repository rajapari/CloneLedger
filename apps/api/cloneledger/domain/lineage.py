"""The lineage graph: lots as nodes, parent-to-child links as edges."""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True, slots=True)
class LotEdge:
    parent_lot_id: UUID
    child_lot_id: UUID
    session_id: UUID


@dataclass(frozen=True, slots=True)
class LineageNode:
    lot_id: UUID
    generation: int
    media_batch_id: UUID | None = None
    session_id: UUID | None = None


class LineageCycleError(ValueError):
    """Adding this edge would make a lot its own ancestor."""


@dataclass(slots=True)
class LineageGraph:
    """In-memory form of the graph.

    It is the reference for the recursive SQL queries, which are tested against it.
    """

    _nodes: dict[UUID, LineageNode] = field(default_factory=dict)
    _children: dict[UUID, set[UUID]] = field(default_factory=lambda: defaultdict(set))
    _parents: dict[UUID, set[UUID]] = field(default_factory=lambda: defaultdict(set))

    def add_lot(self, node: LineageNode) -> None:
        self._nodes[node.lot_id] = node

    def add_edge(self, edge: LotEdge) -> None:
        parent, child = edge.parent_lot_id, edge.child_lot_id
        if parent == child or parent in self.descendants([child]):
            raise LineageCycleError(f"lot {child} is already an ancestor of {parent}")
        self._children[parent].add(child)
        self._parents[child].add(parent)

    def ancestors(self, lot_ids: Iterable[UUID]) -> set[UUID]:
        return self._walk(lot_ids, self._parents)

    def descendants(self, lot_ids: Iterable[UUID]) -> set[UUID]:
        return self._walk(lot_ids, self._children)

    def quarantine_set(self, implicated: Callable[[LineageNode], bool]) -> set[UUID]:
        """Every lot that matches, plus everything grown from it."""
        roots = {lot_id for lot_id, node in self._nodes.items() if implicated(node)}
        return roots | self.descendants(roots)

    @staticmethod
    def _walk(start: Iterable[UUID], links: dict[UUID, set[UUID]]) -> set[UUID]:
        seen: set[UUID] = set()
        queue = list(start)
        while queue:
            for neighbour in links.get(queue.pop(), ()):
                if neighbour not in seen:
                    seen.add(neighbour)
                    queue.append(neighbour)
        return seen
