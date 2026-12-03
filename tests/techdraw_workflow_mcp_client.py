"""Exercise the synthetic plate/turned drawing contract through serialized MCP.

Called by run_techdraw_workflow_fixture.py against the fixture's private bridge.
All drawing mutations use typed tools. Known standards/presentation limits remain
explicit in the output and require separate visual/engineering review.
"""
import asyncio,base64,hashlib,json,math,os,sys,traceback
from pathlib import Path
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_WORKFLOW_FIXTURE_REPO']).resolve()))
from mcp import Client
from mcpfreecad.app.server import _build_fastmcp_server
from mcpfreecad.config.schema import Config
root=Path(sys.argv[1]).resolve();ready=json.loads((root/'bridge-ready.json').read_text())
config=Config();config.stdio.library_root=str(root/'library');config.bridge.host='127.0.0.1';config.bridge.port=ready['port'];config.bridge.token=ready['token'];config.bridge.timeout_seconds=30
server,_=_build_fastmcp_server(config)
def ref(row):return {key:row[key] for key in ('name','reference_token')}
def midpoint(row):return [sum(point[i] for point in row['vertices_mm'])/2 for i in (0,1)]
def line(rows,length,axis=None,positive=None):
 candidates=[row for row in rows if row.get('curve')=='Line' and abs(row['length_mm']-length)<1e-6]
 if axis is not None:candidates=[row for row in candidates if abs(row['vertices_mm'][1][axis]-row['vertices_mm'][0][axis])>length-.001]
 if positive is not None:candidates=[row for row in candidates if midpoint(row)[positive[0]]*positive[1]>0]
 assert candidates,(length,axis,positive,rows)
 return candidates[0]
