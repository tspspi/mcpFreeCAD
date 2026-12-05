"""Improve local tetrahedral connectivity within a bounded cell budget."""

from collections import defaultdict
from math import dist, isclose

from .sweep import TET_EDGES, TET_FACES, _edge, _jacobian


def _geometry(cell, vertices):
    a, b, c, d = (vertices[node] for node in cell)
    jacobian = _jacobian(a, b, c, d)
    points = a, b, c, d
    squared_edges = sum(dist(points[i], points[j])**2 for i, j in TET_EDGES)
    quality = 12*(abs(jacobian)*.5)**(2/3)/squared_edges if squared_edges else 0.
    return quality, jacobian


def _boundary(cells, stats):
    faces = {}
    for cell, (_, determinant) in zip(cells, stats):
        if determinant < 0:
            cell = cell[1], cell[0], cell[2], cell[3]
        for side in TET_FACES:
            face = tuple(cell[i] for i in side)
            start = face.index(min(face))
            face = face[start:]+face[:start]
            key = tuple(sorted(face))
            if key not in faces:
                faces[key] = face
            elif faces[key] == (face[0], face[2], face[1]):
                faces[key] = None
            else:
                return None
    return {face for face in faces.values() if face is not None}


def _closed_link(incident):
    neighbors = defaultdict(set)
    for _, (a, b) in incident:
        neighbors[a].add(b)
        neighbors[b].add(a)
    if len(neighbors) != len(incident) or any(len(adjacent) != 2 for adjacent in neighbors.values()):
        return ()
    start = min(neighbors)
    result = [start, min(neighbors[start])]
    while len(result) < len(incident):
        previous, current = result[-2:]
        following, = neighbors[current] - {previous}
        if following in result:
            return ()
        result.append(following)
    return tuple(result) if start in neighbors[result[-1]] else ()


def _edge_replacements(cells, vertices, stats, growth):
    # Limit the index to edges incident to a weak cell. The next pass
    # includes every owner of those edges, even when its quality is high.
    incident = {_edge(cell[a], cell[b]): []
                for cell, (quality, _) in zip(cells, stats) if quality < .05
                for a, b in TET_EDGES}
    largest_ring = min(6, 4+growth)
    for index, cell in enumerate(cells):
        for a, b in TET_EDGES:
            owners = incident.get(_edge(cell[a], cell[b]))
            if owners is not None and len(owners) <= largest_ring:
                owners.append((index, tuple(cell[i] for i in range(4) if i not in (a, b))))

    choices = []
    for (u, v), owners in incident.items():
        if not 3 <= len(owners) <= largest_ring:
            continue
        loop = _closed_link(owners)
        if not loop:
            continue
        old_ids = tuple(index for index, _ in owners)
        old_stats = tuple(stats[index] for index in old_ids)
        old_quality = sorted(quality for quality, _ in old_stats)
        old_worst = old_quality[0]
        old_det = sum(abs(det) for _, det in old_stats)
        outer = _boundary((cells[index] for index in old_ids), old_stats)
        if outer is None:
            continue
        best, replacement = old_worst*1.01, None
        for offset in range(len(loop)-2):
            ring = loop[offset:]+loop[:offset]
            # Triangulate the edge link. Each triangle has one volume
            # owner on each side, with the old edge endpoints as poles.
            proposal = tuple(cell for b, c in zip(ring[1:], ring[2:])
                             for cell in ((u, ring[0], b, c), (v, ring[0], c, b)))
            trial = tuple(_geometry(cell, vertices) for cell in proposal)
            determinants = [det for _, det in trial]
            if not (min(determinants) > 0 or max(determinants) < 0):
                continue
            quality = sorted(value for value, _ in trial)
            worst = quality[0]
            if worst <= best or not isclose(sum(map(abs, determinants)), old_det, rel_tol=1e-10):
                continue
            if any(after < before for after, before in zip(quality, old_quality)):
                continue
            if _boundary(proposal, trial) == outer:
                best, replacement = worst, proposal
        if replacement is not None:
            choices.append((old_worst, -best, old_ids, replacement))
    return choices


def improve_connectivity(cells, vertices, rounds=2, growth=0):
    """Replace short edge rings in disjoint cavities within the cell budget."""
    improved = 0
    limit = len(cells) + growth
    for _ in range(rounds):
        stats = [_geometry(cell, vertices) for cell in cells]
        removed = set()
        added = []
        for _, _, old, new in sorted(_edge_replacements(cells, vertices, stats, limit-len(cells))):
            if removed.isdisjoint(old):
                if len(cells)-len(removed)+len(added)-len(old)+len(new) > limit:
                    continue
                removed.update(old)
                added.extend(new)
                improved += 1
        if not removed:
            break
        cells = [cell for i, cell in enumerate(cells) if i not in removed]
        cells.extend(added)
    return cells, improved
