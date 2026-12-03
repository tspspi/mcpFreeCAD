"""Bounded visible-thread end representations using native cosmetic root arcs."""
import json
import math
from contextlib import contextmanager
import xml.etree.ElementTree as ET

from . import techdraw_thread_callouts as threads

COMMANDS = frozenset({'create_techdraw_thread_endview', 'get_techdraw_thread_endview'})
POLICY = 'techdraw-visible-thread-endview-v1'


@contextmanager
def _continuous_style(App):
    prefs=App.ParamGet('User parameter:BaseApp/Preferences/Mod/TechDraw/Decorations')
    entries=[entry for entry in (prefs.GetContents() or []) if entry[1]=='CenterLineStyle']
    present=bool(entries)
    if present and (len(entries)!=1 or entries[0][0]!='Integer' or
            type(entries[0][2]) is not int or entries[0][2] not in range(1,7)):
        raise ValueError('Existing CenterLineStyle preference has unsupported type or value; leave it unchanged')
    old=entries[0][2] if present else None
    try:
        prefs.SetInt('CenterLineStyle',1)
        yield
    finally:
        if not present:prefs.RemInt('CenterLineStyle')
        else:prefs.SetInt('CenterLineStyle',old)


def layout(spec, crest_diameter_mm, root_diameter_mm, scale, thick, thin):
    """Check explicit conventional diameters and their legibility on paper."""
    crest = threads._number(crest_diameter_mm, 'Approved crest diameter')
    root = threads._number(root_diameter_mm, 'Approved root diameter')
    for value, name in ((scale, 'View scale'), (thick, 'Thick line width'), (thin, 'Thin line width')):
        threads._number(value, name)
    if not math.isclose(crest, spec['diameter_mm'], abs_tol=1.e-6, rel_tol=1.e-8):
        raise ValueError('Selected full circles must match the explicitly approved crest diameter')
    if spec['thread_kind'] == 'internal':
        if spec['circle_role'] != 'tap_drill' or root <= crest or not math.isclose(
                root, spec['nominal_diameter_mm'], abs_tol=1.e-6, rel_tol=1.e-8):
            raise ValueError('Internal end views require an approved minor/crest bore and nominal major/root diameter')
    elif root >= crest:
        raise ValueError('External root diameter must be smaller than its nominal crest diameter')
    if thin >= thick or not math.isclose(thick / thin, 2., rel_tol=.06):
        raise ValueError('Use continuous thick/thin lines with approximately 2:1 widths')
    gap = abs(crest-root)*scale/2.
    minimum = max(2.*thick, .7)
    if gap < minimum-1.e-8:
        raise ValueError('Increase view scale: crest/root paper spacing must reach max(2*thick width, 0.7 mm)')
    return dict(crest_diameter_mm=crest, root_diameter_mm=root,
        scale=scale, thick_width_mm=thick, thin_width_mm=thin,
        paper_radial_gap_mm=gap, minimum_paper_gap_mm=minimum)


def _record(note):
    raw = getattr(note, 'MCPThreadEndviewJson', '')
    if not raw:
        return None
    if type(raw) is not str or len(raw)>65536:
        raise ValueError('Thread end-view metadata exceeds its limit')
    data = json.loads(raw)
    if type(data) is not dict or data.get('policy')!=POLICY:
        raise ValueError('Unsupported thread end-view metadata')
    return data


def _visible(view):
    if view.TypeId != 'TechDraw::DrawViewPart':
        raise ValueError('Visible thread ends currently require a plain orthographic part view')
    if view.GeomFormats or any(bool(getattr(view, key, False)) for key in
            ('HardHidden','SmoothHidden','SeamHidden','IsoHidden')):
        raise ValueError('Disable hidden geometry and remove per-edge format overrides before creating thread end linework')
    if not math.isclose(float(view.Rotation),0.,abs_tol=1.e-10):
        raise ValueError('Thread end linework currently requires an unrotated orthographic view')


def _edges(view):
    from . import techdraw_dimensions as dims
    rows=[]
    for i in range(4097):
        try:row=dims.reference(view,'Edge'+str(i))
        except ValueError as exc:
            if str(exc) not in ('Wrong edge index','Unknown projected edge'):raise
            return rows
        if i==4096:raise ValueError('Thread end-view inspection supports at most 4096 projected edges')
        rows.append(row)


def _line_numbers(view):
    # Format.style is deprecated and can disagree with the line actually
    # exported by FreeCAD. Read the native persistence field independently.
    content=view.Content
    if type(content) is not str or len(content)>4*1024*1024 or '<!DOCTYPE' in content:
        raise ValueError('Native view persistence exceeds the supported inspection bound')
    try:
        root=ET.fromstring('<NativeView>'+content+'</NativeView>')
        elements=root.findall("./Properties/Property[@name='CosmeticEdges']/CosmeticEdgeList/CosmeticEdge")
        native=list(view.CosmeticEdges)
        if len(elements)!=len(native) or len(native)>4096:
            raise ValueError('Native cosmetic persistence could not be matched')
        return {edge.Tag:int(element.find('LineNumber').attrib['value'])
            for edge,element in zip(native,elements)}
    except (ET.ParseError,AttributeError,KeyError,TypeError) as exc:
        raise ValueError('Native cosmetic line numbers are unavailable; inspect supported target capabilities') from exc


