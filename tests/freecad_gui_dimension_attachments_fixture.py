"""Native measured-diameter attachment proof using independent generated geometry.

Run in an isolated FreeCAD GUI with MCPFREECAD_ATTACHMENT_FIXTURE_DIR and
MCPFREECAD_ATTACHMENT_FIXTURE_REPO set to output/source directories.
"""
import base64
import json
import math
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
import sys
import traceback

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

ROOT=Path(os.environ['MCPFREECAD_ATTACHMENT_FIXTURE_DIR']).resolve()
for filename in ('summary.json','error.txt'):
    path=ROOT/filename
    if path.exists():path.unlink()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_ATTACHMENT_FIXTURE_REPO']).resolve()))
from mcpfreecad.freecad import techdraw as sheets,techdraw_dimensions as dims
from mcpfreecad.freecad import techdraw_specifications as specs,techdraw_dimension_attachments as attach


def verify_svg(data,results,page_height):
    root=ET.fromstring(data);segments=[];tips=[]
    number=r'[-+0-9.eE]+'
    for group in root.iter():
        if not group.tag.endswith('g'):continue
        match=re.fullmatch(r'matrix\(([-+0-9.eE,]+)\)',group.get('transform',''))
        if not match:continue
        a,b,c,d,x,y=[float(value) for value in match[1].split(',')]
        def sheet(px,py):return [(a*px+c*py+x)/10.,page_height-(b*px+d*py+y)/10.]
        for path in group:
            if not path.tag.endswith('path'):continue
            text=path.get('d','')
            if text.startswith('M0,0 L') and group.get('fill','none')!='none':tips.append(sheet(0.,0.))
            line=re.fullmatch('M('+number+'),('+number+') L('+number+'),('+number+')',text)
            if line:
                values=[float(value) for value in line.groups()]
                segments.append((sheet(*values[:2]),sheet(*values[2:]),group))
    arrows=results[0]['dimension_snapshot']['line']['arrow_points_sheet_mm']
    assert all(any(math.dist(arrow,tip)<.003 for tip in tips) for arrow in arrows)
    def contains(a,b,point):
        length=math.dist(a,b)
        if length<1.e-6:return False
        parameter=sum((point[i]-a[i])*(b[i]-a[i]) for i in (0,1))/length**2
        cross=abs((point[0]-a[0])*(b[1]-a[1])-(point[1]-a[1])*(b[0]-a[0]))/length
        return -.0001<=parameter<=1.0001 and cross<.003
    assert any(all(contains(a,b,arrow) for arrow in arrows) for a,b,_ in segments)
    for result in results:
        start=result['attachment']['extension_start_mm'];end=result['attachment']['point_mm']
        matches=[group for a,b,group in segments if math.dist(a,start)<.003 and math.dist(b,end)<.003]
        assert len(matches)==1 and 'stroke-dasharray' not in matches[0].attrib
        width=float(matches[0].attrib['stroke-width'])/10.
        assert math.isclose(width,result['dimension_snapshot']['line_width_mm'],abs_tol=.001)


