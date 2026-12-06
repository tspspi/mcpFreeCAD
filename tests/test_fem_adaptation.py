from array import array

import pytest

from mcpfreecad.fem.adaptation import recovery_indicator, refinement_options, validate_adaptation
from mcpfreecad.fem.calculix import _integration_axis
from mcpfreecad.fem.quantities import ContractError
from test_fem_calculix import make_mesh


@pytest.mark.parametrize('order',[1,2])
def test_recovery_indicator_preserves_material_discontinuities(tmp_path,order):
    mesh=make_mesh(tmp_path/'mesh.zip',order,layered=True)
    axis=_integration_axis(mesh)
    count=mesh.manifest['elements']['count']
    field={'domain':{'sha256':mesh.sha256},'association':'integration_point','dtype':'f64le',
           'shape':[count,axis['count'],3],'axes':[{'kind':'entity'},axis]}
    values=array('d')
    for material,_,length in mesh.material_runs:
        for _ in range(length*axis['count']):
            values.extend([0,0,2. if material=='one' else 7.])
    indicator,errors=recovery_indicator(mesh,field,values)
    assert indicator<1e-12
    assert len(errors)==count
    values[2]=20.
    indicator,errors=recovery_indicator(mesh,field,values)
    assert indicator>0
    config=validate_adaptation({'field_id':'heat_flux','relative_tolerance':.1})
    refined,marking=refinement_options(mesh,{'size':2.,'layer_size':1.},errors,config)
    assert refined['layer_size']==.5
    assert marking['marked_regions']
    assert all(name in refined['local_sizes'] for name in marking['marked_regions'])
    with pytest.raises(ContractError):
        validate_adaptation({'field_id':'heat_flux','refinement_factor':1.})
