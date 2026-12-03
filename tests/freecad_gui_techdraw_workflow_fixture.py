"""Isolated existing-object TechDraw fixture for typed MCP workflow acceptance.

Use the environment-driven runner with a dedicated GUI display. Requirements
are synthetic software-test inputs; the fixture does not certify manufacturing
approval or complete drawing-standard conformance.
"""
import json,os,sys,threading,time,secrets,traceback
from pathlib import Path
import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore
root=Path(os.environ['MCPFREECAD_WORKFLOW_FIXTURE_DIR']);repo=Path(os.environ['MCPFREECAD_WORKFLOW_FIXTURE_REPO'])
sys.path.insert(0,str(repo))
from mcpfreecad.freecad import bridge_server,brep_identity
def svg_primitives(data):
 """Read native exported absolute linear paths with inherited transforms/style."""
 import math,re,xml.etree.ElementTree as ET
 from mcpfreecad.freecad import techdraw_svg_overlap as transforms
 tree=ET.fromstring(data);height=float(tree.get('height').removesuffix('mm'))
 units=float(tree.get('viewBox').split()[3])/height
 segments=[];tips=[];rectangles=[]
 inherited={'stroke':'none','stroke-width':'1','stroke-opacity':'1','opacity':'1','fill':'black','stroke-dasharray':'none'}
 stack=[(tree,transforms.IDENTITY,inherited,1.)]
 number=r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?'
 tokens=re.compile(r'[MLZmlz]|'+number)
 while stack:
  node,parent,style,parent_opacity=stack.pop();style=dict(style)
  # SVG opacity composes through groups; a child opacity=1 does not erase it.
  style['opacity']='1'
  for key in inherited:
   if key in node.attrib:style[key]=node.get(key)
  for item in node.get('style','').split(';'):
   if ':' in item:
    key,value=item.split(':',1)
    if key.strip() in inherited:style[key.strip()]=value.strip()
  effective_opacity=parent_opacity*float(style['opacity'])
  style['effective-opacity']=effective_opacity
  matrix=transforms._multiply(parent,transforms._parse_matrix(node.get('transform')))
  def sheet(x,y):
   a,b,c,d,tx,ty=matrix
   return [(a*x+c*y+tx)/units,height-(b*x+d*y+ty)/units]
  tag=node.tag.rsplit('}',1)[-1]
  if tag=='path':
   path=node.get('d','')
   if re.fullmatch(r'[MLZmlz0-9eE+.,\s-]*',path) and not re.search('[mlz]',path):
    fields=tokens.findall(path);index=0;command=None;previous=None;first=None
    while index<len(fields):
     if fields[index] in ('M','L','Z'):
      command=fields[index];index+=1
      if command=='Z':
       if previous is not None and first is not None:segments.append((previous,first,style,matrix))
       continue
     if index+1>=len(fields):break
     point=sheet(float(fields[index]),float(fields[index+1]));index+=2
     if command=='M':first=point;previous=point;command='L'
     elif command=='L':
      segments.append((previous,point,style,matrix));previous=point
    if first is not None and style['fill']!='none' and len(fields)>=10:tips.append(first)
  elif tag=='rect':
   x,y,w,h=[float(node.get(key,'0')) for key in ('x','y','width','height')]
   rectangles.append([sheet(x,y),sheet(x+w,y),sheet(x+w,y+h),sheet(x,y+h)])
  stack.extend((child,matrix,style,effective_opacity) for child in node)
 return segments,tips,rectangles,units,height


