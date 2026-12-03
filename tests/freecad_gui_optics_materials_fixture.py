"""Private native proof of independent optical models on compound solids.

Run with MCPFREECAD_OPTICAL_MATERIALS_DIR and MCPFREECAD_OPTICAL_MATERIALS_REPO
inside an isolated FreeCAD GUI whose target has the classic OpticsWorkbench.
"""
import json
import math
import os
from pathlib import Path
import sys
import traceback

import FreeCAD as App
import FreeCADGui as Gui
from PySide import QtCore

ROOT=Path(os.environ['MCPFREECAD_OPTICAL_MATERIALS_DIR']).resolve()
sys.path.insert(0,str(Path(os.environ['MCPFREECAD_OPTICAL_MATERIALS_REPO']).resolve()))
from mcpfreecad.freecad import optics


def run():
    try:
        import Part
        doc=App.newDocument('IndependentOpticalMaterials')
        group=doc.addObject('App::Part','Assembly');group.Placement.Base=App.Vector(100.,0.,0.)
        source=doc.addObject('Part::Feature','Compound')
        def compound(width=5.):
            return Part.makeCompound([Part.makeBox(5.,20.,20.,App.Vector(0.,-10.,-10.)),
                Part.makeBox(width,20.,20.,App.Vector(20.,-10.,-10.))])
        source.Shape=compound();source.Placement.Base=App.Vector(10.,0.,0.);group.addObject(source)
        doc.recompute();volume=source.Shape.Volume
        def call(command,**params):
            result=optics.execute(command,params,App,Gui,None if command=='list_optics_materials' else doc)
            with (ROOT/'material-native-calls.jsonl').open('a') as out:
                out.write(json.dumps(dict(command=command,result=result))+'\n')
            return result
        catalog=call('list_optics_materials',wavelength_nm=580.)
        by_name={row['name']:row for row in catalog['materials']}
        assert {'Quartz','NBK7/Window glass'}<=set(by_name)
        inspected=call('get_optics_solid_geometry',object_name=source.Name)
        assert inspected['total_solids']==2
        assert math.dist(inspected['solids'][0]['center_of_mass_world_mm'],[112.5,0.,0.])<1.e-8
        assert math.dist(inspected['solids'][1]['center_of_mass_world_mm'],[132.5,0.,0.])<1.e-8
        def ref(row):return {key:row[key] for key in ('object_name','solid_name','reference_token')}
        first=call('create_optics_element',kind='lens',base_names=[source.Name],name='QuartzSolid',
            solid_references=[ref(inspected['solids'][0])],material_name='Quartz',
            material_source='Fixture glass requirement A')['object']['name']
        second=call('create_optics_element',kind='lens',base_names=[source.Name],name='ConstantSolid',
            solid_references=[ref(inspected['solids'][1])],refraction_index=1.49,
            material_source='Fixture lens requirement B')['object']['name']
        first_obj=doc.getObject(first);second_obj=doc.getObject(second)
        assert math.isclose(first_obj.Base[0].Shape.BoundBox.XMin,110.,abs_tol=1.e-8)
        assert math.isclose(second_obj.Base[0].Shape.BoundBox.XMin,130.,abs_tol=1.e-8)
        assert source.Shape.Volume==volume
        detector_source=doc.addObject('Part::Box','DetectorPlane')
        detector_source.Length=1.;detector_source.Width=40.;detector_source.Height=20.
        detector_source.Placement.Base=App.Vector(150.,-20.,-10.);doc.recompute()
        detector=call('create_optics_element',kind='absorber',base_names=[detector_source.Name],name='Detector')['object']['name']
        ray=call('create_optics_ray',name='MaterialRay',position_mm=[90.,0.,0.],direction=[1.,.1,0.])['object']['name']
        call('trace_optics_rays',ray_names=[ray])
        hits=call('get_optics_hits',element_name=detector)
        assert hits['results_current'] and hits['total_hits']==1
        theta=math.atan(.1)
        expected_y=5.+5.*math.tan(math.asin(math.sin(theta)/first_obj.RefractionIndex))+5.*math.tan(math.asin(math.sin(theta)/1.49))
        assert math.dist(hits['hits'][0]['point_mm'],[150.,expected_y,0.])<1.e-5,(hits,expected_y)
        original_first=list(first_obj.Sellmeier)
        call('set_optics_material',element_name=second,material_name='NBK7/Window glass',
            specification_source='Revised fixture glass requirement B')
        assert list(first_obj.Sellmeier)==original_first and str(first_obj.Material)=='Quartz'
        assert str(second_obj.Material)=='NBK7/Window glass'
        assert not call('get_optics_hits',element_name=detector)['results_current']
        call('trace_optics_rays',ray_names=[ray])
        assert call('get_optics_hits',element_name=detector)['results_current']
        group.Placement.Base=App.Vector(200.,0.,0.)
        detector_source.Placement.Base=App.Vector(250.,-20.,-10.)
        doc.getObject(ray).Placement.Base=App.Vector(190.,0.,0.);doc.recompute()
        assert not call('get_optics_hits',element_name=detector)['results_current']
        call('trace_optics_rays',ray_names=[ray])
        assert math.isclose(first_obj.Base[0].Shape.BoundBox.XMin,210.,abs_tol=1.e-8)
        assert math.isclose(second_obj.Base[0].Shape.BoundBox.XMin,230.,abs_tol=1.e-8)
        assert call('get_optics_hits',element_name=detector)['results_current']
        path=ROOT/'independent-materials.FCStd';doc.saveAs(str(path));name=doc.Name
        App.closeDocument(name);doc=App.openDocument(str(path))
        source=doc.Compound
        call('trace_optics_rays',ray_names=[ray])
        listing=call('list_optics_objects')
        rows={obj['name']:obj for obj in listing['objects']}
        assert rows[first]['optical_material']['material_definition_current']
        assert rows[second]['optical_material']['material_definition_current']
        assert rows[first]['solid_bindings_current'] and rows[second]['solid_bindings_current']
        source.Shape=compound(7.);doc.recompute()
        assert not call('get_optics_hits',element_name=detector)['results_current']
        try:call('trace_optics_rays',ray_names=[ray])
        except ValueError:pass
        else:raise AssertionError('Changed solid geometry was traced under a stale material binding')
        fresh=call('get_optics_solid_geometry',object_name=source.Name)
        call('set_optics_material',element_name=second,material_name='NBK7/Window glass',
            specification_source='Retain glass B on explicitly reinspected revised second solid',
            solid_references=[ref(fresh['solids'][1])])
        call('trace_optics_rays',ray_names=[ray])
        assert call('get_optics_hits',element_name=detector)['results_current']
        assert len([obj for obj in doc.Objects if getattr(obj,'MCPOpticsManagedSolid',False)])==2
        main_name=doc.Name
        doc=App.newDocument('FreshCurvedMaterialSnapshots')
        source=doc.addObject('Part::Feature','CurvedCompound')
        lens=Part.makeSphere(12.,App.Vector(-8.,0.,0.)).common(Part.makeSphere(12.,App.Vector(8.,0.,0.)))
        offset_lens=lens.copy(True,False);offset_lens.translate(App.Vector(30.123456789,0.,0.))
        source.Shape=Part.makeCompound([lens,offset_lens]);doc.recompute()
        selected=call('get_optics_solid_geometry',object_name=source.Name)['solids']
        curved=[]
        for index,row in enumerate(selected):
            name=call('create_optics_element',kind='lens',base_names=[source.Name],
                name='CurvedLens'+str(index+1),refraction_index=1.5+.1*index,
                solid_references=[ref(row)],material_source='Independent fresh curved-lens requirement')['object']['name']
            curved.append(name)
        source.Shape.tessellate(.1)
        assert all(obj.get('solid_bindings_current',True) for obj in call('list_optics_objects')['objects'])
        path=ROOT/'fresh-curved-materials.FCStd';doc.saveAs(str(path));name=doc.Name
        App.closeDocument(name);doc=App.openDocument(str(path))
        current=call('list_optics_objects')['objects']
        assert all(obj.get('solid_bindings_current',True) for obj in current)
        first_binder=doc.getObject(curved[0]).Base[0]
        first_binder.MCPSolidSnapshots=[Part.makeBox(1.,1.,1.)]
        current={obj['name']:obj for obj in call('list_optics_objects')['objects']}
        assert not current[curved[0]]['solid_bindings_current'] and current[curved[1]]['solid_bindings_current']
        (ROOT/'material-summary.json').write_text(json.dumps(dict(qualified=True,
            distinct_compound_solid_models=True,installed_catalog_models=True,
            constant_index_and_real_sellmeier=True,material_change_retires_hits=True,
            other_solid_material_preserved=True,world_placement_of_nested_parts=True,
            rigid_move_refresh=True,source_geometry_preserved_on_assignment=True,
            saved_reopen=True,geometry_change_refused=True,explicit_reinspection_rebind=True,
            unused_owned_binder_cleanup=True,fresh_curved_boolean_saved_reopen=True,
            tessellation_preserves_bindings=True,native_snapshot_tamper_refused=True),indent=2))
        App.closeDocument(doc.Name);App.closeDocument(main_name);os._exit(0)
    except BaseException:
        (ROOT/'material-error.txt').write_text(traceback.format_exc());os._exit(1)


QtCore.QTimer.singleShot(0,run)
