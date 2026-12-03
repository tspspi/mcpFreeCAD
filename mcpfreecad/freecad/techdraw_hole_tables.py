"""Measured coordinate tables with inspected origins and identified circles.

Coordinates belong to one unscaled projected view. Datum intent, tolerance and
hole termination remain engineering requirements supplied outside this table.
"""
import hashlib
import json
import math
import re

from . import techdraw_dimensions as dims, techdraw_hole_callouts as holes
from . import techdraw_leaders as leaders

COMMANDS = frozenset({'create_techdraw_hole_table','get_techdraw_hole_table'})
POLICY = 'techdraw-measured-hole-table-v1'
MAX_HOLES = 64
MAX_METADATA = 196608
PIXELS_PER_MM = 1000.
TABLE_SCALE = 3.78/PIXELS_PER_MM
MEASUREMENT_SNAPSHOT_TOLERANCE_MM = 1.e-9


def _plain(value, name, maximum=256):
    if (type(value) is not str or not value.strip() or len(value)>maximum or
            any(ord(c)<32 or c in '<>' for c in value)):
        raise ValueError(name+' requires nonempty plain text without markup or control characters')
    return value.strip()


def _number(value,name,minimum=-1.e6,maximum=1.e6):
    if type(value) not in (int,float) or not math.isfinite(value) or not minimum<=value<=maximum:
        raise ValueError(name+' requires a finite explicit number in its supported range')
    return float(value)


def _point(row):
    if row.get('kind')=='vertex':
        point=row.get('point_mm')
    elif row.get('curve')=='Circle':
        holes.signature(row)
        point=row['center_mm']
    else:
        raise ValueError('Origin must be an inspected actual vertex or full-circle center')
    if (type(point) is not list or len(point)!=3 or
            any(type(v) not in (int,float) or not math.isfinite(v) for v in point)):
        raise ValueError('Invalid inspected origin geometry')
    return list(point)


def measured_rows(rows,identifiers,origin):
    """Keep measured values in model-view millimetres, independent of scale."""
    if type(rows) is not list or not 1<=len(rows)<=MAX_HOLES or len(rows)!=len(identifiers):
        raise ValueError('Choose 1..64 explicitly identified hole circles')
    if any(type(name) is not str or re.fullmatch(r'[A-Z][A-Z0-9]{0,7}',name) is None or
            name=='O' for name in identifiers) or len(set(identifiers))!=len(identifiers):
        raise ValueError('Hole identifiers must be unique 1..8 uppercase letters/digits; O identifies the origin')
    centers=[];result=[];names=set()
    for row,identifier in zip(rows,identifiers):
        holes.signature(row)
        circle=dict(name=row['name'],center_mm=list(row['center_mm']),radius_mm=row['radius_mm'])
        if circle['name'] in names or any(math.dist(circle['center_mm'],center)<=1.e-6 for center in centers):
            raise ValueError('Each selected circle must identify a distinct hole center')
        names.add(circle['name']);centers.append(circle['center_mm'])
        result.append(dict(identifier=identifier,reference=row['name'],
            x_mm=circle['center_mm'][0]-origin[0],y_mm=circle['center_mm'][1]-origin[1],
            diameter_mm=2*circle['radius_mm'],geometry=leaders.canonical(row)))
    return result


def _metric_matches(actual,expected):
    if type(actual) in (list,tuple) and type(expected) in (list,tuple):
        return len(actual)==len(expected) and all(_metric_matches(a,b) for a,b in zip(actual,expected))
    return (type(actual) in (int,float) and type(expected) in (int,float) and
        math.isfinite(actual) and math.isfinite(expected) and
        math.isclose(actual,expected,rel_tol=0.,abs_tol=MEASUREMENT_SNAPSHOT_TOLERANCE_MM))


def _geometry_matches(actual,expected):
    if type(actual) is not dict or type(expected) is not dict or set(actual)!=set(expected):return False
    linear={'point_mm','center_mm','vertices_mm','radius_mm','length_mm'}
    return all(_metric_matches(value,expected[key]) if key in linear else value==expected[key]
        for key,value in actual.items())


def _rows_match(actual,expected):
    if len(actual)!=len(expected):return False
    for a,b in zip(actual,expected):
        if set(a)!=set(b):return False
        for key,value in a.items():
            if key=='geometry':matches=_geometry_matches(value,b[key])
            elif key in ('x_mm','y_mm','diameter_mm'):matches=_metric_matches(value,b[key])
            else:matches=value==b[key]
            if not matches:return False
    return True


