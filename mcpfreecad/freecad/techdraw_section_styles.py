"""Explicit native cut-surface appearance, separate from section geometry.

CutSurfaceDisplay controls current FreeCAD rendering. The legacy view-provider
HatchCutSurface boolean is obsolete and is never used as a coverage test.
"""
import hashlib
import math
from pathlib import Path

MODES={'hide':'Hide','color':'Color','svg_hatch':'SvgHatch','pat_hatch':'PatHatch'}
FIELDS=('cut_surface_display','hatch_pattern','hatch_scale','hatch_rotation_deg',
        'hatch_line_width_mm','hatch_color')
MAX_PATTERN_BYTES=1024*1024


def _scalar(value,name,low,high):
    if type(value) not in (int,float) or not math.isfinite(value) or not low<=value<=high:
        raise ValueError(name+' requires explicit finite numeric input in '+str(low)+'..'+str(high))
    return float(value)


def hatch_scale(value):return _scalar(value,'Hatch scale',.1,100.)
def hatch_rotation(value):return _scalar(value,'Hatch rotation degrees',-360.,360.)
def hatch_weight(value):return _scalar(value,'Hatch paper line width mm',.05,2.)


def hatch_color(value):
    if type(value) not in (list,tuple) or len(value)!=3:
        raise ValueError('Hatch color requires three explicit RGB components in 0..1')
    return [_scalar(component,'Hatch color component',0.,1.) for component in value]


def options(params):
    result={name:params[name] for name in FIELDS if params.get(name) is not None}
    if 'cut_surface_display' in result and (type(result['cut_surface_display']) is not str or result['cut_surface_display'] not in MODES):
        raise ValueError('Choose cut_surface_display hide, color, svg_hatch or pat_hatch')
    if 'hatch_pattern' in result:
        value=result['hatch_pattern']
        if type(value) is not str or not value or len(value)>128 or any(c in value for c in '/\\\x00'):
            raise ValueError('Choose an installed hatch pattern identifier from list_techdraw_presets')
    for key,validator in (('hatch_scale',hatch_scale),('hatch_rotation_deg',hatch_rotation),
            ('hatch_line_width_mm',hatch_weight),('hatch_color',hatch_color)):
        if key in result:result[key]=validator(result[key])
    return result


def _root(App):return Path(App.getResourceDir())/'Mod'/'TechDraw'


def _pat_names(path):
    try:
        if not path.is_file() or path.stat().st_size>MAX_PATTERN_BYTES:return []
        text=path.read_text(encoding='utf-8-sig')
    except (OSError,UnicodeError):return []
    return sorted({line[1:].split(',',1)[0].strip() for line in text.splitlines()
        if line.startswith('*') and 1<len(line)<=512})[:256]


def catalog(App):
    root=_root(App);folder=root/'Patterns'
    try:
        svg=sorted(path.stem for path in folder.glob('*.svg')
            if path.is_file() and path.resolve().is_relative_to(folder.resolve()) and
            path.stat().st_size<=MAX_PATTERN_BYTES)[:256]
    except OSError:svg=[]
    return dict(cut_surface_displays=list(MODES),svg_patterns=svg,
        pat_patterns=_pat_names(root/'PAT'/'FCPAT.pat'),pat_catalog='FCPAT',
        rendered_pattern_quality_verified=False)


def _resource(view,mode):
    field='SvgIncluded' if mode=='svg_hatch' else 'PatIncluded'
    raw=getattr(view,field,'')
    result=dict(available=False,embedded_property=field,content_sha256=None)
    if type(raw) is not str or not raw:return result
    path=Path(raw)
    try:
        if not path.is_file() or not 0<path.stat().st_size<=MAX_PATTERN_BYTES:return result
        data=path.read_bytes()
        if len(data)>MAX_PATTERN_BYTES:return result
        if mode=='pat_hatch' and str(getattr(view,'NameGeomPattern','')) not in _pat_names(path):
            return result
        result.update(available=True,content_sha256=hashlib.sha256(data).hexdigest())
    except OSError:pass
    return result


