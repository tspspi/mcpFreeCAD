"""Packed result artifacts with standalone, bounded readers."""

from array import array
from dataclasses import asdict
from hashlib import file_digest, sha256
import json
from math import isfinite
from pathlib import Path
from sys import byteorder
from tempfile import NamedTemporaryFile
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

from .contracts import (RESULT_SCHEMA, digest, field_byte_length, identifier,
                        object_record, quantity_reference, record_list)
from .quantities import ContractError, Quantity, Unit, standard_registry
from .field_layout import TYPES as AUX_TYPES, auxiliary_specs, validate_auxiliary, AuxiliaryValidator


_MAX_MANIFEST = 1024 * 1024
_MAX_MEMBERS = 4096
_DEFAULT_BUDGET = 64 * 1024 * 1024
_TYPES = {'f32le': 'f', 'f64le': 'd', 'c64le': 'f', 'c128le': 'd'}
_SIZES = {'f': 4, 'd': 8}


def _definitions(fields, registry):
    units = {}
    quantities = {}
    for field in fields:
        quantity = quantity_reference(field, registry)
        quantities[quantity.identifier, quantity.revision] = asdict(quantity)
        for symbol in (quantity.unit, field['unit'], *(axis['unit'] for axis in field['axes'] if 'unit' in axis)):
            units[symbol] = asdict(registry.unit(symbol))
    return {'units': list(units.values()), 'quantities': list(quantities.values())}


def result_registry(manifest):
    registry = standard_registry()
    definitions = object_record(manifest.get('definitions'), 'Result definitions')
    for record in record_list(definitions.get('units'), 'Unit definitions'):
        unit = Unit(**{**record, 'dimension': tuple(record['dimension'])})
        existing = registry.units.get(unit.symbol)
        if existing is None:
            registry.register_unit(unit)
        elif existing != unit:
            raise ContractError(f'Conflicting definition of unit {unit.symbol!r}.')
    for record in record_list(definitions.get('quantities'), 'Quantity definitions'):
        quantity = Quantity(**{**record, 'dimension': tuple(record['dimension']),
                               'components': tuple(record['components'])})
        key = quantity.identifier, quantity.revision
        existing = registry.quantities.get(key)
        if existing is None:
            registry.register_quantity(quantity)
        elif existing != quantity:
            raise ContractError(f'Conflicting definition of quantity {key!r}.')
    return registry


def _validate_manifest(manifest, registry):
    object_record(manifest, 'Result')
    if manifest.get('schema') != RESULT_SCHEMA:
        raise ContractError('Unsupported result schema.')
    identifier(manifest.get('id'), 'Result ID')
    digest(manifest.get('analysis_sha256'), 'Analysis identity')
    backend = object_record(manifest.get('backend'), 'Result backend')
    for key in ('id', 'version', 'adapter_revision'):
        identifier(backend.get(key), f'Backend {key}')
    if manifest.get('status') not in ('completed', 'failed', 'cancelled', 'unconverged'):
        raise ContractError('Unknown result status.')
    fields = record_list(manifest.get('fields'), 'Result fields')
    seen = set()
    for field in fields:
        length = field_byte_length(field, registry)
        if field['id'] in seen:
            raise ContractError('Duplicate result field ID.')
        seen.add(field['id'])
        yield field, length


def _budget(value):
    if type(value) is not int or value <= 0:
        raise ContractError('Result byte budget must be a positive integer.')


def _field_bytes(values, field, length):
    typecode = _TYPES[field['dtype']]
    if (not isinstance(values, array) or values.typecode != typecode
            or values.itemsize != _SIZES[typecode] or len(values) * values.itemsize != length):
        raise ContractError(f'Field {field["id"]!r} has incorrect storage type or size.')
    if not all(map(isfinite, values)):
        raise ContractError(f'Field {field["id"]!r} contains nonfinite values.')
    if byteorder != 'little':
        values = values[:]
        values.byteswap()
    return memoryview(values).cast('B')