def verify_attachment_svg(data,intents):
 """Independently match native exported segments, arrow tips and frame edges."""
 import math
 segments,tips,rectangles,units,height=svg_primitives(data)
 def near(a,b):return math.dist(a,b)<.004
 def contains(a,b,point):
  length=math.dist(a,b)
  if length<1.e-6:return False
  t=sum((point[i]-a[i])*(b[i]-a[i]) for i in (0,1))/length**2
  cross=abs((point[0]-a[0])*(b[1]-a[1])-(point[1]-a[1])*(b[0]-a[0]))/length
  return -.0001<=t<=1.0001 and cross<.004
 proof=[]
 for intent in intents:
  record=intent['attachment'];arrows=record['dimension_snapshot']['line']['arrow_points_sheet_mm']
  assert all(any(near(arrow,tip) for tip in tips) for arrow in arrows),'Native diameter arrow tips absent'
  assert any(all(contains(a,b,arrow) for arrow in arrows) for a,b,_,_ in segments),'Measured diameter line absent'
  start=record['attachment']['extension_start_mm'];end=record['attachment']['point_mm']
  route=[start,end]+intent['connector_waypoints']
  assert any(near(end,tip) for tip in tips),'Connector arrow tip absent at continuation junction'
  for index,(a,b) in enumerate(zip(route,route[1:])):
   def matches(x,y):
    if near(x,a) and near(y,b):return True
    # Native arrow stem is shortened behind its separately drawn filled tip.
    # Its first endpoint must still lie on the intended ray, within arrow size.
    return (index==1 and near(y,b) and contains(a,b,x) and
      math.dist(x,a)<=record['dimension_snapshot']['arrowsize_mm'])
   found=[(style,matrix) for x,y,style,matrix in segments if matches(x,y) or matches(y,x)]
   assert found,('Exported association segment absent',a,b)
   def acceptable(style,matrix):
    scale=math.hypot(matrix[0],matrix[1])/units
    return (style['stroke'] not in ('none','#ffffff','white') and float(style['stroke-opacity'])==1. and
      style['effective-opacity']==1. and style.get('stroke-dasharray','none')=='none' and
      math.isclose(float(style['stroke-width'])*scale,record['dimension_snapshot']['line_width_mm'],abs_tol=.001))
   assert any(acceptable(style,matrix) for style,matrix in found),'Association paper line style differs'
  endpoint=intent['frame_endpoint']
  assert near(route[-1],endpoint) and abs(route[-2][1]-endpoint[1])<.001 and endpoint[0]-route[-2][0]>=3.
  assert any(any(near([(a[i]+b[i])/2 for i in (0,1)],endpoint) for a,b in zip(rect,rect[1:]+rect[:1])) for rect in rectangles),'Frame side midpoint absent'
  proof.append(dict(attachment=record['name'],native_arrow_tips=True,native_diameter_line=True,
    actual_continuation_and_connector=True,paper_line_width_and_opacity=True,frame_side_midpoint=True))
 return proof


def verify_section_hatch_svg(data,intent):
 """Check actual diagonal strokes against independent synthetic cut material."""
 import math
 segments,_,_,units,_=svg_primitives(data)
 # This fixture's independent source is a stepped cylinder with an axial bore.
 # Coordinates below come from that source contract and its sheet placement.
 x,y=intent['centre_mm'];scale=intent['scale']
 def box(a,b,c,d):return [x+scale*a,x+scale*b,y+scale*c,y+scale*d]
 material=[box(-30.,-22.,-20.,20.),box(-22.,30.,-10.,10.)]
 void=box(18.,30.,-3.4,3.4);bounds=box(-30.,30.,-20.,20.)
 width=intent['line_width_mm'];expected_angle=intent['angle_degrees']%180.
 def inside(point,rect,margin=0.):
  return rect[0]+margin<=point[0]<=rect[1]-margin and rect[2]+margin<=point[1]<=rect[3]-margin
 def intersections(a,b,rect):
  values=[0.,1.]
  for axis,positions in ((0,rect[:2]),(1,rect[2:])):
   delta=b[axis]-a[axis]
   if abs(delta)>1.e-12:
    values.extend(t for t in ((edge-a[axis])/delta for edge in positions) if 0.<t<1.)
  return values
 proof=[]
 for a,b,style,matrix in segments:
  printed_width=float(style['stroke-width'])*math.hypot(matrix[0],matrix[1])/units
  crosses_bounds=(max(a[0],b[0])>=bounds[0] and min(a[0],b[0])<=bounds[1] and
    max(a[1],b[1])>=bounds[2] and min(a[1],b[1])<=bounds[3])
  if not crosses_bounds or not math.isclose(printed_width,width,abs_tol=.001):continue
  length=math.dist(a,b)
  if length<.1:continue
  assert style['stroke'] not in ('none','white','#ffffff') and float(style['stroke-opacity'])==1. and style['effective-opacity']==1.
  assert style.get('stroke-dasharray','none')=='none'
  angle=math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))%180.
  difference=abs(angle-expected_angle);difference=min(difference,180.-difference)
  angle_error=.1+math.degrees(math.asin(min(1.,.008/length)))
  assert difference<=angle_error,('Unexpected hatch stroke direction',angle,expected_angle,angle_error)
  values=sorted(set(t for rect in material+[void] for t in intersections(a,b,rect)))
  for start,end in zip(values,values[1:]):
   t=(start+end)/2;point=[a[i]+t*(b[i]-a[i]) for i in (0,1)]
   assert any(inside(point,rect,-.004) for rect in material),('Hatch extends outside cut material',a,b)
   assert not inside(point,void,.5),('Hatch crosses bore interior',a,b)
  proof.append(dict(start_mm=a,end_mm=b,width_mm=printed_width,angle_degrees=angle))
 assert len(proof)>=10,'Insufficient independently identified cut-material hatch strokes'
 assert any(inside([(row['start_mm'][i]+row['end_mm'][i])/2 for i in (0,1)],material[0],.5) for row in proof),'Flange cut area lacks hatch proof'
 assert any(inside([(row['start_mm'][i]+row['end_mm'][i])/2 for i in (0,1)],material[1],.5) for row in proof),'Shaft cut area lacks hatch proof'
 return dict(vector_strokes=len(proof),paper_line_width_verified=True,angle_verified=True,coordinate_tolerance_mm=.004,
  synthetic_cut_material_verified=True,bore_interior_clear=True,strokes=proof)


