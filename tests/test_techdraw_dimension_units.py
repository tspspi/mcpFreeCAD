"""Factories must not silently print scaled inches on raw-mm drawing APIs."""
from types import SimpleNamespace
import math

import pytest
from mcpfreecad.freecad import techdraw_dimensions as dims, techdraw_hole_callouts as holes
from test_techdraw_native_units import NativeUnits


class Units(NativeUnits):
    preferred=('25.40 mm',1.,'mm')
    def Unit(self,name):return name
    def Quantity(self,value,unit=None):
        if unit is None:return super().Quantity(value)
        return SimpleNamespace(Value=value,Unit='angle' if unit=='deg' else 'length',
            getUserPreferred=lambda:self.preferred)


class Dimension(SimpleNamespace):
    def __init__(self,name,value):
        super().__init__(Name=name,TypeId='TechDraw::DrawViewDimension',State=[],X=0.,Y=0.,
            OverTolerance=0.,UnderTolerance=0.,ViewObject=SimpleNamespace(Fontsize=3.5),_value=value)
    def __setattr__(self,key,value):
        if key=='References2D':value=[(view,[names] if isinstance(names,str) else names) for view,names in value]
        super().__setattr__(key,value)
    def addProperty(self,kind,name,group):setattr(self,name,None)
    def getRawValue(self):return self._value
    def isValid(self):return True
    def getText(self):return '1.00'


class Document:
    Name='Drawing'
    def __init__(self,value):
        self.objects={};self.members=[];self.value=value;self.transactions=[]
    def getObject(self,name):return self.objects.get(name)
    def addObject(self,kind,name):
        obj=Dimension(name,self.value);self.objects[name]=obj;return obj
    def openTransaction(self,label):self.transactions.append('open');self.before=dict(self.objects);self.before_members=list(self.members)
    def commitTransaction(self):self.transactions.append('commit')
    def abortTransaction(self):self.transactions.append('abort');self.objects=self.before;self.members=self.before_members
    def recompute(self):pass


def setup(monkeypatch,*,schema=0,version=('1','0','2'),value=25.4):
    document=Document(value);page=SimpleNamespace(Name='Sheet',getAllViews=lambda:document.members,
        addView=lambda obj:document.members.append(obj))
    def no_cosmetic(name):raise ValueError('Selected edge is native source geometry')
    view=SimpleNamespace(Name='Top',Scale=1.,getCosmeticEdgeBySelection=no_cosmetic)
    App=SimpleNamespace(Units=Units(schema),Version=lambda:version)
    monkeypatch.setattr(dims.sheets,'_page',lambda *args:page)
    monkeypatch.setattr(dims.sheets,'_name',lambda doc,name:name)
    monkeypatch.setattr(dims,'_view',lambda *args:view)
    monkeypatch.setattr(dims,'prepare',lambda *args:None)
    monkeypatch.setattr(dims,'_references',lambda *args:['Edge0'])
    monkeypatch.setattr(dims,'_verify_dimension_geometry',lambda *args:None)
    monkeypatch.setattr(dims,'reference',lambda *args:dict(name='Edge0',curve='Circle',center_mm=[0.,0.,0.],
        radius_mm=value/2.,parameters=[0.,2*math.pi]))
    from mcpfreecad.freecad import techdraw_presets
    monkeypatch.setattr(techdraw_presets,'profile_details',lambda page:None)
    return document,page,view,App


def create(document,App,*,hole=False,allow=False):
    command='create_techdraw_hole_callout' if hole else 'create_techdraw_dimension'
    module=holes if hole else dims
    return module.execute(command,dict(page_name='Sheet',view_name='Top',name='Size',
        references=[dict(name='Edge0',reference_token='inspected')],allow_unverified_presentation=allow),App,None,document)


@pytest.mark.parametrize('hole',[False,True])
@pytest.mark.parametrize('allow',[False,True])
def test_known_imperial_rendering_refuses_creation_before_any_document_mutation(monkeypatch,hole,allow):
    document,_,_,App=setup(monkeypatch,schema=2)
    with pytest.raises(ValueError,match='conflicts'):create(document,App,hole=hole,allow=allow)
    assert document.objects=={} and document.members==[] and document.transactions==[]
    assert App.Units.schema==2


@pytest.mark.parametrize('hole',[False,True])
def test_preferred_unit_conflict_aborts_actual_measurement_transaction(monkeypatch,hole):
    document,_,_,App=setup(monkeypatch,version=('1','1','0'),value=20000.)
    App.Units.preferred=('20.00 m',1000.,'m')
    with pytest.raises(ValueError,match='conflicts'):create(document,App,hole=hole,allow=True)
    assert document.objects=={} and document.members==[]
    assert document.transactions==['open','abort']
    assert App.Units.schema==0


@pytest.mark.parametrize('hole',[False,True])
def test_unknown_target_requires_explicit_legacy_option_and_retains_unknown_readback(monkeypatch,hole):
    document,_,_,App=setup(monkeypatch,version=('9','0','0'))
    with pytest.raises(ValueError,match='unverified'):create(document,App,hole=hole)
    assert not document.objects and not document.transactions
    result=create(document,App,hole=hole,allow=True)['dimension']
    assert result['value']==25.4 and result['value_unit']==result['raw_value_unit']=='mm'
    assert result['native_unit_context']['mm_compatible'] is None
    assert not result['native_unit_context']['length_presentation_verified']
    assert result['native_formatted_value']['text']=='1.00'
    assert not result['native_formatted_value']['rendered_label_verified']
    assert document.transactions==['open','commit']


@pytest.mark.parametrize('hole',[False,True])
def test_native_mm_factories_keep_measured_value_and_verified_presentation(monkeypatch,hole):
    document,_,_,App=setup(monkeypatch)
    result=create(document,App,hole=hole)['dimension']
    assert result['value']==25.4 and result['native_unit_context']['mm_compatible']
    assert result['requested_presentation_unit']=='mm'
    assert result['native_unit_context']['native_value_display_unit']=='mm'
    assert document.transactions==['open','commit']


@pytest.mark.parametrize('hole',[False,True])
def test_existing_imperial_dimension_remains_readable_and_layout_editable(monkeypatch,hole):
    document,_,_,App=setup(monkeypatch)
    create(document,App,hole=hole)
    # Model an imported dimension without adapter-authored presentation intent.
    del document.objects['Size'].MCPRequestedPresentationUnit
    App.Units.schema=2
    get=(holes if hole else dims).execute('get_techdraw_hole_callout' if hole else 'get_techdraw_dimension',dict(page_name='Sheet',dimension_name='Size'),App,None,document)['dimension']
    assert get['requested_presentation_unit'] is None
    assert get['value']==25.4 and get['raw_value_unit']=='mm'
    assert get['native_unit_context']['mm_compatible'] is False
    assert get['native_unit_context']['native_value_display_unit']=='in'
    assert get['native_formatted_value']['text']=='1.00'
    result=dims.execute('update_techdraw_dimension',dict(page_name='Sheet',dimension_name='Size',x_mm=42.),App,None,document)['dimension']
    assert result['x_mm']==42. and result['native_unit_context']['mm_compatible'] is False
    assert App.Units.schema==2


@pytest.mark.parametrize('allow',[None,1,'true'])
def test_legacy_presentation_override_is_an_explicit_boolean(monkeypatch,allow):
    document,_,_,App=setup(monkeypatch)
    with pytest.raises(ValueError,match='boolean'):create(document,App,allow=allow)
    assert not document.objects and not document.transactions
