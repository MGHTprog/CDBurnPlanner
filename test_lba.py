import hashlib
import tempfile
from pathlib import Path
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QMimeData,Qt,QPointF
from PyQt5.QtGui import QDropEvent
import gui
from iso_gui import IsoDialog,Writer
from disc_index import Catalog
from iso_import import Importer
from iso_positions import original_lbas
from udf_writer import Image,BLOCK
from lba_editor import Editor,arrange,MIME


def test_layout():
    app=QApplication.instance() or QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(gui.STYLE)
    window=gui.Window()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        window.root=root/'sources'
        window.root.mkdir()
        window.files=[]
        for name,n in [('甲.bin',10),('乙.bin',20),('丙.bin',6),('空.bin',0)]:
            content=bytes([n])*(n*BLOCK-1 if n else 0)
            (window.root/name).write_bytes(content)
            window.files.append((name,len(content),n))
        rows=[('BD128',0,0,list(range(4)),62500864*BLOCK)]
        dlg=IsoDialog(window,rows)
        dlg.sha.setChecked(True)
        job=dlg.jobs(root,0)[0]
        target,vol,limit,manifest,info=job
        with tempfile.TemporaryDirectory() as folder:
            image=Image(vol,Catalog(folder,manifest,info).entries,limit)
            editor=Editor(dlg,image,'BD128')
            assert len(editor.points)==3
            editor.show()
            app.processEvents()
            canvas=editor.canvas
            mime=QMimeData()
            mime.setData(MIME,b'0')
            p=list(canvas.strips())[2][0].center()
            canvas.dropEvent(QDropEvent(QPointF(p),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier))
            assert editor.points[1]<=editor.starts[0]<editor.points[2]
            editor.undo()
            editor.breaks.setText('370, 420, 480')
            editor.margin.setText('2')
            editor.update_points()
            assert 1 in editor.risk
            editor.change(avoid=True)
            assert not editor.risk
            editor.table.selectRow(0)
            editor.pos.setText('502')
            editor.manual()
            assert editor.starts[0]==502
            editor.accept()
            info['layout']=editor.layout_data
            for bad in (0,editor.starts[1],image.stop):
                starts=editor.starts[:]
                starts[0]=bad
                try:
                    Image(vol,Catalog(folder,manifest,info).entries,limit,layout=(image.signature,starts))
                except ValueError:
                    pass
                else:
                    raise AssertionError('invalid LBA accepted')
        writer=Writer()
        writer.jobs=[job]
        writer.run()
        assert writer.completed==[target]
        assert target.stat().st_size==editor.blocks*BLOCK
        positions=original_lbas(target)
        with target.open('rb') as f:
            for i,(name,size,n) in enumerate(window.files):
                if n:
                    assert positions['data/'+name]==editor.starts[i]
                    f.seek(editor.starts[i]*BLOCK)
                    assert f.read(size)==(window.root/name).read_bytes()
            f.seek(481*BLOCK)
            assert f.read(21*BLOCK)==bytes(21*BLOCK)
        importer=Importer(None,[str(target)])
        importer.run()
        assert not importer.error,importer.error
        try:
            assert importer.originals[0]['data/甲.bin']==502
            files=importer.result[0]/'0'
            checks=(files/'_INDEX/SHA256SUMS.txt').read_text('utf8')
            for name,_,_ in window.files:
                assert hashlib.sha256((files/'data'/name).read_bytes()).hexdigest() in checks
            second=IsoDialog(window,importer.result[2],importer.result)
            second.originals=importer.originals
            from PyQt5.QtCore import QTimer
            def close_editor():
                view=second.findChild(Editor)
                assert view.starts[view.names.index('data/甲.bin')]==502
                view.accept()
            QTimer.singleShot(50,close_editor)
            second.edit_layout()
            assert 0 in second.layouts
        finally:
            importer.workspace.cleanup()
        print('LBA drop, undo, guards, raw sectors, UDF, checksum and reimport OK')


if __name__=='__main__':
    test_layout()