def _geometry(view,name):
    row=dims.reference(view,name)
    if row['kind']=='edge':
        try:view.getCosmeticEdgeBySelection(row['name'])
        except ValueError:pass
        else:raise ValueError('Cosmetic geometry cannot establish table measurements')
    else:
        if not hasattr(view,'getCosmeticVertexBySelection'):
            raise RuntimeError('This target cannot distinguish cosmetic vertices; choose a full-circle origin')
        try:cosmetic=view.getCosmeticVertexBySelection(row['name'])
        except ValueError:pass
        else:
            if cosmetic is not None:raise ValueError('Cosmetic vertices cannot establish a table origin')
    return row


def _reference(document,page,view,value):
    if type(value) is not dict or set(value)!={'name','reference_token'}:
        raise ValueError('Each source selection needs inspected name and reference_token')
    row=_geometry(view,value['name'])
    if value['reference_token']!=dims.token(document,page,view,row):
        raise ValueError('Projected geometry changed; inspect it again before creating a table')
    return row


def _format(value,precision,marker):
    text=format(value,'.'+str(precision)+'f')
    if float(text)==0.:text=format(0.,'.'+str(precision)+'f')
    return text.replace('.',marker)


def cells(data):
    result={'A1':'HOLE COORDINATES / mm','A2':'ORIGIN O; +X RIGHT; +Y UP',
        'A3':'ID','B3':'X / mm','C3':'Y / mm','D3':'DIAMETER / mm'}
    for index,row in enumerate(data['rows'],4):
        result['A'+str(index)]=row['identifier']
        for column,key in (('B','x_mm'),('C','y_mm'),('D','diameter_mm')):
            result[column+str(index)]=_format(row[key],data['precision'],data['decimal_marker'])
    return result


def _display_checked(data):
    values=cells(data);pairs=set()
    for index,row in enumerate(data['rows'],4):
        if float(values['D'+str(index)].replace(',','.'))<=0.:
            raise ValueError('Increase table precision so every positive diameter remains visible')
        pair=(values['B'+str(index)],values['C'+str(index)])
        if pair in pairs:raise ValueError('Increase table precision to distinguish the selected hole coordinates')
        pairs.add(pair)
    return values


def _column_widths(data):
    from PySide import QtGui
    style=data['table_lettering']
    font=QtGui.QFont(style['font_family']);font.setPixelSize(round(style['font_em_mm']*PIXELS_PER_MM))
    font.setHintingPreference(QtGui.QFont.PreferNoHinting)
    metrics=QtGui.QFontMetricsF(font)
    values=cells(data)
    widths=[]
    for column in 'ABCD':
        texts=[text for address,text in values.items() if address[0]==column and int(address[1:])>=3]
        widths.append(math.ceil(max(metrics.horizontalAdvance(text) for text in texts)+3.*PIXELS_PER_MM))
    # Headings are merged across the complete row; leave matching side padding.
    heading=max(metrics.horizontalAdvance(values[address]) for address in ('A1','A2'))+3.*PIXELS_PER_MM
    if sum(widths)<heading:widths[-1]+=math.ceil(heading-sum(widths))
    return widths


def metadata(table):
    raw=getattr(table,'MCPHoleTableJson','')
    if not raw:return None
    if type(raw) is not str or len(raw)>MAX_METADATA:raise ValueError('Hole table metadata exceeds its limit')
    data=json.loads(raw)
    if (type(data) is not dict or data.get('policy')!=POLICY or
            data.get('coordinate_axes')!='view_x_right_y_up' or
            type(data.get('precision')) is not int or not 0<=data['precision']<=6 or
            data.get('decimal_marker') not in (',','.') or
            type(data.get('rows')) is not list or not 1<=len(data['rows'])<=MAX_HOLES):
        raise ValueError('Unsupported hole coordinate table metadata')
    if type(data.get('labels')) is not list or len(data['labels'])!=len(data['rows']):
        raise ValueError('Hole table identification count disagrees with measured rows')
    _plain(data.get('specification_source'),'Coordinate-system provenance',1024)
    _plain(data.get('origin_description'),'Origin description')
    return data


