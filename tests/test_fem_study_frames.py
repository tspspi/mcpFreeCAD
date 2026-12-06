from array import array

import pytest

from mcpfreecad.fem.quantities import ContractError
from mcpfreecad.fem.study_frames import validate_visualization, _point_bounds, _union_bounds


def test_sequence_configuration_and_union_bounds():
    config=validate_visualization({'kind':'fem','field_id':'displacement','deformation_scale':100,
                                  'candidate_indices':[2,0,2]})
    assert config['orientation']=='isometric'
    assert config['deformation_scale']==100
    assert config['candidate_indices']==[2,0,2]
    assert _union_bounds(_point_bounds(array('d',[1,2,3,2,3,4])),
                         _point_bounds(array('d',[-1,3,2,5,5,5])))==[-1,2,2,5,5,5]
    with pytest.raises(ContractError,match='range'):
        validate_visualization({'kind':'fem','field_id':'displacement','value_range':[3,1]})
    with pytest.raises(ContractError,match='CAD-only'):
        validate_visualization({'kind':'cad','field_id':'stress'})
    with pytest.raises(ContractError,match='dimensions'):
        validate_visualization({'kind':'cad','width':10000})


def test_retain_exact_geometry_budget_and_identity(tmp_path):
    from hashlib import sha256
    from mcpfreecad.volume_mesh.runtime import retain_geometry
    from mcpfreecad.volume_mesh.sweep import MeshError
    data=b'illustrative BREP bytes'
    source=tmp_path/'source.brep'
    source.write_bytes(data)
    digest=sha256(data).hexdigest()
    directory=tmp_path/'geometry'
    with pytest.raises(MeshError,match='budget'):
        retain_geometry(source,directory,digest,len(data)-1)
    assert retain_geometry(source,directory,digest,len(data))['reused'] is False
    assert retain_geometry(source,directory,digest,0)['reused'] is True
    assert (directory/(digest+'.brep')).read_bytes()==data
    with pytest.raises(MeshError,match='identity'):
        retain_geometry(source,directory,'0'*64,len(data))


def test_slice_and_sampled_study_frame_options():
    from mcpfreecad.fem.study_frames import validate_visualization
    from mcpfreecad.fem.quantities import ContractError
    import pytest
    config={'kind':'fem','field_id':'electric_field','component':'magnitude',
            'plane':{'origin_mm':[0,0,0],'normal':[0,1,0]},
            'axis_selection':{'time':1},'max_triangles':1000}
    assert validate_visualization(config)['plane']==config['plane']
    with pytest.raises(ContractError): validate_visualization({**config,'axis_selection':{'time':-1}})
    with pytest.raises(ContractError): validate_visualization({**config,'plane':{'origin_mm':[0,0,0],'normal':[0,0,0]}})
