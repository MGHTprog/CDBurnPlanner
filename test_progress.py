"""Exercise the actual dialog, queued signals, cancellation and retry with many small files."""
import tempfile
from pathlib import Path
from time import monotonic, sleep
from unittest.mock import patch
from PyQt5.QtCore import QTimer, QEventLoop
from PyQt5.QtWidgets import QApplication, QFileDialog, QMessageBox
import gui
import iso_gui
from udf_writer import Image
from disc_index import Catalog
from iso_positions import original_lbas


def run():
    app=QApplication.instance() or QApplication([])
    app.setStyleSheet(gui.STYLE)
    parent=gui.Window()
    with tempfile.TemporaryDirectory() as tmp:
        out=Path(tmp)
        src=out/'src'
        src.mkdir()
        sample=src/'sample'
        sample.write_bytes(b'x'*513)
        files=[(f'x64/sources/replacementmanifests/test-{i}/a.man',513,1) for i in range(10000)]
        rows=[('BD25',0,0,list(range(len(files))),12219392*2048)]
        dlg=iso_gui.IsoDialog(parent,rows,(src,files,rows,[sample]*len(files),[{}]))
        job=dlg.jobs(out,0)[0]
        with tempfile.TemporaryDirectory() as staging:
            img=Image('NEW',Catalog(staging,job[3],job[4]).entries,job[2])
            starts=[n.start+288 for n in img.files]
            starts[0]=img.blocks+8192
            dlg.layouts[0]=(img.signature,starts,[],0)
        dlg.show_layout()
        dlg.setAttribute(gui.Qt.WA_DontShowOnScreen)
        dlg.show()
        traces=[]
        timer=QTimer()
        timer.timeout.connect(lambda:traces.append((monotonic(),dlg.status.text(),dlg.bar.format())))
        timer.start(25)
        def execute():
            loop=QEventLoop()
            timeout=QTimer()
            timeout.setSingleShot(True)
            timeout.timeout.connect(loop.quit)
            timeout.start(60000)
            dlg.worker.finished.connect(loop.quit)
            dlg.start()
            loop.exec_()
            app.processEvents()
            assert timeout.isActive() and not dlg.tick.isActive()
            dlg.worker.finished.disconnect(loop.quit)
        with patch.object(QFileDialog,'getExistingDirectory',return_value=str(out)), \
             patch.object(QMessageBox,'warning') as warnings,patch.object(QMessageBox,'information'):
            original=iso_gui.checked_path
            def slow(path):
                sleep(.002)
                return original(path)
            with patch.object(iso_gui,'checked_path',slow):
                QTimer.singleShot(350,dlg.start)
                execute()
            assert '已取消' in dlg.worker.error and warnings.call_count==1 and len(traces)>3
            assert not (out/'NEW.iso').exists() and dlg.action.isEnabled()
            traces.clear()
            execute()
            timer.stop()
            assert not dlg.worker.error,dlg.worker.error
            assert any('MiB' in fmt for _,_,fmt in traces)
            assert not list(out.rglob('*.part'))
            assert original_lbas(out/'NEW.iso')['data/'+files[0][0]]==starts[0]
            print('10000 files, cancel/retry, LBA OK. UI samples',len(traces),'max gap',
                  round(max(y[0]-x[0] for x,y in zip(traces,traces[1:])),3))
            for stage in dict.fromkeys(label.split(' · ')[1].strip() for _,label,_ in traces if ' · ' in label):
                print(stage)


if __name__=='__main__':
    run()