def _state(obj):
    return leaders.canonical(dict(x=float(obj.X),y=float(obj.Y),scale=float(obj.Scale),
        scale_type=str(obj.ScaleType),rotation=float(obj.Rotation)))


def _appearance(obj):
    result={}
    for location,target in (('data',obj),('view',getattr(obj,'ViewObject',None))):
        if target is None:continue
        for key in ('Visibility','TextColor','LineColor','LineWidth','LineStyle','Font','Fontsize','TextSize'):
            if hasattr(target,key):
                value=getattr(target,key)
                if type(value) not in (str,int,float,bool,list,tuple):value=str(value)
                result[location+'.'+key]=leaders.canonical(value)
    return result


def _svg_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _origin_svg(lettering=None):
    # Explicit high-resolution pixels plus the matching native symbol scale
    # avoid Qt physical-unit DPI differences and integer font-size truncation.
    from .techdraw_specifications import _svg_text
    style=lettering or dict(font_family='osifont',font_size_mm=3.5,font_em_mm=3.5)
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="160000" height="160000" viewBox="0 0 16 16">'
        '<g fill="none" stroke="black" stroke-width="0.35">'
        '<path d="M4 13 V3 M4 13 H14 M2.5 5 L4 3 L5.5 5 M12 11.5 L14 13 L12 14.5"/>'
        '<circle cx="4" cy="13" r="1.4" fill="white"/></g>'+
        _svg_text('O',1.5,16.,style)+_svg_text('X',13.,10.,style)+_svg_text('Y',7.,4.,style)+'</svg>')


