"""Numerical field inspection using the original solver sample associations."""

from array import array
from math import hypot, prod, sqrt
from itertools import product

from .quantities import ContractError
from ..volume_mesh.sweep import TET_EDGES, TET_FACES


def field_descriptor(manifest, field_id):
    field = next((record for record in manifest['fields'] if record['id'] == field_id), None)
    if field is None:
        raise ContractError(f'Unknown result field {field_id!r}.')
    return field


def select_axis_samples(field,values,selection=None):
    """Select explicit independent-axis indices without changing entity order."""
    if selection is None or selection=={}:
        return field,values,{}
    if not isinstance(selection,dict) or not selection:
        raise ContractError('Axis selection must be a mapping of axis IDs to indices.')
    layout=field.get('layout',{})
    if layout.get('kind','dense')!='dense' or layout.get('validity'):
        raise ContractError('Axis selection requires dense unmasked data.')
    axes=field['axes']
    names={axis['id'] for axis in axes}
    if set(selection)-names:
        raise ContractError('Axis selection refers to an unknown field axis.')
    receipt={}
    ranges=[]
    kept=[]
    for axis in axes:
        if axis['id'] not in selection:
            ranges.append(range(axis['count'])); kept.append(axis)
            continue
        index=selection[axis['id']]
        if axis['kind'] in ('entity','quadrature') or type(index) is not int or not 0<=index<axis['count']:
            raise ContractError('Select only valid independent-axis sample indices.')
        ranges.append((index,))
        receipt[axis['id']]={'index':index,'kind':axis['kind']}
        if 'sample_values' in axis: receipt[axis['id']]['value']=axis['sample_values'][index]
        if 'unit' in axis: receipt[axis['id']]['unit']=axis['unit']
    width=len(field['components'])*(2 if field['dtype'].startswith('c') else 1)
    strides=[prod(a['count'] for a in axes[i+1:])*width for i in range(len(axes))]
    selected=array(values.typecode)
    for offsets in product(*ranges):
        first=sum(i*stride for i,stride in zip(offsets,strides))
        selected.extend(values[first:first+width])
    descriptor={**field,'axes':kept,'shape':[a['count'] for a in kept]+[len(field['components'])]}
    return descriptor,selected,receipt


def select_display_axes(fields,values,selected,selection):
    """Use the same explicit sampled coordinates for display and deformation."""
    if not selection: return fields,values,{}
    fields=dict(fields); values=dict(values); receipt=None
    for name in selected:
        fields[name],values[name],current=select_axis_samples(fields[name],values[name],selection)
        if receipt is not None and current!=receipt:
            raise ContractError('Visualization and deformation selected different physical coordinates.')
        receipt=current
    return fields,values,receipt or {}


def scalar_values(field, values, component=None, complex_projection=None):
    """Return scalar samples in the declared field unit and sample order."""
    layout=field.get('layout',{})
    if layout.get('kind','dense')!='dense' or layout.get('validity'):
        raise ContractError('Scalar inspection requires dense unmasked samples; retrieve the explicit layout and validity members.')
    components = field['components']
    width = len(components)
    complex_data = field['dtype'].startswith('c')
    if complex_data:
        if complex_projection not in ('real', 'imaginary', 'magnitude'):
            raise ContractError('Complex field inspection requires an explicit projection.')
    elif complex_projection is not None:
        raise ContractError('Complex projection requires complex-valued data.')
    if component is None:
        if width == 1:
            component = components[0]
        elif width == 3 and components == ['x', 'y', 'z']:
            component = 'magnitude'
        else:
            raise ContractError('Select a component of this multicomponent field.')
    if component == 'magnitude' and width > 1 and components != ['x', 'y', 'z']:
        raise ContractError('Magnitude reduction requires a Cartesian vector field.')
    if component != 'magnitude' and component not in components:
        raise ContractError(f'Unknown field component {component!r}.')
    if (not complex_data and width == 1 and component != 'magnitude'
            and isinstance(values, array) and values.typecode == 'd'):
        return values, component
    indices = range(width) if component == 'magnitude' else (components.index(component),)
    stride = width * (2 if complex_data else 1)
    scalars = array('d')
    for offset in range(0, len(values), stride):
        if complex_data:
            selected = []
            for index in indices:
                real, imaginary = values[offset+2*index:offset+2*index+2]
                if complex_projection == 'real':
                    selected.append(real)
                elif complex_projection == 'imaginary':
                    selected.append(imaginary)
                else:
                    selected.append(hypot(real, imaginary))
        else:
            selected = [values[offset+index] for index in indices]
        scalars.append(hypot(*selected) if component == 'magnitude' else selected[0])
    return scalars, component