def _member(name):
    info = ZipInfo(name)
    info.compress_type = ZIP_DEFLATED
    return info


def write_result(path, manifest, values, registry, *, max_bytes=_DEFAULT_BUDGET, auxiliary=None):
    """Write a result atomically, with a digest for every packed member."""
    _budget(max_bytes)
    descriptors = list(_validate_manifest(manifest, registry))
    auxiliary = {} if auxiliary is None else auxiliary
    if not isinstance(auxiliary,dict) or set(auxiliary)-set(values):
        raise ContractError('Auxiliary data references an unknown field.')
    total_aux = 0
    member_count = 1+len(descriptors)
    for field, _ in descriptors:
        specs = auxiliary_specs(field)
        supplied = auxiliary.get(field['id'],{})
        if not isinstance(supplied,dict) or set(supplied)!=set(specs):
            raise ContractError('Auxiliary data differs from the declared field layout.')
        member_count += len(specs)
        for key,(dtype,count) in specs.items():
            total_aux += AUX_TYPES[dtype][1]*count
            validate_auxiliary(field,key,supplied[key])
    if member_count > _MAX_MEMBERS or set(values) != {field['id'] for field, _ in descriptors}:
        raise ContractError('Result values do not match the declared fields.')
    if sum(length for _, length in descriptors)+total_aux > max_bytes:
        raise ContractError('Result exceeds its decoded data budget.')
    path = Path(path)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix='.result-', delete=False) as stream:
            temporary = Path(stream.name)
        fields = []
        with ZipFile(temporary, 'w', compression=ZIP_DEFLATED) as archive:
            for index, (field, length) in enumerate(descriptors):
                name = f'fields/{index}.{field["dtype"]}'
                with _field_bytes(values[field['id']], field, length) as data:
                    content_hash = sha256(data).hexdigest()
                    with archive.open(_member(name), 'w') as destination:
                        for offset in range(0, length, 65536):
                            destination.write(data[offset:offset + 65536])
                record={**field, 'file':name, 'sha256':content_hash}
                members={}
                for number,(key,(dtype,count)) in enumerate(auxiliary_specs(field).items()):
                    values_aux=auxiliary[field['id']][key]
                    if byteorder!='little':
                        values_aux=values_aux[:]
                        values_aux.byteswap()
                    aux_name=f'aux/{index}/{number}.{dtype}'
                    with memoryview(values_aux).cast('B') as data:
                        aux_hash=sha256(data).hexdigest()
                        with archive.open(_member(aux_name),'w') as destination:
                            for offset in range(0,len(data),65536):
                                destination.write(data[offset:offset+65536])
                    members[key]={'dtype':dtype,'count':count,'file':aux_name,'sha256':aux_hash}
                if members:
                    record['auxiliary']=members
                else:
                    record.pop('auxiliary',None)
                fields.append(record)
            header = {**manifest, 'fields': fields, 'definitions': _definitions(fields, registry)}
            content = json.dumps(header, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
            if len(content) > _MAX_MANIFEST or sum(length for _, length in descriptors) + total_aux + len(content) > max_bytes:
                raise ContractError('Result manifest or decoded data exceeds its budget.')
            archive.writestr(_member('manifest.json'), content)
        with temporary.open('rb') as stream:
            result_hash = file_digest(stream, 'sha256').hexdigest()
        temporary.replace(path)
        return result_hash
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _read_header(archive, max_bytes):
    entries = archive.infolist()
    inventory = {entry.filename: entry for entry in entries}
    if (not 1 <= len(entries) <= _MAX_MEMBERS or len(inventory) != len(entries)
            or any(entry.is_dir() for entry in entries)
            or sum(entry.file_size for entry in entries) > max_bytes):
        raise ContractError('Result archive exceeds its decoded data budget or has invalid members.')
    header = inventory.get('manifest.json')
    if header is None or not 1 <= header.file_size <= _MAX_MANIFEST:
        raise ContractError('Missing or oversized result manifest.')
    manifest = object_record(json.loads(archive.read(header)), 'Result')
    registry = result_registry(manifest)
    descriptors = {}
    used = {'manifest.json'}
    for field, length in _validate_manifest(manifest, registry):
        name = field.get('file')
        digest(field.get('sha256'), 'Field digest')
        if (not isinstance(name, str) or name in used or name not in inventory
                or inventory[name].file_size != length):
            raise ContractError('Invalid field member or decoded byte length.')
        used.add(name)
        specs=auxiliary_specs(field)
        members=field.get('auxiliary',{})
        if not isinstance(members,dict) or set(members)!=set(specs):
            raise ContractError('Auxiliary member inventory differs from field layout.')
        for key,(dtype,count) in specs.items():
            member=object_record(members[key],'Auxiliary descriptor')
            name=member.get('file')
            digest(member.get('sha256'),'Auxiliary digest')
            if (member.get('dtype')!=dtype or type(member.get('count')) is not int or member.get('count')!=count or not isinstance(name,str)
                    or name in used or name not in inventory or inventory[name].file_size!=count*AUX_TYPES[dtype][1]):
                raise ContractError('Invalid auxiliary member or decoded byte length.')
            used.add(name)
        descriptors[field['id']] = (field, length)
    if used != inventory.keys():
        raise ContractError('Result contains undeclared members.')
    return manifest, descriptors


def _read_field(archive, field, length):
    typecode = _TYPES[field['dtype']]
    values = array(typecode, [0])
    if values.itemsize != _SIZES[typecode]:
        raise ContractError('Platform does not support the declared packed field type.')
    values *= length // values.itemsize
    with archive.open(field['file']) as source, memoryview(values).cast('B') as data:
        offset = 0
        while offset < length:
            count = source.readinto(data[offset:offset + 65536])
            if not count:
                raise ContractError('Field decoded length does not match its descriptor.')
            offset += count
        if source.read(1) or sha256(data).hexdigest() != field['sha256']:
            raise ContractError('Field decoded length or digest does not match its descriptor.')
    if byteorder != 'little':
        values.byteswap()
    if not all(map(isfinite, values)):
        raise ContractError('Field contains nonfinite values.')
    return values


def _read_field_window(archive, field, length, first, count):
    typecode = _TYPES[field['dtype']]
    width = len(field['components']) * (2 if field['dtype'].startswith('c') else 1)
    stride = width * _SIZES[typecode]
    if (type(first) is not int or type(count) is not int or first < 0 or count <= 0
            or (first+count)*stride > length or count*width > 16384):
        raise ContractError('Field sample window is outside its range or response budget.')
    begin, end = first*stride, (first+count)*stride
    values = array(typecode, [0])
    if values.itemsize != _SIZES[typecode]:
        raise ContractError('Platform does not support the declared packed field type.')
    values *= count*width
    checksum = sha256()
    with archive.open(field['file']) as source, memoryview(values).cast('B') as data:
        offset = 0
        while offset < length:
            requested = min(65536, length-offset)
            block = source.read(requested)
            if len(block) != requested:
                raise ContractError('Field decoded length does not match its descriptor.')
            checksum.update(block)
            samples = array(typecode)
            samples.frombytes(block)
            if byteorder != 'little':
                samples.byteswap()
            if not all(map(isfinite, samples)):
                raise ContractError('Field contains nonfinite values.')
            low, high = max(begin, offset), min(end, offset+len(block))
            if low < high:
                data[low-begin:high-begin] = block[low-offset:high-offset]
            offset += len(block)
        if source.read(1) or checksum.hexdigest() != field['sha256']:
            raise ContractError('Field decoded length or digest does not match its descriptor.')
    if byteorder != 'little':
        values.byteswap()
    return values


def read_result(path, *, field_ids=(), field_windows=None, expected_sha256=None, max_bytes=_DEFAULT_BUDGET):
    """Read metadata and explicitly selected fields from a result artifact.

    Complex arrays contain interleaved real/imaginary components. An empty
    field selection loads metadata only; selected members are digest checked.
    A field_windows entry supplies (first sample, sample count) for a bounded
    window of a selected field. The complete member is streamed and verified.
    """
    _budget(max_bytes)
    try:
        path = Path(path)
        if not 0 < path.stat().st_size <= max_bytes + 2 * _MAX_MANIFEST:
            raise ContractError('Result archive exceeds its encoded file budget.')
        with path.open('rb') as stream:
            result_hash = file_digest(stream, 'sha256').hexdigest()
            if expected_sha256 is not None and result_hash != expected_sha256:
                raise ContractError('Result artifact SHA-256 does not match.')
            stream.seek(0)
            with ZipFile(stream) as archive:
                manifest, descriptors = _read_header(archive, max_bytes)
                values = {}
                for name in field_ids:
                    if name not in descriptors:
                        raise ContractError(f'Unknown result field {name!r}.')
                    if name not in values:
                        if field_windows is not None and name in field_windows:
                            values[name] = _read_field_window(archive, *descriptors[name], *field_windows[name])
                        else:
                            values[name] = _read_field(archive, *descriptors[name])
                return result_hash, manifest, values
    except ContractError:
        raise
    except (OSError, BadZipFile, RuntimeError, KeyError, TypeError, ValueError) as error:
        raise ContractError(f'Invalid result artifact: {error}') from error


def read_result_auxiliary(path, field_id, key, *, first=0, count=None,
                          expected_sha256=None, max_bytes=_DEFAULT_BUDGET):
    """Read one packed auxiliary member or bounded window, validating the entire stream."""
    _budget(max_bytes)
    try:
        path=Path(path)
        if not 0<path.stat().st_size<=max_bytes+2*_MAX_MANIFEST:
            raise ContractError('Result archive exceeds its encoded file budget.')
        with path.open('rb') as stream:
            identity=file_digest(stream,'sha256').hexdigest()
            if expected_sha256 is not None and identity!=expected_sha256:
                raise ContractError('Result artifact SHA-256 does not match.')
            stream.seek(0)
            with ZipFile(stream) as archive:
                _,descriptors=_read_header(archive,max_bytes)
                if field_id not in descriptors:
                    raise ContractError('Unknown result field.')
                field=descriptors[field_id][0]
                if key not in field.get('auxiliary',{}):
                    raise ContractError('Unknown auxiliary field member.')
                member=field['auxiliary'][key]
                validator=AuxiliaryValidator(field,key)
                typecode,size=AUX_TYPES[validator.dtype]
                count=validator.count-first if count is None else count
                if (type(first) is not int or type(count) is not int or first<0 or count<0
                        or first+count>validator.count):
                    raise ContractError('Auxiliary sample window is outside its range.')
                result=array(typecode)
                if result.itemsize!=size:
                    raise ContractError('Platform does not support the declared auxiliary packed type.')
                checksum=sha256()
                offset=0
                with archive.open(member['file']) as source:
                    while offset<validator.count:
                        length=min(65536//size,validator.count-offset)*size
                        block=source.read(length)
                        if len(block)!=length:
                            raise ContractError('Auxiliary decoded length differs.')
                        checksum.update(block)
                        values=array(typecode)
                        values.frombytes(block)
                        if byteorder!='little':
                            values.byteswap()
                        validator.consume(values)
                        low=max(first,offset)
                        high=min(first+count,offset+len(values))
                        if low<high:
                            result.extend(values[low-offset:high-offset])
                        offset+=len(values)
                    if source.read(1) or checksum.hexdigest()!=member['sha256']:
                        raise ContractError('Auxiliary member digest differs.')
                validator.finish()
                return result
    except ContractError:
        raise
    except (OSError,BadZipFile,RuntimeError,KeyError,TypeError,ValueError) as error:
        raise ContractError(f'Invalid result auxiliary artifact: {error}') from error