async def run():
 async with Client(server) as client:
  document=ready['document'];page='PlateSheet';dimensions={};specs=[];leaders=[];threads=[];endviews=[];attachments=[];attachment_intents=[]
  async def call(command,**params):
   args=dict(params)
   if command not in ('list_documents','list_techdraw_presets','list_techdraw_templates','open_document','close_document'):args.setdefault('document_name',document)
   if command.startswith(('create_techdraw_','get_techdraw_','update_techdraw_','set_techdraw_','render_techdraw_','export_techdraw_','check_techdraw_')) and command not in ('create_techdraw_page',):args.setdefault('page_name',page)
   (root/'last-call.json').write_text(json.dumps(dict(command=command,args=args)))
   result=await client.call_tool(command,args)
   with (root/'calls.jsonl').open('a') as out:out.write(json.dumps(dict(command=command,result=result.structured_content))+'\n')
   return result
  async def value(command,**params):
   result=await call(command,**params)
   assert not result.is_error,(command,result.content)
   if result.structured_content is not None:return result.structured_content
   return json.loads(result.content[0].text)
  async def geom(view,kind='edges'):return (await value('get_techdraw_view_geometry',view_name=view,kind=kind,limit=256))['geometry']
  async def dimension(name,view,row,kind,x,y,role='controlling',precision=1):
   result=await value('create_techdraw_dimension',view_name=view,name=name,references=[ref(v) for v in row] if isinstance(row,list) else [ref(row)],dimension_type=kind,x_mm=x,y_mm=y,dimension_role=role,precision=precision,font_size_mm=3.5)
   unit='deg' if kind.startswith('Angle') else 'mm'
   assert result['dimension']['requested_presentation_unit']==unit
   assert result['dimension']['native_unit_context']['degree_compatible' if unit=='deg' else 'mm_compatible'] is True
   assert result['dimension']['native_formatted_value']['available'] and result['dimension']['native_formatted_value']['text'].strip()
   dimensions[name]=dict(page=page,value=result['dimension']['value'],role=role,raw_unit=unit)
   expected={'PlateLength':80.,'PlateHeight':50.,'PlateThickness':12.,'PlateReferenceLength':80.,'PlateNominalCorner':90.,'TurnedOverallLength':60.,'FlangeThickness':8.,'ShaftDiameter':20.,'FlangeDiameter':40.,'AxialDrillDepth':12.}[name]
   assert math.isclose(result['dimension']['value'],expected,abs_tol=1e-6),(name,result)
   return result
  async def leader(name,view,row,anchor,target,points):
   result=await value('create_techdraw_leader',name=name,view_name=view,reference=ref(row),anchor_mm=anchor,target_name=target,waypoints_mm=points)
   leaders.append(dict(page=page,name=result['leader']['name']))
   return result
  assert document in (await value('list_documents'))['documents']
  await value('get_document_tree',include_properties=False)
  for name in ('Plate','Turned'):
   inspected=await value('get_object_topology',object_name=name,summary_only=True)
   assert inspected['shape_valid'] and inspected['single_solid'],inspected
   (root/(name+'-topology.json')).write_text(json.dumps(inspected,indent=2))
  catalog=await value('list_techdraw_presets');await value('list_techdraw_templates')
  await value('create_techdraw_page',name=page,preset='iso-a3-landscape',scale=2.,editable_texts={'title':'Plate workflow test'})
  for name,preset,x,y in [('PlateTop','top',110.,145.),('PlateFront','front',110.,235.)]:
   await value('create_techdraw_view',name=name,source_names=['Plate'],view_preset=preset,x_mm=x,y_mm=y,line_width_mm=.5)
  top=await geom('PlateTop');front=await geom('PlateFront')
  width=line(top,80.,axis=0,positive=(1,-1));height=line(top,50.,axis=1,positive=(0,1))
  await dimension('PlateLength','PlateTop',width,'DistanceX',0.,-72.)
  await dimension('PlateHeight','PlateTop',height,'DistanceY',95.,0.)
  await dimension('PlateThickness','PlateFront',line(front,12.,axis=1,positive=(0,1)),'DistanceY',95.,0.)
  await dimension('PlateReferenceLength','PlateFront',line(front,80.,axis=0,positive=(1,-1)),'DistanceX',0.,-30.,role='auxiliary')
  await dimension('PlateNominalCorner','PlateTop',[width,height],'Angle',60.,-30.,role='theoretically_exact',precision=0)
  bottom=line(front,80.,axis=0,positive=(1,-1));side=line(front,12.,axis=1,positive=(0,1))
  await value('create_techdraw_datum',name='PlateDatumA',view_name='PlateFront',source_name='Plate',face_name=ready['faces']['Plate']['bottom'],reference=ref(bottom),datum_identifier='A',anchor_mm=midpoint(bottom),specification_source='Software test intent: bottom mounting plane datum',x_mm=55.,y_mm=205.)
  specs.append(dict(page=page,name='PlateDatumA'))
  topedge=line(front,80.,axis=0,positive=(1,1))
  flat=await value('create_techdraw_geometric_tolerance',name='PlateFlatness',view_name='PlateFront',source_name='Plate',face_name=ready['faces']['Plate']['top'],reference=ref(topedge),characteristic='flatness',tolerance_mm=.02,zone_shape='parallel_planes',specification_source='Software test approved top flatness: edge-on integral-surface outline',x_mm=250.,y_mm=265.)
  specs.append(dict(page=page,name='PlateFlatness'))
  assert not (await value('get_techdraw_specification',symbol_name='PlateFlatness'))['valid']
  flat_leader=await leader('PlateFlatnessLeader','PlateFront',topedge,midpoint(topedge),'PlateFlatness',[[210.,265.],flat['specification']['layout']['leader_attachment_mm']])
  flat_leader_name=flat_leader['leader']['name']
  await value('set_objects_visibility',object_names=[flat_leader_name],visible=False)
  assert not (await value('get_techdraw_leader',leader_name=flat_leader_name))['valid']
  assert not (await value('get_techdraw_specification',symbol_name='PlateFlatness'))['valid']
  await value('set_objects_visibility',object_names=[flat_leader_name],visible=True)
  assert (await value('get_techdraw_leader',leader_name=flat_leader_name))['valid']
  assert (await value('get_techdraw_specification',symbol_name='PlateFlatness'))['valid']
  perp=await value('create_techdraw_geometric_tolerance',name='PlateOrientation',view_name='PlateFront',source_name='Plate',face_name=ready['faces']['Plate']['side'],reference=ref(side),characteristic='perpendicularity',tolerance_mm=.03,zone_shape='parallel_planes',datum_names=['PlateDatumA'],specification_source='Software test approved side orientation to mounting plane',x_mm=275.,y_mm=235.)
  specs.append(dict(page=page,name='PlateOrientation'))
  await leader('PlateOrientationLeader','PlateFront',side,[midpoint(side)[0],4.],'PlateOrientation',[[210.,255.],[245.,255.],perp['specification']['layout']['leader_attachment_mm']])
  circles=sorted([row for row in top if row.get('curve')=='Circle' and abs(row['radius_mm']-3.4)<1e-6],key=lambda row:row['center_mm'][0]);assert len(circles)==2
  await value('create_techdraw_thread_callout',name='PlateThreads',view_name='PlateTop',references=[ref(row) for row in circles],designation='M8',pitch_mm=1.25,tolerance_class='6H',thread_kind='internal',handedness='right',circle_role='tap_drill',extent='through',entry_face='Top plane',specification_source='Software test approved two through M8x1.25-6H requirements',x_mm=265.,y_mm=100.)
  threads.append(dict(page=page,name='PlateThreads'))
  circle=circles[-1]
  await leader('PlateThreadLeader','PlateTop',circle,[circle['center_mm'][0],circle['center_mm'][1]-3.4],'PlateThreads',[[145.,85.],[230.,85.],[240.,105.]])
  await value('create_techdraw_thread_endview',annotation_name='PlateThreads',crest_diameter_mm=6.8,root_diameter_mm=8.,specification_source='Software test approved conventional crest/root diameters')
  endviews.append(dict(page=page,name='PlateThreads'))
  await value('create_techdraw_detail_view',name='PlateDetail',base_view_name='PlateTop',anchor_point_mm=[-20.,0.,0.],radius_mm=8.,scale=3.,x_mm=340.,y_mm=235.)
  await value('create_techdraw_annotation',name='PlateDetailCaption',text='DETAIL 1: scale 3:1\nRoot arcs in primary end view',x_mm=310.,y_mm=205.)
  vertices=await geom('PlateTop','vertices');origin=min(vertices,key=lambda row:sum(row['point_mm'][:2]))
  await value('create_techdraw_hole_table',name='PlateHoleCoordinates',view_name='PlateTop',origin_reference=ref(origin),holes=[dict(reference=ref(row),identifier='H'+str(i),label_offset_mm=[-18.,14.]) for i,row in enumerate(circles,1)],coordinate_axes='view_x_right_y_up',origin_description='O is lower-left plate corner viewed from top',specification_source='Software test approved hole coordinate system',x_mm=310.,y_mm=165.,precision=1)
  await value('create_techdraw_annotation',name='PlateTableMeaning',text='TABLE DIAMETERS: CAD REPRESENTATION\nTap-drill circles; finished threads M8x1,25-6H.',x_mm=310.,y_mm=129.,font_size_mm=3.5)
  await value('create_techdraw_annotation',name='PlateIntent',text='SOFTWARE TEST REQUIREMENTS\nMaterial / finish unresolved.\nManufacturing approval pending.',x_mm=120.,y_mm=42.)
  page='TurnedSheet'
  await value('create_techdraw_page',name=page,preset='iso-a3-landscape',scale=2.,editable_texts={'title':'Turned workflow test'})
  await value('create_techdraw_view',name='TurnedFront',source_names=['Turned'],view_preset='front',x_mm=95.,y_mm=205.,line_width_mm=.5)
  await value('create_techdraw_view',name='TurnedTop',source_names=['Turned'],view_preset='top',x_mm=95.,y_mm=85.,line_width_mm=.5)
  assert 'Diagonal4' in catalog['section_hatch_patterns']['pat_patterns']
  await value('create_techdraw_section_view',name='TurnedSection',base_view_name='TurnedTop',section_normal=[0.,1.,0.],section_origin=[0.,0.,30.],symbol='B',x_mm=250.,y_mm=205.,cut_surface_display='pat_hatch',hatch_pattern='Diagonal4',hatch_scale=1.,hatch_rotation_deg=0.,hatch_line_width_mm=.25,hatch_color=[0.,0.,0.])
  await value('update_techdraw_view',view_name='TurnedSection',line_width_mm=.5)
  hatch_intent=dict(centre_mm=[250.,205.],scale=2.,line_width_mm=.25,angle_degrees=45.,pattern='Diagonal4',rotation_deg=0.)
  (root/'section-hatch-intent.json').write_text(json.dumps(hatch_intent,indent=2))
  await value('create_techdraw_annotation',name='TurnedSectionCaption',text='SECTION B-B',x_mm=225.,y_mm=260.)
  front=await geom('TurnedFront');top=await geom('TurnedTop');section=await geom('TurnedSection')
  (root/'turned-geometry.json').write_text(json.dumps(dict(front=front,top=top,section=section),indent=2))
  # Overall length uses actual projected end vertices, not a sum of guessed edges.
  vertices=await geom('TurnedFront','vertices');low=min(vertices,key=lambda row:row['point_mm'][1]);high=max(vertices,key=lambda row:row['point_mm'][1])
  await dimension('TurnedOverallLength','TurnedFront',[low,high],'DistanceY',-65.,0.)
  await dimension('FlangeThickness','TurnedFront',line(front,8.,axis=1),'DistanceY',65.,-52.)
  shaft=next(row for row in top if row.get('curve')=='Circle' and abs(row['radius_mm']-10.)<1e-6)
  flange=next(row for row in top if row.get('curve')=='Circle' and abs(row['radius_mm']-20.)<1e-6)
  bore=next(row for row in top if row.get('curve')=='Circle' and abs(row['radius_mm']-3.4)<1e-6)
  await dimension('ShaftDiameter','TurnedTop',shaft,'Diameter',45.,30.)
  await dimension('FlangeDiameter','TurnedTop',flange,'Diameter',-45.,-35.)
  depth=line(section,12.)
  await dimension('AxialDrillDepth','TurnedSection',depth,'Distance',0.,28.)
  await value('create_techdraw_thread_callout',name='AxialThread',view_name='TurnedTop',references=[ref(bore)],designation='M8',pitch_mm=1.25,tolerance_class='6H',thread_kind='internal',handedness='right',circle_role='tap_drill',extent='blind',thread_depth_mm=8.,depth_dimension_name='AxialDrillDepth',entry_face='Upper shaft end',specification_source='Software test approved M8 thread8 deep in axial12-deep bore',x_mm=205.,y_mm=85.)
  threads.append(dict(page=page,name='AxialThread'))
  await leader('AxialThreadLeader','TurnedTop',bore,[3.4,0.],'AxialThread',[[145.,95.],[175.,95.]])
  refusal=await call('create_techdraw_thread_endview',annotation_name='AxialThread',crest_diameter_mm=6.8,root_diameter_mm=8.,specification_source='Software test approved root diameter, expected concentric-contour refusal')
  assert refusal.is_error, 'Concentric turned end view unexpectedly accepted'
  bottom=min((row for row in front if abs(row.get('length_mm',0)-40.)<1e-6 and len(row.get('vertices_mm',[]))==2 and abs(row['vertices_mm'][1][1]-row['vertices_mm'][0][1])<1e-8),key=lambda row:midpoint(row)[1])
  await value('create_techdraw_datum',name='TurnedDatumA',view_name='TurnedFront',source_name='Turned',face_name=ready['faces']['Turned']['bottom'],reference=ref(bottom),datum_identifier='A',anchor_mm=[-18.,midpoint(bottom)[1]],specification_source='Software test bottom flange mounting-plane datum',x_mm=35.,y_mm=135.)
  specs.append(dict(page=page,name='TurnedDatumA'))
  axis=await value('create_techdraw_geometric_tolerance',name='ShaftAxisOrientation',view_name='TurnedTop',source_name='Turned',face_name=ready['faces']['Turned']['shaft'],reference=ref(shaft),characteristic='perpendicularity',feature_scope='axis',tolerance_mm=.03,zone_shape='cylindrical',datum_names=['TurnedDatumA'],size_dimension_name='ShaftDiameter',specification_source='Software test shaft axis orientation to flange mounting plane',x_mm=205.,y_mm=125.)
  specs.append(dict(page=page,name='ShaftAxisOrientation'))
  missing=await value('get_techdraw_specification',symbol_name='ShaftAxisOrientation')
  assert not missing['valid'] and not missing['specification']['size_dimension_attachment']['verified']
  assert any(f['check']=='derived_feature_size_attachment_missing_or_invalid' for f in missing['findings'])
  refusal=await call('create_techdraw_leader',name='RejectedOutlineAxisLeader',view_name='TurnedTop',reference=ref(shaft),anchor_mm=[0.,10.],target_name='ShaftAxisOrientation',waypoints_mm=[[160.,140.],[180.,140.],axis['specification']['layout']['leader_attachment_mm']])
  assert refusal.is_error, 'Derived-axis frame accepted a generic outline arrow'
  inspected=await value('get_techdraw_dimension_attachment_geometry',dimension_name='ShaftDiameter')
  ray=min(inspected['continuation_rays'],key=lambda item:item['direction'][0])
  point=[ray['origin_mm'][i]+35.*ray['direction'][i] for i in (0,1)]
  endpoint=axis['specification']['layout']['leader_attachment_mm']
  waypoints=[[55.,140.],[endpoint[0]-8.,endpoint[1]],endpoint]
  created=await value('create_techdraw_dimension_attachment',name='ShaftSizeAssociation',dimension_name='ShaftDiameter',reference_token=inspected['reference_token'],target_name='ShaftAxisOrientation',attachment_mm=point,waypoints_mm=waypoints)
  assert created['valid'] and created['attachment']['measured_diameter_line_association_verified']
  attachments.append(dict(page=page,name=created['attachment']['name']))
  attachment_intents.append(dict(page=page,attachment=created['attachment'],frame_endpoint=endpoint,connector_waypoints=waypoints))
  assert (await value('get_techdraw_specification',symbol_name='ShaftAxisOrientation'))['valid']
  await value('update_techdraw_dimension',dimension_name='ShaftDiameter',x_mm=46.)
  assert not (await value('get_techdraw_dimension_attachment',attachment_name=attachments[-1]['name']))['valid']
  assert not (await value('get_techdraw_specification',symbol_name='ShaftAxisOrientation'))['valid']
  refusal=await call('create_techdraw_dimension_attachment',name='RejectedStaleSizeAssociation',dimension_name='ShaftDiameter',reference_token=inspected['reference_token'],target_name='ShaftAxisOrientation',attachment_mm=point,waypoints_mm=waypoints)
  assert refusal.is_error, 'Stale measured-diameter token accepted'
  await value('update_techdraw_dimension',dimension_name='ShaftDiameter',x_mm=45.,y_mm=30.)
  assert (await value('get_techdraw_dimension_attachment',attachment_name=attachments[-1]['name']))['valid']
  await value('create_techdraw_annotation',name='TurnedIntent',text='SOFTWARE TEST REQUIREMENTS\nBore nominally concentric.\nThread side / runout unsupported.\nMaterial / finish / approval pending.',x_mm=260.,y_mm=150.)
  for page in ('PlateSheet','TurnedSheet'):
   await value('set_techdraw_view_frames',enabled=False)
   report=await value('check_techdraw_conformance',check_rendered_text=True)
   (root/(page+'-before-review.json')).write_text(json.dumps(report,indent=2))
  saved=root/'workflow-drawings.FCStd';await value('save_document',path=str(saved))
  await value('close_document',name=document);document=(await value('open_document',path=str(saved)))['document']
  for item in dimensions:
   row=dimensions[item];page=row['page'];read=await value('get_techdraw_dimension',dimension_name=item)
   assert math.isclose(read['dimension']['value'],row['value'],abs_tol=1e-6)
   assert read['dimension']['dimension_role']==row['role']
   assert read['dimension']['raw_value_unit']==read['dimension']['requested_presentation_unit']==row['raw_unit']
   assert read['dimension']['native_unit_context']['degree_compatible' if row['raw_unit']=='deg' else 'mm_compatible'] is True
   assert read['dimension']['native_formatted_value']['available'] and read['dimension']['native_formatted_value']['text'].strip()
  for rows,command,key in [(specs,'get_techdraw_specification','symbol_name'),(leaders,'get_techdraw_leader','leader_name'),(threads,'get_techdraw_thread_callout','annotation_name'),(endviews,'get_techdraw_thread_endview','annotation_name'),(attachments,'get_techdraw_dimension_attachment','attachment_name')]:
   for row in rows:
    page=row['page'];checked=await value(command,**{key:row['name']});assert checked['valid'],checked
  page='TurnedSheet'
  section=next(view for view in (await value('get_techdraw_page'))['views'] if view['name']=='TurnedSection')
  hatch=section['section_hatching']
  assert section['line_width_mm']==.5
  assert hatch['cut_surface_display']=='pat_hatch' and hatch['native_hatch_configured'] and hatch['resource']['available']
  assert hatch['hatch_pattern']=='Diagonal4' and hatch['hatch_scale']==1. and hatch['hatch_rotation_deg']==0.
  assert hatch['hatch_line_width_mm']==.25 and hatch['hatch_color'][:3]==[0.,0.,0.]
  assert not hatch['rendered_hatch_verified']
  (root/'section-hatch-readback.json').write_text(json.dumps(hatch,indent=2))
  page='PlateSheet';table=await value('get_techdraw_hole_table',table_name='PlateHoleCoordinates')
  if table['valid']:assert [(row['x_mm'],row['y_mm'],row['diameter_mm']) for row in table['table']['rows']]==[(20.,25.,6.8),(60.,25.,6.8)],table
  for page in ('PlateSheet','TurnedSheet'):
   report=await value('check_techdraw_conformance',check_rendered_text=True)
   (root/(page+'-after-review.json')).write_text(json.dumps(report,indent=2))
   assert report['error_count']==0,report
   assert report['standard_review']['native_unit_review_complete'],report['standard_review']
   assert not any(row['status']=='conflict' for row in report['standard_review']['native_unit_review'])
   assert report['rendered_text']['coverage_complete'] and report['rendered_text']['line_geometry']['coverage_complete'],report['rendered_text']
   for format in ('svg','pdf'):
    exported=await value('export_techdraw_drawing',format=format);data=base64.b64decode(exported['data_base64'])
    assert hashlib.sha256(data).hexdigest()==exported['sha256'];(root/(page+'.'+format)).write_bytes(data)
   image=await call('render_techdraw_page',width=2100,height=1485)
   block,=[item for item in image.content if item.type=='image'];data=base64.b64decode(block.data)
   assert hashlib.sha256(data).hexdigest()==image.structured_content['sha256'];(root/(page+'.png')).write_bytes(data)
  assert table['valid'],table
  (root/'dimension-attachment-intents.json').write_text(json.dumps(attachment_intents,indent=2))
  # A separate unsaved capability probe uses an explicit installed template,
  # preserving the absence of an adapter drawing profile. The two delivered
  # sheets were already saved, reopened and exported above.
  page='CustomProfileProbe'
  template=next(item['template'] for item in catalog['page_presets'] if item['id']=='iso-a3-landscape' and item['available'])
  custom=await value('create_techdraw_page',name=page,template=template,scale=2.,editable_texts={'title':'Custom profile API probe'})
  assert custom['drawing_profile'] is None
  for name,preset,x,y in [('CustomTop','top',110.,145.),('CustomFront','front',110.,235.)]:
   await value('create_techdraw_view',name=name,source_names=['Plate'],view_preset=preset,x_mm=x,y_mm=y,line_width_mm=.5)
  probe_top=await geom('CustomTop');probe_front=await geom('CustomFront')
  probe_circles=sorted([row for row in probe_top if row.get('curve')=='Circle' and abs(row['radius_mm']-3.4)<1e-6],key=lambda row:row['center_mm'][0])
  await value('create_techdraw_hole_callout',name='CustomHole',view_name='CustomTop',references=[ref(probe_circles[0])],termination='through',specification_source='Synthetic custom-template API geometry probe',x_mm=-65.,y_mm=-60.)
  await value('create_techdraw_thread_callout',name='CustomThread',view_name='CustomTop',references=[ref(probe_circles[1])],designation='M8',pitch_mm=1.25,tolerance_class='6H',thread_kind='internal',handedness='right',circle_role='tap_drill',extent='through',entry_face='Top plane',specification_source='Synthetic custom-template finished-thread API probe',x_mm=260.,y_mm=100.)
  probe_vertices=await geom('CustomTop','vertices');probe_origin=min(probe_vertices,key=lambda row:sum(row['point_mm'][:2]))
  await value('create_techdraw_hole_table',name='CustomCoordinates',view_name='CustomTop',origin_reference=ref(probe_origin),holes=[dict(reference=ref(row),identifier='C'+str(i),label_offset_mm=[-18.,14.]) for i,row in enumerate(probe_circles,1)],coordinate_axes='view_x_right_y_up',origin_description='O is selected lower-left model corner',specification_source='Synthetic custom-template coordinate API probe',x_mm=310.,y_mm=165.)
  probe_edge=line(probe_front,80.,axis=0,positive=(1,1))
  custom_frame=await value('create_techdraw_geometric_tolerance',name='CustomFlatness',view_name='CustomFront',source_name='Plate',face_name=ready['faces']['Plate']['top'],reference=ref(probe_edge),characteristic='flatness',tolerance_mm=.02,zone_shape='parallel_planes',specification_source='Synthetic explicit DIN/ISO frame on an unknown-profile page',x_mm=250.,y_mm=265.)
  assert custom_frame['specification']['semantic_specification']['decimal_marker']==','
  await value('create_techdraw_leader',name='CustomFlatnessLeader',view_name='CustomFront',reference=ref(probe_edge),anchor_mm=midpoint(probe_edge),target_name='CustomFlatness',waypoints_mm=[[210.,265.],custom_frame['specification']['layout']['leader_attachment_mm']])
  custom_hole=await value('get_techdraw_hole_callout',dimension_name='CustomHole')
  assert custom_hole['valid'] and custom_hole['dimension']['native_unit_context']['mm_compatible']
  assert custom_hole['dimension']['requested_presentation_unit']=='mm'
  assert (await value('get_techdraw_thread_callout',annotation_name='CustomThread'))['valid']
  assert (await value('get_techdraw_hole_table',table_name='CustomCoordinates'))['valid']
  assert (await value('get_techdraw_specification',symbol_name='CustomFlatness'))['valid']
  await value('set_techdraw_view_frames',enabled=False)
  assert (await value('get_techdraw_page'))['drawing_profile'] is None
  (root/'client-summary.json').write_text(json.dumps(dict(qualified=True,typed_serialized_mcp=True,saved_reopened=True,dimensions=dimensions,semantic_specs=specs,leaders=leaders,threads=threads,endviews=endviews,dimension_attachments=attachments,
   native_unit_context_verified_before_and_after_reopen=True,section_hatch_configuration_preserved_after_reopen=True,missing_surface_leader_detected=True,hidden_surface_leader_retired=True,surface_leader_visibility_restored=True,missing_attachment_detected=True,outline_axis_arrow_refused=True,stale_size_token_refused=True,moved_size_attachment_retired=True,
   custom_template_unknown_profile_factories_checked=True,custom_probe_is_saved_deliverable=False,
   standards_conformance_certified=False,manufacturing_approval=False,
   presentation_limits=['Native measured decimal marker depends on target locale; DIN comma presentation remains incomplete when exported labels use dots'],
   unsupported_thread_scope=['Concentric turned endview convention','Thread side view and runout representation'],
   additional_visual_review_limits=['Native section configuration requires separate exported-vector and visual proof','Table diameters describe CAD tap-drill representation; finished thread is specified separately']),indent=2))
  (root/'client-done.json').write_text(json.dumps(dict(qualified=True)))
try:asyncio.run(run())
except BaseException:
 (root/'client-error.txt').write_text(traceback.format_exc());(root/'client-done.json').write_text(json.dumps(dict(qualified=False)));raise