def check(document,page,table,emit):
    try:
        from .techdraw_specifications import _current_lettering
        data=metadata(table)
        if data is None:return None
        table_font=_current_lettering(data['table_lettering'])
        origin_font=_current_lettering(data['origin_lettering'])
        page_names={obj.Name for obj in page.getAllViews()}
        if table.TypeId!='TechDraw::DrawViewSpreadsheet' or table.Name not in page_names:
            raise ValueError('Native table is absent from its page: '+str((table.TypeId,sorted(page_names))))
        if getattr(table,'Owner',None) is not None or not bool(getattr(table,'Visibility',True)):
            raise ValueError('Table ownership or visibility changed')
        view=dims._view(document,page,data['view'])
        if table.MCPHoleSourceView is not view or leaders.view_frame(view)!=data['frame']:
            raise ValueError('Source view or drawing transform changed')
        origin=_geometry(view,data['origin']['name'])
        if not _geometry_matches(leaders.canonical(origin),data['origin']):raise ValueError('Origin geometry changed')
        rows=[_geometry(view,row['reference']) for row in data['rows']]
        actual=measured_rows(rows,[row['identifier'] for row in data['rows']],_point(origin))
        if not _rows_match(actual,data['rows']):raise ValueError('Selected hole measurements changed')
        sheet=table.Source
        if (sheet is not table.MCPHoleSpreadsheet or sheet.Name!=data['spreadsheet'] or
                table.CellStart!='A1' or table.CellEnd!='D'+str(len(actual)+3)):
            raise ValueError('Native spreadsheet source or selected range changed')
        if any(sheet.getContents(address)!="'"+text for address,text in cells(data).items()):
            raise ValueError('Spreadsheet values disagree with measured coordinates')
        # Empty cells inside the table must stay empty, including merged headings.
        expected=_display_checked(data)
        for row in range(1,len(actual)+4):
            for col in 'ABCD':
                addr=col+str(row)
                if addr not in expected and sheet.getContents(addr):raise ValueError('Unexpected table cell content')
        if _state(table)!=data['native_state'] or str(table.Font)!=data['font'] or float(table.TextSize)!=data['text_size']:
            raise ValueError('Table placement, scale or lettering changed')
        if _svg_hash(table.Symbol)!=data['svg_sha256']:
            raise ValueError('Native table rendering changed')
        if _appearance(table)!=data['appearance']:raise ValueError('Table lettering, line style or visibility changed')
        glyph=table.MCPHoleOriginGlyph
        if (glyph is None or glyph.Name not in page_names or glyph.Symbol!=_origin_svg(data.get('origin_lettering')) or
                _state(glyph)!=data['origin_glyph_state'] or getattr(glyph,'Owner',None) is not None or
                not bool(getattr(glyph,'Visibility',True))):
            raise ValueError('Visible coordinate origin/axes changed')
        if _appearance(glyph)!=data['origin_appearance']:raise ValueError('Origin appearance changed')
        if (len(table.MCPHoleLabels)!=len(actual) or
                [o.Name for o in table.MCPHoleLabels]!=[r['label'] for r in data['labels']] or
                len(table.MCPHoleLeaders)!=len(actual)):
            raise ValueError('Hole identification links changed')
        for row,current_geometry,label_data,note,leader in zip(actual,rows,data['labels'],table.MCPHoleLabels,table.MCPHoleLeaders):
            if (note.Name not in page_names or list(note.Text)!=[row['identifier']] or
                    note.MCPHoleSourceView is not view or _state(note)!=label_data['state'] or
                    float(note.TextSize)!=data['font_size_mm'] or label_data['identifier']!=row['identifier'] or
                    not bool(getattr(note,'Visibility',True)) or getattr(note,'Owner',None) is not None):
                raise ValueError('Hole identifier or position changed')
            if _appearance(note)!=label_data['appearance']:raise ValueError('Hole identifier appearance changed')
            if (leader.LeaderParent is not view or leaders.native_state(leader)!=label_data['leader_state'] or
                    leader.Name!=label_data['leader'] or leader.MCPHoleLabel is not note):
                raise ValueError('Hole identifier leader changed')
            if _appearance(leader)!=label_data['leader_appearance']:raise ValueError('Hole leader appearance changed')
            route=leaders.native_route(leader,view)
            center=current_geometry['center_mm'];radius=row['diameter_mm']/2
            native_center=[float(view.X)+center[0]*float(view.Scale),float(view.Y)+center[1]*float(view.Scale)]
            if not math.isclose(math.dist(route[0][:2],native_center),radius*float(view.Scale),abs_tol=1.e-6):
                raise ValueError('Hole leader no longer meets its measured circumference')
            clearance=data['font_size_mm']*(0.8+0.35*len(row['identifier']))
            if not math.isclose(math.dist(route[-1][:2],[float(note.X),float(note.Y)]),clearance,abs_tol=1.e-6):
                raise ValueError('Hole leader text clearance changed')
        return dict(table=table.Name,view=view.Name,rows=actual,origin_reference=data['origin'],
            origin_description=data['origin_description'],coordinate_axes=data['coordinate_axes'],
            coordinate_system='unscaled_projected_view_mm',specification_source=data['specification_source'],
            labels=data['labels'],row_count=len(actual),precision=data['precision'],
            source_feature_completeness_certified=False,datum_scheme_certified=False,
            tolerance_specification_inferred=False,hole_termination_inferred=False,
            measured_values_preserved=True,measurement_snapshot_tolerance_mm=MEASUREMENT_SNAPSHOT_TOLERANCE_MM,
            layout_snapshot_tolerance_relaxed=False,managed_objects=[table.Name,glyph.Name]+
                [obj.Name for obj in table.MCPHoleLabels]+[obj.Name for obj in table.MCPHoleLeaders],
            printed_table_lettering=dict(data['table_lettering'],**table_font),
            printed_origin_lettering=dict(data['origin_lettering'],**origin_font),
            native_appearance_checked=True,source_cosmetic_line_style_checked=False)
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,OverflowError,IndexError) as exc:
        emit(dict(check='hole_table_stale_or_invalid',severity='error',table=table.Name,
            reason=str(exc)[:256],message='Hole table geometry, origin, cells, identifiers or native links changed. '
            'Inspect the source and recreate the table before delivery.'))
        return None


