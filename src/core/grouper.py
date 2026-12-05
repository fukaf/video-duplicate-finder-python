# src/core/grouper.py
"""Turn duplicate pairs into groups that are safe to delete from.

Chained merging is unsafe: given ``A~B`` and ``B~C`` the old GUI produced
``[A, B, C]`` even when ``A`` and ``C`` were never compared, then offered to
delete "lower quality" members of that group.

Groups here are stars centred on the copy that will be kept. Every member has
a verified similarity edge to the centre, so deleting the other members is
always backed by a real comparison with the file that survives.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

Pair = Tuple[str, str, float]
# Any sortable value works: a float score, or a tuple when ties must be broken
# by finer signals (resolution, bitrate, size).
Rank = Callable[[str], Any]


class _UnionFind:
    def __init__(self) -> None:
        self._parent: Dict[str, str] = {}

    def find(self, node: str) -> str:
        self._parent.setdefault(node, node)
        root = node
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[node] != root:
            self._parent[node], node = root, self._parent[node]
        return root

    def union(self, left: str, right: str) -> None:
        root_left, root_right = self.find(left), self.find(right)
        if root_left != root_right:
            self._parent[root_right] = root_left

    def components(self) -> List[Set[str]]:
        groups: Dict[str, Set[str]] = defaultdict(set)
        for node in list(self._parent):
            groups[self.find(node)].add(node)
        return list(groups.values())


def group_duplicates(
    pairs: Iterable[Pair],
    min_similarity: float = 0.0,
    rank: Optional[Rank] = None,
) -> List[List[str]]:
    """Return star-shaped duplicate groups of at least two files.

    ``rank`` scores how much a file deserves to be kept (higher is better).
    The best-ranked file becomes the centre and the only survivor; every other
    member has a direct edge to it.

    A path graph such as ``A~B~C~D~E`` cannot be split into stars without
    losing a file, so the leftovers get their own star centred on the already
    grouped neighbour they actually match. Such a group overlaps the previous
    one at its centre, which is deliberate: every deletion stays backed by a
    real comparison, and no duplicate is hidden from the user.
    """
    adjacency: Dict[str, Dict[str, float]] = defaultdict(dict)
    union_find = _UnionFind()

    for path1, path2, similarity in pairs:
        if similarity < min_similarity:
            continue
        adjacency[path1][path2] = similarity
        adjacency[path2][path1] = similarity
        union_find.union(path1, path2)

    groups: List[List[str]] = []
    for component in union_find.components():
        unassigned = set(component)
        while len(unassigned) >= 2:
            centre = max(
                unassigned,
                key=lambda path: (
                    rank(path) if rank else 0.0,
                    len(adjacency[path]),
                    path,
                ),
            )
            members = sorted(
                path for path in unassigned if path != centre and path in adjacency[centre]
            )
            if not members:
                unassigned.discard(centre)
                continue
            groups.append([centre] + members)
            unassigned.discard(centre)
            unassigned.difference_update(members)

    # Files whose only duplicates were absorbed by a bigger star. Attach each
    # to the best match it actually has, so nothing vanishes from the results.
    grouped = {path for group in groups for path in group}
    residual: Dict[str, List[str]] = defaultdict(list)
    for path in adjacency:
        if path in grouped or not adjacency[path]:
            continue
        centre = max(
            adjacency[path].items(),
            key=lambda item: (
                item[1],
                rank(item[0]) if rank else 0.0,
                item[0],
            ),
        )[0]
        residual[centre].append(path)
    for centre, members in residual.items():
        groups.append([centre] + sorted(members))

    groups.sort(key=lambda group: (-len(group), group[0]))
    return groups
