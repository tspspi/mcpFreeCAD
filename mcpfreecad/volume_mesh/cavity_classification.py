"""Classify ambient tetrahedra after recovering all oriented CAD facets."""

from array import array
from math import isclose, isfinite

from .sweep import Limits, MeshError, TET_FACES, _face_key, _jacobian, _point


_OPPOSITE = tuple(next(i for i in range(4) if i not in face) for face in TET_FACES)


def retain_interior(surface, tetrahedra, *, points=None, limits=Limits()):
    """Return tetrahedra inside an oriented, recovered CAD boundary.

    The ambient tetrahedralization must recover each input surface triangle
    exactly or provide the surface after conforming subdivision. This operation
    does not generate tetrahedra or recover faces.
    """
    points = surface.points if points is None else points
    node_count = len(points) // 3
    count, remainder = divmod(len(tetrahedra), 4)
    if remainder or not count or len(points) % 3 or not all(map(isfinite, points)):
        raise MeshError('The ambient tetrahedralization has invalid node or cell records.')
    # Allow for four dictionary entries per cell, including table growth,
    # and reserve linear packed storage for adjacency and traversal.
    limits.check(node_count, count, 4*count*208 + count*32)
    node_bits = (node_count-1).bit_length()
    slot_bits = (4*count).bit_length()
    slot_mask = (1 << slot_bits)-1
    incidence = {}
    neighbors = array('i', [-1]) * (count * 4)
    tags = bytearray(count)
    pending = array('I')

    def mark(cell, tag):
        if tags[cell] not in (0, tag):
            raise MeshError('Recovered surface assigns conflicting inside and outside labels.')
        if not tags[cell]:
            tags[cell] = tag
            pending.append(cell)

    # Store two nonzero side slots per face. The slot determines the
    # tetrahedron, its local face, and the opposite corner.
    for cell in range(count):
        tet = tetrahedra[4*cell:4*cell+4]
        if len(set(tet)) != 4 or min(tet) < 0 or max(tet) >= node_count:
            raise MeshError('An ambient tetrahedron has invalid connectivity.')
        determinant = _jacobian(*(_point(points, node) for node in tet))
        if not isfinite(determinant) or determinant <= 0:
            raise MeshError('Ambient tetrahedra must have positive orientation.')
        for side, indices in enumerate(TET_FACES):
            key = _face_key((tet[i] for i in indices), node_bits)
            owners = incidence.get(key, 0)
            if owners >> slot_bits:
                raise MeshError('More than two ambient tetrahedra share a face.')
            slot = cell*4+side+1
            incidence[key] = (slot << slot_bits) | owners if owners else slot
    for facets in surface.faces.values():
        for offset in range(0, len(facets), 3):
            vertices = facets[offset:offset+3]
            if min(vertices) < 0 or max(vertices) >= node_count:
                raise MeshError('A CAD boundary facet has an invalid corner node.')
            owners = incidence.pop(_face_key(vertices, node_bits), 0)
            if not owners:
                raise MeshError('The ambient mesh did not recover every CAD boundary facet.')
            face = [_point(points, node) for node in vertices]
            inside = 0
            while owners:
                slot = (owners & slot_mask)-1
                owners >>= slot_bits
                cell, side = divmod(slot, 4)
                opposite = tetrahedra[4*cell + _OPPOSITE[side]]
                determinant = _jacobian(*face, _point(points, opposite))
                if not isfinite(determinant) or determinant == 0:
                    raise MeshError('A recovered CAD facet has an invalid volume owner.')
                mark(cell, 1 if determinant < 0 else 2)
                inside += determinant < 0
            if inside != 1:
                raise MeshError('A recovered CAD facet must have exactly one interior owner.')
    for owners in incidence.values():
        first = (owners & slot_mask)-1
        second = (owners >> slot_bits)-1
        if second < 0:
            mark(first//4, 2)
        else:
            neighbors[first] = second//4
            neighbors[second] = first//4
    incidence.clear()
    cursor = 0
    while cursor < len(pending):
        cell = pending[cursor]
        cursor += 1
        for other in neighbors[cell*4:cell*4+4]:
            if other >= 0:
                mark(other, tags[cell])
    if 0 in tags:
        raise MeshError('There is an unclassified component in the ambient tetrahedralization.')
    interior = array('I')
    volume = 0.0
    for cell, tag in enumerate(tags):
        if tag == 1:
            tet = tetrahedra[4*cell:4*cell+4]
            interior.extend(tet)
            volume += _jacobian(*(_point(points, node) for node in tet)) / 6
    if not interior or not isclose(volume, surface.signed_volume, rel_tol=1e-8):
        raise MeshError('The retained tetrahedra do not fill the recovered CAD volume.')
    return interior