def execute(command,params,App,Gui,document):
    from . import techdraw as sheets,techdraw_presets
    from .techdraw_specifications import _explicit_placement,NATIVE_SYMBOL_SCALE,_lettering
    if command not in COMMANDS:raise ValueError('Unknown hole table command')
    page=sheets._page(document,params.get('page_name'));dims.prepare(document,page,Gui)
    if command=='get_techdraw_hole_table':
        table=sheets._existing_view(document,page,params.get('table_name'))
        if metadata(table) is None:raise ValueError('Choose a semantic hole coordinate table')
        findings=[];result=check(document,page,table,findings.append)
        return dict(document=document.Name,page=page.Name,valid=result is not None,table=result,findings=findings)
    view=dims._view(document,page,params.get('view_name'))
    if getattr(view,'MCPProjectionKind',None) in ('isometric','axonometric') or getattr(view,'MCPViewPreset',None)=='isometric':
        raise ValueError('Choose a true-shape orthographic hole view')
    if params.get('coordinate_axes')!='view_x_right_y_up':raise ValueError('Explicitly choose view_x_right_y_up coordinates')
    origin=_reference(document,page,view,params.get('origin_reference'));origin_point=_point(origin)
    selection=params.get('holes')
    if type(selection) is not list or not 1<=len(selection)<=MAX_HOLES:raise ValueError('Choose 1..64 explicitly identified circles')
    rows=[];offsets=[];identifiers=[]
    for entry in selection:
        if type(entry) is not dict or set(entry)!={'reference','identifier','label_offset_mm'}:
            raise ValueError('Each hole needs reference, identifier and printed label_offset_mm')
        rows.append(_reference(document,page,view,entry['reference']));identifiers.append(entry['identifier'])
        offset=entry['label_offset_mm']
        if type(offset) is not list or len(offset)!=2:raise ValueError('Label offsets require two printed sheet-mm coordinates')
        offsets.append([_number(v,'Label offset',-100.,100.) for v in offset])
    measured=measured_rows(rows,identifiers,origin_point)
    precision=params.get('precision',2)
    if type(precision) is not int or not 0<=precision<=6:raise ValueError('Table precision must be 0..6')
    font=_number(params.get('font_size_mm',3.5),'Printed table/label lettering',2.5,7.)
    x=_number(params.get('x_mm',200.),'Table center X');y=_number(params.get('y_mm',150.),'Table center Y')
    width=float(page.Template.Width);height=float(page.Template.Height)
    origin_sheet=[float(view.X)+origin_point[0]*float(view.Scale),float(view.Y)+origin_point[1]*float(view.Scale)]
    if not 4.<=origin_sheet[0]<=width-12. or not 3.<=origin_sheet[1]<=height-13.:
        raise ValueError('Place the source view so its visible origin/axis glyph fits inside the sheet')
    name=sheets._name(document,params.get('name','HoleCoordinates'))
    for existing in page.getAllViews():
        prior=metadata(existing)
        if prior is not None and prior['view']==view.Name:
            raise ValueError('This view already has a coordinate table; recreate it to keep hole identifiers unambiguous')
    data=dict(policy=POLICY,view=view.Name,frame=leaders.view_frame(view),rows=measured,
        origin=leaders.canonical(origin),coordinate_axes=params['coordinate_axes'],precision=precision,
        origin_description=_plain(params.get('origin_description'),'Origin description'),
        specification_source=_plain(params.get('specification_source'),'Coordinate-system provenance',1024),
        decimal_marker=',' if (techdraw_presets.profile_details(page) or {}).get('standard_family')=='din-iso' else '.',
        font_size_mm=font,origin_lettering=dict(_lettering(3.5),font_size_mm=3.5),
        table_lettering=dict(_lettering(font),font_size_mm=font),labels=[])
    data['column_widths_px']=_column_widths(data)
    _display_checked(data)
    data['row_height_px']=round(font*1.8*PIXELS_PER_MM)
    table_width=sum(data['column_widths_px'])/PIXELS_PER_MM
    table_height=(len(rows)+3)*data['row_height_px']/PIXELS_PER_MM
    if not table_width/2<=x<=width-table_width/2 or not table_height/2<=y<=height-table_height/2:
        raise ValueError('The complete table must fit on this sheet; use a larger sheet or fewer rows')
    import TechDraw
    if not hasattr(TechDraw,'makeLeader'):raise RuntimeError('Native TechDraw leaders are required for hole identification')
    with _explicit_placement(App),sheets._edit(document,'Create measured hole coordinate table'):
        sheet=document.addObject('Spreadsheet::Sheet',name+'Data')
        for address,text in cells(data).items():sheet.set(address,"'"+text)
        sheet.mergeCells('A1:D1');sheet.mergeCells('A2:D2')
        for col,pixels in zip('ABCD',data['column_widths_px']):sheet.setColumnWidth(col,pixels)
        for row in range(1,len(rows)+4):sheet.setRowHeight(str(row),data['row_height_px'])
        table=document.addObject('TechDraw::DrawViewSpreadsheet',name)
        table.Source=sheet;table.CellStart='A1';table.CellEnd='D'+str(len(rows)+3)
        table.ScaleType='Custom';table.Scale=TABLE_SCALE
        table.Font=data['table_lettering']['font_family']
        table.TextSize=data['table_lettering']['font_em_mm']*PIXELS_PER_MM
        # Native spreadsheet rendering divides LineWidth by its custom scale.
        # Keep the requested printed stroke independent of high-resolution cells.
        table.LineWidth=0.25*3.78
        page.addView(table);table.X=x;table.Y=y
        for kind,prop in [('App::PropertyString','MCPHoleTableJson'),('App::PropertyLink','MCPHoleSourceView'),
                ('App::PropertyLink','MCPHoleSpreadsheet'),('App::PropertyLink','MCPHoleOriginGlyph'),
                ('App::PropertyLinkList','MCPHoleLabels'),('App::PropertyLinkList','MCPHoleLeaders')]:table.addProperty(kind,prop,'MCP Drawing')
        table.MCPHoleSourceView=view;table.MCPHoleSpreadsheet=sheet
        glyph=document.addObject('TechDraw::DrawViewSymbol',name+'Origin')
        glyph.Symbol=_origin_svg(data['origin_lettering']);glyph.ScaleType='Custom';glyph.Scale=NATIVE_SYMBOL_SCALE
        page.addView(glyph)
        glyph.X=float(view.X)+origin_point[0]*float(view.Scale)+4.
        glyph.Y=float(view.Y)+origin_point[1]*float(view.Scale)+5.
        table.MCPHoleOriginGlyph=glyph
        notes=[];native_leaders=[]
        for row,item,offset in zip(rows,measured,offsets):
            center=row['center_mm'];r=row['radius_mm'];distance=math.hypot(*offset)
            clearance=font*(0.8+0.35*len(item['identifier']))
            if distance<=r*float(view.Scale)+clearance+font/2:raise ValueError('Place each identifier clear of its selected circle')
            point=[center[0]+r*offset[0]/distance,center[1]+r*offset[1]/distance,0.]
            label=[float(view.X)+center[0]*float(view.Scale)+offset[0],float(view.Y)+center[1]*float(view.Scale)+offset[1]]
            anchor=[float(view.X)+point[0]*float(view.Scale),float(view.Y)+point[1]*float(view.Scale),0.]
            if not clearance<=label[0]<=width-clearance or not clearance<=label[1]<=height-clearance:
                raise ValueError('Hole identifier text must fit inside the sheet')
            endpoint=[label[i]-clearance*offset[i]/distance for i in range(2)]
            path=leaders.route(anchor,[endpoint],width,height)
            note=document.addObject('TechDraw::DrawViewAnnotation',name+item['identifier'])
            note.Text=[item['identifier']];note.TextSize=font;page.addView(note);note.X,note.Y=label
            note.addProperty('App::PropertyLink','MCPHoleSourceView','MCP Drawing');note.MCPHoleSourceView=view
            leader=TechDraw.makeLeader(view,[App.Vector(*p) for p in path],leaders.SYMBOLS.index('Filled Arrow'),leaders.SYMBOLS.index('None'))
            leader.AutoHorizontal=False;leader.Scalable=False;leader.RotatesWithParent=True
            leader.X,leader.Y=leaders.native_origin(point,float(view.Rotation))
            leader.addProperty('App::PropertyLink','MCPHoleLabel','MCP Drawing');leader.MCPHoleLabel=note
            notes.append(note);native_leaders.append(leader)
            data['labels'].append(dict(identifier=item['identifier'],label=note.Name,state=_state(note),
                appearance=_appearance(note),leader=leader.Name,leader_state=leaders.native_state(leader),
                leader_appearance=_appearance(leader)))
        table.MCPHoleLabels=notes;table.MCPHoleLeaders=native_leaders
        dims.prepare(document,page,Gui)
        data.update(spreadsheet=sheet.Name,native_state=_state(table),font=str(table.Font),
            text_size=float(table.TextSize),svg_sha256=_svg_hash(table.Symbol),origin_glyph_state=_state(glyph),
            appearance=_appearance(table),origin_appearance=_appearance(glyph))
        table.MCPHoleTableJson=json.dumps(data,allow_nan=False)
        findings=[];result=check(document,page,table,findings.append)
        if result is None:raise ValueError('Native hole table failed validation: '+str(findings))
    return dict(document=document.Name,page=page.Name,valid=True,table=result,findings=findings)
