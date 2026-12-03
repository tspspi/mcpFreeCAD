"""Bounded OCCT BRep identity excluding transient topology lifecycle flags.

The geometry, topology, tolerances, orientations and nontransient flags remain
in the identity. Unknown serialization formats are explicitly unsupported.
"""
import re

MAX_BREP = 4*1024*1024
POLICY = 'occt-brep-without-transient-flags-v2'


def canonical_brep(text, normalize_signed_zero=True):
    """Remove OCCT lifecycle/check-cache bits from validated topology records.

    ShapeSet writes seven flags per TShape. Free, Modified and Checked can
    change without a geometric edit; Orientable, Closed, Infinite and Convex
    remain part of the fingerprint. Geometry and child-reference text is kept.
    Exact signed zero is normalized without rounding nonzero coordinates.
    Unknown formats fail closed instead of guessing at numeric geometry data.
    """
    if type(text) is not str or len(text)>MAX_BREP:
        raise ValueError('Selected solid exceeds the material fingerprint budget')
    if re.search(r'\bCASCADE Topology V[123]\b',text) is None:
        raise ValueError('Unsupported solid fingerprint serialization')
    prefix,marker,table=text.partition('\nTShapes ')
    if not marker:raise ValueError('Solid fingerprint has no topology table')
    lines=table.splitlines(keepends=True)
    try:count=int(lines[0].strip())
    except (ValueError,IndexError) as exc:raise ValueError('Invalid solid topology count') from exc
    if not 1<=count<=100000:raise ValueError('Solid topology count exceeds its bound')
    changed=0
    for index,line in enumerate(lines[:-1]):
        value=line.rstrip('\r\n')
        if re.fullmatch(r'[01]{7}',value) is None:continue
        following=lines[index+1].strip()
        if (following!='*' and re.fullmatch(r'(?:[+-]\d+\s+\d+\s*){1,10}\*?',following) is None):
            continue
        lines[index]='000'+value[3:]+line[len(value):]
        changed+=1
    if changed!=count:
        raise ValueError('Solid topology flags do not match the declared format')
    result=prefix+marker+''.join(lines)
    if normalize_signed_zero:
        # A syntactically zero coefficient remains exactly zero for any exponent.
        # Do not parse floats here: a tiny nonzero coefficient may underflow.
        result=re.sub(r'(?<!\S)[+-]0(?:\.0*)?(?:[eE][+-]?\d+)?(?!\S)','0',result)
    return result