def run():
 try:
  import Part
  doc=App.newDocument('ExistingWorkflowSolids')
  plate=doc.addObject('Part::Feature','Plate')
  shape=Part.makeBox(80,50,12,App.Vector(-40,-25,0))
  for x in (-20.,20.):shape=shape.cut(Part.makeCylinder(3.4,12,App.Vector(x,0,0)))
  plate.Shape=shape
  turned=doc.addObject('Part::Feature','Turned')
  turned.Shape=Part.makeCylinder(20,8).fuse(Part.makeCylinder(10,60)).cut(Part.makeCylinder(3.4,12,App.Vector(0,0,48))).removeSplitter()
  witness=doc.addObject('App::FeaturePython','SourceWitness')
  for obj in (plate,turned):
   witness.addProperty('Part::PropertyPartShape',obj.Name+'Shape');setattr(witness,obj.Name+'Shape',obj.Shape.copy(True,False))
   witness.addProperty('App::PropertyMatrix',obj.Name+'OwnerPlacement');setattr(witness,obj.Name+'OwnerPlacement',obj.Placement.toMatrix())
   witness.addProperty('App::PropertyMatrix',obj.Name+'ShapePlacement');setattr(witness,obj.Name+'ShapePlacement',obj.Shape.Placement.toMatrix())
  doc.recompute();path=root/'existing-sources.FCStd';doc.saveAs(str(path));App.closeDocument(doc.Name)
  doc=App.openDocument(str(path));faces={}
  for name in ('Plate','Turned'):
   found={}
   for i,face in enumerate(doc.getObject(name).Shape.Faces,1):
    surface=face.Surface
    if type(surface).__name__=='Plane':
     axis=list(face.normalAt(0,0))
     if axis[2]<-.99:found['bottom']='Face'+str(i)
     elif axis[2]>.99 and face.CenterOfMass.z>10:found['top']='Face'+str(i)
     elif axis[0]>.99:found['side']='Face'+str(i)
    elif type(surface).__name__=='Cylinder' and abs(surface.Radius-10)<1e-8:found['shaft']='Face'+str(i)
   faces[name]=found
  bridge_server._require_freecad_modules();bridge_server._bridge_state['dispatcher']=bridge_server._BridgeDispatcher()
  http=bridge_server._BridgeHTTPServer(('127.0.0.1',0),bridge_server._BridgeHandler);http.bridge_token=secrets.token_urlsafe(24)
  worker=threading.Thread(target=http.serve_forever,daemon=True)
  bridge_server._bridge_state.update(server=http,thread=worker,host='127.0.0.1',port=http.server_address[1],token=http.bridge_token);worker.start()
  (root/'bridge-ready.json').write_text(json.dumps(dict(port=http.server_address[1],token=http.bridge_token,document=doc.Name,faces=faces)))
  deadline=time.monotonic()+360
  def finish():
   done=root/'client-done.json'
   if not done.exists() and time.monotonic()<deadline:QtCore.QTimer.singleShot(100,finish);return
   status=1
   try:
    import math,xml.etree.ElementTree as ET
    from PySide import QtGui
    from mcpfreecad.freecad import techdraw_svg_overlap as svg_geometry
    lettering=[];attachment_proof=[];section_hatch_proof=None
    intents=json.loads((root/'dimension-attachment-intents.json').read_text())
    for sheet_name in ('PlateSheet','TurnedSheet'):
     exported=root/(sheet_name+'.svg')
     if not exported.exists():continue
     attachment_proof.extend(verify_attachment_svg(exported.read_bytes(),[item for item in intents if item['page']==sheet_name]))
     if sheet_name=='TurnedSheet':
      section_hatch_proof=verify_section_hatch_svg(exported.read_bytes(),json.loads((root/'section-hatch-intent.json').read_text()))
      (root/'section-hatch-svg-proof.json').write_text(json.dumps(section_hatch_proof,indent=2))
     tree=ET.fromstring(exported.read_bytes());height=float(tree.get('height').removesuffix('mm'))
     units=float(tree.get('viewBox').split()[3])/height
     stack=[(tree,svg_geometry.IDENTITY,'osifont',10.)]
     while stack:
      node,parent,family,size=stack.pop()
      matrix=svg_geometry._multiply(parent,svg_geometry._parse_matrix(node.get('transform')))
      family=node.get('font-family',family);size=float(node.get('font-size',size))
      if node.tag.rsplit('}',1)[-1]=='text':
       text=''.join(node.itertext()).strip()
       if text:
        font=QtGui.QFont(family);font.setPixelSize(round(size));font.setHintingPreference(QtGui.QFont.PreferNoHinting)
        cap=QtGui.QFontMetricsF(font).capHeight()*math.hypot(matrix[2],matrix[3])/units
        lettering.append(dict(sheet=sheet_name,text=text,cap_height_mm=cap))
        if text.startswith(('SOFTWARE TEST','Material /','Manufacturing approval','Bore nominally','Thread side /','TABLE DIAMETERS:','Tap-drill circles;')):
         assert math.isclose(cap,3.5,abs_tol=.01),(sheet_name,text,cap)
      stack.extend((child,matrix,family,size) for child in node)
    (root/'attachment-svg-proof.json').write_text(json.dumps(attachment_proof,indent=2))
    assert len(attachment_proof)==len(intents) and attachment_proof
    assert section_hatch_proof and section_hatch_proof['bore_interior_clear']
    (root/'lettering-review.json').write_text(json.dumps(lettering,indent=2))
    current=next(iter(App.listDocuments().values()))
    table=current.getObject('PlateHoleCoordinates')
    if table:
     from mcpfreecad.freecad import techdraw_hole_tables as tables
     data=tables.metadata(table);view=current.getObject(data['view']);names=[obj.Name for obj in current.PlateSheet.getAllViews()]
     probe=[]
     for note,expected in zip(table.MCPHoleLabels,data['labels']):
      probe.append(dict(name=note.Name,page_member=note.Name in names,text=list(note.Text),source_same=note.MCPHoleSourceView is view,
       state=tables._state(note),expected_state=expected['state'],text_size=float(note.TextSize),expected_size=data['font_size_mm'],
       visibility=bool(note.Visibility),owner=str(getattr(note,'Owner',None))))
     (root/'table-label-diagnostic.json').write_text(json.dumps(probe,indent=2))
    assert done.exists() and json.loads(done.read_text())['qualified']
    docs=App.listDocuments();assert len(docs)==1
    current=next(iter(docs.values()))
    checks={}
    def matrix_values(matrix):
     return [float(getattr(matrix,'A'+str(row)+str(col))) for row in range(1,5) for col in range(1,5)]
    def local_identity(shape):
     # Deep geometry copy removes equivalent OCCT identity Location chains.
     # Preserve and independently compare owner/global matrices before doing so.
     value=shape.copy(True,False);value.Placement=App.Placement()
     return brep_identity.canonical_brep(value.cleaned().exportBrepToString())
    for name in ('Plate','Turned'):
     obj=current.getObject(name);saved=getattr(current.SourceWitness,name+'Shape')
     assert matrix_values(obj.Placement.toMatrix())==matrix_values(getattr(current.SourceWitness,name+'OwnerPlacement'))
     assert matrix_values(obj.Shape.Placement.toMatrix())==matrix_values(getattr(current.SourceWitness,name+'ShapePlacement'))
     assert matrix_values(saved.Placement.toMatrix())==matrix_values(getattr(current.SourceWitness,name+'ShapePlacement'))
     a=local_identity(obj.Shape);b=local_identity(saved)
     if a!=b:
      (root/(name+'-source-canonical.brep')).write_text(a)
      (root/(name+'-witness-canonical.brep')).write_text(b)
     assert a==b,name+' source geometry changed'
     checks[name]=dict(source_native_snapshot_verified=True,owner_and_global_placement_verified=True,volume_mm3=obj.Shape.Volume,single_solid=len(obj.Shape.Solids)==1)
    changed=current.Plate.Shape.cut(Part.makeCylinder(3.41,12.,App.Vector(20.,0.,0.)))
    assert local_identity(changed)!=local_identity(current.SourceWitness.PlateShape)
    displaced=current.Turned.Shape.copy(True,False);position=displaced.Placement
    position.Base.x+=.25;displaced.Placement=position
    assert matrix_values(displaced.Placement.toMatrix())!=matrix_values(current.SourceWitness.TurnedShapePlacement)
    (root/'native-summary.json').write_text(json.dumps(dict(qualified=True,source_checks=checks,section_hatch_vector_geometry_verified=True,section_hatch_bore_void_clear=True,native_version=list(App.Version()),native_unit_schema=App.Units.getSchema()),indent=2));status=0
   except BaseException:(root/'native-error.txt').write_text(traceback.format_exc())
   http.shutdown();http.server_close();worker.join(2)
   for name in list(App.listDocuments()):App.closeDocument(name)
   os._exit(status)
  QtCore.QTimer.singleShot(100,finish)
 except BaseException:(root/'native-error.txt').write_text(traceback.format_exc());os._exit(1)
QtCore.QTimer.singleShot(0,run)