def read(view):
    """Native state only: clipping, actual hatch strokes and norms need review."""
    native=str(getattr(view,'CutSurfaceDisplay',''))
    mode=next((key for key,value in MODES.items() if value==native),None)
    provider=getattr(view,'ViewObject',None)
    result=dict(available=mode is not None,native_display=native,cut_surface_display=mode,
        rendered_hatch_verified=False,cut_material_geometry_verified=False,
        legacy_hatch_flag_obsolete=True,
        native_legacy_hatch_flag=getattr(provider,'HatchCutSurface',None))
    try:
        result.update(hatch_scale=float(view.HatchScale),hatch_rotation_deg=float(view.HatchRotation),
            hatch_offset_mm=[float(value) for value in view.HatchOffset])
        if any(not math.isfinite(value) for value in (result['hatch_scale'],result['hatch_rotation_deg'],*result['hatch_offset_mm'])):
            raise ValueError('Nonfinite native hatch placement')
        if provider is None:raise ValueError('Native cut appearance provider unavailable')
        cut_color=list(provider.CutSurfaceColor)
        if len(cut_color) not in (3,4) or any(type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1 for value in cut_color):
            raise ValueError('Invalid native cut color')
        if len(result['hatch_offset_mm'])!=3:raise ValueError('Invalid native hatch offset')
        result.update(cut_surface_color=cut_color,
            cut_surface_transparency_percent=int(provider.CutSurfaceTransparency))
        if mode in ('svg_hatch','pat_hatch'):
            result['hatch_pattern']=Path(str(getattr(view,'FileHatchPattern',''))).stem if mode=='svg_hatch' else str(view.NameGeomPattern)
            result['hatch_color']=list(provider.HatchColor if mode=='svg_hatch' else provider.GeomHatchColor)
            result['hatch_line_width_mm']=None if mode=='svg_hatch' else float(provider.WeightPattern)
            color=result['hatch_color']
            if len(color) not in (3,4) or any(type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=1 for value in color):
                raise ValueError('Invalid native hatch color')
            weight=result['hatch_line_width_mm']
            if mode=='pat_hatch' and (not math.isfinite(weight) or weight<=0):raise ValueError('Invalid native hatch weight')
            result['resource']=_resource(view,mode)
            result['native_hatch_configured']=result['resource']['available'] and result['hatch_scale']>0
        else:result['native_hatch_configured']=False
    except (AttributeError,TypeError,ValueError,RuntimeError,OverflowError):
        result={key:result[key] for key in ('native_display','cut_surface_display','rendered_hatch_verified',
            'cut_material_geometry_verified','legacy_hatch_flag_obsolete','native_legacy_hatch_flag')}
        result.update(available=False,native_hatch_configured=False,reason='native_cut_appearance_unavailable')
    return result