def _region_entities(mesh, region, association):
    if not isinstance(region, dict):
        raise ContractError('A region selection must be an object.')
    kind, name = region.get('kind'), region.get('name')
    if kind == 'material_region':
        elements = {index for material, first, count in mesh.material_runs if material == name
                    for index in range(first, first+count)}
        if not elements:
            raise ContractError(f'Unknown material region {name!r}.')
        if association == 'node':
            return {node for element in elements
                    for node in mesh.elements[element*mesh.element_width:(element+1)*mesh.element_width]}
        return elements
    if kind != 'boundary_region':
        raise ContractError('Region kind must be material_region or boundary_region.')
    if name in mesh.manifest.get('analysis_regions', {}):
        sides = mesh.region_sides(name)
    elif name in mesh.boundary:
        packed = mesh.boundary[name]
        sides = zip(packed[::2], packed[1::2])
    else:
        raise ContractError(f'Unknown boundary region {name!r}.')
    if association != 'node':
        # Integration-point fields have volume samples. Select the cells
        # incident to the requested sides, preserving their original samples.
        return {element for element, _ in sides}
    nodes = set()
    for element, side in sides:
        width = mesh.element_width
        cell = mesh.elements[element*width:(element+1)*width]
        face = TET_FACES[side]
        nodes.update(cell[index] for index in face)
        if width == 10:
            nodes.update(cell[4+i] for i, (a, b) in enumerate(TET_EDGES) if a in face and b in face)
    return nodes


def sample_indices(field, mesh=None, region=None):
    count = prod(field['shape'][:-1])
    if region is None:
        return range(count)
    if (mesh is None or field['domain'].get('kind') != 'mesh'
            or field['domain'].get('sha256') != mesh.sha256):
        raise ContractError('Region selection requires the exact field mesh.')
    association = field['association']
    if association not in ('node', 'element', 'integration_point'):
        raise ContractError('Region selection is unavailable for this association.')
    expected = mesh.node_count if association == 'node' else mesh.manifest['elements']['count']
    if field['shape'][0] != expected or field['axes'][0]['kind'] != 'entity':
        raise ContractError('Region selection requires the leading mesh entity axis.')
    stride = prod(field['shape'][1:-1])
    entities = _region_entities(mesh, region, association)
    return (entity*stride+offset for entity in sorted(entities) for offset in range(stride))


def _coordinates(field, sample):
    indices = []
    for axis, length in reversed(list(zip(field['axes'], field['shape'][:-1]))):
        sample, index = divmod(sample, length)
        indices.append((axis['id'], index))
    return dict(reversed(indices))


def summarize(field, values, *, component=None, complex_projection=None, mesh=None, region=None, axis_selection=None):
    field,values,selected_axes=select_axis_samples(field,values,axis_selection)
    scalars, selected = scalar_values(field, values, component, complex_projection)
    indices = sample_indices(field, mesh, region)
    count = 0
    minimum, maximum = float('inf'), -float('inf')
    minimum_at = maximum_at = 0
    mean = rms = 0.
    for sample in indices:
        value = scalars[sample]
        count += 1
        if value < minimum:
            minimum, minimum_at = value, sample
        if value > maximum:
            maximum, maximum_at = value, sample
        fraction = (count-1)/count
        mean = mean*fraction + value/count
        # Keep the RMS bounded without squaring the largest values directly.
        rms = hypot(rms*sqrt(fraction), value/sqrt(count))
    if not count:
        raise ContractError('Field selection contains no samples.')
    return {'field': field['id'], 'quantity': field['quantity'], 'unit': field['unit'],
            'association': field['association'], 'component': selected,
            'complex_projection': complex_projection, 'region': region,
            'sample_count': count, 'minimum': minimum, 'maximum': maximum,
            'mean': mean, 'rms': rms,
            'minimum_at': {**_coordinates(field, minimum_at), **{key:v['index'] for key,v in selected_axes.items()}},
            'maximum_at': {**_coordinates(field, maximum_at), **{key:v['index'] for key,v in selected_axes.items()}},
            **({'axis_selection':selected_axes} if selected_axes else {}),
            **({'region_semantics': 'volume_samples_of_incident_cells'}
               if region and region['kind'] == 'boundary_region' and field['association'] != 'node' else {})}
