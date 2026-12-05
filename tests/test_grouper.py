from core.grouper import group_duplicates


def test_chain_is_grouped_around_the_best_copy():
    # A~B and B~C, but A and C were never compared.
    pairs = [
        ("C:/v/a.mp4", "C:/v/b.mp4", 0.90),
        ("C:/v/b.mp4", "C:/v/c.mp4", 0.85),
    ]
    groups = group_duplicates(pairs, 0.8, rank=lambda path: {"a": 1, "b": 3, "c": 2}[path[5]])
    assert groups == [["C:/v/b.mp4", "C:/v/a.mp4", "C:/v/c.mp4"]]


def test_unverified_member_is_not_merged_but_stays_visible():
    pairs = [
        ("C:/v/a.mp4", "C:/v/b.mp4", 0.90),
        ("C:/v/b.mp4", "C:/v/c.mp4", 0.85),
    ]
    # A is the best copy, so C must not join A's group: they were never
    # compared. C is still a duplicate of B, so hiding it would lose a file.
    groups = group_duplicates(pairs, 0.8, rank=lambda path: {"a": 3, "b": 2, "c": 1}[path[5]])

    assert ["C:/v/a.mp4", "C:/v/b.mp4"] in groups
    chain = next(group for group in groups if "C:/v/c.mp4" in group)
    assert chain[0] == "C:/v/b.mp4"  # centred on the copy it was compared to
    assert chain == ["C:/v/b.mp4", "C:/v/c.mp4"]


def test_no_duplicate_file_is_dropped_from_the_results():
    # Path graph A~B~C~D~E: no star cover can assign every file exactly once.
    pairs = [
        ("a", "b", 0.90),
        ("b", "c", 0.90),
        ("c", "d", 0.90),
        ("d", "e", 0.90),
    ]
    groups = group_duplicates(pairs, 0.8)

    covered = {path for group in groups for path in group}
    assert covered == {"a", "b", "c", "d", "e"}
    for group in groups:
        centre = group[0]
        for member in group[1:]:
            assert {centre, member} in [set(pair[:2]) for pair in pairs]


def test_every_pair_in_a_group_has_a_verified_edge():
    pairs = [
        ("a", "b", 0.9),
        ("a", "c", 0.9),
        ("a", "d", 0.9),
        ("b", "c", 0.9),
    ]
    groups = group_duplicates(pairs, 0.8)
    assert len(groups) == 1
    centre = groups[0][0]
    edges = {tuple(sorted(pair[:2])) for pair in pairs}
    for member in groups[0][1:]:
        assert tuple(sorted((centre, member))) in edges


def test_pairs_below_threshold_are_ignored():
    pairs = [("a", "b", 0.5)]
    assert group_duplicates(pairs, 0.8) == []