def run():
    try:
        import Part
        doc=App.newDocument('MeasuredDiameterAttachments')
        part=doc.addObject('Part::Feature','Shaft')
        part.Shape=Part.makeCylinder(20.,8.).fuse(Part.makeCylinder(10.,30.,App.Vector(0.,0.,8.)))
        doc.recompute()
        base_face=next('Face'+str(i+1) for i,face in enumerate(part.Shape.Faces)
            if type(face.Surface).__name__=='Plane' and abs(face.CenterOfMass.z)<1.e-6)
        cylinder_face=next('Face'+str(i+1) for i,face in enumerate(part.Shape.Faces)
            if type(face.Surface).__name__=='Cylinder' and math.isclose(face.Surface.Radius,10.))
        def call(command,**params):
            module=attach if command in attach.COMMANDS else specs if command in specs.COMMANDS else sheets
            return module.execute(command,params,App,Gui,doc)
        call('create_techdraw_page',name='Sheet',preset='iso-a3-landscape')
        call('create_techdraw_view',page_name='Sheet',name='Front',source_names=[part.Name],
            view_preset='front',x_mm=80.,y_mm=180.)
        call('create_techdraw_view',page_name='Sheet',name='Top',source_names=[part.Name],
            view_preset='top',x_mm=230.,y_mm=150.,scale=2.)
        def geometry(view):return call('get_techdraw_view_geometry',page_name='Sheet',view_name=view,limit=256)['geometry']
        def ref(row):return {key:row[key] for key in ('name','reference_token')}
        (ROOT/'geometry.json').write_text(json.dumps(dict(front=geometry('Front'),top=geometry('Top')),indent=2))
        bottom=min((row for row in geometry('Front') if len(row.get('vertices_mm',[]))==2 and
            abs(row['vertices_mm'][1][1]-row['vertices_mm'][0][1])<1.e-7 and
            math.isclose(row['length_mm'],math.dist(*row['vertices_mm']),abs_tol=1.e-7)),key=lambda row:row['vertices_mm'][0][1])
        anchor=[sum(point[i] for point in bottom['vertices_mm'])/len(bottom['vertices_mm']) for i in (0,1)]
        call('create_techdraw_datum',page_name='Sheet',name='DatumA',view_name='Front',
            source_name=part.Name,face_name=base_face,reference=ref(bottom),datum_identifier='A',
            anchor_mm=anchor,x_mm=30.,y_mm=145.,specification_source='Explicit fixture mounting-plane datum intent')
        circle=next(row for row in geometry('Top') if row.get('curve')=='Circle' and math.isclose(row['radius_mm'],10.))
        call('create_techdraw_dimension',page_name='Sheet',view_name='Top',name='Diameter',
            references=[ref(circle)],dimension_type='Diameter',x_mm=30.,y_mm=25.,font_size_mm=3.5)
        circle=next(row for row in geometry('Top') if row['name']==circle['name'])
        call('create_techdraw_geometric_tolerance',page_name='Sheet',name='AxisOrientation',
            view_name='Top',source_name=part.Name,face_name=cylinder_face,reference=ref(circle),
            characteristic='perpendicularity',feature_scope='axis',tolerance_mm=.03,
            zone_shape='cylindrical',datum_names=['DatumA'],size_dimension_name='Diameter',
            x_mm=350.,y_mm=220.,specification_source='Explicit fixture shaft-axis perpendicularity requirement')
        original_format=doc.Diameter.FormatSpec
        for attribute,value in (('FormatSpec','⌀20.0'),('Rotation',10.)):
            setattr(doc.Diameter,attribute,value);doc.recompute();dims.prepare(doc,doc.Sheet,Gui)
            try:call('get_techdraw_dimension_attachment_geometry',page_name='Sheet',dimension_name='Diameter')
            except ValueError:pass
            else:raise AssertionError('Unsupported native diameter label/rotation accepted')
            setattr(doc.Diameter,attribute,original_format if attribute=='FormatSpec' else 0.)
            doc.recompute();dims.prepare(doc,doc.Sheet,Gui)
        inspected=call('get_techdraw_dimension_attachment_geometry',page_name='Sheet',dimension_name='Diameter')
        ray=inspected['continuation_rays'][1]
        point=[ray['origin_mm'][i]+35.*ray['direction'][i] for i in (0,1)]
        target=attach._target(doc,doc.Sheet,doc.AxisOrientation,doc.Diameter,doc.Top)
        end=target['connection_points_mm'][0]
        result=call('create_techdraw_dimension_attachment',page_name='Sheet',dimension_name='Diameter',
            target_name='AxisOrientation',attachment_mm=point,reference_token=inspected['reference_token'],
            waypoints_mm=[[170.,100.],[end[0]-5.,100.],[end[0]-5.,end[1]],end])
        assert result['valid'];extension=doc.getObject(result['attachment']['name'])
        doc.Diameter.X=31.;doc.recompute();dims.prepare(doc,doc.Sheet,Gui)
        assert not call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=extension.Name)['valid']
        doc.Diameter.X=30.;doc.recompute();dims.prepare(doc,doc.Sheet,Gui)
        assert call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=extension.Name)['valid']
        for obj in (doc.Diameter,extension,extension.MCPAttachmentConnector):
            if not hasattr(obj,'Owner'):
                obj.addProperty('App::PropertyLink','Owner','Fixture');obj.Owner=doc.Top
                assert not call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=extension.Name)['valid']
                obj.removeProperty('Owner')
        doc.Diameter.ViewObject.Visibility=False
        assert not call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=extension.Name)['valid']
        doc.Diameter.ViewObject.Visibility=True
        color=doc.Diameter.ViewObject.Color;doc.Diameter.ViewObject.Color=(.3,.3,.3)
        assert not call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=extension.Name)['valid']
        doc.Diameter.ViewObject.Color=color
        assert call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=extension.Name)['valid']
        ray=inspected['continuation_rays'][0];point=[ray['origin_mm'][i]+35.*ray['direction'][i] for i in (0,1)]
        circle=next(row for row in geometry('Top') if row['name']==circle['name'])
        call('create_techdraw_datum',page_name='Sheet',name='DatumB',view_name='Top',source_name=part.Name,
            face_name=cylinder_face,reference=ref(circle),datum_identifier='B',size_dimension_name='Diameter',
            attachment_point_mm=point,x_mm=350.,y_mm=150.,specification_source='Explicit fixture cylindrical datum requirement')
        datum=call('create_techdraw_dimension_attachment',page_name='Sheet',dimension_name='Diameter',
            target_name='DatumB',name='DatumDimensionAttachment',attachment_mm=point,reference_token=inspected['reference_token'])
        assert datum['valid']
        call('set_techdraw_view_frames',page_name='Sheet',enabled=False)
        extension_name=extension.Name
        path=ROOT/'dimension-attachments.FCStd';doc.saveAs(str(path));App.closeDocument(doc.Name);doc=App.openDocument(str(path))
        results=[]
        for name in (extension_name,datum['attachment']['name']):
            result=call('get_techdraw_dimension_attachment',page_name='Sheet',attachment_name=name)
            assert result['valid'],result;results.append(result['attachment'])
        for fmt in ('svg','pdf'):
            data=call('export_techdraw_drawing',page_name='Sheet',format=fmt)
            exported=base64.b64decode(data['data_base64'])
            (ROOT/('dimension-attachments.'+fmt)).write_bytes(exported)
            if fmt=='svg':verify_svg(exported,results,float(doc.Sheet.Template.Height))
        image=call('render_techdraw_page',page_name='Sheet',width=1800,height=1273)
        (ROOT/'dimension-attachments.png').write_bytes(base64.b64decode(image['data_base64']))
        (ROOT/'summary.json').write_text(json.dumps(dict(qualified=True,
            moved_dimension_refused=True,save_reopen=True,
            fixed_format_refused=True,dimension_rotation_refused=True,
            owner_edits_refused=True,hidden_dimension_refused=True,recolored_dimension_refused=True,
            independent_svg_geometry_and_width_verified=True,attachments=results),indent=2))
        os._exit(0)
    except BaseException:
        (ROOT/'error.txt').write_text(traceback.format_exc());os._exit(1)


QtCore.QTimer.singleShot(0,run)
