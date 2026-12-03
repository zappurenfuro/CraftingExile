"""Packaged runtime checks. Never connects to PoE or sends desktop input."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import traceback


def run(destination):
    result=dict(passed=False,checks=[])
    try:
        from PySide6.QtWidgets import QApplication
        from PySide6.QtGui import QImage,QPainter,QFont,QFontDatabase
        from PySide6.QtCore import Qt
        from .workflow_vision import read_image,normalized
        from .workflow_app import WorkflowWindow
        from .workflow_market import price_action
        from .workflow_input import RAWMOUSE,RAWINPUTHEADER,physical_reason
        app=QApplication([])
        for font in ('segoeui.ttf','segoeuib.ttf','seguisb.ttf','consola.ttf'):
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/'+font)
        image=QImage(600,110,QImage.Format.Format_RGB32); image.fill(Qt.GlobalColor.white)
        painter=QPainter(image); painter.setPen(Qt.GlobalColor.black); painter.setFont(QFont('Segoe UI',28))
        painter.drawText(20,65,'SET ITEM PRICE'); painter.end()
        words=[]; errors=[]
        def ocr():
            from .workflow_capture import DesktopCapture
            config=json.loads((Path(sys.executable).parent/'workflow-data/inventory.json').read_text(encoding='utf-8'))['workflow_config']['viewport']
            capture=DesktopCapture(config,threading.Event())
            try:
                ox,oy=config['origin']; frame=capture((ox+700,oy+260,100,80))
                assert (frame.width(),frame.height())==(100,80)
                words.extend(read_image(image))
            except Exception as exc: errors.append(str(exc))
            finally: capture.close()
        worker=threading.Thread(target=ocr);worker.start();worker.join(20)
        assert not worker.is_alive() and not errors,errors
        assert any(normalized(l['text'])=='set item price' for l in words),words
        result['checks'].append('Windows OCR works from a worker thread')
        result['checks'].append('DXGI capture works from the worker without GDI')
        from .windows import WindowsBackend
        assert WindowsBackend._stack_count('Orb of Alteration\r\nStack Size: 2.877/20\r\n', 'alteration') == 2877
        result['checks'].append('Locale-formatted currency stack counts')
        from .workflow_price_input import whole_price_amount, price_field_text
        assert whole_price_amount('387.2') == '388'
        assert price_field_text('388') == '388'
        result['price_input_mode'] = 'whole currency units'
        result['checks'].append('Merchant prices round up and enter digits only')
        assert price_action(5,5,2,900)=='4' and price_action(4,5,2,900) is None
        result['checks'].append('Tie undercut and strictly-cheaper hold')
        mouse=RAWMOUSE();mouse.lLastX=2
        assert physical_reason(RAWINPUTHEADER(0,48,123,0),bytes(mouse))=='Mouse moved'
        assert physical_reason(RAWINPUTHEADER(0,48,None,0),bytes(mouse)) is None
        result['checks'].append('Physical input payload classification')
        from .workflow_perf import Perf, publish
        from .workflow import log, log_detail
        from .workflow_activity import merged_activity
        perf=Perf(); perf.add('craft.action.total',.9); perf.count('craft.unchanged.first_read')
        timing_state={'catalog':{'products':[]}}
        assert publish(timing_state,perf,rotate=True)
        assert timing_state['workflow']['performance']['timings']['metrics']['craft.action.total']['p50_ms']==900.0
        log(timing_state,'Listed'); log_detail(timing_state,'roll')
        assert [e['message'] for e in merged_activity(timing_state['workflow'],10)]==['Listed','roll']
        assert timing_state['workflow']['craft_events'] and len(timing_state['workflow']['events'])==1
        result['checks'].append('Timing summary and separate craft detail stream')
        root=Path(sys.executable).parent
        with tempfile.TemporaryDirectory() as temp:
            os.environ['CRAFTINGEXILE_DATA_DIR']=temp
            path=Path(temp)/'inventory.json';path.write_bytes((root/'workflow-data/inventory.json').read_bytes())
            from unittest.mock import patch
            with patch('craftingexile.monitor_feed.default_feed',return_value=Path(temp)/'monitor-status.json'):
                window=WorkflowWindow(path)
            window.hotkeys.stop();window.guard_timer.stop()
            assert window.workspace.count()==6
            assert window.inventory['workflow']['status']=='paused'
            assert all('minimum' in p for p in window.inventory['workflow_config']['policies'].values())
            assert window.inventory['merchant']['tab']=='5'
            assert window.recipe()
            window.close()
        result['checks'].append('Normal crafting and workflow pages load with isolated data')
        result['passed']=True
    except Exception:
        result['error']=traceback.format_exc()
    Path(destination).write_text(json.dumps(result,indent=2),encoding='utf-8')
    return 0 if result['passed'] else 1