def _arcs(view, spec, record):
    # Native cosmetic UUIDs change during FCStd restoration. Match one unique
    # cosmetic arc by geometry and format, never an ordinary source edge.
    rows = _edges(view)
    line_numbers=_line_numbers(view)
    resolved = []
    for member in spec['members']:
        matches=[]
        for row in rows:
            if row.get('curve')!='Circle' or math.dist(row['center_mm'],member['center_mm'])>1.e-6:
                continue
            if abs(row['radius_mm']*2-record['root_diameter_mm'])>1.e-6:
                continue
            try: cosmetic=view.getCosmeticEdgeBySelection(row['name'])
            except ValueError: continue
            fmt=cosmetic.Format
            if (fmt.get('style')!=1 or not fmt.get('visible') or
                    line_numbers.get(cosmetic.Tag)!=1 or
                    not math.isclose(fmt.get('weight',-1),record['thin_width_mm'],abs_tol=1.e-7) or
                    tuple(fmt.get('color',())) not in ((0.,0.,0.),(0.,0.,0.,0.))):
                continue
            a,b=row['parameters']
            if not math.isclose(abs(b-a),1.5*math.pi,abs_tol=1.e-6):continue
            vertices=row['vertices_mm']
            # Upper-right gap: arc connects +Y to +X, going around the left/bottom.
            targets=[[member['center_mm'][0],member['center_mm'][1]+row['radius_mm'],member['center_mm'][2]],
                     [member['center_mm'][0]+row['radius_mm'],member['center_mm'][1],member['center_mm'][2]]]
            if len(vertices)!=2 or not all(any(math.dist(v,t)<1.e-6 for v in vertices) for t in targets):continue
            matches.append(row['name'])
        if len(matches)!=1:
            raise ValueError('Root arc is missing, duplicated, reformatted or geometrically changed')
        resolved.append(matches[0])
    return resolved


def check(document,page,note,emit):
    from . import techdraw_dimensions as dims
    try:
        data=_record(note)
        if data is None:return None
        spec=threads.check(document,page,note,lambda finding: None)
        if spec is None:raise ValueError('Thread specification is stale')
        view=dims._view(document,page,spec['view'])
        _visible(view)
        current=layout(spec,data['crest_diameter_mm'],data['root_diameter_mm'],
            float(view.Scale),float(view.ViewObject.LineWidth),data['thin_width_mm'])
        if any(data.get(key)!=value for key,value in current.items()):
            raise ValueError('Thread end-view layout changed')
        threads._plain(data['specification_source'],'Crest/root design requirement',1024)
        arcs=_arcs(view,spec,data)
        _contours(view,spec,arcs)
        return dict(annotation=note.Name,view=view.Name,root_arcs=arcs,
            **current,specification_source=data['specification_source'],
            scope='visible_plain_orthographic_end_view',root_arc_degrees=270,
            gap_quadrant='upper_right',thread_tables_checked=False,
            native_persistent_line_number_checked=True,
            side_views_runout_and_hidden_threads_checked=False)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError):
        emit(dict(check='thread_endview_stale_or_invalid',severity='error',annotation=note.Name,
            message='Thread end-view source, approved diameters, scale, line width or native root arcs changed. Recreate from approved intent and inspect the export.'))
        return None


def _contours(view,spec,allowed=()):
    for row in _edges(view):
        if row.get('curve')!='Circle' or row['name'] in allowed:continue
        for member in spec['members']:
            if row['name']!=member['name'] and math.dist(row['center_mm'],member['center_mm'])<1.e-6:
                raise ValueError('Concentric contours require manual chamfer/root-line treatment; this end view is unsupported')


def execute(command,params,App,Gui,document):
    from . import techdraw as sheets,techdraw_dimensions as dims
    if command not in COMMANDS:raise ValueError('Unknown thread end-view command')
    page=sheets._page(document,params.get('page_name'));dims.prepare(document,page,Gui)
    note=threads._annotation(document,page,params.get('annotation_name'))
    if command=='get_techdraw_thread_endview':
        if _record(note) is None:raise ValueError('Choose an annotation with managed thread end linework')
        findings=[];result=check(document,page,note,findings.append)
        return dict(valid=result is not None,endview=result,findings=findings)
    if _record(note) is not None:raise ValueError('This thread callout already has managed end linework')
    spec=threads.check(document,page,note,lambda finding: None)
    if spec is None:raise ValueError('Choose a valid source-linked thread callout')
    view=dims._view(document,page,spec['view']);_visible(view)
    if getattr(view,'MCPProjectionKind',None) in ('isometric','axonometric'):
        raise ValueError('Choose a true-shape orthographic thread end')
    data=layout(spec,params.get('crest_diameter_mm'),params.get('root_diameter_mm'),
        float(view.Scale),float(view.ViewObject.LineWidth),params.get('thin_width_mm')
        if params.get('thin_width_mm') is not None else float(view.ViewObject.LineWidth)/2.)
    provenance=threads._plain(params.get('specification_source'),'Crest/root design requirement',1024)
    # Reject concentric source contours (chamfers, counterbores, modeled threads).
    # Their suppression and line priority require a broader representation policy.
    _contours(view,spec)
    with sheets._edit(document,'Create source-linked conventional thread ends'):
        # FreeCAD 1.0 initializes the persistent ISO line number from the
        # decoration preference; the Python style argument updates only its
        # deprecated Qt style. Limit the preference override to construction
        # on the serialized GUI thread and restore it even if creation fails.
        with _continuous_style(App):
            for member in spec['members']:
                view.makeCosmeticCircleArc(App.Vector(*member['center_mm']),data['root_diameter_mm']/2.,
                    90.,360.,1,data['thin_width_mm'],(0.,0.,0.))
        note.addProperty('App::PropertyString','MCPThreadEndviewJson','MCP Drawing')
        note.MCPThreadEndviewJson=json.dumps(dict(policy=POLICY,specification_source=provenance,**data),allow_nan=False)
        document.recompute();findings=[];result=check(document,page,note,findings.append)
        if result is None:raise ValueError('Native thread end-view verification failed')
    return dict(valid=True,endview=result,findings=findings)
