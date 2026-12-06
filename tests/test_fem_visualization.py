from array import array
from types import SimpleNamespace

import pytest

from mcpfreecad.fem.quantities import ContractError, standard_registry
from mcpfreecad.fem.visualization import color_at, prepare_overlay
from mcpfreecad.fem.results import write_result, read_result
from mcpfreecad.fem.contracts import RESULT_SCHEMA


def test_deformation_and_fixed_range_preserve_field_identity(tmp_path):
    mesh = SimpleNamespace(sha256='a'*64, node_count=4, points=array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1]),
                           manifest={'elements': {'count': 1}})
    domain = {'kind': 'mesh', 'id': 'body', 'sha256': mesh.sha256}
    displacement = {'id': 'displacement', 'quantity': 'mechanics.displacement', 'unit': 'm',
                    'frame': 'document_world', 'association': 'node', 'domain': domain,
                    'components': ['x','y','z'], 'dtype': 'f64le', 'shape': [4,3],
                    'axes': [{'id': 'node', 'kind': 'entity', 'count': 4}]}
    stress = {**displacement, 'id': 'von_mises', 'quantity': 'mechanics.von_mises_stress', 'unit': 'Pa',
              'association': 'integration_point', 'components': ['value'], 'shape': [1,4,1],
              'axes': [{'id':'element','kind':'entity','count':1},
                       {'id':'point','kind':'quadrature','count':4,'weights':[1,1,1,1]}]}
    manifest = {'schema': RESULT_SCHEMA, 'id': 'test', 'analysis_sha256': 'b'*64,
                'backend': {'id':'test','version':'1','adapter_revision':'1'}, 'status':'completed',
                'fields':[displacement,stress]}
    data = {'displacement': array('d',[0,0,0, 0,0,0, 0,0,0, 0,0,-.0001]),
            'von_mises': array('d',[1e6,2e6,3e6,4e6])}
    path=tmp_path/'result.zip'
    write_result(path,manifest,data,standard_registry())
    _,manifest,data=read_result(path,field_ids=list(data))
    fields={field['id']:field for field in manifest['fields']}
    points,scalars,metadata=prepare_overlay(mesh,manifest,fields,data,'von_mises',
        value_range=[0,5],deformation_scale=1)
    assert points[-1] == pytest.approx(.9)
    assert mesh.points[-1] == 1
    assert scalars.tolist() == [2.5]
    assert metadata['display_method']=='quadrature_weighted_element_mean'
    assert metadata['display_unit']=='MPa' and metadata['value_range']==[0,5]
    assert color_at(-1,0,5)==color_at(0,0,5)
    assert color_at(6,0,5)==color_at(5,0,5)
    with pytest.raises(ContractError, match='finite'):
        prepare_overlay(mesh,manifest,fields,data,'von_mises',deformation_scale=float('nan'))


def test_camera_description_accepts_only_numeric_camera_fields():
    from mcpfreecad.fem.visualization import _camera_description, camera_state

    pose = {'type': 'Orthographic', 'position': [1., 2., 3.],
            'orientation': [0., 0., 1., .5], 'height': 2., 'focalDistance': 4.}
    description = _camera_description(pose)
    view = SimpleNamespace(getCameraType=lambda: 'Orthographic', getCamera=lambda: description)
    assert camera_state(view) == pose
    with pytest.raises(ContractError):
        _camera_description({**pose, 'position': [1., 2., 'extra scene text']})
    with pytest.raises(ContractError):
        _camera_description({**pose, 'height': -1.})
    with pytest.raises(ContractError):
        _camera_description({**pose, 'extra': 'value'})


def test_vector_glyphs_preserve_direction_and_fixed_scale():
    from mcpfreecad.fem.visualization import prepare_vectors

    points = array('d', [0,0,0, 1,0,0, 0,1,0, 0,0,1])
    mesh = SimpleNamespace(sha256='a'*64, node_count=4, points=points,
                           elements=array('I', [0,1,2,3]), element_width=4,
                           manifest={'elements': {'count': 1}})
    field = {'domain': {'kind': 'mesh', 'sha256': mesh.sha256}, 'frame': 'document_world',
             'association': 'node', 'shape': [4,3], 'components': ['x','y','z'],
             'dtype': 'f64le', 'unit': 'm'}
    values = array('d', [0,0,0, 0,0,-.001, .002,0,0, 0,.004,0])
    glyphs, metadata = prepare_vectors(mesh, field, values, points, max_vectors=2,
                                       arrow_length_mm=2, vector_reference=.004)
    assert len(glyphs) == 2
    assert glyphs[0] == ((1,0,0), (0,0,-.5))
    assert glyphs[1] == ((0,1,0), (1,0,0))
    assert metadata['maximum_magnitude'] == .004
    assert prepare_vectors(mesh, field, array('d',[0]*12), points)[0] == []
    with pytest.raises(ContractError):
        prepare_vectors(mesh, {**field, 'frame': 'local'}, values, points)
    with pytest.raises(ContractError):
        prepare_vectors(mesh, field, values, points, vector_reference=0)

    quadrature = {**field, 'association': 'integration_point', 'shape': [1,2,3],
                  'axes': [{'kind':'entity'}, {'weights':[1.,3.]}]}
    glyphs, metadata = prepare_vectors(mesh, quadrature, array('d',[1,0,0, -1,0,0]), points)
    assert glyphs == [((.25,.25,.25), (-1.,0.,0.))]
    assert metadata['reference_magnitude'] == .5


def test_modal_display_is_illustrative_and_preserves_native_geometry(tmp_path):
    mesh=SimpleNamespace(sha256='a'*64,node_count=4,points=array('d',[0,0,0,1,0,0,0,1,0,0,0,1]),
                         manifest={'elements':{'count':1}})
    mode={'id':'mode_shape','quantity':'mechanics.mode_shape','unit':'1','frame':'document_world',
          'association':'node','domain':{'kind':'mesh','id':'body','sha256':mesh.sha256},
          'components':['x','y','z'],'dtype':'f64le','shape':[4,3],
          'axes':[{'id':'node','kind':'entity','count':4}]}
    fields={'mode_shape':mode}
    values={'mode_shape':array('d',[0,0,0,0,0,0,0,0,0,0,0,1])}
    manifest={'schema':RESULT_SCHEMA,'id':'mode','analysis_sha256':'b'*64,
              'backend':{'id':'test','version':'1','adapter_revision':'1'},'status':'completed','fields':[mode]}
    path=tmp_path/'mode.zip'
    write_result(path,manifest,values,standard_registry())
    _,manifest,values=read_result(path,field_ids=['mode_shape'])
    fields={f['id']:f for f in manifest['fields']}
    points,scalars,metadata=prepare_overlay(mesh,manifest,fields,values,'mode_shape',mode_amplitude_mm=2)
    assert points[-1]==3 and mesh.points[-1]==1
    assert scalars[-1]==1 and metadata['display_unit']=='1'
    assert metadata['modal_deformation']=='illustrative_not_physical'
    with pytest.raises(ContractError,match='either'):
        prepare_overlay(mesh,manifest,fields,values,'mode_shape',mode_amplitude_mm=2,deformation_scale=1)
