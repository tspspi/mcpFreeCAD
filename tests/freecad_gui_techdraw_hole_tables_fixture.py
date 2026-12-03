"""Isolated native hole table qualification; directories come from environment.

Run inside a private GUI with MCPFREECAD_HOLE_TABLE_DIR and
MCPFREECAD_HOLE_TABLE_REPO set. The fixture owns only its new document.
"""
import base64
import json
import math
import os
from pathlib import Path
import re
import sys
import traceback
import xml.etree.ElementTree as ET

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

ROOT=Path(os.environ['MCPFREECAD_HOLE_TABLE_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_HOLE_TABLE_REPO']).resolve()))
from mcpfreecad.freecad import techdraw as sheets,techdraw_dimensions as dims,techdraw_hole_tables as tables


def exported_cap_heights(svg):
    """Measure actual exported font sizes through their complete SVG transforms."""
    from PySide import QtGui
    root=ET.fromstring(svg)
    width=float(root.attrib['width'].removesuffix('mm'))
    units=float(root.attrib['viewBox'].split()[2])/width
    measurements={};borders=[]
    def walk(element,parent,stroke=1.):
        transform=element.attrib.get('transform','')
        if transform:
            match=re.fullmatch(r'matrix\(([^)]+)\)',transform)
            if match is not None:own=[float(v) for v in re.split(r'[, ]+',match.group(1).strip())]
            elif re.fullmatch(r'scale\(([^)]+)\)',transform):
                factors=[float(v) for v in re.split(r'[, ]+',transform[6:-1].strip())]
                own=[factors[0],0.,0.,factors[-1],0.,0.]
            elif re.fullmatch(r'translate\(([^)]+)\)',transform):own=[1.,0.,0.,1.,0.,0.]
            else:raise AssertionError('Unreviewed SVG transform: '+transform)
        else:own=[1.,0.,0.,1.,0.,0.]
        a,b,c,d,_,_=parent;aa,bb,cc,dd,_,_=own
        current=[a*aa+c*bb,b*aa+d*bb,a*cc+c*dd,b*cc+d*dd,0.,0.]
        stroke=float(element.attrib.get('stroke-width',stroke))
        if element.tag.endswith('rect') and float(element.attrib.get('width',0.))>1000.:
            borders.append(stroke*math.hypot(current[0],current[1])/units)
        if element.tag.endswith('text'):
            text=''.join(element.itertext())
            if text in ('DIAMETER / mm','X / mm','Y / mm','O'):
                font=QtGui.QFont(element.attrib['font-family']);font.setPixelSize(10000)
                font.setHintingPreference(QtGui.QFont.PreferNoHinting)
                cap=QtGui.QFontMetricsF(font).capHeight()/10000.
                height=cap*float(element.attrib['font-size'])*math.hypot(current[2],current[3])/units
                measurements.setdefault(text,[]).append(height)
        for child in element:walk(child,current,stroke)
    walk(root,[1.,0.,0.,1.,0.,0.])
    assert set(measurements)=={'DIAMETER / mm','X / mm','Y / mm','O'}
    assert all(abs(height-3.5)<.004 for values in measurements.values() for height in values),measurements
    assert borders and all(abs(width-.25)<.004 for width in borders),borders
    measurements['table_border_widths_mm']=borders
    return measurements


