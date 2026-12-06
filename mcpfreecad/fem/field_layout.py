"""Packed auxiliary members for sparse, ragged and sampled FEM fields."""

from array import array
from math import isfinite, prod

from .quantities import ContractError

TYPES = {'u8': ('B',1), 'u64le': ('Q',8), 'f64le': ('d',8)}


def auxiliary_specs(field):
    """Return the exact declared auxiliary member names, types and lengths."""
    layout=field.get('layout',{})
    if not isinstance(layout,dict):
        raise ContractError('Field layout must be an object.')
    kind=layout.get('kind','dense')
    samples=prod(field['shape'][:-1])
    result={}
    if kind=='sparse':
        if set(layout)-{'kind','domain_count','validity'} or len(field['shape'])!=2:
            raise ContractError('Sparse fields require one stored entity axis.')
        count=layout.get('domain_count')
        if type(count) is not int or not samples<=count<=2**64-1:
            raise ContractError('Invalid sparse domain entity count.')
        if field['axes'][0]['kind']!='entity':
            raise ContractError('Sparse fields require an entity axis.')
        result['entity_ids']=('u64le',samples)
    elif kind=='ragged':
        if set(layout)-{'kind','track_count','track_ids','validity'} or len(field['shape'])!=2:
            raise ContractError('Ragged fields require one flattened sample axis.')
        count=layout.get('track_count')
        if type(count) is not int or not 1<=count<2**64-1:
            raise ContractError('Invalid ragged track count.')
        result['offsets']=('u64le',count+1)
        if type(layout.get('track_ids',False)) is not bool:
            raise ContractError('Track ID selection must be boolean.')
        if layout.get('track_ids'):
            result['track_ids']=('u64le',count)
    elif kind=='dense':
        if set(layout)-{'kind','validity'}:
            raise ContractError('Unknown dense field layout option.')
    else:
        raise ContractError('Unknown field layout kind.')
    if type(layout.get('validity',False)) is not bool:
        raise ContractError('Field validity selection must be boolean.')
    if layout.get('validity'):
        result['validity']=('u8',samples)
    for axis in field['axes']:
        if type(axis.get('packed_samples',False)) is not bool:
            raise ContractError('Packed axis selection must be boolean.')
        if axis.get('packed_samples'):
            if 'sample_values' in axis or 'unit' not in axis:
                raise ContractError('Packed axis samples require one explicit unit and no inline values.')
            result['axis:'+axis['id']]=('u64le' if axis['kind']=='mode' else 'f64le',axis['count'])
    return result


class AuxiliaryValidator:
    """Streaming structural checks, preserving state across bounded blocks."""

    def __init__(self,field,key):
        self.field,self.key=field,key
        self.dtype,self.count=auxiliary_specs(field)[key]
        self.previous=None
        self.seen=0
        self.axis=next((a for a in field['axes'] if key=='axis:'+a['id']),None)

    def consume(self,values):
        layout=self.field.get('layout',{})
        for value in values:
            if self.dtype=='f64le' and not isfinite(value):
                raise ContractError('Auxiliary coordinate contains a nonfinite value.')
            if self.key=='entity_ids':
                if value>=layout['domain_count'] or (self.previous is not None and value<=self.previous):
                    raise ContractError('Sparse entity IDs must be ordered, distinct and in range.')
            elif self.key=='offsets':
                if ((not self.seen and value!=0) or value>self.field['shape'][0]
                        or (self.previous is not None and value<self.previous)):
                    raise ContractError('Ragged offsets must start at zero and be nondecreasing.')
            elif self.key=='track_ids':
                if self.previous is not None and value<=self.previous:
                    raise ContractError('Track IDs must be ordered and distinct.')
            elif self.key=='validity':
                if value not in (0,1):
                    raise ContractError('Validity samples must be zero or one.')
            elif self.axis is not None:
                kind=self.axis['kind']
                # A ragged time coordinate can reset at each track. It is
                # explicitly sampled per record, not a common time grid.
                if kind in ('time','frequency','mode') and layout.get('kind')!='ragged':
                    if self.previous is not None and value<=self.previous:
                        raise ContractError('Packed independent axis coordinates must strictly increase.')
                if kind=='frequency' and value<0:
                    raise ContractError('Frequency samples must be nonnegative.')
            self.previous=value
            self.seen+=1

    def finish(self):
        if self.seen!=self.count:
            raise ContractError('Auxiliary member count differs from descriptor.')
        if self.key=='offsets' and self.previous!=self.field['shape'][0]:
            raise ContractError('Ragged offsets must end at the stored sample count.')


def validate_auxiliary(field,key,values):
    validator=AuxiliaryValidator(field,key)
    typecode,size=TYPES[validator.dtype]
    if (not isinstance(values,array) or values.typecode!=typecode
            or values.itemsize!=size or len(values)!=validator.count):
        raise ContractError('Auxiliary member has incorrect storage type or count.')
    validator.consume(values)
    validator.finish()
