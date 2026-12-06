"""Explicit exterior triangles for reliable element-associated FEM coloring."""

from array import array

from .quantities import ContractError
from ..volume_mesh.sweep import TET_EDGES, TET_FACES


def exterior_triangles(mesh):
    """Yield (volume element, oriented exterior triangle) in boundary order.

    Quadratic faces use four linear display triangles through all six
    boundary nodes. The underlying volume mesh remains unchanged.
    """
    width=mesh.element_width
    if width not in (4,10):
        raise ContractError('Exterior display requires tetrahedral cells.')
    edges={frozenset(pair):4+i for i,pair in enumerate(TET_EDGES)}
    for group in mesh.manifest['boundary_groups']:
        if group.get('location')!='exterior':
            continue
        sides=mesh.boundary[group['name']]
        for offset in range(0,len(sides),2):
            element,side=sides[offset:offset+2]
            cell=mesh.elements[element*width:(element+1)*width]
            a,b,c=TET_FACES[side]
            if width==4:
                yield element,(cell[a],cell[b],cell[c])
            else:
                ab=cell[edges[frozenset((a,b))]]
                bc=cell[edges[frozenset((b,c))]]
                ca=cell[edges[frozenset((c,a))]]
                for triangle in ((cell[a],ab,ca),(ab,cell[b],bc),(ca,bc,cell[c]),(ab,bc,ca)):
                    yield element,triangle


def create_element_surface(document,mesh,points,parent,colors,wireframe):
    """Create a separately colored exterior mesh, linked to the volume overlay."""
    import Fem

    native=Fem.FemMesh()
    mapping=array('I',[0])*mesh.node_count
    face_colors={}
    node_count=0
    for element,triangle in exterior_triangles(mesh):
        local=[]
        for node in triangle:
            identifier=mapping[node]
            if not identifier:
                node_count+=1
                identifier=node_count
                mapping[node]=identifier
                native.addNode(*points[3*node:3*node+3],identifier)
            local.append(identifier)
        face=len(face_colors)+1
        native.addFace(local,face)
        face_colors[face]=colors[element+1]
    if not face_colors or native.FaceCount!=len(face_colors) or native.NodeCount!=node_count:
        raise ContractError('FreeCAD did not reproduce the exterior display mesh.')
    obj=document.addObject('Fem::FemMeshObject','FEMExterior')
    try:
        obj.FemMesh=native
        obj.Label='FEM exterior element contours'
        obj.addProperty('App::PropertyLink','FEMSurfaceParent','FEM')
        obj.FEMSurfaceParent=parent
        obj.setEditorMode('FEMSurfaceParent',1)
        document.recompute()
        view=obj.ViewObject
        view.DisplayMode='Faces & Wireframe' if wireframe else 'Faces'
        view.ColorMode='ByElement'
        view.ElementColor=face_colors
        return obj
    except Exception:
        document.removeObject(obj.Name)
        raise