def run():
    try:
        import Part
        doc=App.newDocument('MeasuredHoleCoordinates')
        source=doc.addObject('Part::Feature','Plate')
        bolt_x=40.+12.*math.cos(math.pi/7.)
        bolt_y=25.+12.*math.sin(math.pi/7.)
        def plate(radius=4.):
            shape=Part.makeBox(80.,50.,8.,App.Vector(0.,0.,0.))
            for x,y,r in ((15.,15.,radius),(60.,15.,5.),(bolt_x,bolt_y,7.)):
                shape=shape.cut(Part.makeCylinder(r,8.,App.Vector(x,y,0.)))
            return shape
        source.Shape=plate();original=source.Shape.copy();volume=source.Shape.Volume;doc.recompute()
        def call(command,**params):
            module=tables if command in tables.COMMANDS else sheets
            result=module.execute(command,params,App,Gui,doc)
            with (ROOT/'hole-table-calls.jsonl').open('a') as log:
                log.write(json.dumps(dict(command=command,result=result))+'\n')
            return result
        call('create_techdraw_page',name='Sheet',preset='iso-a3-landscape',editable_texts={
            'title':'Measured hole coordinate table'})
        call('create_techdraw_view',page_name='Sheet',name='Top',source_names=[source.Name],
            view_preset='top',x_mm=110.,y_mm=165.,scale=2.)
        view=doc.Top
        def geometry(kind='edges'):
            return call('get_techdraw_view_geometry',page_name='Sheet',view_name='Top',kind=kind,limit=256)['geometry']
        edges=geometry();vertices=geometry('vertices')
        circles={round(row['radius_mm'],6):row for row in edges if row.get('curve')=='Circle'}
        assert set(circles)=={4.,5.,7.}
        def ref(row):return {key:row[key] for key in ('name','reference_token')}
        origin=min(vertices,key=lambda row:sum(row['point_mm'][:2]))
        entries=[dict(reference=ref(circles[r]),identifier=name,label_offset_mm=offset)
            for r,name,offset in ((4.,'H1',[-22.,-18.]),(5.,'H2',[24.,-18.]),(7.,'H3',[24.,22.]))]
        result=call('create_techdraw_hole_table',page_name='Sheet',view_name='Top',holes=entries,
            origin_reference=ref(origin),coordinate_axes='view_x_right_y_up',
            origin_description='Lower-left plate corner in this top view',
            specification_source='Fixture coordinate scheme: X right, Y up, from lower-left corner',
            x_mm=285.,y_mm=175.,name='HoleTable',precision=2,font_size_mm=3.5)
        assert result['valid']
        assert (float(doc.HoleTable.X),float(doc.HoleTable.Y))==(285.,175.)
        origin_point=origin['point_mm']
        expected_origin=[float(view.X)+origin_point[0]*float(view.Scale)+4.,
            float(view.Y)+origin_point[1]*float(view.Scale)+5.]
        assert [float(doc.HoleTable.MCPHoleOriginGlyph.X),float(doc.HoleTable.MCPHoleOriginGlyph.Y)]==expected_origin
        for entry,note in zip(entries,doc.HoleTable.MCPHoleLabels):
            circle=next(row for row in circles.values() if row['name']==entry['reference']['name'])
            center=circle['center_mm'];offset=entry['label_offset_mm']
            assert [float(note.X),float(note.Y)]==[float(view.X)+center[0]*float(view.Scale)+offset[0],
                float(view.Y)+center[1]*float(view.Scale)+offset[1]]
        coordinates=result['table']['rows']
        expected=[(15.,15.,8.),(60.,15.,10.),(bolt_x,bolt_y,14.)]
        assert all(math.isclose(a,b,abs_tol=1.e-9,rel_tol=0.) for row,values in zip(coordinates,expected)
            for a,b in zip((row['x_mm'],row['y_mm'],row['diameter_mm']),values))
        # Independent 3D source BRep measurements, separate from projected selectors.
        cad_circles={float(edge.Curve.Radius):edge.Curve for edge in source.Shape.Edges if type(edge.Curve).__name__=='Circle'}
        box=source.Shape.BoundBox
        for row,radius in zip(coordinates,(4.,5.,7.)):
            curve=cad_circles[radius]
            assert math.isclose(row['x_mm'],curve.Center.x-box.XMin,abs_tol=1.e-9,rel_tol=0.)
            assert math.isclose(row['y_mm'],curve.Center.y-box.YMin,abs_tol=1.e-9,rel_tol=0.)
            assert math.isclose(row['diameter_mm'],2*curve.Radius,abs_tol=1.e-9,rel_tol=0.)
        saved=doc.HoleTable.Source.getContents('B4')
        doc.HoleTable.Source.set('B4',"'99.00");doc.recompute()
        assert not call('get_techdraw_hole_table',page_name='Sheet',table_name='HoleTable')['valid']
        doc.HoleTable.Source.set('B4',saved);doc.recompute()
        assert call('get_techdraw_hole_table',page_name='Sheet',table_name='HoleTable')['valid']
        note=doc.HoleTable.MCPHoleLabels[0];saved_text=list(note.Text);note.Text=['H9']
        assert not call('get_techdraw_hole_table',page_name='Sheet',table_name='HoleTable')['valid']
        note.Text=saved_text
        source.Shape=plate(4.5);doc.recompute()
        assert not call('get_techdraw_hole_table',page_name='Sheet',table_name='HoleTable')['valid']
        source.Shape=original;doc.recompute()
        assert call('get_techdraw_hole_table',page_name='Sheet',table_name='HoleTable')['valid']
        assert math.isclose(source.Shape.Volume,volume,abs_tol=1.e-8)
        doc.Sheet.ViewObject.ShowFrames=False
        path=ROOT/'hole-coordinates.FCStd';doc.saveAs(str(path));App.closeDocument(doc.Name)
        doc=App.openDocument(str(path))
        assert call('get_techdraw_hole_table',page_name='Sheet',table_name='HoleTable')['valid']
        for fmt in ('svg','pdf'):
            result=call('export_techdraw_drawing',page_name='Sheet',format=fmt)
            (ROOT/('hole-coordinates.'+fmt)).write_bytes(base64.b64decode(result['data_base64']))
        cap_heights=exported_cap_heights((ROOT/'hole-coordinates.svg').read_text())
        (ROOT/'exported-cap-heights.json').write_text(json.dumps(cap_heights,indent=2))
        result=call('render_techdraw_page',page_name='Sheet',width=1800,height=1273)
        (ROOT/'hole-coordinates.png').write_bytes(base64.b64decode(result['data_base64']))
        (ROOT/'hole-table-summary.json').write_text(json.dumps(dict(qualified=True,
            mixed_diameters=True,measured_origin_coordinates=True,unscaled_values_at_scale_two=True,
            fractional_bolt_circle_coordinates=True,
            native_spreadsheet=True,native_identifiers_leaders=True,cell_tamper_refused=True,
            label_tamper_refused=True,geometry_change_refused=True,saved_reopen=True,
            source_preserved=True,svg_pdf_png=True),indent=2))
        App.closeDocument(doc.Name);os._exit(0)
    except BaseException:
        (ROOT/'hole-table-error.txt').write_text(traceback.format_exc());os._exit(1)


QtCore.QTimer.singleShot(0,run)