def apply(view,settings,App):
    if not settings:return
    if getattr(view,'TypeId',None)!='TechDraw::DrawViewSection':
        raise ValueError('Cut-surface/hatch controls require a section view')
    current=read(view)
    mode=settings.get('cut_surface_display',current.get('cut_surface_display'))
    hatch={key:value for key,value in settings.items() if key!='cut_surface_display'}
    if hatch and mode not in ('svg_hatch','pat_hatch'):
        raise ValueError('Select svg_hatch or pat_hatch before applying hatch settings')
    if mode=='svg_hatch' and 'hatch_line_width_mm' in settings:
        raise ValueError('SVG hatch stroke width belongs to its pattern; choose pat_hatch for explicit line width')
    provider=getattr(view,'ViewObject',None)
    if provider is None:raise ValueError('Native cut appearance provider unavailable')
    pattern=settings.get('hatch_pattern')
    file=None
    if pattern is not None:
        installed=catalog(App)
        if mode=='svg_hatch':
            if pattern not in installed['svg_patterns']:raise ValueError('Choose an installed SVG hatch pattern')
            file=_root(App)/'Patterns'/(pattern+'.svg')
        else:
            if pattern not in installed['pat_patterns']:raise ValueError('Choose an installed FCPAT hatch pattern')
            file=_root(App)/'PAT'/'FCPAT.pat'
    for key in ('CutSurfaceDisplay','HatchScale','HatchRotation'):
        if not hasattr(view,key):raise ValueError('Target lacks native section hatch controls')
    expected_hash=None
    if file is not None:
        if not file.is_file() or file.stat().st_size>MAX_PATTERN_BYTES:raise ValueError('Installed hatch resource unavailable')
        expected_hash=hashlib.sha256(file.read_bytes()).hexdigest()
        if mode=='svg_hatch':view.FileHatchPattern=str(file)
        else:view.FileGeomPattern=str(file);view.NameGeomPattern=pattern
    if 'hatch_scale' in settings:view.HatchScale=settings['hatch_scale']
    if 'hatch_rotation_deg' in settings:view.HatchRotation=settings['hatch_rotation_deg']
    if 'hatch_line_width_mm' in settings:provider.WeightPattern=settings['hatch_line_width_mm']
    color=settings.get('hatch_color')
    if color is None and settings.get('cut_surface_display') in ('svg_hatch','pat_hatch'):
        color=[0.,0.,0.]
    if color is not None:
        if mode=='svg_hatch':provider.HatchColor=(*color,1.)
        else:provider.GeomHatchColor=(*color,1.)
    if 'cut_surface_display' in settings:view.CutSurfaceDisplay=MODES[mode]
    checked=read(view)
    if not checked['available'] or mode in ('svg_hatch','pat_hatch') and not checked.get('native_hatch_configured'):
        raise ValueError('Native section hatch configuration/resource could not be verified')
    if checked['cut_surface_display']!=mode:raise ValueError('Native cut surface mode differs from the requested value')
    if pattern is not None and (checked.get('hatch_pattern')!=pattern or checked.get('resource',{}).get('content_sha256')!=expected_hash):
        raise ValueError('Native hatch pattern differs from the selected installed resource')
    for key in ('hatch_scale','hatch_rotation_deg','hatch_line_width_mm'):
        if key in settings and not math.isclose(checked[key],settings[key],rel_tol=1.e-9,abs_tol=1.e-8):
            raise ValueError('Native hatch setting was clamped or substituted: '+key)
    if color is not None and (len(checked.get('hatch_color',[])) not in (3,4) or
            any(abs(actual-wanted)>1.e-6 for actual,wanted in zip(checked['hatch_color'][:3],color)) or
            len(checked['hatch_color'])==4 and abs(checked['hatch_color'][3]-1.)>1.e-6):
        raise ValueError('Native hatch color differs from the requested opaque RGB value')


def review(view):
    """Return bounded coverage and findings; an unhatch mode is not a violation."""
    data=view.get('section_hatching');name=view['name']
    coverage=dict(native_state_checked=False,rendered_hatch_verified=False,cut_material_geometry_verified=False)
    if type(data) is not dict or not data.get('available'):
        return coverage,[dict(check='section_cut_presentation_unverified',severity='warning',view=name,
            message='Native cut-surface appearance could not be inspected; review the section cut/material indication in the exported image.')]
    coverage.update(native_state_checked=True,cut_surface_display=data.get('cut_surface_display'),
        native_hatch_configured=bool(data.get('native_hatch_configured')))
    if data.get('cut_surface_display') not in ('svg_hatch','pat_hatch'):
        return coverage,[dict(check='section_cut_convention_review',severity='warning',view=name,
            message='The section uses hidden or color-filled cut surfaces. Review the intended cut-material convention; absence of hatching alone does not establish a standards violation.')]
    if not data.get('native_hatch_configured'):
        return coverage,[dict(check='section_hatch_resource_unresolved',severity='warning',view=name,
            message='Hatching is selected but its embedded pattern/geometry configuration is unresolved; inspect and correct the actual exported cut-material indication.')]
    color=data.get('hatch_color') or []
    low_contrast=(len(color)>=3 and all(value>.95 for value in color[:3])) or (len(color)==4 and color[3]<=0.)
    findings=[dict(check='section_hatch_render_review',severity='info',view=name,
        message='Native hatch mode and embedded resource are configured. Inspect clipped material regions, clear voids, line weight, angle and spacing at print scale; these rendered properties remain unchecked.')]
    if low_contrast:
        findings.append(dict(check='section_hatch_visibility_review',severity='warning',view=name,
            message='The native hatch color has low contrast or zero opacity. Verify actual exported hatch visibility; a configured mode/resource alone is insufficient.'))
    return coverage,findings
