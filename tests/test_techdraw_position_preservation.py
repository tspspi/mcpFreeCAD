"""Native GUI preparation must preserve saved, off-grid drawing coordinates."""
import sys
from types import SimpleNamespace as NS

import pytest

from mcpfreecad.freecad import bridge_server as bridge, techdraw


def preferences(original):
    values={} if original is None else {'SnapViews':original}
    prefs=NS(GetContents=lambda:[('Boolean',key,value) for key,value in values.items()],
        GetBool=lambda key,default:values.get(key,default),
        SetBool=lambda key,value:values.__setitem__(key,value),
        RemBool=lambda key:values.pop(key,None))
    return values,prefs


@pytest.mark.parametrize('original',[None,True,False])
@pytest.mark.parametrize('fail',[False,True])
def test_open_preserves_saved_positions_and_restores_snap_preference(monkeypatch,original,fail):
    values,prefs=preferences(original)
    doc=NS(Name='Restored',Objects=[NS(TypeId='TechDraw::DrawPage')])
    restored=[]
    def opened(path):
        # Native restoration can snap before returning the document.
        restored.append(60. if values.get('SnapViews',True) else 58.)
        if fail:raise RuntimeError('Native restore failed')
        return doc
    def no_snap(*args):assert values['SnapViews'] is False
    app=NS(GuiUp=True,ParamGet=lambda path:prefs,openDocument=opened,setActiveDocument=no_snap)
    gui=NS(updateGui=no_snap)
    monkeypatch.setattr(bridge,'_maybe_bind_gui_document',no_snap)
    monkeypatch.setattr(techdraw,'_wait_for_projection',no_snap)
    monkeypatch.setitem(sys.modules,'PySide',NS(QtCore=object()))
    if fail:
        with pytest.raises(RuntimeError,match='Native restore failed'):
            bridge._cmd_open_document('open_document',{'path':'saved.FCStd'},app,gui,None,None)
    else:
        result=bridge._cmd_open_document('open_document',{'path':'saved.FCStd'},app,gui,None,None)
        assert result['document']=='Restored'
    assert restored==[58.]
    assert values==({} if original is None else {'SnapViews':original})


@pytest.mark.parametrize('fail',[False,True])
def test_page_preparation_and_native_export_share_the_no_snap_scope(monkeypatch,fail):
    values,prefs=preferences(True)
    phases=[]
    def phase(name):
        def action(*args):
            assert values['SnapViews'] is False
            phases.append(name)
        return action
    monkeypatch.setitem(sys.modules,'FreeCAD',NS(ParamGet=lambda path:prefs))
    monkeypatch.setitem(sys.modules,'PySide',NS(QtCore=object()))
    monkeypatch.setattr(techdraw,'_wait_for_projection',phase('wait'))
    document=NS(recompute=phase('recompute'))
    page=NS(ViewObject=NS(show=phase('show')),requestPaint=phase('paint'))
    gui=NS(updateGui=phase('update'))
    try:
        with techdraw._prepared_drawing_page(document,page,gui):
            phase('export')()
            if fail:raise RuntimeError('Native export failed')
    except RuntimeError as error:
        assert fail and str(error)=='Native export failed'
    assert phases==['wait','recompute','show','paint','wait','update','export']
    assert values=={'SnapViews':True}


def test_headless_document_open_needs_no_drawing_preferences():
    app=NS(GuiUp=False,openDocument=lambda path:NS(Name='Headless'))
    result=bridge._cmd_open_document('open_document',{'path':'saved.FCStd','activate':False},app,None,None,None)
    assert result['document']=='Headless'
